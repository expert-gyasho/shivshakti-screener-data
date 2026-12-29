#!/usr/bin/env python3
"""Headless Chromium smoke test for the independent GEX dashboard."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "gex" / "data"
SUMMARY = json.loads((DATA / "latest-gex-summary.json").read_text(encoding="utf-8"))
STATUS = json.loads((DATA / "latest-source-status.json").read_text(encoding="utf-8"))
STATUS["processing_status"] = "computed"
STATUS["summary_generated_at_ist"] = "CI browser smoke test"


def main() -> None:
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", "8765", "--bind", "127.0.0.1"],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(50):
            try:
                with urlopen("http://127.0.0.1:8765/gex/index.html", timeout=1):
                    break
            except Exception:
                time.sleep(0.2)
        else:
            raise RuntimeError("Local HTTP server did not start")

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            page = browser.new_page()
            page_errors = []
            page.on("pageerror", lambda error: page_errors.append(str(error)))
            mode = {"blocked": False}

            def source_status(route):
                payload = dict(STATUS)
                if mode["blocked"]:
                    payload["processing_status"] = "blocked"
                route.fulfill(
                    status=200,
                    content_type="application/json",
                    body=json.dumps(payload),
                )

            page.route("**/gex/data/latest-source-status.json", source_status)
            backtest_fixture = {
                "status": "descriptive_level_touch_study",
                "sessions": [STATUS.get("trade_date", "2026-12-28")],
                "signal_outcome_transitions": 0,
                "missing_next_session_price_observations": 0,
                "symbol_summary_method": "One closest-to-spot flip level per symbol/session.",
                "symbol_summary": {
                    "long_calls_long_puts": {
                        "delta_flip": [{
                            "symbol": "NIFTY", "observations": 31,
                            "touch_rate_pct": 48.39,
                            "median_distance_from_signal_spot_pct": 1.25,
                            "next_close_above_level_pct": 55.0,
                            "next_close_below_level_pct": 45.0,
                            "sample_quality": "adequate"
                        }],
                        "gamma_flip": []
                    },
                    "long_calls_short_puts": {"delta_flip": [], "gamma_flip": []},
                    "short_calls_long_puts": {"delta_flip": [], "gamma_flip": []},
                    "short_calls_short_puts": {"delta_flip": [], "gamma_flip": []}
                }
            }
            page.route("**/gex/data/gex-backtest-summary.json", lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(backtest_fixture)
            ))
            zone_symbol = "NIFTY" if "NIFTY" in SUMMARY["underlyings"] else next(iter(SUMMARY["underlyings"]))
            zone_item = SUMMARY["underlyings"][zone_symbol]
            flips = zone_item["scenarios"]["long_calls_long_puts"]["delta_flip_levels"]
            if not flips:
                raise AssertionError("Browser fixture requires a valid Entry Line for the selected test underlying")
            entry = float(flips[0])
            zone_frames = {}
            for frame in ("75-minute", "125-minute", "275-minute", "1-day"):
                zone_frames[frame] = {
                    "status": "current", "bars": 40, "as_of": STATUS["trade_date"],
                    "supply": [{"low": entry * 1.02, "high": entry * 1.03, "freshness": "Fresh"}],
                    "demand": [{"low": entry * 0.97, "high": entry * 0.98, "freshness": "Tested once"}],
                }
            zones_fixture = {
                "status": "computed", "trade_date": STATUS["trade_date"],
                "underlyings": {zone_symbol: zone_frames},
            }
            page.route("**/gex/data/latest-equity-zones.json", lambda route: route.fulfill(
                status=200, content_type="application/json", body=json.dumps(zones_fixture)
            ))
            page.goto("http://127.0.0.1:8765/gex/index.html", wait_until="networkidle")
            page.locator("#notice.ok").wait_for(timeout=15000)

            expected = len(SUMMARY["underlyings"])
            actual = page.locator("#rows tr[data-symbol]").count()
            if actual != expected:
                raise AssertionError(f"Expected {expected} underlying rows, rendered {actual}")
            if page.locator("#underlying option").count() != expected:
                raise AssertionError("Underlying selector count does not match summary")
            if SUMMARY["trade_date"] not in page.locator("#notice").inner_text():
                raise AssertionError("Verified trade date is missing from the dashboard notice")
            if "futures-implied net carry" not in page.locator("#assumptions").inner_text().lower():
                raise AssertionError("Futures-implied carry proxy assumption is missing from the dashboard")
            if "OI unit empirically reconciled against official NSE participant-wise OI" not in page.locator("#quality").inner_text():
                raise AssertionError("Empirical OI reconciliation notice is missing from the quality panel")

            if page.locator("#backtestRows tr").count() != 1:
                raise AssertionError("Symbol-level backtest ranking did not render")
            if "48.39%" not in page.locator("#backtestRows").inner_text():
                raise AssertionError("Backtest touch rate is missing from the statistics table")
            page.locator("#backtestMetric").select_option("gamma_flip")
            if "No valid flip observations" not in page.locator("#backtestRows").inner_text():
                raise AssertionError("Backtest metric selector did not update the symbol table")
            page.locator("#backtestMetric").select_option("delta_flip")
            page.locator('tr[data-symbol="' + zone_symbol + '"]').click()
            if page.locator("#underlying").input_value() != zone_symbol:
                raise AssertionError("Clicking an underlying row did not select it")
            if page.locator("#zoneTargetRows tr").count() != 4:
                raise AssertionError("Four timeframe zone target rows did not render")
            if "No qualifying" in page.locator("#zoneTargetRows").inner_text():
                raise AssertionError("Demand target/stop levels were not selected from Equity Screener zones")
            page.locator("#scenario").select_option("short_calls_short_puts")
            if "No qualifying" in page.locator("#zoneTargetRows").inner_text():
                raise AssertionError("Supply target/stop levels were not selected from Equity Screener zones")
            if page.locator("#assumptions").inner_text().find("Supply (Sell)") < 0:
                raise AssertionError("Scenario selector did not update the assumptions panel")

            mode["blocked"] = True
            page.locator("#refresh").click()
            page.locator("#notice.bad").wait_for(timeout=10000)
            if not page.locator("#underlying").is_disabled():
                raise AssertionError("Controls must be disabled when the latest pipeline is blocked")
            if page.locator("#rows tr[data-symbol]").count() != 0:
                raise AssertionError("Stale underlying rows remained visible after a blocked refresh")
            if page_errors:
                raise AssertionError("Browser JavaScript errors: " + "; ".join(page_errors))

            browser.close()
        print(
            "Chromium dashboard smoke test passed: "
            f"{expected} underlyings rendered, row selection and scenario changes work, "
            "empirical OI reconciliation and symbol-level backtest statistics render, and blocked data clears stale output."
        )
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()
