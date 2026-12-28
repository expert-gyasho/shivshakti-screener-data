#!/usr/bin/env python3
"""Fetch and validate the official NSE EOD F&O files for the isolated GEX module.

Raw source files are uploaded as a short-lived GitHub Actions artifact. Only a
small provenance/status manifest is committed to the repository; this avoids
growing the Git history with multi-megabyte daily exchange files.
"""
from __future__ import annotations
import csv, gzip, hashlib, io, json, sys, zipfile
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPCookieProcessor
from http.cookiejar import CookieJar
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
SESSION = build_opener(HTTPCookieProcessor(CookieJar()))


def warm_nse_session():
    for home in ("https://www.nseindia.com/", "https://www.nseindia.in/"):
        try:
            req = Request(home, headers=HEADERS)
            with SESSION.open(req, timeout=30) as response:
                response.read(1024)
        except Exception as exc:
            print(f"Session warm-up warning for {home}: {exc}", file=sys.stderr)
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "gex" / "download"
MANIFEST = ROOT / "gex" / "data" / "latest-source-status.json"
BASES = ("https://nsearchives.nseindia.com/content/fo/", "https://archives.nseindia.com/content/fo/")
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
           "Accept": "*/*", "Referer": "https://www.nseindia.com/"}

def fetch(url: str) -> bytes:
    req = Request(url, headers=HEADERS)
    with SESSION.open(req, timeout=45) as response:
        data = response.read()
        if not data:
            raise ValueError("Empty response")
        return data

def get_report(filename: str, required: bool = True):
    errors = []
    for base in BASES:
        url = base + filename
        try:
            return fetch(url), url
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            errors.append(f"{url}: {exc}")
    if required:
        raise RuntimeError("Could not download required report: " + " | ".join(errors))
    return None, None

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def validate_bhavcopy(data: bytes, trade_date: str):
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"Expected one CSV in Bhavcopy ZIP; found {names}")
        raw = zf.read(names[0]).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    fields = reader.fieldnames or []
    required = {"TckrSymb", "XpryDt", "StrkPric", "OptnTp", "OpnIntrst"}
    missing = sorted(required - set(fields))
    if missing:
        raise ValueError(f"Bhavcopy schema missing columns: {missing}; got {fields}")
    rows = list(reader)
    if not rows:
        raise ValueError("Bhavcopy contains no data rows")
    dates = {str(r.get("TradDt", "")).replace("-", "") for r in rows}
    if trade_date not in dates:
        raise ValueError(f"Bhavcopy trade date mismatch: expected {trade_date}, got {sorted(dates)[:5]}")
    return {"csv_name": names[0], "rows": len(rows), "columns": fields}

def validate_gzip_csv(data: bytes, label: str):
    raw = gzip.decompress(data).decode("utf-8-sig")
    reader = csv.reader(io.StringIO(raw))
    header = next(reader, None)
    if not header or len(header) < 3:
        raise ValueError(f"{label} does not look like a CSV master")
    return {"columns": header, "header_column_count": len(header)}

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    # Prevent a missing optional report or a failed date fallback from leaving
    # a stale prior-day file in the next Actions artifact.
    for old_file in OUT.iterdir():
        if old_file.is_file():
            old_file.unlink()
    warm_nse_session()
    now = datetime.now(IST)
    # Try today and the preceding 6 calendar days. This naturally skips weekends
    # and exchange holidays without relying on a third-party trading calendar.
    candidates = [now.date() - timedelta(days=i) for i in range(7)]
    chosen = None
    errors = []
    for day in candidates:
        ymd = day.strftime("%Y%m%d")
        ddmmyyyy = day.strftime("%d%m%Y")
        bhav_name = f"BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
        try:
            bhav, bhav_url = get_report(bhav_name, required=True)
            bhav_check = validate_bhavcopy(bhav, ymd)
            contract_name = f"NSE_FO_contract_{ddmmyyyy}.csv.gz"
            contract, contract_url = get_report(contract_name, required=True)
            contract_check = validate_gzip_csv(contract, "Contract Master")
            delta_name = f"Contract_Delta_{ddmmyyyy}.csv"
            delta, delta_url = get_report(delta_name, required=False)
            delta_check = None
            if delta:
                # Validate readable CSV without imposing undocumented schema.
                text = delta.decode("utf-8-sig")
                rows = list(csv.reader(io.StringIO(text)))
                if len(rows) < 2:
                    raise ValueError("Contract Delta report is empty")
                delta_check = {"rows": len(rows)-1, "columns": rows[0]}
            files = [
                ("bhavcopy.zip", bhav, bhav_url),
                ("contract-master.csv.gz", contract, contract_url),
            ]
            if delta:
                files.append(("contract-delta.csv", delta, delta_url))
            records = []
            for name, content, url in files:
                path = OUT / name
                path.write_bytes(content)
                records.append({"name": name, "bytes": len(content), "sha256": sha(content), "source_url": url})
            chosen = {"trade_date": day.isoformat(), "trade_date_compact": ymd,
                      "downloaded_at_ist": now.isoformat(), "status": "source_files_validated",
                      "files": records, "validation": {"bhavcopy": bhav_check,
                      "contract_master": contract_check, "contract_delta": delta_check},
                      "note": "Raw sources are retained as a GitHub Actions artifact, not committed to git. No GEX values are calculated by this fetch stage."}
            break
        except Exception as exc:
            errors.append(f"{day.isoformat()}: {exc}")
    if not chosen:
        chosen = {"downloaded_at_ist": now.isoformat(), "status": "failed",
                  "errors": errors, "note": "Previous successful output must not be treated as today's data."}
        MANIFEST.write_text(json.dumps(chosen, indent=2), encoding="utf-8")
        print(json.dumps(chosen, indent=2))
        sys.exit(1)
    MANIFEST.write_text(json.dumps(chosen, indent=2), encoding="utf-8")
    print(json.dumps(chosen, indent=2))

if __name__ == "__main__":
    main()
