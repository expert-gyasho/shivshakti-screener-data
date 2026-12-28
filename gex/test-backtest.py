#!/usr/bin/env python3
import io
import unittest
import zipfile
from datetime import date
from backtest_eod import cash_ohlc, evaluate_level, index_ohlc, zip_rows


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

    def test_zip_parser_rejects_multiple_csvs(self):
        zipped = io.BytesIO()
        with zipfile.ZipFile(zipped, "w") as archive:
            archive.writestr("a.csv", "a\n1\n")
            archive.writestr("b.csv", "b\n2\n")
        with self.assertRaisesRegex(ValueError, "exactly one CSV"):
            zip_rows(zipped.getvalue(), "fixture")


if __name__ == "__main__":
    unittest.main()
