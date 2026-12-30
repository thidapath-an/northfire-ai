"""NorthFire-AI web API.  Run:  uvicorn app:app --host 0.0.0.0 --port 8000"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from fastapi import Header, Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator

import auth as A
import config as C
import gee_engine as G
import gistda as GI
import pipeline as P
import plots as PL
import fieldgov as FG
import supa
import store
import verify as V

app = FastAPI(title="NorthFire-AI API")


@app.middleware("http")
async def _no_stale_pages(request, call_next):
    """Browsers kept old copies of index.html / auth.js after an update; make them revalidate."""
    resp = await call_next(request)
    p = request.url.path
    if p == "/" or p.endswith((".html", ".js")) or p == "/field":
        resp.headers["Cache-Control"] = "no-cache"
    return resp
for _p in C.problems():
    print("⚠️  CONFIG:", _p)
STATIC = Path(__file__).parent / "static"


class Params(BaseModel):
    year_from: int = Field(2024, ge=2013)
    year_to: int = Field(2024, ge=2013)
    mode: str = Field("season", pattern="^(season|monthly)$")
    pre_window: list[str] = ["12-15", "01-31"]
    post_window: list[str] = ["04-20", "05-15"]
    sensor: str = Field("auto", pattern="^(auto|S2|L8)$")
    provinces: list[str] = list(G.PROVINCES)
    cloud_th: float = Field(0.6, ge=0.3, le=0.9)
    burn_th: float = Field(0.27, ge=0.05, le=0.9)
    buffer_m: int = Field(500, ge=100, le=3000)
    viirs_conf: list[str] = ["n", "h"]
    auto_firms: bool = True
    firms_sats: list[str] = ["SNPP", "NOAA20", "NOAA21"]
    months: list[str] = ["Feb", "Mar", "Apr"]
    n_valid: int = Field(256, ge=50, le=5000)
    make_labels: bool = True
    phenology_fix: bool = True
    auto_threshold: bool = True
    independent_ref: bool = True
    n_scar_train: int = Field(300, ge=50, le=2000)
    n_labels: int = Field(2000, ge=100, le=20000)
    stats_scale: int = Field(60, ge=20, le=500)
    download_raster: bool = False
    raster_scale: int = Field(100, ge=20, le=1000)
    admin_levels: list[str] = ["district"]
    test_provinces: list[str] = []      # transfer test (R43): provinces held out of training

    @field_validator("provinces")
    @classmethod
    def _prov(cls, v):
        bad = [x for x in v if x not in G.PROVINCES]
        if bad or not v:
            raise ValueError(f"จังหวัดไม่ถูกต้อง: {bad}")
        return v

    @model_validator(mode="after")
    def _tp(self):
        bad = [x for x in self.test_provinces if x not in self.provinces]
        if bad or (self.test_provinces and len(set(self.test_provinces)) >= len(set(self.provinces))):
            raise ValueError("จังหวัดทดสอบต้องเป็นส่วนหนึ่งของจังหวัดที่เลือก และต้องเหลือจังหวัดสำหรับฝึกอย่างน้อย 1 จังหวัด")
        return self

    @model_validator(mode="after")
    def _years(self):
        if self.year_to < self.year_from:
            raise ValueError("ปีสิ้นสุดต้องไม่น้อยกว่าปีเริ่มต้น")
        if self.year_to > date.today().year:
            raise ValueError("ปีสิ้นสุดเกินปีปัจจุบัน")
        if self.sensor == "S2" and self.year_from < G.S2_START_YEAR:
            raise ValueError(f"Sentinel-2 ใช้ได้ตั้งแต่ปี {G.S2_START_YEAR} (เลือก auto หรือ Landsat)")
        return self


@app.get("/api/meta")
def meta():
    return {"provinces": G.PROVINCES, "classes": G.CLASS_NAMES, "palette": G.SEV_PALETTE,
            "s2_start_year": G.S2_START_YEAR, "max_year": date.today().year}


@app.get("/api/config")
def client_config():
    """Public settings for the browser (the anon key is designed to be public; RLS protects data)."""
    return {"supabase_url": C.SUPABASE_URL, "supabase_anon_key": C.SUPABASE_ANON_KEY,
            "auth": C.ENABLED, "google": C.AUTH_GOOGLE, "problems": C.problems(),
            "gistda": GI.enabled(), "firms": __import__("firms").enabled(), "app_url": C.APP_URL, "planet": __import__("planet").enabled()}


@app.get("/api/me")
def me(user: dict = Depends(A.current_user)):
    """The profile plus the provinces this user may work on (None = not restricted yet)."""
    return {**user, "my_provinces": FG.my_provinces(user) if C.ENABLED else None}


# ---------------------------------------------------------------- analyses (researcher / admin)
@app.post("/api/jobs")
async def create_job(params: str = Form(...), firms: list[UploadFile] = File(default=[]),
                     user: dict = Depends(A.researcher)):
    try:
        prm = Params(**json.loads(params))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, str(e))
    files = [await f.read() for f in firms if f.filename]
    allowed = FG.my_provinces(user) if C.ENABLED else None
    if allowed is not None and not set(prm.provinces) <= set(allowed):
        raise HTTPException(403, "ไม่มีสิทธิ์วิเคราะห์จังหวัดที่ไม่ได้รับผิดชอบ: "
                                 + ", ".join(sorted(set(prm.provinces) - set(allowed))))
    job = P.submit({**prm.model_dump(), "owner": user["id"], "owner_name": user.get("full_name")}, files)
    return {"job_id": job.id}


@app.post("/api/signup-hello")
def signup_hello(authorization: str = Header(default="")):
    """Sign-in screen calls this for an unapproved account: auto-approve (if enabled) and e-mail the admins."""
    if not C.ENABLED:
        return {"approved": True}
    import notify
    p = notify.on_signup(A.token_profile(authorization))
    return {"approved": p["approved"], "role": p["role"]}


# ---------------------------------------------------------------- GISTDA (drought recurrence, burnt area)
@app.get("/api/gistda/status")
def gistda_status(user: dict = Depends(A.researcher)):
    return {"enabled": GI.enabled(), **GI.summary(), "job": {k: v for k, v in GI.STATE.items() if k != "log"},
            "b365": {**GI.burnt365_summary(), "job": {k: v for k, v in GI.BSTATE.items() if k != "log"}},
            "log": GI.STATE.get("log", [])[-15:]}


@app.post("/api/gistda/drought/fetch")
def gistda_fetch(user: dict = Depends(A.researcher)):
    if not GI.enabled():
        raise HTTPException(400, "GISTDA_API_KEY is not set in .env / Cloud Run")
    GI.start_fetch(provinces())
    return {"started": True}


@app.get("/api/gistda/drought.geojson")
def gistda_drought_geojson(job: str = "", user: dict = Depends(A.researcher)):
    """GISTDA sub-districts, clipped to the provinces of the analysis when a job is given."""
    p = GI.CACHE / "drought_recurrence.geojson"
    if not p.exists():
        raise HTTPException(404, "not fetched yet")
    return _clip_to_job(p, job)


def _clip_to_job(p, job: str):
    """Clip a cached GeoJSON to the provinces of an analysis (whole file when no job)."""
    jb = P.get_job(job) if job else None
    pf = jb.dir / "provinces.geojson" if jb else None
    if not pf or not pf.exists():
        return FileResponse(p, media_type="application/geo+json")
    from shapely.geometry import shape, mapping
    from shapely.ops import unary_union
    from shapely.prepared import prep
    area = unary_union([shape(f["geometry"]) for f in json.loads(pf.read_text())["features"]]).buffer(0)
    pa, feats = prep(area), []
    for f in json.loads(p.read_text())["features"]:
        try:
            g = shape(f["geometry"]).buffer(0)
            if not pa.intersects(g):
                continue
            c = g if pa.contains(g) else g.intersection(area)
            if not c.is_empty and c.area > 1e-8:
                feats.append({**f, "geometry": mapping(c)})
        except Exception:  # noqa: BLE001
            continue
    return {"type": "FeatureCollection", "features": feats}


@app.post("/api/gistda/burnt365/fetch")
def gistda_b365_fetch(job: str = "", user: dict = Depends(A.researcher)):
    """Fetch only the provinces of the open analysis (all 9 when none is open)."""
    if not GI.enabled():
        raise HTTPException(400, "GISTDA_API_KEY is not set in .env / Cloud Run")
    jb = P.get_job(job) if job else None
    pf = jb.dir / "provinces.geojson" if jb else None
    GI.start_burnt365(json.loads(pf.read_text()) if pf and pf.exists() else provinces())
    return {"started": True}


@app.get("/api/gistda/burnt365.geojson")
def gistda_b365_geojson(job: str = "", user: dict = Depends(A.researcher)):
    p = GI._B_FILE
    if not p.exists():
        raise HTTPException(404, "not fetched yet")
    return _clip_to_job(p, job)


@app.get("/api/gistda/drought.csv")
def gistda_drought_csv(user: dict = Depends(A.researcher)):
    import pandas as pd
    rows = GI.table()
    if not rows:
        raise HTTPException(404, "not fetched yet")
    return PlainTextResponse("\ufeff" + pd.DataFrame(rows).to_csv(index=False), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=gistda_drought_recurrence.csv"})


@app.get("/api/diag/external")
def diag_external(user: dict = Depends(A.researcher)):
    """Live check of the outside data services, with the exact error, for the step-3 status line."""
    import datetime as _dt
    import firms as FI
    out = {}
    if not FI.enabled():
        out["firms"] = {"ok": False, "error": "FIRMS_MAP_KEY not set (add it to .env and restart ./start.sh)"}
    else:
        try:
            day = _dt.date.today() - _dt.timedelta(days=200)
            txt = FI._get("VIIRS_SNPP_SP", "99.80,19.00,100.00,19.20", day)
            out["firms"] = {"ok": True, "rows": max(0, txt.count("\n") - 1)}
        except Exception as e:  # noqa: BLE001
            out["firms"] = {"ok": False, "error": str(e)[:300]}
    if not GI.enabled():
        out["gistda"] = {"ok": False, "error": "GISTDA_API_KEY not set (add it to .env and restart ./start.sh)"}
    else:
        try:
            g = GI.burnt_at(19.17, 99.90)
            out["gistda"] = {"ok": True, "result": g.get("result"), "data_date": g.get("data_date")}
        except Exception as e:  # noqa: BLE001
            out["gistda"] = {"ok": False, "error": str(e)[:300]}
    print("external check:", out, flush=True)
    return out


@app.get("/api/gistda/burnt")
def gistda_burnt(lat: float, lon: float, user: dict = Depends(A.researcher)):
    if not GI.enabled():
        return {"result": None, "error": "no key"}
    try:
        return GI.burnt365_at(lat, lon)
    except GI.GistdaError as e:
        return {"result": None, "error": str(e), "status": e.status}
    except Exception as e:  # noqa: BLE001
        return {"result": None, "error": str(e)}


@app.get("/api/jobs")
def job_list(user: dict = Depends(A.researcher)):
    """Finished analyses, newest first, so a second interpreter can open the same job."""
    return P.list_jobs()


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str, user: dict = Depends(A.researcher)):
    job = P.get_job(job_id)
    if not job:
        raise HTTPException(404, "ไม่พบงาน")
    return {"id": job.id, "status": job.status, "stage": job.stage,
            "progress": round(job.progress, 3), "log": job.log[-40:],
            "result": P.finite(job.result) if job.status in ("done", "error") else {}}


@app.post("/api/jobs/{job_id}/save")
def job_save(job_id: str, user: dict = Depends(A.researcher)):
    """Keep this analysis in cloud storage (otherwise it lives only on this server until it restarts)."""
    import threading
    job = P.get_job(job_id)
    if not job or job.status != "done":
        raise HTTPException(404, "analysis not found or not finished")
    if job.result.get("saved") not in (True, "saving"):
        threading.Thread(target=P.save_to_cloud, args=(job,), daemon=True).start()
    return {"saved": job.result.get("saved")}


@app.get("/api/jobs/{job_id}/inspect")
def inspect(job_id: str, tag: str, lat: float, lon: float, user: dict = Depends(A.researcher)):
    job = P.get_job(job_id)
    if not job or tag not in job.ee_images:
        raise HTTPException(404, "layer not available (re-run the analysis to inspect pixels)")
    return G.inspect_point(job.ee_images[tag], lon, lat)


_PROV_CACHE: dict = {}


@app.get("/api/provinces")
def provinces():
    if "gj" not in _PROV_CACHE:
        G.init_ee()
        _PROV_CACHE["gj"] = G.province_geojson(list(G.PROVINCES))
    return _PROV_CACHE["gj"]


# ---------------------------------------------------------------- verification
def _job_or_404(job_id, tag: str | None = None):
    job = P.get_job(job_id)
    if not job or job.status != "done":
        raise HTTPException(404, "job not found")
    if not P.ensure_local(job, tag):
        raise HTTPException(409, "ไฟล์แผนที่ของงานนี้ไม่อยู่ในเครื่องนี้ และดึงจากระบบไม่ได้ "
                                 "(งานนี้อาจรันบนเซิร์ฟเวอร์อื่นและยังไม่ได้กด 'บันทึกไว้ในระบบ' หรือไฟล์ใหญ่เกินกว่าที่ระบบเก็บ) "
                                 "เปิดงานนี้บนเซิร์ฟเวอร์ที่รัน หรือรันใหม่ในเครื่องนี้")
    return job


def _period(job, tag):
    for l in job.result.get("layers", []):
        if l["id"] == tag and "pre_dates" in l:
            return {"pre": l["pre_dates"], "post": l["post_dates"]}
    return None


def _refresh_files(job, changed: list[str] = ()):
    """Keep the file list current. Fast: the ZIP is NOT rebuilt here (it can hold hundreds of MB of
    GeoTIFFs, which made every field upload wait minutes); it is removed and rebuilt on download.
    Copies go to cloud storage in the background, and only for results the user chose to save."""
    (job.dir / "NorthFire_results.zip").unlink(missing_ok=True)
    job.result["files"] = sorted({f.name for f in job.dir.iterdir()
                                  if f.is_file() and f.name != "result.json"} | {"NorthFire_results.zip"})
    (job.dir / "result.json").write_text(json.dumps(P.finite(job.result), ensure_ascii=False, default=str))
    if job.result.get("saved"):
        import threading
        threading.Thread(target=lambda: [store.push(job.id, job.dir / n) for n in list(changed) + ["result.json"]],
                         daemon=True).start()


@app.get("/api/field-template.csv")
def field_template():
    return PlainTextResponse("\ufeff" + V.FIELD_TEMPLATE, media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=field_template.csv"})


@app.post("/api/jobs/{job_id}/interp")
def interp_create(job_id: str, tag: str, n_per: int = 50, user: dict = Depends(A.researcher)):
    """Creates the sample once per period; later calls (second interpreter) get the same points."""
    job = _job_or_404(job_id, tag)
    try:
        sess = V.create_session(job.dir, tag, max(10, min(n_per, 500)))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    except Exception as e:  # noqa: BLE001  - say what failed instead of a bare 500
        import traceback
        traceback.print_exc()
        files = sorted(p.name for p in job.dir.glob(f"*{tag}*")) if job.dir.is_dir() else []
        raise HTTPException(500, f"สร้างจุดไม่สำเร็จ: {type(e).__name__}: {e} · ไฟล์ของช่วงนี้บนเซิร์ฟเวอร์: {files or 'ไม่มี'}")
    try:    # keeping a copy in storage must not stop the interpreter from starting
        store.push(job.id, job.dir / f"interpretation_{tag}.json")
    except Exception as e:  # noqa: BLE001
        print(f"[job {job.id}] interpretation_{tag}.json not uploaded: {e}", flush=True)
    return V.view_for(sess, user["id"])


@app.get("/api/jobs/{job_id}/chip")
def interp_chip(job_id: str, tag: str, pid: int, kind: str = "post"):
    """PNG chip around one interpretation point (pre / post / tc). Like file links, it is reached by
    the unguessable job id, because an <img> or map overlay cannot send a sign-in header."""
    import chips as CH
    if kind not in ("pre", "post", "tc"):
        raise HTTPException(400, "kind")
    job = P.get_job(job_id)
    if not job or job.status != "done":
        raise HTTPException(404, "job not found")
    P.ensure_local(job, tag)
    sess = V.load_session(job.dir, tag)
    pt = next((p for p in (sess or {}).get("points", []) if p["pid"] == pid), None)
    lay = next((l for l in job.result.get("layers", []) if l.get("id") == tag and "pre_dates" in l), None)
    if not pt or not lay:
        raise HTTPException(404, "point or period not found")
    try:
        f = CH.make(job.dir, tag, pid, kind, pt["lat"], pt["lon"], lay, float(job.params.get("cloud_th", 0.6)))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"image chip not available: {e}")
    return FileResponse(f, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@app.get("/api/jobs/{job_id}/interp")
def interp_get(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id, tag)
    sess = V.load_session(job.dir, tag)
    if not sess:
        return {"points": [], "labels": {}, "progress": []}
    return V.view_for(sess, user["id"])


class LabelIn(BaseModel):
    tag: str
    pid: int
    label: str = Field(pattern="^(burned|unburned|unsure|clear)$")


@app.post("/api/jobs/{job_id}/interp/label")
def interp_label(job_id: str, body: LabelIn, user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    name = (user.get("full_name") or user.get("email") or user["id"]).strip()[:60]
    try:
        r = V.save_label(job.dir, body.tag, user["id"], name, body.pid, body.label)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    store.push(job.id, job.dir / f"interpretation_{body.tag}.json")
    _to_library(job, body.tag, body.pid, user["id"], name, body.label)
    return r


@app.post("/api/jobs/{job_id}/interp/new-round")
def interp_new_round(job_id: str, tag: str, n_per: int = 100, user: dict = Depends(A.researcher)):
    """Optional: archive this round (scores kept) and draw a new set of points."""
    job = _job_or_404(job_id, tag)
    sess = V.load_session(job.dir, tag)
    if sess and user["role"] != "admin" and not V.finished(sess, user["id"]):
        raise HTTPException(403, "finish all your points first")
    name = (user.get("full_name") or user.get("email") or user["id"]).strip()[:60]
    try:
        s = V.new_round(job.dir, tag, max(10, min(n_per, 500)), name)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    for f in job.dir.glob(f"interpretation_{tag}*.json"):
        store.push(job.id, f)
    return V.view_for(s, user["id"])


def _to_library(job, tag: str, pid: int, uid: str, name: str, label: str, review: bool = False):
    """Copy the answer into the reference point library (Supabase ref_points), in the background."""
    import datetime as _dt
    import refpoints as RP
    key = RP.make_key(job.id, tag, pid, "review" if review else uid)
    if label == "clear":
        RP.save_async(None, key)
        return
    sess = V.load_session(job.dir, tag) or {}
    pt = next((p for p in sess.get("points", []) if p["pid"] == pid), None)
    if not pt:
        return
    lay = next((l for l in job.result.get("layers", []) if l.get("id") == tag), {})
    per = {}
    try:
        per = next(x for x in P.periods_for(int(lay.get("year") or tag[:4]), job.params["mode"], job.params)
                   if x["id"] == (lay.get("period") or tag.split("_", 1)[1]))
    except Exception:  # noqa: BLE001
        pass
    RP.save_async({"key": key, "job_id": job.id, "tag": tag, "year": lay.get("year"), "period": lay.get("period"),
                   "sensor": lay.get("sensor"),
                   "pre_start": (per.get("pre") or [None, None])[0], "pre_end": (per.get("pre") or [None, None])[1],
                   "post_start": (per.get("post") or [None, None])[0], "post_end": (per.get("post") or [None, None])[1],
                   "lat": pt["lat"], "lon": pt["lon"], "label": label, "map_burned": pt["map"],
                   "map_severity": pt["sev"], "interpreter": uid,
                   "interpreter_name": name, "source": "review" if review else "interpretation",
                   "updated_at": _dt.datetime.utcnow().isoformat() + "Z"})


@app.get("/api/jobs/{job_id}/interp/disagree")
def interp_disagree(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    """Review of disagreements: shown only to someone who has finished their own points (or admin),
    so it never influences a first, blind interpretation."""
    job = _job_or_404(job_id, tag)
    sess = V.load_session(job.dir, tag)
    if not sess:
        raise HTTPException(404, "no session")
    if user["role"] != "admin" and not V.finished(sess, user["id"]):
        raise HTTPException(403, "finish all your points first")
    return {"points": V.disagreements(sess)}


class ResolveIn(BaseModel):
    tag: str
    pid: int
    label: str = Field(pattern="^(burned|unburned|unsure|clear)$")
    note: str = ""


@app.post("/api/jobs/{job_id}/interp/resolve")
def interp_resolve(job_id: str, body: ResolveIn, user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    sess = V.load_session(job.dir, body.tag)
    if not sess:
        raise HTTPException(404, "no session")
    if user["role"] != "admin" and not V.finished(sess, user["id"]):
        raise HTTPException(403, "finish all your points first")
    name = (user.get("full_name") or user.get("email") or user["id"]).strip()[:60]
    r = V.resolve(job.dir, body.tag, body.pid, body.label, user["id"], name, body.note)
    store.push(job.id, job.dir / f"interpretation_{body.tag}.json")
    _to_library(job, body.tag, body.pid, user["id"], "agreed: " + name, body.label, review=True)
    return r


@app.get("/api/planet/status")
def planet_status(user: dict = Depends(A.researcher)):
    import planet as PL
    s = PL.status()
    if s.get("ok"):
        s["token"] = PL.token(user["id"])
    return s


@app.get("/api/planet/mosaic")
def planet_mosaic(year: int, month: int, user: dict = Depends(A.researcher)):
    import planet as PL
    if not PL.enabled():
        raise HTTPException(400, "PLANET_API_KEY not set")
    return {"name": PL.mosaic_for(year, month)}


@app.get("/api/planet/tiles/{name}/{z}/{x}/{y}.png")
def planet_tile(name: str, z: int, x: int, y: int, t: str = ""):
    """Tile proxy for Leaflet (which cannot send a Bearer header): signed token instead."""
    import planet as PL
    from fastapi.responses import Response
    if not PL.enabled() or not PL.check(t):
        raise HTTPException(403, "bad or expired token")
    code, body = PL.tile(name, z, x, y)
    if code != 200:
        raise HTTPException(code if code in (400, 401, 403, 404) else 502, "tile not available")
    return Response(body, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/refpolys")
def refpolys_list(user: dict = Depends(A.researcher)):
    import refpolys as RF
    return RF.listing()


@app.post("/api/refpolys")
async def refpolys_add(file: UploadFile = File(...), source: str = Form(...), date_from: str = Form(...),
                       date_to: str = Form(...), user: dict = Depends(A.researcher)):
    import refpolys as RF
    try:
        return RF.save(await file.read(), source.strip()[:60], date_from[:10], date_to[:10])
    except (ValueError, KeyError) as e:
        raise HTTPException(400, str(e))


@app.delete("/api/refpolys/{key}")
def refpolys_del(key: str, user: dict = Depends(A.researcher)):
    import refpolys as RF
    RF.delete(key)
    return {"ok": True}


@app.get("/api/refpoints/summary")
def refpoints_summary(user: dict = Depends(A.researcher)):
    import refpoints as RP
    try:
        rows = RP.query()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200]}
    loc = RP.consensus(rows)
    by = {}
    for r in loc:
        by.setdefault(r["tag"], [0, 0])[r["burned"]] += 1
    return {"ok": True, "answers": len(rows), "locations": len(loc),
            "interpreters": len({r.get("interpreter") for r in rows if r.get("interpreter")}),
            "by_period": [{"tag": k, "unburned": v[0], "burned": v[1]} for k, v in sorted(by.items())]}


@app.get("/api/refpoints/points")
def refpoints_points(user: dict = Depends(A.researcher)):
    """Consensus answers of the library, light enough for the map and the step-3 table."""
    import refpoints as RP
    try:
        loc = RP.consensus(RP.query())
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:200], "points": []}
    return {"ok": True, "points": [[round(r["lat"], 6), round(r["lon"], 6), r["tag"], r["burned"],
                                    r["n_interpreters"], r["reviewed"]] for r in loc]}


@app.get("/api/refpoints.csv")
def refpoints_csv(user: dict = Depends(A.researcher)):
    """One row per location (majority answer) with a spatial-block train/valid/test split, for Colab."""
    import io as _io
    import pandas as _pd
    import refpoints as RP
    from fastapi.responses import Response
    loc = RP.consensus(RP.query())
    for r in loc:
        r["split"] = RP.split_of(r["lat"], r["lon"])
    cols = ["lat", "lon", "year", "period", "tag", "sensor", "pre_start", "pre_end", "post_start", "post_end", "burned", "n_interpreters", "agree", "reviewed", "split", "job_id"]
    buf = _io.StringIO()
    _pd.DataFrame(loc, columns=cols).to_csv(buf, index=False)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": "attachment; filename=northfire_reference_points.csv"})


@app.get("/api/jobs/{job_id}/interp/results")
def interp_results(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    """Blind rule: an interpreter sees accuracy only after finishing all their points (admins always)."""
    job = _job_or_404(job_id, tag)
    sess = V.load_session(job.dir, tag)
    if not sess:
        raise HTTPException(404, "no session")
    if user["role"] != "admin" and not V.finished(sess, user["id"]):
        raise HTTPException(403, "finish all your points first")
    lib = []
    try:
        import refpoints as RP
        lib = RP.consensus(RP.query(tag=tag, exclude_job=job.id))
    except Exception as e:  # noqa: BLE001
        print("library not read:", e, flush=True)
    r = V.session_results(job.dir, tag, library=lib)
    _refresh_files(job, [f"interpretation_{tag}.csv"])
    return r


@app.get("/api/jobs/{job_id}/interp/paper.csv")
def interp_paper(job_id: str, user: dict = Depends(A.researcher)):
    """One row per period: the accuracy and area figures to report, from the consensus of the
    interpreters (Olofsson et al. 2014), with inter-interpreter reliability."""
    import csv
    import io
    job = _job_or_404(job_id)
    rows = []
    tags = sorted({p.stem.replace("interpretation_", "") for p in job.dir.glob("interpretation_*.json")
                   if "_round" not in p.stem})
    for tag in tags:
        r = V.session_results(job.dir, tag)
        c, rel = r.get("consensus") or {}, r.get("reliability") or {}
        o = c.get("olofsson") or {}
        if not o:
            continue
        rows.append({"period": tag, "round": r.get("round"), "interpreters": rel.get("n_interpreters"),
                     "points_sampled": r.get("total_points"), "points_consensus": c.get("n_used"),
                     "disputed": c.get("n_disputed"), "resolved_jointly": c.get("n_resolved"),
                     "krippendorff_alpha": rel.get("alpha"), "mean_pairwise_kappa": rel.get("mean_pair_kappa"),
                     "OA": o.get("overall_accuracy"), "OA_ci95": o.get("oa_ci95"),
                     "UA_burned": o.get("user_acc_burned"), "UA_ci95": o.get("ua_ci95"),
                     "PA_burned": o.get("producer_acc_burned"), "PA_ci95": o.get("pa_ci95"),
                     "kappa_map_vs_consensus": (c.get("simple") or {}).get("kappa"),
                     "mapped_burned_ha": o.get("mapped_burned_ha"), "estimated_burned_ha": o.get("estimated_burned_ha"),
                     "estimated_ci95_ha": o.get("ci95_ha")})
    if not rows:
        raise HTTPException(404, "no interpretation results yet")
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader(); w.writerows(rows)
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=accuracy_for_paper_{job.id[:8]}.csv"})


@app.post("/api/jobs/{job_id}/field")
async def field_upload(job_id: str, tag: str = Form(...), file: UploadFile = File(...),
                       user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    try:
        df = V.parse_field(await file.read(), file.filename)
        r = V.field_results(job.dir, tag, _in_job_area(job, df), _period(job, tag))
    except (ValueError, FileNotFoundError, KeyError) as e:
        raise HTTPException(422, str(e))
    except Exception as e:  # noqa: BLE001  - show the real reason instead of a bare HTTP 500
        import traceback
        traceback.print_exc()
        raise HTTPException(500, f"{type(e).__name__}: {e}")
    try:
        _refresh_files(job, [f"field_check_{tag}.csv"])
    except Exception as e:  # noqa: BLE001  - the result is fine even if the file list could not be updated
        print("file list not refreshed:", e, flush=True)
    return P.finite(r)


@app.get("/api/field-summary")
def field_summary(user: dict = Depends(A.researcher)):
    """How many APPROVED field records analyses can use, by source and year (step 3 of a new run).
    Counts only: no names, notes or photos."""
    if not C.ENABLED:
        return {"enabled": False, "n": 0, "sources": []}
    df = PL.to_frame(PL.query())
    if df.empty:
        return {"enabled": True, "n": 0, "sources": []}
    df["src"] = df.get("source", "").fillna("").replace("", "แอปภาคสนาม")
    df["yr"] = df["date"].dt.year
    years = sorted(int(y) for y in df["yr"].dropna().unique())
    out = []
    for s, g in df.groupby("src"):
        out.append({"source": s, "n": int(len(g)),
                    "by_year": {str(int(y)): {"n": int(len(h)), "burned": int((h.ref == 1).sum()),
                                              "unburned": int((h.ref == 0).sum())}
                                for y, h in g.groupby("yr")}})
    return {"enabled": True, "n": int(len(df)), "years": years, "sources": out,
            "total_by_year": {str(int(y)): int(n) for y, n in df.groupby("yr").size().items()}}


@app.post("/api/field-import")
async def field_import(file: UploadFile = File(...), source: str = Form("ฟป.1"), user: dict = Depends(A.researcher)):
    """Keep existing field reports in the system, so every later analysis links them automatically.
    A researcher may import only into the provinces assigned to them; an admin into any province.
    Imported official reports are stored as approved (reviewed by the importer)."""
    if not C.ENABLED:
        raise HTTPException(400, "Supabase is not configured")
    try:
        df = V.parse_field(await file.read(), file.filename)
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e))
    outside = 0
    if user.get("role") != "admin":
        provs = FG.my_provinces(user)
        if provs is not None and not provs:
            raise HTTPException(403, "no provinces assigned to you yet: ask an admin (Manage users)")
        n0 = len(df)
        if provs is not None:
            df = _in_provinces(df, provs)
        outside = n0 - len(df)
    try:
        r = PL.import_rows(df, user["id"], (source or "import").strip()[:40])
    except (ValueError, KeyError) as e:
        raise HTTPException(422, str(e))
    return {**r, "outside_your_provinces": outside}


def _in_provinces(df, names):
    if df is None or df.empty:
        return df
    from shapely.geometry import Point, shape
    from shapely.ops import unary_union
    from shapely.prepared import prep
    feats = [f for f in provinces()["features"]
             if (f["properties"].get("province") or f["properties"].get("name")) in names]
    if not feats:
        return df.iloc[0:0]
    u = prep(unary_union([shape(f["geometry"]) for f in feats]))
    return df[[u.contains(Point(x, y)) for x, y in zip(df.longitude, df.latitude)]].reset_index(drop=True)


@app.get("/api/field-dashboard")
def field_dashboard(prov: str = "", y0: str = "", y1: str = "", months: str = "",
                    user: dict = Depends(A.current_user)):
    """Overview of field data collection. Each caller sees only what they may see in detail:
    officer = own records; researcher = own + assigned provinces; admin = all."""
    if not C.ENABLED:
        return {"n": 0, "enabled": False}
    # empty boxes in the filter arrive as "" (not a number): treat them as "no limit"
    y0 = int(y0) if str(y0).strip().isdigit() else 0
    y1 = int(y1) if str(y1).strip().isdigit() else 0
    df = FG.fetch(user, f"{y0 - 1}-10-01" if y0 else None, f"{y1}-12-31" if y1 else None)
    if y0 and not df.empty:
        yr = pd_year(df)
        df = df[(yr >= y0) & (yr <= (y1 or 9999))]
    provs = FG.my_provinces(user) if user.get("role") in ("researcher", "admin") else []
    manages = (lambda p: True) if user.get("role") == "admin" else (lambda p: p in (provs or []))
    out = FG.dashboard(df, [x for x in prov.split(",") if x] or None,
                       [int(m) for m in months.split(",") if m.strip().isdigit()] or None, user["id"], manages)
    return {**out, "role": user.get("role"), "my_provinces": provs, "enabled": True,
            "governance": df.attrs.get("governance", True)}


def pd_year(df):
    import pandas as pd
    return pd.to_datetime(df["observed_at"], utc=True, errors="coerce").dt.tz_convert("Asia/Bangkok").dt.year


@app.post("/api/cron/review-digest")
def cron_review_digest(x_cron_token: str = Header(default="")):
    """Daily e-mail to reviewers (Cloud Scheduler, 08:00 Asia/Bangkok). Needs the secret CRON_TOKEN."""
    import hmac
    import notify
    if not C.CRON_TOKEN or not hmac.compare_digest(x_cron_token, C.CRON_TOKEN):
        raise HTTPException(403, "bad token")
    return notify.review_digest(send=True)


@app.post("/api/admin/review-digest")
def admin_review_digest(send: bool = False, user: dict = Depends(A.current_user)):
    """Admin: preview (send=false) or send the reviewer digest now."""
    if user.get("role") != "admin":
        raise HTTPException(403, "admin only")
    import notify
    return notify.review_digest(send=send)


@app.post("/api/admin/load-bounds")
def load_bounds(user: dict = Depends(A.current_user)):
    """Admin: copy the province boundaries into Supabase, so the database itself works out each
    record's province (and with it who may see and approve it). Run once, or after boundaries change."""
    if user.get("role") != "admin":
        raise HTTPException(403, "admin only")
    import requests
    n = 0
    for f in provinces()["features"]:
        name = f["properties"].get("province") or f["properties"].get("name")
        if name not in G.PROVINCES:
            continue
        r = requests.post(f"{C.SUPABASE_URL}/rest/v1/rpc/load_province", timeout=120,
                          json={"p_name": name, "p_name_th": G.PROVINCES[name], "p_geojson": f["geometry"]},
                          headers=supa._h({"Content-Type": "application/json"}))
        if r.status_code >= 300:
            raise HTTPException(502, f"Supabase {r.status_code}: {r.text[:200]} (run supabase/field_governance.sql first)")
        n += 1
    r = requests.post(f"{C.SUPABASE_URL}/rest/v1/rpc/refresh_plot_provinces", json={}, timeout=300,
                      headers=supa._h({"Content-Type": "application/json"}))
    return {"provinces": n, "records_updated": r.json() if r.status_code < 300 else None}


def _in_job_area(job, df):
    """Keep only records inside the job's provinces (empty frame stays empty)."""
    gj = (job.result or {}).get("provinces_geojson")
    if isinstance(gj, str):               # stored as a file name next to the results
        try:
            gj = json.loads((job.dir / gj).read_text())
        except Exception:  # noqa: BLE001
            gj = None
    if df is None or df.empty or not gj:
        return df
    from shapely.geometry import Point, shape
    from shapely.ops import unary_union
    from shapely.prepared import prep
    u = prep(unary_union([shape(f["geometry"]) for f in gj["features"]]))
    return df[[u.contains(Point(x, y)) for x, y in zip(df.longitude, df.latitude)]].reset_index(drop=True)


@app.post("/api/jobs/{job_id}/field_db")
def field_from_db(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    """Automatic link: field plots (Supabase) inside the study area and period vs the map."""
    job = _job_or_404(job_id, tag)
    per = _period(job, tag)
    if not per:
        raise HTTPException(404, "period not found")
    import pandas as pd
    lo, hi = per["pre"][1], per["post"][0]
    # the map can show the whole year too, so read all records of that calendar year;
    # field_results marks which of them fall in this period (in_period) and only those are scored
    y = str(pd.Timestamp(per["post"][1]).year)
    if not C.ENABLED:
        return {"n_total": 0, "n_used": 0, "accuracy": {}, "points": [], "window": [lo, hi]}
    df = PL.to_frame(PL.query(f"{y}-01-01", f"{y}-12-31"))
    df = _in_job_area(job, df)          # only the provinces of this job
    if df.empty:
        return {"n_total": 0, "n_used": 0, "accuracy": {}, "points": [], "window": [lo, hi], "year": y}
    bkm = next(((m.get("cv") or {}).get("block_km") for m in job.result.get("metrics", [])
                if f"{m.get('year')}_{m.get('period')}" == tag), None)
    r = V.field_results(job.dir, tag, df, per, bkm)
    _refresh_files(job, [f"field_check_{tag}.csv"])
    return {**r, "year": y}


@app.get("/field")
def field_page():
    return FileResponse(STATIC / "field.html")


@app.get("/api/jobs/{job_id}/files/{name}")
def job_file(job_id: str, name: str):
    """Download links carry the unguessable job id (128-bit) instead of a login header."""
    job = P.get_job(job_id)
    path = (P.JOBS_DIR / job_id / name).resolve()
    if job and name == "NorthFire_results.zip" and not path.exists():
        P._zip(job)                      # not uploaded to storage; rebuilt after a restore
    if not job or path.parent != (P.JOBS_DIR / job_id).resolve() or not path.is_file():
        raise HTTPException(404, "ไม่พบไฟล์")
    return FileResponse(path, filename=name)


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
