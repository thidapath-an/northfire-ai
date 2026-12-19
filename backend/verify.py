"""Reference-data verification: expert photo-interpretation and field plots.

Design follows Olofsson et al. (2014, Remote Sens. Environ. 148:42-57):
stratified random sampling by map class, area-weighted error matrix,
unbiased area estimates with 95 % confidence intervals.
"""
from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd

LABELS = {"burned": 1, "unburned": 0, "unsure": -1}
FIELD_TEMPLATE = (
    "latitude,longitude,date,status,severity,officer,note\n"
    "19.1652,99.9012,2024-03-18,burned,moderate,จนท. ก,ไฟผิวดิน ใบไม้แห้งไหม้หมด\n"
    "19.2107,99.8475,2024-03-18,unburned,,จนท. ก,\n"
)


# ---------------------------------------------------------------- raster helpers
def class_raster(job_dir: Path, tag: str) -> Path:
    c = sorted(job_dir.glob(f"severity_class_{tag}_*m.tif"))
    if not c:
        raise FileNotFoundError("class raster not found for this period")
    return c[0]


def strata(tif: Path) -> dict:
    """Pixel counts of map strata (burned_auto = 1 / 0) inside the study area."""
    import rasterio
    with rasterio.open(tif) as src:
        sev, burn = src.read(1), src.read(2)
        px_ha = abs(src.transform.a * src.transform.e) / 1e4
    inside = sev != 255
    n1 = int(((burn == 1) & inside).sum())
    n0 = int(((burn != 1) & inside).sum())
    return {"burned": n1, "unburned": n0, "px_ha": px_ha}


def sample_strata(tif: Path, n_per: int, seed: int = 11) -> list[dict]:
    """Stratified random pixels: n_per from each map stratum, returned as lon/lat pixel centres."""
    import rasterio
    from rasterio.warp import transform
    rng = np.random.default_rng(seed)
    with rasterio.open(tif) as src:
        sev, burn, tr, crs = src.read(1), src.read(2), src.transform, src.crs
    inside = sev != 255
    pts = []
    for code, mask in ((1, (burn == 1) & inside), (0, (burn != 1) & inside)):
        rr, cc = np.nonzero(mask)
        if len(rr) == 0:
            continue
        k = rng.choice(len(rr), size=min(n_per, len(rr)), replace=False)
        xs, ys = rasterio.transform.xy(tr, rr[k], cc[k])
        lon, lat = transform(crs, "EPSG:4326", list(np.atleast_1d(xs)), list(np.atleast_1d(ys)))
        for i in range(len(k)):
            pts.append({"lon": round(lon[i], 6), "lat": round(lat[i], 6), "map": code,
                        "sev": int(sev[rr[k][i], cc[k][i]])})
    order = rng.permutation(len(pts))  # mix strata so the interpreter cannot guess
    return [dict(pts[i], pid=j) for j, i in enumerate(order)]


def map_at(tif: Path, lon, lat) -> tuple[np.ndarray, np.ndarray]:
    import rasterio
    from rasterio.warp import transform
    with rasterio.open(tif) as src:
        xs, ys = transform("EPSG:4326", src.crs, list(lon), list(lat))
        v = np.array([x for x in src.sample(zip(xs, ys), indexes=[1, 2])])
    sev, burn = v[:, 0].astype(int), v[:, 1].astype(int)
    return np.where(sev == 255, -1, burn).astype(int), sev.astype(int)


# ---------------------------------------------------------------- statistics
def simple_accuracy(ref, pred) -> dict:
    ref, pred = np.asarray(ref, int), np.asarray(pred, int)
    cm = np.zeros((2, 2), int)
    for r, p in zip(ref, pred):
        cm[r, p] += 1
    n = cm.sum()
    if n == 0:
        return {}
    oa = np.trace(cm) / n
    pe = (cm.sum(0) * cm.sum(1)).sum() / n ** 2
    kappa = (oa - pe) / (1 - pe) if pe < 1 else float("nan")
    f1 = 2 * cm[1, 1] / max(2 * cm[1, 1] + cm[0, 1] + cm[1, 0], 1)
    return {"n": int(n), "confusion_matrix": cm.tolist(), "overall_accuracy": round(float(oa), 4),
            "kappa": round(float(kappa), 4), "f1_burned": round(float(f1), 4),
            "producer_acc_burned": round(float(cm[1, 1] / max(cm[1].sum(), 1)), 4),
            "user_acc_burned": round(float(cm[1, 1] / max(cm[:, 1].sum(), 1)), 4)}


def olofsson(ref, pred, n_pix: dict, px_ha: float) -> dict:
    """Area-weighted accuracy and burned-area estimate with 95 % CI (2 map strata)."""
    ref, pred = np.asarray(ref, int), np.asarray(pred, int)
    N = {1: n_pix["burned"], 0: n_pix["unburned"]}
    tot = N[0] + N[1]
    W = {h: N[h] / tot for h in (0, 1)}
    p = np.zeros((2, 2))           # p[h, k]: map stratum h, reference k
    var_k1 = 0.0
    for h in (0, 1):
        m = pred == h
        nh = int(m.sum())
        if nh == 0:
            continue
        for k in (0, 1):
            p[h, k] = W[h] * (ref[m] == k).sum() / nh
        q = (ref[m] == 1).mean()
        if nh > 1:
            var_k1 += W[h] ** 2 * q * (1 - q) / (nh - 1)
    oa = p[0, 0] + p[1, 1]
    ua = p[1, 1] / p[1].sum() if p[1].sum() else float("nan")
    pa = p[1, 1] / p[:, 1].sum() if p[:, 1].sum() else float("nan")
    area_tot_ha = tot * px_ha
    est = p[:, 1].sum() * area_tot_ha
    ci = 1.96 * np.sqrt(var_k1) * area_tot_ha
    return {"overall_accuracy": round(float(oa), 4), "user_acc_burned": round(float(ua), 4),
            "producer_acc_burned": round(float(pa), 4),
            "mapped_burned_ha": round(N[1] * px_ha, 1),
            "estimated_burned_ha": round(float(est), 1), "ci95_ha": round(float(ci), 1),
            "weights": {"burned": round(W[1], 5), "unburned": round(W[0], 5)}}


def cohen_kappa(a, b) -> dict:
    a, b = np.asarray(a, int), np.asarray(b, int)
    if len(a) == 0:
        return {}
    po = (a == b).mean()
    pe = sum((a == k).mean() * (b == k).mean() for k in (0, 1))
    return {"n": int(len(a)), "agreement": round(float(po), 4),
            "kappa": round(float((po - pe) / (1 - pe)) if pe < 1 else float("nan"), 4)}


# ---------------------------------------------------------------- interpretation sessions
def _sess_path(job_dir: Path, tag: str) -> Path:
    return job_dir / f"interpretation_{tag}.json"


def create_session(job_dir: Path, tag: str, n_per: int) -> dict:
    tif = class_raster(job_dir, tag)
    path = _sess_path(job_dir, tag)
    if path.exists():
        return json.loads(path.read_text())
    sess = {"tag": tag, "created": time.strftime("%Y-%m-%d %H:%M"), "n_per_stratum": n_per,
            "strata": strata(tif), "points": sample_strata(tif, n_per), "labels": {}}
    path.write_text(json.dumps(sess, ensure_ascii=False))
    return sess


def load_session(job_dir: Path, tag: str) -> dict | None:
    p = _sess_path(job_dir, tag)
    return json.loads(p.read_text()) if p.exists() else None


_LOCK = threading.Lock()


def save_label(job_dir: Path, tag: str, uid: str, name: str, pid: int, label: str) -> dict:
    """Labels are kept per account (uid), so two logged-in interpreters never overwrite each other."""
    with _LOCK:      # two interpreters saving at the same moment must not lose each other's label
        return _save_label(job_dir, tag, uid, name, pid, label)


def _save_label(job_dir: Path, tag: str, uid: str, name: str, pid: int, label: str) -> dict:
    sess = load_session(job_dir, tag)
    if sess is None:
        raise FileNotFoundError("no session")
    if pid not in {p["pid"] for p in sess["points"]}:
        raise ValueError("unknown point")
    sess.setdefault("names", {})[uid] = name
    sess["labels"].setdefault(uid, {})[str(pid)] = {"label": label, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
    _sess_path(job_dir, tag).write_text(json.dumps(sess, ensure_ascii=False))
    return {"done": len(sess["labels"][uid]), "total": len(sess["points"])}


def public_points(sess: dict) -> list[dict]:
    """Points without the map class (blind interpretation)."""
    return [{"pid": p["pid"], "lon": p["lon"], "lat": p["lat"]} for p in sess["points"]]


def progress(sess: dict, uid: str) -> list[dict]:
    """Who has labelled how much: counts only, never other people's answers (keeps it blind)."""
    n = len(sess["points"])
    return [{"name": sess.get("names", {}).get(k, k), "done": len(v), "total": n, "me": k == uid}
            for k, v in sess["labels"].items()]


def view_for(sess: dict, uid: str) -> dict:
    """What one interpreter may see: the points and their own labels only."""
    return {"points": public_points(sess), "labels": sess["labels"].get(uid, {}), "strata": sess["strata"],
            "progress": progress(sess, uid), "created": sess.get("created")}


def finished(sess: dict, uid: str) -> bool:
    return len(sess["labels"].get(uid, {})) >= len(sess["points"])


def session_results(job_dir: Path, tag: str) -> dict:
    """Per-interpreter accuracy, agreement between every pair, and a consensus reference
    (majority of usable labels; ties and all-unsure points are left out) used for the final estimate."""
    sess = load_session(job_dir, tag)
    if not sess:
        return {}
    names = sess.get("names", {})
    pts = {p["pid"]: p for p in sess["points"]}
    out, rows = {"interpreters": {}}, []
    for who, labs in sess["labels"].items():
        nm = names.get(who, who)
        r, m = [], []
        for pid, v in labs.items():
            code = LABELS.get(v["label"], -1)
            pt = pts[int(pid)]
            rows.append({"interpreter": nm, "pid": int(pid), "lon": pt["lon"], "lat": pt["lat"],
                         "label": v["label"], "map_burned": pt["map"], "map_severity": pt["sev"], "time": v["t"]})
            if code >= 0:
                r.append(code)
                m.append(pt["map"])
        out["interpreters"][nm] = {"labelled": len(labs), "usable": len(r), "simple": simple_accuracy(r, m),
                                   "olofsson": olofsson(r, m, sess["strata"], sess["strata"]["px_ha"]) if r else {}}
    ids = list(sess["labels"])
    pairs = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a, b = sess["labels"][ids[i]], sess["labels"][ids[j]]
            common = [k for k in a if k in b and LABELS[a[k]["label"]] >= 0 and LABELS[b[k]["label"]] >= 0]
            k = cohen_kappa([LABELS[a[c]["label"]] for c in common], [LABELS[b[c]["label"]] for c in common])
            if k:
                pairs.append({"pair": [names.get(ids[i], ids[i]), names.get(ids[j], ids[j])], **k})
    out["pairs"] = pairs
    if pairs:
        out["agreement"] = pairs[0]
    if len(ids) >= 2:
        r, m, dis = [], [], []
        for pid, pt in pts.items():
            votes = [LABELS[sess["labels"][u][str(pid)]["label"]] for u in ids if str(pid) in sess["labels"][u]]
            votes = [v for v in votes if v >= 0]
            if not votes:
                continue
            b1 = sum(votes)
            if b1 * 2 == len(votes):
                dis.append(pid)
                continue
            if 0 < b1 < len(votes):
                dis.append(pid)
            r.append(int(b1 * 2 > len(votes)))
            m.append(pt["map"])
        out["consensus"] = {"n_interpreters": len(ids), "n_used": len(r), "n_disagree": len(dis),
                            "simple": simple_accuracy(r, m),
                            "olofsson": olofsson(r, m, sess["strata"], sess["strata"]["px_ha"]) if r else {}}
    if rows:
        pd.DataFrame(rows).to_csv(job_dir / f"interpretation_{tag}.csv", index=False)
    out["total_points"] = len(sess["points"])
    return out


# ---------------------------------------------------------------- field data
def parse_field(raw: bytes, name: str) -> pd.DataFrame:
    if name.lower().endswith((".geojson", ".json")):
        gj = json.loads(raw)
        rows = [{**f["properties"], "longitude": f["geometry"]["coordinates"][0],
                 "latitude": f["geometry"]["coordinates"][1]} for f in gj["features"]]
        df = pd.DataFrame(rows)
    else:
        df = pd.read_csv(io.BytesIO(raw), encoding="utf-8-sig")
    df.columns = [c.strip().lower() for c in df.columns]
    alias = {"lat": "latitude", "y": "latitude", "lon": "longitude", "lng": "longitude", "x": "longitude",
             "สถานะ": "status", "วันที่": "date"}
    df = df.rename(columns={k: v for k, v in alias.items() if k in df.columns})
    missing = {"latitude", "longitude", "status"} - set(df.columns)
    if missing:
        raise ValueError(f"missing columns: {sorted(missing)}")
    st = df["status"].astype(str).str.strip().str.lower()
    df["ref"] = np.select([st.isin(["burned", "burn", "1", "ไหม้", "yes"]),
                           st.isin(["unburned", "unburn", "0", "ไม่ไหม้", "no"])], [1, 0], -1)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
    return df


def field_results(job_dir: Path, tag: str, df: pd.DataFrame, period: dict | None) -> dict:
    """Compare field plots with the map of one period. Plots dated outside the period
    (pre-fire start .. 60 days after post-fire end) are kept but excluded from the statistics."""
    tif = class_raster(job_dir, tag)
    burn, sev = map_at(tif, df.longitude.values, df.latitude.values)
    d = df.copy()
    d["map_burned"], d["map_severity"] = burn, sev
    d["in_area"] = burn >= 0
    d["in_period"] = True
    if period and "date" in d.columns and d["date"].notna().any():
        lo = pd.Timestamp(period["pre"][0])
        hi = pd.Timestamp(period["post"][1]) + pd.Timedelta(days=60)
        d["in_period"] = d["date"].isna() | d["date"].between(lo, hi)
    use = d[d.in_area & d.in_period & (d.ref >= 0)]
    d.drop(columns=[c for c in ["date"] if c in d]).assign(
        date=df["date"].dt.strftime("%Y-%m-%d") if "date" in df else None).to_csv(
        job_dir / f"field_check_{tag}.csv", index=False)
    return {"n_total": int(len(d)), "n_used": int(len(use)),
            "n_outside_area": int((~d.in_area).sum()), "n_outside_period": int((~d.in_period).sum()),
            "n_unknown_status": int((d.ref < 0).sum()),
            "accuracy": simple_accuracy(use.ref.values, use.map_burned.values),
            "points": d[["latitude", "longitude", "ref", "map_burned"]].round(6).values.tolist()}
