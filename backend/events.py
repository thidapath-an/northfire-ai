"""Fire Event Database: VIIRS hotspots -> fire events -> event-level train/validation/test split.

An event is a set of hotspots linked by space-time proximity: two detections belong together when they are
within `eps_m` metres and `eps_days` days of each other (single linkage, as in ST-DBSCAN with min_samples=1).
Every pixel of an event is later sampled from the same split, so no event leaks between training and testing.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd
from rasterio.warp import transform
from scipy.spatial import cKDTree
from shapely.geometry import MultiPoint, mapping, shape
from shapely.ops import transform as shp_transform
from shapely.strtree import STRtree

SPLIT_SHARE = (("train", 0.70), ("valid", 0.15), ("test", 0.15))
PIXEL_HALF_M = 187.5          # VIIRS I-band pixel is ~375 m


def _uf_find(par, i):
    while par[i] != i:
        par[i] = par[par[i]]
        i = par[i]
    return i


def cluster(hs: pd.DataFrame, eps_m: float = 750, eps_days: int = 3) -> np.ndarray:
    """Event label per hotspot (single-linkage in space and time)."""
    n = len(hs)
    if n == 0:
        return np.array([], int)
    xs, ys = transform("EPSG:4326", "EPSG:32647", hs.longitude.tolist(), hs.latitude.tolist())
    xy = np.c_[xs, ys]
    day = (hs.acq_date - pd.Timestamp("2000-01-01")).dt.days.values
    par = np.arange(n)
    order = np.argsort(day)
    # sweep over time windows so the KD-tree only holds nearby days (keeps memory small)
    for d0 in np.unique(day):
        win = order[(day[order] >= d0) & (day[order] <= d0 + eps_days)]
        cur = win[day[win] == d0]
        if len(cur) == 0 or len(win) < 2:
            continue
        tree = cKDTree(xy[win])
        for i, nbrs in zip(cur, tree.query_ball_point(xy[cur], eps_m)):
            for j in win[nbrs]:
                a, b = _uf_find(par, i), _uf_find(par, j)
                if a != b:
                    par[max(a, b)] = min(a, b)
    roots = np.array([_uf_find(par, i) for i in range(n)])
    _, lab = np.unique(roots, return_inverse=True)
    return lab


def _hash01(s: str) -> float:
    return int(hashlib.sha1(s.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def build(hs: pd.DataFrame, prov_gj: dict, dist_gj: dict | None = None,
          eps_m: float = 750, eps_days: int = 3, seed: str = "northfire-v1") -> tuple[pd.DataFrame, dict]:
    """Return (events table, events GeoJSON). Fire season year = Oct..Jun belongs to the year it ends."""
    hs = hs.copy()
    hs["event"] = cluster(hs, eps_m, eps_days)
    to_utm = lambda x, y, z=None: transform("EPSG:4326", "EPSG:32647", list(np.atleast_1d(x)), list(np.atleast_1d(y)))
    to_ll = lambda x, y, z=None: transform("EPSG:32647", "EPSG:4326", list(np.atleast_1d(x)), list(np.atleast_1d(y)))
    dist_tree = None
    if dist_gj and dist_gj.get("features"):
        dg = [shape(f["geometry"]) for f in dist_gj["features"]]
        dist_tree, dist_props = STRtree(dg), [f["properties"] for f in dist_gj["features"]]
    frp = "frp" if "frp" in hs else None
    rows, feats = [], []
    for k, g in hs.groupby("event"):
        t0, t1 = g.acq_date.min(), g.acq_date.max()
        season = t1.year + (1 if t1.month >= 10 else 0)
        pts = MultiPoint(list(zip(g.longitude, g.latitude)))
        poly_m = shp_transform(to_utm, pts).buffer(PIXEL_HALF_M, cap_style=3).simplify(30)
        poly = shp_transform(to_ll, poly_m)
        cen = pts.centroid
        district = district_th = ""
        if dist_tree is not None:
            hit = dist_tree.query(cen, predicate="within")
            if len(hit):
                p = dist_props[int(hit[0])]
                district, district_th = p.get("district", ""), p.get("district_th", "")
        prov = g.province.mode().iat[0]
        rows.append({"event_id": "", "season": season, "province": prov, "district": district,
                     "district_th": district_th, "start": t0.date().isoformat(), "end": t1.date().isoformat(),
                     "days": int((t1 - t0).days) + 1, "n_hotspots": len(g),
                     "frp_sum": round(float(g[frp].sum()), 1) if frp else None,
                     "area_ha": round(poly_m.area / 1e4, 1), "lon": round(cen.x, 5), "lat": round(cen.y, 5),
                     "_k": k, "_geom": mapping(poly)})
    ev = pd.DataFrame(rows)
    if ev.empty:
        return ev, {"type": "FeatureCollection", "features": []}
    ev = ev.sort_values(["season", "province", "start", "lon"]).reset_index(drop=True)
    ev["event_id"] = [f"{r.season}-{r.province[:3].upper()}-{i:05d}" for i, r in
                      zip(ev.groupby(["season", "province"]).cumcount() + 1, ev.itertuples())]
    ev["size_class"] = pd.cut(ev.n_hotspots, [0, 2, 10, np.inf], labels=["small", "medium", "large"]).astype(str)
    ev["split"] = assign_split(ev, seed)
    for r in ev.to_dict("records"):
        feats.append({"type": "Feature", "geometry": r["_geom"],
                      "properties": {c: r[c] for c in
                                     ["event_id", "season", "province", "district", "district_th", "start", "end",
                                      "days", "n_hotspots", "frp_sum", "area_ha", "size_class", "split"]}})
    ev = ev.drop(columns=["_k", "_geom"])
    return ev, {"type": "FeatureCollection", "features": feats}


def assign_split(ev: pd.DataFrame, seed: str) -> list[str]:
    """Stratified by province x season x size class; order inside a stratum is a stable hash of the event id,
    so re-running the analysis gives the same split."""
    out = pd.Series("", index=ev.index)
    for _, g in ev.groupby(["province", "season", "size_class"]):
        order = sorted(g.index, key=lambda i: _hash01(seed + ev.at[i, "event_id"]))
        n, edges, acc = len(order), [], 0.0
        for name, share in SPLIT_SHARE:
            acc += share
            edges.append((name, round(acc * n)))
        start = 0
        for name, stop in edges:
            for i in order[start:stop]:
                out.at[i] = name
            start = stop
        for i in order[start:]:
            out.at[i] = "train"
    return out.tolist()


def summary(ev: pd.DataFrame) -> dict:
    if ev.empty:
        return {"n_events": 0}
    by = ev.pivot_table(index="season", columns="split", values="event_id", aggfunc="count", fill_value=0)
    return {"n_events": int(len(ev)), "n_hotspots": int(ev.n_hotspots.sum()),
            "area_ha": round(float(ev.area_ha.sum()), 1),
            "by_split": ev.split.value_counts().to_dict(),
            "by_split_area": ev.groupby("split").area_ha.sum().round(1).to_dict(),
            "by_season": {int(k): {c: int(v) for c, v in row.items()} for k, row in by.iterrows()},
            "by_size": ev.size_class.value_counts().to_dict(),
            "by_province": ev.groupby(["province", "split"]).size().unstack(fill_value=0).to_dict("index"),
            "folds": {"leave_one_year_out": sorted(int(s) for s in ev.season.unique()),
                      "leave_one_province_out": sorted(ev.province.unique().tolist())}}
