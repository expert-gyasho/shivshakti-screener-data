import unittest
from calculate_exposure import build_summary, calculate_symbol

class ExposureTests(unittest.TestCase):
    def option(self, kind):
        return {"symbol":"TEST","expiry":"2027-01-28","spot":100.0,"strike":100.0,
                "option_type":kind,"underlying_quantity":1000,"implied_volatility":0.2,
                "time_years":1.0,"dividend_yield_assumption":0.0,
                "gross_delta_equivalent_quantity":500.0}

    def test_delta_flip_and_gamma_scenario(self):
        rows=[self.option("CE"),self.option("PE"),self.option("CE"),self.option("PE"),self.option("CE"),self.option("PE")]
        result=calculate_symbol(rows,0.05,steps=401)
        self.assertEqual(result["status"],"computed")
        self.assertEqual(len(result["scenarios"]["long_calls_long_puts"]["delta_flip_levels"]),1)
        self.assertLess(abs(result["scenarios"]["long_calls_long_puts"]["delta_flip_levels"][0]-93.24),0.2)
        self.assertEqual(result["scenarios"]["long_calls_long_puts"]["gamma_flip_levels"],[])
        self.assertEqual(result["scenarios"]["short_calls_short_puts"]["gamma_flip_levels"],[])

    def test_oi_units_are_used_without_lot_multiplier(self):
        rows=[self.option("CE") for _ in range(5)]
        result=calculate_symbol(rows,0.05)
        expected=5*500.0
        self.assertEqual(result["ncl_gross_delta_equivalent_quantity"],expected)

    def test_spot_inconsistency_blocks_summary(self):
        rows=[self.option("CE") for _ in range(5)]
        rows[-1]["spot"]=110
        result=calculate_symbol(rows,0.05)
        self.assertEqual(result["status"],"blocked_spot_inconsistent")
        self.assertEqual(result["scenarios"],{})

    def test_empirically_reconciled_underlying_quantity_is_allowed(self):
        data={"status":"validated","trade_date":"2026-12-28","option_rows_accepted":5,
              "option_rows_rejected":0,"contract_master_expiry_warning_rows":0,
              "assumptions":{"oi_unit":"underlying_quantity (shares/index units; empirically reconciled)",
                  "oi_unit_validation_status":"empirically_reconciled_against_NSE_participant_oi_2026-12-24",
                  "oi_unit_validation_note":"Same-date NSE participant totals reconcile within 0.16 contracts.",
                  "risk_free_rate":0.06,"lot_size_applied_to_exposure":False},
              "options":[self.option("CE") for _ in range(5)]}
        summary=build_summary(data)
        self.assertEqual(summary["assumptions"]["oi_unit_validation_status"],
                         "empirically_reconciled_against_NSE_participant_oi_2026-12-24")

    def test_rejects_empirically_reconciled_oi_without_explicit_caveat(self):
        data={"status":"validated","trade_date":"2026-12-28","option_rows_accepted":5,
              "option_rows_rejected":0,"contract_master_expiry_warning_rows":0,
              "assumptions":{"oi_unit":"underlying_quantity (shares/index units; empirically reconciled)",
                  "risk_free_rate":0.06,"lot_size_applied_to_exposure":False},
              "options":[self.option("CE") for _ in range(5)]}
        with self.assertRaisesRegex(ValueError,"reconciliation status"):
            build_summary(data)

    def test_rejects_unknown_oi_unit(self):
        data={"status":"validated","trade_date":"2026-12-28","option_rows_accepted":5,
              "option_rows_rejected":0,"contract_master_expiry_warning_rows":0,
              "assumptions":{"oi_unit":"contracts","risk_free_rate":0.06,"lot_size_applied_to_exposure":False},
              "options":[self.option("CE") for _ in range(5)]}
        with self.assertRaisesRegex(ValueError,"unexpected OI unit"):
            build_summary(data)

if __name__ == "__main__":
    unittest.main()
