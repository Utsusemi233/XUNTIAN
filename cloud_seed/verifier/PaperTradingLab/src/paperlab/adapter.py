"""Read the existing nine-symbol source receipts; never generate missing bars."""
import json
from datetime import datetime, timedelta
from pathlib import Path

from .replay import dt
from .storage import digest, now

SOURCE = Path("E:/Xuntian/Research/2026-10-21_原对象真分钟与末帧差异/九只原生1m全部bar白名单.json")
EXPECTED_SHA256 = "9db676771c4db4400d849e53c650b9ec8e1a0d67e5ce5b64b998b40951b69f18"


def load_existing_minutes(path=SOURCE):
    path = Path(path)
    raw = path.read_bytes()
    if digest(raw) != EXPECTED_SHA256:
        raise ValueError("EXISTING_SOURCE_HASH_CHANGED_REVIEW_REQUIRED")
    data = json.loads(raw.decode("utf-8-sig"))
    loaded_at = now()
    events, coverage = [], []
    for series in data["series"]:
        receipt_path = path.parent / series["response_file"]
        receipt_bytes = receipt_path.read_bytes()
        if digest(receipt_bytes) != series["response_sha256"]:
            raise ValueError("SOURCE_RECEIPT_HASH_MISMATCH")
        receipt = json.loads(receipt_bytes.decode("utf-8-sig"))
        rows = series["source_rows_unfiltered"]
        if rows != receipt["rows"] or len(rows) != receipt["original_row_count"]:
            raise ValueError("SOURCE_ROW_RECONCILIATION_FAILURE")
        symbol = series["code"].replace(".SH", ".XSHG").replace(".SZ", ".XSHE")
        dates = []
        for row in rows:
            if row["code"] != series["code"]:
                raise ValueError("SOURCE_SYMBOL_MISMATCH")
            end = datetime.strptime(row["trade_time"], "%Y%m%d%H%M").replace(tzinfo=dt(loaded_at).tzinfo)
            if end.date().isoformat() != data["requested_date"]:
                raise ValueError("SOURCE_DATE_MISMATCH")
            dates.append(end.isoformat())
            events.append(dict(
                id=symbol + "_" + row["trade_time"], kind="BAR", symbol=symbol,
                startAt=(end-timedelta(minutes=1)).isoformat(), endAt=end.isoformat(),
                sourceOccurredAt=end.isoformat(), historicalAvailableAt=(end+timedelta(seconds=1)).isoformat(),
                actualObtainedAt=loaded_at, originalCaptureCompletedAt=receipt["completed_at"],
                availabilityEvidence="ASSUMED_END_LABEL_PLUS_1_SECOND_NOT_CONTEMPORANEOUS_CAPTURE",
                open=row["open"], high=row["high"], low=row["low"], close=row["close"], volume=row["vol"],
                amount=row["amount"], volumeUnit="UNKNOWN", tradeStatus="UNKNOWN", adjustment="UNKNOWN",
                session="CLOSING_AUCTION_UNSUPPORTED" if end.strftime("%H:%M") > "14:57" else "CONTINUOUS",
                sourceReceiptPath=str(receipt_path), sourceReceiptSha256=series["response_sha256"],
            ))
        if len(set(dates)) != len(dates):
            raise ValueError("DUPLICATE_SOURCE_TIMESTAMP")
        expected = []
        for start in ("09:31", "13:01"):
            first = datetime.fromisoformat(data["requested_date"] + "T" + start + ":00+08:00")
            expected.extend((first + timedelta(minutes=i)).isoformat() for i in range(120))
        coverage.append({"sourceCode": series["code"], "rows": len(rows), "first": min(dates), "last": max(dates),
                         "missingExpectedTimes": sorted(set(expected)-set(dates)),
                         "unexpectedTimes": sorted(set(dates)-set(expected))})
    manifest = {"path": str(path), "sha256": digest(raw), "loadedAt": loaded_at,
                "provider": "existing zzshare source receipts", "day": data["requested_date"],
                "scope": "NINE_PREVIOUSLY_SEEN_SYMBOLS_NOT_ALL_MARKET", "coverage": coverage,
                "events": len(events), "syntheticBarsAdded": 0,
                "gaps": ["Historical bar end-label semantics/one-second availability are replay assumptions",
                         "Original capture occurred after the historical session; not contemporaneous knowledge",
                         "Price adjustment, volume unit, halt status, historical rules/daily bands unverified",
                         "Order acceptance/price cage, IPO/special status and corporate actions unverified",
                         "No opening auction/order book/queue data; closing auction is excluded",
                         "No executable all-market historical universe or exchange calendar adapter"]}
    return events, manifest
