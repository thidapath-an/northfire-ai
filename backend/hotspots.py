"""VIIRS/MODIS hotspots from FIRMS CSV files uploaded by the user (processed locally)."""
from __future__ import annotations

import io

import numpy as np
import pandas as pd
from shapely.geometry import shape, Point
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree
import shapely

EARTH_R = 6_371_000.0


def load_firms(files: list[bytes], confidences: list[str]) -> pd.DataFrame:
    frames = []
    for raw in files:
        df = pd.read_csv(io.BytesIO(raw))
        df.columns = [c.strip().lower() for c in df.columns]
        need = {"latitude", "longitude", "acq_date"}
        if not need.issubset(df.columns):
            raise ValueError(f"ไฟล์ FIRMS ต้องมีคอลัมน์ {sorted(need)}")
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    df["acq_date"] = pd.to_datetime(df["acq_date"])
    if "confidence" in df.columns and confidences:
        conf = df["confidence"].astype(str).str.lower().str[0]
        numeric = pd.to_numeric(df["confidence"], errors="coerce")   # MODIS uses 0-100
        keep = conf.isin([c[0] for c in confidences]) | (
            numeric.notna() & (numeric >= (30 if "n" in confidences else 80)))
        df = df[keep]
    keys = [c for c in ["latitude", "longitude", "acq_date", "acq_time", "satellite"] if c in df]
    return df.drop_duplicates(subset=keys).reset_index(drop=True)


def assign_province(df: pd.DataFrame, prov_geojson: dict) -> pd.DataFrame:
    geoms = [shape(f["geometry"]) for f in prov_geojson["features"]]
    names = [f["properties"]["province"] for f in prov_geojson["features"]]
    tree = STRtree(geoms)
    pts = shapely.points(df["longitude"].values, df["latitude"].values)
    idx_pt, idx_poly = tree.query(pts, predicate="within")
    prov = np.full(len(df), None, dtype=object)
    prov[idx_pt] = np.array(names, dtype=object)[idx_poly]
    out = df.copy()
    out["province"] = prov
    return out[out["province"].notna()].reset_index(drop=True)


def monthly_counts(df: pd.DataFrame) -> pd.DataFrame:
    t = (df.assign(month=df["acq_date"].dt.strftime("%Y-%m"))
           .groupby(["province", "month"]).size().rename("n_hotspots").reset_index())
    return t.sort_values(["month", "province"])


def nearest_distance_m(lon, lat, hs_lon, hs_lat, chunk=2000) -> np.ndarray:
    """Haversine distance from each point to its nearest hotspot."""
    if len(hs_lon) == 0:
        return np.full(len(lon), np.inf)
    lon, lat = np.radians(lon), np.radians(lat)
    hl, ht = np.radians(np.asarray(hs_lon)), np.radians(np.asarray(hs_lat))
    out = np.empty(len(lon))
    for i in range(0, len(lon), chunk):
        a, b = lat[i:i + chunk, None], lon[i:i + chunk, None]
        h = (np.sin((ht - a) / 2) ** 2 +
             np.cos(a) * np.cos(ht) * np.sin((hl - b) / 2) ** 2)
        out[i:i + chunk] = (2 * EARTH_R * np.arcsin(np.sqrt(np.clip(h, 0, 1)))).min(axis=1)
    return out


def accuracy(ref: np.ndarray, pred: np.ndarray) -> dict:
    """Binary confusion matrix (rows = reference, cols = prediction), OA, Kappa."""
    cm = np.zeros((2, 2), dtype=int)
    for r, p in zip(ref.astype(int), pred.astype(int)):
        cm[r, p] += 1
    n = cm.sum()
    if n == 0:
        return {}
    oa = np.trace(cm) / n
    pe = (cm.sum(0) * cm.sum(1)).sum() / n ** 2
    kappa = (oa - pe) / (1 - pe) if pe < 1 else float("nan")
    prod = cm[1, 1] / cm[1].sum() if cm[1].sum() else float("nan")
    user = cm[1, 1] / cm[:, 1].sum() if cm[:, 1].sum() else float("nan")
    return {"n": int(n), "confusion_matrix": cm.tolist(), "overall_accuracy": round(float(oa), 4),
            "kappa": round(float(kappa), 4), "producer_acc_burned": round(float(prod), 4),
            "user_acc_burned": round(float(user), 4)}


def kappa_at(ref: np.ndarray, rbr: np.ndarray, th: float) -> float:
    k = accuracy(ref, (rbr >= th).astype(int)).get("kappa", float("nan"))
    return -1.0 if k != k else k


def calibrate_threshold(ref: np.ndarray, rbr: np.ndarray, lo=0.05, hi=0.60, step=0.01) -> float:
    """Pick the RBR threshold that maximises Kappa against VIIRS on the calibration split."""
    grid = np.round(np.arange(lo, hi + 1e-9, step), 3)
    scores = [kappa_at(ref, rbr, t) for t in grid]
    return float(grid[int(np.argmax(scores))])


def filter_seasons(df: pd.DataFrame, y_from: int, y_to: int) -> pd.DataFrame:
    """Keep hotspots of the selected fire seasons (Oct of y-1 .. Jun of y)."""
    d = df["acq_date"]
    m = np.zeros(len(df), bool)
    for y in range(y_from, y_to + 1):
        m |= (d >= f"{y-1}-10-01") & (d <= f"{y}-06-30")
    return df[m].reset_index(drop=True)


def random_points(prov_gj: dict, n: int, rng) -> list:
    u = unary_union([shape(f["geometry"]) for f in prov_gj["features"]])
    pu, (x0, y0, x1, y1), pts = prep(u), u.bounds, []
    while len(pts) < n:
        for x, y in zip(rng.uniform(x0, x1, n * 2), rng.uniform(y0, y1, n * 2)):
            if pu.contains(Point(x, y)):
                pts.append((x, y))
                if len(pts) >= n:
                    break
    return pts


def near_hotspot_points(hs: pd.DataFrame, n: int, rng, jitter_m: float = 300) -> list:
    """Points scattered within jitter_m of randomly chosen hotspots (burned stratum)."""
    if len(hs) == 0:
        return []
    i = rng.integers(0, len(hs), n)
    lat, lon = hs.latitude.values[i], hs.longitude.values[i]
    r, th = jitter_m * np.sqrt(rng.random(n)), rng.random(n) * 2 * np.pi
    return list(zip(lon + r * np.sin(th) / (111_320 * np.cos(np.radians(lat))),
                    lat + r * np.cos(th) / 111_320))


def area_from_raster(tif, prov_gj: dict, class_names: list) -> list[dict]:
    """Count pixels per province from a downloaded class raster (band1 severity, band2 burned_auto)."""
    import rasterio
    from rasterio.features import rasterize
    from rasterio.warp import transform_geom
    with rasterio.open(tif) as src:
        sev, burn, tr, crs = src.read(1), src.read(2), src.transform, src.crs
    px_ha = abs(tr.a * tr.e) / 1e4
    feats = prov_gj["features"]
    ids = rasterize([(transform_geom("EPSG:4326", crs, f["geometry"]), k + 1) for k, f in enumerate(feats)],
                    out_shape=sev.shape, transform=tr, fill=0, dtype="uint8")
    rows = []
    for k, f in enumerate(feats):
        m = ids == k + 1
        s = sev[m]
        cnt = np.bincount(s[s < len(class_names)], minlength=len(class_names))
        rows.append({"province": f["properties"]["province"],
                     **{f"ha_{c}": round(float(cnt[j]) * px_ha, 2) for j, c in enumerate(class_names)},
                     "ha_burned_auto": round(float((burn[m] == 1).sum()) * px_ha, 2)})
    return rows
