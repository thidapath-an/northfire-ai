"""GISTDA API Gateway: drought recurrence (sub-district, 2018-2023) and latest burnt area.

Endpoints as documented by GISTDA (Postman):
  v1.1 drought-recurrence ?api_key&lat&lon | ?api_key&area=<GeoJSON Feature>
       -> [{subdistrict_name, district_name, province_name, total, detail:[{year, freq}], area?, geom?}]
  v1.2 burnt-area-latest  ?api_key&lat&lon | ?api_key&area=<GeoJSON Feature>
       -> {result: "burnt" | "not burnt" | "no data in this area", data_date, update}
The key comes from the GISTDA_API_KEY environment variable (.env locally, Secret Manager on Cloud Run).
Drought results are cached on disk, so the gateway is called once per area.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

import requests

BASE = "https://api-gateway.gistda.or.th/api/2.0/resources/gi-service"
DROUGHT = f"{BASE}/v1.1/disasters/drought-recurrence"
BURNT = f"{BASE}/v1.2/disasters/burnt-area-latest"
CACHE = Path(__file__).parent / "data" / "gistda"
CACHE.mkdir(parents=True, exist_ok=True)
STATE: dict = {"status": "idle", "done": 0, "total": 0, "log": []}


def key() -> str:
    return os.environ.get("GISTDA_API_KEY", "").strip()


def enabled() -> bool:
    return bool(key())


class GistdaError(RuntimeError):
    def __init__(self, status: int, msg: str):
        super().__init__(f"GISTDA {status}: {msg}")
        self.status = status


def _get(url: str, params: dict, timeout=60):
    if not enabled():
        raise GistdaError(0, "GISTDA_API_KEY is not set")
    r = requests.get(url, params={"api_key": key(), **params}, timeout=timeout)
    if r.status_code != 200:
        detail = r.text[:200]
        try:
            detail = r.json().get("detail", detail)
        except Exception:  # noqa: BLE001
            pass
        raise GistdaError(r.status_code, str(detail))
    if not r.text.strip():
        return []                          # the gateway answers an empty body when nothing is found
    try:
        return r.json()
    except ValueError:
        raise GistdaError(200, "GISTDA sent a non-JSON answer: " + r.text[:120].replace("\n", " "))


def _feature(x0, y0, x1, y1) -> str:
    return json.dumps({"type": "Feature", "properties": {}, "geometry": {
        "type": "Polygon", "coordinates": [[[x0, y1], [x0, y0], [x1, y0], [x1, y1], [x0, y1]]]}},
        separators=(",", ":"))


# ---------------------------------------------------------------- burnt area (single point, live)
def burnt_at(lat: float, lon: float) -> dict:
    return _get(BURNT, {"lat": round(lat, 6), "lon": round(lon, 6)}, timeout=20)


# ---------------------------------------------------------------- drought recurrence (tiled, cached)
def _tile(x0, y0, x1, y1, depth, out: dict, say):
    """Ask for one box; if the gateway refuses it as too big, split it in four (up to 4 levels)."""
    try:
        rows = _get(DROUGHT, {"area": _feature(round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))}, timeout=120)
    except GistdaError as e:
        if e.status in (400, 413, 414, 500, 504) and depth < 4:
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            for b in ((x0, y0, mx, my), (mx, y0, x1, my), (x0, my, mx, y1), (mx, my, x1, y1)):
                _tile(*b, depth + 1, out, say)
            return
        raise
    for r in rows if isinstance(rows, list) else []:
        k = (r.get("province_name"), r.get("district_name"), r.get("subdistrict_name"))
        out[k] = r
    time.sleep(0.5)            # be gentle with the gateway


def fetch_drought(provinces_gj: dict, tile_deg: float = 0.25) -> dict:
    """Fetch every sub-district touching the selected provinces. Returns a summary; writes the cache."""
    from shapely.geometry import box, shape
    out, log = {}, STATE["log"]
    say = lambda m: (log.append(time.strftime("%H:%M:%S ") + m), print("GISTDA:", m))
    tiles = []
    for f in provinces_gj["features"]:
        g = shape(f["geometry"])
        x0, y0, x1, y1 = g.bounds
        x = x0
        while x < x1:
            y = y0
            while y < y1:
                b = (x, y, min(x + tile_deg, x1), min(y + tile_deg, y1))
                if g.intersects(box(*b)):
                    tiles.append(b)
                y += tile_deg
            x += tile_deg
    STATE.update(status="running", done=0, total=len(tiles))
    say(f"{len(tiles)} tiles of {tile_deg} deg")
    for b in tiles:
        _tile(*b, 0, out, say)
        STATE["done"] += 1
    rows = list(out.values())
    (CACHE / "drought_recurrence.json").write_text(json.dumps(rows, ensure_ascii=False))
    feats = [{"type": "Feature", "geometry": r["geom"] if isinstance(r.get("geom"), dict) else json.loads(r["geom"]),
              "properties": {k: r.get(k) for k in ("subdistrict_name", "district_name", "province_name", "total", "area")}
              | {f"y{d['year']}": d.get("freq", d.get("frequency")) for d in r.get("detail", [])}}
             for r in rows if r.get("geom")]
    if feats:
        (CACHE / "drought_recurrence.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": feats},
                                                                     ensure_ascii=False))
    s = summary()
    STATE.update(status="done")
    say(f"done: {s['n_subdistricts']} sub-districts, polygons: {s['has_geom']}")
    return s


def start_fetch(provinces_gj: dict):
    if STATE["status"] == "running":
        return
    STATE["log"] = []

    def run():
        try:
            fetch_drought(provinces_gj)
        except Exception as e:  # noqa: BLE001
            STATE.update(status="error", error=str(e))
            STATE["log"].append(f"error: {e}")
    threading.Thread(target=run, daemon=True).start()


def summary() -> dict:
    p = CACHE / "drought_recurrence.json"
    if not p.exists():
        return {"n_subdistricts": 0, "has_geom": False}
    rows = json.loads(p.read_text())
    tot = [r.get("total", 0) or 0 for r in rows]
    years = sorted({d["year"] for r in rows for d in r.get("detail", [])})
    return {"n_subdistricts": len(rows), "years": years,
            "by_total": {str(k): tot.count(k) for k in sorted(set(tot))},
            "has_geom": (CACHE / "drought_recurrence.geojson").exists(),
            "fetched": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))}


def table() -> list[dict]:
    """One row per sub-district: names, total and the frequency of every year (for module C)."""
    p = CACHE / "drought_recurrence.json"
    if not p.exists():
        return []
    out = []
    for r in json.loads(p.read_text()):
        row = {"province_th": r.get("province_name"), "district_th": r.get("district_name"),
               "subdistrict_th": r.get("subdistrict_name"), "drought_total": r.get("total"), "area_rai": r.get("area")}
        for d in r.get("detail", []):
            row[f"drought_{d['year']}"] = d.get("freq", d.get("frequency"))
        out.append(row)
    return out


# ---------------------------------------------------------------- burnt area, last 365 days (tiled polygons)
BURNT365 = f"{BASE}/v1.2/disasters/burnt-area-latest-365"
BSTATE: dict = {"status": "idle", "done": 0, "total": 0, "log": []}
_B_FILE = CACHE / "burnt365.geojson"


def _geom_of(r: dict):
    from shapely.geometry import shape
    from shapely import wkt
    g = r.get("geom") or r.get("geometry") or r.get("the_geom")
    if g is None:
        return None
    if isinstance(g, str):
        g = g.strip()
        g = json.loads(g) if g.startswith("{") else wkt.loads(g.split(";", 1)[-1])
        return g if not isinstance(g, dict) else shape(g)
    return shape(g)


def _rows_of(resp) -> list[dict]:
    """The gateway may answer with a list, a FeatureCollection or {data|result: [...]}."""
    if isinstance(resp, list):
        return resp
    if isinstance(resp, dict):
        if resp.get("type") == "FeatureCollection":
            return [{**(f.get("properties") or {}), "geometry": f.get("geometry")} for f in resp.get("features", [])]
        for k in ("data", "result", "features", "items"):
            if isinstance(resp.get(k), list):
                return _rows_of(resp[k])
    return []


def burnt365_at(lat: float, lon: float) -> dict:
    """Point check against the last 365 days: normalised to {burnt, dates, raw}."""
    resp = _get(BURNT365, {"lat": round(lat, 6), "lon": round(lon, 6)}, timeout=20)
    rows = _rows_of(resp)
    if isinstance(resp, dict) and "result" in resp and not isinstance(resp["result"], list):
        return {"burnt": resp["result"] == "burnt", "result": resp["result"],
                "dates": [d for d in (resp.get("data_date"), resp.get("update")) if d], "raw": resp}
    dates = sorted({str(v)[:10] for r in rows for k, v in r.items()
                    if v and any(w in k.lower() for w in ("date", "acq", "time", "detect"))})
    return {"burnt": bool(rows), "n": len(rows), "dates": dates[:5],
            "raw": {k: v for k, v in (rows[0].items() if rows else []) if k not in ("geom", "geometry", "the_geom")}}


def _btile(x0, y0, x1, y1, depth, out: dict):
    try:
        resp = _get(BURNT365, {"area": _feature(round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))}, timeout=120)
    except GistdaError as e:
        if e.status in (400, 413, 414, 500, 504) and depth < 4:
            mx, my = (x0 + x1) / 2, (y0 + y1) / 2
            for b in ((x0, y0, mx, my), (mx, y0, x1, my), (x0, my, mx, y1), (mx, my, x1, y1)):
                _btile(*b, depth + 1, out)
            return
        raise
    for r in _rows_of(resp):
        try:
            g = _geom_of(r)
        except Exception:  # noqa: BLE001
            continue
        if g is None or g.is_empty:
            continue
        props = {k: v for k, v in r.items() if k not in ("geom", "geometry", "the_geom") and not isinstance(v, (dict, list))}
        out[g.wkb_hex[:200] + str(round(g.area, 10))] = (g, props)      # same scar from two tiles counts once
    time.sleep(0.5)


def fetch_burnt365(provinces_gj: dict, tile_deg: float = 0.25) -> dict:
    from shapely.geometry import box, shape, mapping
    log = BSTATE["log"]
    tiles = []
    for f in provinces_gj["features"]:
        g = shape(f["geometry"])
        x0, y0, x1, y1 = g.bounds
        x = x0
        while x < x1:
            y = y0
            while y < y1:
                b = (x, y, min(x + tile_deg, x1), min(y + tile_deg, y1))
                if g.intersects(box(*b)):
                    tiles.append(b)
                y += tile_deg
            x += tile_deg
    BSTATE.update(status="running", done=0, total=len(tiles))
    out = {}
    for b in tiles:
        _btile(*b, 0, out)
        BSTATE["done"] += 1
    feats = [{"type": "Feature", "geometry": mapping(g), "properties": p} for g, p in out.values()]
    _B_FILE.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False))
    log.append(time.strftime("%H:%M:%S ") + f"done: {len(feats)} burnt polygons")
    BSTATE.update(status="done")
    return burnt365_summary()


def start_burnt365(provinces_gj: dict):
    if BSTATE["status"] == "running":
        return
    BSTATE["log"] = []

    def run():
        try:
            fetch_burnt365(provinces_gj)
        except Exception as e:  # noqa: BLE001
            BSTATE.update(status="error", error=str(e))
    threading.Thread(target=run, daemon=True).start()


def burnt365_summary() -> dict:
    if not _B_FILE.exists():
        return {"n": 0}
    gj = json.loads(_B_FILE.read_text())
    return {"n": len(gj["features"]), "fetched": time.strftime("%Y-%m-%d %H:%M", time.localtime(_B_FILE.stat().st_mtime)),
            "fields": sorted({k for f in gj["features"][:50] for k in f["properties"]})}
