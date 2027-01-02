#!/usr/bin/env python3
"""NSE EOD GEX flip-level touch study (7–60 sessions).

This is a descriptive level-validation study, not a strategy P&L backtest.
It uses historical UDiFF F&O OI/options data and next-session cash/index OHLC.
No NCL Contract Delta is needed because the GEX model does not use that field.
"""
from __future__ import annotations

import csv
import io
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request
import zipfile
from collections import defaultdict
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

from parse_nse_eod import (
    DIVIDEND_YIELD_FALLBACK,
    RISK_FREE_RATE,
    build_futures_implied_carry,
    implied_vol,
)
from calculate_exposure import calculate_symbol, SCENARIOS

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://nsearchives.nseindia.com"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
    "Accept": "*/*",
    "Referer": "https://www.nseindia.com/all-reports-derivatives",
}
INDEX_NAMES = {
    "NIFTY": {"Nifty 50", "NIFTY 50", "CNX Nifty", "S&P CNX Nifty"},
    "BANKNIFTY": {"Nifty Bank", "NIFTY BANK", "CNX Bank"},
    "FINNIFTY": {"Nifty Financial Services", "NIFTY FINANCIAL SERVICES"},
    "MIDCPNIFTY": {"Nifty Midcap Select", "NIFTY MIDCAP SELECT"},
    "NIFTYNXT50": {"Nifty Next 50", "NIFTY NEXT 50"},
}


def fetch(url: str, attempts: int = 2) -> bytes | None:
    last_error = None
    for attempt in range(attempts):
        request = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                body = response.read()
            if not body:
                raise RuntimeError("empty response")
            return body
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            last_error = exc
        except Exception as exc:
            last_error = exc
        if attempt + 1 < attempts:
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"Download failed after {attempts} attempts: {url}: {last_error}")


def fo_url(day: date) -> str:
    return f"{BASE}/content/fo/BhavCopy_NSE_FO_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def cm_url(day: date) -> str:
    return f"{BASE}/content/cm/BhavCopy_NSE_CM_0_0_0_{day:%Y%m%d}_F_0000.csv.zip"


def index_url(day: date) -> str:
    return f"https://archives.nseindia.com/content/indices/ind_close_all_{day:%d%m%Y}.csv"


def zip_rows(raw: bytes, label: str) -> list[dict[str, str]]:
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if len(names) != 1:
            raise ValueError(f"{label}: expected exactly one CSV, found {names}")
        text = archive.read(names[0]).decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError(f"{label}: missing CSV header")
    return list(reader)


def csv_rows(raw: bytes, label: str) -> list[dict[str, str]]:
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError(f"{label}: missing CSV header")
    return list(reader)


def discover_sessions(end_day: date, wanted: int = 7, lookback_days: int = 20):
    # A 30-session study spans substantially more than 30 calendar days.
    # Expand the search window automatically while retaining a hard upper bound.
    lookback_days = max(lookback_days, wanted * 2 + 10)
    if wanted < 2 or wanted > 60:
        raise ValueError("sessions must be between 2 and 60")
    # Probe candidate dates concurrently; sequential 404 checks made the 60-session
    # job spend most of its runtime waiting on non-trading calendar days.
    candidate_days = [end_day - timedelta(days=offset) for offset in range(lookback_days + 1)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        downloaded = list(pool.map(lambda day: (day, fetch(fo_url(day))), candidate_days))
    available = []
    for day, raw in downloaded:
        if raw is None:
            continue
        rows = zip_rows(raw, f"FO {day}")
        trade_dates = {row.get("TradDt", "")[:10] for row in rows}
        if trade_dates != {day.isoformat()}:
            raise ValueError(f"FO archive date mismatch for {day}: {trade_dates}")
        available.append((day, rows))
    available.sort(key=lambda item: item[0], reverse=True)
    selected = available[:wanted]
    if len(selected) < wanted:
        raise RuntimeError(f"Only found {len(selected)} NSE F&O sessions in {lookback_days} calendar days")
    raw_by_date = {day: rows for day, rows in selected}
    return sorted(raw_by_date), raw_by_date


def number(row: dict[str, str], key: str, default: float | None = None) -> float:
    raw = row.get(key, "")
    if raw is None or str(raw).strip() == "":
        if default is not None:
            return default
        raise ValueError(f"missing {key}")
    value = float(raw)
    if not math.isfinite(value):
        raise ValueError(f"non-finite {key}")
    return value


def normalize_day(rows: list[dict[str, str]], day: date):
    futures_carry, carry_diagnostics = build_futures_implied_carry(rows, day)
    accepted = []
    rejected = defaultdict(int)
    for row in rows:
        if row.get("OptnTp", "").strip() not in {"CE", "PE"}:
            continue
        try:
            symbol = row["TckrSymb"].strip()
            instrument = row.get("FinInstrmTp", "").strip()
            if instrument not in {"IDO", "STO"}:
                raise ValueError("unexpected_option_instrument_type")
            expiry = date.fromisoformat(row["XpryDt"][:10])
            years = ((datetime.combine(expiry, dt_time(15, 30), IST)
                      - datetime.combine(day, dt_time(15, 30), IST)).total_seconds()
                     / (365.0 * 24 * 3600))
            if years <= 0:
                raise ValueError("expired_or_same_day_at_close")
            oi = int(number(row, "OpnIntrst"))
            if oi <= 0:
                raise ValueError("zero_open_interest")
            lot = int(number(row, "NewBrdLotQty"))
            if lot <= 0:
                raise ValueError("invalid_lot_size")
            spot = number(row, "UndrlygPric")
            strike = number(row, "StrkPric")
            premium = number(row, "SttlmPric", 0.0)
            price_source = "settlement"
            if premium <= 0:
                premium = number(row, "ClsPric", 0.0)
                price_source = "close"
            if min(spot, strike, premium) <= 0:
                raise ValueError("invalid_spot_strike_or_premium")
            carry = futures_carry.get((symbol, expiry))
            if carry and abs(carry["spot"] - spot) / spot * 100.0 <= 0.5:
                q = carry["dividend_yield"]
                q_source = "same_expiry_futures_net_carry_proxy"
            else:
                q = DIVIDEND_YIELD_FALLBACK
                q_source = "zero_fallback"
            iv = implied_vol(premium, spot, strike, years, RISK_FREE_RATE, row["OptnTp"], q)
            accepted.append({
                "symbol": symbol, "expiry": expiry.isoformat(), "strike": strike,
                "option_type": row["OptnTp"].strip(), "underlying_quantity": oi,
                "lot_size": lot, "spot": spot, "option_price": premium,
                "option_price_source": price_source, "implied_volatility": iv,
                "time_years": years, "dividend_yield_assumption": q,
                "dividend_yield_source": q_source,
                "gross_delta_equivalent_quantity": 0.0,
            })
        except Exception as exc:
            rejected[str(exc)] += 1
    return accepted, {
        "futures_carry_expiries": carry_diagnostics["accepted_expiries"],
        "options_using_futures_carry_proxy": sum(1 for row in accepted if row["dividend_yield_source"] == "same_expiry_futures_net_carry_proxy"),
        "options_using_zero_fallback": sum(1 for row in accepted if row["dividend_yield_source"] == "zero_fallback"),
        "rejected_options": sum(rejected.values()),
        "rejection_reasons": dict(rejected),
    }


def cash_ohlc(raw: bytes | None, day: date):
    if raw is None:
        return {}
    rows = zip_rows(raw, f"CM {day}")
    result = {}
    for row in rows:
        if row.get("SctySrs", "").strip() != "EQ":
            continue
        symbol = row.get("TckrSymb", "").strip()
        try:
            ohlc = {key: number(row, field) for key, field in (
                ("open", "OpnPric"), ("high", "HghPric"),
                ("low", "LwPric"), ("close", "ClsPric")
            )}
            if min(ohlc.values()) > 0:
                result[symbol] = ohlc
        except Exception:
            continue
    return result


def index_ohlc(raw: bytes | None):
    if raw is None:
        return {}
    rows = csv_rows(raw, "Index OHLC")
    result = {}
    for row in rows:
        name = row.get("Index Name", "").strip()
        date_text = row.get("Index Date", "").strip()
        if not name or date_text == "":
            continue
        try:
            values = {}
            for out_key, choices in (
                ("open", ("Open", "Open Index Value")),
                ("high", ("High", "High Index Value")),
                ("low", ("Low", "Low Index Value")),
                ("close", ("Closing", "Closing Index Value")),
            ):
                field = next((field for field in choices if field in row), None)
                if field is None:
                    raise ValueError("missing index OHLC field")
                values[out_key] = number(row, field)
            if min(values.values()) > 0:
                result[name] = values
        except Exception:
            continue
    return result


def next_day_ohlc(symbol: str, cash: dict, indices: dict):
    if symbol in cash:
        return cash[symbol], "NSE cash UDiFF"
    for name in INDEX_NAMES.get(symbol, set()):
        if name in indices:
            return indices[name], "NSE index OHLC"
    return None, None


def evaluate_level(level: float, spot: float, ohlc: dict):
    low, high, close = ohlc["low"], ohlc["high"], ohlc["close"]
    return {
        "level": round(level, 4),
        "distance_from_signal_spot_pct": round(abs(level - spot) / spot * 100.0, 4),
        "touched_next_session": bool(low <= level <= high),
        "next_close_above_level": bool(close > level),
        "next_close_below_level": bool(close < level),
        "next_session_close_return_from_signal_spot_pct": round((close / spot - 1.0) * 100.0, 4),
    }




def evaluate_forward_path(signal_close: float, future_ohlc: list[dict], direction: int):
    """Measure 1-3 session cash-price excursion after a confirmed flip crossing."""
    if signal_close <= 0 or direction not in (-1, 1) or not future_ohlc:
        raise ValueError("invalid forward path inputs")
    highest = max(row["high"] for row in future_ohlc)
    lowest = min(row["low"] for row in future_ohlc)
    final_close = future_ohlc[-1]["close"]
    if direction == 1:
        mfe = (highest / signal_close - 1.0) * 100.0
        mae = (lowest / signal_close - 1.0) * 100.0
    else:
        mfe = (signal_close / lowest - 1.0) * 100.0
        mae = (signal_close / highest - 1.0) * 100.0
    close_return = (final_close / signal_close - 1.0) * 100.0
    return {
        "sessions": len(future_ohlc),
        "max_favorable_excursion_pct": round(mfe, 4),
        "max_adverse_excursion_pct": round(mae, 4),
        "close_return_pct": round(close_return, 4),
        "direction_adjusted_close_return_pct": round(close_return * direction, 4),
    }


def build_cross_signal_study(sessions, day_models, cm_ohlc):
    """Use GEX flip levels only; all signal and forward prices are NSE cash EQ closes/OHLC."""
    records = []
    missing_cash_pairs = 0
    for index in range(1, len(sessions) - 1):
        previous_day, signal_day = sessions[index - 1], sessions[index]
        previous_cash = cm_ohlc.get(previous_day, {})
        signal_cash = cm_ohlc.get(signal_day, {})
        models, _ = day_models[signal_day]
        for symbol, model in models.items():
            prior = previous_cash.get(symbol)
            current = signal_cash.get(symbol)
            if not prior or not current:
                missing_cash_pairs += 1
                continue
            prior_close = prior["close"]
            signal_close = current["close"]
            if min(prior_close, signal_close) <= 0:
                continue
            for scenario, result in model["scenarios"].items():
                levels = result.get("delta_flip_levels", [])
                if not levels:
                    continue
                # Use the same day's flip level to test a price-only cross, avoiding
                # a false cross caused solely by the flip level moving between days.
                level = min(levels, key=lambda value: abs(value - signal_close))
                direction = 1 if prior_close <= level < signal_close else (
                    -1 if prior_close >= level > signal_close else 0
                )
                if not direction:
                    continue
                record = {
                    "symbol": symbol,
                    "scenario": scenario,
                    "signal_date": signal_day.isoformat(),
                    "previous_date": previous_day.isoformat(),
                    "previous_cash_close": round(prior_close, 4),
                    "signal_cash_close": round(signal_close, 4),
                    "delta_flip_level": round(level, 4),
                    "distance_from_signal_cash_close_pct": round(abs(signal_close - level) / signal_close * 100.0, 4),
                    "direction": "cross_up" if direction == 1 else "cross_down",
                    "price_source": "NSE cash EQ Bhavcopy",
                }
                for horizon in (1, 2, 3):
                    future = []
                    for future_day in sessions[index + 1:index + horizon + 1]:
                        row = cm_ohlc.get(future_day, {}).get(symbol)
                        if not row:
                            break
                        future.append(row)
                    if len(future) != horizon:
                        break
                    record[f"forward_{horizon}d"] = evaluate_forward_path(
                        signal_close, future, direction
                    )
                records.append(record)

    summary = {}
    for scenario in SCENARIOS:
        summary[scenario] = {}
        for direction_name in ("cross_up", "cross_down"):
            selected = [row for row in records
                        if row["scenario"] == scenario and row["direction"] == direction_name]
            horizons = {}
            for horizon in (1, 2, 3):
                values = [row[f"forward_{horizon}d"] for row in selected
                          if f"forward_{horizon}d" in row]
                if not values:
                    horizons[f"{horizon}d"] = {"signals": 0}
                    continue
                close_returns = [row["direction_adjusted_close_return_pct"] for row in values]
                mfe_values = [row["max_favorable_excursion_pct"] for row in values]
                mae_values = [row["max_adverse_excursion_pct"] for row in values]
                horizons[f"{horizon}d"] = {
                    "signals": len(values),
                    "positive_directional_close_pct": round(
                        100.0 * sum(value > 0 for value in close_returns) / len(values), 2
                    ),
                    "median_directional_close_return_pct": round(median(close_returns), 4),
                    "median_max_favorable_excursion_pct": round(median(mfe_values), 4),
                    "median_max_adverse_excursion_pct": round(median(mae_values), 4),
                }
            summary[scenario][direction_name] = horizons
    return {
        "definition": "A cross-up is prior NSE cash EQ close <= the current EOD Delta Flip level < current NSE cash EQ close; cross-down is the inverse.",
        "price_policy": "GEX is used only to supply Delta Flip levels. Signal and all forward prices use NSE cash EQ Bhavcopy; GEX underlying/EOD prices are excluded.",
        "signal_count": len(records),
        "missing_cash_price_pairs": missing_cash_pairs,
        "summary": summary,
        "records": records,
    }


def run_backtest(end_day: date, sessions_wanted: int = 7):
    sessions, fo_rows = discover_sessions(end_day, sessions_wanted)
    cm_ohlc = {}
    index_ohlc_by_day = {}
    def load_outcome_sources(day):
        return day, fetch(cm_url(day)), fetch(index_url(day))
    # Cash and index files are independent; bounded concurrency cuts wall time
    # while keeping requests to NSE archives below an aggressive fan-out.
    with ThreadPoolExecutor(max_workers=6) as pool:
        for day, cm_raw, idx_raw in pool.map(load_outcome_sources, sessions):
            cm_ohlc[day] = cash_ohlc(cm_raw, day)
            index_ohlc_by_day[day] = index_ohlc(idx_raw)

    day_models = {}
    daily_quality = {}
    for day in sessions:
        normalized, quality = normalize_day(fo_rows[day], day)
        grouped = defaultdict(list)
        for row in normalized:
            grouped[row["symbol"]].append(row)
        models = {}
        for symbol, options in grouped.items():
            try:
                model = calculate_symbol(options, RISK_FREE_RATE)
                if model["status"] == "computed":
                    models[symbol] = model
            except Exception:
                continue
        if len(models) < 20 or len(normalized) < 1000:
            raise RuntimeError(
                f"Insufficient quality on {day}: {len(models)} computed underlyings, "
                f"{len(normalized)} accepted option rows"
            )
        day_models[day] = (models, {row["symbol"]: median(
            [x["spot"] for x in grouped[row["symbol"]]]
        ) for row in normalized})
        daily_quality[day.isoformat()] = {
            **quality, "accepted_option_rows": len(normalized),
            "computed_underlyings": len(models),
            "source_rows": len(fo_rows[day]),
        }

    records = []
    aggregate = {
        scenario: {
            metric: {"levels": 0, "touched": 0, "distances": [], "close_above": 0, "close_below": 0}
            for metric in ("delta_flip", "gamma_flip")
        } for scenario in SCENARIOS
    }
    evaluated_transitions = 0
    missing_next_price = 0
    for index in range(len(sessions) - 1):
        signal_day, outcome_day = sessions[index], sessions[index + 1]
        models, spots = day_models[signal_day]
        cash = cm_ohlc[outcome_day]
        indices = index_ohlc_by_day[outcome_day]
        daily_record = {
            "signal_date": signal_day.isoformat(),
            "outcome_date": outcome_day.isoformat(),
            "underlyings_with_models": len(models),
            "underlyings_with_next_day_prices": 0,
            "scenarios": {},
        }
        scenario_levels = {
            scenario: {
                metric: [] for metric in ("delta_flip", "gamma_flip")
            } for scenario in SCENARIOS
        }
        matched_symbols = set()
        for symbol, model in models.items():
            ohlc, price_source = next_day_ohlc(symbol, cash, indices)
            if not ohlc:
                missing_next_price += 1
                continue
            spot = spots[symbol]
            matched_symbols.add(symbol)
            for scenario, result in model["scenarios"].items():
                for metric, key in (("delta_flip", "delta_flip_levels"),
                                    ("gamma_flip", "gamma_flip_levels")):
                    for level in result[key]:
                        outcome = evaluate_level(level, spot, ohlc)
                        item = {"symbol": symbol, "scenario": scenario,
                                "metric": metric, "signal_spot": round(spot, 4),
                                "next_day_ohlc_source": price_source, **outcome}
                        records.append({
                            "signal_date": signal_day.isoformat(),
                            "outcome_date": outcome_day.isoformat(), **item,
                        })
                        bucket = aggregate[scenario][metric]
                        bucket["levels"] += 1
                        bucket["touched"] += int(outcome["touched_next_session"])
                        bucket["distances"].append(outcome["distance_from_signal_spot_pct"])
                        bucket["close_above"] += int(outcome["next_close_above_level"])
                        bucket["close_below"] += int(outcome["next_close_below_level"])
                        scenario_levels[scenario][metric].append(outcome)
        for scenario in SCENARIOS:
            daily_record["scenarios"][scenario] = {}
            for metric in ("delta_flip", "gamma_flip"):
                outcomes = scenario_levels[scenario][metric]
                count = len(outcomes)
                daily_record["scenarios"][scenario][metric] = {
                    "levels": count,
                    "touched": sum(x["touched_next_session"] for x in outcomes),
                    "touch_rate_pct": round(100 * sum(x["touched_next_session"] for x in outcomes) / count, 2) if count else None,
                }
        daily_record["underlyings_with_next_day_prices"] = len(matched_symbols)
        records.append({"record_type": "daily_summary", **daily_record})
        evaluated_transitions += 1

    summary = {}
    for scenario, metrics in aggregate.items():
        summary[scenario] = {}
        for metric, bucket in metrics.items():
            n = bucket["levels"]
            summary[scenario][metric] = {
                "levels_evaluated": n,
                "levels_touched_next_session": bucket["touched"],
                "touch_rate_pct": round(100 * bucket["touched"] / n, 2) if n else None,
                "median_distance_from_signal_spot_pct": round(median(bucket["distances"]), 4) if n else None,
                "next_close_above_level_pct": round(100 * bucket["close_above"] / n, 2) if n else None,
                "next_close_below_level_pct": round(100 * bucket["close_below"] / n, 2) if n else None,
            }
    # Symbol ranking uses one observation per signal-date/symbol/scenario/metric.
    # If a curve has multiple zero crossings, retain the crossing nearest spot.
    chosen = {}
    for row in records:
        if row.get("record_type") == "daily_summary":
            continue
        key = (row["scenario"], row["metric"], row["signal_date"], row["symbol"])
        previous = chosen.get(key)
        if previous is None or row["distance_from_signal_spot_pct"] < previous["distance_from_signal_spot_pct"]:
            chosen[key] = row

    symbol_buckets = defaultdict(lambda: {
        "observations": 0, "touched": 0, "distances": [],
        "close_above": 0, "close_below": 0,
    })
    for (scenario, metric, signal_date, symbol), row in chosen.items():
        bucket = symbol_buckets[(scenario, metric, symbol)]
        bucket["observations"] += 1
        bucket["touched"] += int(row["touched_next_session"])
        bucket["distances"].append(row["distance_from_signal_spot_pct"])
        bucket["close_above"] += int(row["next_close_above_level"])
        bucket["close_below"] += int(row["next_close_below_level"])

    symbol_summary = {scenario: {metric: [] for metric in ("delta_flip", "gamma_flip")}
                      for scenario in SCENARIOS}
    for (scenario, metric, symbol), bucket in symbol_buckets.items():
        n = bucket["observations"]
        symbol_summary[scenario][metric].append({
            "symbol": symbol,
            "observations": n,
            "levels_touched_next_session": bucket["touched"],
            "touch_rate_pct": round(100 * bucket["touched"] / n, 2) if n else None,
            "median_distance_from_signal_spot_pct": round(median(bucket["distances"]), 4) if n else None,
            "next_close_above_level_pct": round(100 * bucket["close_above"] / n, 2) if n else None,
            "next_close_below_level_pct": round(100 * bucket["close_below"] / n, 2) if n else None,
            "sample_quality": "adequate" if n >= 30 else "low_sample",
        })
    for scenario in symbol_summary:
        for metric in symbol_summary[scenario]:
            symbol_summary[scenario][metric].sort(
                key=lambda x: (x["observations"] >= 30, x["touch_rate_pct"] if x["touch_rate_pct"] is not None else -1, x["observations"]),
                reverse=True,
            )

    return {
        "status": "descriptive_level_touch_study",
        "generated_at_ist": datetime.now(IST).isoformat(),
        "source": "NSE UDiFF FO Bhavcopy, NSE UDiFF cash-market Bhavcopy and NSE daily index OHLC",
        "sessions": [day.isoformat() for day in sessions],
        "signal_outcome_transitions": evaluated_transitions,
        "daily_source_quality": daily_quality,
        "aggregate_by_scenario": summary,
        "symbol_summary": symbol_summary,
        "cross_signal_study": build_cross_signal_study(sessions, day_models, cm_ohlc),
        "symbol_summary_method": "One closest-to-spot flip level per signal-date/symbol/scenario/metric; multiple crossings on the same curve are not counted as separate symbol-day observations. Rankings are descriptive and sample counts are shown.",
        "missing_next_session_price_observations": missing_next_price,
        "detailed_records": records,
        "methodology": {
            "test": "Each EOD Delta/Gamma Flip level is checked against the next NSE trading session's high-low range; close position is also recorded.",
            "positioning": "All four call/put long-short sign combinations are evaluated separately; actual dealer positioning is unknown.",
            "not_a_profit_backtest": "No entry/exit rule, option contract selection, premium P&L, slippage, brokerage, taxes or position sizing is modelled.",
            "coverage": f"{len(sessions)} most recent NSE F&O sessions; the latest session has no forward outcome until the next trading day.",
            "oi_unit": "UDiFF OpnIntrst treated as underlying quantity, empirically reconciled to NSE participant OI on 2026-12-24; earlier dates are not independently reconciled in this run.",
            "dividend_yield": "Same-expiry liquid futures implied net-carry proxy where quality gates pass, otherwise zero fallback.",
            "price_matching": "Stock outcomes use same-date NSE cash EQ OHLC; supported index outcomes use NSE daily index OHLC.",
            "limitations": "Flip levels are scenario estimates and may be absent when no zero-crossing exists inside the 80%-120% spot grid. Short sample is exploratory, not evidence of predictive edge.",
        },
    }


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--end-date", default=datetime.now(IST).date().isoformat())
    parser.add_argument("--sessions", type=int, default=7)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "data" / "gex-backtest-latest.json")
    args = parser.parse_args()
    result = run_backtest(date.fromisoformat(args.end_date), args.sessions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    compact_path = args.output.with_name("gex-backtest-summary.json")
    compact = {
        "status": result["status"],
        "generated_at_ist": result["generated_at_ist"],
        "sessions": result["sessions"],
        "signal_outcome_transitions": result["signal_outcome_transitions"],
        "aggregate_by_scenario": result["aggregate_by_scenario"],
        "symbol_summary": result["symbol_summary"],
        "cross_signal_study": {
            "definition": result["cross_signal_study"]["definition"],
            "price_policy": result["cross_signal_study"]["price_policy"],
            "signal_count": result["cross_signal_study"]["signal_count"],
            "missing_cash_price_pairs": result["cross_signal_study"]["missing_cash_price_pairs"],
            "summary": result["cross_signal_study"]["summary"],
        },
        "symbol_summary_method": result["symbol_summary_method"],
        "missing_next_session_price_observations": result["missing_next_session_price_observations"],
        "methodology": result["methodology"],
    }
    compact_path.write_text(json.dumps(compact, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "status": result["status"], "sessions": result["sessions"],
        "transitions": result["signal_outcome_transitions"],
        "aggregate_by_scenario": result["aggregate_by_scenario"],
        "detailed_records": len(result["detailed_records"]),
        "output_bytes": args.output.stat().st_size,
        "compact_summary": str(compact_path),
        "compact_summary_bytes": compact_path.stat().st_size,
    }, indent=2))


if __name__ == "__main__":
    main()
