"""Planet basemaps (PlanetScope monthly mosaics, ~4.7 m) as a background for image interpretation.

The key stays on the server (PLANET_API_KEY in .env / Secret Manager). The browser asks
/api/planet/tiles/... with a short-lived signed token, so the key is never sent to it and the
proxy cannot be used by anyone who is not signed in.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time

import requests

API = "https://api.planet.com/basemaps/v1/mosaics"
TILES = "https://tiles.planet.com/basemaps/v1/planet-tiles/{name}/gmap/{z}/{x}/{y}.png"
_SECRET = secrets.token_bytes(32)          # new on every start: tokens never outlive the server
_MOSAICS: dict = {}
_TTL = 12 * 3600


def key() -> str:
    return os.environ.get("PLANET_API_KEY", "").strip()


def enabled() -> bool:
    return bool(key())


def token(uid: str) -> str:
    exp = int(time.time()) + _TTL
    sig = hmac.new(_SECRET, f"{uid}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{uid}.{exp}.{sig}"


def check(tok: str) -> bool:
    try:
        uid, exp, sig = tok.rsplit(".", 2)
        good = hmac.new(_SECRET, f"{uid}:{exp}".encode(), hashlib.sha256).hexdigest()[:32]
        return hmac.compare_digest(sig, good) and int(exp) > time.time()
    except Exception:  # noqa: BLE001
        return False


def status() -> dict:
    """Live check of the key and of which mosaics it can see."""
    if not enabled():
        return {"ok": False, "error": "PLANET_API_KEY not set"}
    try:
        r = requests.get(API, auth=(key(), ""), params={"_page_size": 5}, timeout=20)
        if r.status_code != 200:
            return {"ok": False, "error": f"HTTP {r.status_code}: {r.text[:150]}"}
        names = [m["name"] for m in r.json().get("mosaics", [])]
        return {"ok": True, "sample": names}
    except requests.RequestException as e:
        return {"ok": False, "error": str(e)[:150]}


def mosaic_for(year: int, month: int) -> str | None:
    """Name of a monthly mosaic for that month that this key can read (cached)."""
    k = (year, month)
    if k in _MOSAICS:
        return _MOSAICS[k]
    found = None
    for pat in (f"global_monthly_{year}_{month:02d}_mosaic", f"planet_medres_normalized_analytic_{year}-{month:02d}_mosaic",
                f"planet_medres_visual_{year}-{month:02d}_mosaic"):
        try:
            r = requests.get(API, auth=(key(), ""), params={"name__is": pat}, timeout=20)
            if r.status_code == 200 and r.json().get("mosaics"):
                found = pat
                break
        except requests.RequestException:
            pass
    _MOSAICS[k] = found
    return found


def tile(name: str, z: int, x: int, y: int) -> tuple[int, bytes]:
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{5,90}", name) or not (0 <= z <= 18):
        return 400, b""
    r = requests.get(TILES.format(name=name, z=z, x=x, y=y), params={"api_key": key()}, timeout=20)
    return r.status_code, r.content
