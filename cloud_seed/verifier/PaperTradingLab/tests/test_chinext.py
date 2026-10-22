"""ChiNext preparation only. All sources/orders/native inventory are isolated.

No formal account, actual quotes, schedule, plan mutation or network calls.
"""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import test_forward as fixtures
from paperlab.forward import ReceiptReader, acceptance_in_cage
from paperlab.market_rules import normal_limit_rule, RULE_POLICY
from paperlab.native import NativeBook
from paperlab.replay import FeeModel
from paperlab.storage import digest

S="300296.XSHE"
DAY=fixtures.DAY


class ChiNextTests(unittest.TestCase):
    write=fixtures.ForwardWiringTests.write
    observe=fixtures.ForwardWiringTests.observe

    def setup_account(self,root,quantity=100):
        with patch.object(fixtures,"S",S):
            return fixtures.ForwardWiringTests.setup_account(self,root,quantity,10.1)

    def sources(self,root):
        entry=fixtures.ForwardWiringTests.sources(self,root);entry["symbol"]=S
        def rewrite(ref):
            rec=json.loads(Path(ref["path"]).read_text())
            rec=json.loads(json.dumps(rec).replace("600029.SH","300296.SZ"))
            if rec.get("tool")=="get_meta_tickers_search":rec["result"]["structuredContent"]["data"]["item"][0].update(exchange="SZ",name="隔离测试证券")
            for row in rec.get("response",{}).get("data",{}).get("list",[]):
                if "high_limit" in row:row.update(high_limit=12.,low_limit=8.)
                if "vol" in row:row.update(vol=2_000_000,amount=20_000_000.)
            return self.write(root,"chinext_"+Path(ref["path"]).name,rec)
        for key in ("minuteReceipt","calendarReceipt","metadataReceipt","currentSnapshotReceipt"):entry[key]=rewrite(entry[key])
        entry["acceptanceByOrder"]={"o1":rewrite(entry["acceptanceByOrder"]["o1"])}
        entry["actionsBySymbol"]={}
        return entry

    def test_100_share_increment_and_300000_limit(self):
        for qty in (100,16000,300000):
            with self.subTest(qty=qty),tempfile.TemporaryDirectory() as root:
                store,_,_=self.setup_account(root,qty)
                self.assertEqual(store.restore()[1]["orders"][0]["rulePolicyVersion"],RULE_POLICY)
        for qty in (1,99,101,300100):
            with self.subTest(qty=qty),tempfile.TemporaryDirectory() as root:
                with self.assertRaisesRegex(ValueError,"QUANTITY_INVALID_CHINEXT"):self.setup_account(root,qty)

    def test_20_percent_band_and_wrong_band_rejection(self):
        self.assertEqual(normal_limit_rule(S).bands(10),(12.,8.))
        self.assertEqual(normal_limit_rule("301001.XSHE").market,"CHINEXT")
        with tempfile.TemporaryDirectory() as root:
            entry=self.sources(root);reader=ReceiptReader(datetime.fromisoformat(DAY+"T10:02:03+08:00"))
            self.assertEqual(reader.quote(entry["currentSnapshotReceipt"],S,reader.wall)[0]["high_limit"],12.)
            rec=json.loads(Path(entry["currentSnapshotReceipt"]["path"]).read_text());rec["response"]["data"]["list"][0].update(high_limit=11.,low_limit=9.)
            with self.assertRaisesRegex(ValueError,"NONSTANDARD_OR_EXRIGHTS_REFERENCE_BAND"):
                reader.quote(self.write(root,"wrong_band.json",rec),S,reader.wall)

    def test_current_2026_cage_wider_ten_ticks_and_main_star_unchanged(self):
        row=dict(ask_price1=2.,bid_price1=2.)
        for side,boundary,outside in [("BUY",2.10,2.11),("SELL",1.90,1.89)]:
            self.assertTrue(acceptance_in_cage(dict(symbol=S,side=side,limitPrice=boundary),row))
            self.assertFalse(acceptance_in_cage(dict(symbol=S,side=side,limitPrice=outside),row))
        self.assertFalse(acceptance_in_cage(dict(symbol="688017.XSHG",side="BUY",limitPrice=2.10),row))
        self.assertTrue(acceptance_in_cage(dict(symbol="600029.XSHG",side="BUY",limitPrice=2.10),row))
        self.assertEqual(normal_limit_rule("000001.XSHE").bands(10),(11.,9.))
        self.assertEqual(normal_limit_rule("688017.XSHG").bands(10),(12.,8.))
        self.assertFalse(normal_limit_rule("688017.XSHG").valid_quantity("BUY",100))
        self.assertTrue(normal_limit_rule("688017.XSHG").valid_quantity("BUY",201))

    def test_isolated_16000_fill_uses_native_t_plus_one_and_same_costs(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root,16000)
            result=self.observe(store,dict(id="isolated_chinext",bars=[self.sources(root)]))
            self.assertEqual(len(result["newTrades"]),1,result)
            trade=result["newTrades"][0]
            self.assertEqual((trade["symbol"],trade["quantity"],trade["executionPrice"]),(S,16000,10.01))
            self.assertEqual(trade["fees"],FeeModel().calculate(DAY,"BUY",10.01,16000))
            self.assertEqual(store.restore()[0].position(S).closable,0)
            self.assertTrue(self.observe(store,dict(id="isolated_chinext",bars=[self.sources(root)]))["idempotentReplay"])

    def test_odd_residual_and_cross_day_native_inventory(self):
        book=NativeBook(DAY,["2026-10-21",DAY,"2026-10-23"]);at=datetime.fromisoformat(DAY+"T10:00:00+08:00")
        book.roll_day(at,True);book.apply("fixture","fixture",S,"BUY",199,10.,FeeModel().calculate(DAY,"BUY",10.,199),at)
        self.assertEqual(book.position(S).closable,0)
        tomorrow=datetime.fromisoformat("2026-10-23T10:00:00+08:00")
        with self.assertRaisesRegex(ValueError,"CORPORATE_ACTIONS_UNKNOWN"):book.roll_day(tomorrow,False)
        book.roll_day(tomorrow,True)
        rule=normal_limit_rule(S)
        self.assertEqual(book.position(S).closable,199)
        self.assertTrue(rule.valid_quantity("SELL",199,199))
        self.assertFalse(rule.valid_quantity("SELL",99,199))
        self.assertTrue(rule.valid_quantity("SELL",100,199))

    def test_ipo_unknown_status_stale_source_and_adjusted_minute_still_block(self):
        for kind,error in [("ipo","IPO_FIRST_FIVE_DAYS"),("st","SOURCE_SPECIAL_STATUS"),
                           ("stale","QUOTE_SOURCE_CLOCK"),("adjusted","MINUTE_ADJUSTED_RESPONSE")]:
            with self.subTest(kind=kind),tempfile.TemporaryDirectory() as root:
                store,_,_=self.setup_account(root);entry=self.sources(root)
                key="metadataReceipt" if kind=="ipo" else "minuteReceipt" if kind=="adjusted" else "currentSnapshotReceipt"
                rec=json.loads(Path(entry[key]["path"]).read_text())
                if kind=="ipo":rec["result"]["structuredContent"]["data"]["item"][0]["list_date"]="2026-10-19"
                elif kind=="st":rec["response"]["data"]["list"][0]["is_st"]=1
                elif kind=="stale":rec["response"]["data"]["list"][0]["source_time"]="2026-10-21T15:00:00+08:00"
                else:rec["response"]["data"]["candle_mode"]=1
                entry[key]=self.write(root,"denied.json",rec)
                result=self.observe(store,dict(id="denied",bars=[entry]))
                self.assertIn(error,result["sourceGaps"][0]["reason"])
                self.assertEqual(store.restore()[1]["trades"],[])

    def test_actual_szse_listing_html_binds_identity_without_overwriting_null(self):
        fixture=Path(__file__).resolve().parents[1]/"data/source_evidence_20261022/listing_300296_fixture_ref.json"
        ref=json.loads(fixture.read_text(encoding="utf-8"));self.assertEqual(digest(Path(ref["path"]).read_bytes()),ref["sha256"])
        with tempfile.TemporaryDirectory() as root:
            entry=self.sources(root);record=json.loads(Path(entry["metadataReceipt"]["path"]).read_text());row=record["result"]["structuredContent"]["data"]["item"][0]
            row.update(name="利亚德",list_date=None);base=self.write(root,"actual_shape_null.json",record);before=Path(base["path"]).read_bytes()
            reader=ReceiptReader(datetime.fromisoformat(DAY+"T12:55:00+08:00"));calendar,_=reader.calendar(entry["calendarReceipt"],DAY)
            with self.assertRaisesRegex(ValueError,"LISTING_DATE_MISSING"):reader.metadata(base,S,DAY,calendar)
            received=reader.metadata(base,S,DAY,calendar,ref)
            self.assertEqual(reader.used[-1]["listingDate"],"2012-03-15")
            self.assertEqual(Path(base["path"]).read_bytes(),before)
            self.assertGreater(received,datetime.fromisoformat(DAY+"T12:42:00+08:00"))
            row["name"]="错误证券";wrong=self.write(root,"wrong_name.json",record)
            with self.assertRaisesRegex(ValueError,"CONTENT_SECURITY_MISMATCH"):reader.metadata(wrong,S,DAY,calendar,ref)
            row.update(name="利亚德",thscode="300297.SZ");wrong=self.write(root,"wrong_code.json",record)
            with self.assertRaisesRegex(ValueError,"CONTENT_SECURITY_MISMATCH"):reader.metadata(wrong,"300297.XSHE",DAY,calendar,ref)

    def test_szse_html_cannot_supply_unknown_source_or_future_listing(self):
        from paperlab.listing_evidence import szse_ipo_listing
        fixture=Path(__file__).resolve().parents[1]/"data/source_evidence_20261022/listing_300296_fixture_ref.json"
        ref=json.loads(fixture.read_text(encoding="utf-8"));rec=json.loads(Path(ref["path"]).read_text(encoding="utf-8"))
        obtained=datetime.fromisoformat(rec["completedAt"])
        with self.assertRaisesRegex(ValueError,"LISTING_DATE_AFTER_EVALUATION_DAY"):szse_ipo_listing(rec,"300296.SZ","利亚德","2012-03-13",obtained)
        bad=dict(rec,rawEntitySha256="0"*64)
        with self.assertRaisesRegex(ValueError,"RAW_HASH_MISMATCH"):szse_ipo_listing(bad,"300296.SZ","利亚德",DAY,obtained)
        bad=dict(rec,url=rec["url"].replace("www.szse.cn","example.com"))
        with self.assertRaisesRegex(ValueError,"SOURCE_URL_UNSUPPORTED"):szse_ipo_listing(bad,"300296.SZ","利亚德",DAY,obtained)


if __name__=="__main__":unittest.main(verbosity=2)
