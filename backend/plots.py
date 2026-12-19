"""Field plots live in Supabase (table field_plots, bucket field-photos).
Phones and browsers write them directly with the user's own session (RLS enforces ownership);
the server only reads them, with the service key, to compare them with the maps."""
from __future__ import annotations

import pandas as pd

import supa


def query(date_from: str | None = None, date_to: str | None = None) -> list[dict]:
    params = {"select": "id,lat,lon,observed_at,status,severity,officer,source",
              "deleted_at": "is.null", "order": "observed_at.desc", "limit": "100000"}
    flt = []
    if date_from:
        flt.append(f"observed_at.gte.{date_from}")
    if date_to:
        flt.append(f"observed_at.lte.{date_to}T23:59:59")
    if flt:
        params["and"] = "(" + ",".join(flt) + ")"
    return supa.select("field_plots", params)


def to_frame(rows: list[dict]) -> pd.DataFrame:
    """Shape expected by verify.field_results()."""
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df.rename(columns={"lat": "latitude", "lon": "longitude"})
    df["date"] = pd.to_datetime(df["observed_at"].str[:10], errors="coerce")
    df["ref"] = df["status"].map({"burned": 1, "active": 1, "unburned": 0}).fillna(-1).astype(int)
    return df
