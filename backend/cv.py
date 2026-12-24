"""Spatial cross-validation helpers (pure Python, no Earth Engine).

Why: neighbouring pixels are alike (spatial autocorrelation, Tobler's first law), so a random split
puts near-copies of test points into training and inflates accuracy (Roberts et al. 2017; Ploton et
al. 2020). Points are therefore grouped into square blocks at least as large as the range of
autocorrelation, estimated from an empirical semivariogram, and whole blocks are assigned to folds.
"""
from __future__ import annotations

import numpy as np

KM_PER_DEG_LAT = 110.57


def _xy_km(lon, lat):
    lon, lat = np.asarray(lon, float), np.asarray(lat, float)
    k = KM_PER_DEG_LAT
    return lon * k * np.cos(np.radians(np.nanmean(lat))), lat * k


def variogram_range(lon, lat, val, max_km: float = 40.0, n_bins: int = 16) -> dict:
    """Empirical semivariogram of `val` and the practical range of a fitted spherical model.
    Returns {"range_km", "bins": [[h, gamma, n], ...], "fit": bool}. range_km is None if it cannot
    be estimated (too few pairs, or no rise to a sill within max_km)."""
    x, y = _xy_km(lon, lat)
    v = np.asarray(val, float)
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(v)
    x, y, v = x[ok], y[ok], v[ok]
    if len(v) < 30:
        return {"range_km": None, "bins": [], "fit": False}
    i, j = np.triu_indices(len(v), 1)
    h = np.hypot(x[i] - x[j], y[i] - y[j])
    g = 0.5 * (v[i] - v[j]) ** 2
    keep = h <= max_km
    h, g = h[keep], g[keep]
    edges = np.linspace(0, max_km, n_bins + 1)
    bins = []
    for a, b in zip(edges[:-1], edges[1:]):
        m = (h > a) & (h <= b)
        if m.sum() >= 30:
            bins.append([float(h[m].mean()), float(g[m].mean()), int(m.sum())])
    if len(bins) < 4:
        return {"range_km": None, "bins": bins, "fit": False}
    hb, gb, nb = (np.array(c) for c in zip(*bins))
    try:
        from scipy.optimize import curve_fit

        def sph(hh, nug, sill, rng):
            r = np.clip(hh / rng, 0, 1)
            return nug + (sill - nug) * (1.5 * r - 0.5 * r ** 3)

        p0 = [max(gb.min(), 1e-9), gb.max(), max_km / 3]
        (nug, sill, rng), _ = curve_fit(sph, hb, gb, p0=p0, sigma=1 / np.sqrt(nb),
                                        bounds=([0, 0, 0.3], [np.inf, np.inf, max_km]), maxfev=20000)
        good = sill > nug and rng < max_km * 0.98
        return {"range_km": round(float(rng), 2) if good else None, "nugget": float(nug), "sill": float(sill),
                "bins": [[round(a, 2), b, c] for a, b, c in bins], "fit": bool(good)}
    except Exception:  # noqa: BLE001
        return {"range_km": None, "bins": bins, "fit": False}


def block_size_km(vgm: dict, lo: float = 2.0, hi: float = 20.0, default: float = 5.0) -> float:
    """Block side = autocorrelation range, kept within [lo, hi] km; default when it cannot be estimated."""
    r = vgm.get("range_km") if vgm else None
    return float(min(max(r, lo), hi)) if r else default


def block_ids(lon, lat, size_km: float) -> np.ndarray:
    x, y = _xy_km(lon, lat)
    return np.array([f"{int(a // size_km)}:{int(b // size_km)}" for a, b in zip(x, y)])


def assign_folds(blocks, labels, k_wanted: int = 10, seed: int = 7, min_per_class: int = 5) -> tuple[int, np.ndarray]:
    """Whole blocks to folds. Uses k_wanted folds when there are enough blocks and every test fold
    holds at least `min_per_class` points of each class; otherwise steps down to 5, then 3.
    Blocks are dealt in random order to the fold with the fewest points so far (balanced sizes)."""
    blocks = np.asarray(blocks)
    labels = np.asarray(labels, float)
    ub = np.unique(blocks)
    rng = np.random.default_rng(seed)
    for k in sorted({k_wanted, 5, 3}, reverse=True):
        if len(ub) < 2 * k:
            continue
        order = rng.permutation(ub)
        size = np.zeros(k)
        fold_of = {}
        for b in order:
            f = int(np.argmin(size))
            fold_of[b] = f
            size[f] += (blocks == b).sum()
        folds = np.array([fold_of[b] for b in blocks])
        ok = all(((labels == c) & (folds == f)).sum() >= min_per_class for f in range(k) for c in (0, 1))
        if ok:
            return k, folds
    return 0, np.full(len(blocks), -1)


# ---------------------------------------------------------------- local mirrors of the GEE models
# Cross-validation needs every model trained k times per period. Doing that in Earth Engine costs
# 4 x k requests per period against the quota, so CV and the leave-one-year-out test run locally on the
# already-extracted point features with the same settings as gee_engine.MODELS; only the final model
# (which must classify the image) is trained in Earth Engine.
def local_models() -> dict:
    from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.svm import SVC
    from sklearn.tree import DecisionTreeClassifier
    return {
        "rf": lambda: RandomForestClassifier(n_estimators=200, min_samples_leaf=2, random_state=1, n_jobs=-1),
        "gtb": lambda: GradientBoostingClassifier(n_estimators=80, learning_rate=0.05, random_state=1),
        "svm": lambda: make_pipeline(StandardScaler(), SVC(kernel="rbf", gamma=1.0 / 16, C=10)),
        "cart": lambda: DecisionTreeClassifier(max_leaf_nodes=32, random_state=1),
    }


def fit_predict(train_df, y_train, test_df, feats) -> dict:
    """{model: predictions} with local mirrors; a model that fails is left out."""
    Xtr = train_df[feats].to_numpy(float)
    Xte = test_df[feats].to_numpy(float)
    out = {}
    for k, make in local_models().items():
        try:
            out[k] = make().fit(Xtr, np.asarray(y_train, int)).predict(Xte).astype(int)
        except Exception:  # noqa: BLE001
            pass
    return out


def near_any(lon, lat, lon0, lat0, dist_km: float) -> np.ndarray:
    """True where a point lies within dist_km of any reference point (used to keep training points
    out of the autocorrelation range of independent test points)."""
    if len(lon0) == 0 or len(lon) == 0:
        return np.zeros(len(lon), bool)
    from scipy.spatial import cKDTree
    lat_all = np.concatenate([np.asarray(lat, float), np.asarray(lat0, float)])
    k = KM_PER_DEG_LAT
    c = np.cos(np.radians(np.nanmean(lat_all)))
    a = np.c_[np.asarray(lon, float) * k * c, np.asarray(lat, float) * k]
    b = np.c_[np.asarray(lon0, float) * k * c, np.asarray(lat0, float) * k]
    d, _ = cKDTree(b).query(a, k=1)
    return d < dist_km


def hold_blocks(lon, lat, size_km: float, share: float = 0.4) -> np.ndarray:
    """Deterministic block hold-out on a grid of side size_km: about `share` of blocks are test."""
    # fixed projection (cos 19°N) so the grid, and hence each point's split, is identical in every run
    x = np.asarray(lon, float) * KM_PER_DEG_LAT * np.cos(np.radians(19.0))
    y = np.asarray(lat, float) * KM_PER_DEG_LAT
    bx, by = np.floor(x / size_km).astype(np.int64), np.floor(y / size_km).astype(np.int64)
    return ((bx * 73856093) ^ (by * 19349663)) % 100 < int(share * 100)
