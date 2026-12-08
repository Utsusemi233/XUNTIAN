"""Explicit, finite Tencent day-band research capture; never an execution feed.

Field mapping is from gu.qq.com's own bundle.13362df9.js adaptHS function:
secu_info.price_ceiling=t[47], price_floor=t[48]; secu_quote.utime=ot(t[30]).
The downloaded code is inspected, never imported or executed. This adapter does
not infer NORMAL/ST/suspension status, prescribe cache lifetime or place orders.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import sys

TZ = timezone(timedelta(hours=8))
POLICY = "TENCENT_HS_DAY_BANDS_RESEARCH_V1_20261023"
FRONTEND = "https://st.gtimg.com/quotes/hs-fund/bundle.13362df9.js"
FRONTEND_SHA256 = "58ba2828754c5b5fe2db1a1c7d1c8fb35a4fa2e21c46e4b03b768a235b88db8c"
WORKSPACE = Path(__file__).resolve().parents[1]
SYMBOL = re.compile(r"(?:sh(?:600|601|603|605)\d{3}|sz(?:000|001|002|003)\d{3})", re.ASCII)
FRAME = re.compile(r'\s*v_((?:sh|sz)\d{6})="([^"\r\n]*)";\s*', re.ASCII)
MONEY = re.compile(r"[0-9]+(?:\.[0-9]{1,2})?", re.ASCII)


class SourceError(ValueError):
    pass


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_daily_bands(raw: bytes, symbol: str, observed_at: datetime) -> dict:
    """Validate identity/date/decimal bounds; do not qualify a trade or tick."""
    if not SYMBOL.fullmatch(symbol):
        raise SourceError("ONLY_SH_SZ_MAINBOARD_A_SHARE_SUPPORTED")
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise SourceError("AWARE_OBSERVATION_TIME_REQUIRED")
    observed_at = observed_at.astimezone(TZ)
    if not 0 < len(raw) <= 2_000_000:
        raise SourceError("BODY_SIZE_INVALID")
    try:
        text = raw.decode("gb18030", errors="strict")
    except UnicodeDecodeError as exc:
        raise SourceError("BODY_ENCODING_INVALID") from exc
    match = FRAME.fullmatch(text)
    if not match or match[1] != symbol:
        raise SourceError("SINGLE_MATCHING_QUOTE_FRAME_REQUIRED")
    fields = match[2].split("~")
    if not 83 <= len(fields) <= 128:
        raise SourceError("HS_FIELD_LAYOUT_UNSUPPORTED")
    if fields[0] != ("1" if symbol.startswith("sh") else "51") or fields[2] != symbol[2:]:
        raise SourceError("QUOTE_MARKET_OR_CODE_MISMATCH")
    if fields[61] != "GP-A" or fields[82] != "CNY" or not fields[1].strip():
        raise SourceError("A_SHARE_CNY_IDENTITY_REQUIRED")
    if not re.fullmatch(r"[0-9]{14}", fields[30], re.ASCII):
        raise SourceError("SOURCE_CLOCK_REQUIRED")
    try:
        source_time = datetime.strptime(fields[30], "%Y%m%d%H%M%S").replace(tzinfo=TZ)
    except ValueError as exc:
        raise SourceError("SOURCE_CLOCK_INVALID") from exc
    if source_time.date() != observed_at.date():
        raise SourceError("SOURCE_DAY_DIFFERS_FROM_OBSERVATION_DAY")
    if source_time > observed_at + timedelta(seconds=2):
        raise SourceError("SOURCE_CLOCK_IN_FUTURE")

    def price(index):
        value = fields[index]
        if not MONEY.fullmatch(value) or len(value) > 16 or Decimal(value) <= 0:
            raise SourceError("POSITIVE_CNY_CENT_PRICE_REQUIRED_AT_" + str(index))
        return Decimal(value)

    last, previous, ceiling, floor = [price(i) for i in (3, 4, 47, 48)]
    if floor >= ceiling or not floor <= last <= ceiling:
        raise SourceError("PRICE_BAND_INCONSISTENT")
    return {
        "sourcePolicyVersion": POLICY,
        "provider": "Tencent public HS quote",
        "symbol": symbol,
        "name": fields[1],
        "currency": "CNY",
        "sourceTime": source_time.isoformat(),
        "sourceTimezoneInterpretation": "Asia/Shanghai (+08:00), HS market policy",
        "observationTime": observed_at.isoformat(),
        "sourceCalendarDate": source_time.date().isoformat(),
        "priceCeilingObserved": str(ceiling.quantize(Decimal("0.01"))),
        "priceFloorObserved": str(floor.quantize(Decimal("0.01"))),
        "previousCloseObserved": str(previous.quantize(Decimal("0.01"))),
        "lastPriceObserved": str(last.quantize(Decimal("0.01"))),
        "securityStatusRaw": fields[40],
        "securityStatusVerified": False,
        "rawEntitySHA256": digest(raw),
        "fieldCount": len(fields),
        "mappingSource": {"url": FRONTEND, "sha256": FRONTEND_SHA256, "function": "adaptHS", "ceilingIndex": 47, "floorIndex": 48},
        "tickFreshnessQualified": False,
        "cacheLifetimeQualified": False,
        "executionEligible": False,
        "accountTouched": False,
    }


def _write_new(path: Path, value: dict):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def bind_raw_reference(receipt: dict, raw_path: Path) -> dict:
    """Use the existing reader's exact raw reference shape, without restamping."""
    bound = dict(receipt)
    raw = raw_path.read_bytes()
    bound["rawResponseFile"] = {"path": str(raw_path.resolve()), "sha256": digest(raw)}
    bound["rawEntitySha256"] = digest(raw)
    bound["rawEntityBytes"] = len(raw)
    return bound


def capture(symbol: str, output: Path) -> tuple[Path, dict]:
    if not SYMBOL.fullmatch(symbol):
        raise SourceError("ONLY_SH_SZ_MAINBOARD_A_SHARE_SUPPORTED")
    # Reuse the existing Schannel/TLS/no-redirect/no-retry transport. Importing
    # it does not call the capture CLI, an account, or an engine writer.
    sys.path.insert(0, str(WORKSPACE / "private/runtime/PaperTradingLab/src"))
    from paperlab.capture import _verified_curl_get, HTTPSCaptureError

    started = datetime.now(TZ)
    directory = output / started.strftime("%Y%m%dT%H%M%S%f%z")
    directory.mkdir(parents=True, exist_ok=False)
    raw_path = directory / "quote_raw.bin"
    receipt = {
        "captureSchemaVersion": 2,
        "sourcePolicyVersion": POLICY, "symbol": symbol,
        "url": "https://qt.gtimg.cn/q=" + symbol,
        "request": {"method": "GET", "endpoint": "https://qt.gtimg.cn/q=" + symbol, "query": {}},
        "startedAt": started.isoformat(),
        "requestCount": 1, "retryCount": 0,
        "executionEligible": False, "accountTouched": False,
        "scope": "EXPLICIT_NEW_RESEARCH_CAPTURE_NOT_OLD_WINDOW_REPAIR",
        "adapterSHA256": digest(Path(__file__).read_bytes()),
        "transportSourceSHA256": digest((WORKSPACE / "private/runtime/PaperTradingLab/src/paperlab/capture.py").read_bytes()),
    }
    try:
        raw, transport = _verified_curl_get(receipt["url"], {"Accept": "text/plain"}, raw_path)
        receipt["transport"] = transport
        receipt["completedAt"] = datetime.now(TZ).isoformat()
        receipt["data"] = parse_daily_bands(raw, symbol, datetime.fromisoformat(receipt["completedAt"]))
        receipt["status"] = "DAY_BAND_FIELDS_PARSED_NOT_EXECUTION_QUALIFIED"
        receipt["dataAcquired"] = True
    except Exception as exc:
        receipt["completedAt"] = datetime.now(TZ).isoformat()
        receipt.update(status="FAILED_NO_RETRY", dataAcquired=False,
                       errorType=type(exc).__name__, error=str(exc)[:250])
        if isinstance(exc, HTTPSCaptureError):
            receipt["transport"] = exc.details
    if raw_path.exists():
        receipt = bind_raw_reference(receipt, raw_path)
    receipt["httpStatus"] = receipt.get("transport", {}).get("httpStatus") or None
    path = directory / "capture.json"
    _write_new(path, receipt)
    return path, receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    local = sub.add_parser("parse", help="Parse an already saved body; no network")
    local.add_argument("--input", type=Path, required=True)
    local.add_argument("--symbol", required=True)
    local.add_argument("--observed-at", required=True, help="Actual aware observation time; not a synthetic trade time")
    local.add_argument("--output", type=Path, required=True)
    online = sub.add_parser("capture", help="One explicit new HTTPS research request")
    online.add_argument("--symbol", required=True)
    online.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "parse":
        result = parse_daily_bands(args.input.read_bytes(), args.symbol, datetime.fromisoformat(args.observed_at))
        result["inputFile"] = str(args.input.resolve())
        _write_new(args.output, result)
        print(json.dumps({"out": str(args.output), "executionEligible": False}, ensure_ascii=False))
        return 0
    path, receipt = capture(args.symbol, args.output_dir)
    print(json.dumps({"out": str(path), "status": receipt["status"], "dataAcquired": receipt["dataAcquired"], "executionEligible": False}, ensure_ascii=False))
    return 0 if receipt["dataAcquired"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
