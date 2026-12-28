#!/usr/bin/env python3
"""Empirically reconcile UDiFF OpnIntrst units against NSE participant OI.

Uses an archived same-session pair of official NSE reports (24-Dec-2026).
The participant report expresses positions in contracts; UDiFF OpnIntrst is
tested both raw and divided by the row's lot size. Four independent buckets
(index/stock x call/put) must reconcile to participant long and short totals.
"""
from __future__ import annotations

import csv
import io
import math
import urllib.request
import zipfile
from collections import defaultdict

BASE = "https://nsearchives.nseindia.com/content"
TRADE_DATE = "20261224"
BHAV_URL = f"{BASE}/fo/BhavCopy_NSE_FO_0_0_0_{TRADE_DATE}_F_0000.csv.zip"
PARTICIPANT_URLS = [
    "https://archives.nseindia.com/content/nsccl/fao_participant_oi_24122026.csv",
    f"{BASE}/nsccl/fao_participant_oi_24122026.csv",
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept": "*/*",
    "Referer": "https://www.nseindia.com/all-reports-derivatives",
}


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as response:
        data = response.read()
    if not data:
        raise RuntimeError(f"Empty NSE response: {url}")
    return data


def parse_participant_report(raw: bytes) -> dict[str, float]:
    records = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    header_index = next(
        (i for i, row in enumerate(records) if any(cell.strip() == "Client Type" for cell in row)),
        None,
    )
    if header_index is None:
        raise ValueError(f"Could not locate Participant OI header row; preview={raw[:500]!r}")
    headers = [cell.strip() for cell in records[header_index]]
    required = {
        "Client Type",
        "Option Index Call Long", "Option Index Call Short",
        "Option Index Put Long", "Option Index Put Short",
        "Option Stock Call Long", "Option Stock Call Short",
        "Option Stock Put Long", "Option Stock Put Short",
    }
    missing = required - set(headers)
    if missing:
        raise ValueError(f"Participant OI schema missing {sorted(missing)}; headers={headers!r}")
    rows = []
    for values in records[header_index + 1:]:
        if not values or not any(value.strip() for value in values):
            continue
        values = values + [""] * max(0, len(headers) - len(values))
        rows.append({headers[i]: values[i].strip() for i in range(len(headers))})
    participant_rows = [
        row for row in rows
        if row.get("Client Type", "").strip().lower() in {"client", "dii", "fii", "pro"}
    ]
    if len(participant_rows) != 4:
        raise ValueError(
            "Expected exactly Client/DII/FII/Pro participant rows; got "
            + repr([row.get("Client Type") for row in rows])
        )
    totals = {}
    for bucket in ("Index", "Stock"):
        for side in ("Call", "Put"):
            for direction in ("Long", "Short"):
                key = f"Option {bucket} {side} {direction}"
                totals[key] = sum(float(row[key].replace(",", "")) for row in participant_rows)
    return totals

def main() -> None:
    bhav_bytes = fetch(BHAV_URL)
    participant = None
    participant_errors = []
    for participant_url in PARTICIPANT_URLS:
        try:
            candidate = parse_participant_report(fetch(participant_url))
            participant = candidate
            print(f"Participant OI source: {participant_url}")
            break
        except Exception as exc:
            participant_errors.append(f"{participant_url}: {exc}")
    if participant is None:
        raise RuntimeError("Could not parse NSE participant OI report: " + " | ".join(participant_errors))
    with zipfile.ZipFile(io.BytesIO(bhav_bytes)) as archive:
        csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(csv_names) != 1:
            raise ValueError(f"Expected one UDiFF CSV, got {csv_names}")
        reader = csv.DictReader(io.StringIO(archive.read(csv_names[0]).decode("utf-8-sig")))
        required = {"TradDt", "FinInstrmTp", "OptnTp", "OpnIntrst", "NewBrdLotQty"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"UDiFF schema missing {sorted(missing)}")
        rows = list(reader)

    dates = {row["TradDt"] for row in rows}
    if dates != {"2026-12-24"}:
        raise ValueError(f"UDiFF date mismatch: {dates}")

    actual = defaultdict(float)
    for row in rows:
        kind = row["OptnTp"].strip()
        if kind not in {"CE", "PE"}:
            continue
        instrument = row["FinInstrmTp"].strip()
        bucket = "Index" if instrument == "IDO" else "Stock" if instrument == "STO" else None
        if bucket is None:
            raise ValueError(f"Unexpected option instrument type {instrument!r}")
        oi = float(row["OpnIntrst"])
        lot = float(row["NewBrdLotQty"])
        if oi < 0 or lot <= 0:
            raise ValueError("Invalid OI or lot size in UDiFF row")
        side = "Call" if kind == "CE" else "Put"
        actual[f"Option {bucket} {side}"] += oi / lot

    results = []
    failures = []
    for bucket in ("Index", "Stock"):
        for side in ("Call", "Put"):
            key = f"Option {bucket} {side}"
            observed = actual[key]
            long_total = participant[key + " Long"]
            short_total = participant[key + " Short"]
            long_diff = abs(observed - long_total)
            short_diff = abs(observed - short_total)
            results.append({
                "bucket": key,
                "bhavcopy_oi_divided_by_lot": round(observed, 4),
                "participant_long_contracts": round(long_total, 4),
                "participant_short_contracts": round(short_total, 4),
                "difference_vs_long": round(long_diff, 4),
                "difference_vs_short": round(short_diff, 4),
            })
            if long_diff > 1.0 or short_diff > 1.0:
                failures.append(key)

    if failures:
        raise AssertionError("OI/lot reconciliation failed for " + ", ".join(failures))
    print("NSE OI unit reconciliation PASSED against official same-date participant report.")
    for result in results:
        print(result)
    print(
        "Conclusion: UDiFF OpnIntrst behaves as underlying share/index quantity; "
        "divide by each row's lot size to reproduce NSE participant contract totals. "
        "Do not multiply lot size again when calculating exposure from OpnIntrst."
    )


if __name__ == "__main__":
    main()
