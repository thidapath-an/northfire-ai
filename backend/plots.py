"""Field plots live in Supabase (table field_plots, bucket field-photos).
Phones and browsers write them directly with the user's own session (RLS enforces ownership);
the server only reads them, with the service key, to compare them with the maps."""
from __future__ import annotations

import pandas as pd

import supa


def query(date_from: str | None = None, date_to: str | None = None, approved_only: bool = True) -> list[dict]:
    """Records for analyses: coordinates, date and status only. By default only records a researcher
    or admin has approved (supabase/field_governance.sql); before that script is run the column does
    not exist and every record is returned."""
    params = {"select": "id,lat,lon,observed_at,status,severity,source",
              "deleted_at": "is.null", "order": "observed_at.desc", "limit": "100000"}
    if approved_only:
        params["review_status"] = "eq.approved"
    flt = []
    if date_from:
        flt.append(f"observed_at.gte.{date_from}")
    if date_to:
        flt.append(f"observed_at.lte.{date_to}T23:59:59")
    if flt:
        params["and"] = "(" + ",".join(flt) + ")"
    try:
        return supa.select("field_plots", params)
    except Exception as e:  # noqa: BLE001
        if approved_only and "review_status" in str(getattr(getattr(e, "response", None), "text", "")):
            print("[plots] review_status missing: run supabase/field_governance.sql; using all records", flush=True)
            params.pop("review_status")
            return supa.select("field_plots", params)
        raise


def to_frame(rows: list[dict]) -> pd.DataFrame:
    """Shape expected by verify.field_results()."""
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"lat": "latitude", "lon": "longitude"})
    df["date"] = pd.to_datetime(df["observed_at"].str[:10], errors="coerce")
    df["ref"] = df["status"].map({"burned": 1, "active": 1, "unburned": 0}).fillna(-1).astype(int)
    return df


DUP_M = 30      # a re-imported report within this distance, on the same day and with the same status, is the same report


def _report_no(note: str) -> str:
    """Report number at the start of an imported note (e.g. 32103-69-3), or '' when there is none."""
    return str(note or "").split(" · ")[0].strip()[:60]


def _existing_near(rows: list[dict]) -> list[dict]:
    """Active stored records on the days covered by `rows` (any source), for the duplicate check."""
    days = sorted({r["observed_at"][:10] for r in rows})
    if not days:
        return []
    params = {"select": "id,lat,lon,observed_at,status,note", "deleted_at": "is.null", "limit": "100000",
              "and": f"(observed_at.gte.{days[0]},observed_at.lte.{days[-1]}T23:59:59+07:00)"}
    return supa.select("field_plots", params)


def _duplicates(rows: list[dict], existing: list[dict]) -> set[str]:
    """Ids of new rows that repeat a stored report under another id (R46): same day, within DUP_M m,
    same status, and the same report number when both have one. A row whose id is already stored is an
    update of that record, not a duplicate."""
    import math
    by_day: dict[str, list[dict]] = {}
    for e in existing:
        by_day.setdefault(str(e["observed_at"])[:10], []).append(e)
    stored = {e["id"] for e in existing}
    dup = set()
    for r in rows:
        if r["id"] in stored:
            continue
        for e in by_day.get(r["observed_at"][:10], []):
            dy = (float(e["lat"]) - r["lat"]) * 111320.0
            dx = (float(e["lon"]) - r["lon"]) * 111320.0 * math.cos(math.radians(r["lat"]))
            if math.hypot(dx, dy) > DUP_M or e.get("status") != r["status"]:
                continue
            a, b = _report_no(e.get("note")), _report_no(r.get("note"))
            if a and b and a != b:        # two different reports at one place and day (R8)
                continue
            dup.add(r["id"])
            break
    return dup


def import_rows(df: pd.DataFrame, user_id: str, source: str, approve: bool = True) -> dict:
    """Bulk-load existing field records (e.g. ฟป.1 reports) into field_plots, written by the server
    in the importing user's name. Ids are derived from place + date + source, so loading the same
    file again updates the rows instead of duplicating them."""
    import hashlib
    import re
    import requests
    import config as C
    rows, skipped = [], 0
    for r in df.to_dict("records"):
        st = {1: "burned", 0: "unburned"}.get(int(r.get("ref", -1)))
        lat, lon = r.get("latitude"), r.get("longitude")
        if st is None or lat != lat or lon != lon or not (5 <= float(lat) <= 21 and 97 <= float(lon) <= 106):
            skipped += 1
            continue
        d = r.get("date")
        day = d.strftime("%Y-%m-%d") if hasattr(d, "strftime") and d == d else None
        note = str(r.get("note") or "")[:500]
        area = r.get("area_rai")
        if area is None or area != area:
            m = re.search(r"([\d.,]+)\s*ไร่", note)
            area = float(m.group(1).replace(",", "")) if m else None
        sev = str(r.get("severity") or "").strip().lower()
        # one report = one row: two fires reported at the same place and day are kept apart by their
        # own report number (first part of the note, e.g. 32103-69-3), when the file has one
        rid = str(r.get("report_id") or note.split(" · ")[0] or "")[:60]
        key = f"{float(lat):.5f}|{float(lon):.5f}|{day}|{source}|{rid}"
        rows.append({"id": "imp-" + hashlib.sha1(key.encode()).hexdigest()[:20], "user_id": user_id,
                     "observed_at": (day + "T12:00:00+07:00") if day else pd.Timestamp.now(tz="Asia/Bangkok").isoformat(),
                     "lat": float(lat), "lon": float(lon), "source": source,
                     "officer": str(r.get("officer") or "")[:120], "agency": str(r.get("agency") or r.get("officer") or "")[:120],
                     "status": st, "severity": sev if sev in ("", "low", "moderate", "high", "unknown") else "",
                     "area_rai": area, "note": note, "device": "import"})
    if approve:      # official reports loaded by a researcher/admin count as reviewed
        now = pd.Timestamp.now(tz="UTC").isoformat()
        for x in rows:
            x.update({"review_status": "approved", "reviewed_by": user_id, "reviewed_at": now})
    # PostgREST bulk insert needs the same keys in every row, so keep nulls (area_rai may be null)
    rows = list({x["id"]: x for x in rows}.values())       # exact repeats in the file: keep one
    # the same reports loaded again from another version of the file get other ids: skip them (R46)
    try:
        dup = _duplicates(rows, _existing_near(rows))
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"duplicate check failed, nothing imported: {e}") from e
    rows = [x for x in rows if x["id"] not in dup]
    if not rows:
        return {"imported": 0, "skipped": skipped, "duplicates": len(dup)}
    for i in range(0, len(rows), 500):
        rq = requests.post(f"{C.SUPABASE_URL}/rest/v1/field_plots", params={"on_conflict": "id"}, json=rows[i:i + 500],
                           headers=supa._h({"Content-Type": "application/json",
                                            "Prefer": "resolution=merge-duplicates,return=minimal"}), timeout=60)
        if rq.status_code >= 300 and "review" in rq.text and approve:    # governance SQL not run yet
            return import_rows(df, user_id, source, approve=False)
        if rq.status_code >= 300:
            raise ValueError(f"Supabase {rq.status_code}: {rq.text[:200]}")
    return {"imported": len(rows), "skipped": skipped, "duplicates": len(dup)}
