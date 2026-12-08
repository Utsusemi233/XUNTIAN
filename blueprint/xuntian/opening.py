"""Source-bound call-auction paper replay. V1 keeps its original 09:30 semantics.

Admission is separate from the shared NativeBook matcher. A raw day-open price
does not establish an auction trade, queue priority, or an account commission.
Facts are explicit extracted SourceArtifacts, including their derivation clocks;
bindings identify a field, role, unit and applicable scope, not just a URL.
"""
from __future__ import annotations

from datetime import datetime, time

from .experience import build_research_packet
from .market import CN_TIMEZONE, timestamp
from .simulation import ResearchSimulation, CLASSIFICATION, _copy, _hash, _integer, _number


AUCTION_MODEL = "SOURCE_BOUND_OPENING_CALL_AUCTION_REPLAY_V2"
OBSERVED_REPLAY = "OBSERVED_PAPER_REPLAY"
OBSERVED_ADMISSION = "OBSERVED_EVIDENCE_ADMISSION_ONLY"
CLOCK_FIELDS = ("auction_start", "submission_deadline", "auction_event")
RULE_FIELDS = {
    "market": ("exchange_rule", "market"), "native_tplus": ("exchange_rule", "days"),
    "buy_minimum": ("exchange_rule", "shares"), "buy_increment": ("exchange_rule", "shares"),
    "sell_minimum": ("exchange_rule", "shares"), "sell_increment": ("exchange_rule", "shares"),
    "maximum_order_quantity": ("exchange_rule", "shares"), "tick_size": ("exchange_rule", "CNY"),
    "allow_full_residual_sell": ("exchange_rule", "boolean"),
    "opening_auction_limit_orders_supported": ("exchange_rule", "boolean"),
    "listing_eligible": ("security_status", "boolean"), "special_status": ("security_status", "status"),
    "limit_up": ("security_status", "CNY"), "limit_down": ("security_status", "CNY"),
}
FEE_FIELDS = {
    "markets": ("account_commission", "markets"),
    "commission_rate": ("account_commission", "ratio"),
    "minimum_commission": ("account_commission", "CNY"),
    "commission_inclusions": ("account_commission", "fee_components"),
    "stamp_tax_buy_rate": ("statutory_fee", "ratio"),
    "stamp_tax_sell_rate": ("statutory_fee", "ratio"), "transfer_rate": ("statutory_fee", "ratio"),
}
RISK_FIELDS = {k: ("research_assumption", unit) for k, unit in (
    ("max_position_weight", "ratio"), ("max_gross_weight", "ratio"),
    ("max_drawdown", "ratio"), ("drawdown_entry_buffer", "ratio"),
    ("max_open_participation", "ratio"), ("max_position_quantity", "shares"),
    ("max_observation_delay_seconds", "seconds"))}
QUOTE_FIELDS = {
    "open": ("auction_execution", "CNY"), "event_at": ("auction_execution", "timestamp"),
    "scope": ("auction_execution", "phase"), "opening_volume_shares": ("auction_capacity", "shares"),
    "quote_at": ("market_quote", "timestamp"), "price_basis": ("market_quote", "price_basis"),
    "observed": ("market_quote", "boolean"), "stale": ("market_quote", "boolean"),
    "trade_status": ("security_status", "status"), "tradable": ("security_status", "boolean"),
}
CAPACITY_FIELDS = {"volume_shares": ("auction_capacity", "shares"),
                   "scope": ("auction_capacity", "phase"), "unit": ("auction_capacity", "unit"),
                   "event_at": ("auction_capacity", "timestamp")}


def _sources(rows):
    # Packet visibility is recomputed, including transitive dependencies.
    return [{k: _copy(v) for k, v in row.items() if k not in {"available_at", "availability_basis"}}
            for row in rows]


class EvidenceBindings:
    def __init__(self, packet, *, observed=False):
        self.packet = packet
        self.sources = {s["id"]: s for s in packet["sources"]}
        self.observed = observed
        self.used = set()

    def dependency(self, ref, cutoff, label):
        source = self.sources.get(ref)
        if not source:
            exclusion = next((s for s in self.packet["exclusions"] if s["id"] == ref), {})
            return label + ":SOURCE_UNAVAILABLE:" + str(ref) + ":" + ",".join(exclusion.get("reasons", []))
        if timestamp(source["available_at"]) > cutoff:
            return label + ":EVIDENCE_AFTER_REQUIRED_CUTOFF"
        lineage, todo = [], [ref]
        while todo:
            item = self.sources[todo.pop()]
            if item["id"] in lineage:
                continue
            lineage.append(item["id"])
            if self.observed and (item["coverage"].get("synthetic") is True
                                  or item["source_uri"].startswith("synthetic:")):
                return label + ":SYNTHETIC_EVIDENCE_FOR_OBSERVED_REPLAY"
            todo.extend(item["source_refs"])
        self.used.update(lineage)
        return None

    def check(self, profile, field, role, unit, context, cutoff):
        binding = (profile or {}).get("bindings", {}).get(field)
        label = context.get("symbol", "general") + ":" + field
        if not isinstance(binding, dict):
            return label + ":MISSING_FIELD_BINDING"
        ref = binding.get("source_ref")
        problem = self.dependency(ref, cutoff, label)
        if problem:
            return problem
        source = self.sources[ref]
        fact = source.get("facts", {}).get(binding.get("field"))
        if not isinstance(fact, dict) or field not in profile:
            return label + ":BOUND_FACT_MISSING"
        if type(fact.get("value")) is not type(profile[field]) or fact["value"] != profile[field]:
            return label + ":BOUND_FACT_VALUE_MISMATCH"
        if fact.get("role") != role or fact.get("unit") != unit:
            return label + ":FACT_ROLE_OR_UNIT_MISMATCH"
        scope = fact.get("context", {})
        if any(scope.get(k) != v for k, v in context.items()):
            return label + ":FACT_SCOPE_MISMATCH"
        return None

    def profile(self, value, fields, context, cutoff):
        gaps = []
        if not isinstance(value, dict):
            return [context.get("symbol", "general") + ":" + field + ":PROFILE_MISSING" for field in fields]
        for field, (role, unit) in fields.items():
            problem = self.check(value, field, role, unit, context, cutoff)
            if problem:
                gaps.append(problem)
        refs = {b.get("source_ref") for b in value.get("bindings", {}).values() if isinstance(b, dict)}
        visible = [self.sources[r] for r in refs if r in self.sources]
        for ref in value.get("source_refs", []):
            problem = self.dependency(ref, cutoff, context.get("symbol", "general") + ":derivation")
            if problem:
                gaps.append(problem)
        if (not value.get("version") or not value.get("generated_at") or not value.get("available_at")
                or not value.get("source_refs") or not refs <= set(value["source_refs"])):
            gaps.append(context.get("symbol", "general") + ":VERSIONED_DERIVATION_METADATA_MISSING")
        elif (timestamp(value["generated_at"]) > timestamp(value["available_at"])
              or timestamp(value["available_at"]) > cutoff
              or any(timestamp(s["available_at"]) > timestamp(value["available_at"]) for s in visible)):
            gaps.append(context.get("symbol", "general") + ":DERIVATION_NOT_AVAILABLE_AT_REQUIRED_CUTOFF")
        return gaps


class SourceBoundOpeningSimulation(ResearchSimulation):
    """An explicitly versioned research consumer; never opens AccountStore.

    Matched auction volume is an ex-post participation ceiling for paper replay,
    not proof that a submitted order would have won an exchange queue.
    """
    EXECUTION_MODEL = AUCTION_MODEL

    def state(self):
        result = super().state()
        if (self.config["classification"] == OBSERVED_REPLAY and not self.opens
                and not hasattr(self, "_active_packet")):
            result["classification"] = OBSERVED_ADMISSION
        return result

    def __init__(self, *, clock_contract, evidence_sources=(), classification=CLASSIFICATION, **kwargs):
        if classification not in (CLASSIFICATION, OBSERVED_REPLAY):
            raise ValueError("UNKNOWN_OPENING_REPLAY_CLASSIFICATION")
        if classification == OBSERVED_REPLAY and (kwargs.get("initial_fills") or kwargs.get("initial_marks")):
            raise ValueError("OBSERVED_REPLAY_CANNOT_USE_SYNTHETIC_INITIAL_INVENTORY")
        super().__init__(classification=CLASSIFICATION, **kwargs)
        self.config.update(execution_model=AUCTION_MODEL, classification=classification,
                           clock_contract=_copy(clock_contract), evidence_sources=_sources(evidence_sources))
        self._config_hash = _hash(self.config)
        self.path[0].update(kind="ISOLATED_RESEARCH_INITIAL_CAPITAL", account=self.state())

    def _at(self, day, field):
        value = self.config["clock_contract"][field]
        clock = time.fromisoformat(value)
        return datetime.combine(datetime.fromisoformat(day).date(), clock,
                                clock.tzinfo or CN_TIMEZONE).astimezone(CN_TIMEZONE)

    def _execution_at(self, day):
        return self._at(day, "auction_event")

    def _validity_at(self, day, processed_at):
        return self._execution_at(day)

    def _packet(self, at, packet=None):
        if packet is not None and (packet.get("availability_mode") != "system_acquired"
                                   or timestamp(packet["cutoff"]) > timestamp(at)):
            raise ValueError("OPENING_REQUIRES_NONFUTURE_SYSTEM_ACQUIRED_PACKET")
        return build_research_packet(at, [*self.config["evidence_sources"],
                                          *_sources((packet or {}).get("sources", []))])

    def _clock_gaps(self, resolver, at, day):
        contract = self.config["clock_contract"]
        context = {"market": contract.get("market")}
        gaps = resolver.profile(contract, {k: ("exchange_rule", "local_time") for k in CLOCK_FIELDS}, context, at)
        if not contract.get("effective_from", "9999") <= day <= contract.get("effective_to", ""):
            gaps.append("CLOCK_OUTSIDE_EFFECTIVE_PERIOD")
        if not gaps:
            start, deadline, event = (self._at(day, k) for k in CLOCK_FIELDS)
            if not start < deadline <= event:
                gaps.append("INVALID_AUCTION_CLOCK_ORDER")
        return gaps

    def _next_entry_session(self, ready):
        at = timestamp(ready)
        resolver = EvidenceBindings(self._packet(ready), observed=self.config["classification"] == OBSERVED_REPLAY)
        for day in self.config["calendar"]:
            if day < at.astimezone(CN_TIMEZONE).date().isoformat():
                continue
            if self._clock_gaps(resolver, at, day):
                return None
            if at < self._at(day, "submission_deadline"):
                return day
        return None

    def register_intent(self, intent):
        result = super().register_intent(intent)
        saved = self.intents[intent["id"]]
        if "opening_plan" not in saved:
            day, ready = saved["entry_session"], intent["decision_ready_at"]
            resolver = EvidenceBindings(self._packet(ready), observed=self.config["classification"] == OBSERVED_REPLAY)
            gaps = self._clock_gaps(resolver, timestamp(ready), day or timestamp(ready).astimezone(CN_TIMEZONE).date().isoformat())
            saved["opening_plan"] = {"decision_ready_at": ready, "entry_session": day,
                                      "submission_deadline": self._at(day, "submission_deadline").isoformat() if day else None,
                                      "auction_event_at": self._execution_at(day).isoformat() if day else None,
                                      "clock_version": self.config["clock_contract"].get("version"),
                                      "gaps": gaps or ([] if day else ["NO_PLANNED_AUCTION_IN_CALENDAR"])}
        return {**result, "opening_plan": _copy(saved["opening_plan"])}

    def _quote_problem(self, quote, day, at, risk):
        if not quote or quote.get("session") != day:
            return "AUCTION_QUOTE_MISSING_OR_OLD_SESSION"
        if quote.get("price_basis") != "raw_cny":
            return "RAW_CNY_QUOTE_REQUIRED"
        if quote.get("scope") != "OPENING_AUCTION_PRINT":
            return "NOT_AN_OPENING_AUCTION_TRADE"
        if not quote.get("event_at") or timestamp(quote["event_at"]) != self._execution_at(day):
            return "EXACT_AUCTION_EVENT_TIME_NOT_ESTABLISHED"
        if quote.get("observed") is not True or quote.get("stale") is not False:
            return "AUCTION_NOT_OBSERVED_OR_STALE"
        if quote.get("trade_status") != "TRADING" or quote.get("tradable") is not True:
            return "SECURITY_TRADING_STATUS_NOT_VERIFIED"
        if not _integer(quote.get("opening_volume_shares")) or not _number(quote.get("open"), minimum=0.000001):
            return "POSITIVE_AUCTION_PRINT_AND_VOLUME_REQUIRED"
        if not all(quote.get(k) for k in ("quote_at", "acquired_at", "available_at")):
            return "QUOTE_ACQUISITION_CLOCKS_MISSING"
        event, quoted, acquired, available = (timestamp(quote[k]) for k in
                                               ("event_at", "quote_at", "acquired_at", "available_at"))
        if not event <= quoted <= acquired <= available <= at:
            return "AUCTION_QUOTE_NOT_YET_AVAILABLE_OR_CLOCK_ORDER_INVALID"
        if not _number(risk.get("max_observation_delay_seconds")):
            return "REPLAY_PROCESSING_BUDGET_UNKNOWN"
        if (at - available).total_seconds() > risk["max_observation_delay_seconds"]:
            return "PROCESSING_DELAY_EXCEEDS_VERSIONED_REPLAY_BUDGET"
        return None

    def _liquidity_problem(self, liquidity, symbol, day, processed_at):
        if (not liquidity or liquidity.get("scope") != "OPENING_AUCTION" or liquidity.get("unit") != "shares"
                or liquidity.get("symbol") != symbol or liquidity.get("session") != day
                or not _integer(liquidity.get("volume_shares"), 0) or not liquidity.get("id")
                or not liquidity.get("event_at") or timestamp(liquidity["event_at"]) != self._execution_at(day)):
            return "AUCTION_CAPACITY_UNKNOWN_NO_CUMULATIVE_VOLUME_FALLBACK"
        return None

    def _admit(self, day, quotes, capacities, at, packet, actions):
        resolver = EvidenceBindings(packet, observed=self.config["classification"] == OBSERVED_REPLAY)
        gaps, due = [], []
        quote_map = {q["symbol"]: q for q in quotes}
        capacity_map = {q["symbol"]: q for q in capacities}
        if len(quote_map) != len(quotes) or len(capacity_map) != len(capacities):
            raise ValueError("DUPLICATE_OPEN_QUOTE_OR_CAPACITY")
        for identity in self.intent_order:
            saved = self.intents[identity]
            if identity in self.results or (saved["entry_session"] and saved["entry_session"] > day):
                continue
            due.append(saved)
            request = saved["request"]
            ready = timestamp(request["decision_ready_at"])
            if ready > at:
                gaps.append(identity + ":DECISION_NOT_YET_READY")
            for ref in request["judgment"].get("source_refs", []):
                problem = resolver.dependency(ref, ready, identity + ":judgment")
                if problem:
                    gaps.append(problem)
            gaps.extend(saved["opening_plan"]["gaps"])
            # A missed fixed auction is terminal through the existing matcher.
            if saved["entry_session"] != day:
                continue
            gaps.extend(self._clock_gaps(resolver, ready, day))
            symbol = request["symbol"]
            rule = self.config["rules"].get(symbol, {}).get(day)
            market = self.config["clock_contract"].get("market")
            scope = {"symbol": symbol, "session": day, "market": market}
            gaps.extend(resolver.profile(rule, RULE_FIELDS, scope, ready))
            fees, risk = self.config["fees"], self.config["risk"]
            for fields, profile, context in ((FEE_FIELDS, fees, {"account_id": self.config["account_id"], "market": market}),
                                              (RISK_FIELDS, risk, {"account_id": self.config["account_id"]})):
                gaps.extend(resolver.profile(profile, fields, context, ready))
            if fees.get("commission_inclusions") != "ALL_IN_BROKER_EXCHANGE_REGULATORY":
                gaps.append(symbol + ":COMPLETE_ACCOUNT_COMMISSION_COMPOSITION_UNKNOWN")
            acceptance = request.get("acceptance", {})
            gaps.extend(resolver.profile(acceptance, {"order_acceptance_verified": ("order_eligibility", "boolean")},
                                         {**scope, "account_id": self.config["account_id"], "intent_id": identity}, ready))
            if acceptance.get("order_acceptance_verified") is not True:
                gaps.append(symbol + ":ACCOUNT_ORDER_ACCEPTANCE_NOT_VERIFIED")
            problem, _ = self._policy(request, day, self._execution_at(day))
            if problem:
                gaps.append(symbol + ":" + problem)
        # Every supplied quote can release a mark in the native consumer.
        for symbol, quote in quote_map.items():
            scope = {"symbol": symbol, "session": day}
            gaps.extend(resolver.profile(quote, QUOTE_FIELDS, scope, at))
            mark_cutoff = min([timestamp(s["request"]["decision_ready_at"]) for s in due] or [at])
            gaps.extend(resolver.profile(self.config["rules"].get(symbol, {}).get(day), RULE_FIELDS,
                {**scope, "market": self.config["clock_contract"].get("market")}, mark_cutoff))
            problem = self._quote_problem(quote, day, at, self.config["risk"])
            if problem:
                gaps.append(symbol + ":" + problem)
            binding = quote.get("bindings", {}).get("quote_at", {})
            source = resolver.sources.get(binding.get("source_ref"), {})
            if not quote.get("acquired_at") or quote.get("acquired_at") != source.get("acquired_at"):
                gaps.append(symbol + ":ACQUIRED_CLOCK_NOT_BOUND_TO_QUOTE_SOURCE")
        for saved in due:
            if saved["entry_session"] != day:
                continue
            symbol = saved["request"]["symbol"]
            if symbol not in quote_map:
                gaps.append(symbol + ":AUCTION_QUOTE_MISSING")
            capacity = capacity_map.get(symbol)
            gaps.extend(resolver.profile(capacity, CAPACITY_FIELDS, {"symbol": symbol, "session": day}, at))
            problem = self._liquidity_problem(capacity, symbol, day, at)
            if problem:
                gaps.append(symbol + ":" + problem)
        last_day = self.book.env.trading_dt.date().isoformat()
        if day > last_day:
            for position in self.book.summary()["positions"]:
                symbol = position["symbol"]
                gaps.extend(resolver.profile((actions or {}).get(symbol),
                    {k: ("corporate_actions", unit) for k, unit in
                     (("status", "status"), ("from_session", "date"), ("through_session", "date"))},
                    {"symbol": symbol}, self._execution_at(day)))
        return sorted(set(gaps)), due, resolver

    def _match(self, saved, quote, liquidity, day, at, remaining, valuation_known):
        result = super()._match(saved, quote, liquidity, day, at, remaining, valuation_known)
        clocks = {**saved["opening_plan"], "event_at": (quote or {}).get("event_at"),
                  "quote_at": (quote or {}).get("quote_at"), "acquired_at": (quote or {}).get("acquired_at"),
                  "available_at": (quote or {}).get("available_at"), "processed_at": at.isoformat()}
        result.update(opening_clocks=clocks, evidence_packet_id=self._active_packet["id"],
                      replay_assumption="ex-post auction-volume participation ceiling; queue fill is not observed")
        if result.get("filled_quantity"):
            self.trades[-1].update({k: _copy(result[k]) for k in
                                    ("opening_clocks", "evidence_packet_id", "replay_assumption")})
        return result

    def execute_open(self, session, quotes, capacities, *, as_of, corporate_actions=None, packet=None):
        if _hash(self.config) != self._config_hash:
            raise ValueError("FROZEN_SIMULATION_CONFIGURATION_CHANGED")
        if session not in self.config["calendar"]:
            raise ValueError("NOT_A_PLANNED_SESSION")
        at = timestamp(as_of)
        if at < timestamp(self.clock):
            raise ValueError("AUCTION_CLOCK_REWIND")
        resolved = self._packet(as_of, packet)
        evidence_hash = _hash(resolved)
        if session in self.opens:
            if self.opens[session]["evidence_hash"] != evidence_hash:
                raise ValueError("IMMUTABLE_AUCTION_EVIDENCE_CONFLICT")
            return super().execute_open(session, quotes, capacities, as_of=as_of, corporate_actions=corporate_actions)
        gaps, due, resolver = self._admit(session, quotes, capacities, at, resolved, corporate_actions)
        if at < self._execution_at(session):
            gaps.append("AUCTION_EVENT_NOT_REACHED")
        if gaps or not due:
            return {"session": session, "status": "WAITING_EVIDENCE" if gaps else "NO_SCHEDULED_INTENTS",
                    "classification": OBSERVED_ADMISSION if self.config["classification"] == OBSERVED_REPLAY else CLASSIFICATION,
                    "requested_classification": self.config["classification"], "execution_model": AUCTION_MODEL,
                    "gaps": gaps, "results": [], "account": self.state(), "processed_at": as_of,
                    "evidence_packet": resolved, "committed": False}
        self._active_packet = resolved
        try:
            result = super().execute_open(session, quotes, capacities, as_of=as_of, corporate_actions=corporate_actions)
        finally:
            del self._active_packet
        result.update(status="PROCESSED", committed=True, evidence_hash=evidence_hash,
                      evidence_packet=resolved, consumed_source_refs=sorted(resolver.used))
        self.opens[session] = _copy(result)
        return result
