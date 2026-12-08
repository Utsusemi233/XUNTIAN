"""Source policy v2: request binding and first-party raw quote corroboration.

No fictitious vendor echo fields. The SDK only forwards minute kwargs, so a
mode=0 request alone does NOT certify minute OHLC, time or finality. An
asynchronous quote equality does not supply that missing endpoint contract.
"""
import gzip
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .storage import TZ
from .market_rules import normal_limit_rule
from .input_paths import resolve_input_path

POLICY = "FORWARD_SOURCE_V2_20261022"
PIN_ROOT = Path(__file__).resolve().parents[2]/"data"
PINS = {
    "source_contract_20261022/sina_stock.js": "13d48344ae5612ab4601876552c067bde0a246f56073a347121154af2a3632cb",
    "source_contract_20261022/sina_sdk.js": "804645b741da7969c3f4fb1a4f5f9608d50b312f8efb1a6523d389441eae40b6",
}


def check_sina_contract():
    for relative,expected in PINS.items():
        if not expected:
            continue
        if hashlib.sha256((PIN_ROOT/relative).read_bytes()).hexdigest()!=expected:
            raise ValueError("PINNED_SINA_SOURCE_CONTRACT_CHANGED")


def raw_entity(record):
    ref=record.get("rawResponseFile")
    if not isinstance(ref,dict) or set(ref)!={"path","sha256"}:
        raise ValueError("CAPTURED_RAW_ENTITY_REFERENCE_REQUIRED")
    path=resolve_input_path(ref["path"])
    if path.stat().st_size>2_000_000:
        raise ValueError("RAW_ENTITY_TOO_LARGE")
    data=path.read_bytes()
    if path.suffix==".gz":
        data=gzip.decompress(data)
    hashed=hashlib.sha256(data).hexdigest()
    if hashed!=ref["sha256"] or hashed!=record.get("rawEntitySha256"):
        raise ValueError("RAW_ENTITY_BINDING_HASH_MISMATCH")
    return data


def mode0_request_bound(record,code):
    request=record.get("request",{})
    if request.get("method")!="GET":
        return False
    parsed=urlparse(record.get("url",""))
    if parsed.scheme!="https" or parsed.hostname!="api.zizizaizai.com" or parsed.path!="/v3/market/kline/minute/"+code:
        return False
    query=parse_qs(parsed.query,keep_blank_values=True)
    if any(len(v)!=1 for v in query.values()) or query.get("candle_mode")!=["0"] or query.get("freq")!=["1min"]:
        return False
    declared=request.get("query",{})
    if any(str(declared.get(k))!=v[0] for k,v in query.items()) or set(declared)!=set(query):
        return False
    if json.loads(raw_entity(record))!=record.get("response"):
        raise ValueError("RAW_RESPONSE_DIFFERS_FROM_CAPTURE_RECEIPT")
    # The fixed SDK's actual byte receipt is checked, not a user-provided
    # 'contractKnown' switch. Its minute kwargs forwarding is the narrow claim.
    receipt=json.loads((PIN_ROOT/"source_evidence_20261022/zzshare_client.py_receipt.json").read_text(encoding="utf-8"))
    sdk=(PIN_ROOT/"source_evidence_20261022/zzshare_client.py").read_bytes()
    if hashlib.sha256(sdk).hexdigest()!=receipt["sha256"] or "0571b8024f097e7932ecbaa95fba9662fca35db3" not in receipt["url"]:
        raise ValueError("PINNED_MINUTE_SDK_CONTRACT_CHANGED")
    return True


def sina_book(reader,ref,symbol,target,maximum_age):
    check_sina_contract()
    record,received=reader.load(ref,"SINA_RAW_BOOK")
    parsed=urlparse(record.get("url",""))
    expected=("sh" if symbol.endswith(".XSHG") else "sz")+symbol.split(".")[0]
    # No generic/unknown host or copied normalized quote is accepted.
    if record.get("httpStatus")!=200 or parsed.scheme!="https" or parsed.hostname!="hq.sinajs.cn" or parsed.path!="/list="+expected:
        raise ValueError("SINA_RAW_ENDPOINT_IDENTITY_MISMATCH")
    raw=raw_entity(record).decode("gb18030")
    match=re.fullmatch(r'\s*var hq_str_'+re.escape(expected)+r'="([^"\r\n]*)";\s*',raw)
    if not match:
        raise ValueError("EXACT_SINA_RAW_SYMBOL_RESPONSE_REQUIRED")
    fields=match.group(1).split(",")
    if len(fields)<33:
        raise ValueError("SINA_RAW_FIELD_COUNT_UNSUPPORTED")
    source=datetime.strptime(fields[30]+" "+fields[31],"%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ)
    if source>received or received>target or source.date()!=target.date() or (target-source).total_seconds()>maximum_age:
        raise ValueError("SINA_QUOTE_SOURCE_CLOCK_NOT_QUALIFIED")
    if fields[32]!="00":
        raise ValueError("SINA_NON_NORMAL_TRADE_STATE_"+fields[32])
    name=unicodedata.normalize("NFKC",fields[0]).replace(" ","")
    ordinary_name=re.sub(r"^(?:XD|XR|DR)","",name,flags=re.I)
    if re.match(r"^(?:S)?\*?ST",ordinary_name,re.I) or "退" in name:
        raise ValueError("SINA_SPECIAL_SECURITY_NAME_UNSUPPORTED")
    def num(i):
        if not re.fullmatch(r"\d+(?:\.\d+)?",fields[i]):
            raise ValueError("SINA_RAW_NUMERIC_FIELD_INVALID")
        return float(fields[i])
    row=dict(ts_code=symbol.replace(".XSHG",".SH").replace(".XSHE",".SZ"),name=name,
             source_time=source.isoformat(),pre_close=num(2),close=num(3),bid_price1=num(6),ask_price1=num(7),
             open=num(1),high=num(4),low=num(5),volume=num(8),is_paused=0,is_st=0,
             securityStatusBasis="SINA_STATE_00_AND_NON_SPECIAL_NAME_WITH_ACTIVE_METADATA",
             rawTradeState=fields[32])
    if row["close"]<=0 or (row["bid_price1"]<=0 and row["ask_price1"]<=0):
        raise ValueError("SINA_NO_POSITIVE_TRADE_OR_BOOK")
    return row,received,source


def composite_quote(reader,ref,symbol,target,maximum_age):
    if set(ref)!={"book","bands"}:
        raise ValueError("COMPOSITE_QUOTE_REQUIRES_BOOK_AND_BANDS_RECEIPTS")
    row,book_received,source=sina_book(reader,ref["book"],symbol,target,maximum_age)
    record,band_received=reader.load(ref["bands"],"ZZSHARE_RAW_BANDS")
    data=reader.raw(record,"/v3/market/kline/realtime")
    code=symbol.replace(".XSHG",".SH").replace(".XSHE",".SZ")
    matches=[x for x in data.get("list",[]) if x.get("ts_code")==code]
    if len(matches)!=1:
        raise ValueError("RAW_BAND_SYMBOL_NOT_UNIQUE")
    if band_received>target or abs((band_received-book_received).total_seconds())>10:
        raise ValueError("QUOTE_BAND_RECEIPT_JOIN_TOO_WIDE")
    band=matches[0]
    # The band response has no price clock. Do not invent one: only corroborate
    # the ordinary band against the fresh Sina reference close and fixed rules.
    if type(band.get("pre_close")) not in (int,float) or band["pre_close"]!=row["pre_close"]:
        raise ValueError("RAW_BAND_REFERENCE_CLOSE_MISMATCH")
    if record.get("rawResponseFile") and json.loads(raw_entity(record))!=record.get("response"):
        raise ValueError("RAW_BAND_ENTITY_BINDING_MISMATCH")
    for field in ("high_limit","low_limit"):
        row[field]=band.get(field)
    rate=int(normal_limit_rule(symbol).daily_rate*100)
    row["bandBasis"]=f"RAW_VENDOR_BAND_CORROBORATED_AGAINST_FRESH_REFERENCE_AND_NORMAL_{rate}_PERCENT_RULE"
    return row,max(book_received,band_received),source
