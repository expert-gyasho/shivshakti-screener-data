#!/usr/bin/env python3
"""Normalize dated NSE UDiFF F&O Bhavcopy, Contract Master and NCL Contract Delta."""
from __future__ import annotations
import argparse, csv, gzip, io, json, math, zipfile
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
RISK_FREE_RATE = 0.06  # RBI policy repo proxy: 6.00% effective 2026-12-04
DIVIDEND_YIELD_FALLBACK = 0.0
FUTURES_MIN_DAYS = 14
FUTURES_MIN_VOLUME = 10
DIVIDEND_YIELD_MIN = -0.05
DIVIDEND_YIELD_MAX = 0.20
PRICE_FIELDS = ("SttlmPric", "ClsPric")
REQUIRED_BHAV = {"FinInstrmTp","FinInstrmId","TckrSymb","XpryDt","StrkPric","OptnTp","OpnIntrst","UndrlygPric","NewBrdLotQty"}
REQUIRED_CONTRACT = {"FinInstrmId","TckrSymb","XpryDt","StrkPric","OptnTp","NewBrdLotQty","FinInstrmNm"}
REQUIRED_DELTA = {"Date","Symbol","Expiry day","Strike Price","Option Type","Delta Factor"}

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

def load_contract_deltas(path: Path):
    """Load clearing-corporation delta factors; these are FE/composite deltas, not dealer-side data."""
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = REQUIRED_DELTA - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Contract Delta missing columns: {sorted(missing)}")
        rows = list(reader)
    by_key = {}
    duplicates = 0
    for row in rows:
        kind = row.get("Option Type", "").strip()
        if kind not in ("CE", "PE"):
            continue
        expiry = datetime.strptime(row["Expiry day"].strip(), "%d-%m-%Y").date()
        strike = num(row, "Strike Price")
        factor = num(row, "Delta Factor")
        if not -1.000001 <= factor <= 1.000001:
            raise ValueError(f"Delta Factor outside [-1,1]: {factor}")
        key = (row["Symbol"].strip(), expiry, strike, kind)
        if key in by_key:
            duplicates += 1
        by_key[key] = factor
    if duplicates:
        raise ValueError(f"Contract Delta has {duplicates} duplicate option keys")
    return by_key, len(rows)

def epoch_date(value):
    stamp = float(value)
    if not math.isfinite(stamp) or stamp <= 0:
        raise ValueError("invalid contract expiry epoch")
    return datetime.fromtimestamp(stamp, IST).date()

def implied_vol(price, spot, strike, years, rate, kind, dividend_yield=DIVIDEND_YIELD_FALLBACK):
    if min(price, spot, strike, years) <= 0:
        raise ValueError("non-positive IV input")
    def cdf(x):
        return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))
    def bs(vol):
        root = math.sqrt(years)
        d1 = (math.log(spot/strike)+(rate-dividend_yield+0.5*vol*vol)*years)/(vol*root)
        d2 = d1-vol*root
        if kind == "CE":
            return spot*math.exp(-dividend_yield*years)*cdf(d1)-strike*math.exp(-rate*years)*cdf(d2)
        return strike*math.exp(-rate*years)*cdf(-d2)-spot*math.exp(-dividend_yield*years)*cdf(-d1)
    lo, hi = 1e-4, 5.0
    if price < bs(lo)-1e-6 or price > bs(hi)+1e-6:
        raise ValueError("option premium outside Black-Scholes inversion bounds")
    for _ in range(100):
        mid=(lo+hi)/2
        if bs(mid) < price: lo=mid
        else: hi=mid
    result=(lo+hi)/2
    if result <= 1.001e-4 or result >= 4.995:
        raise ValueError("IV solution at numerical boundary; unreliable for gamma")
    return result

def build_futures_implied_carry(bhav_rows, trade_date, rate=RISK_FREE_RATE):
    """Estimate a per-symbol/expiry net-carry proxy from liquid same-expiry NSE futures."""
    candidates = {}
    diagnostics = {"futures_rows_seen": 0, "accepted_expiries": 0, "rejected": {}}
    def reject(reason):
        diagnostics["rejected"][reason] = diagnostics["rejected"].get(reason, 0) + 1
    for row in bhav_rows:
        if row.get("FinInstrmTp") not in ("STF", "IDF"):
            continue
        diagnostics["futures_rows_seen"] += 1
        try:
            symbol = row["TckrSymb"].strip()
            expiry = date.fromisoformat(row["XpryDt"][:10])
            days = (expiry - trade_date).days
            if days < FUTURES_MIN_DAYS:
                reject("expiry_too_near")
                continue
            volume = num(row, "TtlTradgVol")
            open_interest = num(row, "OpnIntrst")
            if volume < FUTURES_MIN_VOLUME or open_interest <= 0:
                reject("insufficient_futures_activity")
                continue
            spot = num(row, "UndrlygPric")
            futures_price = next((float(row[k]) for k in PRICE_FIELDS
                                  if row.get(k) and float(row[k]) > 0), 0.0)
            if spot <= 0 or futures_price <= 0:
                reject("invalid_futures_or_spot_price")
                continue
            years = days / 365.0
            implied_carry = rate - math.log(futures_price / spot) / years
            if not math.isfinite(implied_carry) or not DIVIDEND_YIELD_MIN <= implied_carry <= DIVIDEND_YIELD_MAX:
                reject("implied_carry_outside_quality_bounds")
                continue
            key = (symbol, expiry)
            candidates.setdefault(key, []).append({
                "dividend_yield": implied_carry, "spot": spot,
                "futures_price": futures_price, "days_to_expiry": days,
                "volume": volume, "open_interest": open_interest,
                "price_source": "settlement" if row.get("SttlmPric") and float(row["SttlmPric"]) > 0 else "close",
            })
        except Exception:
            reject("invalid_futures_row")
    carry = {}
    for key, values in candidates.items():
        if len(values) != 1:
            reject("duplicate_futures_contract_key")
            continue
        carry[key] = values[0]
    diagnostics["accepted_expiries"] = len(carry)
    return carry, diagnostics


def normalize(bhav_rows, contracts, trade_date, contract_deltas, dividend_yields=None):
    accepted, rejected = [], []
    dividend_yields = dividend_yields or {}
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
            strike = num(row,"StrkPric")
            master_strike = num(contract,"StrkPric") / 100.0
            if abs(strike-master_strike) > 0.011:
                raise ValueError(f"strike mismatch: Bhavcopy {strike}, master {master_strike}")
            lot = int(num(row,"NewBrdLotQty"))
            master_lot = int(num(contract,"NewBrdLotQty"))
            if lot <= 0 or master_lot <= 0 or lot != master_lot:
                raise ValueError(f"lot-size mismatch: Bhavcopy {lot}, master {master_lot}")
            oi_underlying_quantity = int(num(row,"OpnIntrst"))
            spot = num(row,"UndrlygPric")
            premium = next((float(row[k]) for k in PRICE_FIELDS if row.get(k) and float(row[k]) > 0), 0.0)
            if oi_underlying_quantity <= 0:
                raise ValueError("zero open interest")
            if premium <= 0 or spot <= 0 or strike <= 0:
                raise ValueError("invalid premium, spot or strike")
            delta_key = (row["TckrSymb"].strip(), bhav_exp, strike, row["OptnTp"])
            if delta_key not in contract_deltas:
                raise ValueError("matching NSE Clearing Contract Delta row absent")
            clearing_delta = contract_deltas[delta_key]
            expiry_dt = datetime.combine(bhav_exp, time(15,30), IST)
            valuation_dt = datetime.combine(trade_date, time(15,30), IST)
            years = (expiry_dt-valuation_dt).total_seconds()/(365.0*24*3600)
            if years <= 0:
                raise ValueError("expired or same-day-at-close contract; exclude from EOD IV")
            carry = dividend_yields.get((row["TckrSymb"].strip(), bhav_exp))
            if carry and abs(carry["spot"] - spot) / spot * 100.0 <= 0.5:
                dividend_yield = carry["dividend_yield"]
                dividend_yield_source = "same_expiry_nse_futures_implied_net_carry_proxy"
            else:
                dividend_yield = DIVIDEND_YIELD_FALLBACK
                dividend_yield_source = "zero_fallback_no_reliable_same_expiry_futures"
            iv = implied_vol(premium,spot,strike,years,RISK_FREE_RATE,row["OptnTp"],dividend_yield)
            try:
                master_exp = epoch_date(contract["XpryDt"])
                master_expiry_warning = None if bhav_exp == master_exp else (
                    f"Contract Master XpryDt decodes to {master_exp}; Bhavcopy and NCL Delta agree on {bhav_exp}. "
                    "Master expiry field retained for audit only."
                )
            except Exception:
                master_exp = None
                master_expiry_warning = "Contract Master XpryDt could not be decoded; Bhavcopy and NCL Delta expiry used."
            accepted.append({
                "instrument_id": ident, "symbol": row["TckrSymb"].strip(),
                "instrument_type": contract["FinInstrmNm"].strip(),
                "expiry": bhav_exp.isoformat(), "contract_master_expiry_raw": contract.get("XpryDt"),
                "contract_master_expiry_decoded": master_exp.isoformat() if master_exp else None,
                "contract_master_expiry_warning": master_expiry_warning,
                "strike": strike, "option_type": row["OptnTp"],
                "oi_source_unit": "underlying_quantity",
                "oi_underlying_quantity": oi_underlying_quantity,
                "oi_contracts_equivalent": oi_underlying_quantity/lot,
                "lot_size": lot, "underlying_quantity": oi_underlying_quantity,
                "ncl_clearing_delta_factor": clearing_delta,
                "gross_delta_equivalent_quantity": oi_underlying_quantity*abs(clearing_delta),
                "spot": spot, "option_price": premium,
                "option_price_source": "settlement" if row.get("SttlmPric") and float(row["SttlmPric"]) > 0 else "close",
                "time_years": years, "implied_volatility": iv,
                "risk_free_rate": RISK_FREE_RATE, "dividend_yield_assumption": dividend_yield,
                "dividend_yield_source": dividend_yield_source,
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
    deltas, delta_rows=load_contract_deltas(args.download_dir/"contract-delta.csv")
    futures_carry, futures_diagnostics = build_futures_implied_carry(bhav, trade_date)
    accepted,rejected=normalize(bhav,contracts,trade_date,deltas,futures_carry)
    carry_rows = sum(1 for row in accepted if row["dividend_yield_source"] == "same_expiry_nse_futures_implied_net_carry_proxy")
    fallback_rows = len(accepted) - carry_rows
    report={"trade_date":trade_date.isoformat(),"status":"validated" if accepted else "blocked",
            "bhavcopy_rows":len(bhav),"contract_master_rows":contract_count,
            "contract_delta_rows":delta_rows,
            "option_rows_accepted":len(accepted),"option_rows_rejected":len(rejected),
            "contract_master_expiry_warning_rows":sum(1 for x in accepted if x.get("contract_master_expiry_warning")),
            "oi_lot_multiple_warning_rows":sum(1 for x in accepted if x["oi_underlying_quantity"] % x["lot_size"] != 0),
            "oi_lot_multiple_warning_by_symbol":{symbol:sum(1 for x in accepted if x["symbol"]==symbol and x["oi_underlying_quantity"] % x["lot_size"] != 0) for symbol in sorted({x["symbol"] for x in accepted}) if any(x["symbol"]==symbol and x["oi_underlying_quantity"] % x["lot_size"] != 0 for x in accepted)},
            "gross_delta_equivalent_quantity":sum(x["gross_delta_equivalent_quantity"] for x in accepted),
            "dividend_yield_diagnostics":{"futures_carry_expiries":futures_diagnostics["accepted_expiries"],
              "futures_rows_seen":futures_diagnostics["futures_rows_seen"],
              "options_using_futures_carry_proxy":carry_rows,"options_using_zero_fallback":fallback_rows,
              "futures_rejections":futures_diagnostics["rejected"]},
            "assumptions":{"oi_unit":"underlying_quantity (shares/index units; empirically reconciled)","oi_unit_validation_status":"empirically_reconciled_against_NSE_participant_oi_2026-12-24",
              "oi_unit_validation_note":"On 2026-12-24, UDiFF OpnIntrst divided by each contract lot size reconciled to the official same-date NSE participant-wise option OI totals for index calls, index puts, stock calls and stock puts; each category matched both long and short totals within 0.16 contracts. This is strong empirical confirmation that OpnIntrst is underlying share/index quantity. It is an empirical reconciliation, not a quoted unit definition from the UDiFF field catalogue; repeat periodically.",
              "lot_size_applied_to_exposure":False,
              "lot_size_used_only_for_contract_equivalent_display":True,
              "premium_priority":list(PRICE_FIELDS),"risk_free_rate":RISK_FREE_RATE,
              "dividend_yield":"same-expiry liquid NSE futures implied net-carry proxy where reliable; otherwise zero fallback",
              "dividend_yield_proxy_bounds":[DIVIDEND_YIELD_MIN,DIVIDEND_YIELD_MAX],
              "futures_minimum_days_to_expiry":FUTURES_MIN_DAYS,
              "futures_minimum_daily_volume":FUTURES_MIN_VOLUME,
              "futures_spot_match_tolerance_pct":0.5,
              "dividend_yield_methodology":"continuous net-carry proxy q = r - ln(F/S)/T; funding and futures basis effects may remain; not a declared cash dividend yield",
              "expiry_time_ist":"15:30",
              "expiry_authority":"Bhavcopy, independently cross-checked against same-date NCL Contract Delta",
              "ncl_delta_factor":"clearing-corporation futures-equivalent/composite delta factor; not dealer positioning or a substitute for Black-Scholes spot gamma",
              "positioning":"not inferred; OI has no long/short participant-side information"},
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
