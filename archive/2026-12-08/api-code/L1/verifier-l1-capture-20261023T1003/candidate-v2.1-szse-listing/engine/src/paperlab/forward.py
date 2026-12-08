"""One finite, offline receipt-backed observation of the forward paper account.

No network, schedule, strategy generation or caller-supplied 'known' flags.
Only fixed source codecs can build execution facts. Files/hashes bind the local
collector's evidence; they are not cryptographic authentication of a vendor.
"""
import copy
import json
import math
import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path, PureWindowsPath
from urllib.parse import urlparse

from .replay import FeeModel, Replay, dt
from .storage import TZ, digest, exclusive, now
from .source_contracts import POLICY, composite_quote, mode0_request_bound
from .market_rules import RULE_POLICY, normal_limit_rule
from .listing_evidence import listing_date, official_listing
from .input_paths import resolve_input_path
from .execution_timing import TIMING_GUARD, check_deadline, check_fill_time

from .execution_routing import partition_bar_intents, expire_bar_intents, require_bar_intent

PENDING = "STAGED_AWAITING_EXECUTION_EVIDENCE"
MINUTE_CONTRACT_GUARD = "MINUTE_ENDPOINT_CONTRACT_REQUIRED_20261023"


class EvidenceError(ValueError):
    pass


def number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise EvidenceError("SOURCE_NUMERIC_FIELD_REQUIRED")
    return float(value)


def source_code(symbol):
    try:
        normal_limit_rule(symbol)
    except ValueError as exc:
        raise EvidenceError(str(exc)) from exc
    return symbol.replace(".XSHG", ".SH").replace(".XSHE", ".SZ")


def quote_time(row):
    value=row.get("source_time", row.get("trade_time", row.get("quote_time")))
    if not isinstance(value,str):
        raise EvidenceError("QUOTE_SOURCE_TIME_REQUIRED_NOT_FETCH_TIME")
    if re.fullmatch(r"\d{14}",value):
        return datetime.strptime(value,"%Y%m%d%H%M%S").replace(tzinfo=TZ)
    if "T" in value:
        return dt(value).astimezone(TZ)
    raise EvidenceError("QUOTE_SOURCE_TIME_PRECISION_UNKNOWN")


def continuous(start, end):
    start,end=start.astimezone(TZ),end.astimezone(TZ)
    return (start.date()==end.date() and end-start==timedelta(minutes=1) and
            (("09:30:00" <= start.strftime("%H:%M:%S") and end.strftime("%H:%M:%S") <= "11:30:00") or
             ("13:00:00" <= start.strftime("%H:%M:%S") and end.strftime("%H:%M:%S") <= "14:57:00")))


class ReceiptReader:
    """Known existing zzshare raw JSON and ResearchAPIs MCP record shapes."""
    def __init__(self, wall):
        self.wall=wall
        self.used=[]

    def load(self, ref, label):
        if not isinstance(ref,dict) or set(ref) != {"path","sha256"}:
            raise EvidenceError(label+"_RECEIPT_PATH_AND_SHA256_REQUIRED")
        source_name=PureWindowsPath(str(ref["path"])).name
        if not source_name.lower().endswith(".json") or re.search(r"credential|providers\.json|\.env|secret",source_name,re.I):
            raise EvidenceError("SOURCE_RECEIPT_PATH_REJECTED")
        p=resolve_input_path(ref["path"])
        if p.suffix.lower() != ".json" or re.search(r"credential|providers\.json|\.env|secret",p.name,re.I):
            raise EvidenceError("SOURCE_RECEIPT_PATH_REJECTED")
        if p.stat().st_size > 8_000_000:
            raise EvidenceError("SOURCE_RECEIPT_TOO_LARGE")
        raw=p.read_bytes()
        if digest(raw) != ref["sha256"]:
            raise EvidenceError("SOURCE_RECEIPT_HASH_MISMATCH")
        record=json.loads(raw.decode("utf-8-sig"))
        if record.get("classification") in ("SYNTHETIC","HISTORICAL_SEEN_DIAGNOSTIC") or record.get("testOnly"):
            raise EvidenceError("NON_FORWARD_SOURCE_RECEIPT_REJECTED")
        received=record.get("completedAt",record.get("completed_at",record.get("receivedAt",record.get("collectedAt"))))
        if not received:
            raise EvidenceError("SOURCE_RECEIPT_OBTAINED_TIME_REQUIRED")
        received=dt(received).astimezone(TZ)
        if received > self.wall:
            raise EvidenceError("FUTURE_RECEIPT_REJECTED")
        self.used.append(dict(path=str(p),sha256=digest(raw),obtainedAt=received.isoformat(),codec=label))
        return record,received

    @staticmethod
    def raw(record, expected_path):
        endpoint=record.get("url",record.get("request",{}).get("endpoint",""))
        url=urlparse(endpoint)
        if url.scheme != "https" or url.hostname != "api.zizizaizai.com" or url.path != expected_path:
            raise EvidenceError("SOURCE_ENDPOINT_IDENTITY_MISMATCH")
        status=record.get("httpStatus",record.get("http_status"))
        if status != 200:
            raise EvidenceError("SOURCE_HTTP_NOT_SUCCESS")
        if "response" in record:
            body=record["response"]
            if not isinstance(body,dict) or body.get("code") != 200 or not isinstance(body.get("data"),dict):
                raise EvidenceError("SOURCE_BUSINESS_OR_SHAPE_FAILURE")
            return body["data"]
        # Existing named-minute collector preserves untransformed row values
        # and the original-response SHA, but not arbitrary new fact flags.
        if record.get("business_code") == 200 and isinstance(record.get("rows"),list):
            if not record.get("original_response_sha256"):
                raise EvidenceError("ORIGINAL_SOURCE_ENTITY_HASH_REQUIRED")
            return dict(record.get("source_data_metadata") or {},list=record["rows"])
        raise EvidenceError("RAW_SOURCE_RESPONSE_REQUIRED")

    @staticmethod
    def mcp(record,provider,tool):
        if record.get("provider") != provider or record.get("tool") != tool or record.get("error"):
            raise EvidenceError("MCP_SOURCE_IDENTITY_OR_ERROR")
        body=record.get("result",record.get("payload"))
        if isinstance(body,dict) and "result" in body:
            body=body["result"]
        if isinstance(body,dict) and body.get("isError"):
            raise EvidenceError("MCP_SOURCE_IS_ERROR")
        candidates=[]
        if isinstance(body,dict):
            candidates.append(body.get("structuredContent"))
            candidates.extend(json.loads(x["text"]) for x in body.get("content",[])
                              if x.get("type")=="text" and x.get("text","").lstrip().startswith("{"))
            candidates.append(body)
        for value in candidates:
            if isinstance(value,dict) and value.get("code")==0 and isinstance(value.get("data"),dict):
                return value["data"]
        raise EvidenceError("MCP_BUSINESS_DATA_NOT_ACQUIRED")

    def calendar(self,ref,day):
        record,received=self.load(ref,"CALENDAR")
        data=self.mcp(record,"fuyao-a-share","get_a_share_calendar_trading_days")
        days=[datetime.strptime(x["date"],"%Y%m%d").date().isoformat() for x in data.get("item",[])]
        if len(days)!=len(set(days)) or day not in days:
            raise EvidenceError("CALENDAR_DAY_NOT_VERIFIED")
        return sorted(days),received

    def minute(self,entry,account_created):
        symbol=entry.get("symbol","");code=source_code(symbol)
        record,received=self.load(entry.get("minuteReceipt"),"MINUTE")
        data=self.raw(record,"/v3/market/kline/minute/"+code)
        end=dt(entry["endAt"]).astimezone(TZ)
        if end.second or end.microsecond:
            raise EvidenceError("ONE_MINUTE_END_REQUIRED")
        start=end-timedelta(minutes=1)
        if start < account_created:
            raise EvidenceError("BAR_BEFORE_ACCOUNT_CREATION")
        if not continuous(start,end):
            raise EvidenceError("CONTINUOUS_MINUTE_ONLY")
        if end+timedelta(seconds=1)>self.wall or received<end:
            raise EvidenceError("BAR_NOT_COMPLETE_AT_RECEIPT")
        if (self.wall-end).total_seconds()>120 or (self.wall-received).total_seconds()>120:
            raise EvidenceError("STALE_FORWARD_MINUTE")
        matches=[x for x in data.get("list",[]) if x.get("trade_time")==end.strftime("%Y%m%d%H%M")]
        if len(matches)!=1:
            raise EvidenceError("EXACT_SOURCE_MINUTE_MISSING_OR_DUPLICATE")
        row=matches[0]
        if row.get("code",row.get("ts_code")) != code:
            raise EvidenceError("SOURCE_SYMBOL_MISMATCH")
        values={k:number(row.get(k)) for k in ("open","high","low","close","vol")}
        if min(values[k] for k in ("open","high","low","close"))<=0 or values["vol"]<0 or values["vol"]%1:
            raise EvidenceError("SOURCE_PRICE_OR_VOLUME_INVALID")
        if not values["low"]<=min(values["open"],values["close"])<=max(values["open"],values["close"])<=values["high"]:
            raise EvidenceError("SOURCE_OHLC_INVALID")
        if "candle_mode" in data:
            if type(data["candle_mode"]) is not int or data["candle_mode"]!=0:
                raise EvidenceError("MINUTE_ADJUSTED_RESPONSE_NOT_EXECUTABLE")
        if not mode0_request_bound(record,code):
            raise EvidenceError("MINUTE_REQUEST_AND_PRICE_BASIS_NOT_BOUND")
        # A bound request and a mode echo do not certify price basis, volume
        # units, interval labels or completion/revision semantics. This codec
        # currently has no independently established minute endpoint contract.
        # Never manufacture executable facts from either of those narrow checks.
        raise EvidenceError("MINUTE_ENDPOINT_PRICE_TIME_FINALITY_CONTRACT_REQUIRED")

    def quote(self,ref,symbol,target,maximum_age=120):
        if isinstance(ref,dict) and ("book" in ref or "bands" in ref):
            row,received,source=composite_quote(self,ref,symbol,target,maximum_age)
        else:
            record,received=self.load(ref,"QUOTE")
            data=self.raw(record,"/v3/market/kline/realtime")
            code=source_code(symbol)
            matches=[r for r in data.get("list",[]) if r.get("ts_code",r.get("code"))==code]
            if len(matches)!=1:
                raise EvidenceError("QUOTE_SYMBOL_NOT_UNIQUE")
            row=matches[0];source=quote_time(row)
        if source>received or received>target or (target-source).total_seconds()>maximum_age or source.date()!=target.date():
            raise EvidenceError("QUOTE_SOURCE_CLOCK_NOT_QUALIFIED")
        for flag in ("is_paused","is_st"):
            if flag not in row or row[flag] not in (0,1,False,True):
                raise EvidenceError("QUOTE_SECURITY_STATUS_FIELDS_MISSING")
        if row["is_paused"]:
            raise EvidenceError("SOURCE_SUSPENDED")
        if row["is_st"]:
            raise EvidenceError("SOURCE_SPECIAL_STATUS_UNSUPPORTED")
        for field in ("high_limit","low_limit","pre_close","close"):
            if number(row.get(field))<=0:
                raise EvidenceError("QUOTE_BAND_OR_PRICE_INVALID")
        upper,lower=normal_limit_rule(symbol).bands(row["pre_close"])
        if (row["high_limit"],row["low_limit"])!=(upper,lower):
            raise EvidenceError("NONSTANDARD_OR_EXRIGHTS_REFERENCE_BAND")
        return row,received,source

    def metadata(self,ref,symbol,day,calendar,listing_date_ref=None):
        record,received=self.load(ref,"METADATA")
        data=self.mcp(record,"fuyao-meta","get_meta_tickers_search")
        code=source_code(symbol)
        rows=[x for x in data.get("item",[]) if x.get("thscode")==code]
        if len(rows)!=1:
            raise EvidenceError("LISTING_METADATA_IDENTITY_MISSING")
        row=rows[0]
        if row.get("asset_type")!="a-share" or row.get("currency")!="CNY" or row.get("exchange")!=code[-2:]:
            raise EvidenceError("LISTING_ASSET_OR_EXCHANGE_MISMATCH")
        if "end_date" not in row or "last_trade_date" not in row or row["end_date"] or row["last_trade_date"]:
            raise EvidenceError("LISTING_END_STATUS_UNKNOWN_OR_UNSUPPORTED")
        value=row.get("list_date")
        try:
            listed=listing_date(value) if value is not None and value!="" else None
            if listing_date_ref is not None:
                supplement,supplement_received=self.load(listing_date_ref,"OFFICIAL_LISTING_DATE_SUPPLEMENT")
                facts=official_listing(supplement,code,row.get("name"),day,supplement_received)
                if listed is not None and listed!=facts["listingDate"]:
                    raise ValueError("LISTING_DATE_SOURCES_CONFLICT")
                listed=facts["listingDate"]
                received=max(received,supplement_received)
                codec={"SZSE_IPO_ANNOUNCEMENT_HTML_V1":"SZSE_IPO_ANNOUNCEMENT_HTML",
                       "SZSE_A_LIST_XLSX_V1":"SZSE_A_LISTING_XLSX",
                       "SZSE_MONTHLY_NEW_LISTINGS_HTML_V1":"SZSE_NEW_LISTINGS_TABLE_HTML"}.get(facts["policy"],"SSE_HISTORICAL_LISTING_PDF")
                self.used.append(dict(facts,codec=codec,obtainedAt=supplement_received.isoformat()))
            if listed is None:
                raise ValueError("LISTING_DATE_MISSING_SUPPLEMENT_REQUIRED")
            if listed>day:
                raise ValueError("LISTING_DATE_AFTER_EVALUATION_DAY")
        except (ValueError,KeyError,TypeError,OSError) as exc:
            raise EvidenceError(str(exc)) from exc
        if len([d for d in calendar if listed<=d<=day])<6:
            raise EvidenceError("IPO_FIRST_FIVE_DAYS_OR_CALENDAR_GAP")
        return received

    def carry_action_requirement(self,book,refs,day):
        prior_day=book.env.trading_dt.date().isoformat()
        held=[p.order_book_id for p in book.portfolio.get_positions() if p.quantity]
        if prior_day>=day or not held:
            return [],"NO_CARRY_INVENTORY_ADJUSTMENT_REQUIRED"
        times=[]
        for symbol in held:
            if not refs.get(symbol):
                raise EvidenceError("CROSS_DAY_CORPORATE_ACTIONS_RECEIPT_REQUIRED_"+symbol)
            times.append(self.no_actions(refs[symbol],symbol,prior_day,day))
        return times,"CARRY_INVENTORY_NO_EVENTS_RECEIPT_VERIFIED"

    def no_actions(self,ref,symbol,from_day,to_day):
        record,received=self.load(ref,"CORPORATE_ACTIONS")
        data=self.mcp(record,"fuyao-a-share","get_a_share_corporate_actions_adjustment_factors")
        args=record.get("arguments",{})
        if args.get("thscode")!=source_code(symbol) or not args.get("from") or not args.get("to") or args["from"]>from_day or args["to"]<to_day:
            raise EvidenceError("CORPORATE_ACTION_COVERAGE_MISSING")
        if not isinstance(data.get("item"),list):
            raise EvidenceError("CORPORATE_ACTION_EVENT_DATA_NOT_ACQUIRED")
        if data["item"]:
            raise EvidenceError("CORPORATE_ACTION_EVENT_UNSUPPORTED")
        if received.date().isoformat()!=to_day:
            raise EvidenceError("CROSS_DAY_CORPORATE_ACTION_SNAPSHOT_NOT_CURRENT_DAY")
        return received


class MatchingContext:
    """Reuse precisely the replay matching rules with a real restored account."""
    _valid_quantity=Replay._valid_quantity
    evaluate=Replay._evaluate

    def __init__(self,book,orders,calendar,symbol,day,rule):
        self.book=book;self.orders=orders;self.calendar=calendar
        self.rules={symbol:{day:rule}};self.fees=FeeModel()


def acceptance_in_cage(order,row):
    rule=normal_limit_rule(order["symbol"])
    fields=("ask_price1","bid_price1") if order["side"]=="BUY" else ("bid_price1","ask_price1")
    if any(k not in row for k in fields):
        raise EvidenceError("ACCEPTANCE_BID_ASK_FIELDS_MISSING")
    prices=[number(row[k]) for k in fields]
    if any(x<0 for x in prices):
        raise EvidenceError("ACCEPTANCE_BID_ASK_INVALID")
    benchmark=next((x for x in prices if x>0),None)
    if benchmark is None:
        raise EvidenceError("ACCEPTANCE_REFERENCE_WITHOUT_DISPLAYED_BOOK_UNSUPPORTED")
    price=Decimal(str(order["limitPrice"]))
    threshold=rule.cage(benchmark,order["side"])
    return price<=threshold if order["side"]=="BUY" else price>=threshold


def observe_once(store,request, *, deadline_at=None):
    if not isinstance(request.get("id"),str) or not request["id"]:
        raise ValueError("OBSERVATION_ID_REQUIRED")
    bars=request.get("bars",[])
    if not isinstance(bars,list) or len(bars)>10 or any(not isinstance(e,dict) for e in bars):
        raise ValueError("ONE_OBSERVATION_MAXIMUM_TEN_BARS")
    request_hash=digest(request)
    with exclusive(store.directory):
        book,payload,events=store.restore()
        observations=payload.setdefault("observations",{})
        old=observations.get(request["id"])
        if old:
            if old["requestHash"]!=request_hash:
                raise ValueError("IMMUTABLE_OBSERVATION_ID_CONFLICT")
            return dict(copy.deepcopy(old),idempotentReplay=True,appliedThisCall=False)
        # Waiting for the ledger lock/restore must not backdate a new call.
        wall=check_deadline(dt(now()).astimezone(TZ),deadline_at)
        state_clock=wall
        compatible,routing_skipped=partition_bar_intents(payload)
        if routing_skipped and not compatible:
            return dict(id=request["id"],requestHash=request_hash,status="NO_COMPATIBLE_BAR_INTENTS",
                        observedAt=wall.isoformat(),routingSkippedOrders=routing_skipped,expiredOrderIds=[],
                        newTrades=[],sourceGaps=[],accountSummary=book.summary(),appliedThisCall=False,
                        idempotentReplay=False,accountMutationThisCall=False)
        expired=expire_bar_intents(store,payload,wall)
        pending=[o for o in compatible if o["status"]==PENDING]
        result=dict(id=request["id"],requestHash=request_hash,observedAt=wall.isoformat(),expiredOrderIds=expired,
                    evaluations=[],sourceReceipts=[],newTrades=[],sourceGaps=[],liveOrdersSent=False,
                    idempotentReplay=False,appliedThisCall=True,sourcePolicyVersion=POLICY,minuteContractGateVersion=MINUTE_CONTRACT_GUARD,timingGuardVersion=TIMING_GUARD,rulePolicyVersion=RULE_POLICY,corporateActionScopes=[])
        result["routingSkippedOrders"]=routing_skipped
        foreign_symbols={o["symbol"] for o in routing_skipped}
        reader=ReceiptReader(wall)
        processed=payload.setdefault("processedBars",{})
        if pending and not bars:
            result["sourceGaps"].append(dict(reason="NO_COMPLETE_BAR_RECEIPT"))
        for entry in bars:
            if entry.get("symbol") in foreign_symbols and not any(o["symbol"]==entry.get("symbol") and o["status"]==PENDING for o in pending):
                result["sourceGaps"].append(dict(symbol=entry.get("symbol"),reason="NON_BAR_MODEL_SYMBOL_WITHOUT_ACTIVE_COMPATIBLE_BAR_INTENT"))
                continue
            entry_mutated=False
            try:
                bar=reader.minute(entry,dt(payload["createdAt"]))
                key=bar["id"]
                market_hash=digest({k:bar[k] for k in ("symbol","startAt","endAt","open","high","low","close","volume")})
                if key in processed:
                    reason="DUPLICATE_BAR_NOT_REAPPLIED" if processed[key]["marketHash"]==market_hash else "SOURCE_REVISION_NOT_RETRO_FILLED"
                    result["evaluations"].append(dict(barId=key,reason=reason));continue
                last=payload.get("lastBarEndBySymbol",{}).get(bar["symbol"])
                if last and dt(bar["endAt"])<=dt(last):
                    raise EvidenceError("OUT_OF_ORDER_FORWARD_BAR")
                day=dt(bar["endAt"]).date().isoformat()
                calendar,calendar_received=reader.calendar(entry.get("calendarReceipt"),day)
                metadata_received=reader.metadata(entry.get("metadataReceipt"),bar["symbol"],day,calendar,entry.get("listingDateReceipt"))
                actions=entry.get("actionsBySymbol",{})
                action_times,action_scope=reader.carry_action_requirement(book,actions,day)
                if max([calendar_received,metadata_received]+action_times)>dt(bar["startAt"]):
                    raise EvidenceError("REFERENCE_FACTS_OBTAINED_AFTER_BAR_START")
                current,_,current_source=reader.quote(entry.get("currentSnapshotReceipt"),bar["symbol"],wall)
                if current_source<dt(bar["endAt"]):
                    raise EvidenceError("CURRENT_STATUS_SNAPSHOT_PRECEDES_BAR_END")
                if bar["adjustment"]=="REQUEST_MODE0_PENDING_RAW_EXECUTION_REFERENCE":
                    raise EvidenceError("MINUTE_ENDPOINT_PRICE_TIME_FINALITY_CONTRACT_REQUIRED")
                bar["tradeStatus"]="TRADING"
                entry_mutated=True
                book.proxy.calendar=[datetime.fromisoformat(d).date() for d in calendar]
                book.roll_day(state_clock,True)
                result["corporateActionScopes"].append(dict(barId=key,scope=action_scope))
                capacity=math.floor(bar["volume"]*FeeModel().participation)
                open_map={o["id"]:dict(o,status="OPEN" if o["status"]==PENDING else o["status"]) for o in payload["orders"]}
                for order in pending:
                    if order["status"]!=PENDING or order["symbol"]!=bar["symbol"]:
                        continue
                    reason=None;fill=None
                    try:
                        require_bar_intent(payload.get("plans",{}).get(order["planId"]),order)
                        if order.get("costAssumptions")!=FeeModel().manifest():
                            raise EvidenceError("ORDER_COST_POLICY_MISMATCH")
                        pre,pre_received,_=reader.quote(entry.get("acceptanceByOrder",{}).get(order["id"]),bar["symbol"],dt(order["stagedAt"]))
                        if (pre["high_limit"],pre["low_limit"])!=(current["high_limit"],current["low_limit"]):
                            raise EvidenceError("DAILY_BAND_CHANGED")
                        if not acceptance_in_cage(order,pre):
                            raise EvidenceError("ORDER_OUTSIDE_ACCEPTANCE_PRICE_CAGE")
                        board=normal_limit_rule(order["symbol"])
                        rule=dict(historicalAvailableAt=max([pre_received,metadata_received,calendar_received]+action_times).isoformat(),
                                  evidence="DERIVED_FROM_HASH_BOUND_SOURCE_RECEIPTS",market=board.market,rulePolicyVersion=RULE_POLICY,
                                  listingAndEligibilityVerified=True,corporateActionsClear=True,specialStatus="NORMAL_VERIFIED",
                                  orderAcceptanceVerified=True,minimumQuantity=board.minimum,quantityIncrement=board.increment,maximumLimitQuantity=board.maximum,
                                  tickSize=.01,limitUp=current["high_limit"],limitDown=current["low_limit"])
                        context=MatchingContext(book,open_map,calendar,bar["symbol"],day,rule)
                        normalized=dict(order,earliestExecutionAt=(dt(order["stagedAt"])+timedelta(seconds=1)).isoformat())
                        reason,fill=context.evaluate(normalized,bar,capacity)
                        if fill:
                            execution_wall=check_fill_time(payload["plans"][order["planId"]],order,bar,dt(now()).astimezone(TZ),deadline_at,not_before=state_clock)
                    except (EvidenceError,KeyError,TypeError,ValueError,OSError) as exc:
                        reason=str(exc);fill=None
                    result["evaluations"].append(dict(orderId=order["id"],barId=key,reason=reason))
                    if fill:
                        price,fees=fill
                        execution_id="forward_"+digest({"orderId":order["id"],"barId":key})[:24]
                        book.apply(order["id"],execution_id,order["symbol"],order["side"],order["quantity"],price,fees,execution_wall)
                        state_clock=max(state_clock,execution_wall)
                        trade=dict(executionId=execution_id,orderId=order["id"],planId=order["planId"],authorTrack="PRINCIPAL",
                                   symbol=order["symbol"],side=order["side"],quantity=order["quantity"],orderLimitPrice=order["limitPrice"],
                                   signalPrice=order.get("signalPrice"),acceptanceQuotePrice=pre["close"],valuationPrice=bar["close"],
                                   executionPrice=price,fees=fees,sourceOccurredAt=bar["sourceOccurredAt"],actualObtainedAt=bar["actualObtainedAt"],
                                   sourceAvailableAt=bar["historicalAvailableAt"],inputKnownAt=payload["plans"][order["planId"]]["inputKnownAt"],
                                   sourcePolicyVersion=POLICY,rulePolicyVersion=RULE_POLICY,priceBasisEvidence=bar.get("priceBasisEvidence","SOURCE_EXPLICIT_UNADJUSTED_METADATA"),
                                   corporateActionScope=action_scope,
                                   planDecisionSavedAt=payload["plans"][order["planId"]]["decisionSavedAt"],orderStagedAt=order["stagedAt"],
                                   simulatedExecutionAt=execution_wall.isoformat(),barId=key,observationId=request["id"],
                                   executionModel=FeeModel().manifest()["model"],sourceReceipts=copy.deepcopy(reader.used))
                        payload["trades"].append(trade);result["newTrades"].append(trade)
                        payload["fees"]=round(payload["fees"]+sum(fees.values()),2)
                        order.update(status="FILLED",reservedCash=0.0,executionId=execution_id,closedAt=execution_wall.isoformat(),reason=reason)
                        open_map[order["id"]].update(status="FILLED",reservedCash=0.0)
                        capacity-=order["quantity"]
                book.mark(bar["symbol"],bar["close"])
                payload["calendar"]=calendar;payload["calendarStatus"]="SOURCE_RECEIPT_BOUND"
                payload["nativeClockAt"]=state_clock.isoformat()
                payload.setdefault("lastBarEndBySymbol",{})[bar["symbol"]]=bar["endAt"]
                processed[key]=dict(marketHash=market_hash,observationId=request["id"],processedAt=state_clock.isoformat())
            except (EvidenceError,KeyError,TypeError,ValueError,OSError) as exc:
                if entry_mutated:
                    raise RuntimeError("ACCOUNT_MUTATION_FAILED_NO_OBSERVATION_COMMIT") from exc
                result["sourceGaps"].append(dict(symbol=entry.get("symbol"),reason=str(exc)))
        result["sourceReceipts"]=reader.used
        result["status"]="PROCESSED" if result["newTrades"] else ("NO_ACTIVE_BAR_ORDERS" if routing_skipped else "NO_ACTIVE_ORDERS") if not pending else "NO_FILL"
        result["accountSummary"]=book.summary()
        result["reservedCash"]=round(sum(o["reservedCash"] for o in payload["orders"] if o["status"]==PENDING),2)
        payload["nativeState"]=book.state();payload["marks"]=book.proxy.marks;payload["summary"]=book.summary()
        payload["executionStatus"]="MANUAL_OBSERVATION_ONLY_NO_CONTINUOUS_FEED"
        payload["overnightReviewRequiredSymbols"]=[p.order_book_id for p in book.portfolio.get_positions() if p.quantity]
        observations[request["id"]]=copy.deepcopy(result)
        store._commit("FORWARD_OBSERVATION",payload,events)
        return result
