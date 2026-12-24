"""Official boundary pack (OCHA COD-AB / Royal Thai Survey Department), prepared by tools/prepare_boundaries.py.
When present, provinces, districts and sub-districts all come from this one consistent source."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DIR = Path(__file__).parent / "boundaries"
LABEL = "Thailand COD-AB (RTSD) via OCHA HDX"


@lru_cache(maxsize=3)
def load(level: int) -> dict | None:
    p = DIR / f"north_adm{level}.geojson"
    return json.loads(p.read_text()) if p.exists() else None


def available() -> bool:
    return load(1) is not None


def subset(level: int, provinces: list[str]) -> dict:
    gj = load(level) or {"features": []}
    return {"type": "FeatureCollection", "features": [f for f in gj["features"] if f["properties"]["province"] in provinces]}
