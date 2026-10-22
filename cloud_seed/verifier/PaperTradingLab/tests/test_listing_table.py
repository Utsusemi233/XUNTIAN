"""Actual captured SZSE listing-table fixture; pure functions, no accounts/API.

Invalid variants are temporary bytes/JSON, never original vendor evidence.
"""
import copy
import json
import re
import tempfile
import unittest
from pathlib import Path

from paperlab.forward import ReceiptReader,EvidenceError
from paperlab.listing_evidence import szse_new_listings
from paperlab.replay import dt
from paperlab.storage import digest

ROOT=Path(__file__).resolve().parents[1]
DAY="2026-10-22"
CAL=["2026-10-12","2026-10-13","2026-10-14","2026-10-15","2026-10-16","2026-10-19","2026-10-20","2026-10-21",DAY]


class SZSETableTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        ref=json.loads((ROOT/"data/source_evidence_20261022/listing_301666_fixture_ref.json").read_text(encoding="utf-8"))
        raw=Path(ref["path"]).read_bytes();self.assertEqual(digest(raw),ref["sha256"])
        self.record=json.loads(raw);self.obtained=dt(self.record["completedAt"])

    def tearDown(self):self.tmp.cleanup()

    def parse(self,rec=None,code="301666.SZ",name="大普微-UW",day=DAY,obtained=None):
        return szse_new_listings(rec or self.record,code,name,day,obtained or self.obtained)

    def variant(self,transform):
        rec=copy.deepcopy(self.record);raw=Path(rec["rawResponseFile"]["path"]).read_bytes()
        changed=transform(raw.decode("gb18030")).encode("gb18030");file=self.root/"changed.html";file.write_bytes(changed)
        rec.update(rawResponseFile=dict(path=str(file),sha256=digest(changed)),rawEntitySha256=digest(changed));return rec

    def write(self,name,value):
        file=self.root/name;file.write_text(json.dumps(value,ensure_ascii=False),encoding="utf-8")
        return dict(path=str(file),sha256=digest(file.read_bytes()))

    def test_real_table_binds_full_uw_name_date_and_code(self):
        facts=self.parse()
        self.assertEqual((facts["code"],facts["name"],facts["sourceDisplayName"],facts["listingDate"]),
                         ("301666.SZ","大普微-UW","N大普微-UW","2026-04-16"))
        self.assertEqual(facts["parserEncoding"],"gb18030")
        self.assertEqual(facts["nameBinding"],"EXACT_N_PREFIX_IN_FIRST_LISTING_DAY_TABLE")

    def test_wrong_code_or_stripped_changed_suffix_is_not_accepted(self):
        with self.assertRaisesRegex(ValueError,"SECURITY_NOT_UNIQUE"):self.parse(code="301667.SZ")
        for name in ["大普微","大普微-W","ST大普微-UW","其他证券"]:
            with self.subTest(name=name),self.assertRaisesRegex(ValueError,"CONTENT_SECURITY_MISMATCH"):self.parse(name=name)

    def test_hash_host_caption_and_column_binding(self):
        with self.assertRaisesRegex(ValueError,"RAW_HASH_MISMATCH"):self.parse(dict(self.record,rawEntitySha256="0"*64))
        with self.assertRaisesRegex(ValueError,"SOURCE_URL_UNSUPPORTED"):
            self.parse(dict(self.record,url=self.record["url"].replace("docs.static.szse.cn","example.com")))
        with self.assertRaisesRegex(ValueError,"CAPTION_UNSUPPORTED"):self.parse(self.variant(lambda x:x.replace("NEWLY LISTED SECURITIES","OTHER SECURITIES")))
        with self.assertRaisesRegex(ValueError,"COLUMNS_UNSUPPORTED"):self.parse(self.variant(lambda x:x.replace("上市日期","未知日期")))

    def test_duplicate_security_and_changed_month_rejected(self):
        def duplicate(text):
            row=next(m.group(0) for m in re.finditer(r"<tr>.*?</tr>",text,re.S) if "301666" in m.group(0))
            return text.replace(row,row+row)
        with self.assertRaisesRegex(ValueError,"SECURITY_NOT_UNIQUE"):self.parse(self.variant(duplicate))
        with self.assertRaisesRegex(ValueError,"MONTH_MISMATCH"):self.parse(self.variant(lambda x:x.replace("2026.04","2026.05")))

    def test_future_document_listing_or_backdated_obtaining_time_rejected(self):
        with self.assertRaisesRegex(ValueError,"DOCUMENT_AFTER_EVALUATION_DAY"):self.parse(day="2026-04-16")
        with self.assertRaisesRegex(ValueError,"RECEIPT_BEFORE_DOCUMENT_DATE"):self.parse(obtained=dt("2026-04-16T10:00:00+08:00"))
        rec=self.variant(lambda x:x.replace("2026/04/16","2027/04/16").replace("2026.04","2027.04"))
        with self.assertRaisesRegex(ValueError,"LISTING_DATE_AFTER"):self.parse(rec)

    def test_metadata_null_preserved_and_current_qualification_not_waived(self):
        row=dict(thscode="301666.SZ",name="大普微-UW",asset_type="a-share",currency="CNY",exchange="SZ",list_date=None,end_date=None,last_trade_date=None)
        record=dict(provider="fuyao-meta",tool="get_meta_tickers_search",completedAt=DAY+"T14:00:00+08:00",result=dict(structuredContent=dict(code=0,data=dict(item=[row]))))
        base=self.write("base.json",record);before=Path(base["path"]).read_bytes();supp=self.write("supp.json",self.record)
        reader=ReceiptReader(dt(DAY+"T14:30:00+08:00"))
        with self.assertRaisesRegex(EvidenceError,"LISTING_DATE_MISSING"):reader.metadata(base,"301666.XSHE",DAY,CAL)
        received=reader.metadata(base,"301666.XSHE",DAY,CAL,supp)
        self.assertEqual(received,self.obtained);self.assertEqual(Path(base["path"]).read_bytes(),before)
        with self.assertRaisesRegex(EvidenceError,"IPO_FIRST_FIVE_DAYS_OR_CALENDAR_GAP"):reader.metadata(base,"301666.XSHE",DAY,[DAY],supp)
        row.pop("end_date");unknown=self.write("unknown.json",record)
        with self.assertRaisesRegex(EvidenceError,"LISTING_END_STATUS_UNKNOWN"):reader.metadata(unknown,"301666.XSHE",DAY,CAL,supp)


if __name__=="__main__":unittest.main(verbosity=2)
