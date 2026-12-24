"""Independent burn-scar polygons (e.g. GISTDA yearly burn scars, DNP surveys) used as a
second, non-VIIRS reference. Uploaded as GeoJSON (WGS84) with the period they cover."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import numpy as np

DIR = Path(__file__).parent / "data" / "refpolys"


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", name).strip("_")[:40] or "ref"


def save(raw: bytes, source: str, date_from: str, date_to: str) -> dict:
    from shapely.geometry import shape
    gj = json.loads(raw.decode("utf-8-sig"))
    feats = gj["features"] if gj.get("type") == "FeatureCollection" else [gj]
    good = []
    for f in feats:
        try:
            g = shape(f["geometry"])
            if g.is_empty or g.geom_type not in ("Polygon", "MultiPolygon"):
                continue
            x0, y0, x1, y1 = g.bounds
            if not (90 < x0 < 110 and 0 < y0 < 25):
                raise ValueError("coordinates are not WGS84 lon/lat (export as EPSG:4326)")
            good.append({"type": "Feature", "properties": {}, "geometry": f["geometry"]})
        except ValueError:
            raise
        except Exception:  # noqa: BLE001
            continue
    if not good:
        raise ValueError("no polygons found in the file")
    DIR.mkdir(parents=True, exist_ok=True)
    key = f"{_safe(source)}_{date_from}_{date_to}"
    (DIR / f"{key}.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": good}))
    meta = {"key": key, "source": source, "date_from": date_from, "date_to": date_to,
            "n": len(good), "added": time.strftime("%Y-%m-%d %H:%M")}
    (DIR / f"{key}.json").write_text(json.dumps(meta, ensure_ascii=False))
    return meta


def listing() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(DIR.glob("*.json"))] if DIR.exists() else []


def delete(key: str):
    for ext in (".json", ".geojson"):
        (DIR / f"{_safe(key)}{ext}").unlink(missing_ok=True)


def covering(t0: str, t1: str) -> list[dict]:
    """Sets whose period overlaps the window between the two images."""
    return [m for m in listing() if m["date_from"] <= t1 and m["date_to"] >= t0]


def inside(key: str, lon, lat) -> np.ndarray:
    """1 where a point falls inside any polygon of the set, else 0."""
    from shapely.geometry import shape, Point
    from shapely.prepared import prep
    from shapely.ops import unary_union
    gj = json.loads((DIR / f"{key}.geojson").read_text())
    u = prep(unary_union([shape(f["geometry"]).buffer(0) for f in gj["features"]]))
    return np.array([1 if u.contains(Point(x, y)) else 0 for x, y in zip(lon, lat)])
