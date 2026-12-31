"""Publish closed USD/oz gold and silver futures candles from Yahoo's public chart feed.
Prototype data. Availability and delayed quotes depend on the upstream provider.
"""
import json
import math
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "metals.json"
UTC = timezone.utc
ASSETS = {"XAUUSD": ("Gold", "GC=F"), "XAGUSD": ("Silver", "SI=F")}


def fetch_chart(ticker, period, interval):
    query = urlencode({"range": period, "interval": interval, "includePrePost": "false"})
    error = None
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            url = f"https://{host}/v8/finance/chart/{quote(ticker, safe='')}?{query}"
            request = Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
            with urlopen(request, timeout=25) as response:
                chart = json.load(response)["chart"]
            result = chart["result"][0]
            values = result["indicators"]["quote"][0]
            rows = []
            for i, stamp in enumerate(result.get("timestamp", [])):
                o, h, l, c = (values[key][i] for key in ("open", "high", "low", "close"))
                v = values.get("volume", [])[i] if i < len(values.get("volume", [])) else 0
                if not all(isinstance(x, (float, int)) and math.isfinite(x) and x > 0 for x in (o, h, l, c)):
                    continue
                if h < max(o, l, c) or l > min(o, h, c):
                    continue
                rows.append([int(stamp) * 1000, o, h, l, c, max(0, v or 0)])
            if not rows:
                raise ValueError("No valid candles")
            return sorted(rows)
        except Exception as exc:
            error = exc
    raise RuntimeError(f"{ticker} {interval}: {error}")


def bucket(stamp, frame):
    dt = datetime.fromtimestamp(stamp / 1000, UTC)
    day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if frame.endswith("m") or frame.endswith("h"):
        minutes = int(frame[:-1]) * (60 if frame.endswith("h") else 1)
        start = int(stamp // (minutes * 60000)) * minutes * 60000
        return start, start + minutes * 60000
    if frame == "1d":
        start, end = day, day + timedelta(days=1)
    elif frame == "1w":
        start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=7)
    else:
        months = {"1M": 1, "Quarterly": 3, "Half-Yearly": 6, "Yearly": 12}[frame]
        month0 = ((dt.month - 1) // months) * months
        start = datetime(dt.year, month0 + 1, 1, tzinfo=UTC)
        end_month = month0 + months
        end = datetime(dt.year + end_month // 12, end_month % 12 + 1, 1, tzinfo=UTC)
    return int(start.timestamp() * 1000), int(end.timestamp() * 1000)


def aggregate(rows, frame, now):
    groups = {}
    for stamp, o, h, l, c, v in rows:
        start, end = bucket(stamp, frame)
        if end > now:
            continue
        if start not in groups:
            groups[start] = [start, o, h, l, c, v]
        else:
            bar = groups[start]
            bar[2], bar[3], bar[4], bar[5] = max(bar[2], h), min(bar[3], l), c, bar[5] + v
    return [groups[key] for key in sorted(groups)][-3000:]


def main():
    now = int(time.time() * 1000)
    prior = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    result = {"source": "Yahoo Finance · continuous futures (USD per troy ounce)", "updatedAt": datetime.now(UTC).isoformat(), "assets": {}}
    for symbol, (name, ticker) in ASSETS.items():
        old = prior.get("assets", {}).get(symbol, {})
        frames = dict(old.get("frames", {}))
        received = 0
        for period, interval, targets in (
            ("1mo", "15m", ("15m", "30m")),
            ("1mo", "1h", ("1h", "2h", "4h")),
            ("10y", "1d", ("1d", "1w")),
            ("max", "1mo", ("1M", "Quarterly", "Half-Yearly", "Yearly")),
        ):
            try:
                rows = fetch_chart(ticker, period, interval)
                for frame in targets:
                    bars = aggregate(rows, frame, now)
                    if bars:
                        frames[frame] = bars
                received += 1
            except Exception as exc:
                print(f"Keeping previous {symbol} {interval} data: {exc}")
                if interval == "1d" and not frames.get("1d"):
                    raise
        if not frames.get("1d") or not received:
            raise RuntimeError(f"No usable data for {symbol}")
        result["assets"][symbol] = {"name": name, "ticker": ticker, "frames": frames}
    temp = OUT.with_suffix(".json.tmp")
    temp.write_text(json.dumps(result, separators=(",", ":"), allow_nan=False), encoding="utf-8")
    temp.replace(OUT)
    print("Published Gold and Silver candle snapshots.")


if __name__ == "__main__":
    main()

