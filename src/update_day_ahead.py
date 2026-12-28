"""Append IESO's latest day-ahead totals (DATotals) to the bronze CSV (append-only).

PUB_DATotals.xml holds the day-ahead schedule for tomorrow. Each run:
- downloads and parses it into long format (one row per hour and measurement)
- skips it if this exact version (delivery_date + created_at) is already saved,
  so rerunning the job never creates duplicates
- otherwise appends it with an updated_on timestamp (UTC)
"""

import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import requests

DA_URL = "https://reports-public.ieso.ca/public/DATotals/PUB_DATotals.xml"
DA_PATH = Path(__file__).resolve().parent.parent / "data" / "bronze" / "PUB_DATotals.csv"
NS = {"ieso": "http://www.ieso.ca/schema"}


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

    delivery_date = df["delivery_date"].iloc[0]
    created_at = df["created_at"].iloc[0]

    # A version = delivery_date + created_at; a republish gets a new created_at
    already_have = (
        (hist["delivery_date"] == delivery_date) & (hist["created_at"] == created_at)
    ).any()
    print(f"delivery date: {delivery_date} | created at: {created_at} | already saved: {already_have}")

    if already_have:
        return

    df["updated_on"] = pd.Timestamp.now(tz="UTC")
    df.to_csv(da_path, mode="a", header=False, index=False)
    print(f"appended {len(df)} rows to {da_path}")


if __name__ == "__main__":
    main()
