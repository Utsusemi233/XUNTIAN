"""New XLSX listing/metadata integration checks. No orders or account I/O."""
from datetime import datetime
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
RUN = Path(__file__).resolve().parent
sys.path.insert(0, str(RUN / "candidate-v2.1-szse-listing/engine/src"))
from paperlab import listing_evidence as listing, storage
from paperlab.forward import ReceiptReader

RECORD = json.loads((RUN / "listing_001309_szse_xlsx.json").read_bytes())
OBTAINED = datetime.fromisoformat(RECORD["completedAt"])


def memory_xlsx(duplicate=False, wrong_header=False):
    """Explicit parser-only artificial XML; no source receipt is created."""
    def cell(col, row, value):
        return '<c r="'+col+str(row)+'" t="inlineStr"><is><t>'+value+'</t></is></c>'
    def row(number, values):
        return '<row r="'+str(number)+'">'+''.join(cell(col, number, value) for col, value in zip(('E','F','G'), values))+'</row>'
    header = ('CODE' if wrong_header else 'A股代码', 'A股简称', 'A股上市日期')
    body = row(1, header) + row(2, ('001309', 'SYNTHETIC_ONLY', '2001-01-01'))
    if duplicate:
        body += row(3, ('001309', 'SYNTHETIC_ONLY', '2001-01-01'))
    xml = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+body+'</sheetData></worksheet>'
    out = BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('xl/worksheets/sheet1.xml', xml.encode('utf-8'))
    return out.getvalue()


class ListingChecks(unittest.TestCase):
    def call(self, record=None, name="德明利", day="2026-10-23"):
        return listing.official_listing(record or RECORD, "001309.SZ", name, day, OBTAINED)

    def test_01_actual_exchange_row_is_reparsed(self):
        facts = self.call()
        self.assertEqual(facts['listingDate'], '2022-07-01')
        self.assertEqual(facts['sourceRow'], 480)
        self.assertEqual(facts['name'], '德明利')
        self.assertEqual(facts['policy'], 'SZSE_A_LIST_XLSX_V1')
        self.assertIn('NOT_CURRENT_TRADABILITY', facts['scope'])

    def test_02_real_calendar_metadata_and_supplement_loader(self):
        reader = ReceiptReader(datetime.now(OBTAINED.tzinfo))
        cal = json.loads((RUN / 'calendar_receipt.json').read_bytes())['calendarReceipt']
        meta = json.loads((RUN / 'metadata_receipt.json').read_bytes())['metadataReceipt']
        path = RUN / 'listing_001309_szse_xlsx.json'
        ref = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        days, _ = reader.calendar(cal, '2026-10-23')
        at = reader.metadata(meta, '001309.XSHE', '2026-10-23', days, ref)
        self.assertEqual(at, OBTAINED)
        self.assertEqual(reader.used[-1]['codec'], 'SZSE_A_LISTING_XLSX')

    def test_03_wrong_or_duplicate_report_query_rejected(self):
        for suffix in ('&TABKEY=tab2', '&SHOWTYPE=xlsx'):
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, 'SOURCE_URL_UNSUPPORTED'):
                self.call(dict(RECORD, url=RECORD['url']+suffix))

    def test_04_wrong_raw_hash_rejected(self):
        ref = dict(RECORD['rawResponseFile'], sha256='0'*64)
        with self.assertRaisesRegex(ValueError, 'RAW_HASH_MISMATCH'):
            self.call(dict(RECORD, rawResponseFile=ref))

    def test_05_wrong_capture_provenance_hash_rejected(self):
        ref = dict(RECORD['provenanceCapture'], sha256='0'*64)
        with self.assertRaisesRegex(ValueError, 'RAW_HASH_MISMATCH'):
            self.call(dict(RECORD, provenanceCapture=ref))

    def test_06_wrong_security_name_rejected(self):
        with self.assertRaisesRegex(ValueError, 'CONTENT_SECURITY_MISMATCH'):
            self.call(name='SYNTHETIC_WRONG_NAME')

    def test_07_listing_later_than_evaluation_rejected(self):
        with self.assertRaisesRegex(ValueError, 'LISTING_DATE_AFTER_EVALUATION_OR_CAPTURE_DAY'):
            self.call(day='2021-01-01')

    def test_08_duplicate_security_rows_rejected(self):
        with self.assertRaisesRegex(ValueError, 'SECURITY_NOT_UNIQUE'):
            listing._szse_xlsx_listing_row(memory_xlsx(duplicate=True), '001309.SZ', 'SYNTHETIC_ONLY')

    def test_09_wrong_headers_rejected(self):
        with self.assertRaisesRegex(ValueError, 'COLUMNS_UNSUPPORTED'):
            listing._szse_xlsx_listing_row(memory_xlsx(wrong_header=True), '001309.SZ', 'SYNTHETIC_ONLY')


if __name__ == '__main__':
    attempts = []
    def deny_account(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('NO_ACCOUNT_OPERATION_IN_LISTING_CHECKS')
    with patch.object(storage.AccountStore, '__init__', deny_account):
        suite = (unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:], ListingChecks)
                 if len(sys.argv)>1 else unittest.defaultTestLoader.loadTestsFromTestCase(ListingChecks))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    receipt = {'schema': 'NEW_XLSX_LISTING_INTEGRATION_CHECKS_V1', 'casesRun': result.testsRun,
               'failures': len(result.failures), 'errors': len(result.errors), 'passed': result.wasSuccessful(),
               'networkRequestsDuringChecks': 0, 'accountOperationAttempts': len(attempts),
               'syntheticInputs': 'Only parser ambiguity/header cases; no source receipt or trading input created',
               'realInputs': 'Existing exchange XLSX and its original capture; newly obtained calendar/metadata; no raw prices'}
    filename = ('listing_checks_'+datetime.now().strftime('%Y%m%dT%H%M%S%f')+'.json'
                if len(sys.argv)>1 else 'listing_checks.json')
    with (RUN / filename).open('x', encoding='utf-8', newline='\n') as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2)
    print(json.dumps(receipt, ensure_ascii=False))
    sys.exit(0 if result.wasSuccessful() and not attempts else 1)
