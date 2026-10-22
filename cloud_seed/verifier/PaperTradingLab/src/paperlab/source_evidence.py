"""Bind this batch's finite, already obtained source evidence without refetching.

Daily facts remain daily facts. In particular a daily halt flag or an aggregate
OHLC match is not upgraded to a contemporaneous minute execution certificate.
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

from .adapter import load_existing_minutes
from .storage import TZ, digest, now, write_json

EVIDENCE = Path(__file__).resolve().parents[2]/"data/source_evidence_20261022"
ORIGINALS = Path("E:/Xuntian/Research/2026-10-19_既有API全面接入")
RECEIPTS = {
    "catalog": "direct_1792605645490_171abe.json",
    "calendar": "direct_1792605698653_4f96d2.json",
    "002029.SZ_daily": "direct_1792605703579_41f2e2.json",
    "600029.SH_daily": "direct_1792605723952_c9e1b7.json",
    "002029.SZ_actions_failure": "direct_1792605729312_079ba3.json",
}


def payload(record):
    for block in record.get("result", {}).get("content", []):
        if block.get("type") == "text":
            try:
                obj=json.loads(block["text"])
            except (TypeError, ValueError):
                continue
            if isinstance(obj,dict) and "code" in obj:
                return obj
    raise ValueError("BUSINESS_PAYLOAD_MISSING")


def build_bound_evidence():
    records, receipt_index = {}, []
    for key,name in RECEIPTS.items():
        raw=(ORIGINALS/name).read_bytes()
        records[key]=json.loads(raw)
        target=EVIDENCE/(key+"_safe_response.json")
        if target.exists() and target.read_bytes() != raw:
            raise ValueError("EVIDENCE_COPY_CONFLICT")
        target.write_bytes(raw)  # existing ResearchAPIs output already sanitized
        receipt_index.append(dict(key=key,sourcePath=str(ORIGINALS/name),path=str(target),sha256=digest(raw)))
    cal=payload(records["calendar"])
    if cal["code"] != 0:
        raise ValueError("CALENDAR_BUSINESS_FAILURE")
    calendar=[datetime.strptime(x["date"],"%Y%m%d").date().isoformat() for x in cal["data"]["item"]]
    if len(calendar) != len(set(calendar)) or not all(d in calendar for d in ["2026-10-19","2026-10-20","2026-10-21"]):
        raise ValueError("CALENDAR_IDENTITY_OR_COVERAGE_FAILURE")
    # Official SSE holiday notice was actually read this batch. Only compare
    # dates inside the vendor's returned range; no future dates are invented.
    observed_oct=[d for d in calendar if d.startswith("2026-10")]
    expected=[]
    day=datetime.fromisoformat("2026-10-01")
    while day.date().isoformat() <= calendar[-1]:
        if day.weekday()<5 and day.day>7:expected.append(day.date().isoformat())
        day+=timedelta(days=1)
    calendar_report=dict(days=calendar,sourceCount=len(calendar),
                         octoberMatchesSSEHolidayNotice=observed_oct==expected,
                         officialNoticeUrl="https://www.sse.com.cn/disclosure/announcement/general/c/c_20260915_10832273.shtml",
                         historicalAvailability="Prepublished exchange schedule; vendor response obtained this batch",
                         originalObtainedAt=records["calendar"]["completedAt"])
    events,manifest=load_existing_minutes()
    official_readme=(EVIDENCE/"zzshare_README.md").read_text(encoding="utf-8-sig")
    if "成交量（股）" not in official_readme or "分钟K线" not in official_readme:
        raise ValueError("VOLUME_CONTRACT_REFERENCE_MISSING")
    symbol_reports=[]
    bound=[]
    for code in ("002029.SZ","600029.SH"):
        symbol=code.replace(".SH",".XSHG").replace(".SZ",".XSHE")
        minute=[e for e in events if e["symbol"]==symbol]
        raw_record=json.loads((EVIDENCE/(code+"_zzshare_day.json")).read_text(encoding="utf-8"))
        body=raw_record["response"]
        if body["code"] != 200 or body["data"]["candle_mode"] != 0 or body["data"]["ts_code"] != code:
            raise ValueError("RAW_DAY_IDENTITY_OR_ADJUSTMENT_FAILURE")
        daily=next(x for x in body["data"]["list"] if x["trade_date"]=="20261020")
        other=payload(records[code+"_daily"])
        if other["code"] != 0 or other["data"].get("adjust") != "none" or other["data"].get("thscode") != code:
            raise ValueError("CROSS_SOURCE_ADJUSTMENT_FAILURE")
        other_day=next(x for x in other["data"]["item"]
                       if datetime.fromtimestamp(x["date_ms"]/1000,TZ).strftime("%Y%m%d")=="20261020")
        aggregate=dict(open=minute[0]["open"],high=max(x["high"] for x in minute),
                       low=min(x["low"] for x in minute),close=minute[-1]["close"])
        ohlc_match=all(aggregate[k]==daily[k]==other_day[k+"_price"] for k in aggregate)
        volume=sum(e["volume"] for e in minute)
        volume_match=volume==daily["volume"]==other_day["volume"]
        amount_delta=round(sum(e["amount"] for e in minute)-daily["turnover"],2)
        anomalies=[e["id"] for e in minute if e["volume"] and
                   not e["low"]-.005 <= e["amount"]/e["volume"] <= e["high"]+.005]
        status={k:daily[k] for k in ("is_paused","is_st","high_limit","low_limit")}
        symbol_reports.append(dict(code=code,day="2026-10-20",bars=len(minute),
                                   officialMinuteVolumeUnit="SHARES",minuteVolumeEqualsBothDailySources=volume_match,
                                   minuteOHLCEqualsBothUnadjustedDailySources=ohlc_match,
                                   minuteAmountMinusDailyYuan=amount_delta,vwapOutsideBarPriceAnomalies=anomalies,
                                   dayLevelFacts=status,dailyFactsObtainedAt=raw_record["completedAt"],
                                   remaining=["Minute adjustment contract not explicit; daily OHLC match is corroboration only",
                                              "Daily is_paused/is_st is not a timestamped intraday eligibility snapshot",
                                              "Historical order acceptance/price cage reference missing",
                                              "Corporate action event API failed schema validation; not certified no events",
                                              "Minute end label/+1 second remains a declared replay timing assumption"]))
        for e in minute:
            e["volumeUnit"]="SHARES_VERIFIED"
            e["volumeEvidence"]={"officialREADMECommit":"0571b8024f097e7932ecbaa95fba9662fca35db3"}
            # Do not attach daily final OHLC/volume or later-obtained status to
            # the strategy's historical minute view. Bind them in the separate
            # source report, not as purportedly then-known event fields.
            bound.append(e)
    report=dict(boundAt=now(),symbols=symbol_reports,calendar=calendar_report,receipts=receipt_index,
                officialProviderUrl="https://github.com/zzquant/zzshare/tree/0571b8024f097e7932ecbaa95fba9662fca35db3",
                finiteBusinessRequests=6,failedRequests=1,
                failure=records["002029.SZ_actions_failure"].get("error"),
                collectionCounts="1 MCP catalog + 1 calendar + 2 unadjusted daily + 1 failed action + 2 raw daily GETs",
                rawHistoricalFilesOverwritten=False,executionPermissionGranted=False)
    write_json(EVIDENCE/"execution_evidence.json",report)
    return bound,calendar,report
