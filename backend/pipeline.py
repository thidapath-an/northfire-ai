"""Background job: runs one analysis request end to end and writes a result package."""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import ee
import numpy as np
import pandas as pd

import admin as AD
import config as C
import supa
import gee_engine as G
import hotspots as H
import cv as CV
import prior as PR
import store

JOBS_DIR = Path(__file__).parent / "jobs"
JOBS_DIR.mkdir(exist_ok=True)


@dataclass
class Job:
    id: str
    params: dict
    status: str = "queued"          # queued | running | done | error
    progress: float = 0.0
    log: list = field(default_factory=list)
    result: dict = field(default_factory=dict)
    created: float = field(default_factory=time.time)
    stage: str = "queued"
    ee_images: dict = field(default_factory=dict)

    @property
    def dir(self) -> Path:
        d = JOBS_DIR / self.id
        d.mkdir(exist_ok=True)
        return d

    def __setattr__(self, k, v):
        if k == "stage" and getattr(self, "stage", None) not in (None, v):
            now = time.time()
            t0 = self.__dict__.get("_t_stage", now)
            self.__dict__["log"].append(time.strftime("%H:%M:%S") + f"  ⏱ {self.__dict__['stage']}: {now - t0:.0f} s")
            self.__dict__["_t_stage"] = now
        elif k == "stage":
            self.__dict__["_t_stage"] = time.time()
        object.__setattr__(self, k, v)

    def say(self, msg: str):
        self.log.append(f"{time.strftime('%H:%M:%S')}  {msg}")
        self.__dict__["_last"] = time.time()
        print(f"[job {self.id[:6]}] {msg}", flush=True)       # also in the Terminal window


def _watchdog(job: "Job", tid: int):
    """If a run is silent for 3 minutes, write where it is waiting (file:line) into the log,
    so a stuck step names itself instead of the page just sitting still."""
    import sys
    import traceback as tb
    while job.status == "running":
        time.sleep(30)
        last = job.__dict__.get("_last", time.time())
        if time.time() - last > 180 and job.status == "running":
            fr = sys._current_frames().get(tid)
            where = " ← ".join(f"{Path(f.filename).name}:{f.lineno} {f.name}"
                               for f in tb.extract_stack(fr)[-4:][::-1]) if fr else "?"
            job.say(f"⏳ still working on '{job.stage}' ({int(time.time() - last)} s silent) at {where}")


JOBS: dict[str, Job] = {}


def ensure_local(job, tag: str | None = None) -> bool:
    """A finished job's map files must be on this machine for map work (interpretation, field checks).
    They can be missing when the job ran on another server, or on Cloud Run after a restart or on
    another instance; then they are fetched back from cloud storage (if the job was saved). With a
    tag, only that period's files are fetched."""
    d = job.dir
    pat = f"severity_class_{tag}_" if tag else "severity_class_"
    have = lambda: d.is_dir() and any(f.name.startswith(pat) and f.suffix == ".tif" for f in d.iterdir())
    if have():
        return True
    print(f"[job {job.id}] map files {pat}* missing in {d}; fetching from storage", flush=True)
    try:
        store.pull(job.id, d, only=(lambda n: (tag is None or tag in n) and not n.endswith(".zip")))
    except Exception as e:  # noqa: BLE001
        print(f"[job {job.id}] could not restore files from storage: {e}", flush=True)
    d.mkdir(parents=True, exist_ok=True)
    return have()


def get_job(job_id: str):
    """In-memory job, or a finished job restored from disk after a server restart."""
    if job_id in JOBS:
        j = JOBS[job_id]
        if j.status == "done" and not j.dir.is_dir():      # folder gone: bring it back
            ensure_local(j)
        return j
    d = JOBS_DIR / job_id
    if not job_id.isalnum():
        return None
    if not (d / "result.json").exists():
        try:
            store.pull(job_id, d)       # Cloud Run instance was replaced: fetch from storage
        except Exception:  # noqa: BLE001
            return None
    if (d / "result.json").exists():
        job = Job(id=job_id, params=json.loads((d / "params.json").read_text()) if (d / "params.json").exists() else {})
        job.status, job.stage, job.progress = "done", "done", 1.0
        job.result = finite(json.loads((d / "result.json").read_text()))
        job.log = ["restored from disk"]
        JOBS[job_id] = job
        return job
    return None


_INDEX: dict = {}


def finite(o):
    """NaN / inf are not valid JSON: a single NaN (e.g. Kappa with one class only) made every
    status request fail, so the page stayed at 87% although the run had finished."""
    import math as _m
    if isinstance(o, float):
        return o if _m.isfinite(o) else None
    if isinstance(o, dict):
        return {k: finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [finite(v) for v in o]
    try:
        import numpy as _np
        if isinstance(o, _np.floating):
            return finite(float(o))
        if isinstance(o, _np.integer):
            return int(o)
    except Exception:  # noqa: BLE001
        pass
    return o


def summary_of(job) -> dict:
    p = job.params
    return {"id": job.id, "saved": job.result.get("saved") is True, "created": p.get("created") or job.result.get("created", ""),
            "owner_name": p.get("owner_name") or "", "provinces": p.get("provinces", []),
            "years": [p.get("year_from"), p.get("year_to")], "mode": p.get("mode"),
            "periods": sorted({f"{a['year']}_{a['period']}" for a in job.result.get("area", [])})}


def write_summary(job):
    d = job.dir
    sm = summary_of(job)
    (d / "summary.json").write_text(json.dumps(sm, ensure_ascii=False))
    if C.ENABLED:
        supa.storage_put(store.BUCKET, f"_index/{job.id}.json", json.dumps(sm, ensure_ascii=False).encode(),
                         "application/json")
    _INDEX[job.id] = sm


def save_to_cloud(job) -> None:
    """Copy one finished analysis to cloud storage (on request), then list it for every user."""
    job.result["saved"] = "saving"
    t0 = time.time()
    try:
        store.push_dir(job.id, job.dir)
        job.result["saved"] = True
        (job.dir / "result.json").write_text(json.dumps(job.result, ensure_ascii=False, default=str))
        store.push(job.id, job.dir / "result.json")
        write_summary(job)
        job.say(f"Saved to cloud storage ({time.time() - t0:.0f} s)")
    except Exception as e:  # noqa: BLE001
        job.result["saved"] = False
        job.say(f"Cloud save failed: {e}")


def list_jobs() -> list[dict]:
    if C.ENABLED:
        try:
            for n in supa.storage_list(store.BUCKET, "_index/"):
                jid = n[:-5]
                if n.endswith(".json") and jid not in _INDEX:
                    _INDEX[jid] = json.loads(supa.storage_get(store.BUCKET, f"_index/{n}"))
        except Exception:  # noqa: BLE001
            pass
    for f in JOBS_DIR.glob("*/summary.json"):
        if f.parent.name not in _INDEX:
            try:
                _INDEX[f.parent.name] = json.loads(f.read_text())
            except Exception:  # noqa: BLE001
                pass
    return sorted(_INDEX.values(), key=lambda x: x.get("created", ""), reverse=True)[:100]


def periods_for(year: int, mode: str, p: dict) -> list[dict]:
    """Date windows. Season = whole dry season; monthly = the chosen months (Jan–May; Feb–Apr by default, as in the IJG study)."""
    y = year
    if mode == "monthly":
        def win(m):            # month m of season year y: pre = last 12 days before, post = first 15 days after
            s = pd.Timestamp(year=y, month=m, day=1)
            e = s + pd.offsets.MonthBegin(1)
            f = lambda t: t.strftime("%Y-%m-%d")
            return {"pre": [f(s - pd.Timedelta(days=12)), f(s)], "post": [f(e), f(e + pd.Timedelta(days=15))]}
        allm = [{"id": k, **win(i + 1)} for i, k in enumerate(["Jan", "Feb", "Mar", "Apr", "May"])]
        want = p.get("months") or ["Feb", "Mar", "Apr"]
        return [m for m in allm if m["id"] in want]
    pre_s, pre_e = p.get("pre_window", ["12-15", "01-31"])
    post_s, post_e = p.get("post_window", ["04-20", "05-15"])
    pre_y = y - 1 if pre_s > pre_e or pre_s >= "07-01" else y
    return [{"id": "Season", "pre": [f"{pre_y}-{pre_s}", f"{y}-{pre_e}"],
             "post": [f"{y}-{post_s}", f"{y}-{post_e}"]}]


MIN_SHARE_X = 0.25   # a model map below a quarter of the visible-scar share is rejected (R41)
# Label and plausibility rules (see the method note in the accuracy tab)
RBR_SCAR = 0.10        # a "burned" training point must show at least low-severity change in the image
RBR_CLEAR = 0.05       # an "unburned" training point: no hotspot within 1 km in the period AND no visible change
RBR_FLOOR = 0.10       # the calibrated RBR threshold may not drop below this (noise level)
MAX_SHARE_ABS = 0.40   # a model whose map would call more than this share of the area burned ...
MAX_SHARE_X = 3.0      # ... and more than 3x the visible-scar share is rejected for the map


def _match_unburned(pts: pd.DataFrame, col: str) -> pd.Series:
    """Keep unburned points in the same land cover, elevation band and 5-season fire-history class as
    the burned ones (covariate matching), so the models learn the scar and not 'hills versus lowland'
    or 'fire-prone versus never-burned'. Within each (LC, 200 m band) stratum at
    most as many unburned as burned points are kept (at least 2, so no stratum is empty)."""
    lab = pts[col].copy()
    if "LC" not in pts or "ELEV" not in pts:
        return lab
    band = (pts.ELEV.fillna(0) // 200).astype(int).astype(str) + "_" + pts.LC.fillna(-1).astype(int).astype(str)
    if "FIREHIST" in pts:  # 0 = no fire in 5 seasons, 1 = 1–2 seasons, 2 = 3+ (fire-prone)
        band = band + "_h" + pd.cut(pts.FIREHIST.fillna(0), [-1, 0, 2, 99], labels=["0", "1", "2"]).astype(str)
    b_cnt = band[lab == 1].value_counts()
    rng = np.random.default_rng(3)
    for s, idx in band[lab == 0].groupby(band[lab == 0]).groups.items():
        keep = max(2, int(b_cnt.get(s, 0)))
        if s not in b_cnt.index:
            keep = 0                       # no burned point at all in this land/elevation: drop
        idx = list(idx)
        if len(idx) > keep:
            drop = rng.choice(idx, len(idx) - keep, replace=False)
            lab.loc[drop] = np.nan
    return lab


def _balance(pts, before, after) -> dict:
    """Standardised mean difference (burned vs unburned) of landscape covariates before and after
    matching; |SMD| < 0.25 is the usual bar for 'balanced' (Stuart 2010)."""
    out = {}
    for c in ("ELEV", "SLOPE", "NDVIpre", "FIREHIST"):
        if c not in pts:
            continue
        row = {}
        for k, lab in (("before", before), ("after", pts[after])):
            a, b = pts.loc[lab == 1, c].dropna(), pts.loc[lab == 0, c].dropna()
            sd = np.sqrt((a.var() + b.var()) / 2) if len(a) > 1 and len(b) > 1 else np.nan
            row[k] = round(float((a.mean() - b.mean()) / sd), 2) if sd and sd == sd and sd > 0 else None
        out[c] = row
    out["n_unburned"] = {"before": int((before == 0).sum()), "after": int((pts[after] == 0).sum())}
    if "FIREHIST" in pts:
        u = pts.loc[pts[after] == 0, "FIREHIST"].dropna()
        out["unburned_history"] = {"never": int((u == 0).sum()), "some": int(((u > 0) & (u <= 2)).sum()),
                                   "prone": int((u > 2).sum())}
    return out


def _load_field(job, prov_gj, years) -> pd.DataFrame:
    """Field records stored in the system for the study area and seasons (empty if none)."""
    empty = pd.DataFrame(columns=["latitude", "longitude", "date", "ref"])
    if not C.ENABLED:
        return empty
    try:
        import plots as PL
        from shapely.geometry import Point, shape
        from shapely.ops import unary_union
        from shapely.prepared import prep
        df = PL.to_frame(PL.query(f"{min(years) - 1}-10-01", f"{max(years)}-12-31"))
        if df.empty:
            job.say("Field records: none stored for this area/season yet")
            return empty
        u = prep(unary_union([shape(f["geometry"]) for f in prov_gj["features"]]))
        inside = np.array([u.contains(Point(x, y)) for x, y in zip(df.longitude, df.latitude)], dtype=bool)
        df = df[inside & df.ref.isin([0, 1]).to_numpy()]
        job.say(f"Field records in the study area: {len(df)} (burned {int(df.ref.sum())})")
        job.result["field_records"] = int(len(df))
        return df.reset_index(drop=True)
    except Exception as e:  # noqa: BLE001
        job.say(f"Field records skipped: {e}")
        return empty


def _library_for_period(job, tag, prov_gj, img_pts):
    """Answers from earlier image interpretations of the same period (any job), inside the study area.
    Only consensus answers (2+ interpreters, or agreed in review). Train/valid blocks of the library's
    own 5 km split join training; its test blocks are kept apart as an extra independent check."""
    none = pd.DataFrame()
    try:
        import refpoints as RP
        from shapely.geometry import Point, shape
        from shapely.ops import unary_union
        from shapely.prepared import prep
        rows = [r for r in RP.consensus(RP.query(tag=tag)) if r["n_interpreters"] >= 2 or r["reviewed"]]
        if not rows:
            return none, none
        u = prep(unary_union([shape(f["geometry"]) for f in prov_gj["features"]]))
        rows = [r for r in rows if u.contains(Point(r["lon"], r["lat"]))]
        if not rows:
            return none, none
        ev = pd.DataFrame(G.eval_points(img_pts, [(r["lon"], r["lat"]) for r in rows]))
        if not len(ev):
            return none, none
        ev = ev.dropna(subset=G.MFEAT)
        ev["ref"] = [rows[int(i)]["burned"] for i in ev.pid]
        ev["source"] = "interpretation"
        test = np.array([RP.split_of(rows[int(i)]["lat"], rows[int(i)]["lon"]) == "test" for i in ev.pid])
        job.say(f"[{tag}] interpreted reference library: {len(ev)} points "
                f"({int((~test).sum())} train / {int(test.sum())} test)")
        return ev[~test].reset_index(drop=True), ev[test].reset_index(drop=True)
    except Exception as e:  # noqa: BLE001
        job.say(f"[{tag}] reference library skipped: {e}")
        return none, none


def _temporal_validation(job) -> dict | None:
    """Leave-one-year-out (R25): train every model on the clean labels of all other fire seasons and
    test on this season's hotspot-only labels. Shows whether a model carries over to a year it never saw."""
    if not getattr(job, "_loyo", None):
        return None
    allp = pd.concat(job._loyo, ignore_index=True)
    years = sorted(allp.year.unique())
    if len(years) < 2:
        return None
    out = {"years": [int(y) for y in years], "by_year": {}, "pooled": {}}
    pooled = {m: ([], []) for m in G.MODELS}
    for yv in years:
        tr = allp[(allp.year != yv) & allp.ref_clean.notna()]
        te = allp[(allp.year == yv) & allp.ref_test.notna()]
        if len(tr) < 40 or tr.ref_clean.nunique() < 2 or len(te) < 20 or te.ref_test.nunique() < 2:
            continue
        job.say(f"Leave-one-year-out: test {yv} ({len(te)} points), train on other years ({len(tr)})")
        res = CV.fit_predict(tr, tr.ref_clean.astype(int).values, te, G.MFEAT)   # local: no GEE quota
        if not res:
            continue
        out["by_year"][str(int(yv))] = {}
        for m, pred in res.items():
            out["by_year"][str(int(yv))][m] = H.accuracy(te.ref_test.astype(int).values, np.array(pred))
            pooled[m][0].extend(te.ref_test.astype(int).tolist()); pooled[m][1].extend(pred)
    for m, (r, q) in pooled.items():
        if r:
            out["pooled"][m] = H.accuracy(np.array(r), np.array(q))
    return out if out["by_year"] else None


def _in_provinces(prov_gj, names, lon, lat) -> np.ndarray:
    """True where (lon, lat) falls inside one of the named provinces (transfer test, R43)."""
    from shapely.geometry import shape, Point
    from shapely.ops import unary_union
    from shapely.prepared import prep
    feats = [f for f in prov_gj["features"]
             if (f["properties"].get("province") or f["properties"].get("name") or f["properties"].get("shapeName")) in names]
    if not feats:
        return np.zeros(len(lon), bool)
    u = prep(unary_union([shape(f["geometry"]) for f in feats]))
    return np.array([u.contains(Point(float(x), float(y))) for x, y in zip(lon, lat)])


def _field_block_test(lon, lat, size_km: float = 5.0) -> np.ndarray:
    """Deterministic block split on a grid as wide as the autocorrelation range: ~40% of blocks are test."""
    return CV.hold_blocks(lon, lat, size_km, 0.4)


def _field_for_period(job, tag, field_all, per, img_pts, block_km: float = 5.0):
    """Field records dated after the pre-fire images and by the end of the post-fire images,
    read at the image stack; split into (train, test) by blocks of the autocorrelation range."""
    none = pd.DataFrame()
    if field_all is None or not len(field_all):
        return none, none
    lo, hi = pd.Timestamp(per["pre"][1]), pd.Timestamp(per["post"][0])
    f = field_all[field_all["date"].between(lo, hi)].reset_index(drop=True)
    if not len(f):
        return none, none
    try:
        ev = pd.DataFrame(G.eval_points(img_pts, list(zip(f.longitude, f.latitude))))
        if not len(ev):
            return none, none
        ev = ev.dropna(subset=G.MFEAT)
        ev["ref"] = f.ref.values[ev.pid.astype(int).values]
        ev["rec_id"] = (f["id"].astype(str).values if "id" in f else np.arange(len(f)).astype(str))[ev.pid.astype(int).values]
        ev["rec_date"] = pd.to_datetime(f["date"]).dt.strftime("%Y-%m-%d").values[ev.pid.astype(int).values]
        ev["source"] = "field"
        tp = job.params.get("test_provinces") or []
        if tp:   # transfer test (R43): every report in the held-out provinces is test, the rest train
            test = _in_provinces(job._prov_gj, tp, ev.lon.values, ev.lat.values)
        else:
            test = _field_block_test(ev.lon.values, ev.lat.values, block_km)
        job.say(f"[{tag}] field records this period: {len(ev)} usable "
                f"({int((~test).sum())} train / {int(test.sum())} test, split by {block_km:.1f} km blocks)")
        return ev[~test].reset_index(drop=True), ev[test].reset_index(drop=True)
    except Exception as e:  # noqa: BLE001
        job.say(f"[{tag}] field records skipped: {e}")
        return none, none


def run(job: Job, firms_files: list[bytes]):
    p = job.params
    # stricter labels keep fewer points, so sample more (reading points is cheap)
    p["n_valid"] = max(int(p.get("n_valid") or 0), 600)
    job._loyo = []          # labelled points of every period, for the leave-one-year-out test
    try:
        job.status = "running"
        threading.Thread(target=_watchdog, args=(job, threading.get_ident()), daemon=True).start()
        job.stage = "connect"
        G.init_ee()
        names = p["provinces"]
        prov_fc = G.provinces_fc(names)
        aoi = prov_fc.geometry().dissolve(100)
        job.say(f"AOI: {len(names)} province(s)")
        prov_gj = G.province_geojson(names)
        job._prov_gj = prov_gj
        (job.dir / "provinces.geojson").write_text(json.dumps(prov_gj))
        job.result["provinces_geojson"] = "provinces.geojson"
        job.result["boundary_source"] = G.boundary_label()
        job.say(f"Boundaries: {G.boundary_label()}")
        job.result["province_area_ha"] = {f["properties"]["province"]: f["properties"]["area_ha"]
                                          for f in prov_gj["features"]}

        # ---- district / sub-district boundaries (for finer summaries)
        units = {}
        levels = p.get("admin_levels", ["district"])
        if "district" in levels:
            job.stage = "admin"
            import boundaries as BD
            if BD.available():      # one consistent official source for all three levels
                dist = BD.subset(2, names)
                units["district"] = (dist, ["province", "district"], BD.LABEL)
                job.say(f"Districts: {len(dist['features'])} ({BD.LABEL})")
                dist = None
                lab = BD.LABEL
            elif G._derived():   # districts from the same set the provinces were built from
                dist = {"type": "FeatureCollection", "features": [
                    {**f, "properties": {**f["properties"]}} for f in G._derived()["adm2"]["features"]
                    if f["properties"]["province"] in names]}
                units["district"] = (dist, ["province", "district"], G.boundary_label())
                job.say(f"Districts: {len(dist['features'])} ({G.boundary_label()})")
                dist, lab = None, G.boundary_label()
            else:
                dist, lab = G.admin_units("district", aoi)
            if dist and not BD.available() and not G._derived():
                dist = AD.attach_parent(dist, prov_gj, ["province"])
                for f in dist["features"]:
                    f["properties"]["district"] = f["properties"].pop("name")
                units["district"] = (dist, ["province", "district"], lab)
                job.say(f"Districts: {len(dist['features'])} ({lab})")
            elif not BD.available() and not G._derived():
                job.say("District boundaries not available")
            if "district" not in levels:
                units.pop("district", None)
        for lvl, (gj, _, lab) in units.items():
            (job.dir / f"{lvl}s.geojson").write_text(json.dumps(gj))
        job.result["admin_levels"] = {lvl: {"file": f"{lvl}s.geojson", "source": lab, "n": len(gj["features"])}
                                      for lvl, (gj, _, lab) in units.items()}
        unit_rows = {lvl: [] for lvl in units}

        job.stage = "hotspots"
        hs = None
        if not firms_files and p.get("auto_firms", True):
            import firms as FI
            if FI.enabled():
                job.say("Fetching VIIRS hotspots from NASA FIRMS (no file uploaded)")
                try:
                    from shapely.geometry import shape as _sh
                    from shapely.ops import unary_union as _uu
                    bb = _uu([_sh(f["geometry"]) for f in prov_gj["features"]]).bounds
                    bb = (bb[0] - .05, bb[1] - .05, bb[2] + .05, bb[3] + .05)
                    firms_files = [FI.season_csv(bb, p["year_from"], p["year_to"],
                                                 tuple(sorted(set(p.get("firms_sats") or ()) | {"NOAA21"})) if p.get("firms_sats") else FI.DEFAULT_SATS, job.say)]
                    job.result["hotspot_source"] = "NASA FIRMS API"
                    if not firms_files or firms_files[0].count(b"\n") <= 1:
                        job.result["hotspot_error"] = "NASA FIRMS returned no hotspots for this area and season"
                        job.say("⚠️ " + job.result["hotspot_error"])
                except Exception as e:  # noqa: BLE001
                    job.result["hotspot_error"] = f"NASA FIRMS: {e}"
                    job.say(f"⚠️ NASA FIRMS fetch failed: {e}")
                    firms_files = []
            else:
                job.result["hotspot_error"] = "FIRMS_MAP_KEY not set on the server"
                job.say("⚠️ FIRMS_MAP_KEY not set: cannot fetch hotspots automatically")
        if firms_files:
            raw = H.assign_province(H.load_firms(firms_files, p["viirs_conf"]), prov_gj)
            hs = H.filter_seasons(raw, p["year_from"], p["year_to"])
            H.monthly_counts(hs).to_csv(job.dir / "hotspots_by_province_month.csv", index=False)
            hs[["latitude", "longitude", "acq_date", "province"] +
               [c for c in ["confidence", "frp", "satellite"] if c in hs]].to_csv(
                job.dir / "hotspots_points.csv", index=False)
            job.say(f"VIIRS hotspots in selected seasons: {len(hs):,}")
            # ---- Fire Event Database (shared by every module) + event-level split
            if len(hs):
                job.stage = "events"
                try:
                    import events as EV
                    dist_gj = units["district"][0] if "district" in units else None
                    ev, ev_gj = EV.build(hs, prov_gj, dist_gj)
                    ev.to_csv(job.dir / "fire_events.csv", index=False)
                    (job.dir / "fire_events.geojson").write_text(json.dumps(ev_gj, ensure_ascii=False))
                    job.result["events"] = {**EV.summary(ev), "file": "fire_events.geojson"}
                    job.say(f"Fire events: {len(ev):,} (train/valid/test = "
                            f"{job.result['events']['by_split']})")
                except Exception as e:  # noqa: BLE001
                    job.say(f"Fire event database skipped: {e}")
        else:
            job.say("No FIRMS file: hotspot statistics and accuracy are skipped")

        years = list(range(p["year_from"], p["year_to"] + 1))
        tasks = [(y, per) for y in years for per in periods_for(y, p["mode"], p)]
        # ---- field records already in the system (phone app + imported ฟป.1 reports), loaded once.
        # They enter each period twice, never mixed: ~60% of 5 km blocks help train the models,
        # the other blocks are kept aside as an independent field test.
        field_all = _load_field(job, prov_gj, years)
        area_rows, metrics, layers, labels = [], [], [], []
        sev_vis = {"min": 0, "max": 6, "palette": G.SEV_PALETTE}
        rbr_vis = {"min": -0.1, "max": 0.7, "palette": ["2c7bb6", "ffffbf", "fdae61", "d7191c"]}

        for k, (y, per) in enumerate(tasks):
            base, span = k / len(tasks), 1 / len(tasks)
            job.progress = base
            sensor = G.pick_sensor(p["sensor"], y)
            tag = f"{y}_{per['id']}"
            job.stage = "rbr"
            job.say(f"[{tag}] RBR with {sensor}"
                    + (" + phenology offset" if p["phenology_fix"] else ""))
            stack, sev, near, nimg, imgs = G.build_period(aoi, sensor, per["pre"], per["post"],
                                                    p["cloud_th"], p["phenology_fix"])
            info = nimg.getInfo()
            if info["n_pre"] == 0 or info["n_post"] == 0:
                job.say(f"[{tag}] not enough clear images (pre={info['n_pre']}, post={info['n_post']}) - skipped")
                layers.append({"id": tag, "year": y, "period": per["id"], "sensor": sensor,
                               "skipped": True, **info})
                continue
            job.ee_images[tag] = ee_cat_full(stack, sev)
            img_pts = job.ee_images[tag]
            try:   # fire history of the 5 seasons before: stratifies unburned samples (not a feature)
                img_pts = img_pts.addBands(G.fire_history(aoi, y, 5))
            except Exception as e:  # noqa: BLE001
                job.say(f"[{tag}] fire history skipped: {e}")

            # ---- independent references: MODIS MCD64A1 + AI burn scars from Landsat
            ref_layers, mcd, scar = {}, None, None
            if p.get("independent_ref", True):
                job.stage = "reference"
                try:
                    mcd = G.mcd64_burned(aoi, per["pre"][0], per["post"][1])
                    near2k = G.fire_proxy(aoi, per["pre"][0], per["post"][1], 2000)
                    ref_layers["mcd_tiles"] = G.tile_url(mcd.selfMask(), {"palette": ["7c3aed"]})
                    img_pts = img_pts.addBands(mcd.unmask(0))
                    tr = pd.DataFrame(G.mcd_training_points(mcd, near2k, aoi, p["n_scar_train"]))
                    nb = int((tr.label == 1).sum()) if len(tr) else 0
                    job.say(f"[{tag}] MCD64A1 training points: burned={nb}, unburned={len(tr) - nb}")
                    if nb >= 15 and (len(tr) - nb) >= 15:
                        feat, ninfo = G.landsat_features(aoi, per["pre"], per["post"])
                        fv = pd.DataFrame(G.eval_points(feat, list(zip(tr.lon, tr.lat)), 30, key="L_dNBR"))
                        if len(fv) >= 30:
                            fv = fv.merge(tr.reset_index().rename(columns={"index": "pid"})[["pid", "label"]], on="pid")
                            fv = fv.dropna(subset=G.LFEAT)
                            if fv.label.nunique() == 2:
                                scar = G.train_scar(feat, fv.to_dict("records"))
                                ref_layers["scar_tiles"] = G.tile_url(scar.selfMask(), {"palette": ["fde047"]})
                                ref_layers["scar_edge_tiles"] = G.tile_url(G.outline(scar.eq(1)), {"palette": ["facc15"]})
                                img_pts = img_pts.addBands(scar)
                                job.say(f"[{tag}] AI burn-scar map (Landsat RF) trained on {len(fv)} points")
                        else:
                            job.say(f"[{tag}] Landsat: not enough clear pixels for AI scar map")
                    else:
                        job.say(f"[{tag}] MCD64A1 has too few burned pixels for AI scar map")
                except Exception as e:  # noqa: BLE001
                    job.say(f"[{tag}] independent reference skipped: {e}")
            job.say(f"[{tag}] dNBR offset = {info['dnbr_offset']:.3f}")

            # ---- validation + auto threshold
            th_auto, m_fixed, m_auto, hs_pts = p["burn_th"], {}, {}, []
            clfs, best = {}, "auto"
            field_pred, field_prob = {}, {}
            if hs is not None:
                job.stage = "validate"
                t0, t1 = pd.Timestamp(per["pre"][1]), pd.Timestamp(per["post"][0])
                hs_p = hs[(hs["acq_date"] >= t0) & (hs["acq_date"] <= t1)]
                hs_pts = hs_p.sample(min(len(hs_p), 4000), random_state=1)[
                    ["latitude", "longitude"]].round(5).values.tolist()
                rng = np.random.default_rng(42)
                cand = H.random_points(prov_gj, p["n_valid"], rng) + \
                    H.near_hotspot_points(hs_p, p["n_valid"], rng)
                pts = pd.DataFrame(G.eval_points(img_pts, cand))
                if len(pts):
                    d = H.nearest_distance_m(pts.lon.values, pts.lat.values,
                                             hs_p.longitude.values, hs_p.latitude.values)
                    pts["dist_hotspot_m"] = d.round(1)
                    pts["ref"] = (d <= p["buffer_m"]).astype(int)
                    # ---- "clean" labels for training and model choice: VIIRS labels are noisy
                    # (a 375 m detection does not burn its whole 500 m buffer, and fires missed under
                    # smoke/cloud make false "unburned"). Keep only unambiguous points:
                    #   burned   = within 375 m of a hotspot detected between the two images
                    #   unburned = more than 1 km from every hotspot of the whole pre..post window
                    # Points in between are left out of training (not of the strict report).
                    hs_w = hs[(hs["acq_date"] >= pd.Timestamp(per["pre"][0])) & (hs["acq_date"] <= pd.Timestamp(per["post"][1]))]
                    d_all = H.nearest_distance_m(pts.lon.values, pts.lat.values,
                                                 hs_w.longitude.values, hs_w.latitude.values) if len(hs_w) else d
                    pts["dist_any_m"] = np.round(d_all, 1)
                    pts["ref_clean"] = np.where((d <= 375) & (pts.RBR >= RBR_SCAR), 1.0,
                                                np.where((d_all > 1000) & (pts.RBR < RBR_CLEAR), 0.0, np.nan))
                    tp = p.get("test_provinces") or []
                    in_tp = _in_provinces(prov_gj, tp, pts.lon.values, pts.lat.values) if tp else np.zeros(len(pts), bool)
                    if tp:   # transfer test (R43): held-out provinces give no training label
                        pts.loc[in_tp, "ref_clean"] = np.nan
                        job.say(f"[{tag}] transfer test: {int(in_tp.sum())} points in {', '.join(tp)} kept out of training")
                    raw_clean = pts["ref_clean"].copy()
                    pts["ref_clean"] = _match_unburned(pts, "ref_clean")
                    if (pts.ref_clean == 0).sum() < 30 and "FIREHIST" in pts:    # too strict: match without history
                        pts["ref_clean"] = _match_unburned(pts.drop(columns="FIREHIST"), "ref_clean")
                    balance = _balance(pts, raw_clean, "ref_clean")
                    # test labels for choosing a model must NOT use RBR: training labels are defined by RBR
                    # thresholds, so scoring on them gives every model ~100% (label leakage). The test rule
                    # uses hotspots only (burned <= 375 m; unburned > 1 km), matched the same way.
                    pts["ref_test"] = np.where(d <= 375, 1.0, np.where(d_all > 1000, 0.0, np.nan))
                    if tp:
                        pts.loc[in_tp, "ref_test"] = np.nan
                    pts["ref_test"] = _match_unburned(pts, "ref_test")
                    pts["is_random"] = pts.pid < p["n_valid"]        # the province-wide probability sample
                    rng = np.random.default_rng(0)
                    pts["split"] = np.where(rng.random(len(pts)) < 0.5, "calib", "valid")
                    cal, val = pts[pts.split == "calib"], pts[pts.split == "valid"]
                    if p["auto_threshold"] and cal.ref.nunique() == 2:
                        th_auto = max(H.calibrate_threshold(cal.ref.values, cal.RBR.values), RBR_FLOOR)
                    m_fixed = H.accuracy(val.ref.values, (val.RBR >= p["burn_th"]).astype(int).values)
                    m_auto = H.accuracy(val.ref.values, (val.RBR >= th_auto).astype(int).values)
                    # ---- machine-learning models on the same points; the best method makes the burned map
                    cand_m = {"fixed": m_fixed, "auto": m_auto}
                    field_m, share, lib_m = {}, {}, {}
                    label_rule, v2 = "buffer", None
                    # block size = autocorrelation range of RBR on the random sample (R23); used by every split
                    _rs = pts[pts.is_random].dropna(subset=["RBR"])
                    vgm = CV.variogram_range(_rs.lon, _rs.lat, _rs.RBR)
                    bkm = CV.block_size_km(vgm)
                    ftr, fte = _field_for_period(job, tag, field_all, per, img_pts, bkm)
                    ltr, lte = _library_for_period(job, tag, prov_gj, img_pts)
                    if len(ltr) or len(lte):          # same handling as field records: train part joins, test part kept apart
                        ftr = pd.concat([x for x in (ftr, ltr) if len(x)], ignore_index=True) if len(ftr) or len(ltr) else ftr
                        lib_info = {"n_train": int(len(ltr)), "n_test": int(len(lte))}
                    else:
                        lib_info = None
                    cv_info = None
                    pthr, prior_info = {}, {}
                    try:
                        # ---- spatial block k-fold cross-validation (R23-R24): blocks sized by the range of
                        # autocorrelation; train labels = ref_clean, test labels = ref_test (no RBR, R12)
                        dev = pts.dropna(subset=G.MFEAT).reset_index(drop=True)
                        has_tr, has_te = dev.ref_clean.notna().values, dev.ref_test.notna().values
                        rnd_dev = dev[dev.is_random]
                        blocks = CV.block_ids(dev.lon, dev.lat, bkm)
                        lab = dev.ref_test.where(dev.ref_test.notna(), dev.ref_clean)
                        k_f, folds = CV.assign_folds(blocks, lab, p.get("cv_folds", 10))
                        cv_info = {"folds": k_f, "block_km": round(bkm, 2), "range_km": vgm.get("range_km"),
                                   "variogram": vgm.get("bins"), "n_blocks": int(len(set(blocks)))}
                        job.say(f"[{tag}] autocorrelation range {vgm.get('range_km')} km -> blocks {bkm:.1f} km, "
                                f"{len(set(blocks))} blocks, {k_f}-fold spatial CV")
                        if k_f and has_tr.sum() >= 40 and dev.ref_clean[has_tr].nunique() == 2:
                            label_rule = "clean"
                            oof = {m: np.full(len(dev), -1) for m in list(G.MODELS) + ["fixed", "auto"]}
                            for f in range(k_f):
                                trm, tem = (folds != f) & has_tr, (folds == f) & has_te
                                if not tem.any():
                                    continue
                                tr = dev[trm].assign(ref=dev.ref_clean[trm].astype(int))
                                te = dev[tem]
                                if len(ftr):   # field/library training records near this fold's test points stay out
                                    fk = ftr[~CV.near_any(ftr.lon.values, ftr.lat.values, te.lon.values, te.lat.values, bkm)]
                                    tr = pd.concat([tr, fk], ignore_index=True)
                                thr = max(H.calibrate_threshold(dev.ref_clean[trm].astype(int).values, dev.RBR[trm].values), RBR_FLOOR)
                                oof["auto"][tem] = (te.RBR >= thr).astype(int).values
                                oof["fixed"][tem] = (te.RBR >= p["burn_th"]).astype(int).values
                                if tr.ref.nunique() == 2:   # local mirrors: no Earth Engine quota per fold
                                    for m, pred in CV.fit_predict(tr, tr.ref.values, te, G.MFEAT).items():
                                        oof[m][tem] = pred
                                job.say(f"[{tag}] fold {f + 1}/{k_f}: {int(trm.sum())} train / {int(tem.sum())} test")
                            for m, o in oof.items():
                                mk = has_te & (o >= 0)
                                if mk.sum():
                                    cand_m[m] = {**H.accuracy(dev.ref_test[mk].astype(int).values, o[mk]), "cv": k_f}
                            v2 = dev[has_te]
                            if p["auto_threshold"]:   # map threshold from every clean point (folds only estimated its accuracy)
                                th_auto = max(H.calibrate_threshold(dev.ref_clean[has_tr].astype(int).values,
                                                                    dev.RBR[has_tr].values), RBR_FLOOR)
                            # final models on every clean point: these make the map and are scored on the
                            # held-apart field / library test sets and on the random sample (plausibility)
                            c_all = dev[has_tr].assign(ref=dev.ref_clean[has_tr].astype(int))
                            if len(ftr):
                                c_all = pd.concat([c_all, ftr], ignore_index=True)
                            # keep training points outside the autocorrelation range of the independent
                            # field / library test points, so those test sets stay spatially independent
                            ind = pd.concat([x[["lon", "lat"]] for x in (fte, lte) if len(x)], ignore_index=True) \
                                if (len(fte) or len(lte)) else pd.DataFrame(columns=["lon", "lat"])
                            near = CV.near_any(c_all.lon.values, c_all.lat.values, ind.lon.values, ind.lat.values, bkm)
                            if near.any():
                                job.say(f"[{tag}] {int(near.sum())} training points within {bkm:.1f} km of field/library "
                                        f"test points left out of the final model")
                                c_all = c_all[~near]
                            cv_info["excluded_near_test"] = int(near.sum())
                            if len(ftr):
                                job.say(f"[{tag}] field + interpreted records added to training: {len(ftr)}")
                            nf, nl = len(fte), len(lte)
                            field_pred, field_prob = {}, {}
                            res = G.compare_models(c_all.to_dict("records"), fte.to_dict("records")
                                                   + lte.to_dict("records") + rnd_dev.to_dict("records"))
                            pi_tr = float(c_all.ref.mean())
                            for m, (clf, pred, prob) in res.items():
                                pred = np.array(pred)
                                if prob is not None and p.get("prior_correction", True) and len(rnd_dev) and 0 < pi_tr < 1:
                                    # prior-shift correction (prior.py): prevalence from the random sample
                                    prob = np.array(prob)
                                    scar_rnd = float((rnd_dev.RBR >= RBR_SCAR).mean()) if "RBR" in rnd_dev else None
                                    pi_hat, t, pi_em, bounded = PR.robust_threshold(prob[nf + nl:], pi_tr, scar_rnd)
                                    pred = (prob >= t).astype(int)
                                    pthr[m] = t
                                    prior_info[m] = {"pi_train": round(pi_tr, 3), "pi_est": round(pi_hat, 4),
                                                     "pi_em": round(pi_em, 4), "bounded": bounded,
                                                     "scar_share": None if scar_rnd is None else round(scar_rnd, 4),
                                                     "threshold": round(t, 3),
                                                     "share_at_05": round(float(np.mean(prob[nf + nl:] >= 0.5)), 4)}
                                if nf:
                                    field_m[m] = H.accuracy(fte.ref.values, pred[:nf])
                                    field_pred[m] = pred[:nf]
                                    if prob is not None:
                                        field_prob[m] = np.array(prob)[:nf]
                                if nl:
                                    lib_m[m] = H.accuracy(lte.ref.values, pred[nf:nf + nl])
                                share[m] = float(np.mean(pred[nf + nl:])) if len(rnd_dev) else None
                                clfs[m] = clf
                            if prior_info:
                                job.say(f"[{tag}] prior correction: " + ", ".join(
                                    f"{m} prevalence {v['pi_est']:.1%} -> threshold {v['threshold']:.2f} "
                                    f"(burned share {v['share_at_05']:.0%} -> {share[m]:.0%})" for m, v in prior_info.items()))
                            job._loyo.append(dev[has_tr | has_te].assign(year=y, period=per["id"]))
                        else:
                            job.say(f"[{tag}] too few labelled points or blocks for spatial CV; RBR threshold only")
                    except Exception as e:  # noqa: BLE001
                        job.say(f"[{tag}] model comparison skipped: {e}")
                    rnd_all = pts[pts.is_random]
                    if len(rnd_all):
                        share["fixed"] = float((rnd_all.RBR >= p["burn_th"]).mean())
                        share["auto"] = float((rnd_all.RBR >= th_auto).mean())
                    # what the image itself shows: share of the province with a visible scar (RBR >= RBR_SCAR)
                    scar_share = float((rnd_all.RBR >= RBR_SCAR).mean()) if len(rnd_all) else None
                    limit = max(MAX_SHARE_ABS, MAX_SHARE_X * scar_share) if scar_share is not None else None
                    implausible = {k for k, v in share.items() if limit is not None and v is not None and v > limit}
                    # ... and so is a map that shows (almost) nothing where the image shows scars
                    low = {k for k, v in share.items() if k not in ("fixed", "auto") and v is not None and scar_share
                           and v < MIN_SHARE_X * scar_share}
                    for k in low:
                        job.say(f"[{tag}] ⚠️ {k} would map only {share[k]:.1%} as burned "
                                f"(image shows ~{scar_share:.0%}); not used for the map")
                    implausible |= low
                    for k in implausible:
                        if cand_m.get(k):
                            cand_m[k] = {**cand_m[k], "implausible": True, "map_share": round(share[k], 3)}
                        job.say(f"[{tag}] ⚠️ {k} would map {share[k]:.0%} of the area as burned "
                                f"(image shows ~{scar_share:.0%}); not used for the map")
                    for k, v in share.items():
                        if cand_m.get(k) and v is not None:
                            cand_m[k] = {**cand_m[k], "map_share": round(v, 3)}
                    ok = [k for k in cand_m if cand_m[k] and k not in implausible] or ["auto"]
                    # a model whose prevalence estimate had to be clamped (EM failed on its posteriors)
                    # is used only if no model's estimate stood on its own (R42)
                    ok = [k for k in ok if not (prior_info.get(k) or {}).get("bounded")] or ok
                    best = max(ok, key=lambda k: (cand_m[k].get("kappa") if cand_m[k].get("kappa") == cand_m[k].get("kappa") else -9) if cand_m[k] else -9)
                    job.say(f"[{tag}] best method: {best} (Kappa {cand_m[best].get('kappa')}, OA {cand_m[best].get('overall_accuracy')})")
                    pts["pred_fixed"] = (pts.RBR >= p["burn_th"]).astype(int)
                    pts["pred_auto"] = (pts.RBR >= th_auto).astype(int)
                    pts.insert(0, "period", per["id"]); pts.insert(0, "year", y)
                    pts.to_csv(job.dir / f"validation_{tag}.csv", index=False)
                    indep = {}
                    for band, name in (("scar_ai", "vs_scar"), ("mcd64", "vs_mcd")):
                        if band in val:
                            v = val.dropna(subset=[band])
                            indep[name] = H.accuracy(v[band].astype(int).values,
                                                     (v.RBR >= th_auto).astype(int).values)
                            indep[name + "_viirs"] = H.accuracy(v[band].astype(int).values, v.ref.values)
                    try:   # uploaded independent burn-scar polygons covering this period (e.g. GISTDA)
                        import refpolys as RF
                        for m in RF.covering(per["pre"][1], per["post"][0]):
                            ins = RF.inside(m["key"], val.lon.values, val.lat.values)
                            indep["vs_poly_" + m["key"]] = {**H.accuracy(ins, (val.RBR >= th_auto).astype(int).values),
                                                            "source": m["source"]}
                            job.say(f"[{tag}] compared with {m['source']} polygons ({int(ins.sum())} of {len(ins)} points inside)")
                    except Exception as e:  # noqa: BLE001
                        job.say(f"[{tag}] polygon reference skipped: {e}")
                    if len(lte):
                        lib_m["auto"] = H.accuracy(lte.ref.values, (lte.RBR >= th_auto).astype(int).values)
                        if lib_info is not None:
                            lib_info.update({"n_burned_test": int(lte.ref.sum()), "methods": lib_m})
                    if len(fte):
                        field_m["fixed"] = H.accuracy(fte.ref.values, (fte.RBR >= p["burn_th"]).astype(int).values)
                        field_m["auto"] = H.accuracy(fte.ref.values, (fte.RBR >= th_auto).astype(int).values)
                        try:
                            fp = pd.DataFrame({"rec_id": fte.get("rec_id", pd.Series(range(len(fte)))).values,
                                               "rec_date": fte.get("rec_date", pd.Series([""] * len(fte))).values,
                                               "lon": fte.lon.values, "lat": fte.lat.values, "ref": fte.ref.values,
                                               "block_id": CV.block_ids(fte.lon.values, fte.lat.values, bkm),
                                               "block_km": round(float(bkm), 2), "RBR": fte.RBR.values,
                                               "rbr_fixed": (fte.RBR >= p["burn_th"]).astype(int).values,
                                               "rbr_auto": (fte.RBR >= th_auto).astype(int).values,
                                               "th_auto": th_auto, "selected": best})
                            for m, v in field_pred.items():
                                fp["pred_" + m] = np.asarray(v).astype(int)
                                if m in field_prob:
                                    fp["score_" + m] = np.round(field_prob[m], 4)
                                    fp["pred05_" + m] = (field_prob[m] >= 0.5).astype(int)
                                if m in pthr:
                                    fp["th_" + m] = round(float(pthr[m]), 4)
                            fp["pred_selected"] = fp["pred_" + best] if "pred_" + best in fp else fp["rbr_auto"]
                            fp.insert(0, "period", per["id"]); fp.insert(0, "year", y)
                            fp.to_csv(job.dir / f"field_paired_{tag}.csv", index=False)
                        except Exception as e:  # noqa: BLE001
                            job.say(f"[{tag}] ⚠️ paired field file not written: {e}")
                        fb = field_m.get(best) or {}
                        job.say(f"[{tag}] field test ({len(fte)} records, never used in training): "
                                f"OA {fb.get('overall_accuracy')} for {best}")
                    metrics.append({"year": y, "period": per["id"], "n_hotspots": len(hs_p),
                                    "field": {"n_train": int(len(ftr)), "n_test": int(len(fte)),
                                              "n_burned_test": int(fte.ref.sum()) if len(fte) else 0,
                                              "methods": field_m} if (len(ftr) or len(fte)) else None,
                                    "th_fixed": p["burn_th"], "th_auto": th_auto,
                                    "fixed": m_fixed, "auto": m_auto, **indep,
                                    "methods": cand_m, "best": best, "scar_share": scar_share,
                                    "label_balance": balance, "cv": cv_info, "prior": prior_info,
                                    "transfer_test": p.get("test_provinces") or None, "library": lib_info, "label_rule": label_rule, "n_test": int(len(v2)) if v2 is not None else None,
                                    "best_name": G.MODELS[best][0] if best in G.MODELS else
                                    (f"RBR ≥ {th_auto}" if best == "auto" else f"RBR ≥ {p['burn_th']}")})
                    job.say(f"[{tag}] Kappa fixed={m_fixed.get('kappa')}  auto(th={th_auto})={m_auto.get('kappa')}")

                if p["make_labels"]:
                    rng7 = np.random.default_rng(7)
                    cand = H.random_points(prov_gj, p["n_labels"] // 2, rng7) + \
                        H.near_hotspot_points(hs_p, p["n_labels"] // 2, rng7)
                    lp = pd.DataFrame(G.eval_points(img_pts, cand))
                    if len(lp):
                        d = H.nearest_distance_m(lp.lon.values, lp.lat.values,
                                                 hs_p.longitude.values, hs_p.latitude.values)
                        ref = (d <= p["buffer_m"]).astype(int)
                        pred = (lp.RBR.values >= th_auto).astype(int)
                        lp = lp[ref == pred].assign(label=pred[ref == pred]).drop(columns="pid", errors="ignore")
                        lp.insert(0, "period", per["id"]); lp.insert(0, "year", y)
                        labels.append(lp)
            job.progress = base + span * 0.4

            job.stage = "area"
            job.say(f"[{tag}] area by province ({p['stats_scale']} m tiles)")
            burn_map = (G.classify_image(stack, clfs[best], pthr.get(best, 0.5)).eq(1) if best in clfs
                        else stack.select("RBR").gte(p["burn_th"] if best == "fixed" else th_auto))
            cls_img = ee.Image.cat([sev, burn_map.unmask(0), G.lulc3()]) \
                .rename(["severity", "burned_auto", "lulc"]).toByte()
            cls_tif = job.dir / f"severity_class_{tag}_{p['stats_scale']}m.tif"
            seen = set()

            def prog(f, b=base, s=span, seen=seen, tag=tag):
                job.progress = b + s * (0.4 + 0.2 * f)
                q = int(f * 4)                      # log at 25 / 50 / 75 / 100 %
                if q and q not in seen:
                    seen.add(q)
                    job.say(f"[{tag}] area tiles {q * 25}%")
            G.download_geotiff(cls_img, aoi, p["stats_scale"], cls_tif, 255, "uint8", prog)
            for lvl, (gj, keys, _) in units.items():
                for r in AD.area_by_units(cls_tif, gj, keys, G.CLASS_NAMES):
                    unit_rows[lvl].append({"year": y, "period": per["id"], **r})
            for r in H.area_from_raster(cls_tif, prov_gj, G.CLASS_NAMES):
                area_rows.append({"year": y, "period": per["id"], "sensor": sensor,
                                  "th_auto": th_auto, **r})
            burned_vis = {"min": 0, "max": 1, "palette": ["000000", "ff3d00"]}
            layers.append({"id": tag, "year": y, "period": per["id"], "sensor": sensor,
                           "severity_tiles": G.tile_url(sev, sev_vis),
                           "rbr_tiles": G.tile_url(stack.select("RBR"), rbr_vis),
                           "burned_tiles": G.tile_url(burn_map.selfMask(), burned_vis), "burn_method": best,
                           "pre_fc_tiles": G.tile_url(imgs["pre"], G.FALSE_COLOR),
                           "post_fc_tiles": G.tile_url(imgs["post"], G.FALSE_COLOR),
                           "post_tc_tiles": G.tile_url(imgs["post"], G.TRUE_COLOR),
                           "pre_dates": per["pre"], "post_dates": per["post"],
                           "hotspots": hs_pts, "th_auto": th_auto, **ref_layers, **info})
            job.progress = base + span * 0.6

            if p["download_raster"]:
                job.stage = "raster"
                job.say(f"[{tag}] GeoTIFF {p['raster_scale']} m")
                prog = lambda f, b=base, s=span: setattr(job, "progress", b + s * (0.6 + 0.4 * f))
                G.download_geotiff(stack.select(G.MFEAT[:8]), aoi, p["raster_scale"],   # index bands only
                                   job.dir / f"RBR_stack_{tag}.tif", -9999.0, "float32", prog)
                G.download_geotiff(ee_cat(sev), aoi, p["raster_scale"],
                                   job.dir / f"severity_lulc_{tag}.tif", 255, "uint8")

        job.stage = "package"
        if area_rows:
            pd.DataFrame(area_rows).to_csv(job.dir / "burn_area_by_province_ha.csv", index=False)
        for lvl, rows in unit_rows.items():
            if rows:
                pd.DataFrame(rows).to_csv(job.dir / f"burn_area_by_{lvl}_ha.csv", index=False)
        tv = _temporal_validation(job)
        if tv:
            job.result["temporal_validation"] = tv
        if metrics:
            flat = []
            for m in metrics:
                for kind in ("fixed", "auto", "vs_scar", "vs_mcd", "vs_scar_viirs", "vs_mcd_viirs"):
                    if kind not in m:
                        continue
                    mm = m[kind]
                    flat.append({"year": m["year"], "period": m["period"], "threshold_type": kind,
                                 "threshold": m.get("th_" + kind, m["th_auto"]), "n_hotspots": m["n_hotspots"],
                                 **{k: v for k, v in mm.items() if k != "confusion_matrix"},
                                 "confusion_matrix": json.dumps(mm.get("confusion_matrix"))})
            pd.DataFrame(flat).to_csv(job.dir / "accuracy_summary.csv", index=False)
        if labels:
            pd.concat(labels).to_csv(job.dir / "dl_labels_agree.csv", index=False)

        (job.dir / "params.json").write_text(json.dumps(
            {**p, "run_date": date.today().isoformat(),
             "method": ("RBR = (dNBR - offset)/(NBRpre+1.001); offset = median dNBR of burnable pixels "
                        "with no VNP14A1 fire within 2 km; FIREMON classes; auto threshold = argmax Kappa "
                        "within training folds; methods compared by spatial block k-fold CV (k=10, falling back to 5/3; "
                        "block side = semivariogram range of RBR, 2-20 km) scored out-of-fold on hotspot-only labels; "
                        "final model trained on all points; leave-one-year-out across seasons; "
                        "burnable mask ESA WorldCover v200"),
             "boundary_source": G.boundary_label(),
             "admin_sources": {lvl: lab for lvl, (_, _, lab) in units.items()}},
            ensure_ascii=False, indent=2))
        job.result.update({"layers": layers, "area": area_rows, "metrics": metrics,
                           "area_units": unit_rows,
                           "hotspots": (H.monthly_counts(hs).to_dict("records") if hs is not None else [])})
        job.result = finite(job.result)
        job.result["files"] = sorted({f.name for f in job.dir.iterdir() if f.is_file()} | {"NorthFire_results.zip"})
        (job.dir / "result.json").write_text(json.dumps(job.result, ensure_ascii=False, default=str))
        # results stay on this server; the user decides whether to keep them in cloud storage (save_to_cloud)
        job.result["saved"] = False
        (job.dir / "result.json").write_text(json.dumps(job.result, ensure_ascii=False, default=str))
        (job.dir / "summary.json").write_text(json.dumps(summary_of(job), ensure_ascii=False))
        _INDEX[job.id] = summary_of(job)
        job.progress, job.status, job.stage = 1.0, "done", "done"
        job.say("Done")
    except Exception as e:  # noqa: BLE001
        job.status = "error"
        job.say(f"ERROR: {e}")
        job.result["error"] = str(e)
        job.result["traceback"] = traceback.format_exc()


def ee_cat_full(stack, sev):
    return ee_cat(sev).addBands(stack)


def ee_cat(sev):
    return sev.addBands(G.lulc3()).toByte()


def _zip(job: Job):
    z = job.dir / "NorthFire_results.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in job.dir.iterdir():
            if f.is_file() and f != z:
                zf.write(f, f.name)


def submit(params: dict, firms_files: list[bytes]) -> Job:
    params = {**params, "created": time.strftime("%Y-%m-%d %H:%M")}
    job = Job(id=uuid.uuid4().hex, params=params)
    JOBS[job.id] = job
    threading.Thread(target=run, args=(job, firms_files), daemon=True).start()
    return job
