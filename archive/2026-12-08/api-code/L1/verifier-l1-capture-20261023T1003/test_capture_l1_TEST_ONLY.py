"""New capture interoperability checks: fake HTTP, no accounts or market data."""
import contextlib
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path("E:/XUNTIAN/workspace")
RUN = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "private/runtime/PaperTradingLab/src"))
from paperlab import capture, storage

OBSERVED = []
ACCOUNT_CALLS = []


def deny_account(*args, **kwargs):
    ACCOUNT_CALLS.append("attempted")
    raise AssertionError("ACCOUNT_OPERATION_FORBIDDEN_IN_CAPTURE_CHECK")


class Clock:
    def __init__(self):
        self.at = datetime.fromisoformat("2001-01-01T10:00:00+08:00")
        self.sleeps = []

    def now(self):
        return self.at.isoformat()

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.at += timedelta(seconds=seconds)


class Response:
    status = 200

    def __init__(self, raw, clock):
        self.raw, self.clock = raw, clock

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit):
        self.clock.at += timedelta(milliseconds=50)
        return self.raw[:limit]


class Opener:
    def __init__(self, clock, fail=None):
        self.clock, self.fail, self.calls = clock, fail, []

    def open(self, request, timeout):
        url = request.full_url
        name = "book" if "hq.sinajs.cn" in url else "minute" if "/minute/" in url else "bands"
        self.calls.append({"kind": name, "timeout": timeout})
        if self.fail == "rate" and name == "bands":
            raise urllib.error.HTTPError(url, 429, "TEST_ONLY", {}, None)
        if self.fail == "book" and name == "book":
            raise ConnectionResetError("TEST_ONLY_OFFLINE_EXCEPTION")
        if self.fail == "json" and name == "bands":
            raw = b"TEST_ONLY_INVALID_JSON"
        elif name == "book":
            raw = b'var hq_str_sz001309="SYNTHETIC_CAPTURE_ONLY";'
        else:
            raw = json.dumps({"testOnly": True, "list": []}).encode()
        return Response(raw, self.clock)


@contextlib.contextmanager
def fixture(test_id, fail=None):
    base = RUN / "TEST_ONLY_inputs" / test_id
    base.mkdir(parents=True, exist_ok=False)
    clock = Clock()
    opener = Opener(clock, fail)
    real_write = capture.write_json

    def marked_write(path, value):
        # No generated test receipt may be mistaken for a production input.
        value = dict(value, classification="SYNTHETIC", testOnly=True)
        real_write(path, value)

    with patch.object(capture.urllib.request, "build_opener", return_value=opener), \
         patch.object(capture, "now", clock.now), \
         patch.object(capture.time, "sleep", clock.sleep), \
         patch.object(capture, "write_json", marked_write), \
         patch.object(storage.AccountStore, "__init__", deny_account):
        yield base, clock, opener
    OBSERVED.append({"case": test_id, "calls": opener.calls, "fakeSleeps": clock.sleeps,
                     "fixtureRoot": str(base), "networkPerformed": False})


class CaptureL1Checks(unittest.TestCase):
    def call(self, base, kind="l1"):
        return capture.capture_once("001309.XSHE", "2001-01-01T10:00:00+08:00", base / "output", kind)

    def test_01_l1_bands_before_book_no_post_book_delay(self):
        with fixture(self._testMethodName) as (base, clock, opener):
            result = self.call(base)
            self.assertEqual([c["kind"] for c in opener.calls], ["bands", "book"])
            self.assertEqual([c["timeout"] for c in opener.calls], [12, 12])
            self.assertEqual(clock.sleeps, [2.1])
            book = json.loads(Path(result["quoteReceipt"]["book"]["path"]).read_bytes())
            self.assertEqual(datetime.fromisoformat(book["completedAt"]), clock.at)
            self.assertTrue(result["receiptGroupComplete"])
            self.assertEqual(result["sourceQualification"], "NOT_EVALUATED")
            self.assertFalse(result["minuteRequested"])
            self.assertNotIn("observationEntrySkeleton", result)

    def test_02_receipt_and_raw_sha_bindings(self):
        with fixture(self._testMethodName) as (base, clock, opener):
            result = self.call(base)
            self.assertEqual(set(result["quoteReceipt"]), {"book", "bands"})
            for ref in result["quoteReceipt"].values():
                data = Path(ref["path"]).read_bytes()
                self.assertEqual(hashlib.sha256(data).hexdigest(), ref["sha256"])
                receipt = json.loads(data)
                self.assertTrue(receipt["testOnly"])
                self.assertEqual(receipt["classification"], "SYNTHETIC")
                raw_ref = receipt["rawResponseFile"]
                raw_hash = hashlib.sha256(Path(raw_ref["path"]).read_bytes()).hexdigest()
                self.assertEqual(raw_hash, raw_ref["sha256"])
                self.assertEqual(raw_hash, receipt["rawEntitySha256"])
            self.assertFalse(result["accountTouched"])
            self.assertFalse(result["executionAttempted"])

    def test_03_rate_limit_stops_before_book_without_retry(self):
        with fixture(self._testMethodName, "rate") as (base, clock, opener):
            result = self.call(base)
            self.assertEqual([c["kind"] for c in opener.calls], ["bands"])
            self.assertEqual(clock.sleeps, [])
            self.assertEqual(result["requests"], 1)
            self.assertFalse(result["receiptGroupComplete"])
            self.assertNotIn("quoteReceipt", result)

    def test_04_book_failure_does_not_package_or_retry(self):
        with fixture(self._testMethodName, "book") as (base, clock, opener):
            result = self.call(base)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(result["summaries"][-1]["error"], "ConnectionResetError")
            self.assertFalse(result["receiptGroupComplete"])
            self.assertNotIn("quoteReceipt", result)

    def test_05_invalid_bands_json_is_not_complete(self):
        with fixture(self._testMethodName, "json") as (base, clock, opener):
            result = self.call(base)
            self.assertEqual(len(opener.calls), 2)
            self.assertEqual(result["summaries"][0]["error"], "JSONDecodeError")
            self.assertFalse(result["receiptGroupComplete"])
            self.assertNotIn("quoteReceipt", result)

    def test_06_unknown_kind_has_no_output_side_effect(self):
        with fixture(self._testMethodName) as (base, clock, opener):
            with self.assertRaisesRegex(ValueError, "UNKNOWN_FINITE_CAPTURE_KIND"):
                self.call(base, "unknown")
            self.assertFalse((base / "output").exists())
            self.assertEqual(opener.calls, [])

    def test_07_existing_bundle_order_and_shape_preserved(self):
        with fixture(self._testMethodName) as (base, clock, opener):
            result = self.call(base, "bundle")
            self.assertEqual([c["kind"] for c in opener.calls], ["minute", "book", "bands"])
            self.assertEqual(clock.sleeps, [2.1, 2.1])
            self.assertEqual(result["requests"], 3)
            self.assertIn("observationEntrySkeleton", result)
            self.assertNotIn("quoteReceipt", result)


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CaptureL1Checks))
    receipt = {"schema": "TEST_ONLY_CAPTURE_INTEROPERABILITY_V1", "classification": "SYNTHETIC",
               "testOnly": True, "casesRun": result.testsRun, "failures": len(result.failures),
               "errors": len(result.errors), "passed": result.wasSuccessful(), "newNetworkRequests": 0,
               "accountOperationAttempts": len(ACCOUNT_CALLS), "observed": OBSERVED}
    target = RUN / "TEST_ONLY_capture_checks.json"
    with target.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(receipt, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in receipt.items() if k != "observed"}, ensure_ascii=False))
    sys.exit(0 if result.wasSuccessful() and not ACCOUNT_CALLS else 1)
