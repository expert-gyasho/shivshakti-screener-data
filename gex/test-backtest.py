#!/usr/bin/env python3
import io
import unittest
import zipfile
from datetime import date
from backtest_eod import (
    build_cross_signal_study, cash_ohlc, evaluate_forward_path,
    evaluate_level, index_ohlc, zip_rows,
)


class BacktestTests(unittest.TestCase):
    def test_flip_level_touch_is_inclusive_at_range_boundaries(self):
        hit = evaluate_level(105.0, 100.0, {"low": 105.0, "high": 110.0, "close": 108.0})
        self.assertTrue(hit["touched_next_session"])
        self.assertTrue(hit["next_close_above_level"])
        self.assertAlmostEqual(hit["distance_from_signal_spot_pct"], 5.0)
        miss = evaluate_level(104.99, 100.0, {"low": 105.0, "high": 110.0, "close": 108.0})
        self.assertFalse(miss["touched_next_session"])

    def test_cash_ohlc_filters_non_eq_series(self):
        payload = (
            "SctySrs,TckrSymb,OpnPric,HghPric,LwPric,ClsPric\n"
            "EQ,ABC,100,110,95,105\n"
            "BE,XYZ,20,22,19,21\n"
        ).encode()
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("cash.csv", payload)
        result = cash_ohlc(zipped.getvalue(), date(2026, 12, 24))
        self.assertIn("ABC", result)
        self.assertNotIn("XYZ", result)
        self.assertEqual(result["ABC"], {"open": 100.0, "high": 110.0, "low": 95.0, "close": 105.0})

    def test_index_ohlc_accepts_nse_daily_column_names(self):
        raw = (
            "Index Name,Index Date,Open,High,Low,Closing\n"
            "Nifty 50,24-12-2026,25000,25200,24900,25100\n"
        ).encode()
        result = index_ohlc(raw)
        self.assertEqual(result["Nifty 50"], {"open": 25000.0, "high": 25200.0, "low": 24900.0, "close": 25100.0})

    def test_forward_path_reports_long_and_short_excursions(self):
        path = [{"high": 110.0, "low": 95.0, "close": 108.0}]
        long_result = evaluate_forward_path(100.0, path, 1)
        self.assertAlmostEqual(long_result["max_favorable_excursion_pct"], 10.0)
        self.assertAlmostEqual(long_result["max_adverse_excursion_pct"], -5.0)
        self.assertAlmostEqual(long_result["direction_adjusted_close_return_pct"], 8.0)
        short_result = evaluate_forward_path(100.0, path, -1)
        self.assertAlmostEqual(short_result["max_favorable_excursion_pct"], 5.2632, places=3)
        self.assertAlmostEqual(short_result["max_adverse_excursion_pct"], -9.0909, places=3)
        self.assertAlmostEqual(short_result["direction_adjusted_close_return_pct"], -8.0)

    def test_cross_signal_uses_cash_close_and_excludes_gex_spot(self):
        days = [date(2026, 12, day) for day in (21, 22, 23, 24, 25)]
        cash = {
            days[0]: {"ABC": {"open": 98, "high": 100, "low": 97, "close": 99}},
            days[1]: {"ABC": {"open": 99, "high": 102, "low": 98, "close": 101}},
            days[2]: {"ABC": {"open": 101, "high": 106, "low": 100, "close": 105}},
            days[3]: {"ABC": {"open": 105, "high": 108, "low": 103, "close": 107}},
            days[4]: {"ABC": {"open": 107, "high": 109, "low": 104, "close": 106}},
        }
        empty = ({}, {})
        models = {
            days[0]: empty,
            days[1]: ({"ABC": {"scenarios": {"long_calls_long_puts": {
                "delta_flip_levels": [100.0],
            }}}}, {"ABC": 9999.0}),
            days[2]: empty,
            days[3]: empty,
            days[4]: empty,
        }
        result = build_cross_signal_study(days, models, cash)
        self.assertEqual(result["signal_count"], 1)
        signal = result["records"][0]
        self.assertEqual(signal["direction"], "cross_up")
        self.assertEqual(signal["signal_cash_close"], 101.0)
        self.assertEqual(signal["delta_flip_level"], 100.0)
        self.assertAlmostEqual(signal["forward_1d"]["direction_adjusted_close_return_pct"], 3.9604, places=3)
        self.assertIn("long_calls_long_puts", result["summary"])

    def test_zip_parser_rejects_multiple_csvs(self):
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w") as archive:
            archive.writestr("a.csv", "a\n1\n")
            archive.writestr("b.csv", "b\n2\n")
        with self.assertRaisesRegex(ValueError, "exactly one CSV"):
            zip_rows(zipped.getvalue(), "fixture")


if __name__ == "__main__":
    unittest.main()
