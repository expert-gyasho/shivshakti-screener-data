#!/usr/bin/env python3
"""Normalize official NSE UDiFF F&O Bhavcopy + Contract Master for GEX.

Strictly joins by FinInstrmId. Contract-master epoch expiry, scaled strike,
option type and lot size are cross-checked against the dated Bhavcopy. Rows
with any mismatch are rejected; no guessed IV or metadata substitutions.
"""
from __future__ import annotations
import argparse, csv, gzip, io, json, math, zipfile
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
RISK_FREE_RATE = 0.065
DIVIDEND_YIELD = 0.0  # explicit simplifying assumption; stock dividends not yet modelled
PRICE_FIELDS = ("SttlmPric", "ClsPric")
REQUIRED_BHAV = {"FinInstrmId","TckrSymb","XpryDt","StrkPric","OptnTp","OpnIntrst","UndrlygPric","NewBrdLotQty"}
REQUIRED_CONTRACT = {"FinInstrmId","TckrSymb","XpryDt","StrkPric","OptnTp","NewBrdLotQty","FinInstrmNm"}

def num(row, key):
    value = row.get(key, "")
    if value is None or str(value).strip() == "":
        raise ValueError("missing " + key)
    x = float(value)
    if not math.isfinite(x):
        raise ValueError("non-finite " + key)
    return x

def load_bhav(path: Path):
    with zipfile.ZipFile(path) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"Bhavcopy ZIP must contain exactly one CSV, got {names}")
        raw = zf.read(names[0]).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(raw))
    missing = REQUIRED_BHAV - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"Bhavcopy missing columns: {sorted(missing)}")
    return list(reader)

def load_contracts(path: Path):
    with gzip.open(path, "rt", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = REQUIRED_CONTRACT - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Contract master missing columns: {sorted(missing)}")
        rows = list(reader)
    by_id = {}
    duplicates = 0
    for row in rows:
        key = row.get("FinInstrmId", "").strip()
        if not key:
            continue
        if key in by_id:
            duplicates += 1
        by_id[key] = row
    if duplicates:
        raise ValueError(f"Contract master has {duplicates} duplicate FinInstrmId values")
    return by_id, len(rows)

def epoch_date(value):
    # NSE contract-master XpryDt is Unix seconds. Do not infer an alternate epoch.
    stamp = float(value)
    if not math.isfinite(stamp) or stamp <= 0:
        raise ValueError("invalid contract expiry epoch")
    return datetime.fromtimestamp(stamp, IST).date()

def implied_vol(price, spot, strike, years, rate, kind):
    if min(price, spot, strike, years) <= 0:
        raise ValueError("non-positive IV input")
    def cdf(x):
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))
    def bs(vol):
        root = math.sqrt(years)
        d1 = (math.log(spot/strike)+(rate-DIVIDEND_YIELD+0.5*vol*vol)*years)/(vol*root)
        d2 = d1-vol*root
        if kind == "CE":
            return spot*math.exp(-DIVIDEND_YIELD*years)*cdf(d1)-strike*math.exp(-rate*years)*cdf(d2)
        return strike*math.exp(-rate*years)*cdf(-d2)-spot*math.exp(-DIVIDEND_YIELD*years)*cdf(-d1)
    lo, hi = 1e-4, 5.0
    if price < bs(lo)-0.05 or price > bs(hi)+0.05:
        raise ValueError("option premium outside Black-Scholes inversion bounds")
    for _ in range(100):
        mid=(lo+hi)/2
        if bs(mid) < price: lo=mid
        else: hi=mid
    return (lo+hi)/2

def normalize(bhav_rows, contracts, trade_date):
    accepted, rejected = [], []
    for row in bhav_rows:
        if row.get("OptnTp") not in ("CE","PE"):
            continue
        reason = None
        try:
            ident = row.get("FinInstrmId","").strip()
            contract = contracts.get(ident)
            if not contract:
                raise ValueError("FinInstrmId absent from contract master")
            if contract["TckrSymb"].strip() != row["TckrSymb"].strip():
                raise ValueError("symbol mismatch")
            if contract["OptnTp"].strip() != row["OptnTp"].strip():
                raise ValueError("option type mismatch")
            bhav_exp = date.fromisoformat(row["XpryDt"][:10])
            master_exp = epoch_date(contract["XpryDt"])
            expiry_warning = None if bhav_exp == master_exp else f"contract-master expiry differs ({master_exp}); Bhavcopy expiry used ({bhav_exp})"
            strike = num(row,"StrkPric")
            master_strike = num(contract,"StrkPric") / 100.0
            if abs(strike-master_strike) > 0.011:
                raise ValueError(f"strike mismatch: Bhavcopy {strike}, master {master_strike}")
            lot = int(num(row,"NewBrdLotQty"))
            master_lot = int(num(contract,"NewBrdLotQty"))
            if lot <= 0 or master_lot <= 0 or lot != master_lot:
                raise ValueError(f"lot-size mismatch: Bhavcopy {lot}, master {master_lot}")
            oi = int(num(row,"OpnIntrst"))
            spot = num(row,"UndrlygPric")
            premium = next((float(row[k]) for k in PRICE_FIELDS if row.get(k) and float(row[k]) > 0), 0.0)
            if oi <= 0:
                raise ValueError("zero open interest")
            if premium <= 0 or spot <= 0 or strike <= 0:
                raise ValueError("invalid premium, spot or strike")
            expiry_dt = datetime.combine(bhav_exp, time(15,30), IST)
            valuation_dt = datetime.combine(trade_date, time(15,30), IST)
            years = (expiry_dt-valuation_dt).total_seconds()/(365.0*24*3600)
            if years <= 0:
                raise ValueError("expired or same-day-at-close contract; exclude from EOD IV")
            iv = implied_vol(premium,spot,strike,years,RISK_FREE_RATE,row["OptnTp"])
            accepted.append({
                "instrument_id": ident, "symbol": row["TckrSymb"].strip(),
                "instrument_type": contract["FinInstrmNm"].strip(),
                "expiry": bhav_exp.isoformat(), "contract_master_expiry_warning": expiry_warning, "strike": strike, "option_type": row["OptnTp"],
                "oi_contracts": oi, "lot_size": lot, "underlying_quantity": oi*lot,
                "spot": spot, "option_price": premium,
                "option_price_source": "settlement" if row.get("SttlmPric") and float(row["SttlmPric"]) > 0 else "close",
                "time_years": years, "implied_volatility": iv,
                "risk_free_rate": RISK_FREE_RATE, "dividend_yield_assumption": DIVIDEND_YIELD,
            })
        except Exception as exc:
            reason = str(exc)
        if reason:
            rejected.append({"instrument_id": row.get("FinInstrmId"), "symbol": row.get("TckrSymb"),
                             "expiry": row.get("XpryDt"), "reason": reason})
    return accepted, rejected

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--download-dir",type=Path,default=Path(__file__).parent/"download")
    ap.add_argument("--trade-date",required=True,help="Bhavcopy trade date YYYY-MM-DD")
    ap.add_argument("--output",type=Path,default=Path(__file__).parent/"data"/"latest-options-normalized.json")
    args=ap.parse_args()
    trade_date=date.fromisoformat(args.trade_date)
    bhav=load_bhav(args.download_dir/"bhavcopy.zip")
    contracts, contract_count=load_contracts(args.download_dir/"contract-master.csv.gz")
    accepted,rejected=normalize(bhav,contracts,trade_date)
    report={"trade_date":trade_date.isoformat(),"status":"validated" if accepted else "blocked",
            "bhavcopy_rows":len(bhav),"contract_master_rows":contract_count,
            "option_rows_accepted":len(accepted),"option_rows_rejected":len(rejected),\n            "contract_expiry_warning_rows":sum(1 for x in accepted if x.get("contract_master_expiry_warning")),
            "assumptions":{"oi_unit":"contracts","lot_size_applied_once":True,
              "premium_priority":list(PRICE_FIELDS),"risk_free_rate":RISK_FREE_RATE,
              "dividend_yield":DIVIDEND_YIELD,"expiry_time_ist":"15:30",
              "positioning":"not inferred; scenario sign must be supplied separately"},
            "rejection_reasons":{},"options":accepted}
    for item in rejected:
        key=item["reason"].split(":")[0]
        report["rejection_reasons"][key]=report["rejection_reasons"].get(key,0)+1
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps({k:v for k,v in report.items() if k!="options"},indent=2))
    if not accepted:
        raise SystemExit("No options rows passed strict metadata/market validation; no GEX/DEX calculation permitted.")

if __name__=="__main__":
    main()
