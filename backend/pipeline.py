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

    def say(self, msg: str):
        self.log.append(f"{time.strftime('%H:%M:%S')}  {msg}")


JOBS: dict[str, Job] = {}


def get_job(job_id: str):
    """In-memory job, or a finished job restored from disk after a server restart."""
    if job_id in JOBS:
        return JOBS[job_id]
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
        job.result = json.loads((d / "result.json").read_text())
        job.log = ["restored from disk"]
        JOBS[job_id] = job
        return job
    return None


_INDEX: dict = {}


def summary_of(job) -> dict:
    p = job.params
    return {"id": job.id, "created": p.get("created") or job.result.get("created", ""),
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
    """Date windows. Season = whole dry season; monthly = Feb/Mar/Apr as in the IJG study."""
    y = year
    if mode == "monthly":
        return [
            {"id": "Feb", "pre": [f"{y}-01-15", f"{y}-02-05"], "post": [f"{y}-02-20", f"{y}-03-05"]},
            {"id": "Mar", "pre": [f"{y}-02-25", f"{y}-03-07"], "post": [f"{y}-03-20", f"{y}-04-05"]},
            {"id": "Apr", "pre": [f"{y}-03-28", f"{y}-04-13"], "post": [f"{y}-04-20", f"{y}-05-05"]},
        ]
    pre_s, pre_e = p.get("pre_window", ["12-15", "01-31"])
    post_s, post_e = p.get("post_window", ["04-20", "05-15"])
    pre_y = y - 1 if pre_s > pre_e or pre_s >= "07-01" else y
    return [{"id": "Season", "pre": [f"{pre_y}-{pre_s}", f"{y}-{pre_e}"],
             "post": [f"{y}-{post_s}", f"{y}-{post_e}"]}]


def run(job: Job, firms_files: list[bytes]):
    p = job.params
    try:
        job.status = "running"
        job.stage = "connect"
        G.init_ee()
        names = p["provinces"]
        prov_fc = G.provinces_fc(names)
        aoi = prov_fc.geometry().dissolve(100)
        job.say(f"AOI: {len(names)} province(s)")
        prov_gj = G.province_geojson(names)
        (job.dir / "provinces.geojson").write_text(json.dumps(prov_gj))
        job.result["provinces_geojson"] = "provinces.geojson"
        job.result["boundary_source"] = G.boundary_label()
        job.say(f"Boundaries: {G.boundary_label()}")
        job.result["province_area_ha"] = {f["properties"]["province"]: f["properties"]["area_ha"]
                                          for f in prov_gj["features"]}

        # ---- district / sub-district boundaries (for finer summaries)
        units = {}
        levels = p.get("admin_levels", ["district", "subdistrict"])
        if "district" in levels or "subdistrict" in levels:
            job.stage = "admin"
            dist, lab = G.admin_units("district", aoi)
            if dist:
                dist = AD.attach_parent(dist, prov_gj, ["province"])
                for f in dist["features"]:
                    f["properties"]["district"] = f["properties"].pop("name")
                units["district"] = (dist, ["province", "district"], lab)
                job.say(f"Districts: {len(dist['features'])} ({lab})")
            else:
                job.say("District boundaries not available")
            if "subdistrict" in levels and dist:
                sub, lab2 = G.admin_units("subdistrict", aoi)
                if sub:
                    sub = AD.attach_parent(sub, dist, ["province", "district"])
                    for f in sub["features"]:
                        f["properties"]["subdistrict"] = f["properties"].pop("name")
                    units["subdistrict"] = (sub, ["province", "district", "subdistrict"], lab2)
                    job.say(f"Sub-districts: {len(sub['features'])} ({lab2})")
                else:
                    job.say("Sub-district boundaries not available in the boundary sources")
            if "district" not in levels:
                units.pop("district", None)
        for lvl, (gj, _, lab) in units.items():
            (job.dir / f"{lvl}s.geojson").write_text(json.dumps(gj))
        job.result["admin_levels"] = {lvl: {"file": f"{lvl}s.geojson", "source": lab, "n": len(gj["features"])}
                                      for lvl, (gj, _, lab) in units.items()}
        unit_rows = {lvl: [] for lvl in units}

        job.stage = "hotspots"
        hs = None
        if firms_files:
            raw = H.assign_province(H.load_firms(firms_files, p["viirs_conf"]), prov_gj)
            hs = H.filter_seasons(raw, p["year_from"], p["year_to"])
            H.monthly_counts(hs).to_csv(job.dir / "hotspots_by_province_month.csv", index=False)
            hs[["latitude", "longitude", "acq_date", "province"] +
               [c for c in ["confidence", "frp", "satellite"] if c in hs]].to_csv(
                job.dir / "hotspots_points.csv", index=False)
            job.say(f"VIIRS hotspots in selected seasons: {len(hs):,}")
        else:
            job.say("No FIRMS file: hotspot statistics and accuracy are skipped")

        years = list(range(p["year_from"], p["year_to"] + 1))
        tasks = [(y, per) for y in years for per in periods_for(y, p["mode"], p)]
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

            # ---- independent references: MODIS MCD64A1 + AI burn scars from Landsat
            ref_layers, mcd, scar = {}, None, None
            if p.get("independent_ref", True):
                job.stage = "reference"
                try:
                    mcd = G.mcd64_burned(aoi, per["pre"][1], per["post"][0])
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
                    rng = np.random.default_rng(0)
                    pts["split"] = np.where(rng.random(len(pts)) < 0.5, "calib", "valid")
                    cal, val = pts[pts.split == "calib"], pts[pts.split == "valid"]
                    if p["auto_threshold"] and cal.ref.nunique() == 2:
                        th_auto = H.calibrate_threshold(cal.ref.values, cal.RBR.values)
                    m_fixed = H.accuracy(val.ref.values, (val.RBR >= p["burn_th"]).astype(int).values)
                    m_auto = H.accuracy(val.ref.values, (val.RBR >= th_auto).astype(int).values)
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
                    metrics.append({"year": y, "period": per["id"], "n_hotspots": len(hs_p),
                                    "th_fixed": p["burn_th"], "th_auto": th_auto,
                                    "fixed": m_fixed, "auto": m_auto, **indep})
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
            cls_img = ee.Image.cat([sev, stack.select("RBR").gte(th_auto).unmask(0), G.lulc3()]) \
                .rename(["severity", "burned_auto", "lulc"]).toByte()
            cls_tif = job.dir / f"severity_class_{tag}_{p['stats_scale']}m.tif"
            prog = lambda f, b=base, s=span: setattr(job, "progress", b + s * (0.4 + 0.2 * f))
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
                           "burned_tiles": G.tile_url(stack.select("RBR").gte(th_auto).selfMask(), burned_vis),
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
                G.download_geotiff(stack, aoi, p["raster_scale"],
                                   job.dir / f"RBR_stack_{tag}.tif", -9999.0, "float32", prog)
                G.download_geotiff(ee_cat(sev), aoi, p["raster_scale"],
                                   job.dir / f"severity_lulc_{tag}.tif", 255, "uint8")

        job.stage = "package"
        if area_rows:
            pd.DataFrame(area_rows).to_csv(job.dir / "burn_area_by_province_ha.csv", index=False)
        for lvl, rows in unit_rows.items():
            if rows:
                pd.DataFrame(rows).to_csv(job.dir / f"burn_area_by_{lvl}_ha.csv", index=False)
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
                        "on calibration split (50% of samples), reported on the other 50%; "
                        "burnable mask ESA WorldCover v200"),
             "boundary_source": G.boundary_label(),
             "admin_sources": {lvl: lab for lvl, (_, _, lab) in units.items()}},
            ensure_ascii=False, indent=2))
        job.result.update({"layers": layers, "area": area_rows, "metrics": metrics,
                           "area_units": unit_rows,
                           "hotspots": (H.monthly_counts(hs).to_dict("records") if hs is not None else [])})
        _zip(job)
        job.result["files"] = sorted(f.name for f in job.dir.iterdir() if f.is_file())
        (job.dir / "result.json").write_text(json.dumps(job.result, ensure_ascii=False, default=str))
        job.say("Saving results to cloud storage")
        store.push_dir(job.id, job.dir)
        try:
            write_summary(job)
        except Exception as e:  # noqa: BLE001
            job.say(f"Job index not saved: {e}")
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
