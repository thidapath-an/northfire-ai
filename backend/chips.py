"""Small image chips around each interpretation point (pre-fire, post-fire, true colour).

Map tiles of province-wide median composites are computed by Earth Engine tile by tile at every zoom,
which is slow and leaves blocks unloaded while an interpreter waits. A chip is one small request for
a 1.6 km square around the point, built from the same images (same dates, same cloud mask, per-pixel
median), cached as PNG in the job folder: the second and third interpreter, and any later visit,
load it instantly, and it still works after a server restart.
"""
from __future__ import annotations

import math
from pathlib import Path

HALF_M = 800          # half the chip side (m)
PX = 320              # chip width/height in pixels (10 m Sentinel-2 -> ~5 m per chip pixel)


def bounds(lat: float, lon: float) -> list[list[float]]:
    dlat = HALF_M / 111320.0
    dlon = HALF_M / (111320.0 * math.cos(math.radians(lat)))
    return [[lat - dlat, lon - dlon], [lat + dlat, lon + dlon]]


def path(job_dir: Path, tag: str, pid: int, kind: str) -> Path:
    return job_dir / "chips" / tag / f"{pid}_{kind}.png"


def make(job_dir: Path, tag: str, pid: int, kind: str, lat: float, lon: float, layer: dict, cloud_th: float) -> Path:
    import ee
    import requests
    import gee_engine as G
    out = path(job_dir, tag, pid, kind)
    if out.exists():
        return out
    G.init_ee()
    (s, w), (n, e) = bounds(lat, lon)
    region = ee.Geometry.Rectangle([w, s, e, n], "EPSG:4326", False)
    win = layer["pre_dates"] if kind == "pre" else layer["post_dates"]
    fn = G._s2 if layer.get("sensor") == "S2" else G._landsat
    img, _ = fn(region, win[0], win[1], cloud_th)
    vis = G.TRUE_COLOR if kind == "tc" else G.FALSE_COLOR
    url = img.visualize(**vis).getThumbURL({"region": region, "dimensions": f"{PX}x{PX}",
                                            "crs": "EPSG:4326", "format": "png"})
    r = requests.get(url, timeout=90)
    r.raise_for_status()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    return out
