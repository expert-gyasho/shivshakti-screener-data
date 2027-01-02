#!/usr/bin/env python3
"""Probe documented NSE archive-host EOD URLs without the NSE website session API.

This is a connectivity/schema diagnostic only. It never substitutes third-party data
or treats a successful HTTP response as validated market data.
"""
from __future__ import annotations
import csv, gzip, io, json, urllib.request, zipfile
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

BASE = "https://nsearchives.nseindia.com/content/fo"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; ShivshaktiTraderEOD/1.0)",
    "Accept": "*/*",
}
IST = ZoneInfo("Asia/Kolkata")


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as response:
        data = response.read()
        if response.status != 200 or not data:
            raise RuntimeError(f"empty/non-200 response: {response.status}")
        return data


def main() -> int:
    today = datetime.now(IST).date()
    failures = []
    for offset in range(0, 10):
        day = today - timedelta(days=offset)
        ymd = day.strftime("%Y%m%d")
        ddmmyyyy = day.strftime("%d%m%Y")
        bhav_url = f"{BASE}/BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
        contract_url = f"{BASE}/NSE_FO_contract_{ddmmyyyy}.csv.gz"
        delta_candidates = [
            f"https://nsearchives.nseindia.com/archives/nsccl/fo/Contract_Delta_{ddmmyyyy}.csv",
            f"https://nsearchives.nseindia.com/content/nsccl/fo/Contract_Delta_{ddmmyyyy}.csv",
            f"https://archives.nseindia.com/content/fo/Contract_Delta_{ddmmyyyy}.csv",
            f"https://nsearchives.nseindia.com/content/fo/Contract_Delta_{ddmmyyyy}.csv",
        ]
        try:
            bhav = fetch(bhav_url)
            with zipfile.ZipFile(io.BytesIO(bhav)) as zf:
                csv_names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
                if len(csv_names) != 1:
                    raise ValueError(f"Bhavcopy ZIP expected one CSV, got {csv_names}")
                reader = csv.DictReader(io.TextIOWrapper(zf.open(csv_names[0]), encoding="utf-8-sig"))
                required = {"TckrSymb", "XpryDt", "StrkPric", "OptnTp", "OpnIntrst", "TradDt"}
                missing = sorted(required - set(reader.fieldnames or []))
                if missing:
                    raise ValueError(f"Bhavcopy missing columns: {missing}")
                first = next(reader, None)
                if not first:
                    raise ValueError("Bhavcopy CSV has no rows")
                actual_date = first.get("TradDt", "").replace("-", "")
                if actual_date != ymd:
                    raise ValueError(f"Bhavcopy trade date mismatch: expected {ymd}, got {actual_date}")
            contract = fetch(contract_url)
            with gzip.GzipFile(fileobj=io.BytesIO(contract)) as gz:
                header = next(csv.reader(io.TextIOWrapper(gz, encoding="utf-8-sig")), None)
            if not header or not {"FinInstrmId", "TckrSymb", "StrkPric", "OptnTp"}.issubset(set(header)):
                raise ValueError("Contract Master header failed schema check")
            delta = None
            delta_url = None
            delta_errors = []
            catalogue_url = "https://www.nseindia.in/api/daily-reports?key=FO"
            try:
                catalogue_raw = fetch(catalogue_url)
                catalogue = json.loads(catalogue_raw.decode("utf-8-sig"))
                for bucket in ("CurrentDay", "PreviousDay"):
                    for item in catalogue.get(bucket, []):
                        if str(item.get("fileActlName", "")).lower() == f"Contract_Delta_{ddmmyyyy}.csv".lower():
                            base = str(item.get("filePath", "")).strip().rstrip("/")
                            if base.startswith("https://") and base.split("/")[2] in {"nsearchives.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.in"}:
                                delta_url = base + "/" + str(item["fileActlName"])
                                delta = fetch(delta_url)
                                break
                    if delta is not None:
                        break
            except Exception as catalogue_exc:
                delta_errors.append(f"official reports catalogue: {type(catalogue_exc).__name__}: {catalogue_exc}")
            if delta is None:
                for candidate_url in delta_candidates:
                    try:
                        delta = fetch(candidate_url)
                        delta_url = candidate_url
                        break
                    except Exception as delta_exc:
                        delta_errors.append(f"{candidate_url}: {type(delta_exc).__name__}: {delta_exc}")
            if delta is None:
                raise RuntimeError("No official archive Contract Delta URL found: " + " | ".join(delta_errors))
            delta_reader = csv.DictReader(io.StringIO(delta.decode("utf-8-sig")))
            delta_required = {"Date", "Symbol", "Expiry day", "Strike Price", "Option Type", "Delta Factor"}
            delta_missing = sorted(delta_required - set(delta_reader.fieldnames or []))
            if delta_missing:
                raise ValueError(f"Contract Delta header missing columns: {delta_missing}; got {delta_reader.fieldnames}")
            delta_first = next(delta_reader, None)
            if not delta_first:
                raise ValueError("Contract Delta CSV has no data rows")
            if delta_first.get("Date", "").strip() != day.strftime("%d-%m-%Y"):
                raise ValueError(f"Contract Delta date mismatch: expected {day.strftime('%d-%m-%Y')}, got {delta_first.get('Date')}")
            print(json.dumps({
                "status": "archive_host_accessible",
                "trade_date_candidate": day.isoformat(),
                "bhavcopy_url": bhav_url,
                "bhavcopy_bytes": len(bhav),
                "contract_master_url": contract_url,
                "contract_master_bytes": len(contract),
                "contract_delta_url": delta_url,
                "contract_delta_bytes": len(delta),
                "contract_delta_columns": len(delta_reader.fieldnames or []),
                "contract_master_columns": len(header),
                "note": "Connectivity and header diagnostic only; full date/schema validation remains in production fetcher."
            }, indent=2))
            return 0
        except Exception as exc:
            failures.append(f"{day.isoformat()}: {type(exc).__name__}: {exc}")
    print(json.dumps({
        "status": "archive_host_unavailable_or_no_recent_archive",
        "attempts": failures,
        "note": "No alternate source is substituted. Existing official catalogue validation remains authoritative."
    }, indent=2))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
