"""Append IESO's latest day-ahead totals (DATotals) to the bronze CSV (append-only).

PUB_DATotals.xml holds the day-ahead schedule for tomorrow. Each run:
- downloads and parses it into long format (one row per hour and measurement)
- skips it if this exact version (delivery_date + created_at) is already saved,
  so rerunning the job never creates duplicates
- otherwise appends it with an updated_on timestamp (UTC)

Checks (a failed check exits with an error, so the GitHub run fails and emails you):
- shape: exactly 24 hours x the 7 expected measurements, no missing values
- freshness: in the evening run (from EVENING_HOUR EST), tomorrow's forecast must be saved;
  earlier in the day, today's must be
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import requests

DA_URL = "https://reports-public.ieso.ca/public/DATotals/PUB_DATotals.xml"
DA_PATH = Path(__file__).resolve().parent.parent / "data" / "bronze" / "PUB_DATotals.csv"
NS = {"ieso": "http://www.ieso.ca/schema"}
EST = "Etc/GMT+5"  # fixed UTC-5, no daylight saving, same as IESO
EVENING_HOUR = 19  # the 8 pm EST backup run is after this, so tomorrow must be in by then

EXPECTED_QUANTITIES = {
    "Total Energy", "Total Loss", "Total Load", "Total Dispatch Load",
    "Total 10S", "Total 10N", "Total 30R",
}


def fail(message):
    """Stop with a non-zero exit code so the GitHub Actions run is marked as failed."""
    sys.exit(f"CHECK FAILED: {message}")


def check_shape(df):
    """Fail if the downloaded file looks wrong, before anything is saved."""
    if df.isna().any().any():
        fail("file has missing values")
    hours = set(df["hour"].astype(int))
    if hours != set(range(1, 25)):
        fail(f"expected hours 1-24: missing {sorted(set(range(1, 25)) - hours)}, "
             f"unexpected {sorted(hours - set(range(1, 25)))}")
    quantities = set(df["quantity"])
    if quantities != EXPECTED_QUANTITIES:
        fail(f"measurements changed: missing {EXPECTED_QUANTITIES - quantities}, "
             f"new {quantities - EXPECTED_QUANTITIES}")
    if len(df) != 24 * len(EXPECTED_QUANTITIES):
        fail(f"expected {24 * len(EXPECTED_QUANTITIES)} rows, got {len(df)}")


def check_freshness(latest_saved):
    """Fail if the forecast we should have by now isn't saved."""
    now_est = pd.Timestamp.now(tz=EST)
    today = now_est.date()
    required = today + pd.Timedelta(days=1) if now_est.hour >= EVENING_HOUR else today
    print(f"latest saved delivery date: {latest_saved} | required by now: {required}")
    if pd.Timestamp(latest_saved).date() < required:
        fail(f"latest saved delivery date is {latest_saved}, expected {required}")


def parse_da(xml_bytes):
    """Parse one DATotals XML file into rows (one per hour and measurement)."""
    root = ET.fromstring(xml_bytes)
    created_at = root.find("ieso:DocHeader/ieso:CreatedAt", NS).text
    body = root.find("ieso:DocBody", NS)
    delivery_date = body.find("ieso:DeliveryDate", NS).text

    rows = []
    for he in body.findall("ieso:Energies/ieso:HourlyEnergy", NS):
        hour = int(he.find("ieso:DeliveryHour", NS).text)
        for mq in he.findall("ieso:MQ", NS):
            rows.append({
                "created_at": created_at,
                "delivery_date": delivery_date,
                "hour": hour,
                "quantity": mq.find("ieso:MarketQuantity", NS).text,
                "mw": float(mq.find("ieso:EnergyMW", NS).text),
            })
    return pd.DataFrame(rows)


def main(da_path=DA_PATH):
    hist = pd.read_csv(da_path)

    response = requests.get(DA_URL, timeout=30)
    response.raise_for_status()
    df = parse_da(response.content)
    check_shape(df)

    delivery_date = df["delivery_date"].iloc[0]
    created_at = df["created_at"].iloc[0]

    # A version = delivery_date + created_at; a republish gets a new created_at
    already_have = (
        (hist["delivery_date"] == delivery_date) & (hist["created_at"] == created_at)
    ).any()
    print(f"delivery date: {delivery_date} | created at: {created_at} | already saved: {already_have}")

    if not already_have:
        df["updated_on"] = pd.Timestamp.now(tz="UTC")
        df.to_csv(da_path, mode="a", header=False, index=False)
        print(f"appended {len(df)} rows to {da_path}")

    check_freshness(max(hist["delivery_date"].max(), delivery_date))


if __name__ == "__main__":
    main()
