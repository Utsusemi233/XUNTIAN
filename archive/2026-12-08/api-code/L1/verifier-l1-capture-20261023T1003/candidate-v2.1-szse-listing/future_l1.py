"""Future separately frozen L1 plans: journal-backed stage and one observation.

Import is inert. No CLI executes account actions. bind_existing() is explicit;
it never creates a journal, freezes a plan, collects data, or selects an account.
This is simulated L1 accounting, not broker fills or measured queue capacity.
"""
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
import copy
import hashlib
import importlib.util
import json
import re
import sys
import time

TZ = timezone(timedelta(hours=8))
INTEGRATION = 'FUTURE_RAW_L1_JOURNAL_NATIVE_V1_20261023_SZSE_XLSX_R1'
PENDING = "STAGED_AWAITING_EXECUTION_EVIDENCE"
CORE_FILE = Path(__file__).resolve().parent/"core/l1_conditional.py"
CORE_SHA = "7ed1e84bcdb082d88687e88cf4a7db3aa4c2778388f46cbadc046f40de8d286e"
ENGINE_PINS = {'__init__.py': 'fa9b4c024f65b855c6691228772cdef2fe2bea21b8f982632b8039cecce516c6', 'capture.py': '5f27cb919bda332906989bb499228d70e7659e7dd6e1475631d682879cb19eea', 'execution_routing.py': '9de5a5d1b63fc1193e844a1b5ebaf863c9ce2716b1f72c049547fae78b00b2b2', 'execution_timing.py': '7d4c09993dd7613c39bd6af91bda312b0261a75a4b4aa9dce580556bbd92334f', 'forward.py': '87185cec752f1621ba973999c8c607709a2a0c25700177d5eb08609a6deb30dd', 'input_paths.py': 'e60ca853db254ae1e49bfc5f86f0f878a7f8f5283283928c32404415f6ec93ed', 'listing_evidence.py': 'e5426364032a4dc3d6dc62e6e9db5f4690dd8f54bf28e67b54e68caaa27726df', 'market_rules.py': '372e9a249e01d2be89dcb5c2036f390b77a65b3f008c610af79067de5456c137', 'native.py': '1c7e70be4285a3392aadbd20fca917fc7dbe9931555a36370a6ca979bfe5b26a', 'replay.py': '192809f7a123b959bc37dcc34b452202ceb6cd341fe422feeac0e6b999baa063', 'source_contracts.py': 'f2c563ca99b0e6d5c8899609a728379541f712ea55dbef3f8f17af49775611bf', 'storage.py': '5c357846bc10cb6579b486b49f066a7ea58c79ec4650c9c6a8f10ebedea72551'}
COST_POLICY = {
    "id": "L1_NORMAL_CNY_A_FEES_V1_20261023",
    "commissionRate": "0.0003", "minimumCommissionCny": "5.00",
    "commissionIncludesExchangeHandling": True,
    "commissionBasis": "DECLARED_SIMULATION_BROKER_ASSUMPTION",
    "transferRate": "0.00001", "sellStampRateSince20230828": "0.0005",
    "sellStampRate20220701Through20230827": "0.001",
    "supportedSince": "2022-07-01", "rounding": "HALF_UP_CENT_PER_FEE",
    "calculator": "PINNED_PAPERLAB_FeeModel.calculate_ONLY_NO_BAR_MANIFEST",
    "partialFills": False,
}
_CORE = None


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canon(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha(canon(value).encode("utf-8"))


def at(value):
    if type(value) is not str:
        raise ValueError("AWARE_TIMESTAMP_STRING_REQUIRED")
    x = datetime.fromisoformat(value)
    if x.utcoffset() is None:
        raise ValueError("AWARE_TIMESTAMP_REQUIRED")
    return x.astimezone(TZ)


def dec(value):
    if type(value) not in (str, int, float) or type(value) is bool:
        raise ValueError("FINITE_PRICE_OR_MONEY_REQUIRED")
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("FINITE_PRICE_OR_MONEY_REQUIRED")
    return result


def core():
    global _CORE
    if sha(CORE_FILE.read_bytes()) != CORE_SHA:
        raise ValueError("L1_KERNEL_CODE_CHANGED")
    if _CORE is None:
        name = "_future_l1_pure_" + CORE_SHA[:16]
        spec = importlib.util.spec_from_file_location(name, CORE_FILE)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        _CORE = module
    return _CORE


def model_identity(policy):
    """Use verbatim in a FUTURE plan; not a freeze or execution operation."""
    k = core()
    p = k.ModelPolicy(**policy)
    p.check()
    if policy != asdict(p):
        raise ValueError("COMPLETE_POLICY_REQUIRED_NO_IMPLICIT_DEFAULTS")
    return {
        "id": k.MODEL, "integration": INTEGRATION, "policy": asdict(p),
        "codePins": {"future_l1.py": sha(Path(__file__).read_bytes()), "l1_conditional.py": CORE_SHA,
                     "paperlab": copy.deepcopy(ENGINE_PINS)},
        "sourcePins": copy.deepcopy(k.SOURCE_PINS), "costPolicy": copy.deepcopy(COST_POLICY),
        "supportedMarkets": ["SH_MAIN", "SZ_MAIN", "CHINEXT"],
        "clockPolicy": {"actualWallInsideLedgerLock": True, "monotonicNanoseconds": True,
                        "maximumWallVersusMonotonicLagMs": 5, "persistentNoWallRewind": True},
        "referencePolicy": "PINNED_RECEIPT_READER_CALENDAR_METADATA_NORMAL_BANDS_CARRY_NO_ACTIONS",
        "capacityClaim": "FIXED_100_SHARES_AND_25000_CNY_SIMULATION_CAP_NOT_OBSERVED_CAPACITY",
        "pricePolicy": "RAW_OPPOSITE_L1_ADVERSE_TICK_NO_BAR_NO_LAST_EQUALITY",
        "evidenceReuse": "GLOBAL_RAW_ENTITY_SHA256_CONSUMED_ONCE_IN_THIS_JOURNAL",
        "expiryPolicy": "DECLARED_ORDER_SCOPE_OR_DAY_EXPIRY_CLOSES_ONLY_L1_INTENT_NO_FILL",
    }


class _Clock:
    """A clock created only after the account lock and restore have succeeded."""
    def __init__(self, floor):
        self.origin = self.previous = datetime.now(TZ)
        self.nano = self.previous_nano = time.monotonic_ns()
        if floor and self.origin < at(floor):
            raise ValueError("PERSISTED_ACCOUNT_CLOCK_REWIND")

    def sample(self):
        wall, nano = datetime.now(TZ), time.monotonic_ns()
        expected = self.origin + timedelta(microseconds=(nano-self.nano)//1000)
        if nano < self.previous_nano or wall < self.previous or wall < expected-timedelta(milliseconds=5):
            raise ValueError("ACTUAL_WALL_OR_MONOTONIC_CLOCK_DISCONTINUITY")
        self.previous, self.previous_nano = wall, nano
        return wall


def _verify_engine(root):
    root = Path(root).resolve()
    for name, expected in ENGINE_PINS.items():
        if sha((root/name).read_bytes()) != expected:
            raise ValueError("PINNED_ENGINE_FILE_CHANGED_" + name)
    return root


def _load_engine(root):
    root = _verify_engine(root)
    name = "_future_l1_paperlab_" + digest({"root": str(root), "pins": ENGINE_PINS})[:20]
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, root/"__init__.py", submodule_search_locations=[str(root)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
            importlib.import_module(name+".storage")
            importlib.import_module(name+".forward")
        except Exception:
            for key in list(sys.modules):
                if key == name or key.startswith(name+"."):
                    del sys.modules[key]
            raise
    return SimpleNamespace(root=root, storage=sys.modules[name+".storage"],
                           forward=sys.modules[name+".forward"],
                           rules=sys.modules[name+".market_rules"],
                           fees=sys.modules[name+".replay"].FeeModel)


def bind_existing(profile):
    """Future writer supplies an explicit existing ledger identity; no reads here.

    Engine definitions are checked/imported, but no AccountStore method is called.
    No source, plan, order, genesis, writer ACK or scheduling is created.
    """
    required = {"schema", "writerIdentity", "accountDirectory", "accountId", "genesisSha256", "enginePackageDir"}
    if type(profile) is not dict or set(profile) != required or profile["schema"] != "FUTURE_L1_BINDING_V1":
        raise ValueError("EXPLICIT_COMPLETE_EXISTING_LEDGER_BINDING_REQUIRED")
    if type(profile["writerIdentity"]) is not str or not profile["writerIdentity"].strip() or not re.fullmatch(r"[0-9a-f]{64}", profile["genesisSha256"]):
        raise ValueError("WRITER_AND_GENESIS_PIN_REQUIRED")
    if not Path(profile["accountDirectory"]).is_absolute():
        raise ValueError("EXPLICIT_ABSOLUTE_EXISTING_LEDGER_PATH_REQUIRED")
    engine = _load_engine(profile["enginePackageDir"])
    if profile["accountId"] != engine.storage.ACCOUNT_ID:
        raise ValueError("ACCOUNT_ID_MISMATCH")
    return _Operations(engine, engine.storage.AccountStore(profile["accountDirectory"]), copy.deepcopy(profile))


class _Operations:
    def __init__(self, engine, store, profile):
        self.engine, self.store, self.profile = engine, store, profile

    def _restore(self):
        _verify_engine(self.engine.root)
        book, payload, events = self.store.restore()
        if events[0]["hash"] != self.profile["genesisSha256"] or payload["accountId"] != self.profile["accountId"]:
            raise ValueError("EXACT_EXISTING_ACCOUNT_GENESIS_MISMATCH")
        if payload.get("purpose") != "PRINCIPAL_FORWARD_PAPER_ACCOUNT":
            raise ValueError("PRINCIPAL_EXISTING_LEDGER_REQUIRED")
        if str(self.store.directory.resolve()) != str(Path(self.profile["accountDirectory"]).resolve()):
            raise ValueError("EXISTING_LEDGER_PATH_MISMATCH")
        return book, payload, events

    @staticmethod
    def _floor(payload):
        times = [at(x) for x in (payload.get("nativeClockAt"), payload.get("futureL1", {}).get("lastDecisionAt")) if x]
        return max(times).isoformat() if times else None

    def _expire(self, payload, wall):
        # Reuse the existing order expiry rule, restricted to this new model.
        # No native day roll, no trade, and no changes to original bar/R006 orders.
        subset = {"orders": [o for o in payload["orders"] if o.get("executionIntegration") == INTEGRATION],
                  "plans": payload.get("plans", {})}
        return self.engine.storage.AccountStore.expire_pending(subset, wall)

    def _plan(self, payload, order, wall, events):
        plan = payload.get("plans", {}).get(order.get("planId"))
        if not plan or plan.get("classification") != "FORWARD_PLAN" or plan.get("authorTrack") != "PRINCIPAL":
            raise ValueError("NEW_FROZEN_PRINCIPAL_PLAN_REQUIRED")
        required = getattr(self, "_required_writer_plan", None)
        if required is not None and (plan.get("id") != required["id"] or plan["fileSha256"] != required["sha256"]):
            raise ValueError("WRITER_SUPPLIED_PLAN_DIFFERS_FROM_AUTHORITATIVE_FREEZE")
        raw = Path(plan["sourceBytesArchive"]).read_bytes()
        frozen = json.loads(raw.decode("utf-8-sig"))
        if sha(raw) != plan["fileSha256"] or any(plan.get(k) != v for k, v in frozen.items()):
            raise ValueError("EXACT_FROZEN_PLAN_BYTES_REQUIRED")
        if order not in frozen.get("orders", []):
            raise ValueError("EXACT_ORDER_NOT_IN_FROZEN_PLAN")
        model = frozen.get("executionModel", {})
        if model != model_identity(model.get("policy", {})):
            raise ValueError("COMPLETE_FROZEN_L1_POLICY_CODE_OR_COST_IDENTITY_MISMATCH")
        account = {"writerIdentity": self.profile["writerIdentity"], "accountId": self.profile["accountId"],
                   "genesisSha256": self.profile["genesisSha256"],
                   "accountDirectory": str(Path(self.profile["accountDirectory"]).resolve())}
        if frozen.get("executionBinding") != account:
            raise ValueError("FROZEN_PLAN_WRITER_ACCOUNT_BINDING_MISMATCH")
        known, saved, imported = (at(plan[x]) for x in ("inputKnownAt", "decisionSavedAt", "importedAt"))
        if not at(payload["createdAt"]) <= saved <= imported < wall or known > saved:
            raise ValueError("PLAN_FREEZE_MUST_PRECEDE_ACCEPTANCE_NO_BACKFILL")
        first_frozen = next((event for event in events if event["payload"].get("plans", {}).get(plan["id"], {}).get("fileSha256") == plan["fileSha256"]), None)
        if first_frozen is None:
            raise ValueError("AUTHORITATIVE_PLAN_FREEZE_EVENT_REQUIRED")
        freeze_at = max(imported, at(first_frozen["recordedAt"]))
        if freeze_at >= wall:
            raise ValueError("ACTUAL_PLAN_FREEZE_MUST_PRECEDE_ACCEPTANCE")
        timing = frozen.get("executionTiming", {})
        if set(timing) != {"stageNotBefore", "stageDeadlineAt", "observeDeadlineAt"}:
            raise ValueError("FROZEN_COMPLETE_STAGE_AND_OBSERVATION_WINDOWS_REQUIRED")
        start, stage_end, obs_end = (at(timing[x]) for x in ("stageNotBefore", "stageDeadlineAt", "observeDeadlineAt"))
        expiry = at(order["expiresAt"])
        if not imported < start <= stage_end < obs_end <= expiry <= at(plan["decisionScopeExpiresAt"]):
            raise ValueError("FROZEN_WINDOW_ORDER_OR_SCOPE_INVALID")
        if len({x.date() for x in (start, stage_end, obs_end, expiry)}) != 1:
            raise ValueError("V1_SAME_DAY_ORDER_REQUIRED")
        return plan, core().ModelPolicy(**model["policy"]), timing, freeze_at

    def _capture(self, reader, ref, symbol):
        # The production ReceiptReader refuses synthetic/seen/test receipts.
        record, _ = reader.load(ref, "FUTURE_L1_RAW_CAPTURE")
        receipt_bytes = Path(ref["path"]).read_bytes()
        if sha(receipt_bytes) != ref["sha256"] or json.loads(receipt_bytes.decode("utf-8-sig")) != record:
            raise ValueError("CAPTURE_CHANGED_WHILE_LOADING")
        raw = sys.modules[self.engine.forward.__package__+".source_contracts"].raw_entity(record)
        definitions = {name: (self.engine.root.parents[1]/"data"/"source_contract_20261022"/name).read_bytes()
                       for name in core().SOURCE_PINS}
        evidence = core().adapt_sina(receipt_bytes, raw, symbol, definitions)
        return evidence, receipt_bytes, raw, definitions

    def _qualify(self, reader, refs, symbol, wall, book):
        if type(refs) is not dict or not {"calendar", "metadata", "quote"} <= set(refs) or set(refs)-{"calendar", "metadata", "quote", "listingDate", "carryActions"}:
            raise ValueError("ACTUAL_QUALIFICATION_RECEIPT_REFERENCES_REQUIRED")
        day = wall.date().isoformat()
        days, _ = reader.calendar(refs["calendar"], day)
        reader.metadata(refs["metadata"], symbol, day, days, refs.get("listingDate"))
        row, _, _ = reader.quote(refs["quote"], symbol, wall, maximum_age=120)
        action_times, scope = reader.carry_action_requirement(book, refs.get("carryActions", {}), day)
        evidence, receipt, raw, definitions = self._capture(reader, refs["quote"]["book"], symbol)
        if evidence.source_at.date() != wall.date():
            raise ValueError("SAME_DAY_L1_PACKET_REQUIRED")
        rule = self.engine.rules.normal_limit_rule(symbol)
        if rule.market not in ("SH_MAIN", "SZ_MAIN", "CHINEXT"):
            raise ValueError("V1_MAIN_OR_CHINEXT_ONLY_STAR_AND_BSE_UNSUPPORTED")
        # No synthetic normalized bid/ask is allowed to replace the raw packet.
        if (dec(row["bid_price1"]), dec(row["ask_price1"])) != (evidence.bid, evidence.ask):
            raise ValueError("QUALIFICATION_AND_EXACT_RAW_BOOK_DISAGREE")
        return SimpleNamespace(days=days, row=row, scope=scope, rule=rule, book=evidence,
                               receipt=receipt, raw=raw, definitions=definitions)

    @staticmethod
    def _fresh(q, wall, policy):
        k = core()
        b = q.book
        if not b.source_at <= b.obtained_at <= wall or b.capture_started_at > b.obtained_at:
            raise ValueError("L1_CAPTURE_OR_OBTAINED_CLOCK_AFTER_ACTUAL_DECISION")
        if k.session(wall) is None or len({k.session(x) for x in (b.source_at, b.capture_started_at, b.obtained_at, wall)}) != 1:
            raise ValueError("SAME_CONTINUOUS_SESSION_REQUIRED")
        if wall-b.source_at > timedelta(milliseconds=policy.max_source_age_ms) or wall-b.obtained_at > timedelta(milliseconds=policy.max_receipt_age_ms):
            raise ValueError("STALE_L1_AT_ACTUAL_DECISION")
        if not Decimal("0") < b.bid < b.ask:
            raise ValueError("NORMAL_POSITIVE_UNCROSSED_L1_REQUIRED")

    @staticmethod
    def _within(rule, row, price):
        if price <= 0 or price % Decimal(".01") or not dec(row["low_limit"]) <= price <= dec(row["high_limit"]):
            raise ValueError("TICK_OR_DAILY_PRICE_BAND_VIOLATION")

    @staticmethod
    def _cage(rule, evidence, side, price):
        benchmark = evidence.ask if side == "BUY" else evidence.bid
        threshold = rule.cage(float(benchmark), side)
        if (side == "BUY" and price > threshold) or (side == "SELL" and price < threshold):
            raise ValueError("CONTINUOUS_ACCEPTANCE_OR_EXECUTION_PRICE_CAGE_VIOLATION")

    def _fees(self, day, side, price, quantity):
        return self.engine.fees().calculate(day, side, float(price), quantity)

    def _roll(self, book, payload, q, wall):
        merged = sorted(set(payload["calendar"]) | set(q.days))
        book.proxy.calendar = [date.fromisoformat(x) for x in merged]
        book.roll_day(wall, corporate_actions_clear=True)  # obtained via carry_action_requirement above
        payload["calendar"] = merged
        payload["calendarStatus"] = "SOURCE_RECEIPT_BOUND"

    @staticmethod
    def _bound_time(wall, limit, caller_deadline, expiry):
        deadlines = [at(limit), at(expiry)]
        if caller_deadline is not None:
            deadlines.append(at(caller_deadline))
        # Deadline equality is allowed; expiry equality is never executable.
        if wall > min(deadlines) or wall >= at(expiry):
            raise ValueError("ACTUAL_LOCKED_DECISION_AFTER_FROZEN_OR_TIGHTER_DEADLINE")

    @staticmethod
    def _sync(book, payload, wall):
        payload["nativeState"] = book.state()
        payload["marks"] = dict(book.proxy.marks)
        payload["summary"] = book.summary()
        payload["nativeClockAt"] = wall.isoformat()
        payload.setdefault("futureL1", {})["lastDecisionAt"] = wall.isoformat()

    def stage(self, request, references, *, deadline_at=None):
        """Exact future frozen order, actual acceptance and fee-inclusive reservation."""
        request = copy.deepcopy(request)
        required = {"id", "planId", "symbol", "side", "quantity", "limitPrice", "expiresAt", "budgetCny", "maxFeesCny"}
        if type(request) is not dict or set(request) != required or not isinstance(request["id"], str) or not request["id"]:
            raise ValueError("EXACT_V1_ORDER_SCHEMA_REQUIRED")
        with self.engine.storage.exclusive(self.store.directory):
            book, payload, events = self._restore()
            old = next((o for o in payload["orders"] if o["id"] == request["id"]), None)
            if old:
                if old.get("requestHash") != digest(request) or old.get("executionIntegration") != INTEGRATION:
                    raise ValueError("ORDER_ID_CONFLICT_OR_DIFFERENT_MODEL")
                return dict(copy.deepcopy(old), idempotentReplay=True, appliedThisCall=False)
            clock = _Clock(self._floor(payload))
            wall = clock.sample()
            plan, policy, timing, freeze_at = self._plan(payload, request, wall, events)
            if wall < at(timing["stageNotBefore"]):
                raise ValueError("BEFORE_FROZEN_STAGE_WINDOW")
            self._bound_time(wall, timing["stageDeadlineAt"], deadline_at, request["expiresAt"])
            if request["side"] not in ("BUY", "SELL") or type(request["quantity"]) is not int or request["quantity"] != policy.quantity_cap:
                raise ValueError("V1_EXPLICIT_SIDE_AND_100_SHARE_CAP_REQUIRED")
            reader = self.engine.forward.ReceiptReader(wall)
            q = self._qualify(reader, references, request["symbol"], wall, book)
            if not freeze_at < q.book.capture_started_at:
                raise ValueError("ACCEPTANCE_CAPTURE_MUST_START_AFTER_ACTUAL_PLAN_FREEZE")
            limit, qty, side = dec(request["limitPrice"]), request["quantity"], request["side"]
            if not q.rule.valid_quantity(side, qty, book.position(request["symbol"]).quantity):
                raise ValueError("NORMAL_LOT_RULE_VIOLATION")
            if limit*qty > dec(policy.gross_notional_cap_cny):
                raise ValueError("V1_FIXED_NOTIONAL_CAP_EXCEEDED")
            self._within(q.rule, q.row, limit)
            self._cage(q.rule, q.book, side, limit)
            self._roll(book, payload, q, wall)
            fees = self._fees(wall.date().isoformat(), side, limit, qty)
            total_fee = sum(dec(v) for v in fees.values())
            if dec(request["maxFeesCny"]) < total_fee or dec(request["budgetCny"]) < 0:
                raise ValueError("FROZEN_FEE_BUDGET_EXCEEDED")
            reserve = limit*qty+total_fee if side == "BUY" else max(total_fee-limit*qty, Decimal("0"))
            if reserve > dec(request["budgetCny"]):
                raise ValueError("FEE_INCLUSIVE_ORDER_BUDGET_EXCEEDED")
            expired = self._expire(payload, wall)
            pending = [o for o in payload["orders"] if o["status"] == PENDING]
            reserved_cash = sum(dec(o["reservedCash"]) for o in pending)
            if reserve+reserved_cash > dec(book.summary()["cash"]):
                raise ValueError("INSUFFICIENT_UNRESERVED_CASH")
            sell_reserved = sum(o["quantity"] for o in pending if o["side"] == "SELL" and o["symbol"] == request["symbol"])
            if side == "SELL" and qty+sell_reserved > book.position(request["symbol"]).closable:
                raise ValueError("T_PLUS_1_OR_RESERVED_INVENTORY")
            actual = clock.sample()  # after receipt reading, native rollover, costs and inventory checks
            self._bound_time(actual, timing["stageDeadlineAt"], deadline_at, request["expiresAt"])
            self._fresh(q, actual, policy)
            expired = sorted(set(expired+self._expire(payload, actual)))
            order = dict(request, requestHash=digest(request), stagedAt=actual.isoformat(),
                         reservedCash=float(reserve), status=PENDING, authorTrack="PRINCIPAL",
                         executionIntegration=INTEGRATION, executionModel=core().MODEL,
                         planFileSha256=plan["fileSha256"], executionIdentity=digest(plan["executionModel"]),
                         costAssumptions=copy.deepcopy(COST_POLICY), rulePolicyVersion=self.engine.rules.RULE_POLICY,
                         acceptance={"rawSHA256": q.book.raw_sha256, "captureReceiptSHA256": q.book.capture_receipt_sha256,
                                     "sourceAt": q.book.source_at.isoformat(), "obtainedAt": q.book.obtained_at.isoformat(),
                                     "bands": [q.row["low_limit"], q.row["high_limit"]], "references": copy.deepcopy(references),
                                     "sourceReceipts": copy.deepcopy(reader.used)},
                         realBrokerFill=False, observedQueueCapacity=False)
            order["expiredL1IntentsReleasedThisStage"] = expired
            payload["orders"].append(order)
            payload["executionStatus"] = "FUTURE_L1_STAGED_NO_REAL_BROKER_OR_QUEUE_CAPACITY_CLAIM"
            self._sync(book, payload, actual)
            self.store._commit("FUTURE_L1_ORDER_STAGED", payload, events)
            return copy.deepcopy(order)

    def observe(self, request, *, deadline_at=None):
        """One raw capture, one precise order, one durable id; no collection/retry."""
        request = copy.deepcopy(request)
        if type(request) is not dict or set(request) != {"id", "orderId", "references"} or any(type(request[k]) is not str or not request[k] for k in ("id", "orderId")):
            raise ValueError("EXACT_SINGLE_L1_OBSERVATION_SCHEMA_REQUIRED")
        with self.engine.storage.exclusive(self.store.directory):
            book, payload, events = self._restore()
            state = payload.setdefault("futureL1", {})
            observations = state.setdefault("observations", {})
            previous = observations.get(request["id"])
            if previous:
                if previous["requestHash"] != digest(request):
                    raise ValueError("OBSERVATION_ID_CONFLICT")
                return dict(copy.deepcopy(previous), idempotentReplay=True, appliedThisCall=False)
            order = next((x for x in payload["orders"] if x["id"] == request["orderId"]), None)
            if not order or order.get("executionIntegration") != INTEGRATION:
                raise ValueError("EXACT_FUTURE_L1_ORDER_REQUIRED_R006_UNSUPPORTED")
            if order["status"] != PENDING:
                return {"id": request["id"], "status": "AUTHORITATIVE_TERMINAL_ORDER", "order": copy.deepcopy(order), "appliedThisCall": False}
            clock = _Clock(self._floor(payload))
            wall = clock.sample()
            closed = self._expire(payload, wall)
            if order["id"] in closed:
                result = {"id": request["id"], "requestHash": digest(request), "status": "EXPIRED_L1_INTENT_NO_FILL",
                          "order": copy.deepcopy(order), "newTrades": [], "closedOrders": closed,
                          "processedAt": wall.isoformat(), "appliedThisCall": True}
                observations[request["id"]] = copy.deepcopy(result)
                state["lastDecisionAt"] = wall.isoformat()
                self.store._commit("FUTURE_L1_EXPIRED_INTENT", payload, events)
                return result
            terms = {k: order[k] for k in ("id", "planId", "symbol", "side", "quantity", "limitPrice", "expiresAt", "budgetCny", "maxFeesCny")}
            plan, policy, timing, _ = self._plan(payload, terms, wall, events)
            if (order.get("planFileSha256") != plan["fileSha256"] or order.get("executionIdentity") != digest(plan["executionModel"])
                or order.get("costAssumptions") != COST_POLICY or order.get("executionModel") != core().MODEL
                or order.get("rulePolicyVersion") != self.engine.rules.RULE_POLICY):
                raise ValueError("STAGED_PLAN_OR_POLICY_IDENTITY_CHANGED")
            staged = at(order["stagedAt"])
            if not at(timing["stageNotBefore"]) <= staged <= at(timing["stageDeadlineAt"]) or staged >= wall:
                raise ValueError("AUTHORITATIVE_STAGE_TIME_OUTSIDE_FROZEN_WINDOW")
            self._bound_time(wall, timing["observeDeadlineAt"], deadline_at, order["expiresAt"])
            reader = self.engine.forward.ReceiptReader(wall)
            q = self._qualify(reader, request["references"], order["symbol"], wall, book)
            if order["acceptance"]["bands"] != [q.row["low_limit"], q.row["high_limit"]]:
                raise ValueError("ACCEPTANCE_AND_EXECUTION_DAILY_BANDS_CHANGED")
            consumed = state.setdefault("consumedRaw", {})
            if q.book.raw_sha256 in consumed:
                result = {"id": request["id"], "requestHash": digest(request), "status": "RAW_ALREADY_CONSUMED", "newTrades": [],
                          "originalConsumption": copy.deepcopy(consumed[q.book.raw_sha256]), "appliedThisCall": False,
                          "closedOrders": closed, "processedAt": wall.isoformat()}
                observations[request["id"]] = copy.deepcopy(result)
                state["lastDecisionAt"] = wall.isoformat()
                self.store._commit("FUTURE_L1_DUPLICATE_EVIDENCE", payload, events)
                return result
            # This is the raw entry, not a caller-built BookEvidence or known flag.
            candidate = core().evaluate_capture(q.receipt, q.raw, order["symbol"], q.definitions,
                side=order["side"], quantity=order["quantity"], limit_price_cny=str(order["limitPrice"]),
                staged_at=order["stagedAt"], expires_at=order["expiresAt"], simulated_decision_at=wall.isoformat(), policy=policy)
            self._roll(book, payload, q, wall)
            price = dec(candidate["hypotheticalPriceCny"]) if candidate["status"] == "MODEL_MATCH_ASSUMPTION" else None
            fees = None
            if price is not None:
                self._within(q.rule, q.row, price)
                self._cage(q.rule, q.book, order["side"], price)
                fees = self._fees(wall.date().isoformat(), order["side"], price, order["quantity"])
                total_fee = sum(dec(x) for x in fees.values())
                if total_fee > dec(order["maxFeesCny"]):
                    raise ValueError("ACTUAL_L1_FEE_BUDGET_EXCEEDED")
                pending = [o for o in payload["orders"] if o["status"] == PENDING and o["id"] != order["id"]]
                if order["side"] == "BUY":
                    debit = price*order["quantity"]+total_fee
                    if debit > dec(order["budgetCny"]) or debit > dec(order["reservedCash"]) or debit+sum(dec(o["reservedCash"]) for o in pending) > dec(book.summary()["cash"]):
                        raise ValueError("FEE_INCLUSIVE_DEBIT_RESERVATION_OR_CASH_VIOLATION")
                else:
                    reserved = sum(o["quantity"] for o in pending if o["side"] == "SELL" and o["symbol"] == order["symbol"])
                    if order["quantity"]+reserved > book.position(order["symbol"]).closable:
                        raise ValueError("T_PLUS_1_OR_RESERVED_INVENTORY")
                    if dec(book.summary()["cash"])+price*order["quantity"]-total_fee < sum(dec(o["reservedCash"]) for o in pending):
                        raise ValueError("SELL_PROCEEDS_CANNOT_COVER_FEES_AND_OTHER_RESERVATIONS")
            actual = clock.sample()  # all parsing, qualification and matching precede actual simulated fill
            self._bound_time(actual, timing["observeDeadlineAt"], deadline_at, order["expiresAt"])
            if actual < max(staged, q.book.source_at, q.book.obtained_at, wall):
                raise ValueError("ACTUAL_FILL_PRECEDES_STATE_OR_EVIDENCE")
            # Re-evaluate temporal gates at the final actual clock; a result is never
            # retained after final deadline/staleness failure.
            final = core().evaluate_capture(q.receipt, q.raw, order["symbol"], q.definitions,
                side=order["side"], quantity=order["quantity"], limit_price_cny=str(order["limitPrice"]),
                staged_at=order["stagedAt"], expires_at=order["expiresAt"], simulated_decision_at=actual.isoformat(), policy=policy)
            result = {"id": request["id"], "requestHash": digest(request), "orderId": order["id"],
                      "status": "NO_FILL", "reason": final["reason"], "modelResult": final, "newTrades": [],
                      "closedOrders": closed,
                      "processedAt": actual.isoformat(), "sourceReceipts": copy.deepcopy(reader.used), "appliedThisCall": False,
                      "realBrokerFill": False, "observedQueueCapacity": False}
            if final["status"] == "MODEL_MATCH_ASSUMPTION":
                if price is None or price != dec(final["hypotheticalPriceCny"]) or fees is None:
                    raise ValueError("FINAL_MATCH_DIFFERS_FROM_VALIDATED_PRICE")
                execution_id = "future_l1_"+digest({"orderId": order["id"], "rawSHA256": q.book.raw_sha256})[:24]
                # Original NativeBook.apply is the production implementation.
                book.apply(order["id"], execution_id, order["symbol"], order["side"], order["quantity"], float(price), fees, actual)
                trade = {"executionId": execution_id, "orderId": order["id"], "planId": order["planId"], "authorTrack": "PRINCIPAL",
                         "symbol": order["symbol"], "side": order["side"], "quantity": order["quantity"], "executionPrice": float(price),
                         "fees": fees, "simulatedExecutionAt": actual.isoformat(), "sourceOccurredAt": q.book.source_at.isoformat(),
                         "actualObtainedAt": q.book.obtained_at.isoformat(), "rawSHA256": q.book.raw_sha256,
                         "captureReceiptSHA256": q.book.capture_receipt_sha256, "observationId": request["id"],
                         "orderStagedAt": order["stagedAt"], "planFileSha256": plan["fileSha256"],
                         "executionIdentity": order["executionIdentity"], "executionModel": core().MODEL, "integration": INTEGRATION,
                         "costAssumptions": copy.deepcopy(COST_POLICY), "capacityAssumption": policy.capacity_policy,
                         "rawDepthUnit": "UNVERIFIED_RAW_COUNT_NOT_USED_AS_ACTUAL_CAPACITY", "realBrokerFill": False,
                         "sourceReceipts": copy.deepcopy(reader.used), "corporateActionScope": q.scope}
                payload["trades"].append(trade)
                payload["fees"] = round(payload["fees"]+sum(fees.values()), 2)
                order.update(status="FILLED", reservedCash=0.0, executionId=execution_id, closedAt=actual.isoformat(), reason=final["reason"])
                result.update(status="SIMULATED_L1_FILLED", newTrades=[trade], appliedThisCall=True)
            consumed[q.book.raw_sha256] = {"orderId": order["id"], "observationId": request["id"], "processedAt": actual.isoformat(),
                                          "captureReceiptSHA256": q.book.capture_receipt_sha256, "outcome": result["status"]}
            observations[request["id"]] = copy.deepcopy(result)
            payload["executionStatus"] = "FUTURE_L1_FINITE_SIMULATED_OBSERVATION_NO_BROKER_FILL_CLAIM"
            self._sync(book, payload, actual)
            # If append/fsync/snapshot is uncertain, propagate. Reopen and read
            # the same immutable id; do not create a fresh id or a second account.
            self.store._commit("FUTURE_L1_OBSERVATION", payload, events)
            return copy.deepcopy(result)


if __name__ == "__main__":
    print(json.dumps({"status": "UNBOUND_ADAPTER", "integration": INTEGRATION,
                      "accountActions": 0, "networkCalls": 0, "newFrozenPlans": 0}))
