"""Keeps job folders in Supabase Storage so results survive Cloud Run restarts."""
from __future__ import annotations

from pathlib import Path

import config as C
import supa

BUCKET = "jobs"
CT = {".json": "application/json", ".csv": "text/csv", ".tif": "image/tiff",
      ".zip": "application/zip", ".geojson": "application/geo+json"}


def push(job_id: str, path: Path):
    if C.ENABLED and path.is_file():
        supa.storage_put(BUCKET, f"{job_id}/{path.name}", path.read_bytes(),
                         CT.get(path.suffix, "application/octet-stream"))


def push_dir(job_id: str, d: Path):
    for f in sorted(d.iterdir()):
        if f.is_file():
            push(job_id, f)


def pull(job_id: str, d: Path) -> bool:
    """Restore a job folder from storage. Returns True if result.json came back."""
    if not C.ENABLED:
        return False
    names = supa.storage_list(BUCKET, f"{job_id}/")
    if "result.json" not in names:
        return False
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(supa.storage_get(BUCKET, f"{job_id}/{n}"))
    return True
