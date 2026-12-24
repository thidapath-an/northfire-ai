"""Build one consistent set of province / district / sub-district boundaries for the 9 upper-northern
provinces from the official Thailand administrative boundaries (OCHA COD-AB, Royal Thai Survey Department),
with Thai and English names. Writes backend/boundaries/north_adm1.geojson, _adm2, _adm3.

Run once on your computer (needs internet):
    .venv/bin/pip install pyshp
    .venv/bin/python tools/prepare_boundaries.py
or, if the download is blocked, download the "shp.zip" from https://data.humdata.org/dataset/cod-ab-tha
and pass it:  .venv/bin/python tools/prepare_boundaries.py ~/Downloads/tha_adm_..._shp.zip
"""
from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path

import requests
import shapefile                       # pyshp
from rasterio.warp import transform_geom
from shapely.geometry import mapping, shape

PROVINCES = ["Chiang Mai", "Chiang Rai", "Lampang", "Lamphun", "Mae Hong Son", "Nan", "Phayao", "Phrae", "Uttaradit"]
OUT = Path(__file__).resolve().parents[1] / "backend" / "boundaries"
TOL = {1: 0.0004, 2: 0.0003, 3: 0.0002}          # degrees (~45 / 33 / 22 m), keeps shared edges aligned enough


def norm(x: str) -> str:
    return re.sub(r"[^a-z]", "", (x or "").lower().replace("province", ""))


def get_zip(arg: str | None) -> zipfile.ZipFile:
    if arg:
        return zipfile.ZipFile(Path(arg).expanduser())
    meta = requests.get("https://data.humdata.org/api/3/action/package_show?id=cod-ab-tha", timeout=60).json()
    res = [r for r in meta["result"]["resources"] if r["url"].lower().endswith("shp.zip")]
    if not res:
        sys.exit("No shapefile zip found on HDX; download it by hand and pass its path")
    print("Downloading", res[0]["url"])
    return zipfile.ZipFile(io.BytesIO(requests.get(res[0]["url"], timeout=600).content))


def read_level(z: zipfile.ZipFile, level: int):
    base = [n[:-4] for n in z.namelist() if re.search(rf"adm{level}[^/]*\.shp$", n.lower())]
    if not base:
        sys.exit(f"adm{level} layer not found in the zip")
    b = base[0]
    inner = zipfile.ZipFile(io.BytesIO(z.read(b + ".zip"))) if (b + ".zip") in z.namelist() else z
    r = shapefile.Reader(shp=io.BytesIO(inner.read(b + ".shp")), dbf=io.BytesIO(inner.read(b + ".dbf")),
                         encoding="utf-8")
    fields = [f[0] for f in r.fields[1:]]
    for sr in r.iterShapeRecords():
        yield dict(zip(fields, sr.record)), sr.shape.__geo_interface__


def main():
    z = get_zip(sys.argv[1] if len(sys.argv) > 1 else None)
    want = {norm(p): p for p in PROVINCES}
    OUT.mkdir(parents=True, exist_ok=True)
    for level in (1, 2, 3):
        feats = []
        for rec, geom in read_level(z, level):
            prov = want.get(norm(rec.get("ADM1_EN", "")))
            if not prov:
                continue
            g = shape(geom).buffer(0)
            area_ha = shape(transform_geom("EPSG:4326", "EPSG:32647", mapping(g))).area / 1e4
            g = g.simplify(TOL[level], preserve_topology=True)
            props = {"province": prov, "province_th": rec.get("ADM1_TH", ""), "area_ha": round(area_ha, 1)}
            if level >= 2:
                props.update(district=rec.get("ADM2_EN", ""), district_th=rec.get("ADM2_TH", ""))
            if level == 3:
                props.update(subdistrict=rec.get("ADM3_EN", ""), subdistrict_th=rec.get("ADM3_TH", ""))
            props["pcode"] = rec.get(f"ADM{level}_PCODE", "")
            feats.append({"type": "Feature", "geometry": mapping(g), "properties": props})
        path = OUT / f"north_adm{level}.geojson"
        path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False,
                                   separators=(",", ":")))
        print(f"adm{level}: {len(feats)} units -> {path} ({path.stat().st_size/1e6:.1f} MB)")
    print("Done. Restart the server; the map and the summaries now use these boundaries.")


if __name__ == "__main__":
    main()
