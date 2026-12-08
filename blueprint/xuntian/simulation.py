"""Isolated opening-auction mechanism research using PaperLab's native book.

Only synthetic mechanisms are accepted by this adapter. It never opens an
AccountStore, writes the principal journal, calls a broker, or treats Qlib
adjusted prices as executable CNY. Rule/fee/liquidity profiles are explicit inputs.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
import hashlib
import importlib
import json
import math
from pathlib import Path
import re
import sys

from .market import CN_TIMEZONE, next_planned_session, session_at, timestamp, validate_calendar


MODEL = "SYNTHETIC_NEXT_OPEN_LIMIT_WITH_EXPLICIT_CAPACITY_V1"
CLASSIFICATION = "SYNTHETIC_MECHANISM_ONLY"
ZERO_FEES = {"commission": 0.0, "stamp_tax": 0.0, "transfer_fee": 0.0}


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _number(value, *, minimum=0, maximum=None):
    return (type(value) in (int, float) and math.isfinite(value) and value >= minimum
            and (maximum is None or value <= maximum))


def _integer(value, minimum=1):
    return type(value) is int and value >= minimum


def _evidence(value, at):
    if not isinstance(value, dict) or not value.get("version") or not value.get("source_refs"):
        return False
    refs = value["source_refs"]
    return (isinstance(refs, list) and all(isinstance(s, str) and s for s in refs)
            and value.get("available_at") is not None and timestamp(value["available_at"]) <= at)


def _native(source):
    """Bind the explicit existing source tree; do not copy or patch its code."""
    root = Path(source).resolve()
    expected = root / "paperlab/native.py"
    if not expected.is_file():
        raise ValueError("EXPLICIT_PAPERLAB_SOURCE_REQUIRED")
    sys.path.insert(0, str(root))
    try:
        native = importlib.import_module("paperlab.native")
        replay = importlib.import_module("paperlab.replay")
    finally:
        sys.path.remove(str(root))
    if Path(native.__file__).resolve() != expected:
        raise ValueError("PAPERLAB_ALREADY_IMPORTED_FROM_DIFFERENT_SOURCE")
    identity = {"native_sha256": hashlib.sha256(expected.read_bytes()).hexdigest(),
                "replay_sha256": hashlib.sha256(Path(replay.__file__).read_bytes()).hexdigest(),
                "rqalpha_version": native.rqalpha.__version__}
    return native.NativeBook, replay.money, replay.bar_participation_capacity, identity


class ResearchSimulation:
    """Single-writer, sequential, isolated RQAlpha account for a synthetic run.

    Frozen intents may be loaded before opening observations. Synthetic seed
    fills describe the starting account state, including unsettled inventory;
    they are not market orders or evidence of historical trading.
    """

    EXECUTION_MODEL = MODEL

    def _execution_at(self, day):
        return session_at(day, "open")

    def _next_entry_session(self, ready):
        return next_planned_session(self.config["calendar"], ready)

    def _validity_at(self, day, processed_at):
        return processed_at

    def _liquidity_problem(self, liquidity, symbol, day, processed_at):
        if (not _evidence(liquidity, self._execution_at(day)) or liquidity.get("scope") != "OPENING_AUCTION"
                or liquidity.get("unit") != "shares" or liquidity.get("symbol") != symbol
                or liquidity.get("session") != day or not _integer(liquidity.get("volume_shares"), 0)
                or not liquidity.get("id")):
            return "OPENING_CAPACITY_UNKNOWN_NO_DAILY_VOLUME_FALLBACK"
        return None

    def __init__(self, *, paperlab_source, account_id, calendar, start_at, capital,
                 rules, fees, risk, initial_fills=(), initial_marks=None,
                 peak_equity=None, classification=CLASSIFICATION):
        if classification != CLASSIFICATION:
            raise ValueError("THIS_ADAPTER_ACCEPTS_SYNTHETIC_MECHANISMS_ONLY")
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("RESEARCH_ACCOUNT_ID_REQUIRED")
        if not _number(capital, minimum=0.01):
            raise ValueError("POSITIVE_CNY_CAPITAL_REQUIRED")
        self._Book, self._money, self._capacity, identity = _native(paperlab_source)
        self.config = _copy({"account_id": account_id, "calendar": validate_calendar(calendar),
                             "start_at": start_at, "capital": capital, "rules": rules,
                             "fees": fees, "risk": risk, "classification": classification,
                             "engine_identity": identity, "execution_model": MODEL})
        self._config_hash = _hash(self.config)
        start = timestamp(start_at).astimezone(CN_TIMEZONE)
        if start.date().isoformat() not in self.config["calendar"]:
            raise ValueError("START_SESSION_NOT_IN_CALENDAR")
        initial_fills = _copy(list(initial_fills))
        first = min([start, *[timestamp(f["at"]).astimezone(CN_TIMEZONE) for f in initial_fills]])
        self.book = self._Book(first.date().isoformat(), self.config["calendar"], capital)
        self.book.roll_day(first, True)
        self.clock = start.isoformat()
        self.intents, self.targets, self.results, self.opens = {}, {}, {}, {}
        self.intent_order = []
        self.trades, self.path, self.seed_fills = [], [], []
        self.total_fees = 0.0
        for i, fill in enumerate(initial_fills):
            at = timestamp(fill["at"]).astimezone(CN_TIMEZONE)
            if at > start or at < self.book.env.trading_dt:
                raise ValueError("SEED_FILLS_MUST_BE_ORDERED_AND_NOT_AFTER_START")
            if not _integer(fill["quantity"]) or not _number(fill["price"], minimum=0.000001):
                raise ValueError("INVALID_SYNTHETIC_SEED")
            self._symbol(fill["symbol"])
            seed_fees = fill.get("fees")
            if not isinstance(seed_fees, dict) or set(seed_fees) != set(ZERO_FEES) or any(
                    not _number(v) for v in seed_fees.values()):
                raise ValueError("SEED_REQUIRES_EXPLICIT_FEES")
            if fill["price"] * fill["quantity"] + sum(seed_fees.values()) > self.book.portfolio.cash:
                raise ValueError("INSUFFICIENT_SEED_FUNDING")
            self.book.roll_day(at, True)
            self.book.apply(f"seed-{i}", f"seed-{i}", fill["symbol"], "BUY", fill["quantity"],
                            fill["price"], seed_fees, at)
            self.seed_fills.append(_copy(fill))
        # Seeds can be older than start; begin the native book at the earliest
        # seed session so its own rollover settles the inherited inventory.
        self.book.roll_day(start, True)
        for symbol, price in (initial_marks or {}).items():
            self._symbol(symbol)
            if not _number(price, minimum=0.000001):
                raise ValueError("INVALID_SYNTHETIC_INITIAL_MARK")
            self.book.mark(symbol, price)
        nav = self.book.summary()["totalValue"]
        if peak_equity is not None and not _number(peak_equity, minimum=nav):
            raise ValueError("PEAK_EQUITY_MUST_COVER_STARTING_NAV")
        self.peak_equity = peak_equity if peak_equity is not None else nav
        self.path.append({"at": start.isoformat(), "kind": "SYNTHETIC_INITIAL_STATE", "account": self.state()})

    @staticmethod
    def _symbol(symbol):
        if not isinstance(symbol, str) or not re.fullmatch(r"\d{6}\.(XSHG|XSHE)", symbol):
            raise ValueError("NATIVE_SH_SZ_COMMON_STOCK_SYMBOL_REQUIRED")

    def state(self):
        summary = self.book.summary()
        nav = summary["totalValue"]
        return {**summary, "account_id": self.config["account_id"], "currency": "CNY",
                "classification": self.config["classification"], "peak_equity": self.peak_equity,
                "drawdown": max(0.0, 1 - nav / self.peak_equity),
                "execution_fees": self.total_fees, "executions": len(self.trades)}

    def register_intent(self, intent):
        """Freeze an absolute share target and its judgment before opening input."""
        request = _copy(intent)
        required = {"id", "snapshot_id", "judgment", "target_version", "symbol", "target_quantity",
                    "decision_ready_at", "valid_until", "limit_price", "rule_version", "fee_version",
                    "risk_version", "execution_model"}
        if not required <= request.keys() or any(not request.get(k) for k in
                ("id", "snapshot_id", "target_version", "rule_version", "fee_version", "risk_version")):
            raise ValueError("INCOMPLETE_SIMULATION_INTENT")
        identity = _hash(request)
        if request["id"] in self.intents:
            if self.intents[request["id"]]["request_hash"] != identity:
                raise ValueError("IMMUTABLE_INTENT_ID_CONFLICT")
            return self.intent_result(request["id"], replay=True)
        self._symbol(request["symbol"])
        if not _integer(request["target_quantity"], 0) or not _number(request["limit_price"], minimum=0.000001):
            raise ValueError("INVALID_TARGET_OR_LIMIT")
        if not isinstance(request["judgment"], dict) or not request["judgment"]:
            raise ValueError("FROZEN_RESEARCH_JUDGMENT_REQUIRED")
        if request["judgment"].get("snapshot_id", request["snapshot_id"]) != request["snapshot_id"]:
            raise ValueError("JUDGMENT_SNAPSHOT_MISMATCH")
        ready, expiry = timestamp(request["decision_ready_at"]), timestamp(request["valid_until"])
        if expiry <= ready or request["execution_model"] != self.config["execution_model"]:
            raise ValueError("INVALID_INTENT_VALIDITY_OR_MODEL")
        entry = self._next_entry_session(request["decision_ready_at"])
        if entry in self.opens or (entry is not None and self.opens and self._execution_at(entry) < timestamp(self.clock)):
            raise ValueError("CANNOT_REGISTER_AN_ALREADY_OBSERVED_OPEN")
        target_key = request["target_version"] + ":" + request["symbol"]
        target_hash = _hash({k: request[k] for k in ("target_quantity", "judgment", "snapshot_id")})
        if target_key in self.targets and self.targets[target_key] != target_hash:
            raise ValueError("IMMUTABLE_TARGET_VERSION_CONFLICT")
        self.targets[target_key] = target_hash
        self.intents[request["id"]] = {"request": request, "request_hash": identity,
                                       "entry_session": entry, "judgment_hash": _hash(request["judgment"])}
        self.intent_order.append(request["id"])
        return self.intent_result(request["id"])

    def intent_result(self, identity, replay=False):
        value = self.results.get(identity, {"intent_id": identity, "status": "PENDING",
                                            "entry_session": self.intents[identity]["entry_session"]})
        return {**_copy(value), "idempotent_replay": replay}

    def _policy(self, request, day, at):
        rule = self.config["rules"].get(request["symbol"], {}).get(day)
        fees, risk = self.config["fees"], self.config["risk"]
        for name, policy in (("rule", rule), ("fee", fees), ("risk", risk)):
            if not _evidence(policy, at) or policy["version"] != request[name + "_version"]:
                return f"{name.upper()}_POLICY_UNKNOWN_OR_VERSION_MISMATCH", None
            if not policy.get("effective_from") or not policy.get("effective_to") or not policy["effective_from"] <= day <= policy["effective_to"]:
                return f"{name.upper()}_POLICY_OUTSIDE_EFFECTIVE_PERIOD", None
        required_ints = ("buy_minimum", "buy_increment", "sell_minimum", "sell_increment", "maximum_order_quantity")
        if (rule.get("symbol") != request["symbol"] or rule.get("session") != day
                or not isinstance(rule.get("market"), str) or not rule["market"]
                or rule.get("native_tplus") != 1 or rule.get("listing_eligible") is not True
                or rule.get("opening_auction_limit_orders_supported") is not True
                or rule.get("order_acceptance_verified") is not True
                or rule.get("special_status") != "NORMAL_VERIFIED"
                or not all(_integer(rule.get(k)) for k in required_ints)
                or type(rule.get("allow_full_residual_sell")) is not bool
                or not all(_number(rule.get(k), minimum=0.000001) for k in ("tick_size", "limit_up", "limit_down"))
                or rule["limit_up"] <= rule["limit_down"]):
            return "INCOMPLETE_OR_UNSUPPORTED_MARKET_RULES", None
        if rule.get("market") not in fees.get("markets", []):
            return "FEE_MARKET_SCOPE_UNKNOWN", None
        if not all(_number(fees.get(k), maximum=1) for k in
                   ("commission_rate", "stamp_tax_buy_rate", "stamp_tax_sell_rate", "transfer_rate")) or not _number(fees.get("minimum_commission")):
            return "INCOMPLETE_FEE_PROFILE", None
        if (not all(_number(risk.get(k), maximum=1) for k in
                    ("max_position_weight", "max_gross_weight", "max_drawdown", "drawdown_entry_buffer", "max_open_participation"))
                or not _integer(risk.get("max_position_quantity"))
                or not _number(risk.get("max_observation_delay_seconds"))
                or not 0 < risk["max_open_participation"] <= 1
                or not 0 <= risk["drawdown_entry_buffer"] < risk["max_drawdown"] < 1):
            return "INCOMPLETE_RISK_PROFILE", None
        return None, (rule, fees, risk)

    def _quote_problem(self, quote, day, at, risk):
        opening = session_at(day, "open")
        if not quote or quote.get("session") != day:
            return "OPEN_QUOTE_MISSING"
        if quote.get("price_basis") != "raw_cny":
            return "RAW_CNY_QUOTE_REQUIRED"
        if quote.get("observed") is not True:
            return "OPEN_NOT_OBSERVED"
        if quote.get("stale") is not False or quote.get("observed_at") is None or timestamp(quote["observed_at"]) != opening:
            return "STALE_OR_NON_OPEN_OBSERVATION"
        if quote.get("available_at") is None or not opening <= timestamp(quote["available_at"]) <= at:
            return "OPEN_QUOTE_NOT_YET_AVAILABLE"
        if (at - opening).total_seconds() > risk["max_observation_delay_seconds"]:
            return "OPEN_OBSERVATION_TOO_LATE"
        if not quote.get("source_refs") or quote.get("scope") != "OPENING_AUCTION_PRINT":
            return "OPEN_PRICE_SCOPE_OR_SOURCE_UNKNOWN"
        if quote.get("trade_status") != "TRADING":
            return "SUSPENDED" if quote.get("trade_status") == "SUSPENDED" else "TRADING_STATUS_UNKNOWN"
        if quote.get("opening_volume_shares") == 0:
            return "NO_OPENING_TRADES"
        if not _integer(quote.get("opening_volume_shares")):
            return "OPENING_VOLUME_UNKNOWN"
        if quote.get("tradable") is not True or not _number(quote.get("open"), minimum=0.000001):
            return "OPEN_NOT_TRADABLE_OR_INVALID_PRICE"
        return None

    def _fees(self, profile, side, price, quantity):
        notional = Decimal(str(price)) * quantity
        return {"commission": self._money(max(Decimal(str(profile["minimum_commission"])),
                                                notional * Decimal(str(profile["commission_rate"])))),
                "stamp_tax": self._money(notional * Decimal(str(profile["stamp_tax_buy_rate" if side == "BUY" else "stamp_tax_sell_rate"]))),
                "transfer_fee": self._money(notional * Decimal(str(profile["transfer_rate"])))}

    def _match(self, saved, quote, liquidity, day, at, remaining, valuation_known):
        request = saved["request"]
        symbol = request["symbol"]
        state = self.state()
        position = self.book.position(symbol)
        holding, sellable = int(position.quantity), int(position.closable)
        delta = request["target_quantity"] - holding
        side = "BUY" if delta > 0 else "SELL" if delta < 0 else "HOLD"
        result = {"intent_id": request["id"], "target_version": request["target_version"],
                  "snapshot_id": request["snapshot_id"], "judgment": request["judgment"],
                  "judgment_hash": saved["judgment_hash"], "symbol": symbol, "side": side,
                  "entry_session": saved["entry_session"], "target_quantity": request["target_quantity"],
                  "requested_quantity": abs(delta), "filled_quantity": 0, "unfilled_quantity": abs(delta),
                  "status": "UNFILLED", "reason": None, "constraints": [], "fees": dict(ZERO_FEES),
                  "execution_price": None, "account_before": state, "account_after": state,
                  "execution_model": self.config["execution_model"], "classification": self.config["classification"]}

        def deny(reason):
            result["reason"] = reason
            return result

        opening = self._execution_at(day)
        if saved["entry_session"] != day:
            return deny("MISSED_FIXED_PLANNED_OPEN")
        if timestamp(request["valid_until"]) <= self._validity_at(day, at):
            result["status"] = "EXPIRED"
            return deny("INTENT_EXPIRED")
        if side == "HOLD":
            result["status"] = "NO_ACTION"
            return deny("ALREADY_AT_FROZEN_TARGET")
        problem, policies = self._policy(request, day, opening)
        if problem:
            return deny(problem)
        rule, fee_profile, risk = policies
        problem = self._quote_problem(quote, day, at, risk)
        if problem:
            return deny(problem)
        price = quote["open"]
        if not rule["limit_down"] <= price <= rule["limit_up"]:
            return deny("OPEN_OUTSIDE_VERIFIED_DAILY_BAND")
        if not rule["limit_down"] <= request["limit_price"] <= rule["limit_up"]:
            return deny("ORDER_LIMIT_OUTSIDE_DAILY_BAND")
        tick = Decimal(str(rule["tick_size"]))
        if Decimal(str(price)) % tick or Decimal(str(request["limit_price"])) % tick:
            return deny("PRICE_OFF_TICK")
        if side == "BUY" and price >= rule["limit_up"]:
            return deny("LIMIT_UP_QUEUE_UNKNOWN")
        if side == "SELL" and price <= rule["limit_down"]:
            return deny("LIMIT_DOWN_QUEUE_UNKNOWN")
        if (side == "BUY" and price > request["limit_price"]) or (side == "SELL" and price < request["limit_price"]):
            return deny("FIXED_LIMIT_NOT_MARKETABLE_AT_OPEN")
        problem = self._liquidity_problem(liquidity, symbol, day, at)
        if problem:
            return deny(problem)
        capacity = min(remaining.setdefault(symbol, self._capacity(liquidity["volume_shares"], risk["max_open_participation"])),
                       self._capacity(quote["opening_volume_shares"], risk["max_open_participation"]))
        maximum = min(abs(delta), rule["maximum_order_quantity"], capacity)
        if maximum < abs(delta):
            result["constraints"].append("OPEN_CAPACITY_OR_MAXIMUM_ORDER_QUANTITY")
        if side == "SELL":
            maximum = min(maximum, sellable)
            if sellable < abs(delta):
                result["constraints"].append("T_PLUS_1_OR_INVENTORY")
        else:
            if not valuation_known:
                return deny("OTHER_HELD_OPEN_MARK_UNKNOWN")
            if state["drawdown"] >= risk["max_drawdown"] - risk["drawdown_entry_buffer"]:
                return deny("DRAWDOWN_ENTRY_BUDGET")
            maximum = min(maximum, max(0, risk["max_position_quantity"] - holding))
        if maximum <= 0:
            return deny("T_PLUS_1_OR_INVENTORY" if side == "SELL" and sellable == 0 else "NO_AVAILABLE_OPEN_CAPACITY_OR_POSITION_BUDGET")
        minimum, step = rule[side.lower() + "_minimum"], rule[side.lower() + "_increment"]
        gross = sum(p["quantity"] * p["lastReleasedMark"] for p in state["positions"])

        def affordable(quantity):
            cost = sum(self._fees(fee_profile, side, price, quantity).values())
            if side == "SELL":
                return state["cash"] + price * quantity - cost >= -1e-8
            nav = state["totalValue"] - cost
            return (state["cash"] - price * quantity - cost >= -1e-8
                    and (holding + quantity) * price <= risk["max_position_weight"] * nav + 1e-8
                    and gross + quantity * price <= risk["max_gross_weight"] * nav + 1e-8
                    and 1 - nav / self.peak_equity < risk["max_drawdown"])

        quantity = 0
        if side == "SELL" and maximum >= holding and rule["allow_full_residual_sell"] and affordable(holding):
            quantity = holding
        elif maximum >= minimum:
            # Buy cost and post-fee exposure are monotone over the valid lot grid.
            lo, hi = 0, (maximum - minimum) // step
            while lo <= hi:
                mid = (lo + hi) // 2
                candidate = minimum + mid * step
                if affordable(candidate):
                    quantity, lo = candidate, mid + 1
                else:
                    hi = mid - 1
            # Sell fee coverage improves with quantity, so test the largest lot.
            if side == "SELL":
                candidate = minimum + ((maximum - minimum) // step) * step
                quantity = candidate if affordable(candidate) else 0
        if quantity == 0:
            return deny("LOT_SIZE_CASH_FEES_OR_POSITION_WEIGHT_BUDGET")
        if quantity < abs(delta):
            result["constraints"].append("VALID_LOT_CASH_FEES_OR_POSITION_BUDGET")
        fees = self._fees(fee_profile, side, price, quantity)
        execution_id = "open-" + _hash({"account": self.config["account_id"], "intent": request["id"], "day": day})[:24]
        self.book.apply(request["id"], execution_id, symbol, side, quantity, price, fees, opening)
        self.total_fees = self._money(self.total_fees + sum(fees.values()))
        remaining[symbol] -= quantity
        result.update(status="FILLED" if quantity == abs(delta) else "PARTIALLY_FILLED",
                      reason="MODELED_OPEN_PRICE_WITH_EXPLICIT_CAPACITY", filled_quantity=quantity,
                      unfilled_quantity=abs(delta) - quantity, execution_price=price, fees=fees,
                      execution_id=execution_id, simulated_execution_at=opening.isoformat(),
                      observed_result_at=at.isoformat(), capacity_id=liquidity["id"],
                      policy_versions={"rule": rule["version"], "fees": fee_profile["version"], "risk": risk["version"]})
        self.trades.append({k: _copy(v) for k, v in result.items() if k not in {"account_before", "account_after"}})
        result["account_after"] = self.state()
        return result

    def execute_open(self, session, quotes, capacities, *, as_of, corporate_actions=None):
        """Consume one opening batch. Unfilled residuals expire at this fixed open.

        Capacity must name opening-auction shares available by the opening time.
        It is a declared research supply assumption, not observed queue priority.
        No daily total volume or later session is substituted for missing data.
        """
        if _hash(self.config) != self._config_hash:
            raise ValueError("FROZEN_SIMULATION_CONFIGURATION_CHANGED")
        if session not in self.config["calendar"]:
            raise ValueError("NOT_A_PLANNED_SESSION")
        at, opening = timestamp(as_of).astimezone(CN_TIMEZONE), self._execution_at(session)
        request_hash = _hash({"session": session, "quotes": quotes, "capacities": capacities,
                              "as_of": as_of, "corporate_actions": corporate_actions})
        if session in self.opens:
            old = self.opens[session]
            if old["request_hash"] != request_hash:
                raise ValueError("IMMUTABLE_OPEN_BATCH_CONFLICT")
            return {**_copy(old), "idempotent_replay": True}
        if at < opening or at < timestamp(self.clock):
            raise ValueError("OPEN_NOT_REACHED_OR_CLOCK_REWIND")
        quote_map = {q["symbol"]: q for q in quotes}
        capacity_map = {q["symbol"]: q for q in capacities}
        if len(quote_map) != len(quotes) or len(capacity_map) != len(capacities):
            raise ValueError("DUPLICATE_OPEN_QUOTE_OR_CAPACITY")
        before = self.checkpoint()
        try:
            positions = self.book.summary()["positions"]
            actions = corporate_actions or {}
            carry_problem = None
            last_day = self.book.env.trading_dt.date().isoformat()
            if session > last_day:
                for p in positions:
                    evidence = actions.get(p["symbol"])
                    if (not _evidence(evidence, opening) or evidence.get("status") != "NO_ACTIONS_VERIFIED"
                            or evidence.get("from_session", "9999") > last_day
                            or evidence.get("through_session", "") < session):
                        carry_problem = "CORPORATE_ACTIONS_UNKNOWN"
                        break
            if not carry_problem:
                self.book.roll_day(opening, True)
            # Release only actual open marks. Invalid target quotes cannot alter NAV.
            marked = set()
            risk = self.config["risk"]
            if _number(risk.get("max_observation_delay_seconds")):
                for symbol, q in quote_map.items():
                    rule = self.config["rules"].get(symbol, {}).get(session)
                    if (self._quote_problem(q, session, at, risk) is None and _evidence(rule, opening)
                            and _number(rule.get("limit_down"), minimum=0.000001)
                            and _number(rule.get("limit_up"), minimum=0.000001)
                            and _number(rule.get("tick_size"), minimum=0.000001)
                            and rule["limit_down"] <= q["open"] <= rule["limit_up"]
                            and not Decimal(str(q["open"])) % Decimal(str(rule["tick_size"]))):
                        self.book.mark(symbol, q["open"])
                        marked.add(symbol)
            valuation_known = all(p["symbol"] in marked for p in positions)
            self.peak_equity = max(self.peak_equity, self.book.summary()["totalValue"])
            results, remaining = [], {}
            for identity in self.intent_order:
                saved = self.intents[identity]
                entry = saved["entry_session"]
                if identity in self.results or (entry and entry > session):
                    continue
                if carry_problem:
                    result = {"intent_id": identity, "status": "UNFILLED", "reason": carry_problem,
                              "filled_quantity": 0, "fees": dict(ZERO_FEES), "judgment_hash": saved["judgment_hash"],
                              "judgment": saved["request"]["judgment"], "account_after": self.state()}
                else:
                    result = self._match(saved, quote_map.get(saved["request"]["symbol"]),
                                         capacity_map.get(saved["request"]["symbol"]), session, at, remaining, valuation_known)
                self.results[identity] = _copy(result)
                results.append(result)
            self.clock = at.isoformat()
            result = {"session": session, "request_hash": request_hash, "results": results,
                      "account": self.state(), "idempotent_replay": False,
                      "valuation_complete": valuation_known, "capacity_remaining": remaining,
                      "market_input": _copy({"quotes": quotes, "capacities": capacities,
                                              "corporate_actions": corporate_actions, "as_of": as_of})}
            self.opens[session] = _copy(result)
            self.path.append({"at": as_of, "kind": "OPEN_BATCH", "account": self.state(),
                              "valuation_complete": valuation_known})
            return _copy(result)
        except Exception:
            self._restore(before)
            raise

    def checkpoint(self):
        """JSON state of this research account, including native book and dedup IDs."""
        self.book.activate()
        payload = {"config": self.config, "clock": self.clock, "native_state": self.book.state(),
                   "native_clock": self.book.env.trading_dt.isoformat(), "marks": self.book.proxy.marks,
                   "peak_equity": self.peak_equity, "intents": self.intents, "targets": self.targets,
                   "intent_order": self.intent_order,
                   "results": self.results, "opens": self.opens, "trades": self.trades,
                   "path": self.path, "seed_fills": self.seed_fills, "total_fees": self.total_fees}
        return {"schema": "ISOLATED_OPEN_RESEARCH_V1", "payload": _copy(payload), "sha256": _hash(payload)}

    def _restore(self, checkpoint):
        payload = checkpoint["payload"]
        if checkpoint.get("schema") != "ISOLATED_OPEN_RESEARCH_V1" or _hash(payload) != checkpoint.get("sha256"):
            raise ValueError("RESEARCH_CHECKPOINT_INVALID")
        config = _copy(payload["config"])
        self.book = self._Book(timestamp(config["start_at"]).astimezone(CN_TIMEZONE).date().isoformat(),
                               config["calendar"], config["capital"], payload["marks"], payload["native_state"])
        self.book.env.calendar_dt = self.book.env.trading_dt = timestamp(payload["native_clock"]).astimezone(CN_TIMEZONE)
        self.config, self._config_hash = config, _hash(config)
        for name in ("clock", "peak_equity", "intents", "intent_order", "targets", "results", "opens", "trades", "path", "seed_fills", "total_fees"):
            setattr(self, name, deepcopy(payload[name]))

    @classmethod
    def from_checkpoint(cls, checkpoint, *, paperlab_source):
        if checkpoint["payload"]["config"]["execution_model"] != cls.EXECUTION_MODEL:
            raise ValueError("RESEARCH_CHECKPOINT_EXECUTION_MODEL_MISMATCH")
        instance = cls.__new__(cls)
        instance._Book, instance._money, instance._capacity, identity = _native(paperlab_source)
        if checkpoint["payload"]["config"]["engine_identity"] != identity:
            raise ValueError("RESEARCH_ACCOUNTING_SOURCE_CHANGED")
        instance._restore(checkpoint)
        return instance


def run_paired_pressure(judgment, intent, scenarios, *, paperlab_source, calendar,
                        start_at, rules, fees, risk, session, quotes, capacities, as_of,
                        corporate_actions=None):
    """Keep judgment, target, market and capacity fixed; vary isolated accounts."""
    frozen = _copy(judgment)
    rows = []
    for scenario in scenarios:
        if any(key in scenario for key in ("quotes", "capacities", "rules", "fees", "risk", "judgment", "intent")):
            raise ValueError("PAIRED_MARKET_JUDGMENT_AND_POLICY_MUST_BE_SHARED")
        engine = ResearchSimulation(paperlab_source=paperlab_source, account_id=scenario["id"],
                                    calendar=calendar, start_at=start_at, capital=scenario["capital"],
                                    rules=rules, fees=fees, risk=risk,
                                    initial_fills=scenario.get("initial_fills", []),
                                    initial_marks=scenario.get("initial_marks"), peak_equity=scenario.get("peak_equity"))
        engine.register_intent({**intent, "judgment": frozen})
        result = engine.execute_open(session, quotes, capacities, as_of=as_of,
                                     corporate_actions=corporate_actions)
        rows.append({"scenario": scenario["id"], "judgment": frozen, "judgment_hash": _hash(frozen),
                     "opening_result": result, "account_path": engine.path, "checkpoint": engine.checkpoint()})
    return {"classification": CLASSIFICATION, "execution_model": MODEL,
            "judgment": frozen, "judgment_hash": _hash(frozen), "target_version": intent["target_version"],
            "market_hash": _hash(quotes), "capacity_hash": _hash(capacities), "scenarios": rows}
