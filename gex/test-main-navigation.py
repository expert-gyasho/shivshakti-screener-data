from pathlib import Path
import re

html = Path("index.html").read_text(encoding="utf-8")
nav_match = re.search(r'<nav class="tabs" id="tabs">(.*?)</nav>', html, re.S)
assert nav_match, "Main screener tab navigation is missing"
nav = nav_match.group(1)

expected = [
    'data-view="demand"', 'data-view="supply"', 'data-view="entry"',
    'data-view="trend"', 'data-view="score"', 'data-view="sector"',
    'data-view="ema"', 'data-view="candles"', 'data-view="commodity"',
    'data-view="index"', 'data-view="xfactorUp"', 'data-view="xfactorDown"',
    'data-view="performance"',
]
for tab in expected:
    assert tab in nav, f"Existing tab was removed or renamed: {tab}"

assert nav.count('href="./gex/index.html"') == 1, "Exactly one GEX tab link is required"
assert re.search(r'<a class="tab" href="./gex/index.html"[^>]*>GEX &amp; Delta Flip</a>', nav), "GEX tab label/link is incorrect"
assert ".tab{text-decoration:none;display:inline-block" in html, "GEX link should visually match button tabs"
assert "document.querySelectorAll('button.tab')" in html, "Button handler must not intercept the GEX anchor link"
assert Path("gex/index.html").is_file(), "GEX dashboard target does not exist"

# Regression checks for the separately scoped authentic-zone and F&O changes.
assert 'data-view="score">F&amp;O</button>' in nav, "Score tab must be labelled F&O"
assert "(view!=='score'||isTrackedFnO(s))" in html, "F&O tab must filter to tracked F&O symbols"
assert "const FNO_SYMBOLS=new Set(" in html, "Tracked F&O symbol universe is missing"
zone_source = Path("csv-import.js").read_text(encoding="utf-8")
assert "edgeDistance <= 0.50" in zone_source, "Authentic zone 0.50% threshold is missing"
assert "let state = !authentic ? 'Non-authentic zone'" in zone_source, "Non-authentic zones must not qualify as In zone"

assert re.search(r'<button class="tab" data-view="score">F&amp;O</button>', nav), "F&O tab label is incorrect"

print("PASS: GEX tab exists; all current screener tabs are preserved; F&O label, link target and click handling are valid.")
