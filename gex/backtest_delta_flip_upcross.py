#!/usr/bin/env python3
"""NIFTY Delta Flip upside-cross study.

Counts a bullish cross only when the signal-session underlying spot is at or
below the EOD Delta Flip level and the next NSE session closes above that
same, previously calculated level. One nearest-to-spot Delta Flip per
scenario/session is used; no intraday touch or option P&L is inferred.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from backtest_eod import run_backtest

IST = ZoneInfo("Asia/Kolkata")
SCENARIOS = (
    "long_calls_long_puts",
    "long_calls_short_puts",
    "short_calls_long_puts",
    "short_calls_short_puts",
)


def build_report(end_day: date, sessions: int) -> dict:
    base = run_backtest(end_day, sessions)
    grouped = defaultdict(list)
    for row in base["detailed_records"]:
        if row.get("record_type") == "daily_summary":
            continue
        if row.get("symbol") != "NIFTY" or row.get("metric") != "delta_flip":
            continue
        grouped[(row["scenario"], row["signal_date"])].append(row)

    report = {}
    for scenario in SCENARIOS:
        observations = []
        for (row_scenario, signal_date), rows in grouped.items():
            if row_scenario != scenario:
                continue
            # Keep one crossing per NIFTY session/scenario: the flip nearest spot.
            row = min(rows, key=lambda item: item["distance_from_signal_spot_pct"])
            below_at_signal = row["signal_spot"] <= row["level"]
            if not below_at_signal:
                continue
            crossed_up = bool(row["next_close_above_level"])
            observations.append({
                "signal_date": row["signal_date"],
                "close_tested_date": row["outcome_date"],
                "signal_spot": row["signal_spot"],
                "delta_flip_level": row["level"],
                "next_session_close_above_flip": crossed_up,
                "next_session_touched_flip": row["touched_next_session"],
                "distance_from_signal_spot_pct": row["distance_from_signal_spot_pct"],
            })
        observations.sort(key=lambda item: item["signal_date"])
        total_below = len(observations)
        crosses = sum(item["next_session_close_above_flip"] for item in observations)
        report[scenario] = {
            "below_level_opportunities": total_below,
            "upside_closes_above_delta_flip": crosses,
            "upside_cross_rate_pct": round(100 * crosses / total_below, 2) if total_below else None,
            "not_closed_above": total_below - crosses,
            "events": observations,
        }

    return {
        "status": "computed_delta_flip_upside_cross_study",
        "underlying": "NIFTY",
        "definition": "For each signal EOD, use that session's Delta Flip level. An upside cross is counted only if signal-session spot is at/below the level and the next NSE session closes strictly above that same level.",
        "selection": "One Delta Flip level nearest to signal spot per NIFTY session and positioning scenario.",
        "sessions": base["sessions"],
        "signal_outcome_transitions": base["signal_outcome_transitions"],
        "generated_at_ist": datetime.now(IST).isoformat(),
        "scenarios": report,
        "limitations": [
            "This is a level-cross frequency study, not an options P&L backtest.",
            "The four positioning scenarios are hypothetical sign assumptions; actual dealer positioning is not observable from NSE open interest.",
            "The final signal session has no next-session close until the next NSE trading session.",
        ],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--end-date", default=datetime.now(IST).date().isoformat())
    parser.add_argument("--sessions", type=int, default=60)
    parser.add_argument("--output", type=Path, default=Path(__file__).parent / "data" / "delta-flip-upcross-backtest.json")
    args = parser.parse_args()
    result = build_report(date.fromisoformat(args.end_date), args.sessions)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({
        "status": result["status"],
        "underlying": result["underlying"],
        "sessions": result["signal_outcome_transitions"],
        "scenarios": {
            key: {name: value for name, value in report.items() if name != "events"}
            for key, report in result["scenarios"].items()
        },
        "output": str(args.output),
    }, indent=2))


if __name__ == "__main__":
    main()
