"""Pure receipt/parser checks; no accounts, orders, network or journal calls.

The positive fixture uses the actually captured SSE PDF. Artificial metadata
and changed envelopes stay in TemporaryDirectory; original files are read-only.
"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from paperlab.forward import ReceiptReader, EvidenceError
from paperlab.replay import dt
from paperlab.storage import digest

ROOT=Path(__file__).resolve().parents[1]
DAY="2026-10-22"
S="688017.XSHG"
CAL=["2026-10-12","2026-10-13","2026-10-14","2026-10-15","2026-10-16","2026-10-19","2026-10-20","2026-10-21",DAY]


class ListingEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ref=json.loads((ROOT/"data/source_evidence_20261022/listing_688017_fixture_ref.json").read_text(encoding="utf-8"))
        raw=Path(ref["path"]).read_bytes()
        if digest(raw)!=ref["sha256"]:raise AssertionError("Captured official fixture receipt changed")
        cls.official=json.loads(raw)

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.reader=ReceiptReader(dt(DAY+"T10:40:00+08:00"))

    def tearDown(self):self.tmp.cleanup()

    def write(self,name,value):
        p=self.root/name;p.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8")
        return dict(path=str(p),sha256=digest(p.read_bytes()))

    def base(self,**changes):
        row=dict(thscode="688017.SH",name="绿的谐波",asset_type="a-share",currency="CNY",exchange="SH",
                 list_date=None,end_date=None,last_trade_date=None)
        row.update(changes)
        return self.write("metadata.json",dict(provider="fuyao-meta",tool="get_meta_tickers_search",completedAt=DAY+"T10:00:00+08:00",
                    result=dict(structuredContent=dict(code=0,data=dict(item=[row])))))

    def supplement(self,**changes):
        record=copy.deepcopy(self.official);record.update(changes)
        return self.write("supplement.json",record)

    def test_null_missing_and_malformed_dates_raise_evidence_error(self):
        for value in (None,"",123,False,"unknown","2026-99-30"):
            with self.subTest(value=value),self.assertRaisesRegex(EvidenceError,"LISTING_DATE_(MISSING|INVALID)"):
                self.reader.metadata(self.base(list_date=value),S,DAY,CAL)
        ref=self.base();record=json.loads(Path(ref["path"]).read_text());record["result"]["structuredContent"]["data"]["item"][0].pop("list_date")
        with self.assertRaisesRegex(EvidenceError,"LISTING_DATE_MISSING_SUPPLEMENT_REQUIRED"):
            self.reader.metadata(self.write("absent.json",record),S,DAY,CAL)

    def test_actual_pdf_binds_code_name_date_and_preserves_fuyao_null(self):
        base=self.base();original=Path(base["path"]).read_bytes()
        returned=self.reader.metadata(base,S,DAY,CAL,self.supplement(listingDate="1900-01-01",known=True))
        self.assertEqual(Path(base["path"]).read_bytes(),original)
        self.assertIsNone(json.loads(original)["result"]["structuredContent"]["data"]["item"][0]["list_date"])
        fact=self.reader.used[-1]
        self.assertEqual((fact["code"],fact["name"],fact["listingDate"]),("688017.SH","绿的谐波","2020-08-28"))
        self.assertEqual(returned,dt(self.official["completedAt"]))
        self.assertEqual(fact["scope"],"HISTORICAL_LISTING_DATE_ONLY_NOT_CURRENT_TRADABILITY")

    def test_wrong_security_name_or_unreviewed_page_does_not_qualify(self):
        with self.assertRaisesRegex(EvidenceError,"URL_SECURITY_MISMATCH"):
            self.reader.metadata(self.base(thscode="688018.SH"),"688018.XSHG",DAY,CAL,self.supplement())
        with self.assertRaisesRegex(EvidenceError,"CONTENT_SECURITY_MISMATCH"):
            self.reader.metadata(self.base(name="其他证券"),S,DAY,CAL,self.supplement())
        with self.assertRaisesRegex(EvidenceError,"EXACT_SENTENCE_NOT_UNIQUE"):
            self.reader.metadata(self.base(),S,DAY,CAL,self.supplement(evidencePage=1))

    def test_raw_hash_source_host_and_unsupported_format_rejected(self):
        for change,error in [({"rawEntitySha256":"0"*64},"RAW_HASH_MISMATCH"),
               ({"url":self.official["url"].replace("static.sse.com.cn","example.com")},"SOURCE_URL_UNSUPPORTED"),
               ({"sourceFormat":"CALLER_KNOWN_TRUE"},"SOURCE_FORMAT_OR_HTTP_UNSUPPORTED"),
               ({"httpStatus":500},"SOURCE_FORMAT_OR_HTTP_UNSUPPORTED")]:
            with self.subTest(change=change),self.assertRaisesRegex(EvidenceError,error):
                self.reader.metadata(self.base(),S,DAY,CAL,self.supplement(**change))

    def test_future_listing_ipo_window_and_calendar_gap_still_rejected(self):
        with self.assertRaisesRegex(EvidenceError,"LISTING_DATE_AFTER_EVALUATION_DAY"):
            self.reader.metadata(self.base(list_date="2027-01-01"),S,DAY,CAL)
        with self.assertRaisesRegex(EvidenceError,"DOCUMENT_AFTER_EVALUATION_DAY"):
            self.reader.metadata(self.base(),S,"2020-08-20",CAL,self.supplement())
        with self.assertRaisesRegex(EvidenceError,"IPO_FIRST_FIVE_DAYS_OR_CALENDAR_GAP"):
            self.reader.metadata(self.base(list_date="2026-10-19"),S,DAY,CAL)
        with self.assertRaisesRegex(EvidenceError,"IPO_FIRST_FIVE_DAYS_OR_CALENDAR_GAP"):
            self.reader.metadata(self.base(),S,DAY,[DAY],self.supplement())

    def test_historical_listing_does_not_override_unknown_or_ended_status(self):
        with self.assertRaisesRegex(EvidenceError,"LISTING_END_STATUS_UNKNOWN_OR_UNSUPPORTED"):
            self.reader.metadata(self.base(end_date="2026-10-21"),S,DAY,CAL,self.supplement())
        ref=self.base();record=json.loads(Path(ref["path"]).read_text());record["result"]["structuredContent"]["data"]["item"][0].pop("last_trade_date")
        with self.assertRaisesRegex(EvidenceError,"LISTING_END_STATUS_UNKNOWN_OR_UNSUPPORTED"):
            self.reader.metadata(self.write("unknown_status.json",record),S,DAY,CAL,self.supplement())
        with self.assertRaisesRegex(EvidenceError,"LISTING_DATE_SOURCES_CONFLICT"):
            self.reader.metadata(self.base(list_date="2020-08-27"),S,DAY,CAL,self.supplement())

    def test_old_quote_suspension_and_risk_state_remain_independent_gates(self):
        self.reader.metadata(self.base(),S,DAY,CAL,self.supplement())
        for change,error in [({"source_time":"2026-10-21T15:00:00+08:00"},"QUOTE_SOURCE_CLOCK_NOT_QUALIFIED"),
               ({"is_st":1},"SOURCE_SPECIAL_STATUS_UNSUPPORTED"),({"is_paused":1},"SOURCE_SUSPENDED"),
               ({"is_st":None},"QUOTE_SECURITY_STATUS_FIELDS_MISSING")]:
            row=dict(ts_code="688017.SH",source_time=DAY+"T10:39:59+08:00",is_st=0,is_paused=0,
                     high_limit=12.,low_limit=8.,pre_close=10.,close=10.,bid_price1=9.99,ask_price1=10.)
            row.update(change)
            rec=dict(url="https://api.zizizaizai.com/v3/market/kline/realtime",httpStatus=200,completedAt=DAY+"T10:40:00+08:00",
                     response=dict(code=200,data=dict(list=[row])))
            with self.subTest(change=change),self.assertRaisesRegex(EvidenceError,error):
                self.reader.quote(self.write("quote.json",rec),S,self.reader.wall)

    def test_newly_obtained_old_document_cannot_be_backdated(self):
        returned=self.reader.metadata(self.base(),S,DAY,CAL,self.supplement())
        self.assertGreater(returned,dt(DAY+"T10:14:00+08:00"))
        self.reader=ReceiptReader(dt(DAY+"T10:20:00+08:00"))
        with self.assertRaisesRegex(EvidenceError,"FUTURE_RECEIPT_REJECTED"):
            self.reader.metadata(self.base(),S,DAY,CAL,self.supplement())
        self.reader=ReceiptReader(dt(DAY+"T10:40:00+08:00"))
        with self.assertRaisesRegex(EvidenceError,"RECEIPT_BEFORE_DOCUMENT_DATE"):
            self.reader.metadata(self.base(),S,DAY,CAL,self.supplement(completedAt="2020-08-28T10:00:00+08:00"))


if __name__=="__main__":unittest.main(verbosity=2)
