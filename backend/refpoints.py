"""Reference point library (คลังจุดอ้างอิง): every interpretation answer, kept across analyses.

Stored in Supabase table public.ref_points (see supabase/schema.sql) when Supabase is configured,
otherwise in backend/data/ref_points.json, so a local install still keeps its library.
"""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

import requests

import config as C

LOCAL = Path(__file__).parent / "data" / "ref_points.json"
_LOCK = threading.Lock()
TABLE = "ref_points"


def _remote() -> bool:
    return bool(C.SUPABASE_URL and C.SUPABASE_SERVICE_KEY)


def _local_all() -> dict:
    return json.loads(LOCAL.read_text()) if LOCAL.exists() else {}


def _local_save(d: dict):
    LOCAL.parent.mkdir(parents=True, exist_ok=True)
    LOCAL.write_text(json.dumps(d, ensure_ascii=False))


def make_key(job_id, tag, pid, uid) -> str:
    return f"{job_id}|{tag}|{pid}|{uid}"


def upsert(row: dict):
    if _remote():
        import supa
        r = requests.post(f"{C.SUPABASE_URL}/rest/v1/{TABLE}", params={"on_conflict": "key"},
                          json=row,
                          headers=supa._h({"Content-Type": "application/json",
                                           "Prefer": "resolution=merge-duplicates,return=minimal"}), timeout=20)
        r.raise_for_status()
        return
    with _LOCK:
        d = _local_all()
        d[row["key"]] = row
        _local_save(d)


def delete(key: str):
    if _remote():
        import supa
        requests.delete(f"{C.SUPABASE_URL}/rest/v1/{TABLE}", params={"key": f"eq.{key}"},
                        headers=supa._h(), timeout=20).raise_for_status()
        return
    with _LOCK:
        d = _local_all()
        d.pop(key, None)
        _local_save(d)


def query(tag: str | None = None, bbox=None, exclude_job: str | None = None) -> list[dict]:
    if _remote():
        import supa
        prm = {"select": "*", "limit": "100000"}
        if tag:
            prm["tag"] = f"eq.{tag}"
        if bbox:
            prm["and"] = f"(lon.gte.{bbox[0]},lat.gte.{bbox[1]},lon.lte.{bbox[2]},lat.lte.{bbox[3]})"
        rows = supa.select(TABLE, prm)
    else:
        rows = list(_local_all().values())
        if tag:
            rows = [r for r in rows if r["tag"] == tag]
        if bbox:
            rows = [r for r in rows if bbox[0] <= r["lon"] <= bbox[2] and bbox[1] <= r["lat"] <= bbox[3]]
    return [r for r in rows if r.get("job_id") != exclude_job] if exclude_job else rows


def save_async(row: dict | None, key: str | None = None):
    """Never let the library slow down or break labelling."""
    def go():
        try:
            upsert(row) if row else delete(key)
        except Exception as e:  # noqa: BLE001
            print("ref_points not saved:", e, flush=True)
    threading.Thread(target=go, daemon=True).start()


def consensus(rows: list[dict]) -> list[dict]:
    """One answer per location (job|tag|pid): majority of usable labels; ties and 'unsure' dropped."""
    by = {}
    for r in rows:
        by.setdefault(r["key"].rsplit("|", 1)[0], []).append(r)
    out = []
    for k, rs in by.items():
        rev = [r for r in rs if r["key"].endswith("|review")]
        if rev:                    # an answer agreed in the review of disagreements wins
            rs = rev
        v = [1 if r["label"] == "burned" else 0 for r in rs if r["label"] in ("burned", "unburned")]
        if not v or sum(v) * 2 == len(v):
            continue
        r0 = rs[0]
        out.append({"loc": k, "lat": r0["lat"], "lon": r0["lon"], "year": r0.get("year"), "period": r0.get("period"),
                    "tag": r0["tag"], "sensor": r0.get("sensor"), **{k2: r0.get(k2) for k2 in ("pre_start", "pre_end", "post_start", "post_end")}, "burned": int(sum(v) * 2 > len(v)),
                    "n_interpreters": len(rs), "agree": int(len(set(v)) == 1), "reviewed": int(bool(rev)), "job_id": r0["job_id"]})
    return out


def split_of(lat: float, lon: float) -> str:
    """Spatial-block split (0.05° cells ≈ 5 km), stable across runs, so nearby points never leak
    between train and test sets."""
    h = int(hashlib.md5(f"{round(lat // 0.05)}:{round(lon // 0.05)}".encode()).hexdigest(), 16) % 100
    return "train" if h < 70 else ("valid" if h < 85 else "test")
