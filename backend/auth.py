"""Who is calling? Validates the Supabase access token and loads the caller's profile."""
from __future__ import annotations

import time

import requests
from fastapi import Header, HTTPException

import config as C
import supa

_CACHE: dict = {}          # token -> (expiry, user)


def token_profile(authorization: str) -> dict:
    """Profile of a signed-in caller, approved or not."""
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "sign in required")
    r = requests.get(f"{C.SUPABASE_URL}/auth/v1/user", timeout=10,
                     headers={"apikey": C.SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        # keep Supabase's own reason in the server log, so a wrong key in .env is easy to tell apart
        print(f"[auth] Supabase rejected the token: HTTP {r.status_code} {r.text[:200]}", flush=True)
        raise HTTPException(401, f"session expired, please sign in again (Supabase {r.status_code})")
    rows = supa.select("profiles", {"id": f"eq.{r.json()['id']}", "select": "*"})
    if not rows:
        raise HTTPException(404, "profile not found")
    return rows[0]


def current_user(authorization: str = Header(default="")) -> dict:
    if not C.ENABLED:      # local development without Supabase: single local user
        return {"id": "local", "email": "local", "full_name": "local", "role": "admin", "approved": True}
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(401, "sign in required")
    hit = _CACHE.get(token)
    if hit and hit[0] > time.time():
        return hit[1]
    r = requests.get(f"{C.SUPABASE_URL}/auth/v1/user", timeout=10,
                     headers={"apikey": C.SUPABASE_ANON_KEY, "Authorization": f"Bearer {token}"})
    if r.status_code != 200:
        raise HTTPException(401, "session expired, please sign in again")
    uid = r.json()["id"]
    rows = supa.select("profiles", {"id": f"eq.{uid}", "select": "*"})
    if not rows or not rows[0]["approved"]:
        raise HTTPException(403, "account waiting for admin approval")
    user = rows[0]
    _CACHE[token] = (time.time() + 120, user)
    return user


def researcher(authorization: str = Header(default="")) -> dict:
    u = current_user(authorization)
    if u["role"] not in ("researcher", "admin"):
        raise HTTPException(403, "researcher or admin role required")
    return u
