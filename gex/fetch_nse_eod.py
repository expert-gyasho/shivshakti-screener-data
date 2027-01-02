#!/usr/bin/env python3
"""Fetch official NSE F&O EOD reports through NSE's daily-report catalogue.

The catalogue exposes CurrentDay/PreviousDay report metadata. Raw files are
kept as a short-lived Actions artifact; only a compact provenance manifest is
committed. This stage validates sources only; it does not calculate GEX.
"""
from __future__ import annotations
import csv, gzip, hashlib, io, json, sys, time, zipfile
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, build_opener, HTTPCookieProcessor
from http.cookiejar import CookieJar
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "gex" / "download"
MANIFEST = ROOT / "gex" / "data" / "latest-source-status.json"
CATALOGUE = "https://www.nseindia.com/api/daily-reports?key=FO"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://www.nseindia.com/all-reports-derivatives",
}
COOKIE_JAR = CookieJar()
OPENER = build_opener(HTTPCookieProcessor(COOKIE_JAR))
NSE_HOME = "https://www.nseindia.com/"
NSE_SESSION_READY = False

def request_bytes(url: str, accept: str = "*/*") -> bytes:
    req = Request(url, headers={**HEADERS, "Accept": accept})
    last_error = None
    for attempt in range(3):
        try:
            with OPENER.open(req, timeout=60) as response:
                data = response.read()
                if not data:
                    raise ValueError(f"Empty response from {url}")
                return data
        except HTTPError as exc:
            response_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
            detail = {
                "url": url, "http_status": exc.code, "reason": str(exc.reason),
                "server": response_headers.get("server"),
                "via": response_headers.get("via"),
                "request_id": response_headers.get("x-request-id") or response_headers.get("x-amz-cf-id"),
                "content_type": response_headers.get("content-type"),
            }
            last_error = RuntimeError("NSE HTTP request failed: " + json.dumps(detail, sort_keys=True))
            if exc.code not in {429, 500, 502, 503, 504} or attempt == 2:
                raise last_error from exc
        except (URLError, TimeoutError) as exc:
            last_error = exc
            if attempt == 2:
                raise RuntimeError(f"NSE network request failed for {url}: {type(exc).__name__}: {exc}") from exc
        time.sleep(2 ** attempt)
    raise RuntimeError(f"NSE request failed for {url}: {last_error}")

def warm_up_nse_session():
    global NSE_SESSION_READY
    if NSE_SESSION_READY:
        return
    # NSE's public report API is commonly session-gated; obtain its normal
    # first-party cookies before requesting the catalogue. No proxy or bypass.
    request_bytes(NSE_HOME, "text/html,application/xhtml+xml")
    NSE_SESSION_READY = True

def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def get_catalogue():
    warm_up_nse_session()
    raw = request_bytes(CATALOGUE, "application/json")
    payload = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(payload, dict):
        raise ValueError("NSE daily-reports catalogue is not a JSON object")
    entries = []
    for bucket in ("CurrentDay", "PreviousDay"):
        value = payload.get(bucket, [])
        if isinstance(value, list):
            entries.extend(x for x in value if isinstance(x, dict))
    if not entries:
        raise ValueError(f"NSE catalogue returned no FO reports; keys={list(payload)}")
    return entries

def catalogue_file(entries, expected_name: str, required: bool = True):
    matches = []
    for item in entries:
        actual = str(item.get("fileActlName") or "").strip()
        if actual.lower() == expected_name.lower():
            base = str(item.get("filePath") or "").strip()
            if base:
                matches.append((base.rstrip("/") + "/" + actual, item))
    if not matches:
        if required:
            raise RuntimeError(f"{expected_name} is not present in NSE CurrentDay/PreviousDay catalogue")
        return None, None
    url, metadata = matches[0]
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {"nsearchives.nseindia.com", "archives.nseindia.com", "nsearchives.nseindia.in"}:
        raise ValueError(f"Unexpected NSE report URL in catalogue: {url}")
    return request_bytes(url), {"url": url, "file_key": metadata.get("fileKey"),
                                "trading_date": metadata.get("tradingDate")}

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
    header = next(csv.reader(io.StringIO(raw)), None)
    if not header or len(header) < 3:
        raise ValueError(f"{label} does not look like a CSV master")
    return {"columns": header, "header_column_count": len(header)}

def validate_delta_csv(data: bytes, trade_date: str):
    raw = data.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    required = {"Date", "Symbol", "Expiry day", "Strike Price", "Option Type", "Delta Factor"}
    missing = sorted(required - set(reader.fieldnames or []))
    if missing:
        raise ValueError(f"Contract Delta schema missing columns: {missing}")
    rows = list(reader)
    if not rows:
        raise ValueError("Contract Delta report is empty")
    expected = datetime.strptime(trade_date, "%Y%m%d").strftime("%d-%m-%Y")
    dates = {str(row.get("Date", "")).strip() for row in rows}
    if dates != {expected}:
        raise ValueError(f"Contract Delta trade date mismatch: expected {expected}, got {sorted(dates)[:5]}")
    for row in rows:
        kind = str(row.get("Option Type", "")).strip()
        if kind not in {"CE", "PE", "FF"}:
            raise ValueError(f"Unexpected Contract Delta option type: {kind}")
        factor = float(row["Delta Factor"])
        if not (-1.000001 <= factor <= 1.000001):
            raise ValueError(f"Contract Delta factor outside [-1,1]: {factor}")
        if kind in {"CE", "PE"}:
            datetime.strptime(row["Expiry day"].strip(), "%d-%m-%Y")
            float(row["Strike Price"])
    return {"rows": len(rows), "columns": reader.fieldnames,
            "option_rows": sum(1 for row in rows if row["Option Type"].strip() in {"CE", "PE"})}

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    for old_file in OUT.iterdir():
        if old_file.is_file():
            old_file.unlink()
    now = datetime.now(IST)
    try:
        entries = get_catalogue()
        # The catalogue deliberately exposes only CurrentDay and PreviousDay.
        # Select a date only when all required reports for that same date exist.
        candidates = []
        for item in entries:
            name = str(item.get("fileActlName") or "")
            prefix = "BhavCopy_NSE_FO_0_0_0_"
            suffix = "_F_0000.csv.zip"
            if name.startswith(prefix) and name.endswith(suffix):
                ymd = name[len(prefix):-len(suffix)]
                if len(ymd) == 8 and ymd.isdigit():
                    candidates.append(ymd)
        candidates = sorted(set(candidates), reverse=True)
        if not candidates:
            raise RuntimeError("No UDiFF F&O Bhavcopy found in NSE daily-report catalogue")
        errors = []
        chosen = None
        for ymd in candidates:
            ddmmyyyy = datetime.strptime(ymd, "%Y%m%d").strftime("%d%m%Y")
            try:
                bhav_name = f"BhavCopy_NSE_FO_0_0_0_{ymd}_F_0000.csv.zip"
                contract_name = f"NSE_FO_contract_{ddmmyyyy}.csv.gz"
                delta_name = f"Contract_Delta_{ddmmyyyy}.csv"
                bhav, bhav_meta = catalogue_file(entries, bhav_name, True)
                contract, contract_meta = catalogue_file(entries, contract_name, True)
                delta, delta_meta = catalogue_file(entries, delta_name, True)
                bhav_check = validate_bhavcopy(bhav, ymd)
                contract_check = validate_gzip_csv(contract, "Contract Master")
                delta_check = validate_delta_csv(delta, ymd)
                files = [
                    ("bhavcopy.zip", bhav, bhav_meta),
                    ("contract-master.csv.gz", contract, contract_meta),
                ]
                files.append(("contract-delta.csv", delta, delta_meta))
                records = []
                for filename, data, metadata in files:
                    (OUT / filename).write_bytes(data)
                    records.append({"name": filename, "bytes": len(data), "sha256": sha(data),
                                    "source_url": metadata["url"], "file_key": metadata.get("file_key")})
                trade_day = datetime.strptime(ymd, "%Y%m%d").date().isoformat()
                chosen = {
                    "trade_date": trade_day, "trade_date_compact": ymd,
                    "downloaded_at_ist": now.isoformat(), "status": "source_files_validated",
                    "files": records,
                    "validation": {"bhavcopy": bhav_check, "contract_master": contract_check,
                                   "contract_delta": delta_check},
                    "note": "Fetched via NSE daily-report catalogue. Raw sources are retained as a GitHub Actions artifact, not committed to git. No GEX values are calculated by this fetch stage."
                }
                break
            except Exception as exc:
                errors.append(f"{ymd}: {exc}")
        if not chosen:
            raise RuntimeError("No complete same-date FO source set: " + " | ".join(errors))
    except Exception as exc:
        chosen = {"downloaded_at_ist": now.isoformat(), "status": "failed",
                  "errors": [str(exc)],
                  "note": "Previous successful output must not be treated as today's data."}
        MANIFEST.write_text(json.dumps(chosen, indent=2), encoding="utf-8")
        print(json.dumps(chosen, indent=2))
        sys.exit(1)
    MANIFEST.write_text(json.dumps(chosen, indent=2), encoding="utf-8")
    print(json.dumps(chosen, indent=2))

if __name__ == "__main__":
    main()
