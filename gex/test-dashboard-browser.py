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

            page.locator('tr[data-symbol="NIFTY"]').click()
            if page.locator("#underlying").input_value() != "NIFTY":
                raise AssertionError("Clicking an underlying row did not select it")
            page.locator("#scenario").select_option("short_calls_short_puts")
            if page.locator("#assumptions").inner_text().find("Short calls + short puts") < 0:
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
            "empirical OI reconciliation notice is visible, and blocked data clears stale output."
        )
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    main()
