"""Unbound, journal-backed mark-to-market draft; no orders, network or funding API.

Only a future explicit binding can select an existing ledger. Import/CLI is inert.
Source snapshot marks are not executable liquidation prices or minute closes.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import SimpleNamespace
import copy
import hashlib
import importlib
import importlib.util
import json
import re
import sys
import time

TZ = timezone(timedelta(hours=8))
VERSION = 'UNBOUND_RAW_SNAPSHOT_MARK_TO_MARKET_CANDIDATE_V2_20261023_SZSE_XLSX_R1'
POLICY = {'cashFlows': 'AUTHORITATIVE_INTERMEDIATE_JOURNAL_AUDIT_NO_FUNDING_API_UNRESOLVED_HISTORY_MEANS_PERFORMANCE_UNKNOWN',
 'dedup': 'IMMUTABLE_REQUEST_ID_AND_SAME_RAW_BASKET_FINANCIAL_BASIS_REUSES_ORIGINAL_ASOF',
 'holdingCoverage': 'ALL_POSITIVE_HELD_SYMBOLS_OR_NO_NEW_MARKS_AND_NAV_UNKNOWN',
 'id': 'RAW_SINA_FIELD3_SNAPSHOT_FIXED_PRINCIPAL_HISTORY_AUDITED_NAV_V2',
 'markField': 'RAW_SINA_FIELD_3_CURRENT_DISPLAYED_LAST_NOT_MINUTE_CLOSE',
 'maxBasketSourceSpanMs': 5000,
 'maxObtainedAgeMs': 10000,
 'maxSourceAgeMs': 60000,
 'sourceClock': 'RAW_PACKET_DISPLAY_CLOCK_UTC_PLUS_08_NOT_LAST_TRADE_ASSERTION',
 'timing': 'ACTUAL_LOCKED_WALL_AND_MONOTONIC_RECHECK_BEFORE_COMMIT',
 'valuation': 'CASH_PLUS_ALL_HELD_QUANTITIES_TIMES_RAW_LAST_NO_EXIT_COST_OR_QUEUE_CLAIM'}
ENGINE_PINS = {'__init__.py': 'fa9b4c024f65b855c6691228772cdef2fe2bea21b8f982632b8039cecce516c6', 'capture.py': '5f27cb919bda332906989bb499228d70e7659e7dd6e1475631d682879cb19eea', 'execution_routing.py': '9de5a5d1b63fc1193e844a1b5ebaf863c9ce2716b1f72c049547fae78b00b2b2', 'execution_timing.py': '7d4c09993dd7613c39bd6af91bda312b0261a75a4b4aa9dce580556bbd92334f', 'forward.py': '87185cec752f1621ba973999c8c607709a2a0c25700177d5eb08609a6deb30dd', 'input_paths.py': 'e60ca853db254ae1e49bfc5f86f0f878a7f8f5283283928c32404415f6ec93ed', 'listing_evidence.py': 'e5426364032a4dc3d6dc62e6e9db5f4690dd8f54bf28e67b54e68caaa27726df', 'market_rules.py': '372e9a249e01d2be89dcb5c2036f390b77a65b3f008c610af79067de5456c137', 'native.py': '1c7e70be4285a3392aadbd20fca917fc7dbe9931555a36370a6ca979bfe5b26a', 'replay.py': '192809f7a123b959bc37dcc34b452202ceb6cd341fe422feeac0e6b999baa063', 'source_contracts.py': 'f2c563ca99b0e6d5c8899609a728379541f712ea55dbef3f8f17af49775611bf', 'storage.py': '5c357846bc10cb6579b486b49f066a7ea58c79ec4650c9c6a8f10ebedea72551'}
CORE = Path(__file__).resolve().parent/"core/l1_conditional.py"
CORE_SHA = "7ed1e84bcdb082d88687e88cf4a7db3aa4c2778388f46cbadc046f40de8d286e"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(value):
    return sha(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def at(value):
    if type(value) is not str:
        raise ValueError("AWARE_TIMESTAMP_REQUIRED")
    value = datetime.fromisoformat(value)
    if value.utcoffset() is None:
        raise ValueError("AWARE_TIMESTAMP_REQUIRED")
    return value.astimezone(TZ)


def dec(value):
    if type(value) not in (str, int, float, Decimal) or isinstance(value, bool):
        raise ValueError("FINITE_DECIMAL_REQUIRED")
    try:
        value = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("FINITE_DECIMAL_REQUIRED") from exc
    if not value.is_finite():
        raise ValueError("FINITE_DECIMAL_REQUIRED")
    return value


def verify_engine(root):
    root = Path(root).resolve()
    for name, expected in ENGINE_PINS.items():
        if sha((root/name).read_bytes()) != expected:
            raise ValueError("PINNED_ENGINE_FILE_CHANGED_"+name)
    return root


def load_engine(root):
    root = verify_engine(root)
    name = "_valuation_draft_paperlab_"+digest({"root": str(root), "pins": ENGINE_PINS})[:20]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, root/"__init__.py", submodule_search_locations=[str(root)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            for child in ("storage", "forward", "source_contracts"):
                importlib.import_module(name+"."+child)
        except Exception:
            for key in list(sys.modules):
                if key == name or key.startswith(name+"."):
                    del sys.modules[key]
            raise
    return SimpleNamespace(root=root, storage=sys.modules[name+".storage"],
                           forward=sys.modules[name+".forward"], source=sys.modules[name+".source_contracts"])


def core():
    if sha(CORE.read_bytes()) != CORE_SHA:
        raise ValueError("PINNED_RAW_CODEC_CHANGED")
    name = "_valuation_raw_codec_"+CORE_SHA[:16]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, CORE)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def code_identity():
    return {"valuationDraftSha256": sha(Path(__file__).read_bytes()),
            "rawCodecSha256": CORE_SHA, "paperlab": copy.deepcopy(ENGINE_PINS)}


class Clock:
    def __init__(self, floor):
        self.origin = self.previous = datetime.now(TZ)
        self.nano = self.previous_nano = time.monotonic_ns()
        if floor and self.origin < floor:
            raise ValueError("PERSISTED_VALUATION_OR_ACCOUNT_CLOCK_REWIND")

    def sample(self):
        wall, nano = datetime.now(TZ), time.monotonic_ns()
        expected = self.origin+timedelta(microseconds=(nano-self.nano)//1000)
        if nano < self.previous_nano or wall < self.previous or wall < expected-timedelta(milliseconds=5):
            raise ValueError("ACTUAL_CLOCK_DISCONTINUITY")
        self.previous, self.previous_nano = wall, nano
        return wall


def bind_existing(profile):
    required = {"schema", "writerIdentity", "accountDirectory", "accountId", "genesisSha256", "enginePackageDir", "valuationPolicy", "codeIdentity"}
    if type(profile) is not dict or set(profile) != required or profile["schema"] != "EXPLICIT_VALUATION_BINDING_V1":
        raise ValueError("EXPLICIT_COMPLETE_VALUATION_BINDING_REQUIRED")
    if profile["valuationPolicy"] != POLICY or type(profile["writerIdentity"]) is not str or not profile["writerIdentity"].strip() or not re.fullmatch(r"[0-9a-f]{64}", str(profile["genesisSha256"])):
        raise ValueError("FULL_POLICY_WRITER_AND_GENESIS_REQUIRED")
    if profile["codeIdentity"] != code_identity():
        raise ValueError("EXPLICIT_CURRENT_VALUATION_CODE_IDENTITY_REQUIRED")
    if not Path(profile["accountDirectory"]).is_absolute():
        raise ValueError("EXPLICIT_ABSOLUTE_EXISTING_ACCOUNT_PATH_REQUIRED")
    engine = load_engine(profile["enginePackageDir"])
    if profile["accountId"] != engine.storage.ACCOUNT_ID:
        raise ValueError("ACCOUNT_ID_MISMATCH")
    # No AccountStore method is invoked by binding. No directory is created.
    return ValuationOperations(engine, engine.storage.AccountStore(profile["accountDirectory"]), copy.deepcopy(profile))


class ValuationOperations:
    def __init__(self, engine, store, profile):
        self.engine, self.store, self.profile = engine, store, profile

    def identity(self, payload, events):
        verify_engine(self.engine.root)
        if (payload["accountId"] != self.profile["accountId"] or events[0]["hash"] != self.profile["genesisSha256"] or
            payload.get("purpose") != "PRINCIPAL_FORWARD_PAPER_ACCOUNT" or
            self.store.directory.resolve() != Path(self.profile["accountDirectory"]).resolve()):
            raise ValueError("EXACT_EXISTING_PRINCIPAL_ACCOUNT_IDENTITY_REQUIRED")

    def clock(self, floor):
        return Clock(floor)

    def reader(self, wall):
        return self.engine.forward.ReceiptReader(wall)

    def accept_mode(self, evidence):
        if evidence.evidence_mode != "CAPTURE_HASH_BOUND_NOT_VENDOR_SIGNATURE":
            raise ValueError("NON_FORWARD_MARK_SOURCE_REJECTED")

    def read_mark(self, reader, ref, symbol, wall):
        record, _ = reader.load(ref, "INDEPENDENT_RAW_SNAPSHOT_MARK")
        path = Path(reader.used[-1]["path"])
        receipt = path.read_bytes()
        if sha(receipt) != ref["sha256"] or json.loads(receipt.decode("utf-8-sig")) != record:
            raise ValueError("CAPTURE_CHANGED_WHILE_LOADING")
        raw = self.engine.source.raw_entity(record)
        definitions = {name: (self.engine.root.parents[1]/"data/source_contract_20261022"/name).read_bytes() for name in core().SOURCE_PINS}
        evidence = core().adapt_sina(receipt, raw, symbol, definitions)
        self.accept_mode(evidence)
        text = raw.decode("gb18030")
        fields = re.fullmatch(r'\s*var hq_str_[a-z]{2}\d{6}="([^"\r\n]*)";\s*', text)[1].split(",")
        if not re.fullmatch(r"\d+(?:\.\d+)?", fields[3]) or dec(fields[3]) <= 0:
            raise ValueError("POSITIVE_RAW_LAST_MARK_REQUIRED")
        self.fresh(evidence, wall)
        return {"price": dec(fields[3]), "evidence": evidence,
                "receipt": {"path": str(path), "sha256": sha(receipt)},
                "rawFile": copy.deepcopy(record["rawResponseFile"])}

    @staticmethod
    def fresh(evidence, wall):
        if (not evidence.source_at <= evidence.obtained_at <= wall or
            core().session(wall) is None or
            len({core().session(x) for x in (evidence.source_at, evidence.capture_started_at, evidence.obtained_at, wall)}) != 1 or
            wall-evidence.source_at > timedelta(milliseconds=POLICY["maxSourceAgeMs"]) or
            wall-evidence.obtained_at > timedelta(milliseconds=POLICY["maxObtainedAgeMs"])):
            raise ValueError("MARK_SOURCE_NOT_FRESH_SAME_CONTINUOUS_SESSION")

    @staticmethod
    def reconcile(book, payload):
        expected, reasons = dec(payload["initialCapital"]), []
        total_fees = Decimal("0")
        for trade in payload["trades"]:
            quantity, price = dec(trade["quantity"]), dec(trade["executionPrice"])
            fees = sum((dec(v) for v in trade["fees"].values()), Decimal("0"))
            if quantity <= 0 or quantity % 1 or price <= 0 or fees < 0 or trade["side"] not in ("BUY", "SELL"):
                raise ValueError("TRADE_CASH_RECONCILIATION_INPUT_INVALID")
            expected += (price*quantity if trade["side"] == "SELL" else -price*quantity)-fees
            total_fees += fees
        cash, units = dec(book.portfolio.cash), dec(book.portfolio.units)
        residual = cash-expected
        if abs(residual) > Decimal(".000001"):
            reasons.append("UNEXPLAINED_EXTERNAL_CASH_OR_LEDGER_CASH_MISMATCH")
        if abs(units-dec(payload["initialCapital"])) > Decimal(".000001"):
            reasons.append("NON_FIXED_NATIVE_UNITS_CASHFLOW_CONTRACT_REQUIRED")
        if abs(total_fees-dec(payload["fees"])) > Decimal(".000001"):
            reasons.append("AGGREGATE_FEE_RECONCILIATION_MISMATCH")
        if payload.get("externalCashFlows") or payload.get("cashFlows"):
            reasons.append("EXTERNAL_FUNDING_LEDGER_CONTRACT_UNSUPPORTED")
        return {"eligible": not reasons, "reasons": reasons, "unexplainedCashCny": str(residual),
                "expectedCashFromInitialCapitalAndTradesCny": str(expected), "nativeUnits": str(units)}

    def audit_journal_history(self, book, payload, events, state):
        """Inspect authoritative intermediate native states, not just net cash."""
        cursor = state.get("historyAuditCursor")
        begin = 0
        if cursor is not None:
            sequence = cursor.get("sequence")
            if (type(sequence) is not int or sequence < 1 or sequence > len(events) or
                events[sequence-1]["hash"] != cursor.get("hash")):
                raise ValueError("JOURNAL_HISTORY_AUDIT_CURSOR_MISMATCH")
            begin = sequence
        capital = dec(events[0]["payload"]["initialCapital"])
        if capital <= 0:
            raise ValueError("POSITIVE_GENESIS_CAPITAL_REQUIRED")
        first_gap = None
        try:
            for event in events[begin:]:
                historic = event["payload"]
                reasons = []
                if dec(historic["initialCapital"]) != capital:
                    reasons.append("INITIAL_CAPITAL_CHANGED_AFTER_GENESIS")
                try:
                    # The installed native API decodes its own state format.
                    # All events came from this exact restored journal.
                    historic_book = type(book)(historic["startDay"], historic["calendar"],
                        float(capital), historic["marks"], historic["nativeState"])
                    if historic.get("nativeClockAt"):
                        historic_book.env.calendar_dt = historic_book.env.trading_dt = at(historic["nativeClockAt"])
                    if historic_book.summary() != historic["summary"]:
                        reasons.append("HISTORIC_NATIVE_SUMMARY_MISMATCH")
                    cash_check = self.reconcile(historic_book, historic)
                    reasons.extend(cash_check["reasons"])
                except (ValueError, KeyError, TypeError, ArithmeticError) as error:
                    reasons.append("HISTORIC_NATIVE_ACCOUNTING_UNKNOWN_"+type(error).__name__)
                if reasons and first_gap is None:
                    first_gap = {"sequence": event["sequence"], "hash": event["hash"],
                                 "event": event["event"], "reasons": reasons}
        finally:
            # RQAlpha uses a process-global Environment. Restore this book.
            book.activate()
        state["historyAuditCursor"] = {"sequence": events[-1]["sequence"], "hash": events[-1]["hash"]}
        if first_gap is not None:
            state.setdefault("firstJournalHistoryGap", first_gap)
            state["performanceIntegrityTainted"] = True
        return {"checkedFromSequence": begin+1, "checkedThroughSequence": events[-1]["sequence"],
                "checkedThroughHash": events[-1]["hash"], "firstGapThisAudit": first_gap,
                "firstPersistedGap": state.get("firstJournalHistoryGap")}

    def value(self, request, *, deadline_at=None):
        if type(request) is not dict or set(request) != {"id", "references"} or type(request["id"]) is not str or not request["id"]:
            raise ValueError("EXACT_IMMUTABLE_VALUATION_REQUEST_REQUIRED")
        if type(request["references"]) is not dict or set(request["references"])-{"calendar", "holdings", "carryActions"}:
            raise ValueError("VALUATION_REFERENCES_SHAPE_INVALID")
        if not self.store.directory.is_dir() or not self.store.journal.is_file():
            raise FileNotFoundError("EXISTING_ACCOUNT_ONLY_NO_CREATE")
        with self.engine.storage.exclusive(self.store.directory):
            book, payload, events = self.store.restore()
            self.identity(payload, events)
            identity = code_identity()
            state = payload.setdefault("independentValuation", {"version": VERSION, "policy": copy.deepcopy(POLICY), "codeIdentity": identity, "observations": {}, "snapshotIndex": {}})
            if state["version"] != VERSION or state["policy"] != POLICY or state["codeIdentity"] != identity:
                raise ValueError("PERSISTED_VALUATION_POLICY_MISMATCH")
            old = state["observations"].get(request["id"])
            if old is not None:
                if old["requestHash"] != digest(request):
                    raise ValueError("IMMUTABLE_VALUATION_ID_CONFLICT")
                return dict(copy.deepcopy(old), idempotentReplay=True, appliedThisCall=False,
                            replayMeaning="HISTORICAL_FACT_NOT_A_NEW_CURRENT_NAV")
            times = [at(x) for x in (payload.get("nativeClockAt"), payload.get("futureL1", {}).get("lastDecisionAt"), state.get("lastAttemptAt")) if x]
            clock = self.clock(max(times) if times else None)
            wall = clock.sample()
            if deadline_at and wall > at(deadline_at):
                raise ValueError("VALUATION_DEADLINE_EXCEEDED")
            holdings = {p.order_book_id: dec(p.quantity) for p in book.portfolio.get_positions() if p.quantity}
            if any(q <= 0 or q % 1 for q in holdings.values()):
                raise ValueError("POSITIVE_INTEGER_LONG_HOLDINGS_ONLY")
            history = self.audit_journal_history(book, payload, events, state)
            funding = self.reconcile(book, payload)
            if history["firstPersistedGap"] is not None:
                funding["eligible"] = False
                funding["reasons"].append("AUTHORITATIVE_JOURNAL_INTERMEDIATE_ACCOUNTING_GAP")
            if not funding["eligible"]:
                state["performanceIntegrityTainted"] = True
                state.setdefault("firstPerformanceIntegrityGap", {"valuationId": request["id"], "reasons": copy.deepcopy(funding["reasons"])})
            if state.get("performanceIntegrityTainted"):
                funding["eligible"] = False
                funding["reasons"].append("PERSISTED_UNRESOLVED_FUNDING_OR_ACCOUNTING_HISTORY_GAP")
            refs, reader, quotes, gaps = request["references"], self.reader(wall), {}, []
            days = None
            supplied = refs.get("holdings", {})
            if type(supplied) is not dict or set(supplied)-set(holdings):
                raise ValueError("EXACT_HELD_SYMBOL_REFERENCES_ONLY")
            try:
                if holdings:
                    days, _ = reader.calendar(refs.get("calendar"), wall.date().isoformat())
                    reader.carry_action_requirement(book, refs.get("carryActions", {}), wall.date().isoformat())
            except (ValueError, KeyError, OSError) as exc:
                gaps.append({"scope": "CALENDAR_OR_CARRY_ACTIONS", "reason": type(exc).__name__+":"+str(exc)})
            for symbol in holdings:
                try:
                    entry = supplied.get(symbol)
                    if type(entry) is not dict or not {"capture", "metadata"} <= set(entry) or set(entry)-{"capture", "metadata", "listingDate"}:
                        raise ValueError("HELD_SYMBOL_CAPTURE_AND_METADATA_REQUIRED")
                    if days is None:
                        raise ValueError("CURRENT_CALENDAR_UNAVAILABLE")
                    reader.metadata(entry["metadata"], symbol, wall.date().isoformat(), days, entry.get("listingDate"))
                    quote = self.read_mark(reader, entry["capture"], symbol, wall)
                    previous = state.get("lastAcceptedSources", {}).get(symbol)
                    if previous and quote["evidence"].source_at < at(previous):
                        raise ValueError("MARK_SOURCE_CLOCK_REWIND")
                    quotes[symbol] = quote
                except (ValueError, KeyError, OSError) as exc:
                    gaps.append({"scope": symbol, "reason": type(exc).__name__+":"+str(exc)})
            if quotes and max(q["evidence"].source_at for q in quotes.values())-min(q["evidence"].source_at for q in quotes.values()) > timedelta(milliseconds=POLICY["maxBasketSourceSpanMs"]):
                gaps.append({"scope": "BASKET", "reason": "SOURCE_CLOCK_SPAN_EXCEEDS_DECLARED_5_SECONDS"})
            actual = clock.sample()
            if deadline_at and actual > at(deadline_at):
                raise ValueError("VALUATION_DEADLINE_EXCEEDED")
            for symbol, quote in quotes.items():
                try:
                    self.fresh(quote["evidence"], actual)
                except ValueError as exc:
                    gaps.append({"scope": symbol, "reason": str(exc)})
            result = {"id": request["id"], "requestHash": digest(request), "version": VERSION,
                      "attemptedAt": actual.isoformat(), "asOf": None, "status": "VALUATION_UNKNOWN",
                      "totalValueCny": None, "performanceNav": None, "performanceReturnSinceGenesis": None,
                      "cashCny": str(dec(book.portfolio.cash)), "sourceGaps": gaps,
                      "fundingReconciliation": funding, "codeIdentity": identity,
                      "journalHistoryAudit": history,
                      "sourceReceipts": copy.deepcopy(reader.used), "appliedThisCall": False,
                      "idempotentReplay": False, "realizedReturnOrLiquidationPriceClaim": False,
                      "lastCompleteSnapshotId": state.get("lastCompleteSnapshotId")}
            if gaps:
                result["carriedReferenceOnly"] = {"nativeSummary": book.summary(), "nativeClockAt": payload.get("nativeClockAt"),
                                                  "meaning": "UNCHANGED_HISTORICAL_MARKS_NOT_CURRENT_NAV"}
            else:
                reserved = sum((dec(o["reservedCash"]) for o in payload["orders"] if o["status"] == "STAGED_AWAITING_EXECUTION_EVIDENCE"), Decimal("0"))
                basis = {"cash": str(dec(book.portfolio.cash)), "units": str(dec(book.portfolio.units)),
                         "holdings": {s: str(q) for s, q in holdings.items()}, "trades": digest(payload["trades"]),
                         "reservedCash": str(reserved), "fees": str(dec(payload["fees"])),
                         "performanceIntegrityTainted": bool(state.get("performanceIntegrityTainted")),
                         "externalCashFlows": payload.get("externalCashFlows"), "cashFlows": payload.get("cashFlows")}
                key = digest({"basis": basis, "raw": {s: q["evidence"].raw_sha256 for s, q in quotes.items()}, "policy": POLICY})
                duplicate_id = state["snapshotIndex"].get(key)
                if duplicate_id:
                    previous = state["observations"][duplicate_id]
                    result = dict(copy.deepcopy(previous), id=request["id"], requestHash=digest(request),
                                  attemptedAt=actual.isoformat(), duplicateOf=duplicate_id, appliedThisCall=False,
                                  duplicateMeaning="ORIGINAL_ASOF_RETAINED_NOT_A_NEW_MARK")
                else:
                    if holdings:
                        book.proxy.calendar = [date.fromisoformat(d) for d in sorted(set(payload["calendar"]) | set(days))]
                        book.roll_day(actual, corporate_actions_clear=True)
                        payload["calendar"] = [d.isoformat() for d in book.proxy.calendar]
                        payload["calendarStatus"] = "SOURCE_RECEIPT_BOUND"
                    for symbol, quote in quotes.items():
                        book.mark(symbol, float(quote["price"]))
                    cash = dec(book.portfolio.cash)
                    market_value = sum((holdings[s]*quotes[s]["price"] for s in holdings), Decimal("0"))
                    total = cash+market_value
                    if abs(total-dec(book.portfolio.total_value)) > Decimal(".000001"):
                        raise ValueError("NATIVE_TOTAL_VALUE_RECONCILIATION_FAILED")
                    result.update(status="MARKED_COMPLETE", asOf=actual.isoformat(), totalValueCny=str(total),
                                  holdingsMarketValueCny=str(market_value), reservedCashCny=str(reserved),
                                  availableCashCny=str(cash-reserved), fundingReconciliation=funding,
                                  nativeUnitNetValueReference=str(book.portfolio.unit_net_value), appliedThisCall=True,
                                  valuationMeaning="ASYNCHRONOUS_SOURCE_SNAPSHOTS_WITH_EXPLICIT_CLOCKS_NOT_EXECUTABLE_NAV")
                    if funding["eligible"] and dec(book.portfolio.units) > 0:
                        nav = total/dec(book.portfolio.units)
                        result.update(performanceNav=str(nav), performanceReturnSinceGenesis=str(nav-1))
                    result["marks"] = {s: {"quantity": str(holdings[s]), "priceCny": str(q["price"]),
                        "sourceAt": q["evidence"].source_at.isoformat(), "obtainedAt": q["evidence"].obtained_at.isoformat(),
                        "rawSHA256": q["evidence"].raw_sha256, "captureReceipt": q["receipt"], "rawFile": q["rawFile"]} for s, q in quotes.items()}
                    payload.update(nativeState=book.state(), marks=dict(book.proxy.marks), summary=book.summary())
                    if holdings:
                        payload["nativeClockAt"] = actual.isoformat()
                    state["lastAcceptedSources"] = {s: q["evidence"].source_at.isoformat() for s, q in quotes.items()}
                    state["lastCompleteSnapshotId"] = request["id"]
                    state["snapshotIndex"][key] = request["id"]
            # Native serialization/calculation also precedes the last clock check.
            # A failure here discards this in-memory candidate; no event is appended.
            committed_at = clock.sample()
            if deadline_at and committed_at > at(deadline_at):
                raise ValueError("VALUATION_DEADLINE_EXCEEDED")
            if not gaps:
                for quote in quotes.values():
                    self.fresh(quote["evidence"], committed_at)
            result["attemptedAt"] = committed_at.isoformat()
            if result["status"] == "MARKED_COMPLETE" and not result.get("duplicateOf"):
                result["asOf"] = committed_at.isoformat()
                if holdings:
                    book.env.calendar_dt = book.env.trading_dt = committed_at
                    payload["nativeClockAt"] = committed_at.isoformat()
            state["lastAttemptAt"] = committed_at.isoformat()
            state["observations"][request["id"]] = copy.deepcopy(result)
            # Exact same authoritative journal; no trade/order/fee/funding mutation.
            # Append/fsync/snapshot uncertainty propagates. Reopen this same ID.
            self.store._commit("INDEPENDENT_SNAPSHOT_VALUATION", payload, events)
            return copy.deepcopy(result)


if __name__ == "__main__":
    print(json.dumps({"status": "UNBOUND_VALUATION_DRAFT", "version": VERSION,
                      "accountActions": 0, "networkCalls": 0, "ordersOrFundingCreated": 0}))
