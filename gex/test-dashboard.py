#!/usr/bin/env python3
"""Static dashboard smoke test: HTML structure and inline JavaScript syntax."""
from html.parser import HTMLParser
from pathlib import Path
import subprocess
import tempfile

PAGE = Path(__file__).with_name("index.html")
REQUIRED_IDS = {"underlying", "scenario", "refresh", "notice", "quality", "assumptions", "rows", "backtestMetric", "backtestScenario", "backtestRows", "backtestNotice", "zoneNotice", "zoneTargetRows"}

class DashboardParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.scripts = []
        self.in_script = False
        self.current_script = []
        self.header_cells = 0
        self.in_thead = False
        self.placeholders = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get("id"):
            self.ids.add(attrs["id"])
        if tag == "thead":
            self.in_thead = True
        elif tag == "th" and self.in_thead:
            self.header_cells += 1
        elif tag == "script":
            self.in_script = True
            self.current_script = []
        elif tag == "td" and attrs.get("colspan"):
            self.placeholders.append(int(attrs["colspan"]))

    def handle_endtag(self, tag):
        if tag == "thead":
            self.in_thead = False
        elif tag == "script" and self.in_script:
            self.scripts.append("".join(self.current_script))
            self.in_script = False

    def handle_data(self, data):
        if self.in_script:
            self.current_script.append(data)

def main():
    source = PAGE.read_text(encoding="utf-8")
    parser = DashboardParser()
    parser.feed(source)
    missing = REQUIRED_IDS - parser.ids
    if missing:
        raise SystemExit(f"Dashboard missing required element IDs: {sorted(missing)}")
    if parser.header_cells != 21:
        raise SystemExit(f"Expected 21 dashboard columns across all three tables, found {parser.header_cells}")
    if not parser.scripts or not any("async" in script or "fetch(" in script for script in parser.scripts):
        raise SystemExit("Dashboard data-loading JavaScript was not found")
    if "OI unit empirically reconciled against official NSE participant-wise OI" not in source:
        raise SystemExit("Dashboard must disclose the empirical NSE participant OI reconciliation")
    if "gex-backtest-summary.json" not in source or "symbol_summary" not in source:
        raise SystemExit("Dashboard must load the compact symbol-level backtest summary")
    if "futures-implied net carry" not in source:
        raise SystemExit("Dashboard must disclose the futures-implied carry proxy and zero fallback")
    if any(span not in {6, 7, 8} for span in parser.placeholders):
        raise SystemExit(f"Table placeholder colspan does not match its 6/7/8-column tables: {parser.placeholders}")
    with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8") as handle:
        handle.write("\n".join(parser.scripts))
        handle.flush()
        subprocess.run(["node", "--check", handle.name], check=True)
    print("Dashboard static smoke test passed: required IDs, 8/7/6-column tables, placeholders and inline JS syntax.")

if __name__ == "__main__":
    main()
