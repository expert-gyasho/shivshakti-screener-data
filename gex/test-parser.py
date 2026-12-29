import unittest
from datetime import date, datetime
from zoneinfo import ZoneInfo
from parse_nse_eod import epoch_date, implied_vol, normalize, build_futures_implied_carry

IST=ZoneInfo("Asia/Kolkata")

class ParserTests(unittest.TestCase):
    def test_iv_round_trip_with_nonzero_dividend_yield_for_calls_and_puts(self):
        import math
        spot=100.0
        strike=105.0
        years=0.5
        rate=0.06
        dividend_yield=0.025
        volatility=0.31
        root=math.sqrt(years)
        d1=(math.log(spot/strike)+(rate-dividend_yield+0.5*volatility**2)*years)/(volatility*root)
        d2=d1-volatility*root
        cdf=lambda x:0.5*(1.0+math.erf(x/math.sqrt(2.0)))
        call=spot*math.exp(-dividend_yield*years)*cdf(d1)-strike*math.exp(-rate*years)*cdf(d2)
        put=strike*math.exp(-rate*years)*cdf(-d2)-spot*math.exp(-dividend_yield*years)*cdf(-d1)
        self.assertAlmostEqual(implied_vol(call,spot,strike,years,rate,"CE",dividend_yield),volatility,places=7)
        self.assertAlmostEqual(implied_vol(put,spot,strike,years,rate,"PE",dividend_yield),volatility,places=7)

    def test_futures_implied_carry_uses_same_expiry_liquid_contract(self):
        trade_date=date(2026,12,1)
        expiry=date(2027,1,1)
        days=(expiry-trade_date).days
        expected_q=0.03
        spot=100.0
        futures_price=spot*__import__("math").exp((0.06-expected_q)*days/365.0)
        rows=[{"FinInstrmTp":"STF","TckrSymb":"ABC","XpryDt":expiry.isoformat(),
               "TtlTradgVol":"50","OpnIntrst":"100","UndrlygPric":str(spot),
               "SttlmPric":str(futures_price),"ClsPric":str(futures_price)}]
        carry,diagnostics=build_futures_implied_carry(rows,trade_date)
        self.assertIn(("ABC",expiry),carry)
        self.assertAlmostEqual(carry[("ABC",expiry)]["dividend_yield"],expected_q,places=8)
        self.assertEqual(diagnostics["accepted_expiries"],1)

    def test_futures_carry_rejects_near_expiry_and_illiquid_contracts(self):
        trade_date=date(2026,12,1)
        rows=[
            {"FinInstrmTp":"STF","TckrSymb":"NEAR","XpryDt":"2026-12-10",
             "TtlTradgVol":"100","OpnIntrst":"100","UndrlygPric":"100","SttlmPric":"100"},
            {"FinInstrmTp":"STF","TckrSymb":"ILLIQ","XpryDt":"2027-01-01",
             "TtlTradgVol":"2","OpnIntrst":"100","UndrlygPric":"100","SttlmPric":"100"},
        ]
        carry,diagnostics=build_futures_implied_carry(rows,trade_date)
        self.assertEqual(carry,{})
        self.assertEqual(diagnostics["rejected"]["expiry_too_near"],1)
        self.assertEqual(diagnostics["rejected"]["insufficient_futures_activity"],1)

    def test_contract_epoch_is_interpreted_as_unix_seconds_for_audit(self):
        stamp=datetime(2027,1,19,15,30,tzinfo=IST).timestamp()
        self.assertEqual(epoch_date(str(stamp)),date(2027,1,19))

    def test_iv_round_trip(self):
        vol=implied_vol(10.4506,100,100,1,0.05,"CE")
        self.assertAlmostEqual(vol,0.2,places=3)
        with self.assertRaisesRegex(ValueError, "numerical boundary"):
            implied_vol(4.877057549928594,100,100,1,0.05,"CE")

    def fixture(self, delta=0.52):
        bhav=[{"FinInstrmId":"1","TckrSymb":"ABC","XpryDt":"2027-01-19",
               "StrkPric":"100","OptnTp":"CE","OpnIntrst":"500",
               "UndrlygPric":"100","NewBrdLotQty":"50","SttlmPric":"10","ClsPric":"10"}]
        master={"1":{"FinInstrmId":"1","TckrSymb":"ABC",
               "XpryDt":str(datetime(2017,1,19,15,30,tzinfo=IST).timestamp()),
               "StrkPric":"10000","OptnTp":"CE","NewBrdLotQty":"50","FinInstrmNm":"OPTSTK"}}
        deltas={("ABC",date(2027,1,19),100.0,"CE"):delta}
        return bhav,master,deltas

    def test_bhavcopy_expiry_crosschecked_by_ncl_delta_master_timestamp_flagged(self):
        bhav,master,deltas=self.fixture()
        accepted,rejected=normalize(bhav,master,date(2027,1,1),deltas)
        self.assertEqual(len(accepted),1)
        self.assertEqual(rejected,[])
        self.assertEqual(accepted[0]["expiry"],"2027-01-19")
        self.assertIn("Bhavcopy and NCL Delta agree",accepted[0]["contract_master_expiry_warning"])
        self.assertEqual(accepted[0]["oi_underlying_quantity"],500)
        self.assertEqual(accepted[0]["oi_contracts_equivalent"],10)
        self.assertAlmostEqual(accepted[0]["gross_delta_equivalent_quantity"],260.0)

    def test_missing_ncl_delta_blocks_option_row(self):
        bhav,master,_=self.fixture()
        accepted,rejected=normalize(bhav,master,date(2027,1,1),{})
        self.assertEqual(accepted,[])
        self.assertEqual(rejected[0]["reason"],"matching NSE Clearing Contract Delta row absent")

if __name__=="__main__":
    unittest.main()
