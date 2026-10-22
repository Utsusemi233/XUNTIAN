"""Only source-policy changes; fabricated receipts in isolated accounts."""
import copy
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

import test_forward as fixtures
from paperlab.forward import ReceiptReader
from paperlab.source_contracts import POLICY
from paperlab.storage import digest

DAY=fixtures.DAY
S=fixtures.S


class SourceContractV2Tests(unittest.TestCase):
    write=fixtures.ForwardWiringTests.write
    setup_account=fixtures.ForwardWiringTests.setup_account
    sources=fixtures.ForwardWiringTests.sources
    observe=fixtures.ForwardWiringTests.observe

    def request_bound_minute(self,root,entry):
        record=json.loads(Path(entry["minuteReceipt"]["path"]).read_text())
        record["response"]["data"].pop("candle_mode",None)
        query={"freq":"1min","count":"10","start_time":"20261022","end_time":"20261022","candle_mode":"0"}
        endpoint="https://api.zizizaizai.com/v3/market/kline/minute/600029.SH"
        record["url"]=endpoint+"?"+urlencode(query)
        record["request"]={"method":"GET","endpoint":endpoint,"query":query}
        raw=Path(root)/"request_bound_minute.bin"
        raw.write_bytes(json.dumps(record["response"],separators=(",",":")).encode())
        record["rawEntitySha256"]=digest(raw.read_bytes())
        record["rawResponseFile"]={"path":str(raw),"sha256":record["rawEntitySha256"]}
        entry["minuteReceipt"]=self.write(root,"request_bound_minute.json",record)
        return record

    def book(self,root,name,at="10:02:01",state="00",security_name="模拟公司"):
        fields=[security_name,"10.000","10.000","10.000","10.200","9.800","9.990","10.000","100000","1000000"]+["0"]*20+[DAY,at,state]
        raw=('var hq_str_sh600029="'+','.join(fields)+'";\n').encode('gb18030')
        path=Path(root)/(name+".bin");path.write_bytes(raw)
        record=dict(url="https://hq.sinajs.cn/list=sh600029",httpStatus=200,completedAt=DAY+"T"+at+"+08:00",
                    rawEntitySha256=digest(raw),rawResponseFile={"path":str(path),"sha256":digest(raw)})
        return self.write(root,name+".json",record)

    def composite(self,root,entry,acceptance=False,**book_changes):
        source=entry["acceptanceByOrder"]["o1"] if acceptance else entry["currentSnapshotReceipt"]
        rec=json.loads(Path(source["path"]).read_text())
        for key in ("source_time","is_paused","is_st"):
            rec["response"]["data"]["list"][0].pop(key,None)
        at="09:58:59" if acceptance else "10:02:01"
        name="pre" if acceptance else "current"
        ref={"book":self.book(root,name+"_sina",at=at,**book_changes),
             "bands":self.write(root,name+"_bands.json",rec)}
        if acceptance:entry["acceptanceByOrder"]["o1"]=ref
        else:entry["currentSnapshotReceipt"]=ref
        return ref

    def test_request_raw_entity_and_live_close_replace_nonexistent_echo(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root)
            record=self.request_bound_minute(root,entry);entry["actionsBySymbol"]={}
            self.assertNotIn("candle_mode",record["response"]["data"])
            r=self.observe(store,{"id":"v2","bars":[entry]})
            self.assertEqual(len(r["newTrades"]),1)
            self.assertEqual(r["sourcePolicyVersion"],POLICY)
            self.assertIn("CURRENT_RAW_EXECUTION_CLOSE_MATCHED",r["newTrades"][0]["priceBasisEvidence"])
            self.assertEqual(store.restore()[1]["fees"],5.01)

    def test_request_parameter_or_raw_reference_cannot_be_forged_by_flags(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root)
            rec=self.request_bound_minute(root,entry)
            rec["request"]["query"]["candle_mode"]="1"
            entry["minuteReceipt"]=self.write(root,"conflicting_query.json",rec)
            entry["known"]=True
            r=self.observe(store,{"id":"conflict","bars":[entry]})
            self.assertEqual(r["sourceGaps"][0]["reason"],"MINUTE_REQUEST_AND_PRICE_BASIS_NOT_BOUND")
            self.request_bound_minute(root,entry)
            current=json.loads(Path(entry["currentSnapshotReceipt"]["path"]).read_text())
            current["response"]["data"]["list"][0]["close"]=10.03
            entry["currentSnapshotReceipt"]=self.write(root,"other_price.json",current)
            r=self.observe(store,{"id":"price","bars":[entry]})
            self.assertEqual(r["sourceGaps"][0]["reason"],"REQUEST_MODE0_RAW_EXECUTION_REFERENCE_MISMATCH")
            self.assertEqual(store.restore()[1]["trades"],[])

    def test_new_intraday_inventory_does_not_waive_cross_day_adjustments(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root);entry["actionsBySymbol"]={}
            self.assertEqual(len(self.observe(store,{"id":"new","bars":[entry]})["newTrades"]),1)
            book=store.restore()[0]
            reader=ReceiptReader(datetime.fromisoformat("2026-10-23T10:00:00+08:00"))
            self.assertEqual(reader.carry_action_requirement(book,{},DAY)[1],"NO_CARRY_INVENTORY_ADJUSTMENT_REQUIRED")
            with self.assertRaisesRegex(ValueError,"CROSS_DAY_CORPORATE_ACTIONS_RECEIPT_REQUIRED"):
                reader.carry_action_requirement(book,{},"2026-10-23")
            action_ref=self.sources(root)["actionsBySymbol"][S]
            record=json.loads(Path(action_ref["path"]).read_text());record["arguments"]["to"]="2026-10-23"
            ref=self.write(root,"old_action_scan.json",record)
            with self.assertRaisesRegex(ValueError,"SNAPSHOT_NOT_CURRENT_DAY"):
                reader.carry_action_requirement(book,{S:ref},"2026-10-23")
            self.assertEqual(book.position(S).closable,0)

    def test_sina_source_clock_state_and_raw_bands_form_reproducible_path(self):
        with tempfile.TemporaryDirectory() as root:
            store,_,_=self.setup_account(root);entry=self.sources(root)
            self.request_bound_minute(root,entry)
            self.composite(root,entry);self.composite(root,entry,acceptance=True)
            entry["actionsBySymbol"]={}
            r=self.observe(store,{"id":"composite","bars":[entry]})
            self.assertEqual(len(r["newTrades"]),1)
            self.assertIn("SINA_RAW_BOOK",{x["codec"] for x in r["sourceReceipts"]})
            self.assertEqual(r["newTrades"][0]["acceptanceQuotePrice"],10.)

    def test_sina_non_normal_state_special_name_and_stale_source_rejected(self):
        for changes,error in [({"state":"02"},"NON_NORMAL_TRADE_STATE"),
                              ({"security_name":"XD*ST模拟"},"SPECIAL_SECURITY_NAME"),
                              ({"at":"09:55:00"},"SOURCE_CLOCK_NOT_QUALIFIED")]:
            with self.subTest(changes=changes),tempfile.TemporaryDirectory() as root:
                _,_,_=self.setup_account(root)
                entry=self.sources(root)
                ref=self.composite(root,entry,**changes) if "at" not in changes else {
                    "book":self.book(root,"stale",**changes),"bands":entry["currentSnapshotReceipt"]}
                reader=ReceiptReader(datetime.fromisoformat(DAY+"T10:02:03+08:00"))
                with self.assertRaisesRegex(ValueError,error):reader.quote(ref,S,reader.wall)


if __name__=="__main__":unittest.main(verbosity=2)
