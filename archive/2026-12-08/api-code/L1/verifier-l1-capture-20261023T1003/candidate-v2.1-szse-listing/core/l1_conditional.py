"""Pure raw-book adaptation and conditional L1 arithmetic, future models only.

No imports of PaperLab, I/O, clock sampling, orders, account or network methods.
MODEL_MATCH_ASSUMPTION is a research result, never an actual execution receipt.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
import hashlib
import json
import re
import unicodedata

TZ = timezone(timedelta(hours=8))
MODEL = "RAW_SINA_L1_FIXED_SMALL_CAP_ADVERSE_TICK_RESEARCH_V1"
SOURCE_PINS = {
    "sina_stock.js": "13d48344ae5612ab4601876552c067bde0a246f56073a347121154af2a3632cb",
    "sina_sdk.js": "804645b741da7969c3f4fb1a4f5f9608d50b312f8efb1a6523d389441eae40b6",
    "sina_quote_page.html": "08152899a8e3818802cb86ce7a3d2c902cccf9221627b3f2f6b317a796b28b7a",
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def moment(value):
    if not isinstance(value, str):
        raise ValueError("AWARE_TIMESTAMP_STRING_REQUIRED")
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("AWARE_TIMESTAMP_REQUIRED")
    return at.astimezone(TZ)


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError("EXACT_DECIMAL_STRING_OR_INTEGER_REQUIRED")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("FINITE_NUMBER_REQUIRED") from exc
    if not result.is_finite():
        raise ValueError("FINITE_NUMBER_REQUIRED")
    return result


def session(at):
    t = at.strftime("%H:%M:%S")
    if "09:30:00" <= t < "11:30:00":
        return at.date(), "AM"
    if "13:00:00" <= t < "14:57:00":
        return at.date(), "PM"
    return None


@dataclass(frozen=True)
class BookEvidence:
    symbol: str
    name: str
    bid: Decimal
    ask: Decimal
    bid_size_raw: int | None
    ask_size_raw: int | None
    source_at: datetime
    capture_started_at: datetime
    obtained_at: datetime
    source_state: str
    raw_sha256: str
    capture_receipt_sha256: str
    evidence_mode: str


@dataclass(frozen=True)
class ModelPolicy:
    """Explicit simulation choices; none are provider liquidity guarantees."""
    latency_ms: int = 1000
    max_source_age_ms: int = 5000
    max_receipt_age_ms: int = 2000
    adverse_slippage_bps: str = "5"
    tick_cny: str = "0.01"
    # Fixed pilot cap, not a vendor quantity/depth statement or account limit.
    quantity_cap: int = 100
    gross_notional_cap_cny: str = "25000"
    capacity_policy: str = "FIXED_SMALL_CAP_UNOBSERVED_CAPACITY_ASSUMPTION"
    source_clock_policy: str = "CN_DISPLAY_CLOCK_UTC_PLUS_08_EXPLICIT_MODEL_CONVENTION"

    def check(self):
        for value in (self.latency_ms, self.max_source_age_ms, self.max_receipt_age_ms):
            if type(value) is not int or value <= 0:
                raise ValueError("POSITIVE_INTEGER_TIMING_POLICY_REQUIRED")
        if self.quantity_cap != 100 or type(self.quantity_cap) is not int or number(self.gross_notional_cap_cny) != Decimal("25000"):
            raise ValueError("FIXED_V1_SMALL_CAP_REQUIRED")
        if not Decimal("0") <= number(self.adverse_slippage_bps) <= Decimal("100") or number(self.tick_cny) != Decimal("0.01"):
            raise ValueError("V1_ADVERSE_TICK_POLICY_INVALID")
        if self.capacity_policy != "FIXED_SMALL_CAP_UNOBSERVED_CAPACITY_ASSUMPTION" or self.source_clock_policy != "CN_DISPLAY_CLOCK_UTC_PLUS_08_EXPLICIT_MODEL_CONVENTION":
            raise ValueError("EXPLICIT_MODEL_CONVENTION_REQUIRED_NOT_VERIFIED_FLAG")


def adapt_sina(capture_receipt_bytes, raw_bytes, expected_symbol, source_definition_bytes):
    """Verify byte bindings and source mappings; no caller known/verified gate.

    The timestamp is the raw packet's date/time, not a last-trade assertion.
    Depth counts remain raw counts; they are not certified executable shares.
    """
    if type(source_definition_bytes) is not dict or set(source_definition_bytes) != set(SOURCE_PINS):
        raise ValueError("PINNED_ARCHIVED_SOURCE_DEFINITIONS_REQUIRED")
    if any(type(source_definition_bytes[k]) is not bytes or sha(source_definition_bytes[k]) != v for k, v in SOURCE_PINS.items()):
        raise ValueError("SOURCE_DEFINITION_PIN_MISMATCH")
    if type(capture_receipt_bytes) is not bytes or type(raw_bytes) is not bytes or len(raw_bytes) > 2_000_000:
        raise ValueError("BOUNDED_ACTUAL_BYTES_REQUIRED")
    record = json.loads(capture_receipt_bytes.decode("utf-8-sig"))
    match = re.fullmatch(r"(\d{6})\.(XSHG|XSHE)", expected_symbol)
    if not match:
        raise ValueError("EXPLICIT_SH_SZ_SYMBOL_REQUIRED_NOT_SECURITY_QUALIFICATION")
    code = ("sh" if match[2] == "XSHG" else "sz") + match[1]
    endpoint = "https://hq.sinajs.cn/list=" + code
    request = record.get("request", {})
    if (record.get("url") != endpoint or request.get("method") != "GET" or
        request.get("endpoint") != endpoint or request.get("query") != {} or
        record.get("httpStatus") != 200 or record.get("errorType") or record.get("error")):
        raise ValueError("EXACT_SUCCESSFUL_CAPTURE_IDENTITY_REQUIRED")
    raw_hash = sha(raw_bytes)
    ref = record.get("rawResponseFile", {})
    if type(ref) is not dict or set(ref) != {"path", "sha256"} or ref["sha256"] != raw_hash or record.get("rawEntitySha256") != raw_hash:
        raise ValueError("RAW_ENTITY_AND_CAPTURE_HASH_BINDING_REQUIRED")
    start, received = moment(record["startedAt"]), moment(record["completedAt"])
    if start > received:
        raise ValueError("CAPTURE_CLOCK_REVERSED")
    raw = raw_bytes.decode("gb18030")
    parsed = re.fullmatch(r'\s*var hq_str_' + re.escape(code) + r'="([^"\r\n]*)";\s*', raw)
    if not parsed:
        raise ValueError("EXACT_SINA_RAW_SYMBOL_REQUIRED")
    fields = parsed[1].split(",")
    if len(fields) < 33:
        raise ValueError("SOURCE_FIELD_COUNT_UNSUPPORTED")
    name = unicodedata.normalize("NFKC", fields[0]).replace(" ", "")
    # Restricted normal-name/state subset, not complete instrument eligibility.
    if not name or re.match(r"^(?:XD|XR|DR|N|C|S?\*?ST)", name, re.I) or "退" in name or fields[32] != "00":
        raise ValueError("SPECIAL_NAME_OR_NON_NORMAL_STATE_UNSUPPORTED")
    source = datetime.strptime(fields[30] + " " + fields[31], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    if source > received:
        raise ValueError("PACKET_SOURCE_CLOCK_AFTER_RECEIPT")
    def raw_price(index):
        if not re.fullmatch(r"\d+(?:\.\d+)?", fields[index]):
            raise ValueError("RAW_PRICE_REQUIRED")
        return number(fields[index])
    bid, ask = raw_price(11), raw_price(21)
    # SDK buy/sell aliases and stock.js first displayed levels belong to the
    # same raw entity. This rejects inconsistency; it certifies no last/close.
    if (bid, ask) != (raw_price(6), raw_price(7)):
        raise ValueError("INCONSISTENT_SAME_PACKET_L1_ALIASES")
    def depth(index):
        value = fields[index]
        if value in ("", "--"):
            return None
        if not re.fullmatch(r"\d+", value):
            raise ValueError("NONNEGATIVE_RAW_DEPTH_COUNT_REQUIRED")
        return int(value)
    mode = "SYNTHETIC_OFFLINE_ONLY" if record.get("classification") == "SYNTHETIC" else "CAPTURE_HASH_BOUND_NOT_VENDOR_SIGNATURE"
    return BookEvidence(expected_symbol, name, bid, ask, depth(10), depth(20), source, start, received, fields[32], raw_hash, sha(capture_receipt_bytes), mode)


def conditional_match(book, *, side, quantity, limit_price_cny, staged_at, expires_at, simulated_decision_at, policy):
    """Pure hypothetical arithmetic. Does not create or execute an order.

    Real time samples, rules, fees, cash/T+1 and unique consumption of this
    evidence are responsibilities of a separately frozen future integration.
    """
    if type(book) is not BookEvidence or type(policy) is not ModelPolicy:
        raise ValueError("TYPED_BOOK_AND_MODEL_POLICY_REQUIRED")
    policy.check()
    if side not in ("BUY", "SELL") or type(quantity) is not int or quantity <= 0 or quantity % 100:
        raise ValueError("EXPLICIT_SIDE_AND_POSITIVE_HUNDRED_SHARE_CASE_REQUIRED")
    limit = number(limit_price_cny)
    if limit <= 0:
        raise ValueError("POSITIVE_LIMIT_REQUIRED")
    staged, expiry, decision = moment(staged_at), moment(expires_at), moment(simulated_decision_at)
    if expiry <= staged:
        raise ValueError("EXPIRY_MUST_FOLLOW_STAGE")
    result = {"model": MODEL, "status": "NO_CONDITIONAL_MATCH", "reason": None,
              "evidenceMode": book.evidence_mode, "rawSHA256": book.raw_sha256,
              "captureReceiptSHA256": book.capture_receipt_sha256,
              "sourceClockMeaning": "RAW_PACKET_DISPLAY_CLOCK_NOT_ASSERTED_LAST_TRADE_OR_QUEUE_EVENT",
              "sourceClockPolicy": policy.source_clock_policy,
              "depth": {"bidRaw": book.bid_size_raw, "askRaw": book.ask_size_raw, "unit": "UNVERIFIED_RAW_COUNT", "usedAsActualFillCapacity": False},
              "capacityAssumption": policy.capacity_policy, "realTradeOrQueueCapacityClaim": False,
              "accountOrWriterBound": False, "simulatedDecisionAt": decision.isoformat()}
    def reject(reason):
        result["reason"] = reason
        return result
    ready = staged + timedelta(milliseconds=policy.latency_ms)
    if min(book.source_at, book.capture_started_at) < ready:
        return reject("SOURCE_OR_CAPTURE_NOT_AFTER_STAGE_PLUS_LATENCY")
    if not book.source_at <= book.obtained_at <= decision or decision >= expiry:
        return reject("EVIDENCE_AFTER_DECISION_OR_EXPIRED_CASE")
    if session(book.source_at) is None or len({session(x) for x in (book.source_at, book.capture_started_at, book.obtained_at, decision)}) != 1:
        return reject("SAME_CONTINUOUS_SESSION_REQUIRED")
    if decision-book.source_at > timedelta(milliseconds=policy.max_source_age_ms) or decision-book.obtained_at > timedelta(milliseconds=policy.max_receipt_age_ms):
        return reject("STALE_AT_SIMULATED_DECISION")
    if not Decimal("0") < book.bid < book.ask:
        return reject("POSITIVE_NON_LOCKED_NON_CROSSED_BOOK_REQUIRED")
    raw_size = book.ask_size_raw if side == "BUY" else book.bid_size_raw
    if raw_size is None or raw_size <= 0:
        return reject("NO_OBSERVED_OPPOSITE_SIZE_PRESENCE")
    if quantity > policy.quantity_cap:
        return reject("FIXED_ASSUMED_QUANTITY_CAP_EXCEEDED")
    touch = book.ask if side == "BUY" else book.bid
    multiplier = Decimal("1") + number(policy.adverse_slippage_bps)/Decimal("10000")*(1 if side == "BUY" else -1)
    tick = number(policy.tick_cny)
    price = (touch*multiplier/tick).quantize(Decimal("1"), rounding=ROUND_CEILING if side == "BUY" else ROUND_FLOOR)*tick
    if (side == "BUY" and price > limit) or (side == "SELL" and price < limit):
        return reject("ADVERSE_TICK_PRICE_NOT_WITHIN_LIMIT")
    if price*quantity > number(policy.gross_notional_cap_cny):
        return reject("FIXED_ASSUMED_NOTIONAL_CAP_EXCEEDED")
    result.update(status="MODEL_MATCH_ASSUMPTION", reason="OPPOSITE_L1_TOUCH_PLUS_DECLARED_ADVERSE_TICK_AND_CAPACITY_ASSUMPTIONS",
                  hypotheticalPriceCny=str(price), hypotheticalQuantity=quantity, touchPriceCny=str(touch),
                  sourceAt=book.source_at.isoformat(), obtainedAt=book.obtained_at.isoformat(),
                  sourcePriceBasis="RAW_CURRENT_DISPLAYED_BOOK_PRICE_NO_OHLC_OR_ADJUSTMENT_TRANSFORM",
                  remainingForAnyFutureExecution=["new independently frozen plan/model", "ordinary CNY A-share/calendar/actions/bands/cage rules", "fees/cash/inventory/T+1", "actual monotone decision clock and unique evidence consumption", "original writer binding and ACK"])
    return result


def evaluate_capture(capture_receipt_bytes, raw_bytes, expected_symbol, source_definition_bytes, *, side, quantity, limit_price_cny, staged_at, expires_at, simulated_decision_at, policy):
    """Recommended pure entry: always decode/bind raw bytes before arithmetic."""
    book = adapt_sina(capture_receipt_bytes, raw_bytes, expected_symbol, source_definition_bytes)
    return conditional_match(book, side=side, quantity=quantity, limit_price_cny=limit_price_cny,
                             staged_at=staged_at, expires_at=expires_at,
                             simulated_decision_at=simulated_decision_at, policy=policy)


if __name__ == "__main__":
    print(json.dumps({"status": "UNBOUND_PURE_RESEARCH_MODEL", "model": MODEL, "networkCalls": 0, "accountActions": 0, "newPlanOrOrderCreated": False}))
