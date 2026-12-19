"""
NorthFire-AI : Earth Engine processing engine (runs server-side).

ต่อยอดจาก Anucharn et al. (2025, IJG 21(4)) [RBR/dNBR/dNDVI + VIIRS validation]
และ WildfireGO (ASI 2026, 9, 136) [multi-source web platform].

All heavy computation runs on Google Earth Engine; results are pulled back to
this server (tiles, tables, GeoTIFFs) so users download directly from the web UI.
"""
from __future__ import annotations

import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ee
import requests

# ---------------------------------------------------------------- constants
PROVINCES = {
    "Chiang Mai": "เชียงใหม่", "Chiang Rai": "เชียงราย", "Lampang": "ลำปาง",
    "Lamphun": "ลำพูน", "Mae Hong Son": "แม่ฮ่องสอน", "Nan": "น่าน",
    "Phayao": "พะเยา", "Phrae": "แพร่", "Uttaradit": "อุตรดิตถ์",
}
CLASS_NAMES = ["ER_high", "ER_low", "Unburned", "Low", "ModLow", "ModHigh", "High"]
SEV_PALETTE = ["1a9850", "91cf60", "f7f7f7", "fee08b", "fdae61", "f46d43", "a50026"]
S2_START_YEAR = 2019  # S2 L2A coverage over Thailand is reliable from the 2019 fire season


def init_ee() -> None:
    """Service account (production) or local default credentials (dev)."""
    project = os.environ.get("GEE_PROJECT")
    key_file = os.environ.get("GEE_KEY_FILE")
    if key_file:
        email = json.load(open(key_file))["client_email"]
        creds = ee.ServiceAccountCredentials(email, key_file)
        ee.Initialize(creds, project=project)
    else:
        # Cloud Run / local `gcloud auth application-default login`: Application Default Credentials
        import google.auth
        creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/earthengine",
                                               "https://www.googleapis.com/auth/cloud-platform"])
        ee.Initialize(creds, project=project)


# ---------------------------------------------------------------- AOI
BOUNDARY_SOURCES = [
    # (asset, filter field, filter value, name field, label)
    ("WM/geoLab/geoBoundaries/600/ADM1", "shapeGroup", "THA", "shapeName", "geoBoundaries v6 ADM1"),
    ("FAO/GAUL/2015/level1", "ADM0_NAME", "Thailand", "ADM1_NAME", "FAO GAUL 2015 level 1"),
]
_BND: dict = {}


def _norm(x: str) -> str:
    import re
    x = x.lower().replace("province", "").replace("changwat", "")
    return re.sub(r"[^a-z]", "", x)


def _resolve_boundaries():
    """Pick the first source that contains all 9 provinces; map its names to ours."""
    if _BND:
        return _BND
    want = {_norm(k): k for k in PROVINCES}
    for asset, ff, fv, nf, label in BOUNDARY_SOURCES:
        try:
            fc = ee.FeatureCollection(asset).filter(ee.Filter.eq(ff, fv))
            raw = fc.aggregate_array(nf).distinct().getInfo()
            m = {r: want[_norm(r)] for r in raw if _norm(r) in want}
            if len(set(m.values())) == len(PROVINCES):
                _BND.update(fc=fc, field=nf, map=m, label=label)
                return _BND
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("No boundary source contains all 9 provinces")


ADMIN_SOURCES = {
    # level: [(asset, filter field, filter value, name field, label), ...] first one that works is used
    "district": [("WM/geoLab/geoBoundaries/600/ADM2", "shapeGroup", "THA", "shapeName", "geoBoundaries v6 ADM2"),
                 ("FAO/GAUL/2015/level2", "ADM0_NAME", "Thailand", "ADM2_NAME", "FAO GAUL 2015 level 2")],
    "subdistrict": [("WM/geoLab/geoBoundaries/600/ADM3", "shapeGroup", "THA", "shapeName", "geoBoundaries v6 ADM3")],
}


def admin_units(level: str, aoi) -> tuple:
    """District or sub-district polygons touching the AOI as GeoJSON (name, area_ha), plus source label.
    Returns (None, None) when no source is available."""
    for asset, ff, fv, nf, label in ADMIN_SOURCES[level]:
        try:
            fc = (ee.FeatureCollection(asset).filter(ee.Filter.eq(ff, fv)).filterBounds(aoi)
                  .map(lambda f, nf=nf: ee.Feature(f.geometry().simplify(30),
                                                   {"name": f.get(nf),
                                                    "area_ha": f.geometry().area(10).divide(1e4)})))
            gj = fc.getInfo()
            if gj.get("features"):
                return gj, label
        except Exception:  # noqa: BLE001
            continue
    return None, None


def boundary_label() -> str:
    return _resolve_boundaries()["label"]


def provinces_fc(names: list[str]) -> ee.FeatureCollection:
    b = _resolve_boundaries()
    raws = [r for r, k in b["map"].items() if k in names]
    lut = ee.Dictionary(b["map"])
    nf = b["field"]
    return (b["fc"].filter(ee.Filter.inList(nf, raws))
            .map(lambda f: ee.Feature(f.geometry(), {"province": lut.get(f.get(nf))})))


def province_geojson(names: list[str]) -> dict:
    """Boundaries for local point-in-polygon and map display (light simplification only)."""
    fc = provinces_fc(names).map(
        lambda f: f.set("area_ha", f.geometry().area(10).divide(1e4)).simplify(50))
    return fc.getInfo()


def burnable_mask() -> ee.Image:
    wc = ee.ImageCollection("ESA/WorldCover/v200").first()
    return wc.remap([10, 20, 30, 40, 60, 90], [1] * 6, 0).eq(1)


def lulc3() -> ee.Image:
    """1 Forest, 2 Agriculture, 3 Miscellaneous (A/F/M of the IJG study)."""
    wc = ee.ImageCollection("ESA/WorldCover/v200").first()
    return wc.remap([10, 20, 30, 40, 60, 90], [1, 3, 3, 2, 3, 3], 0).rename("lulc")


# ---------------------------------------------------------------- composites
def _s2(aoi, start, end, cs_th):
    cs = ee.ImageCollection("GOOGLE/CLOUD_SCORE_PLUS/V1/S2_HARMONIZED")
    col = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filterBounds(aoi).filterDate(start, end)
           .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 70))
           .linkCollection(cs, ["cs_cdf"])
           .map(lambda i: i.updateMask(i.select("cs_cdf").gte(cs_th))
                .select(["B2", "B3", "B4", "B8", "B11", "B12"], ["BLUE", "GREEN", "RED", "NIR", "SWIR1", "SWIR2"])
                .divide(10000)))
    return col.median(), col.size()


def _landsat(aoi, start, end, _cs_th):
    def prep(i):
        qa = i.select("QA_PIXEL")
        clear = qa.bitwiseAnd(0b11010).eq(0)  # dilated cloud, cloud, shadow
        opt = i.select(["SR_B2", "SR_B3", "SR_B4", "SR_B5", "SR_B6", "SR_B7"],
                       ["BLUE", "GREEN", "RED", "NIR", "SWIR1", "SWIR2"]).multiply(0.0000275).add(-0.2)
        return opt.updateMask(clear)
    col = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
           .merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
           .filterBounds(aoi).filterDate(start, end)
           .filter(ee.Filter.lt("CLOUD_COVER", 70)).map(prep))
    return col.median(), col.size()


def pick_sensor(sensor: str, year: int) -> str:
    if sensor == "auto":
        return "S2" if year >= S2_START_YEAR else "L8"
    return sensor


def indices(img):
    return ee.Image.cat([
        img.normalizedDifference(["NIR", "SWIR2"]).rename("NBR"),
        img.normalizedDifference(["NIR", "RED"]).rename("NDVI"),
        img.normalizedDifference(["NIR", "SWIR1"]).rename("NDWI"),
    ])


def classify(x: ee.Image) -> ee.Image:
    """FIREMON thresholds (Table 5 of the IJG study) -> 0..6."""
    return (ee.Image(2)
            .where(x.lt(-0.25), 0)
            .where(x.gte(-0.25).And(x.lt(-0.10)), 1)
            .where(x.gte(0.10).And(x.lt(0.27)), 3)
            .where(x.gte(0.27).And(x.lt(0.44)), 4)
            .where(x.gte(0.44).And(x.lt(0.66)), 5)
            .where(x.gte(0.66), 6)
            .updateMask(x.mask()).rename("severity").toByte())


def fire_proxy(aoi, start, end, radius_m):
    """1 = within radius_m of any VIIRS VNP14A1 fire pixel in [start, end] (server-side proxy)."""
    vnp = (ee.ImageCollection("NASA/VIIRS/002/VNP14A1")
           .filterBounds(aoi).filterDate(start, end).select("FireMask"))
    proj = ee.ImageCollection("NASA/VIIRS/002/VNP14A1").first().select("FireMask").projection()
    fire = vnp.map(lambda i: i.gte(7)).max().unmask(0).setDefaultProjection(proj)
    near = fire.focalMax(radius=radius_m, units="meters").gt(0)
    return near.rename("near")


def build_period(aoi, sensor, pre, post, cs_th, phenology_fix=True):
    fn = _s2 if sensor == "S2" else _landsat
    pre_img, n_pre = fn(aoi, pre[0], pre[1], cs_th)
    post_img, n_post = fn(aoi, post[0], post[1], cs_th)
    a, b = indices(pre_img), indices(post_img)
    dnbr_raw = a.select("NBR").subtract(b.select("NBR")).rename("dNBR")
    near2k = fire_proxy(aoi, pre[0], post[1], 2000)
    offset = ee.Number(0)
    if phenology_fix:
        # dNBR offset (Key 2006; Parks et al. 2014): median dNBR of unburned reference
        # pixels = burnable land with no VIIRS fire within 2 km during the whole window.
        ref = dnbr_raw.updateMask(near2k.Not()).updateMask(burnable_mask())
        med = ref.reduceRegion(ee.Reducer.median(), aoi, 200, bestEffort=True,
                               maxPixels=1e9, tileScale=4).get("dNBR")
        offset = ee.Number(ee.Algorithms.If(med, med, 0))
    dnbr = dnbr_raw.subtract(offset).rename("dNBR")
    rbr = dnbr.divide(a.select("NBR").add(1.001)).rename("RBR")  # Parks et al. 2014
    dndvi = a.select("NDVI").subtract(b.select("NDVI")).rename("dNDVI")
    stack = (ee.Image.cat([rbr, dnbr, dndvi,
                           a.select("NBR").rename("NBRpre"),
                           b.select("NDWI").rename("NDWIpost")])
             .updateMask(burnable_mask()).clip(aoi).toFloat())
    sev = classify(stack.select("RBR"))
    near500 = fire_proxy(aoi, pre[1], post[0], 750)
    info = ee.Dictionary({"n_pre": n_pre, "n_post": n_post, "dnbr_offset": offset})
    imgs = {"pre": pre_img.clip(aoi), "post": post_img.clip(aoi)}
    return stack, sev, near500, info, imgs


FALSE_COLOR = {"bands": ["SWIR2", "NIR", "RED"], "min": 0.0, "max": 0.4, "gamma": 1.2}
TRUE_COLOR = {"bands": ["RED", "GREEN", "BLUE"], "min": 0.0, "max": 0.18, "gamma": 1.3}


# ---------------------------------------------------------------- outputs
def tile_url(img, vis) -> str:
    return img.getMapId(vis)["tile_fetcher"].url_format


def area_by_province(sev, rbr, burn_th, prov_fc, scale) -> list[dict]:
    px = ee.Image.pixelArea().divide(1e4)
    img = ee.Image.cat([px.updateMask(sev.eq(c)).rename(f"ha_{n}")
                        for c, n in enumerate(CLASS_NAMES)] +
                       [px.updateMask(rbr.gte(burn_th)).rename("ha_burned_auto")])
    fc = img.reduceRegions(collection=prov_fc, reducer=ee.Reducer.sum(),
                           scale=scale, tileScale=16)
    rows = []
    for f in fc.getInfo()["features"]:
        p = f["properties"]
        rows.append({"province": p["province"],
                     **{f"ha_{n}": round(p.get(f"ha_{n}", 0) or 0, 2) for n in CLASS_NAMES},
                     "ha_burned_auto": round(p.get("ha_burned_auto", 0) or 0, 2)})
    return rows


def eval_points(img: ee.Image, pts: list, scale: int = 20, chunk: int = 300,
                key: str = "RBR") -> list[dict]:
    """Read image values only at the given (lon, lat) points: tiny requests, no full-area scan."""
    def one(part):
        fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([float(x), float(y)]), {"pid": int(k)})
                                   for k, (x, y) in part])
        return img.reduceRegions(fc, ee.Reducer.first(), scale, tileScale=4).getInfo()["features"]
    parts = [list(enumerate(pts))[i:i + chunk] for i in range(0, len(pts), chunk)]
    out = []
    with ThreadPoolExecutor(4) as ex:
        for feats in ex.map(one, parts):
            for f in feats:
                pr = f["properties"]
                if pr.get(key) is None:
                    continue
                lon, lat = f["geometry"]["coordinates"]
                out.append({"lon": lon, "lat": lat, **pr})
    return out


def inspect_point(img, lon, lat) -> dict:
    v = img.reduceRegion(ee.Reducer.first(), ee.Geometry.Point([lon, lat]), 20).getInfo()
    return {k: (round(x, 4) if isinstance(x, float) else x) for k, x in v.items()}


def download_geotiff(img: ee.Image, region: ee.Geometry, scale: int, out_path: Path,
                     nodata: float, dtype: str, progress=None, workers: int = 6,
                     max_side_px: int = 1024) -> Path:
    """Tile the region, pull each tile with getDownloadURL, mosaic with rasterio."""
    import rasterio
    from rasterio.merge import merge

    nb = len(img.bandNames().getInfo())
    bytes_px = 4 if dtype == "float32" else 1
    side_px = min(max_side_px, int(math.sqrt(28e6 / (nb * bytes_px))))  # small tiles: no timeouts
    step = side_px * scale / 111_000                             # degrees
    (x0, y0), _, (x1, y1), *_ = region.bounds().coordinates().get(0).getInfo()
    tiles = [(x, y) for x in _frange(x0, x1, step) for y in _frange(y0, y1, step)]
    tmp = out_path.parent / (out_path.stem + "_tiles")
    tmp.mkdir(exist_ok=True)
    img = img.unmask(nodata)

    def fetch(i_xy):
        i, (x, y) = i_xy
        cell = ee.Geometry.Rectangle([x, y, min(x + step, x1), min(y + step, y1)])
        if not region.intersects(cell, 10).getInfo():
            return None
        url = img.clip(cell).getDownloadURL({"region": cell, "scale": scale,
                                             "crs": "EPSG:32647", "format": "GEO_TIFF"})
        p = tmp / f"t{i}.tif"
        for attempt in range(3):
            r = requests.get(url, timeout=600)
            if r.ok:
                break
        r.raise_for_status()
        p.write_bytes(r.content)
        return p

    done, paths = 0, []
    with ThreadPoolExecutor(workers) as ex:
        for p in ex.map(fetch, enumerate(tiles)):
            done += 1
            if p:
                paths.append(p)
            if progress:
                progress(done / len(tiles))
    srcs = [rasterio.open(p) for p in paths]
    mosaic, transform = merge(srcs, nodata=nodata)
    meta = srcs[0].meta.copy()
    meta.update(height=mosaic.shape[1], width=mosaic.shape[2], transform=transform,
                nodata=nodata, compress="deflate", tiled=True, BIGTIFF="IF_SAFER")
    with rasterio.open(out_path, "w", **meta) as dst:
        dst.write(mosaic)
        for i, name in enumerate(img.bandNames().getInfo(), 1):
            dst.set_band_description(i, name)
    for s in srcs:
        s.close()
    for p in paths:
        p.unlink()
    tmp.rmdir()
    return out_path


def _frange(a, b, s):
    v = a
    while v < b:
        yield v
        v += s


# ---------------------------------------------------------------- independent references
def mcd64_burned(aoi, start, end) -> ee.Image:
    """MODIS MCD64A1 (500 m): 1 where the burn date falls inside [start, end]."""
    s, e = ee.Date(start), ee.Date(end)
    base = ee.ImageCollection("MODIS/061/MCD64A1")
    col = base.filterDate(s.advance(-40, "day"), e.advance(40, "day")).select("BurnDate")

    def f(i):
        y = ee.Date(i.get("system:time_start")).get("year")
        t0 = ee.Number(ee.Date.fromYMD(y, 1, 1).millis())
        ms = ee.Image.constant(t0).toDouble().add(i.subtract(1).toDouble().multiply(86_400_000))
        return ms.gte(s.millis()).And(ms.lte(e.millis())).And(i.gt(0))

    proj = base.first().select("BurnDate").projection()
    return col.map(f).max().unmask(0).rename("mcd64").setDefaultProjection(proj).clip(aoi)


LFEAT = ["L_dNBR", "L_RBR", "L_dNDVI", "L_dNDWI", "L_NBRpost", "L_SWIR2", "L_NIR"]


def landsat_features(aoi, pre, post) -> tuple:
    """Landsat 8/9 bi-temporal features (independent of Sentinel-2). Windows widened by 15 days
    because Landsat revisits less often."""
    pre_w = [ee.Date(pre[0]).advance(-15, "day"), pre[1]]
    post_w = [post[0], ee.Date(post[1]).advance(15, "day")]
    a, na = _landsat(aoi, pre_w[0], pre_w[1], None)
    b, nb = _landsat(aoi, post_w[0], post_w[1], None)
    ia, ib = indices(a), indices(b)
    dnbr = ia.select("NBR").subtract(ib.select("NBR"))
    feat = ee.Image.cat([
        dnbr.rename("L_dNBR"), dnbr.divide(ia.select("NBR").add(1.001)).rename("L_RBR"),
        ia.select("NDVI").subtract(ib.select("NDVI")).rename("L_dNDVI"),
        ia.select("NDWI").subtract(ib.select("NDWI")).rename("L_dNDWI"),
        ib.select("NBR").rename("L_NBRpost"), b.select("SWIR2").rename("L_SWIR2"),
        b.select("NIR").rename("L_NIR")]).updateMask(burnable_mask()).clip(aoi).toFloat()
    return feat, ee.Dictionary({"n_pre": na, "n_post": nb})


def mcd_training_points(mcd, near2k, aoi, n_per_class, seed=3) -> list[dict]:
    """Labels from MCD64A1 only: burned = interior burned pixels (1-pixel erosion);
    unburned = not burned and no VIIRS fire within 2 km. Sampled at 500 m (cheap)."""
    core = mcd.focalMin(1, "square", "pixels")
    lab = (ee.Image(255).where(mcd.eq(0).And(near2k.eq(0)), 0).where(core.eq(1), 1)
           .rename("label").setDefaultProjection(mcd.projection()))
    lab = lab.updateMask(lab.neq(255))
    fc = lab.stratifiedSample(numPoints=n_per_class, classBand="label", region=aoi, scale=500,
                              seed=seed, geometries=True, tileScale=4)
    out = []
    for f in fc.getInfo()["features"]:
        lon, lat = f["geometry"]["coordinates"]
        out.append({"lon": lon, "lat": lat, "label": f["properties"]["label"]})
    return out


def train_scar(feat: ee.Image, rows: list[dict]) -> ee.Image:
    """Random Forest (100 trees) on Landsat features -> 30 m burn-scar map."""
    fc = ee.FeatureCollection([ee.Feature(None, {**{k: float(r[k]) for k in LFEAT},
                                                 "label": int(r["label"])}) for r in rows])
    clf = ee.Classifier.smileRandomForest(numberOfTrees=100, seed=1).train(fc, "label", LFEAT)
    return feat.classify(clf).rename("scar_ai").toByte()


def outline(mask: ee.Image) -> ee.Image:
    m = mask.unmask(0)
    return m.subtract(m.focalMin(1, "square", "pixels")).gt(0).selfMask()
