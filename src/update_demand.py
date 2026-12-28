"""Append hourly Ontario demand from IESO to the historical CSV (append-only).

Each run looks at the last WINDOW_DAYS of the IESO file and appends a new row for:
- hours that aren't in the history yet
- hours whose values differ from the latest version in the history

Existing rows are never changed or deleted. Every version of an hour is kept,
told apart by updated_on (UTC), so you can see the data as it was at any time.
"""

import io
from pathlib import Path

import pandas as pd
import requests

DEMAND_URL = "https://reports-public.ieso.ca/public/Demand/PUB_Demand.csv"
HIST_PATH = Path(__file__).resolve().parent.parent / "data" / "bronze" / "PUB_Demand.csv"
WINDOW_DAYS = 30

KEY_COLS = ["Date", "Hour"]
VALUE_COLS = ["Market Demand", "Ontario Demand"]


def to_key(df):
    """Combine Date + Hour into one sortable timestamp (hour 24 -> next day 00:00)."""
    return pd.to_datetime(df["Date"]) + pd.to_timedelta(df["Hour"], unit="h")


def latest_versions(hist):
    """Keep only the most recent version (by updated_on) of each Date + Hour."""
    order = pd.to_datetime(hist["updated_on"], utc=True, format="ISO8601").argsort(kind="stable")
    return hist.iloc[order].drop_duplicates(subset=KEY_COLS, keep="last")


def main(hist_path=HIST_PATH):
    hist = pd.read_csv(hist_path)

    response = requests.get(DEMAND_URL, timeout=30)
    response.raise_for_status()
    new = pd.read_csv(io.StringIO(response.text), skiprows=3)

    # Only look at the last WINDOW_DAYS of the IESO file
    cutoff = to_key(new).max() - pd.Timedelta(days=WINDOW_DAYS)
    recent = new[to_key(new) > cutoff]

    # Compare against the latest version of each hour, not any old version
    merged = recent.merge(
        latest_versions(hist)[KEY_COLS + VALUE_COLS],
        on=KEY_COLS,
        how="left",
        suffixes=("", "_old"),
        indicator=True,
    )
    is_new = merged["_merge"] == "left_only"
    is_changed = (merged["_merge"] == "both") & (
        (merged[VALUE_COLS].values != merged[[c + "_old" for c in VALUE_COLS]].values).any(axis=1)
    )

    print(f"window from {cutoff} | new hours: {is_new.sum()} | revised hours: {is_changed.sum()}")

    to_append = merged.loc[is_new | is_changed, KEY_COLS + VALUE_COLS].copy()
    if to_append.empty:
        return

    to_append["updated_on"] = pd.Timestamp.now(tz="UTC")
    to_append.to_csv(hist_path, mode="a", header=False, index=False)
    print(f"appended {len(to_append)} rows to {hist_path}")


if __name__ == "__main__":
    main()
