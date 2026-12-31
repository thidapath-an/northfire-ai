"""Automatic checks for REQUIREMENTS.md. Run: ./check.sh  (or: python -m pytest -q tests)"""
import json
import re
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
HTML = (ROOT / "backend" / "static" / "index.html").read_text(encoding="utf-8")
PIPE = (ROOT / "backend" / "pipeline.py").read_text(encoding="utf-8")


def js_func(name):
    m = re.search(r"function " + re.escape(name) + r"\(.*?\n\}", HTML, re.S)
    assert m, f"{name} missing from index.html"
    return m.group(0)


# ---------------------------------------------------------------- area and time
def test_R1_no_field_points_before_area_and_scoped():
    f = js_func("fpScope")
    assert "S.step<2" in f and "sel.size" in f, "field layer must wait for an area (step 2)"
    assert "_inGeom" in js_func("fpRows"), "field layer must be clipped to provinces"


def test_R2_month_view_only_selected_month():
    f = js_func("drawField")
    assert 'V.fmode==="year"||p[4]===1' in f, "month view must draw in-period records only"
    assert "removeLayer(FP.layer)" in f, "only one field layer at a time"


def test_R3_job_area_clip_handles_boundary_file(tmp_path):
    import app as A
    gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"province": "X"},
          "geometry": {"type": "Polygon", "coordinates": [[[99, 19], [100, 19], [100, 20], [99, 20], [99, 19]]]}}]}
    (tmp_path / "provinces.geojson").write_text(json.dumps(gj))
    job = type("J", (), {"result": {"provinces_geojson": "provinces.geojson"}, "dir": tmp_path})()
    df = pd.DataFrame({"latitude": [19.5, 18.0], "longitude": [99.5, 99.5]})
    assert len(A._in_job_area(job, df)) == 1
    assert "typeof pg===\"string\"" in js_func("fpScope"), "browser must load a boundary stored as a file"


def test_R4_monthly_periods_contiguous():
    import pipeline as P
    for y in (2023, 2026):
        pers = P.periods_for(y, "monthly", {"months": ["Jan", "Feb", "Mar", "Apr", "May"]})
        for i, p in enumerate(pers):
            m = i + 1
            assert p["pre"][1] == f"{y}-{m:02d}-01"
            assert p["post"][0] == f"{y}-{m + 1:02d}-01"
            assert p["pre"][0] < p["pre"][1] < p["post"][0] < p["post"][1]


def test_R5_field_window(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    import verify as V
    import pipeline as P
    tif = tmp_path / "severity_class_2023_Mar_60m.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=10, width=10, count=2, dtype="uint8", crs="EPSG:4326",
                       transform=from_origin(99, 20, .01, .01), nodata=255) as w:
        w.write(np.full((10, 10), 2, "uint8"), 1); w.write(np.full((10, 10), 255, "uint8"), 2)
    per = P.periods_for(2023, "monthly", {"months": ["Mar"]})[0]
    df = pd.DataFrame({"latitude": [19.95] * 3, "longitude": [99.05] * 3, "ref": [1] * 3,
                       "date": pd.to_datetime(["2023-03-01", "2023-03-31", "2023-04-01"])})
    r = V.field_results(tmp_path, "2023_Mar", df, per)
    assert r["n_period"] == 2


def test_R6_months_selectable():
    import pipeline as P
    assert [p["id"] for p in P.periods_for(2024, "monthly", {})] == ["Feb", "Mar", "Apr"]
    assert len(P.periods_for(2024, "monthly", {"months": ["Jan", "Feb", "Mar", "Apr", "May"]})) == 5


# ---------------------------------------------------------------- data
def test_R7_field_import_endpoint_and_step3_box():
    app = (ROOT / "backend" / "app.py").read_text()
    assert '"/api/field-import"' in app and 'id="fdBox"' in HTML


def test_R8_import_ids_unique_and_stable(monkeypatch):
    import plots, supa, config as C, requests
    df = pd.DataFrame({"latitude": [19.5, 19.5, 19.5], "longitude": [99.5] * 3, "ref": [1, 1, 1],
                       "date": pd.to_datetime(["2023-03-01"] * 3),
                       "note": ["32103-66-1 · a", "32103-66-2 · b", "32103-66-2 · b"]})
    sent = []
    class R: status_code, text = 201, ""
    monkeypatch.setattr(requests, "post", lambda *a, **k: (sent.append(k["json"]), R())[1])
    monkeypatch.setattr(C, "SUPABASE_URL", "http://x"); monkeypatch.setattr(supa, "_h", lambda e=None: {})
    monkeypatch.setattr(supa, "select", lambda *a, **k: [])
    plots.import_rows(df, "u", "src")
    ids = [r["id"] for b in sent for r in b]
    assert len(ids) == len(set(ids)) == 2


def test_R9_field_loader_works(monkeypatch):
    import pipeline as P, plots as PL, config as C
    monkeypatch.setattr(C, "ENABLED", True)
    monkeypatch.setattr(PL, "query", lambda a=None, b=None: [
        {"id": 1, "lat": 19.5, "lon": 99.5, "observed_at": "2023-03-10T12:00", "status": "burned",
         "severity": "", "officer": "", "source": "x"}])
    gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
          "geometry": {"type": "Polygon", "coordinates": [[[99, 19], [100, 19], [100, 20], [99, 20], [99, 19]]]}}]}
    log = []
    job = type("J", (), {"result": {}, "say": lambda s, m: log.append(m)})()
    assert len(P._load_field(job, gj, [2023])) == 1, log


def test_R10_hotspot_sensors():
    import firms
    assert set(firms.DEFAULT_SATS) >= {"NOAA20", "NOAA21"}
    assert str(firms.END["SNPP"]) == "2026-11-01"


# ---------------------------------------------------------------- method
def test_R11_label_rule():
    assert "RBR_SCAR = 0.10" in PIPE and "RBR_CLEAR = 0.05" in PIPE
    assert "(d <= 375) & (pts.RBR >= RBR_SCAR)" in PIPE and "(d_all > 1000) & (pts.RBR < RBR_CLEAR)" in PIPE
    assert "FIREHIST" in PIPE and "_match_unburned" in PIPE


def test_R12_selection_labels_without_rbr():
    line = [l for l in PIPE.splitlines() if 'pts["ref_test"] = np.where' in l][0]
    assert "RBR" not in line
    # models are scored on hotspot-only labels (out-of-fold), never on RBR-defined labels
    assert "H.accuracy(dev.ref_test[mk].astype(int).values, o[mk])" in PIPE


def test_R13_implausible_never_chosen():
    assert "k not in implausible" in PIPE and "MAX_SHARE_ABS = 0.40" in PIPE


def test_R14_svm_standardised():
    g = (ROOT / "backend" / "gee_engine.py").read_text()
    assert "_standardise" in g and "G.classify_image(stack, clfs[best]" in PIPE


def test_R15_threshold_floor():
    assert "RBR_FLOOR = 0.10" in PIPE and "RBR_FLOOR)" in PIPE


def test_R16_reliability_any_number():
    import verify as V
    assert V.kripp_alpha([[1, 1, 1], [0, 0, 0], [1, 1], [0, 0, 1]]) is not None
    src = (ROOT / "backend" / "verify.py").read_text()
    assert "if len(votes) < 2:" in src and "oa_ci95" in src


def test_R17_unmarked_pixel_is_unburned(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    import verify as V
    tif = tmp_path / "t.tif"
    with rasterio.open(tif, "w", driver="GTiff", height=4, width=4, count=2, dtype="uint8", crs="EPSG:4326",
                       transform=from_origin(99, 20, .01, .01), nodata=255) as w:
        w.write(np.full((4, 4), 2, "uint8"), 1); w.write(np.full((4, 4), 255, "uint8"), 2)
    burn, _ = V.map_at(tif, [99.015], [19.985])
    assert burn[0] == 0


def test_R18_tolerant_field_accuracy():
    src = (ROOT / "backend" / "verify.py").read_text()
    assert "accuracy_90m" in src and "def burned_near" in src


# ---------------------------------------------------------------- interface
def test_R19_thai_district_names():
    assert "const DIST_TH=" in HTML and "เมืองเชียงราย" in HTML and "districtAt(" in HTML


def test_R20_layer_panel_reopens():
    assert "#lyrToggle{display:block" in HTML and "_lyrFit" in HTML


def test_R21_inline_errors_and_file_chip():
    assert "function errBox(" in HTML and "function fileChip(" in HTML
    for fn in ("fdInit", "fdLoad"):
        assert "alert(" not in js_func(fn)


def test_R22_users_admin_only():
    assert 'V.me.role!=="admin"' in js_func("openUsers")


def test_frontend_script_parses(tmp_path):
    import shutil, subprocess
    if not shutil.which("node"):
        pytest.skip("node not installed")
    js = "\n".join(re.findall(r"<script>(.*?)</script>", HTML, re.S))
    f = tmp_path / "x.js"; f.write_text(js)
    assert subprocess.run(["node", "--check", str(f)]).returncode == 0


# ---------------------------------------------------------------- validation design
def test_R23_block_size_from_variogram():
    import cv as CV
    rng = np.random.default_rng(0)
    lon, lat = rng.uniform(99.5, 100.3, 600), rng.uniform(19.5, 20.3, 600)
    # smooth field with ~10 km structure plus noise
    val = np.sin(lon * 110 / 10) + np.cos(lat * 110 / 10) + rng.normal(0, .2, 600)
    v = CV.variogram_range(lon, lat, val)
    assert v["range_km"] is None or 2 <= CV.block_size_km(v) <= 20
    assert CV.block_size_km({"range_km": None}) == 5.0


def test_R24_spatial_kfold_no_block_split():
    import cv as CV
    rng = np.random.default_rng(1)
    lon, lat = rng.uniform(99.5, 100.5, 800), rng.uniform(19.5, 20.5, 800)
    lab = (rng.random(800) < .5).astype(float)
    blocks = CV.block_ids(lon, lat, 8)
    k, folds = CV.assign_folds(blocks, lab, 10)
    assert k == 10
    for b in set(blocks):
        assert len(set(folds[blocks == b])) == 1      # a block never spans two folds
    assert "oof" in PIPE and 'p.get("cv_folds", 10)' in PIPE


def test_R25_leave_one_year_out():
    assert "def _temporal_validation" in PIPE and 'job.result["temporal_validation"]' in PIPE
    assert "function loyoHTML(" in HTML


def test_R24a_cv_uses_no_gee_quota():
    assert "CV.fit_predict(tr, tr.ref.values, te, G.MFEAT)" in PIPE
    seg = PIPE[PIPE.index("def _temporal_validation"):PIPE.index("def _field_block_test")]
    assert "G.compare_models" not in seg and "CV.fit_predict" in seg


def test_R26_field_split_by_range():
    assert "_field_for_period(job, tag, field_all, per, img_pts, bkm)" in PIPE
    import cv as CV
    a = CV.hold_blocks(np.array([99.9, 100.2]), np.array([19.1, 20.0]), 12.0)
    b = CV.hold_blocks(np.array([99.9, 100.2, 98.0]), np.array([19.1, 20.0, 18.0]), 12.0)
    assert list(a) == list(b[:2])                      # same point, same split, whatever else is in the batch


def test_R27_training_kept_away_from_test():
    import cv as CV
    near = CV.near_any(np.array([100.0, 100.5]), np.array([19.0, 19.0]), np.array([100.01]), np.array([19.0]), 5)
    assert list(near) == [True, False]
    assert "c_all = c_all[~near]" in PIPE


def test_R24b_no_field_leak_into_cv_folds_and_final_threshold():
    assert "fk = ftr[~CV.near_any(ftr.lon.values, ftr.lat.values, te.lon.values, te.lat.values, bkm)]" in PIPE
    assert "th_auto = max(H.calibrate_threshold(dev.ref_clean[has_tr]" in PIPE


# ---------------------------------------------------------------- field data governance
GOV = (ROOT / "supabase" / "field_governance.sql").read_text()
FIELD = (ROOT / "backend" / "static" / "field.html").read_text()


def test_R28_scope_by_role():
    import fieldgov as FG
    assert FG.scope_filter({"role": "admin", "id": "a"}) == {}
    assert FG.scope_filter({"role": "officer", "id": "o"}) == {"user_id": "eq.o"}
    assert 'create policy "plots: read"' in GOV and "public.manages(province)" in GOV
    app = (ROOT / "backend" / "app.py").read_text()
    assert "def field_summary(user: dict = Depends(A.researcher))" in app


def test_R29_province_from_coordinates():
    assert "new.province := public.province_at(new.lat, new.lon)" in GOV


def test_R30_review_rules():
    assert "OWN_RECORD_REVIEW" in GOV and "REVIEW_NOT_ALLOWED" in GOV
    assert "review_status <> 'approved'" in GOV


def test_R31_analyses_use_approved_only():
    pl = (ROOT / "backend" / "plots.py").read_text()
    assert 'params["review_status"] = "eq.approved"' in pl and '"officer"' not in pl.split("def query")[1].split("def to_frame")[0]


def test_R32_duplicates_blocked():
    assert "DUPLICATE_POINT" in GOV and "async function findDup(" in FIELD


def test_R33_field_app_feedback():
    assert ".badge.on{background:#15803d" in FIELD and 'id="done"' in FIELD and "function chip(r)" in FIELD


def test_dashboard_aggregates():
    import pandas as pd
    import fieldgov as FG
    df = pd.DataFrame([dict(id="1", user_id="u", lat=19.9, lon=99.9, observed_at="2025-03-02T05:00:00+00:00",
                            status="burned", source="mobile_gps", officer="a", province="Chiang Rai",
                            review_status="pending", gps_accuracy_m=9, photos=["x"])])
    d = FG.dashboard(df, uid="v", manages=lambda p: p == "Chiang Rai")
    assert d["pending"] == 1 and d["queue"][0]["can_review"] and d["by_province_month"]["Chiang Rai"]["2025-03"]["n"] == 1
    d = FG.dashboard(df, uid="u", manages=lambda p: True)
    assert not d["queue"][0]["can_review"]          # own record


def test_R34_my_records_only_open_items():
    assert 'in("review_status",["pending","rejected"])' in FIELD and "async function loadHist(" in FIELD
    assert ".range(H.page*20,H.page*20+19)" in FIELD and '.gte("lat",rec.lat-0.0003)' in FIELD


def test_R35_daily_digest():
    import notify as N
    pend = [dict(id="1", user_id="o", province="Chiang Rai", created_at="2026-12-23T01:00:00Z"),
            dict(id="2", user_id="r", province="Chiang Rai", created_at="2026-12-23T01:00:00Z"),
            dict(id="3", user_id="o", province="Nan", created_at="2026-12-10T01:00:00Z")]
    m = N.build_digests(pend, [{"id": "r", "email": "r@x"}], {"r": ["Chiang Rai"]}, ["a@x"], now="2026-12-24T01:00:00Z")
    assert m[0]["to"] == ["r@x"] and "รอตรวจ 1 จุด" in m[0]["subject"]          # not their own record, not Nan
    assert m[1]["to"] == ["a@x"] and "ไม่มีผู้ตรวจ 1" in m[1]["body"] and "ค้างเกิน 3 วัน 1" in m[1]["body"]
    assert N.build_digests([], [], {}, ["a@x"]) == []                               # nothing waiting: no mail
    app = (ROOT / "backend" / "app.py").read_text()
    assert "hmac.compare_digest(x_cron_token, C.CRON_TOKEN)" in app


def test_R36_late_entry():
    assert 'id="quickBtn"' in FIELD and "rec.sent||rec.draft" in FIELD and "function fillDraft(" in FIELD
    assert "FUTURE_DATE" in GOV and "days>30&&!$(\"#note\").value.trim()" in FIELD


def test_R37_queue_shows_origin_and_lag():
    import fieldgov as FG
    assert FG._lag_days("2026-03-01T00:00:00Z", "2026-03-11T00:00:00Z") == 10.0
    html = (ROOT / "backend" / "static" / "index.html").read_text()
    assert "function locName(src)" in html


def test_R36a_many_quick_pins_a_day():
    assert "function draftMarkers(seq)" in FIELD and 'confirm(t("qNear"))' in FIELD


def test_R36b_auto_pin_foreground_only():
    assert "const AP_R=50, AP_MIN=10, AP_MAXH=4;" in FIELD and 'navigator.wakeLock.request("screen")' in FIELD
    assert "draft:true,auto:true" in FIELD          # auto pins are drafts, never sent by themselves


def test_R38_field_check_scores_test_blocks_only():
    v = (ROOT / "backend" / "verify.py").read_text()
    assert 'CV.hold_blocks(d.longitude.values, d.latitude.values, float(block_km), 0.4)' in v
    assert '"accuracy_test"' in v and "V.field_results(job.dir, tag, df, per, bkm)" in (ROOT / "backend" / "app.py").read_text()
    # the field split of the run and of the check must be the same function
    assert "return CV.hold_blocks(lon, lat, size_km, 0.4)" in PIPE


def test_i18n_keys_present_in_both_languages():
    """Every key used as t("...") in the main page exists in both the Thai and the English dictionary."""
    import re
    th = HTML[HTML.index("th:{"):HTML.index("en:{")]
    en = HTML[HTML.index("en:{"):]
    for k in ("fsTest", "fs90", "fdLoc", "cvNote", "lyT", "uBounds"):
        assert th.count(k + ":") >= 1 and en.count(k + ":") >= 1, k


def test_job_folder_restored_or_clear_error(tmp_path, monkeypatch):
    """A finished job opened on a machine without its folder is fetched back from storage;
    if that is impossible the API says so in words, not with a raw 'No such file' error."""
    import pipeline as P
    monkeypatch.setattr(P, "JOBS_DIR", tmp_path)
    job = P.Job(id="abc123", params={}); job.status = "done"
    pulled = []
    def fake_pull(jid, d, only=None):
        pulled.append(jid); d.mkdir(parents=True, exist_ok=True); (d / "severity_class_2025_Mar_60m.tif").write_bytes(b"x")
    monkeypatch.setattr(P.store, "pull", fake_pull)
    assert not (tmp_path / "abc123").exists()
    assert P.ensure_local(job) and pulled == ["abc123"]
    assert P.ensure_local(job) and pulled == ["abc123"]        # already there: no second download
    app = (ROOT / "backend" / "app.py").read_text()
    assert "if not P.ensure_local(job, tag):" in app


def test_interpretation_chips_cached(tmp_path):
    """Interpretation images are small cached chips around each point, not province-wide tiles only."""
    import chips as CH
    (s, w), (n, e) = CH.bounds(19.0, 100.0)
    assert abs((n - s) * 111320 - 1600) < 1 and abs((e - w) * 111320 * 0.9455 - 1600) < 5
    f = CH.path(tmp_path, "2025_Apr", 7, "post"); f.parent.mkdir(parents=True); f.write_bytes(b"png")
    assert CH.make(tmp_path, "2025_Apr", 7, "post", 19.0, 100.0, {}, 0.6) == f      # cached: no Earth Engine call
    assert "function showChip(p)" in HTML and "chipUrl(q,k)" in HTML


def test_dashboard_before_governance_sql():
    fg = (ROOT / "backend" / "fieldgov.py").read_text()
    assert 'df.attrs["governance"] = False' in fg and 'fdNoGov' in HTML


def test_dashboard_accepts_empty_filters():
    """The year boxes start empty; the API must take "" as "no limit", not fail.
    Calls the endpoint function directly (no HTTP test client, which needs an extra package)."""
    import app as APP, config as C, fieldgov as FG, pandas as pd
    old = (C.ENABLED, FG.fetch)
    C.ENABLED, FG.fetch = True, (lambda *a, **k: pd.DataFrame())
    try:
        for y0, y1 in (("", ""), ("2023", "2025"), ("", "2025")):
            r = APP.field_dashboard(prov="", y0=y0, y1=y1, months="2,3,4", user={"id": "u", "role": "officer"})
            assert r["enabled"] and r["n"] == 0
    finally:
        C.ENABLED, FG.fetch = old
    assert 'class="hbtn app" id="fdashBtn"' in HTML


def test_only_assigned_provinces_offered_and_enforced():
    app = (ROOT / "backend" / "app.py").read_text()
    assert "ไม่มีสิทธิ์วิเคราะห์จังหวัดที่ไม่ได้รับผิดชอบ" in app          # server refuses other provinces
    assert "const allowedProv=()=>" in HTML and "allowedProv().map(" in HTML
    assert "d.my_provinces&&d.my_provinces.length?d.my_provinces" in HTML


def test_restore_only_needed_period(tmp_path, monkeypatch):
    """On Cloud Run a job's rasters are fetched back per period, not the whole job at once."""
    import pipeline as P
    monkeypatch.setattr(P, "JOBS_DIR", tmp_path)
    job = P.Job(id="j1", params={}); job.status = "done"
    got = []
    def fake_pull(jid, d, only=None):
        d.mkdir(parents=True, exist_ok=True)
        for n in ("severity_class_2025_Mar_60m.tif", "severity_class_2025_Apr_60m.tif", "result.json"):
            if only is None or only(n) or n == "result.json":
                got.append(n); (d / n).write_bytes(b"x")
    monkeypatch.setattr(P.store, "pull", fake_pull)
    assert P.ensure_local(job, "2025_Mar")
    assert "severity_class_2025_Apr_60m.tif" not in got
    assert 'const btn=$("#vStart")' in HTML and "vBusyD" in HTML


def test_container_has_raster_library():
    d = (ROOT / "Dockerfile").read_text()
    assert "libexpat1" in d and "import rasterio" in d


def test_prior_em_recovers_prevalence():
    import numpy as np, prior as PR
    rng = np.random.default_rng(0)
    y = rng.random(20000) < 0.08
    s = np.where(y, rng.normal(1.2, 1, 20000), rng.normal(-1.2, 1, 20000))
    p = 1 / (1 + np.exp(-2.4 * s))          # posterior under a 0.5 prior
    pi = PR.em_prevalence(p, 0.5)
    assert abs(pi - 0.08) < 0.02
    t = PR.threshold(0.5, pi)
    assert t > 0.5 and (p >= t).mean() < (p >= 0.5).mean()
    assert abs(PR.threshold(0.5, 0.5) - 0.5) < 1e-9


def test_prior_wired_into_pipeline():
    src = (ROOT / "backend" / "pipeline.py").read_text()
    assert "PR.robust_threshold" in src and '"prior": prior_info' in src and "pthr.get(best, 0.5)" in src
    g = (ROOT / "backend" / "gee_engine.py").read_text()
    assert 'setOutputMode("PROBABILITY")' in g and "gte(threshold)" in g


def test_guide_rules():
    h = (ROOT / "backend" / "static" / "index.html").read_text()
    for k in ["ตรวจ 4 ข้อ", "ไฟใต้เรือนยอด", "Four checks", "Surface fire under canopy", "guideSeen()"]:
        assert k in h, k


def test_prior_bounded_never_empty():
    import numpy as np, prior as PR
    rng = np.random.default_rng(1)
    p = np.r_[np.zeros(2400), rng.uniform(0, 0.4, 300), rng.uniform(0.5, 1, 300)]
    pi, t, pi_em, bounded = PR.robust_threshold(p, 0.714, 0.06)
    assert pi_em < 0.001 and bounded            # the failure seen in December 2026
    assert 0.06 <= pi <= 0.15 and 0.02 <= t <= 0.98
    assert (p >= t).mean() > 0.02               # the map is not empty


def test_prior_bounded_keeps_good_estimate():
    import numpy as np, prior as PR
    rng = np.random.default_rng(0)
    y = rng.random(20000) < 0.08
    s = np.where(y, rng.normal(1.2, 1, 20000), rng.normal(-1.2, 1, 20000))
    p = 1 / (1 + np.exp(-2.4 * s))
    pi, t, pi_em, bounded = PR.robust_threshold(p, 0.5, 0.05)
    assert not bounded and abs(pi - 0.08) < 0.02


def test_low_share_rejected():
    assert "MIN_SHARE_X" in PIPE and "PR.robust_threshold" in PIPE and "implausible |= low" in PIPE


def test_bounded_models_last():
    assert '.get("bounded")] or ok' in PIPE


def test_transfer_split_by_province():
    import numpy as np, pipeline as P
    gj = {"features": [{"properties": {"province": "Lampang"},
                        "geometry": {"type": "Polygon", "coordinates": [[[99, 18], [100, 18], [100, 19], [99, 19], [99, 18]]]}}]}
    m = P._in_provinces(gj, ["Lampang"], np.array([99.5, 100.5]), np.array([18.5, 18.5]))
    assert m.tolist() == [True, False]


def test_transfer_wired():
    assert 'job.params.get("test_provinces")' in PIPE and 'pts.loc[in_tp, "ref_clean"] = np.nan' in PIPE
    assert 'pts.loc[in_tp, "ref_test"] = np.nan' in PIPE
    a = (ROOT / "backend" / "app.py").read_text()
    assert "test_provinces: list[str] = []" in a
    h = (ROOT / "backend" / "static" / "index.html").read_text()
    assert 'id="tprov"' in h and "test_provinces:" in h and "tpT:" in h


def test_R44_blind_interpretation_controls():
    h = (ROOT / "backend" / "static" / "index.html").read_text()
    # the question and the guide state the 60 m circle and the >= 50 % rule, in both languages
    assert "at least half (≥ 50%) of the 60 m reference circle" in h
    assert "อย่างน้อยครึ่งหนึ่ง (≥ 50%) ของวงกลมอ้างอิง 60 ม." in h
    assert "centre pixel" not in h and "hotspots nearby" not in h
    # outside joint review, hotspot, high-resolution and Planet controls are not offered and are switched off
    assert 'concat(RV?[["hr","🔍",L2.imHr]]' in h
    assert '${RV?`<button class="chip ${V.hs?"on":""}" id="lHs">' in h
    assert 'if(!RV&&(V.hs||V.img==="hr"' in h
    # the comparison inset draws the true 60 m circle and 240 m ring, not a fixed-size dot
    assert "window.cmpMarker=L.layerGroup" in h and "#cmpBox:after" not in h


def test_R45_field_paired_file():
    s = (ROOT / "backend" / "pipeline.py").read_text()
    # each report keeps its id and date through the evaluation
    assert 'ev["rec_id"]' in s and 'ev["rec_date"]' in s
    # every classifier's 0/1 output on the field test records is kept, with its score and 0.5 result
    assert "field_pred[m] = pred[:nf]" in s and "field_prob[m] = np.array(prob)[:nf]" in s
    assert 'fp["pred05_" + m]' in s and 'fp["score_" + m]' in s
    # RBR at both thresholds, block id and the selected method sit on the same rows; the file is written per period
    assert '"rbr_fixed"' in s and '"rbr_auto"' in s and '"block_id": CV.block_ids(' in s and '"pred_selected"' in s
    assert 'field_paired_{tag}.csv' in s and "paired field file not written" in s


def test_R46_reimport_skips_duplicates(monkeypatch):
    import plots, supa, config as C, requests
    stored = [{"id": "imp-old1", "lat": 18.5, "lon": 99.5, "observed_at": "2026-03-10T05:00:00+00:00",
               "status": "burned", "note": "32103-69-7 · a"},
              {"id": "imp-old2", "lat": 18.7, "lon": 99.7, "observed_at": "2026-03-11T05:00:00+00:00",
               "status": "burned", "note": ""}]
    df = pd.DataFrame({"latitude": [18.50005, 18.5, 18.70010, 18.8, 18.5],
                       "longitude": [99.50005, 99.5, 99.70010, 99.8, 99.5],
                       "ref": [1, 1, 1, 1, 0],
                       "date": pd.to_datetime(["2026-03-10", "2026-03-10", "2026-03-11", "2026-03-12", "2026-03-10"]),
                       "note": ["32103-69-7 · revised", "32103-69-8 · b", "no number", "new", "32103-69-9 · c"]})
    sent = []
    class R: status_code, text = 201, ""
    monkeypatch.setattr(requests, "post", lambda *a, **k: (sent.append(k["json"]), R())[1])
    monkeypatch.setattr(C, "SUPABASE_URL", "http://x"); monkeypatch.setattr(supa, "_h", lambda e=None: {})
    monkeypatch.setattr(supa, "select", lambda *a, **k: stored)
    out = plots.import_rows(df, "u", "src_v2")
    rows = [r for b in sent for r in b]
    # same report again (7 m away, same day, status and report number) and a record with no number: skipped
    assert out["duplicates"] == 2 and out["imported"] == 3 and len(rows) == 3
    kept = {(round(r["lat"], 5), r["note"][:10]) for r in rows}
    # another report number at the same place and day, a new place, and a different status stay
    assert (18.5, "32103-69-8") in kept and (18.8, "new") in kept and (18.5, "32103-69-9") in kept
    # if the check cannot run, nothing is imported
    sent.clear()
    def boom(*a, **k): raise RuntimeError("offline")
    monkeypatch.setattr(supa, "select", boom)
    import pytest
    with pytest.raises(ValueError):
        plots.import_rows(df, "u", "src_v2")
    assert sent == []
