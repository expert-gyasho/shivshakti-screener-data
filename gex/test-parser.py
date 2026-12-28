import unittest
from datetime import date, datetime, time
from zoneinfo import ZoneInfo
from parse_nse_eod import epoch_date, implied_vol, normalize

IST=ZoneInfo("Asia/Kolkata")

class ParserTests(unittest.TestCase):
    def test_contract_epoch_is_interpreted_as_unix_seconds(self):
        stamp=datetime(2027,1,19,15,30,tzinfo=IST).timestamp()
        self.assertEqual(epoch_date(str(stamp)),date(2027,1,19))

    def test_iv_round_trip(self):
        vol=implied_vol(10.4506,100,100,1,0.05,"CE")
        self.assertAlmostEqual(vol,0.2,places=3)

    def test_expiry_mismatch_is_rejected_not_guessed(self):
        bhav=[{"FinInstrmId":"1","TckrSymb":"ABC","XpryDt":"2027-01-19",
               "StrkPric":"100","OptnTp":"CE","OpnIntrst":"10",
               "UndrlygPric":"100","NewBrdLotQty":"50","SttlmPric":"5","ClsPric":"5"}]
        master={"1":{"FinInstrmId":"1","TckrSymb":"ABC",
               "XpryDt":str(datetime(2026,1,19,15,30,tzinfo=IST).timestamp()),
               "StrkPric":"10000","OptnTp":"CE","NewBrdLotQty":"50","FinInstrmNm":"OPTSTK"}}
        accepted,rejected=normalize(bhav,master,date(2026,1,1))
        self.assertEqual(accepted,[])
        self.assertIn("expiry mismatch",rejected[0]["reason"])

if __name__=="__main__":
    unittest.main()
