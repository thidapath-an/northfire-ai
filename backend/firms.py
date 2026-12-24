"""NASA FIRMS Area API: fetch VIIRS hotspots automatically (no file upload needed).

Key: FIRMS_MAP_KEY in .env (local) or Secret Manager (Cloud Run). Never in code.
API: /api/area/csv/{KEY}/{SOURCE}/{w,s,e,n}/{1..5 days}/{YYYY-MM-DD}
Standard-processing (_SP) data are used for past dates, near-real-time (_NRT) for recent ones.
Each 5-day chunk is cached on disk, so a second run of the same season makes no request.
"""
from __future__ import annotations

import datetime as dt
import io
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

BASE = "https://firms.modaps.eosdis.nasa.gov/api/area/csv"
CACHE = Path(__file__).parent / "data" / "firms"
SATS = {"SNPP": "VIIRS_SNPP", "NOAA20": "VIIRS_NOAA20", "NOAA21": "VIIRS_NOAA21", "MODIS": "MODIS"}
START = {"SNPP": dt.date(2012, 1, 20), "NOAA20": dt.date(2018, 1, 1), "NOAA21": dt.date(2023, 1, 1), "MODIS": dt.date(2000, 11, 1)}
# S-NPP stopped sending data on 2 Nov 2026 (de-orbited Dec 2026); NOAA-20 and NOAA-21 carry the same VIIRS
END = {"SNPP": dt.date(2026, 11, 1)}
DEFAULT_SATS = ("SNPP", "NOAA20", "NOAA21")   # each used only for the dates it flew
NRT_DAYS = 90          # SP files lag the present by a few months
_LOCK = threading.Lock()


def key() -> str:
    return os.environ.get("FIRMS_MAP_KEY", "").strip()


def enabled() -> bool:
    return bool(key())


def _source(sat: str, day: dt.date) -> str:
    return SATS[sat] + ("_NRT" if (dt.date.today() - day).days < NRT_DAYS else "_SP")


def _get(src: str, bbox: str, day: dt.date) -> str:
    f = CACHE / src / bbox.replace(",", "_") / f"{day}.csv"
    if f.exists() and not src.endswith("_NRT"):
        return f.read_text()
    url = f"{BASE}/{key()}/{src}/{bbox}/5/{day}"
    last = None
    for _ in range(3):
        try:
            r = requests.get(url, timeout=(10, 60))
            txt = r.text
            if r.status_code == 200 and txt.lower().startswith("latitude"):
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(txt)
                return txt
            last = f"HTTP {r.status_code}: {txt[:120].strip()}"
            if "invalid" in txt.lower() and "key" in txt.lower():
                raise RuntimeError("FIRMS_MAP_KEY is not valid")
        except requests.RequestException as e:
            last = str(e)
    raise RuntimeError(f"FIRMS {src} {day}: {last}")


def fetch(bbox: tuple[float, float, float, float], d0: dt.date, d1: dt.date,
          sats=DEFAULT_SATS, say=lambda m: None) -> pd.DataFrame:
    """All VIIRS detections in bbox (w,s,e,n) between d0 and d1, as one DataFrame."""
    if not enabled():
        raise RuntimeError("FIRMS_MAP_KEY is not set")
    b = ",".join(f"{v:.2f}" for v in bbox)
    jobs = []
    for s in sats:
        day, last = max(d0, START[s]), min(d1, END.get(s, d1))
        while day <= last:
            jobs.append((s, _source(s, day), day))
            day += dt.timedelta(days=5)
    say(f"NASA FIRMS: {len(jobs)} requests ({', '.join(sats)}, {d0} → {d1})")
    frames, done, errs = [], [0], []

    def one(j):
        s, src, day = j
        try:
            try:
                txt = _get(src, b, day)
            except RuntimeError as e:      # no standard archive yet for this sensor/date: use near-real-time
                if not src.endswith("_SP") or "not valid" in str(e):
                    raise
                txt = _get(src[:-3] + "_NRT", b, day)
            df = pd.read_csv(io.StringIO(txt), dtype={"acq_time": str})
            if len(df):
                df["satellite"] = s
            return df
        except Exception as e:  # noqa: BLE001
            errs.append(str(e))
            if "not valid" in str(e):
                raise
            return None
        finally:
            with _LOCK:
                done[0] += 1
                if done[0] % 50 == 0:
                    say(f"NASA FIRMS: {done[0]}/{len(jobs)}")

    with ThreadPoolExecutor(4) as ex:
        for df in ex.map(one, jobs):
            if df is not None and len(df):
                frames.append(df)
    if errs and len(errs) >= len(jobs):
        raise RuntimeError(f"all {len(jobs)} requests failed: {errs[0][:200]}")
    if errs:
        say(f"NASA FIRMS: {len(errs)} requests failed (e.g. {errs[0][:120]})")
    if not frames:
        return pd.DataFrame(columns=["latitude", "longitude", "acq_date", "confidence", "frp", "satellite"])
    out = pd.concat(frames, ignore_index=True)
    out["acq_date"] = pd.to_datetime(out["acq_date"])
    return out[(out["acq_date"] >= pd.Timestamp(d0)) & (out["acq_date"] <= pd.Timestamp(d1))]


def season_csv(bbox, y_from: int, y_to: int, sats=DEFAULT_SATS, say=lambda m: None) -> bytes:
    """CSV bytes for the fire seasons Oct(y_from-1) .. Jun(y_to), ready for hotspots.load_firms."""
    d1 = min(dt.date(y_to, 6, 30), dt.date.today())
    # VIIRS starts in 2012: earlier seasons use MODIS (1 km) so accuracy can still be assessed
    parts = [fetch(bbox, dt.date(y - 1, 10, 1), min(dt.date(y, 6, 30), d1),
                   sats if y >= 2013 else tuple(sats) + ("MODIS",), say)
             for y in range(y_from, y_to + 1) if dt.date(y - 1, 10, 1) <= d1]
    df = pd.concat(parts, ignore_index=True) if parts else fetch(bbox, d1, d1, sats, say)
    df = df.copy()
    df["acq_date"] = df["acq_date"].dt.strftime("%Y-%m-%d")
    return df.to_csv(index=False).encode()
