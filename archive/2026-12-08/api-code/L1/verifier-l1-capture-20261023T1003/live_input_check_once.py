"""One source-readiness check through the existing finite capture API; no orders."""
import datetime
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path("E:/XUNTIAN/workspace")
RUN = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "private/runtime/PaperTradingLab/src"))
from paperlab import capture, source_contracts
from paperlab.forward import ReceiptReader

TZ = datetime.timezone(datetime.timedelta(hours=8))
def wall():
    return datetime.datetime.now(TZ)

account = (ROOT / "private/runtime/PaperTradingLab/data/accounts/paper_cny_10000000_v1").resolve()
account_attempts = []
def audit(event, args):
    if event != "open" or not isinstance(args[0], (str, bytes, os.PathLike)):
        return
    path = Path(os.fsdecode(args[0])).resolve()
    if path == account or path.is_relative_to(account):
        account_attempts.append(event)
        raise RuntimeError("NO_ACCOUNT_IO_IN_LIVE_SOURCE_CHECK")
sys.addaudithook(audit)

result = {"schema": "ONE_FINITE_LIVE_L1_INPUT_READINESS_V1", "startedAt": wall().isoformat(),
          "symbol": "001309.XSHE", "newOrders": 0, "accountMethodsCalled": [],
          "purpose": "Current input interoperability, not R006 replay/late acceptance or a prediction score"}
group = None
try:
    calendar = json.loads((RUN / "calendar_receipt.json").read_bytes())["calendarReceipt"]
    metadata = json.loads((RUN / "metadata_receipt.json").read_bytes())["metadataReceipt"]
    path = RUN / "listing_001309_szse_xlsx.json"
    supplement = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    reader = ReceiptReader(wall())
    days, _ = reader.calendar(calendar, "2026-10-23")
    reader.metadata(metadata, "001309.XSHE", "2026-10-23", days, supplement)
    group = capture.capture_once("001309.XSHE", wall().isoformat(), RUN / "live_l1_capture", "l1")
    if not group["receiptGroupComplete"]:
        raise ValueError("CAPTURE_GROUP_INCOMPLETE_NO_RETRY")
    reader = ReceiptReader(wall())
    row, _, _ = reader.quote(group["quoteReceipt"], "001309.XSHE", reader.wall)
    path = RUN / "candidate-v2.1-szse-listing/future_l1.py"
    spec = importlib.util.spec_from_file_location("_live_input_v21", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    core = module.core()
    ref = group["quoteReceipt"]["book"]
    record, _ = reader.load(ref, "L1_CAPTURE_READINESS")
    raw = source_contracts.raw_entity(record)
    definitions = {name: (ROOT / "private/runtime/PaperTradingLab/data/source_contract_20261022" / name).read_bytes()
                   for name in core.SOURCE_PINS}
    book = core.adapt_sina(Path(ref["path"]).read_bytes(), raw, "001309.XSHE", definitions)
    profile = json.loads((RUN / "owner_profile_v2_1.json").read_bytes())
    checked_at = wall()
    module._Operations._fresh(SimpleNamespace(book=book), checked_at, core.ModelPolicy(**profile["executionModel"]["policy"]))
    result.update(result="LIVE_STATIC_AND_L1_INPUTS_ACCEPTED_NO_ORDER", checkedAt=checked_at.isoformat(),
                  sourceAt=book.source_at.isoformat(), obtainedAt=book.obtained_at.isoformat(),
                  sourceAgeMs=(checked_at-book.source_at).total_seconds()*1000,
                  receiptAgeMs=(checked_at-book.obtained_at).total_seconds()*1000,
                  last=row["close"], bid=str(book.bid), ask=str(book.ask),
                  sourceClockMeaning="PACKET_DISPLAY_CLOCK_NOT_ASSERTED_LAST_TRADE_TIME",
                  references={"calendar": calendar, "metadata": metadata, "listingDate": supplement,
                              "quote": group["quoteReceipt"]})
except Exception as exc:
    result.update(result="LIVE_INPUTS_REJECTED_NO_RETRY", errorType=type(exc).__name__, reason=str(exc)[:250])
finally:
    result.update(completedAt=wall().isoformat(), accountIoAttempts=account_attempts,
                  sourceCapture=group, retries=0,
                  boundary="No stage/observe/restore/value/matching; accepted input is not an order authorization or fill")
    target = RUN / "live_input_readiness_receipt.json"
    with target.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in result.items() if k not in ("sourceCapture", "references")}, ensure_ascii=False))
