"""Minimal Supabase REST client (PostgREST + Storage) using the service key. Server side only."""
from __future__ import annotations

import requests

import config as C


def _h(extra=None):
    k = C.SUPABASE_SERVICE_KEY
    h = {"apikey": k}
    if not k.startswith("sb_"):          # legacy service_role JWT also goes in Authorization
        h["Authorization"] = f"Bearer {k}"
    h.update(extra or {})
    return h


def select(table: str, params: dict) -> list[dict]:
    r = requests.get(f"{C.SUPABASE_URL}/rest/v1/{table}", params=params, headers=_h(), timeout=30)
    r.raise_for_status()
    return r.json()


def update(table: str, match: dict, values: dict):
    r = requests.patch(f"{C.SUPABASE_URL}/rest/v1/{table}", params=match, json=values,
                       headers=_h({"Content-Type": "application/json", "Prefer": "return=minimal"}), timeout=30)
    r.raise_for_status()


def storage_put(bucket: str, path: str, data: bytes, content_type="application/octet-stream"):
    r = requests.post(f"{C.SUPABASE_URL}/storage/v1/object/{bucket}/{path}", data=data,
                      headers=_h({"Content-Type": content_type, "x-upsert": "true"}), timeout=(10, 120))
    r.raise_for_status()


def storage_get(bucket: str, path: str) -> bytes:
    r = requests.get(f"{C.SUPABASE_URL}/storage/v1/object/{bucket}/{path}", headers=_h(), timeout=600)
    r.raise_for_status()
    return r.content


def storage_list(bucket: str, prefix: str) -> list[str]:
    r = requests.post(f"{C.SUPABASE_URL}/storage/v1/object/list/{bucket}",
                      json={"prefix": prefix, "limit": 1000}, headers=_h(), timeout=60)
    r.raise_for_status()
    return [o["name"] for o in r.json() if o.get("id")]      # files only (folders have id = null)
