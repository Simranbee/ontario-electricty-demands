"""Append hourly Ontario demand from IESO to the historical CSV (append-only).

Each run looks at the last WINDOW_DAYS of the IESO file and appends a new row for:
- hours that aren't in the history yet
- hours whose values differ from the latest version in the history

Existing rows are never changed or deleted. Every version of an hour is kept,
told apart by updated_on (UTC), so you can see the data as it was at any time.

Checks (a failed check exits with an error, so the GitHub run fails and emails you):
- shape: no missing values, and every complete day in the IESO file has 24 hours
  (IESO uses EST all year, so there are no 23- or 25-hour daylight saving days)
- freshness: the newest saved hour is no more than MAX_AGE old
"""

import io
import sys
from pathlib import Path

import pandas as pd
import requests

DEMAND_URL = "https://reports-public.ieso.ca/public/Demand/PUB_Demand.csv"
HIST_PATH = Path(__file__).resolve().parent.parent / "data" / "bronze" / "PUB_Demand.csv"
WINDOW_DAYS = 30
MAX_AGE = pd.Timedelta(days=2)
EST = "Etc/GMT+5"  # fixed UTC-5, no daylight saving, same as IESO

KEY_COLS = ["Date", "Hour"]
VALUE_COLS = ["Market Demand", "Ontario Demand"]


def fail(message):
    """Stop with a non-zero exit code so the GitHub Actions run is marked as failed."""
    sys.exit(f"CHECK FAILED: {message}")


def check_shape(new):
    """Fail if the downloaded IESO file looks wrong, before anything is saved."""
    if new.empty:
        fail("IESO file has no rows")
    if new[KEY_COLS + VALUE_COLS].isna().any().any():
        fail("IESO file has missing values")

    hours_per_day = new.groupby("Date")["Hour"].nunique()
    complete_days = hours_per_day.iloc[:-1]  # the newest day is still filling in
    bad_days = complete_days[complete_days != 24]
    if not bad_days.empty:
        fail(f"days without 24 hours: {bad_days.to_dict()}")


def check_freshness(newest_saved):
    """Fail if the newest saved hour is older than MAX_AGE."""
    now_est = pd.Timestamp.now(tz=EST).tz_localize(None)
    age = now_est - newest_saved
    print(f"newest saved hour: {newest_saved} | age: {age}")
    if age > MAX_AGE:
        fail(f"newest saved hour is {age} old (limit {MAX_AGE})")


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
    check_shape(new)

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
    if not to_append.empty:
        to_append["updated_on"] = pd.Timestamp.now(tz="UTC")
        to_append.to_csv(hist_path, mode="a", header=False, index=False)
        print(f"appended {len(to_append)} rows to {hist_path}")

    newest_saved = to_key(hist).max()
    if not to_append.empty:
        newest_saved = max(newest_saved, to_key(to_append).max())
    check_freshness(newest_saved)


if __name__ == "__main__":
    main()
