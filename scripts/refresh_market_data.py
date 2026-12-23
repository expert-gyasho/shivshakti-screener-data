#!/usr/bin/env python3
"""Refresh Shivshakti Trader CSV data.

Prototype data source: Yahoo Finance chart data via yfinance (unofficial).
Default universe: NIFTY 500 constituents. This is not an exchange-licensed feed.
For production/commercial redistribution, replace the provider adapter with a
licensed broker/data-vendor API and comply with its terms.
"""
from __future__ import annotations

import io
import json
import math
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
CANDLES_PATH = ROOT / "candles.csv.gz"
LEGACY_CANDLES_PATH = ROOT / "candles.csv"
INTRADAY_PATH = DATA_DIR / "intraday_15m.csv"
DAILY_PATH = DATA_DIR / "daily_ohlcv.csv.gz"
SCREENER_PATH = ROOT / "screener.csv.gz"
LEGACY_DAILY_PATH = DATA_DIR / "daily_ohlcv.csv"
STATUS_PATH = ROOT / "status.json"
UNIVERSE_URL = os.getenv(
    "NIFTY500_CSV_URL",
    "https://archives.nseindia.com/content/indices/ind_nifty500list.csv",
)
CHUNK_SIZE = int(os.getenv("DOWNLOAD_CHUNK_SIZE", "40"))
DAILY_PERIOD = os.getenv("DAILY_PERIOD", "max")
INTRADAY_PERIOD = os.getenv("INTRADAY_PERIOD", "1mo")
FIVE_MINUTE_PERIOD = os.getenv("FIVE_MINUTE_PERIOD", "60d")
FIVE_MINUTE_INTERVAL = os.getenv("FIVE_MINUTE_INTERVAL", "5m")
USER_AGENT = "Mozilla/5.0 ShivshaktiTraderDataPipeline/1.0"
SECTOR_BY_SYMBOL: dict[str, str] = {}
WEB_HISTORY_YEARS = int(os.getenv("WEB_HISTORY_YEARS", "6"))


def get_symbols() -> list[str]:
    """Fetch the NIFTY 500 constituent list and convert symbols to Yahoo format."""
    response = requests.get(
        UNIVERSE_URL,
        headers={"User-Agent": USER_AGENT},
        timeout=30,
    )
    response.raise_for_status()
    frame = pd.read_csv(io.BytesIO(response.content))
    symbol_col = next((c for c in frame.columns if str(c).strip().lower() in {"symbol", "symbol "}), None)
    if not symbol_col:
        raise RuntimeError(f"Could not find Symbol column in universe CSV: {list(frame.columns)}")
    symbols = (
        frame[symbol_col].dropna().astype(str).str.strip().str.upper()
        .replace("", pd.NA).dropna().drop_duplicates().tolist()
    )
    if not symbols:
        raise RuntimeError("The market universe returned no symbols.")
    industry_col = next((c for c in frame.columns if str(c).strip().lower() in {"industry", "sector"}), None)
    if industry_col:
        SECTOR_BY_SYMBOL.clear()
        for _, row in frame[[symbol_col, industry_col]].dropna(subset=[symbol_col]).iterrows():
            symbol = str(row[symbol_col]).strip().upper()
            industry = str(row[industry_col]).strip()
            if symbol and industry and industry.lower() != "nan":
                SECTOR_BY_SYMBOL[symbol] = industry
    return [f"{symbol}.NS" for symbol in symbols] + ["^NSEI", "^NSEBANK", "^BSESN", "GC=F", "SI=F", "CL=F", "NG=F"]


def get_ticker_frame(download: pd.DataFrame, ticker: str) -> pd.DataFrame:
    """Handle yfinance's multi-index column order across versions."""
    if download is None or download.empty:
        return pd.DataFrame()
    if isinstance(download.columns, pd.MultiIndex):
        if ticker in download.columns.get_level_values(0):
            frame = download[ticker].copy()
        elif ticker in download.columns.get_level_values(-1):
            frame = download.xs(ticker, axis=1, level=-1).copy()
        else:
            return pd.DataFrame()
    else:
        frame = download.copy()
    frame.columns = [str(c).strip().lower().replace(" ", "_") for c in frame.columns]
    required = ["open", "high", "low", "close", "volume"]
    if not all(col in frame.columns for col in required):
        return pd.DataFrame()
    frame = frame[required].copy()
    # Yahoo can occasionally return malformed OHLC rows for a single ticker
    # (for example, high below close or non-finite values). Filter those rows
    # here rather than failing the entire market-wide refresh; the later
    # validation gate still rejects any malformed rows that slip through.
    for col in required:
        frame[col] = pd.to_numeric(frame[col], errors="coerce")
    ohlc = frame[["open", "high", "low", "close"]]
    finite_ohlc = ohlc.applymap(math.isfinite).all(axis=1)
    valid_ohlc = (
        finite_ohlc
        & (ohlc > 0).all(axis=1)
        & (frame["high"] >= ohlc.max(axis=1))
        & (frame["high"] > frame["low"])
        & (frame["low"] <= ohlc.min(axis=1))
        & (frame["volume"].fillna(0) >= 0)
        & frame["volume"].fillna(0).map(math.isfinite)
    )
    rejected = int((~valid_ohlc).sum())
    if rejected:
        print(f"{ticker}: skipped {rejected} invalid OHLCV row(s)", file=sys.stderr)
    frame = frame.loc[valid_ohlc].copy()
    if frame.empty:
        return pd.DataFrame()
    # Normalize every Yahoo timestamp to naive Asia/Kolkata time. Saved CSV
    # dates are local and timezone-naive; mixing them with Yahoo's timezone-
    # aware index breaks the next incremental merge on later scheduled runs.
    if getattr(frame.index, "tz", None) is not None:
        frame.index = frame.index.tz_convert("Asia/Kolkata").tz_localize(None)
    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
    frame = frame.dropna(subset=["open", "high", "low", "close"])
    return frame


def download_history(tickers: list[str], period: str, interval: str) -> dict[str, pd.DataFrame]:
    output: dict[str, pd.DataFrame] = {}
    for start in range(0, len(tickers), CHUNK_SIZE):
        chunk = tickers[start : start + CHUNK_SIZE]
        print(f"Downloading {interval} {start + 1}-{start + len(chunk)} of {len(tickers)}")
        try:
            raw = yf.download(
                tickers=chunk,
                period=period,
                interval=interval,
                group_by="ticker",
                auto_adjust=False,
                actions=False,
                threads=True,
                progress=False,
                timeout=25,
                prepost=False,
                repair=False,  # Avoid yfinance's optional scikit-learn repair dependency; validate OHLCV ourselves.
            )
        except Exception as exc:
            print(f"Chunk failed ({interval}): {exc}", file=sys.stderr)
            continue
        for ticker in chunk:
            frame = get_ticker_frame(raw, ticker)
            if not frame.empty:
                output[ticker] = frame
    return output


def rows_for_timeframe(symbol: str, frame: pd.DataFrame, timeframe: str) -> list[dict]:
    if frame.empty:
        return []
    out = frame.reset_index()
    date_col = out.columns[0]
    result = []
    for _, row in out.iterrows():
        stamp = pd.Timestamp(row[date_col])
        if stamp.tzinfo is not None:
            stamp = stamp.tz_convert("Asia/Kolkata").tz_localize(None)
        # Preserve intraday candle times; date-only values collapse all
        # 15-minute bars from the same session into a single deduplicated row.
        date_value = stamp.strftime("%Y-%m-%d %H:%M:%S") if timeframe in {"5-Minute", "15-Minute", "4-Hour", "75-Minute", "125-Minute", "275-Minute"} else stamp.strftime("%Y-%m-%d")
        result.append({
            "symbol": symbol,
            "sector": SECTOR_BY_SYMBOL.get(symbol, ""),
            "date": date_value,
            "timeframe": timeframe,
            "open": round(float(row["open"]), 4),
            "high": round(float(row["high"]), 4),
            "low": round(float(row["low"]), 4),
            "close": round(float(row["close"]), 4),
            "volume": int(row["volume"]) if pd.notna(row["volume"]) else 0,
        })
    return result


def resample_session_4h(frame: pd.DataFrame) -> pd.DataFrame:
    """Aggregate hourly bars into four-hour NSE-session candles without overnight gaps."""
    if frame.empty:
        return pd.DataFrame()
    local = frame.copy()
    if getattr(local.index, "tz", None) is not None:
        local.index = local.index.tz_convert("Asia/Kolkata").tz_localize(None)
    local = local.sort_index()
    minutes = local.index.hour * 60 + local.index.minute
    local = local.loc[(minutes >= 555) & (minutes < 930)].copy()
    if local.empty:
        return pd.DataFrame()
    local["_date"] = local.index.strftime("%Y-%m-%d")
    local["_bucket"] = ((local.index.hour * 60 + local.index.minute - 555) // 240).astype(int)
    rows = []
    for (day, bucket), group in local.groupby(["_date", "_bucket"], sort=True):
        stamp = pd.Timestamp(day) + pd.Timedelta(minutes=555 + int(bucket) * 240)
        rows.append({"date": stamp, "open": group["open"].iloc[0], "high": group["high"].max(),
                     "low": group["low"].min(), "close": group["close"].iloc[-1],
                     "volume": group["volume"].fillna(0).sum()})
    return pd.DataFrame(rows).set_index("date")


def resample_intraday_session(frame: pd.DataFrame, interval_minutes: int) -> pd.DataFrame:
    """Aggregate five-minute OHLCV bars into session-only minute bars."""
    if frame.empty:
        return pd.DataFrame()
    local = frame.copy()
    if getattr(local.index, "tz", None) is not None:
        local.index = local.index.tz_convert("Asia/Kolkata").tz_localize(None)
    local = local.sort_index()
    session_minutes = local.index.hour * 60 + local.index.minute
    local = local.loc[(session_minutes >= 555) & (session_minutes < 930)].copy()
    if local.empty:
        return pd.DataFrame()
    local["_date"] = local.index.strftime("%Y-%m-%d")
    local["_bucket"] = ((local.index.hour * 60 + local.index.minute - 555) // interval_minutes).astype(int)
    rows = []
    for (day, bucket), group in local.groupby(["_date", "_bucket"], sort=True):
        stamp = pd.Timestamp(day) + pd.Timedelta(minutes=555 + int(bucket) * interval_minutes)
        rows.append({"date": stamp, "open": group["open"].iloc[0], "high": group["high"].max(),
                     "low": group["low"].min(), "close": group["close"].iloc[-1],
                     "volume": group["volume"].fillna(0).sum()})
    return pd.DataFrame(rows).set_index("date")


def resample_ohlcv(frame: pd.DataFrame, rule: str) -> pd.DataFrame:
    return frame.resample(rule, label="right", closed="right").agg({
        "open": "first",
        "high": "max",
        "low": "min",
        "close": "last",
        "volume": "sum",
    }).dropna(subset=["open", "high", "low", "close"])


def main() -> int:
    started = datetime.now(timezone.utc)
    tickers = get_symbols()
    print(f"Universe contains {len(tickers)} symbols including NIFTY 500, indices and commodities")

    # Download the provider's maximum available daily history once, including
    # for existing installations that were previously bootstrapped with 5y.
    # Later scheduled runs fetch only recent bars and merge them into that full
    # history so lifetime backfill is not repeated every 15 minutes.
    existing_daily: dict[str, pd.DataFrame] = {}
    daily_source_path = DAILY_PATH if DAILY_PATH.exists() else LEGACY_DAILY_PATH
    if daily_source_path.exists() and daily_source_path.stat().st_size > 20:
        try:
            saved = pd.read_csv(daily_source_path)
            if {"symbol", "date", "open", "high", "low", "close", "volume"}.issubset(saved.columns):
                saved["date"] = pd.to_datetime(saved["date"], errors="coerce")
                saved = saved.dropna(subset=["date"])
                for symbol, group in saved.groupby("symbol"):
                    frame = group.set_index("date")[["open", "high", "low", "close", "volume"]].copy()
                    frame.index = pd.DatetimeIndex(frame.index).tz_localize(None)
                    frame = frame[~frame.index.duplicated(keep="last")].sort_index()
                    existing_daily[f"{symbol}.NS"] = frame
        except Exception as exc:
            print(f"Could not reuse stored daily history; will bootstrap full history: {exc}", file=sys.stderr)

    previous_status = {}
    if STATUS_PATH.exists():
        try:
            previous_status = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"Could not read prior data status; will re-check full history: {exc}", file=sys.stderr)
    stored_history_period = previous_status.get("daily_history_period", previous_status.get("daily_period"))
    needs_full_backfill = stored_history_period != DAILY_PERIOD
    daily_fetch_period = "5d" if existing_daily and not needs_full_backfill else DAILY_PERIOD
    daily_mode = "incremental merge" if daily_fetch_period == "5d" else "full-history backfill"
    print(f"Daily history mode: {daily_mode} (download period={daily_fetch_period})")
    downloaded_daily = download_history(tickers, daily_fetch_period, "1d")
    if daily_fetch_period == DAILY_PERIOD:
        full_coverage = len(downloaded_daily) / max(len(tickers), 1)
        min_full_coverage = float(os.getenv("MIN_FULL_HISTORY_COVERAGE", "0.90"))
        print(f"Full-history coverage: {len(downloaded_daily)}/{len(tickers)} ({full_coverage:.1%}); minimum required: {min_full_coverage:.1%}")
        if full_coverage < min_full_coverage:
            raise RuntimeError(
                f"Full-history backfill reached only {full_coverage:.1%} of symbols; "
                "existing published CSVs were not replaced."
            )
    daily = downloaded_daily
    # Newly added indices and commodity futures need a full initial daily history;
    # the normal market-wide refresh only downloads the latest five days.
    bootstrap_tickers = [ticker for ticker in tickers if len(existing_daily.get(ticker, pd.DataFrame())) < 30]
    if bootstrap_tickers and daily_fetch_period != DAILY_PERIOD:
        print(f"Bootstrapping daily history for {len(bootstrap_tickers)} new/short-history symbols")
        bootstrap_daily = download_history(bootstrap_tickers, DAILY_PERIOD, "1d")
        for ticker, history in bootstrap_daily.items():
            recent = daily.get(ticker, pd.DataFrame())
            if not recent.empty:
                history = pd.concat([history, recent])
                history = history[~history.index.duplicated(keep="last")].sort_index()
            daily[ticker] = history
    # Merge recent bars over stored history, retaining all earlier bars.
    for ticker, old_frame in existing_daily.items():
        new_frame = daily.get(ticker, pd.DataFrame())
        if new_frame.empty:
            daily[ticker] = old_frame
        else:
            combined = pd.concat([old_frame, new_frame])
            combined = combined[~combined.index.duplicated(keep="last")].sort_index()
            daily[ticker] = combined

    intraday = download_history(tickers, INTRADAY_PERIOD, "15m")
    equity_tickers = [ticker for ticker in tickers if ticker.endswith(".NS")]
    fine_intraday = download_history(equity_tickers, FIVE_MINUTE_PERIOD, FIVE_MINUTE_INTERVAL)
    existing_4h = []
    if CANDLES_PATH.exists() and CANDLES_PATH.stat().st_size > 20:
        try:
            prior = pd.read_csv(CANDLES_PATH, compression="gzip")
            prior = prior[prior["timeframe"].astype(str).str.lower().eq("4-hour")]
            existing_4h = prior.to_dict("records")
        except Exception as exc:
            print(f"Could not reuse stored 4-hour history: {exc}", file=sys.stderr)
    hourly_period = os.getenv("HOURLY_PERIOD", "5d" if existing_4h else "730d")
    hourly = download_history(equity_tickers, hourly_period, "1h")
    if not daily and not intraday and not fine_intraday and not hourly:
        raise RuntimeError("No market data downloaded. Existing CSVs were not replaced.")

    # Safety gate: never replace the scanner's existing CSV with a small,
    # rate-limited or otherwise incomplete daily universe.
    min_daily_coverage = float(os.getenv("MIN_DAILY_COVERAGE", "0.60"))
    daily_coverage = len(daily) / max(len(tickers), 1)
    print(f"Daily data coverage: {len(daily)}/{len(tickers)} ({daily_coverage:.1%}); minimum required: {min_daily_coverage:.1%}")
    if daily_coverage < min_daily_coverage:
        raise RuntimeError(
            f"Only {len(daily)} of {len(tickers)} symbols downloaded daily data "
            f"({daily_coverage:.1%}); below {min_daily_coverage:.1%} safety threshold. "
            "Existing scanner CSVs were not replaced."
        )

    daily_rows: list[dict] = []
    screener_rows: list[dict] = []
    scanner_rows: list[dict] = []
    intraday_rows: list[dict] = []
    four_hour_rows: list[dict] = []
    failed_symbols = []

    available_daily_ends = [frame.index.max() for frame in daily.values() if not frame.empty]
    if not available_daily_ends:
        raise RuntimeError("No daily candles are available for the screener feed.")
    latest_daily_date = max(available_daily_ends)
    screener_cutoff = latest_daily_date - pd.DateOffset(years=WEB_HISTORY_YEARS)
    screener_daily_cutoff = latest_daily_date - pd.Timedelta(days=120)
    print(f"Web screener feed keeps weekly/monthly+ candles since {screener_cutoff.date()} and daily candles since {screener_daily_cutoff.date()}")

    # The existing dashboard schema expects one row per symbol/candle/timeframe.
    # Daily history powers long-term zone analysis; longer timeframes are
    # aggregated from daily bars, so the same source data stays consistent.
    for ticker in tickers:
        if not ticker.endswith(".NS"):
            continue
        symbol = ticker.removesuffix(".NS")
        dframe = daily.get(ticker, pd.DataFrame())
        if not dframe.empty:
            daily_rows.extend(rows_for_timeframe(symbol, dframe, "Daily"))
            screener_history = dframe.loc[dframe.index >= screener_cutoff]
            screener_daily = dframe.loc[dframe.index >= screener_daily_cutoff]
            screener_rows.extend(rows_for_timeframe(symbol, screener_daily, "Daily"))
            scanner_rows.extend(rows_for_timeframe(symbol, dframe, "Daily"))
            periods = [
                ("Weekly", "W-FRI"),
                ("Monthly", "ME"),
                ("Quarterly", "QE-DEC"),
                ("Half-Yearly", "2QE-DEC"),
                ("Yearly", "YE-DEC"),
            ]
            for label, rule in periods:
                aggregated = resample_ohlcv(dframe, rule)
                scanner_rows.extend(rows_for_timeframe(symbol, aggregated, label))
                web_aggregated = resample_ohlcv(screener_history, rule)
                screener_rows.extend(rows_for_timeframe(symbol, web_aggregated, label))
        else:
            failed_symbols.append(symbol)

        hframe = hourly.get(ticker, pd.DataFrame())
        if not hframe.empty:
            four_hour_rows.extend(rows_for_timeframe(symbol, resample_session_4h(hframe), "4-Hour"))

        iframe = intraday.get(ticker, pd.DataFrame())
        if not iframe.empty:
            # Preserve recent 15-minute candles for the existing 7/7 performance view.
            local_index = iframe.index
            if getattr(local_index, "tz", None) is not None:
                local_index = local_index.tz_convert("Asia/Kolkata")
                iframe = iframe.copy()
                iframe.index = local_index
            lookback_start = iframe.index[-1] - pd.Timedelta(days=30)
            recent = iframe.loc[iframe.index >= lookback_start]
            recent_rows = rows_for_timeframe(symbol, recent, "15-Minute")
            intraday_rows.extend(recent_rows)
            scanner_rows.extend(recent_rows)

        fine_frame = fine_intraday.get(ticker, pd.DataFrame())
        if not fine_frame.empty:
            # Five-minute bars preserve exact 75/125/275-minute session boundaries.
            local_index = fine_frame.index
            if getattr(local_index, "tz", None) is not None:
                local_index = local_index.tz_convert("Asia/Kolkata")
                fine_frame = fine_frame.copy()
                fine_frame.index = local_index
            lookback_start = fine_frame.index[-1] - pd.Timedelta(days=60)
            recent_fine = fine_frame.loc[fine_frame.index >= lookback_start]
            for interval_minutes in (75, 125, 275):
                label = f"{interval_minutes}-Minute"
                interval_frame = resample_intraday_session(recent_fine, interval_minutes)
                interval_rows = rows_for_timeframe(symbol, interval_frame, label)
                scanner_rows.extend(interval_rows)
                screener_rows.extend(interval_rows)


    # Retain the one-time 4-hour backfill and merge recent hourly refreshes over it.
    merged_4h = {}
    for row in existing_4h + four_hour_rows:
        merged_4h[(row["symbol"], row["date"], row["timeframe"])] = row
    grouped_4h: dict[str, list[dict]] = {}
    for row in merged_4h.values():
        grouped_4h.setdefault(row["symbol"], []).append(row)
    for symbol_rows in grouped_4h.values():
        symbol_rows.sort(key=lambda row: row["date"])
        scanner_rows.extend(symbol_rows[-260:])

    def safe_write_csv(rows: list[dict], path: Path, columns: list[str]) -> None:
        if not rows:
            print(f"No new rows for {path.name}; keeping existing file if present.")
            if not path.exists():
                pd.DataFrame(columns=columns).to_csv(path, index=False)
            return
        temp = path.with_suffix(path.suffix + ".tmp")
        compression = "gzip" if path.suffix == ".gz" else None
        pd.DataFrame(rows, columns=columns).to_csv(temp, index=False, compression=compression)
        if temp.stat().st_size == 0:
            raise RuntimeError(f"Refusing to replace {path.name} with an empty file.")
        temp.replace(path)

    columns = ["symbol", "sector", "date", "timeframe", "open", "high", "low", "close", "volume"]

    # Validate generated scanner output before replacing the currently published
    # CSVs. This protects the dashboard from empty, duplicate or malformed bars.
    required_timeframes = {"Daily", "Weekly", "Monthly", "Quarterly", "Half-Yearly", "Yearly", "75-Minute", "125-Minute", "275-Minute"}
    present_timeframes = {row["timeframe"] for row in scanner_rows}
    missing_timeframes = sorted(required_timeframes - present_timeframes)
    if missing_timeframes:
        raise RuntimeError(f"Refusing to publish scanner CSV: missing timeframes {missing_timeframes}")

    seen_keys = set()
    timeframe_counts: dict[str, int] = {}
    for row in scanner_rows:
        symbol, date_value, timeframe = row["symbol"], row["date"], row["timeframe"]
        key = (symbol, date_value, timeframe)
        if key in seen_keys:
            raise RuntimeError(f"Refusing to publish duplicate candle key: {key}")
        seen_keys.add(key)
        o, h, low, c, volume = (float(row[k]) for k in ("open", "high", "low", "close", "volume"))
        if not all(math.isfinite(value) for value in (o, h, low, c, volume)):
            raise RuntimeError(f"Refusing to publish non-finite OHLCV row: {key}")
        if min(o, h, low, c) <= 0 or volume < 0 or h < max(o, low, c) or low > min(o, h, c):
            raise RuntimeError(f"Refusing to publish invalid OHLCV values: {key}")
        timeframe_counts[timeframe] = timeframe_counts.get(timeframe, 0) + 1

    if not screener_rows:
        raise RuntimeError("Refusing to publish an empty compact screener feed.")
    safe_write_csv(scanner_rows, CANDLES_PATH, columns)
    safe_write_csv(screener_rows, SCREENER_PATH, columns)
    safe_write_csv(daily_rows, DAILY_PATH, columns)
    safe_write_csv(intraday_rows, INTRADAY_PATH, columns)
    for legacy_path in (LEGACY_CANDLES_PATH, LEGACY_DAILY_PATH):
        if legacy_path.exists():
            legacy_path.unlink()

    finished = datetime.now(timezone.utc)
    status = {
        "project": "Shivshakti Trader",
        "provider": "Yahoo Finance via yfinance (unofficial; prototype only)",
        "universe": "NIFTY 500",
        "symbols_requested": len(tickers),
        "daily_symbols_received": len(daily),
        "intraday_symbols_received": len(intraday),
        "hourly_symbols_received": len(hourly),
        "hourly_fetch_period": hourly_period,
        "failed_daily_symbols": failed_symbols,
        "daily_period": DAILY_PERIOD,
        "daily_history_period": DAILY_PERIOD,
        "daily_fetch_period": daily_fetch_period,
        "intraday_period": INTRADAY_PERIOD,
        "five_minute_period": FIVE_MINUTE_PERIOD,
        "five_minute_interval": FIVE_MINUTE_INTERVAL,
        "five_minute_symbols_received": len(fine_intraday),
        "last_successful_run_utc": finished.isoformat(),
        "duration_seconds": round((finished - started).total_seconds(), 1),
        "timeframe_rows": timeframe_counts,
        "timeframes_validated": sorted(present_timeframes),
        "csv_rows": {
            CANDLES_PATH.name: len(scanner_rows),
            SCREENER_PATH.name: len(screener_rows),
            str(DAILY_PATH.relative_to(ROOT)): len(daily_rows),
            str(INTRADAY_PATH.relative_to(ROOT)): len(intraday_rows),
        },
        "warning": "Unofficial market data; verify accuracy and data-use permissions before trading or redistribution.",
    }
    STATUS_PATH.write_text(json.dumps(status, indent=2), encoding="utf-8")
    print(json.dumps(status, indent=2))
    if not scanner_rows:
        raise RuntimeError("Scanner CSV contains no rows.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
