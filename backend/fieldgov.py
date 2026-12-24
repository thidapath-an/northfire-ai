"""Field-record governance on the server side: who may see which records, and the dashboard.

The database (supabase/field_governance.sql) is the real guard for anything a user does directly
(read, add, edit, delete, approve). The server reads with the service key, so every endpoint here
must apply the same scope itself:
    officer    -> own records only
    researcher -> own records + records in the provinces assigned to them
    admin      -> everything
Analyses use every APPROVED record in the study area, but only as coordinates + date + status
(no names, notes or photos), whoever recorded them.
"""
from __future__ import annotations

import pandas as pd

import supa

COLS = ("id,user_id,lat,lon,observed_at,created_at,status,severity,source,officer,agency,province,"
        "review_status,reviewed_at,gps_accuracy_m,photos,deleted_at")


def my_provinces(user: dict) -> list[str] | None:
    """Provinces this user is responsible for. Admin: all. None = not set up yet
    (supabase/field_governance.sql not run), in which case nothing is restricted by province."""
    import gee_engine as G
    if user.get("role") == "admin":
        return list(G.PROVINCES)
    if user.get("role") != "researcher":
        return []
    try:
        return [r["province"] for r in supa.select("user_provinces", {"user_id": f"eq.{user['id']}", "select": "province"})]
    except Exception:  # noqa: BLE001  - table missing until field_governance.sql is run
        return None


def scope_filter(user: dict) -> dict:
    """PostgREST filter for the records this user may see in detail."""
    if user.get("role") == "admin":
        return {}
    if user.get("role") == "researcher":
        provs = my_provinces(user)
        if provs:
            inlist = ",".join(f'"{p}"' for p in provs)
            return {"or": f"(user_id.eq.{user['id']},province.in.({inlist}))"}
    return {"user_id": f"eq.{user['id']}"}


def fetch(user: dict, date_from: str | None = None, date_to: str | None = None) -> pd.DataFrame:
    params = {"select": COLS, "deleted_at": "is.null", "limit": "100000", **scope_filter(user)}
    flt = []
    if date_from:
        flt.append(f"observed_at.gte.{date_from}")
    if date_to:
        flt.append(f"observed_at.lte.{date_to}T23:59:59")
    if flt:
        params["and"] = "(" + ",".join(flt) + ")"
    try:
        return pd.DataFrame(supa.select("field_plots", params))
    except Exception as e:  # noqa: BLE001
        # supabase/field_governance.sql not run yet: no province / review columns. Fall back to the
        # columns every install has, own records only unless admin (no province to scope by).
        if "column" not in str(getattr(getattr(e, "response", None), "text", "")):
            raise
        base = "id,user_id,lat,lon,observed_at,created_at,status,severity,source,officer,agency,gps_accuracy_m,photos,deleted_at"
        params.update({"select": base}); params.pop("or", None)
        if user.get("role") != "admin":
            params["user_id"] = f"eq.{user['id']}"
        df = pd.DataFrame(supa.select("field_plots", params))
        df.attrs["governance"] = False
        return df


def _lag_days(observed, created):
    """Days between the observation and the moment it was entered (late entries need a closer look)."""
    try:
        d = (pd.Timestamp(created) - pd.Timestamp(observed)).total_seconds() / 86400
        return round(d, 1) if d == d else None
    except Exception:  # noqa: BLE001
        return None


def dashboard(df: pd.DataFrame, provinces: list[str] | None = None, months: list[int] | None = None,
              uid: str | None = None, manages=None) -> dict:
    """Aggregate view for the dashboard. `manages(province)` says whether the caller may approve."""
    if df.empty:
        return {"n": 0}
    df = df.copy()
    t = pd.to_datetime(df["observed_at"], utc=True, errors="coerce").dt.tz_convert("Asia/Bangkok")
    df["year"], df["month"] = t.dt.year, t.dt.month
    df["province"] = df.get("province").fillna("—") if "province" in df else "—"
    df["review_status"] = df["review_status"].fillna("approved") if "review_status" in df else "approved"
    if provinces:
        df = df[df.province.isin(provinces)]
    if months:
        df = df[df.month.isin(months)]
    if df.empty:
        return {"n": 0}
    nph = df["photos"].apply(lambda p: len(p) if isinstance(p, list) else 0) if "photos" in df else 0
    acc = pd.to_numeric(df.get("gps_accuracy_m"), errors="coerce") if "gps_accuracy_m" in df else pd.Series(dtype=float)
    src = df.get("source", pd.Series("", index=df.index)).fillna("")
    df["src"] = src.where(~src.str.startswith("mobile") & ~src.isin(["desktop", ""]), "แอปภาคสนาม")
    cnt = lambda g: {"n": int(len(g)), "burned": int(g.status.isin(["burned", "active"]).sum()),
                     "unburned": int((g.status == "unburned").sum()),
                     "pending": int((g.review_status == "pending").sum()),
                     "approved": int((g.review_status == "approved").sum()),
                     "rejected": int((g.review_status == "rejected").sum())}
    grid = {}
    for (p, y, m), g in df.groupby(["province", "year", "month"]):
        grid.setdefault(p, {})[f"{int(y)}-{int(m):02d}"] = cnt(g)
    people = (df.assign(who=df.get("officer", "").fillna("").replace("", "—"))
                .groupby("who").apply(cnt).to_dict() if "officer" in df else {})
    people = sorted(({"name": k, **v} for k, v in people.items()), key=lambda r: -r["n"])[:30]
    pend = df[df.review_status == "pending"].sort_values("observed_at").head(300)
    queue = []
    for r in pend.to_dict("records"):
        a = pd.to_numeric(r.get("gps_accuracy_m"), errors="coerce")
        queue.append({"id": r["id"], "lat": r["lat"], "lon": r["lon"], "date": str(r["observed_at"])[:10],
                      "status": r["status"], "severity": r.get("severity") or "", "officer": r.get("officer") or "",
                      "province": r["province"], "photos": len(r["photos"]) if isinstance(r.get("photos"), list) else 0,
                      "acc": None if pd.isna(a) else float(a), "own": r.get("user_id") == uid,
                      "src": r.get("source") or "",
                      "lag_d": _lag_days(r.get("observed_at"), r.get("created_at")),
                      "can_review": bool(manages and manages(r["province"])) and r.get("user_id") != uid})
    return {
        "n": int(len(df)), **{k: v for k, v in cnt(df).items() if k != "n"},
        "with_photo": int((nph > 0).sum()) if not isinstance(nph, int) else 0,
        "gps_good": int((acc <= 15).sum()), "gps_known": int(acc.notna().sum()),
        "outside": int((df.province == "—").sum()),
        "years": sorted(int(y) for y in df.year.dropna().unique()),
        "months": sorted({f"{int(y)}-{int(m):02d}" for y, m in zip(df.year, df.month)}),
        "by_province_month": grid,
        "by_source": {k: cnt(g) for k, g in df.groupby("src")},
        "by_person": people,
        "queue": queue,
    }
