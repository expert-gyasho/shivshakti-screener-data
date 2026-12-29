#!/usr/bin/env python3
"""Build compact, explicitly scenario-based EOD DEX/GEX flip summaries."""
from __future__ import annotations
import argparse, json, math
from collections import defaultdict
from pathlib import Path
from statistics import median

SCENARIOS = {
    "long_calls_long_puts": {"CE": 1, "PE": 1},
    "long_calls_short_puts": {"CE": 1, "PE": -1},
    "short_calls_long_puts": {"CE": -1, "PE": 1},
    "short_calls_short_puts": {"CE": -1, "PE": -1},
}

def cdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))

def greeks(spot, strike, rate, volatility, years, kind, dividend_yield=0.0):
    if min(spot, strike, volatility, years) <= 0:
        raise ValueError("spot, strike, volatility and time must be positive")
    root = math.sqrt(years)
    d1 = (math.log(spot / strike) + (rate - dividend_yield + 0.5 * volatility**2) * years) / (volatility * root)
    discount = math.exp(-dividend_yield * years)
    delta_call = discount * cdf(d1)
    delta = delta_call if kind == "CE" else discount * (cdf(d1) - 1.0)
    gamma = discount * math.exp(-0.5 * d1*d1) / math.sqrt(2.0*math.pi) / (spot * volatility * root)
    return delta, gamma

def zero_crossings(points, key):
    levels = []
    for i in range(1, len(points)):
        a, b = points[i-1], points[i]
        ya, yb = a[key], b[key]
        if ya == 0:
            levels.append(a["price"])
        elif ya * yb < 0:
            levels.append(a["price"] - ya * (b["price"] - a["price"]) / (yb - ya))
    if points and points[-1][key] == 0:
        levels.append(points[-1]["price"])
    result = []
    for level in levels:
        if not result or abs(level - result[-1]) > 1e-8:
            result.append(level)
    return result

def calculate_symbol(rows, rate, lower_pct=0.8, upper_pct=1.2, steps=81, max_spot_spread_pct=0.5):
    if not rows:
        raise ValueError("no option rows")
    spots = [float(r["spot"]) for r in rows]
    spot = median(spots)
    spread = (max(spots) - min(spots)) / spot * 100.0
    expiries = sorted({r["expiry"] for r in rows})
    base = {
        "spot": round(spot, 4),
        "spot_spread_pct": round(spread, 5),
        "option_count": len(rows),
        "expiry_count": len(expiries),
        "expiries": expiries,
        "ncl_gross_delta_equivalent_quantity": round(sum(float(r["gross_delta_equivalent_quantity"]) for r in rows), 2),
    }
    if spread > max_spot_spread_pct:
        return {**base, "status": "blocked_spot_inconsistent", "scenarios": {}}
    if len(rows) < 5:
        return {**base, "status": "insufficient_options", "scenarios": {}}
    prepared = []
    for r in rows:
        kind = r["option_type"]
        if kind not in ("CE", "PE"):
            raise ValueError("unexpected option type")
        quantity = float(r["underlying_quantity"])
        if quantity <= 0:
            raise ValueError("underlying quantity must be positive")
        prepared.append({
            "type": kind, "strike": float(r["strike"]),
            "volatility": float(r["implied_volatility"]),
            "time_years": float(r["time_years"]),
            "dividend_yield": float(r.get("dividend_yield_assumption", 0.0)),
            "quantity": quantity,
        })
    scenarios = {}
    for name, signs in SCENARIOS.items():
        points = []
        for i in range(steps):
            hypothetical = spot * (lower_pct + (upper_pct-lower_pct)*i/(steps-1))
            dex = 0.0
            gex = 0.0
            for o in prepared:
                delta, gamma = greeks(hypothetical, o["strike"], rate, o["volatility"],
                                      o["time_years"], o["type"], o["dividend_yield"])
                sign = signs[o["type"]]
                dex += sign * delta * o["quantity"] * hypothetical
                gex += sign * gamma * o["quantity"] * hypothetical * hypothetical * 0.01
            points.append({"price": hypothetical, "dex": dex, "gex": gex})
        center = min(points, key=lambda p: abs(p["price"]-spot))
        scenarios[name] = {
            "position_signs": signs,
            "delta_flip_levels": [round(x, 4) for x in zero_crossings(points, "dex")],
            "gamma_flip_levels": [round(x, 4) for x in zero_crossings(points, "gex")],
            "dex_at_spot": round(center["dex"], 2),
            "gex_at_spot": round(center["gex"], 2),
        }
    return {**base, "status": "computed", "scenarios": scenarios}

def build_summary(normalized):
    if normalized.get("status") != "validated":
        raise ValueError("normalized source report is not validated")
    assumptions = normalized.get("assumptions", {})
    allowed_oi_units = {
        "underlying_quantity (shares/index units)",
        "underlying_quantity (shares/index units; empirically reconciled)",
    }
    if assumptions.get("oi_unit") not in allowed_oi_units:
        raise ValueError("unexpected OI unit; refusing to calculate")
    if assumptions.get("oi_unit") == "underlying_quantity (shares/index units; empirically reconciled)":
        if assumptions.get("oi_unit_validation_status") != "empirically_reconciled_against_NSE_participant_oi_2026-12-24":
            raise ValueError("empirically reconciled OI unit must carry its reconciliation status")
        if not assumptions.get("oi_unit_validation_note"):
            raise ValueError("empirically reconciled OI unit must carry a validation note")
    if assumptions.get("lot_size_applied_to_exposure") is not False:
        raise ValueError("lot-size exposure convention is not validated")
    rate = float(assumptions["risk_free_rate"])
    grouped = defaultdict(list)
    for row in normalized.get("options", []):
        grouped[row["symbol"]].append(row)
    if not grouped:
        raise ValueError("normalized report contains no accepted options")
    underlyings = {}
    for symbol, rows in sorted(grouped.items()):
        underlyings[symbol] = calculate_symbol(rows, rate)
    return {
        "trade_date": normalized["trade_date"],
        "status": "scenario_estimates_only",
        "source_quality": {
            "normalized_option_rows": normalized["option_rows_accepted"],
            "rejected_option_rows": normalized["option_rows_rejected"],
            "contract_master_expiry_warning_rows": normalized["contract_master_expiry_warning_rows"],
            "oi_lot_multiple_warning_rows": normalized.get("oi_lot_multiple_warning_rows", 0),
            "oi_lot_multiple_warning_by_symbol": normalized.get("oi_lot_multiple_warning_by_symbol", {}),
            "dividend_yield_diagnostics": normalized.get("dividend_yield_diagnostics", {}),
        },
        "assumptions": {
            "risk_free_rate": rate,
            "dividend_yield": "per-row NSE same-expiry futures-implied net-carry proxy where quality gates pass; zero fallback otherwise",
            "dividend_yield_methodology": normalized.get("assumptions", {}).get("dividend_yield_methodology", "not_provided"),
            "futures_minimum_days_to_expiry": normalized.get("assumptions", {}).get("futures_minimum_days_to_expiry"),
            "futures_minimum_daily_volume": normalized.get("assumptions", {}).get("futures_minimum_daily_volume"),
            "futures_spot_match_tolerance_pct": normalized.get("assumptions", {}).get("futures_spot_match_tolerance_pct"),
            "dividend_yield_proxy_bounds": normalized.get("assumptions", {}).get("dividend_yield_proxy_bounds"),
            "oi_unit": "underlying shares/index units; empirically reconciled against NSE participant OI on 2026-12-24; lot size not multiplied again",
            "oi_unit_validation_status": assumptions.get("oi_unit_validation_status", "not_provided"),
            "oi_unit_validation_note": assumptions.get("oi_unit_validation_note", "Source OI unit remains to be independently confirmed."),
            "ncl_delta_factor": "shown as gross futures-equivalent quantity; not net DEX and not dealer inventory",
            "positioning": "all four long/short call-put sign combinations are shown; none is inferred as actual dealer positioning",
            "grid": {"lower_pct": 0.8, "upper_pct": 1.2, "steps": 81},
            "dex_unit": "INR delta notional (spot × delta × underlying quantity)",
            "gex_unit": "currency gamma exposure per 1% underlying move",
            "volatility": "IV held constant across each hypothetical spot grid",
            "time_to_expiry": "held constant across each hypothetical spot grid",
        },
        "scenario_definitions": SCENARIOS,
        "underlyings": underlyings,
    }

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, default=Path(__file__).parent/"data"/"latest-options-normalized.json")
    ap.add_argument("--output", type=Path, default=Path(__file__).parent/"data"/"latest-gex-summary.json")
    args = ap.parse_args()
    normalized = json.loads(args.input.read_text(encoding="utf-8"))
    summary = build_summary(normalized)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(summary, separators=(",", ":")), encoding="utf-8")
    print(json.dumps({"trade_date": summary["trade_date"], "status": summary["status"],
                      "underlyings": len(summary["underlyings"]),
                      "computed": sum(1 for x in summary["underlyings"].values() if x["status"]=="computed"),
                      "blocked": sum(1 for x in summary["underlyings"].values() if x["status"]!="computed"),
                      "output_bytes": args.output.stat().st_size}, indent=2))

if __name__ == "__main__":
    main()
