"""Keeps job folders in Supabase Storage so results survive Cloud Run restarts."""
from __future__ import annotations

from pathlib import Path

import config as C
import supa

BUCKET = "jobs"
CT = {".json": "application/json", ".csv": "text/csv", ".tif": "image/tiff",
      ".zip": "application/zip", ".geojson": "application/geo+json"}


MAX_MB = 45          # Supabase free plan refuses files over 50 MB


def push(job_id: str, path: Path):
    if C.ENABLED and path.is_file():
        if path.stat().st_size > MAX_MB * 1e6:
            print(f"storage: skip {path.name} ({path.stat().st_size / 1e6:.0f} MB > {MAX_MB} MB)")
            return
        supa.storage_put(BUCKET, f"{job_id}/{path.name}", path.read_bytes(),
                         CT.get(path.suffix, "application/octet-stream"))


def push_dir(job_id: str, d: Path):
    """Upload in parallel; the ZIP repeats every other file, so it is left local (rebuilt on restore)."""
    from concurrent.futures import ThreadPoolExecutor
    files = [f for f in sorted(d.iterdir()) if f.is_file() and f.suffix != ".zip"]
    with ThreadPoolExecutor(6) as ex:
        def one(f):
            try:
                push(job_id, f)
            except Exception as e:  # noqa: BLE001
                print(f"storage: {f.name} not uploaded: {e}")
        list(ex.map(one, files))


def pull(job_id: str, d: Path, only=None) -> bool:
    """Restore a job folder from storage. Returns True if result.json came back.
    `only(name) -> bool` limits the download to the files a request needs (Cloud Run keeps files in
    memory and has a request time limit, so a whole job of rasters is too much to fetch at once).
    Files already present are not fetched again."""
    if not C.ENABLED:
        return False
    names = supa.storage_list(BUCKET, f"{job_id}/")
    if "result.json" not in names:
        return False
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        if (d / n).exists() or (only and not only(n) and n not in ("result.json", "params.json")):
            continue
        (d / n).write_bytes(supa.storage_get(BUCKET, f"{job_id}/{n}"))
    return True
