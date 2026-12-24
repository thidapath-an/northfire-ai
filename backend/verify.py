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
    try:     # some Python versions raise instead of returning nothing when the folder is missing
        c = sorted(job_dir.glob(f"severity_class_{tag}_*m.tif"))
    except FileNotFoundError:
        c = []
    if not c:
        have = sorted(p.name for p in job_dir.glob("severity_class_*.tif")) if job_dir.is_dir() else []
        raise FileNotFoundError(f"class raster not found for {tag} (this analysis has: {', '.join(have) or 'none'})")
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


def burned_near(tif: Path, lon, lat, px: int = 1) -> np.ndarray:
    """1 if any pixel within px pixels (3x3 window for px=1) is burned; -1 outside the map.
    Field reports carry positional error (reported at a road or village, GPS error), so a
    one-pixel tolerance is reported next to the strict match."""
    import rasterio
    from rasterio.warp import transform
    with rasterio.open(tif) as src:
        xs, ys = transform("EPSG:4326", src.crs, list(lon), list(lat))
        sev = src.read(1); bur = src.read(2)
        out = []
        for x, y in zip(xs, ys):
            r, c = src.index(x, y)
            if not (0 <= r < src.height and 0 <= c < src.width):
                out.append(-1); continue
            w = bur[max(0, r - px):r + px + 1, max(0, c - px):c + px + 1]
            s = sev[max(0, r - px):r + px + 1, max(0, c - px):c + px + 1]
            out.append(1 if (w == 1).any() else (0 if (s != 255).any() else -2))
    return np.array(out, int)


def map_at(tif: Path, lon, lat) -> tuple[np.ndarray, np.ndarray]:
    import rasterio
    from rasterio.warp import transform
    with rasterio.open(tif) as src:
        xs, ys = transform("EPSG:4326", src.crs, list(lon), list(lat))
        v = np.array([x for x in src.sample(zip(xs, ys), indexes=[1, 2])])
        b = src.bounds
        out = ~((np.asarray(xs) >= b.left) & (np.asarray(xs) <= b.right) &
                (np.asarray(ys) >= b.bottom) & (np.asarray(ys) <= b.top))
    sev, burn = v[:, 0].astype(int), v[:, 1].astype(int)
    sev[out] = 255                     # outside the map is "no data", never "unburned"
    # the burned band stores only burned pixels (others are nodata): where the severity layer has a
    # value, a pixel that is not marked burned is UNBURNED, not "no data" (this was counted as no data)
    burn = np.where((sev != 255) & ~np.isin(burn, (0, 1)), 0, burn)
    ok = (sev != 255) & np.isin(burn, (0, 1))
    # -1 = outside the map extent, -2 = inside it but no value (cloud/smoke, or land masked as not burnable)
    return np.where(ok, burn, np.where(out, -1, -2)).astype(int), sev.astype(int)


# ---------------------------------------------------------------- statistics
def simple_accuracy(ref, pred) -> dict:
    ref, pred = np.asarray(ref, int), np.asarray(pred, int)
    keep = np.isin(ref, (0, 1)) & np.isin(pred, (0, 1))      # never index with a nodata code
    ref, pred = ref[keep], pred[keep]
    cm = np.zeros((2, 2), int)
    for r, p in zip(ref, pred):
        cm[r, p] += 1
    n = cm.sum()
    if n == 0:
        return {}
    oa = np.trace(cm) / n
    pe = (cm.sum(0) * cm.sum(1)).sum() / n ** 2
    kappa = (oa - pe) / (1 - pe) if pe < 1 else None   # one class only: Kappa undefined
    f1 = 2 * cm[1, 1] / max(2 * cm[1, 1] + cm[0, 1] + cm[1, 0], 1)
    return {"n": int(n), "confusion_matrix": cm.tolist(), "overall_accuracy": round(float(oa), 4),
            "kappa": (None if kappa is None or kappa != kappa else round(float(kappa), 4)), "f1_burned": round(float(f1), 4),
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
    ua = p[1, 1] / p[1].sum() if p[1].sum() else None
    pa = p[1, 1] / p[:, 1].sum() if p[:, 1].sum() else None
    # standard errors (Olofsson et al. 2014, eq. 5–7), map class 1 = burned
    nh = {h: int((pred == h).sum()) for h in (0, 1)}
    uh = {h: (p[h, h] / W[h]) if W[h] and nh[h] else 0.0 for h in (0, 1)}   # user's accuracy per map class
    v_oa = sum(W[h] ** 2 * uh[h] * (1 - uh[h]) / (nh[h] - 1) for h in (0, 1) if nh[h] > 1)
    v_ua = (ua * (1 - ua) / (nh[1] - 1)) if ua is not None and nh[1] > 1 else None
    v_pa = None
    if pa is not None and p[:, 1].sum() > 0:
        Nj1 = N[1] * (ref[pred == 1] == 1).mean() if nh[1] else 0.0        # est. ref-burned pixels in map-burned
        Nj0 = N[0] * (ref[pred == 0] == 1).mean() if nh[0] else 0.0        # ... in map-unburned (omission)
        Ndot = Nj1 + Nj0
        if Ndot > 0:
            t1 = (N[1] ** 2) * ((1 - pa) ** 2) * ua * (1 - ua) / (nh[1] - 1) if nh[1] > 1 and ua is not None else 0.0
            q0 = (ref[pred == 0] == 1).mean() if nh[0] else 0.0
            t2 = (pa ** 2) * (N[0] ** 2) * q0 * (1 - q0) / (nh[0] - 1) if nh[0] > 1 else 0.0
            v_pa = (t1 + t2) / Ndot ** 2
    ci = lambda x: None if x is None else round(float(1.96 * np.sqrt(max(x, 0.0))), 4)
    area_tot_ha = tot * px_ha
    est = p[:, 1].sum() * area_tot_ha
    ci_area = 1.96 * np.sqrt(var_k1) * area_tot_ha
    return {"overall_accuracy": round(float(oa), 4), "user_acc_burned": None if ua is None else round(float(ua), 4),
            "producer_acc_burned": None if pa is None else round(float(pa), 4),
            "oa_ci95": ci(v_oa), "ua_ci95": ci(v_ua), "pa_ci95": ci(v_pa), "n": int(len(ref)),
            "mapped_burned_ha": round(N[1] * px_ha, 1),
            "estimated_burned_ha": round(float(est), 1), "ci95_ha": round(float(ci_area), 1),
            "weights": {"burned": round(W[1], 5), "unburned": round(W[0], 5)}}


def cohen_kappa(a, b) -> dict:
    a, b = np.asarray(a, int), np.asarray(b, int)
    if len(a) == 0:
        return {}
    po = (a == b).mean()
    pe = sum((a == k).mean() * (b == k).mean() for k in (0, 1))
    return {"n": int(len(a)), "agreement": round(float(po), 4),
            "kappa": round(float((po - pe) / (1 - pe)), 4) if pe < 1 else None}


def kripp_alpha(units: list[list[int]]) -> float | None:
    """Krippendorff's alpha, nominal data: agreement among any number of coders, each unit
    rated by >= 2 of them (missing ratings allowed). 1 = perfect, 0 = chance; >= 0.8 reliable,
    0.667–0.8 tentative (Krippendorff 2004)."""
    units = [u for u in units if len(u) >= 2]
    if not units:
        return None
    cats = sorted({x for u in units for x in u})
    o = {(a, b): 0.0 for a in cats for b in cats}          # coincidence matrix
    for u in units:
        m = len(u)
        for i, a in enumerate(u):
            for j, b in enumerate(u):
                if i != j:
                    o[(a, b)] += 1.0 / (m - 1)
    n_c = {c: sum(o[(c, k)] for k in cats) for c in cats}
    n = sum(n_c.values())
    if n <= 1:
        return None
    d_o = sum(o[(a, b)] for a in cats for b in cats if a != b) / n
    d_e = sum(n_c[a] * n_c[b] for a in cats for b in cats if a != b) / (n * (n - 1))
    return None if d_e == 0 else round(float(1 - d_o / d_e), 4)


# ---------------------------------------------------------------- interpretation sessions
def _sess_path(job_dir: Path, tag: str) -> Path:
    return job_dir / f"interpretation_{tag}.json"


def new_round(job_dir: Path, tag: str, n_per: int, by: str) -> dict:
    """Start a fresh interpretation round (e.g. after the interpreters agreed on the rules).
    The current round is archived with its scores so both can be reported; the new round
    gets new random points and point ids that never clash with earlier rounds."""
    with _LOCK:
        path = _sess_path(job_dir, tag)
        old = json.loads(path.read_text()) if path.exists() else None
        k = (old or {}).get("round", 1)
        hist = (old or {}).get("history", [])
        if old:
            try:
                r = session_results(job_dir, tag)
                summ = {"round": k, "closed": time.strftime("%Y-%m-%d %H:%M"), "by": by,
                        "n_points": len(old["points"]), "pairs": r.get("pairs", []),
                        "consensus": {x: (r.get("consensus") or {}).get(x) for x in ("simple", "n_used", "n_disputed")}}
            except Exception:  # noqa: BLE001
                summ = {"round": k, "closed": time.strftime("%Y-%m-%d %H:%M"), "by": by}
            (job_dir / f"interpretation_{tag}_round{k}.json").write_text(json.dumps(old, ensure_ascii=False))
            hist = hist + [summ]
        tif = class_raster(job_dir, tag)
        pts = sample_strata(tif, n_per, seed=11 + k)
        for p in pts:
            p["pid"] += 100000 * k            # ids unique across rounds (reference library keys use them)
        sess = {"tag": tag, "round": k + 1, "history": hist, "created": time.strftime("%Y-%m-%d %H:%M"),
                "n_per_stratum": n_per, "strata": strata(tif), "points": pts, "labels": {}}
        path.write_text(json.dumps(sess, ensure_ascii=False))
        return sess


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
    if label == "clear":                     # interpreter withdraws an answer
        sess["labels"].setdefault(uid, {}).pop(str(pid), None)
    else:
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
            "progress": progress(sess, uid), "created": sess.get("created"), "round": sess.get("round", 1)}


def finished(sess: dict, uid: str) -> bool:
    return len(sess["labels"].get(uid, {})) >= len(sess["points"])


def disagreements(sess: dict) -> list[dict]:
    """Points where interpreters gave different usable answers (or one said unsure), not yet agreed."""
    names, res, out = sess.get("names", {}), sess.get("resolved", {}), []
    ids = list(sess["labels"])
    if len(ids) < 2:
        return []
    for p in sess["points"]:
        k = str(p["pid"])
        ans = {names.get(u, u): sess["labels"][u][k]["label"] for u in ids if k in sess["labels"][u]}
        if len(ans) < 2 or len(set(ans.values())) == 1:
            continue
        out.append({"pid": p["pid"], "lat": p["lat"], "lon": p["lon"], "answers": ans,
                    "resolved": res.get(k)})
    return out


def resolve(job_dir: Path, tag: str, pid: int, label: str, uid: str, name: str, note: str = "") -> dict:
    with _LOCK:
        sess = load_session(job_dir, tag)
        if sess is None:
            raise FileNotFoundError("no session")
        res = sess.setdefault("resolved", {})
        if label == "clear":
            res.pop(str(pid), None)
        else:
            res[str(pid)] = {"label": label, "by": name, "uid": uid, "note": note[:300],
                             "t": time.strftime("%Y-%m-%d %H:%M:%S")}
        _sess_path(job_dir, tag).write_text(json.dumps(sess, ensure_ascii=False))
        return {"resolved": len(res)}


def session_results(job_dir: Path, tag: str, library: list | None = None) -> dict:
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
    # reliability across all interpreters (2 or more), and each interpreter against the majority of the others
    units = []
    for pid in pts:
        u = [LABELS[sess["labels"][w][str(pid)]["label"]] for w in ids if str(pid) in sess["labels"][w]]
        units.append([x for x in u if x >= 0])
    ks = [p["kappa"] for p in pairs if p.get("kappa") is not None]
    out["reliability"] = {"n_interpreters": len(ids), "alpha": kripp_alpha(units),
                          "n_units": sum(1 for u in units if len(u) >= 2),
                          "mean_pair_kappa": round(float(np.mean(ks)), 4) if ks else None,
                          "min_pair_kappa": round(float(np.min(ks)), 4) if ks else None}
    if len(ids) >= 3:
        loo = {}
        for w in ids:
            a, b = [], []
            for pid in pts:
                mine = sess["labels"][w].get(str(pid))
                if not mine or LABELS[mine["label"]] < 0:
                    continue
                others = [LABELS[sess["labels"][o][str(pid)]["label"]] for o in ids if o != w and str(pid) in sess["labels"][o]]
                others = [x for x in others if x >= 0]
                if len(others) < 2 or sum(others) * 2 == len(others):
                    continue
                a.append(LABELS[mine["label"]]); b.append(int(sum(others) * 2 > len(others)))
            loo[names.get(w, w)] = cohen_kappa(a, b)
        out["reliability"]["vs_others"] = loo
    if len(ids) >= 2:
        r, m, dis = [], [], []
        resolved = sess.get("resolved", {})
        for pid, pt in pts.items():
            rv = resolved.get(str(pid))
            if rv:                                 # agreed together in the review of disagreements
                if LABELS.get(rv["label"], -1) >= 0:
                    r.append(LABELS[rv["label"]])
                    m.append(pt["map"])
                continue
            votes = [LABELS[sess["labels"][u][str(pid)]["label"]] for u in ids if str(pid) in sess["labels"][u]]
            votes = [v for v in votes if v >= 0]
            if len(votes) < 2:                     # one opinion is not a consensus
                continue
            b1 = sum(votes)
            if b1 * 2 == len(votes):
                dis.append(pid)
                continue
            if 0 < b1 < len(votes):
                dis.append(pid)
            r.append(int(b1 * 2 > len(votes)))
            m.append(pt["map"])
        n_dis_all = len(disagreements(sess))
        out["consensus"] = {"n_interpreters": len(ids), "n_used": len(r), "n_disagree": len(dis),
                            "n_disputed": n_dis_all, "n_resolved": len(resolved), "n_to_review": sum(1 for x in disagreements(sess) if not x["resolved"]),
                            "simple": simple_accuracy(r, m),
                            "olofsson": olofsson(r, m, sess["strata"], sess["strata"]["px_ha"]) if r else {}}
    if rows:
        pd.DataFrame(rows).to_csv(job_dir / f"interpretation_{tag}.csv", index=False)
    out["total_points"] = len(sess["points"])
    out["round"] = sess.get("round", 1)
    out["history"] = sess.get("history", [])
    if library:
        # Earlier answers for the same period from other analyses, scored against THIS map.
        # Not drawn from this map's strata, so only simple accuracy and Kappa (no area weighting).
        tif = class_raster(job_dir, tag)
        burn, _ = map_at(tif, [p["lon"] for p in library], [p["lat"] for p in library])
        r = [p["burned"] for p, b in zip(library, burn) if b in (0, 1)]
        m = [int(b) for b in burn if b in (0, 1)]
        out["library"] = {"n_points": len(library), "n_used": len(r), "simple": simple_accuracy(r, m) if r else {}}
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


def field_results(job_dir: Path, tag: str, df: pd.DataFrame, period: dict | None, block_km: float | None = None) -> dict:
    """Compare field plots with the map of one period. Plots dated outside the period
    (end of the pre-fire images .. day before the post-fire images) are kept but excluded from the statistics."""
    tif = class_raster(job_dir, tag)
    burn, sev = map_at(tif, df.longitude.values, df.latitude.values)
    d = df.copy()
    d["map_burned"], d["map_severity"] = burn, sev
    d["map_burned_90m"] = burned_near(tif, df.longitude.values, df.latitude.values, 1)
    d["in_area"] = burn >= 0
    d["in_period"] = True
    if period and "date" in d.columns and d["date"].notna().any():
        # a report dated by the fire itself counts for this map only if the fire happened after the
        # pre-fire images and by the end of the post-fire images (so the scar is new in this period)
        lo = pd.Timestamp(period["pre"][1])
        hi = pd.Timestamp(period["post"][0]) - pd.Timedelta(days=1)   # before the post-fire images start
        d["in_period"] = d["date"].isna() | d["date"].between(lo, hi)
    use = d[d.in_area & d.in_period & (d.ref >= 0)]
    # records of this period in the field TRAINING blocks taught the models; only the test blocks
    # (same deterministic grid as the run, block = that period's autocorrelation range) are independent
    extra = {}
    if block_km:
        import cv as CV
        d["field_test"] = CV.hold_blocks(d.longitude.values, d.latitude.values, float(block_km), 0.4)
        ut = use[d.loc[use.index, "field_test"]]
        extra = {"block_km": float(block_km), "n_test": int(len(ut)), "n_train_used": int(len(use) - len(ut)),
                 "accuracy_test": simple_accuracy(ut.ref.values, ut.map_burned.values),
                 "accuracy_90m_test": simple_accuracy(ut.ref.values, ut.map_burned_90m.clip(lower=0).values)}
    d.drop(columns=[c for c in ["date"] if c in d]).assign(
        date=df["date"].dt.strftime("%Y-%m-%d") if "date" in df else None).to_csv(
        job_dir / f"field_check_{tag}.csv", index=False)
    try:
        import rasterio
        with rasterio.open(tif) as src:
            extra["pixel_m"] = int(round(abs(src.res[0])))
    except Exception:  # noqa: BLE001
        pass
    return {**extra, "n_total": int(len(d)), "n_used": int(len(use)),
            "window": [str(lo.date()), str(hi.date())] if period and "date" in d.columns else None,
            "n_outside_area": int((~d.in_area).sum()), "n_outside_period": int((~d.in_period).sum()),
            "n_period": int(d.in_period.sum()),
            "n_period_outside_map": int((d.in_period & (d.map_burned == -1)).sum()),
            "n_period_nodata": int((d.in_period & (d.map_burned == -2)).sum()),
            "n_unknown_status": int((d.ref < 0).sum()),
            "accuracy": simple_accuracy(use.ref.values, use.map_burned.values),
            "accuracy_90m": simple_accuracy(use.ref.values, use.map_burned_90m.clip(lower=0).values),
            "points": [[round(float(a), 6), round(float(b), 6), int(c), int(m), int(ip),
                (dt.strftime("%Y-%m-%d") if hasattr(dt, "strftime") and dt == dt else ""), int(m9)]
               for a, b, c, m, ip, dt, m9 in zip(d.latitude, d.longitude, d.ref, d.map_burned, d.in_period,
                                                  d["date"] if "date" in d else [None] * len(d), d.map_burned_90m)]}
