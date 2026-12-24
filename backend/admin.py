"""District (amphoe) and sub-district (tambon) summaries.

Boundaries come from Earth Engine (gee_engine.admin_units). Each unit is linked to its province
(and a tambon to its district) by testing whether a point inside the unit falls inside the parent
polygon, because geoBoundaries ADM2/ADM3 carry no parent names. Burned area is counted locally
from the class raster that the pipeline already downloads.
"""
from __future__ import annotations

import numpy as np
from shapely.geometry import shape
from shapely.strtree import STRtree


def attach_parent(units: dict, parents: dict, parent_fields: list[str]) -> dict:
    """Copy parent_fields from the parent polygon that contains each unit's interior point.
    Units outside every parent are dropped (they lie outside the selected provinces)."""
    pg = [shape(f["geometry"]) for f in parents["features"]]
    tree = STRtree(pg)
    kept = []
    for f in units["features"]:
        try:
            pt = shape(f["geometry"]).representative_point()
        except Exception:  # noqa: BLE001
            continue
        hits = tree.query(pt, predicate="within")
        if len(hits) == 0:
            continue
        par = parents["features"][int(hits[0])]["properties"]
        f["properties"].update({k: par.get(k) for k in parent_fields})
        kept.append(f)
    return {"type": "FeatureCollection", "features": kept}


def area_by_units(tif, units: dict, key_fields: list[str], class_names: list[str]) -> list[dict]:
    """Hectares per severity class and burned (auto threshold) for every polygon in `units`."""
    import rasterio
    from rasterio.features import rasterize
    from rasterio.warp import transform_geom
    feats = units["features"]
    if not feats:
        return []
    with rasterio.open(tif) as src:
        sev, burn, tr, crs = src.read(1), src.read(2), src.transform, src.crs
    px_ha = abs(tr.a * tr.e) / 1e4
    ids = rasterize([(transform_geom("EPSG:4326", crs, f["geometry"]), k + 1) for k, f in enumerate(feats)],
                    out_shape=sev.shape, transform=tr, fill=0, dtype="int32")
    n, nc = len(feats) + 1, len(class_names)
    ok = (ids > 0) & (sev < nc)
    cls = np.bincount(ids[ok].astype(np.int64) * nc + sev[ok], minlength=n * nc).reshape(n, nc)
    bm = (ids > 0) & (burn == 1)
    brn = np.bincount(ids[bm], minlength=n)
    rows = []
    for k, f in enumerate(feats, start=1):
        p = f["properties"]
        rows.append({**{kf: p.get(kf) for kf in key_fields},
                     **{f"{kf}_th": p.get(f"{kf}_th") for kf in key_fields if p.get(f"{kf}_th")},
                     "unit_area_ha": round(float(p.get("area_ha") or 0), 1),
                     **{f"ha_{c}": round(float(cls[k, j]) * px_ha, 2) for j, c in enumerate(class_names)},
                     "ha_burned_auto": round(float(brn[k]) * px_ha, 2)})
    return rows
