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
import pipeline as P
import plots as PL
import store
import verify as V

app = FastAPI(title="NorthFire-AI API")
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
    admin_levels: list[str] = ["district", "subdistrict"]

    @field_validator("provinces")
    @classmethod
    def _prov(cls, v):
        bad = [x for x in v if x not in G.PROVINCES]
        if bad or not v:
            raise ValueError(f"จังหวัดไม่ถูกต้อง: {bad}")
        return v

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
            "auth": C.ENABLED, "google": C.AUTH_GOOGLE, "problems": C.problems()}


@app.get("/api/me")
def me(user: dict = Depends(A.current_user)):
    return user


# ---------------------------------------------------------------- analyses (researcher / admin)
@app.post("/api/jobs")
async def create_job(params: str = Form(...), firms: list[UploadFile] = File(default=[]),
                     user: dict = Depends(A.researcher)):
    try:
        prm = Params(**json.loads(params))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(422, str(e))
    files = [await f.read() for f in firms if f.filename]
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
            "result": job.result if job.status in ("done", "error") else {}}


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
def _job_or_404(job_id):
    job = P.get_job(job_id)
    if not job or job.status != "done":
        raise HTTPException(404, "job not found")
    return job


def _period(job, tag):
    for l in job.result.get("layers", []):
        if l["id"] == tag and "pre_dates" in l:
            return {"pre": l["pre_dates"], "post": l["post_dates"]}
    return None


def _refresh_files(job, changed: list[str] = ()):
    job.result["files"] = sorted(f.name for f in job.dir.iterdir()
                                 if f.is_file() and f.name != "result.json")
    P._zip(job)
    (job.dir / "result.json").write_text(json.dumps(job.result, ensure_ascii=False, default=str))
    for n in list(changed) + ["NorthFire_results.zip", "result.json"]:
        store.push(job.id, job.dir / n)


@app.get("/api/field-template.csv")
def field_template():
    return PlainTextResponse("\ufeff" + V.FIELD_TEMPLATE, media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=field_template.csv"})


@app.post("/api/jobs/{job_id}/interp")
def interp_create(job_id: str, tag: str, n_per: int = 50, user: dict = Depends(A.researcher)):
    """Creates the sample once per period; later calls (second interpreter) get the same points."""
    job = _job_or_404(job_id)
    try:
        sess = V.create_session(job.dir, tag, max(10, min(n_per, 500)))
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    store.push(job.id, job.dir / f"interpretation_{tag}.json")
    return V.view_for(sess, user["id"])


@app.get("/api/jobs/{job_id}/interp")
def interp_get(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    sess = V.load_session(job.dir, tag)
    if not sess:
        return {"points": [], "labels": {}, "progress": []}
    return V.view_for(sess, user["id"])


class LabelIn(BaseModel):
    tag: str
    pid: int
    label: str = Field(pattern="^(burned|unburned|unsure)$")


@app.post("/api/jobs/{job_id}/interp/label")
def interp_label(job_id: str, body: LabelIn, user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    name = (user.get("full_name") or user.get("email") or user["id"]).strip()[:60]
    try:
        r = V.save_label(job.dir, body.tag, user["id"], name, body.pid, body.label)
    except (FileNotFoundError, ValueError) as e:
        raise HTTPException(404, str(e))
    store.push(job.id, job.dir / f"interpretation_{body.tag}.json")
    return r


@app.get("/api/jobs/{job_id}/interp/results")
def interp_results(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    """Blind rule: an interpreter sees accuracy only after finishing all their points (admins always)."""
    job = _job_or_404(job_id)
    sess = V.load_session(job.dir, tag)
    if not sess:
        raise HTTPException(404, "no session")
    if user["role"] != "admin" and not V.finished(sess, user["id"]):
        raise HTTPException(403, "finish all your points first")
    r = V.session_results(job.dir, tag)
    _refresh_files(job, [f"interpretation_{tag}.csv"])
    return r


@app.post("/api/jobs/{job_id}/field")
async def field_upload(job_id: str, tag: str = Form(...), file: UploadFile = File(...),
                       user: dict = Depends(A.researcher)):
    job = _job_or_404(job_id)
    try:
        df = V.parse_field(await file.read(), file.filename)
        r = V.field_results(job.dir, tag, df, _period(job, tag))
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(422, str(e))
    _refresh_files(job, [f"field_check_{tag}.csv"])
    return r


@app.post("/api/jobs/{job_id}/field_db")
def field_from_db(job_id: str, tag: str, user: dict = Depends(A.researcher)):
    """Automatic link: field plots (Supabase) inside the study area and period vs the map."""
    job = _job_or_404(job_id)
    per = _period(job, tag)
    if not per:
        raise HTTPException(404, "period not found")
    import pandas as pd
    lo = per["pre"][0]
    hi = (pd.Timestamp(per["post"][1]) + pd.Timedelta(days=60)).strftime("%Y-%m-%d")
    if not C.ENABLED:
        return {"n_total": 0, "n_used": 0, "accuracy": {}, "points": [], "window": [lo, hi]}
    df = PL.to_frame(PL.query(lo, hi))
    if df.empty:
        return {"n_total": 0, "n_used": 0, "accuracy": {}, "points": [], "window": [lo, hi]}
    r = V.field_results(job.dir, tag, df, per)
    _refresh_files(job, [f"field_check_{tag}.csv"])
    return {**r, "window": [lo, hi]}


@app.get("/field")
def field_page():
    return FileResponse(STATIC / "field.html")


@app.get("/api/jobs/{job_id}/files/{name}")
def job_file(job_id: str, name: str):
    """Download links carry the unguessable job id (128-bit) instead of a login header."""
    job = P.get_job(job_id)
    path = (P.JOBS_DIR / job_id / name).resolve()
    if not job or path.parent != (P.JOBS_DIR / job_id).resolve() or not path.is_file():
        raise HTTPException(404, "ไม่พบไฟล์")
    return FileResponse(path, filename=name)


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
