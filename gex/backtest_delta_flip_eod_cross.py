#!/usr/bin/env python3
"""Strict EOD close-cross validation for the NSE Delta Flip level.

Signal: previous session's EOD Delta Flip, calculated by backtest_eod.
Cross-up: signal-session cash close <= flip AND next-session cash close > flip.
Cross-down: signal-session cash close >= flip AND next-session cash close < flip.
Hold: after a cross-up, the following session also closes above the same level.
One closest-to-spot flip per symbol/session is used; indices are excluded.
This is descriptive validation, not an options P&L backtest.
"""
from __future__ import annotations
import json
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from backtest_eod import IST, cm_url, discover_sessions, fetch, run_backtest, zip_rows, number

def cash_closes(raw: bytes | None) -> dict[str, float]:
    if raw is None:
        return {}
    out = {}
    for row in zip_rows(raw, "cash bhavcopy"):
        if row.get("SctySrs", "").strip() != "EQ":
            continue
        symbol = row.get("TckrSymb", "").strip()
        try:
            close = number(row, "ClsPric")
            if close > 0:
                out[symbol] = close
        except Exception:
            continue
    return out

def run(end_day: date, sessions_wanted: int = 60) -> dict:
    base = run_backtest(end_day, sessions_wanted)
    sessions = [date.fromisoformat(x) for x in base["sessions"]]
    # Fetch exact cash EOD closes for each session. This is deliberately separate
    # from option-underlying spot so the crossing test uses actual cash-market closes.
    with ThreadPoolExecutor(max_workers=6) as pool:
        raw_cash = list(pool.map(lambda d: fetch(cm_url(d)), sessions))
    closes = {d: cash_closes(raw) for d, raw in zip(sessions, raw_cash)}

    chosen = {}
    for row in base["detailed_records"]:
        if row.get("record_type") == "daily_summary":
            continue
        if row.get("metric") != "delta_flip" or row.get("scenario") != "long_calls_long_puts":
            continue
        key = (row["signal_date"], row["symbol"])
        old = chosen.get(key)
        if old is None or row["distance_from_signal_spot_pct"] < old["distance_from_signal_spot_pct"]:
            chosen[key] = row

    observations = []
    for (signal_text, symbol), row in chosen.items():
        signal_day = date.fromisoformat(signal_text)
        outcome_day = date.fromisoformat(row["outcome_date"])
        i = sessions.index(signal_day)
        if i + 1 >= len(sessions):
            continue
        flip = float(row["level"])
        signal_close = closes.get(signal_day, {}).get(symbol)
        outcome_close = closes.get(outcome_day, {}).get(symbol)
        if signal_close is None or outcome_close is None:
            continue
        direction = (
            "cross_up" if signal_close <= flip and outcome_close > flip else
            "cross_down" if signal_close >= flip and outcome_close < flip else
            "above_no_new_cross" if signal_close > flip and outcome_close > flip else
            "below_no_new_cross" if signal_close < flip and outcome_close < flip else
            "at_level_no_direction"
        )
        following_close = None
        if i + 2 < len(sessions):
            following_close = closes.get(sessions[i + 2], {}).get(symbol)
        held = (following_close > flip) if direction == "cross_up" and following_close is not None else None
        observations.append({
            "symbol": symbol, "signal_date": signal_text,
            "outcome_date": outcome_day.isoformat(), "flip": round(flip, 4),
            "signal_close": round(signal_close, 4),
            "outcome_close": round(outcome_close, 4),
            "outcome_return_pct": round((outcome_close / signal_close - 1) * 100, 4),
            "direction": direction,
            "following_session_date": sessions[i+2].isoformat() if i+2 < len(sessions) else None,
            "following_close": round(following_close, 4) if following_close is not None else None,
            "cross_up_held_next_close": held,
            "post_outcome_return_pct": round((following_close / outcome_close - 1) * 100, 4) if following_close is not None else None,
        })

    counts = Counter(x["direction"] for x in observations)
    up = [x for x in observations if x["direction"] == "cross_up"]
    down = [x for x in observations if x["direction"] == "cross_down"]
    above = [x for x in observations if x["direction"] == "above_no_new_cross"]
    below = [x for x in observations if x["direction"] == "below_no_new_cross"]
    held = [x for x in up if x["cross_up_held_next_close"] is not None]
    held_yes = [x for x in held if x["cross_up_held_next_close"]]
    def forward_stats(rows):
        vals = [x["post_outcome_return_pct"] for x in rows if x["post_outcome_return_pct"] is not None]
        return {"sample": len(vals), "mean_post_outcome_return_pct": round(sum(vals)/len(vals), 4) if vals else None,
                "median_post_outcome_return_pct": round(__import__("statistics").median(vals), 4) if vals else None}
    above_forward = forward_stats(above)
    below_forward = forward_stats(below)
    return {
        "status": "eod_close_cross_validation",
        "generated_at_ist": __import__("datetime").datetime.now(IST).isoformat(),
        "source": "NSE UDiFF FO Bhavcopy + NSE UDiFF cash EQ Bhavcopy",
        "sessions": base["sessions"],
        "signal_outcome_transitions": base["signal_outcome_transitions"],
        "valid_symbol_day_observations": len(observations),
        "direction_counts": dict(counts),
        "cross_up": {
            "count": len(up),
            "crossing_move_mean_signal_to_cross_pct": round(sum(x["outcome_return_pct"] for x in up)/len(up), 4) if up else None,
            "crossing_move_median_signal_to_cross_pct": round(__import__("statistics").median([x["outcome_return_pct"] for x in up]), 4) if up else None,
            **forward_stats(up),
            "held_above_on_following_close": len(held_yes),
            "hold_sample": len(held),
            "hold_rate_pct": round(100*len(held_yes)/len(held), 2) if held else None,
        },
        "cross_down": {
            "count": len(down),
            "crossing_move_mean_signal_to_cross_pct": round(sum(x["outcome_return_pct"] for x in down)/len(down), 4) if down else None,
            "crossing_move_median_signal_to_cross_pct": round(__import__("statistics").median([x["outcome_return_pct"] for x in down]), 4) if down else None,
            **forward_stats(down),
        },
        "already_above_no_new_cross": len(above),
        "already_above_forward_returns": above_forward,
        "already_below_no_new_cross": len(below),
        "already_below_forward_returns": below_forward,
        "missing_cash_close_observations": len(chosen)-len(observations),
        "methodology": {
            "flip_definition": "One long_calls_long_puts Delta Flip level nearest to signal-day model spot per stock and signal date; mirrored short_calls_short_puts result is not double-counted.",
            "cross_definition": "Cross-up requires actual signal-session NSE cash close at or below the previous EOD flip and next-session NSE cash close strictly above it. Cross-down is the reverse.",
            "hold_definition": "For cross-up cases only, next following NSE session cash close must also remain strictly above the same flip level.",
            "scope": "Stock underlyings only; index symbols excluded because only cash EQ closes are included.",
            "caution": "Descriptive level validation only. It does not model entry price, options premium, stop-loss, target, costs or position sizing. A close crossing is not proof of predictive edge.",
        },
        "observations": observations,
    }

def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--end-date", default=__import__("datetime").datetime.now(IST).date().isoformat())
    parser.add_argument("--sessions", type=int, default=60)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "data" / "delta-flip-eod-cross-study.json")
    args = parser.parse_args()
    result = run(date.fromisoformat(args.end_date), args.sessions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    compact = {k:v for k,v in result.items() if k != "observations"}
    args.output.with_name("delta-flip-eod-cross-summary.json").write_text(json.dumps(compact, separators=(",", ":")), encoding="utf-8")
    print(json.dumps(compact, indent=2))

if __name__ == "__main__":
    main()
