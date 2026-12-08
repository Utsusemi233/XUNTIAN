"""Time-gated replay and conservative, explicitly modelled limit execution.

RQAlpha supplies the actual portfolio, trades, costs, positions and T+1 state.
This module replaces its default simulator, not its accounting. Only a completed
bar whose START is after submission+latency can be considered. Execution uses
that later bar's close (with adverse tick-rounded slippage), not its open, high
or low. A full-bar participation ceiling is a simulation assumption, never a
claim about queue priority. No partial fills in v0.1; bounded DAY/expiry orders.

The API protects ordinary strategy access, not malicious Python introspection,
filesystem access or pre-existing human/model knowledge of historical results.
"""
import copy
import math
from functools import wraps
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from .native import NativeBook
from .storage import canonical, digest, exclusive, now, write_json


def dt(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.utcoffset() is None:
        raise ValueError("TIMEZONE_REQUIRED")
    return result


def money(value):
    return float(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def durable_operation(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        if self.audit_path is None:
            return method(self, *args, **kwargs)
        if self._poisoned:
            raise ValueError("UNCERTAIN_COMMIT_REOPEN_SESSION_REQUIRED")
        with exclusive(self.audit_path.parent):
            data = self.audit_path.read_bytes()
            if digest(data) != self._audit_file_hash:
                raise ValueError("STALE_WRITER_OR_JOURNAL_CHANGED_REOPEN_REQUIRED")
            before = self._runtime_state()
            sizes = (len(self.evaluations), len(self.trace), len(self.nav_path))
            self._pending_audit = []
            try:
                result = method(self, *args, **kwargs)
            except Exception:
                self._install_runtime(before)
                self.evaluations = self.evaluations[:sizes[0]]
                self.trace = self.trace[:sizes[1]]
                self.nav_path = self.nav_path[:sizes[2]]
                self._pending_audit = None
                raise
            pending, self._pending_audit = self._pending_audit, None
            if pending:
                try:
                    # A public operation commits once: native account, orders,
                    # frozen plans and source cursor advance atomically.
                    kind, payload = pending[-1]
                    self._append_commit(kind, payload, data, sizes)
                except Exception:
                    self._poisoned = True
                    raise
            return result
    return call


class FeeModel:
    # Commission including exchange handling/regulatory fees is an assumed
    # broker all-in rate, not an official universal commission tariff.
    def __init__(self, commission_rate=.0003, minimum=5.0, slippage_bps=5.0, participation=.01):
        if not (0 <= commission_rate <= .01 and minimum >= 0 and 0 <= slippage_bps <= 1000
                and 0 < participation <= 1):
            raise ValueError("BAD_COST_ASSUMPTIONS")
        self.commission_rate = commission_rate
        self.minimum = minimum
        self.slippage_bps = slippage_bps
        self.participation = participation

    def manifest(self):
        return dict(commissionRate=self.commission_rate, minimumCommission=self.minimum,
                    commissionIncludesExchangeHandling=True, slippageBps=self.slippage_bps,
                    maximumBarParticipation=self.participation,
                    partialFills=False, model="LATER_COMPLETE_BAR_CLOSE_ADVERSE_TICK_V1",
                    rates="SH_SZ_A_SHARE_ONLY_2022_07_01_ONWARD")

    def calculate(self, day, side, price, quantity):
        if day < "2022-07-01":
            raise ValueError("HISTORICAL_FEE_PERIOD_UNSUPPORTED")
        notional = Decimal(str(price)) * quantity
        transfer = Decimal(".00001")
        stamp = Decimal(".0005") if day >= "2023-08-28" else Decimal(".001")
        return {"commission": money(max(Decimal(str(self.minimum)), notional * Decimal(str(self.commission_rate)))),
                "stamp_tax": money(notional * stamp) if side == "SELL" else 0.0,
                "transfer_fee": money(notional * transfer)}

    def execution_price(self, close, side, tick):
        p = Decimal(str(close)) * (1 + Decimal(str(self.slippage_bps)) / 10000 * (1 if side == "BUY" else -1))
        t = Decimal(str(tick))
        return float((p / t).quantize(Decimal("1"), rounding=ROUND_CEILING if side == "BUY" else ROUND_FLOOR) * t)


class Replay:
    def __init__(self, events, start_at, calendar, rules=None, fees=None, classification="SYNTHETIC",
                 capital=10_000_000.0, corporate_actions_clear_days=(), source_manifest=None, audit_path=None):
        if classification not in ("SYNTHETIC", "HISTORICAL_SEEN_DIAGNOSTIC"):
            raise ValueError("FORWARD_SESSION_NOT_IMPLEMENTED_USE_EXPLICIT_FROZEN_LIVE_ROUTE")
        self.classification = classification
        self.clock = dt(start_at)
        self.start_at = start_at
        self.audit_path = None
        self.audit_sequence = 0
        self.audit_tip = "0" * 64
        self._audit_file_hash = digest(b"")
        self._poisoned = False
        self._pending_audit = None
        self.finished = False
        self.calendar = tuple(sorted(calendar))
        self.fees = fees or FeeModel()
        self.rules = copy.deepcopy(rules or {})
        self.clear_days = frozenset(corporate_actions_clear_days)
        self.source_manifest = copy.deepcopy(source_manifest or {})
        self.__vault = sorted(copy.deepcopy(events), key=lambda e: (dt(e["historicalAvailableAt"]), e["id"]))
        for e in self.__vault:
            available = dt(e["historicalAvailableAt"])
            occurred = dt(e["sourceOccurredAt"])
            if available < occurred or available < self.clock:
                raise ValueError("INVALID_EVENT_AVAILABILITY")
            if not e.get("actualObtainedAt") or not e.get("availabilityEvidence"):
                raise ValueError("PROVENANCE_REQUIRED")
            dt(e["actualObtainedAt"])
            if e["kind"] == "BAR":
                if not (dt(e["startAt"]) < dt(e["endAt"]) <= available and dt(e["endAt"]) == occurred):
                    raise ValueError("INCOMPLETE_BAR_NOT_RELEASABLE")
                prices = [e[k] for k in ("open", "high", "low", "close")]
                if not all(isinstance(p, (int, float)) and math.isfinite(p) and p > 0 for p in prices):
                    raise ValueError("INVALID_PRICE")
                if not (e["low"] <= min(e["open"], e["close"]) <= max(e["open"], e["close"]) <= e["high"]):
                    raise ValueError("INVALID_OHLC")
                if not isinstance(e["volume"], (int, float)) or not math.isfinite(e["volume"]) or e["volume"] < 0:
                    raise ValueError("INVALID_VOLUME")
        if len({e["id"] for e in self.__vault}) != len(self.__vault):
            raise ValueError("DUPLICATE_EVENT_ID")
        self.manifest_hash = digest({"events": self.__vault, "rules": self.rules, "calendar": self.calendar,
                                     "classification": classification, "cost": self.fees.manifest(),
                                     "clearDays": sorted(self.clear_days), "capital": capital,
                                     "sourceManifest": self.source_manifest})
        self.book = NativeBook(self.clock.date().isoformat(), calendar, capital)
        self.initial_capital = capital
        self.__index = 0
        self.__released = []
        self.decisions = {}
        self.j_reads = {}
        self.orders = {}
        self.trades = []
        self.evaluations = []
        self.trace = []
        self.nav_path = [{"at": self.clock.isoformat(), "nav": capital}]
        if audit_path:
            from pathlib import Path
            self.audit_path = Path(audit_path)
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            with exclusive(self.audit_path.parent):
                contract = dict(schemaVersion=2, events=self.__vault, startAt=start_at, calendar=list(self.calendar),
                                rules=self.rules, classification=classification, capital=capital,
                                corporateActionsClearDays=sorted(self.clear_days), sourceManifest=self.source_manifest,
                                feeParameters=dict(commission_rate=self.fees.commission_rate, minimum=self.fees.minimum,
                                                   slippage_bps=self.fees.slippage_bps, participation=self.fees.participation),
                                manifestHash=self.manifest_hash)
                # Immutable inputs are separate from the authoritative account
                # journal. No credentials or dynamic callbacks are persisted.
                contract_path = self.audit_path.parent/"inputs.json"
                if contract_path.exists() or self.audit_path.exists():
                    raise FileExistsError("SESSION_ALREADY_EXISTS_USE_RESUME")
                write_json(contract_path, {"contract": contract, "sha256": digest(contract)})
                self.audit_path.open("xb").close()
                self._append_commit("SESSION_CREATED", {"manifestHash": self.manifest_hash, "startAt": start_at,
                                                         "classification": classification}, b"", (0, 0, 0))

    def _audit(self, kind, payload):
        if self.audit_path is None:
            return
        if self._pending_audit is None:
            raise RuntimeError("AUDIT_OUTSIDE_DURABLE_OPERATION")
        self._pending_audit.append((kind, copy.deepcopy(payload)))

    def _append_commit(self, kind, payload, previous_bytes, sizes):
        import os
        body = {"sequence": self.audit_sequence + 1, "previousHash": self.audit_tip,
                "schemaVersion": 2, "kind": kind, "recordedAt": now(), "logicalAt": self.clock.isoformat(),
                "payload": payload, "runtime": self._runtime_state(),
                "evaluationsDelta": self.evaluations[sizes[0]:], "traceDelta": self.trace[sizes[1]:],
                "navDelta": self.nav_path[sizes[2]:]}
        event = dict(body, hash=digest(body))
        line = (canonical(event)+"\n").encode("utf-8")
        with self.audit_path.open("ab") as f:
            f.write(line);f.flush();os.fsync(f.fileno())
        self.audit_sequence += 1
        self.audit_tip = event["hash"]
        self._audit_file_hash = digest(previous_bytes + line)
        write_json(self.audit_path.parent/"resume_state.json", {"journalTip": self.audit_tip,
                                                               "runtime": event["runtime"]})

    def _runtime_state(self):
        return copy.deepcopy(dict(manifestHash=self.manifest_hash, clock=self.clock.isoformat(), index=self.__index,
                                  releasedInputHash=digest(self.__released), nativeState=self.book.state(),
                                  marks=self.book.proxy.marks, summary=self.book.summary(), decisions=self.decisions,
                                  jjReads=self.j_reads, orders=self.orders, trades=self.trades, finished=self.finished))

    def _install_runtime(self, p):
        if p["manifestHash"] != self.manifest_hash:
            raise ValueError("RUNTIME_MANIFEST_MISMATCH")
        index, clock = p["index"], dt(p["clock"])
        prefix = self.__vault[:index]
        if not (0 <= index <= len(self.__vault)) or digest(prefix) != p["releasedInputHash"]:
            raise ValueError("RUNTIME_RELEASE_PREFIX_MISMATCH")
        if prefix and (dt(prefix[-1]["historicalAvailableAt"]) != clock or
                       (index < len(self.__vault) and dt(self.__vault[index]["historicalAvailableAt"]) <= clock)):
            raise ValueError("RUNTIME_TIME_OR_BATCH_MISMATCH")
        self.book = NativeBook(dt(self.start_at).date().isoformat(), self.calendar, self.initial_capital,
                               p["marks"], p["nativeState"])
        self.book.env.calendar_dt = self.book.env.trading_dt = clock
        if self.book.summary() != p["summary"]:
            raise ValueError("NATIVE_ACCOUNT_RESTORE_MISMATCH")
        self.clock, self.__index, self.__released = clock, index, copy.deepcopy(prefix)
        self.decisions = copy.deepcopy(p["decisions"]); self.j_reads = copy.deepcopy(p["jjReads"])
        self.orders = copy.deepcopy(p["orders"]); self.trades = copy.deepcopy(p["trades"])
        self.finished = p["finished"]

    @classmethod
    def resume(cls, directory, audit_name="audit.jsonl"):
        import json
        from pathlib import Path
        directory = Path(directory)
        with exclusive(directory):
            if not (directory/"inputs.json").exists():
                raise ValueError("LEGACY_RUN_HAS_NO_RESUMABLE_CONTRACT")
            obj = json.loads((directory/"inputs.json").read_text(encoding="utf-8"))
            c = obj["contract"]
            if obj["sha256"] != digest(c) or c["schemaVersion"] != 2:
                raise ValueError("SESSION_INPUTS_INTEGRITY_FAILURE")
            r = cls(c["events"], c["startAt"], c["calendar"], rules=c["rules"], fees=FeeModel(**c["feeParameters"]),
                    classification=c["classification"], capital=c["capital"],
                    corporate_actions_clear_days=c["corporateActionsClearDays"], source_manifest=c["sourceManifest"])
            if r.manifest_hash != c["manifestHash"]:
                raise ValueError("MANIFEST_OR_EXECUTION_PROTOCOL_CHANGED")
            path = directory/audit_name
            data = path.read_bytes()
            if not data or not data.endswith(b"\n"):
                raise ValueError("JOURNAL_TRUNCATED_DO_NOT_AUTO_TRUNCATE")
            previous, rows = "0"*64, []
            for line in data.splitlines():
                e=json.loads(line)
                body={k:v for k,v in e.items() if k != "hash"}
                if (e.get("schemaVersion") != 2 or e["sequence"] != len(rows)+1 or
                    e["previousHash"] != previous or digest(body) != e["hash"] or
                    e["runtime"]["manifestHash"] != r.manifest_hash):
                    raise ValueError("JOURNAL_INTEGRITY_FAILURE")
                if rows and dt(e["logicalAt"]) < dt(rows[-1]["logicalAt"]):
                    raise ValueError("JOURNAL_CLOCK_REWIND")
                previous=e["hash"];rows.append(e)
            if rows[0]["kind"] != "SESSION_CREATED":
                raise ValueError("SESSION_GENESIS_MISSING")
            r._install_runtime(rows[-1]["runtime"])
            r.evaluations=[x for e in rows for x in e["evaluationsDelta"]]
            r.trace=[x for e in rows for x in e["traceDelta"]]
            r.nav_path=[x for e in rows for x in e["navDelta"]]
            r.audit_path=path;r.audit_sequence=len(rows);r.audit_tip=previous;r._audit_file_hash=digest(data)
            # A stale or modified cache is ignored; write a fresh cache only
            # after the entire authoritative journal and native state verify.
            write_json(directory/"resume_state.json", {"journalTip": previous, "runtime": rows[-1]["runtime"]})
            return r

    def view(self):
        return {"logicalAt": self.clock.isoformat(), "events": copy.deepcopy(self.__released),
                "inputHash": digest(self.__released), "classification": self.classification}

    def history(self, symbol, through=None):
        if through is not None and dt(through) > self.clock:
            raise ValueError("FUTURE_READ_DENIED")
        return [copy.deepcopy(e) for e in self.__released if e["kind"] == "BAR" and e["symbol"] == symbol
                and (through is None or dt(e["historicalAvailableAt"]) <= dt(through))]

    @durable_operation
    def freeze(self, decision_id, track, text, input_hash, anchor=None):
        if self.finished:
            raise ValueError("SESSION_FINISHED")
        if track not in ("INDEPENDENT", "JJ", "PRINCIPAL", "MECHANISM_ONLY"):
            raise ValueError("INVALID_TRACK")
        if input_hash != self.view()["inputHash"]:
            raise ValueError("STALE_OR_FUTURE_INPUT")
        if not text.strip():
            raise ValueError("DECISION_TEXT_REQUIRED")
        anchor_decision = self.decisions.get(anchor)
        if track == "JJ":
            if not anchor_decision or anchor_decision["track"] != "INDEPENDENT":
                raise ValueError("INDEPENDENT_ANCHOR_REQUIRED")
            if anchor_decision["inputHash"] != input_hash or anchor_decision["logicalDecisionAt"] != self.clock.isoformat():
                raise ValueError("BRANCH_INPUT_MISMATCH")
            if anchor not in self.j_reads:
                raise ValueError("ACTUAL_JJ_READ_REQUIRED")
        record = dict(id=decision_id, track=track, text=text, inputHash=input_hash,
                      logicalDecisionAt=self.clock.isoformat(), anchor=anchor,
                      datasetAndCostHash=self.manifest_hash, classification=self.classification,
                      blind=False, priorHistoryExposure=True)
        if decision_id in self.decisions:
            previous = {k: v for k, v in self.decisions[decision_id].items() if k != "decisionSavedAt"}
            if previous != record:
                raise ValueError("IMMUTABLE_DECISION_ID_CONFLICT")
            return copy.deepcopy(self.decisions[decision_id])
        record["decisionSavedAt"] = now()
        self._audit("DECISION_FROZEN", record)
        self.decisions[decision_id] = record
        return copy.deepcopy(record)

    @durable_operation
    def record_j_read(self, anchor, path):
        from pathlib import Path
        if anchor not in self.decisions or self.decisions[anchor]["track"] != "INDEPENDENT":
            raise ValueError("INDEPENDENT_ANCHOR_REQUIRED")
        p = Path(path)
        raw = p.read_bytes()
        self.j_reads[anchor] = {"path": str(p.resolve()), "sha256": digest(raw), "readAt": now(),
                                "classification": self.classification, "isActualMarketLearning": False}
        self._audit("JJ_FILE_READ", self.j_reads[anchor])
        return copy.deepcopy(self.j_reads[anchor])

    @durable_operation
    def submit(self, order_id, decision_id, symbol, side, quantity, limit_price, expires_at, latency_seconds=1):
        request = dict(id=order_id, decisionId=decision_id, symbol=symbol, side=side, quantity=quantity,
                       limitPrice=limit_price, expiresAt=expires_at, latencySeconds=latency_seconds)
        if order_id in self.orders:
            if self.orders[order_id]["requestHash"] != digest(request):
                raise ValueError("IMMUTABLE_ORDER_ID_CONFLICT")
            return copy.deepcopy(self.orders[order_id])
        if self.finished:
            raise ValueError("SESSION_FINISHED")
        decision = self.decisions.get(decision_id)
        if not decision or decision["logicalDecisionAt"] != self.clock.isoformat():
            raise ValueError("CURRENT_FROZEN_DECISION_REQUIRED")
        if decision["inputHash"] != self.view()["inputHash"]:
            raise ValueError("BRANCH_INPUT_MISMATCH")
        if side not in ("BUY", "SELL") or not isinstance(quantity, int) or isinstance(quantity, bool) or quantity <= 0:
            raise ValueError("INVALID_SIDE_OR_QUANTITY")
        if not math.isfinite(limit_price) or limit_price <= 0 or not math.isfinite(latency_seconds) or latency_seconds <= 0:
            raise ValueError("INVALID_PRICE_OR_LATENCY")
        if dt(expires_at) <= self.clock:
            raise ValueError("ORDER_ALREADY_EXPIRED")
        rule = self.rules.get(symbol, {}).get(self.clock.date().isoformat())
        status, reason = "OPEN", None
        reserve = 0.0
        if rule and dt(rule["historicalAvailableAt"]) <= self.clock:
            if not self._valid_quantity(rule, side, quantity, symbol):
                status, reason = "REJECTED", "LOT_SIZE"
            elif quantity > rule.get("maximumLimitQuantity", 0):
                status, reason = "REJECTED", "MAXIMUM_ORDER_QUANTITY_OR_UNKNOWN"
        if side == "BUY":
            fee = self.fees.calculate(self.clock.date().isoformat(), side, limit_price, quantity)
            reserve = money(quantity * limit_price + sum(fee.values()))
            already = sum(o["reservedCash"] for o in self.orders.values() if o["status"] == "OPEN")
            if reserve + already > self.book.portfolio.cash + 1e-6:
                status, reason = "REJECTED", "INSUFFICIENT_CASH_INCLUDING_FEES"
        else:
            self.book.activate()
            available = self.book.position(symbol).closable
            reserved = sum(o["quantity"] for o in self.orders.values()
                           if o["status"] == "OPEN" and o["side"] == "SELL" and o["symbol"] == symbol)
            if quantity > available - reserved:
                status, reason = "REJECTED", "T_PLUS_1_OR_RESERVED_INVENTORY"
        order = dict(request, requestHash=digest(request), status=status, reason=reason,
                     authorTrack=decision["track"], decisionSavedAt=decision["decisionSavedAt"],
                     logicalSubmittedAt=self.clock.isoformat(), submittedWallAt=now(),
                     earliestExecutionAt=(self.clock + timedelta(seconds=latency_seconds)).isoformat(),
                     signalPrice=(self.history(symbol)[-1]["close"] if self.history(symbol) else None),
                     reservedCash=reserve if status == "OPEN" else 0.0)
        self._audit("ORDER_COMMITTED", order)
        self.orders[order_id] = order
        return copy.deepcopy(order)

    def _valid_quantity(self, rule, side, quantity, symbol):
        if side == "SELL" and quantity == self.book.position(symbol).quantity:
            return True  # whole residual odd lot can be closed
        minimum, increment = rule.get("minimumQuantity"), rule.get("quantityIncrement")
        return (isinstance(minimum, int) and isinstance(increment, int) and minimum > 0 and increment > 0
                and quantity >= minimum and (quantity - minimum) % increment == 0)

    def _evaluate(self, o, bar, remaining_capacity):
        day = dt(bar["endAt"]).date().isoformat()
        if day not in self.calendar:
            return "NOT_A_VERIFIED_TRADING_DAY", None
        if dt(bar["startAt"]) < dt(o["earliestExecutionAt"]):
            return "PRE_SUBMISSION_OR_IN_PROGRESS_BAR", None
        if bar.get("session") != "CONTINUOUS":
            return "AUCTION_OR_SESSION_UNSUPPORTED", None
        if bar.get("adjustment") != "UNADJUSTED_VERIFIED":
            return "PRICE_ADJUSTMENT_UNKNOWN", None
        if bar.get("tradeStatus") != "TRADING":
            return "SUSPENDED" if bar.get("tradeStatus") == "SUSPENDED" else "TRADING_STATUS_UNKNOWN", None
        if not bar["volume"]:
            return "NO_TRADES", None
        if bar.get("volumeUnit") != "SHARES_VERIFIED":
            return "VOLUME_UNIT_UNKNOWN", None
        rule = self.rules.get(bar["symbol"], {}).get(day)
        if not rule or not rule.get("evidence"):
            return "TRADING_RULES_UNKNOWN", None
        if dt(rule["historicalAvailableAt"]) > dt(bar["startAt"]):
            return "FUTURE_RULES_DENIED", None
        if not rule.get("listingAndEligibilityVerified"):
            return "LISTING_OR_ELIGIBILITY_UNKNOWN", None
        if not rule.get("corporateActionsClear"):
            return "CORPORATE_ACTIONS_UNKNOWN", None
        if rule.get("specialStatus") != "NORMAL_VERIFIED":
            return "SPECIAL_STATUS_OR_IPO_UNSUPPORTED", None
        if not rule.get("orderAcceptanceVerified"):
            return "ORDER_ACCEPTANCE_PRICE_CAGE_UNVERIFIED", None
        if o["quantity"] > rule.get("maximumLimitQuantity", 0):
            return "MAXIMUM_ORDER_QUANTITY_OR_UNKNOWN", None
        if rule.get("market") not in ("SH_MAIN", "SZ_MAIN", "CHINEXT", "STAR"):
            return "MARKET_UNSUPPORTED", None
        if not self._valid_quantity(rule, o["side"], o["quantity"], o["symbol"]):
            return "LOT_SIZE", None
        tick = rule.get("tickSize")
        upper, lower = rule.get("limitUp"), rule.get("limitDown")
        if not all(isinstance(x, (int, float)) and math.isfinite(x) and x > 0 for x in (tick, upper, lower)) or lower >= upper:
            return "DAILY_PRICE_LIMITS_UNKNOWN", None
        if not lower <= o["limitPrice"] <= upper:
            return "ORDER_LIMIT_OUTSIDE_DAILY_BAND", None
        if not (Decimal(str(o["limitPrice"])) % Decimal(str(tick)) == 0):
            return "ORDER_PRICE_OFF_TICK", None
        if o["side"] == "BUY" and bar["close"] >= upper:
            return "LIMIT_UP_QUEUE_UNKNOWN", None
        if o["side"] == "SELL" and bar["close"] <= lower:
            return "LIMIT_DOWN_QUEUE_UNKNOWN", None
        if o["quantity"] > remaining_capacity:
            return "PARTICIPATION_CAP_NO_FULL_FILL", None
        price = self.fees.execution_price(bar["close"], o["side"], tick)
        if not lower <= price <= upper or not bar["low"] <= price <= bar["high"]:
            return "SLIPPED_PRICE_OUTSIDE_OBSERVED_OR_DAILY_RANGE", None
        if (o["side"] == "BUY" and price > o["limitPrice"]) or (o["side"] == "SELL" and price < o["limitPrice"]):
            return "LIMIT_NOT_MARKETABLE_AT_EXECUTION", None
        fees = self.fees.calculate(day, o["side"], price, o["quantity"])
        if o["side"] == "BUY":
            other_reserved = sum(x["reservedCash"] for x in self.orders.values() if x["status"] == "OPEN" and x["id"] != o["id"])
            if price * o["quantity"] + sum(fees.values()) + other_reserved > self.book.portfolio.cash + 1e-6:
                return "INSUFFICIENT_CASH_INCLUDING_FEES", None
        elif o["quantity"] > self.book.position(o["symbol"]).closable:
            return "T_PLUS_1_OR_INVENTORY", None
        return "FILLED_MODEL_ASSUMPTION", (price, fees)

    @durable_operation
    def step(self):
        if self.finished or self.__index >= len(self.__vault):
            return None
        available = dt(self.__vault[self.__index]["historicalAvailableAt"])
        batch, index = [], self.__index
        while index < len(self.__vault) and dt(self.__vault[index]["historicalAvailableAt"]) == available:
            batch.append(self.__vault[index]); index += 1
        # Validate day transition BEFORE moving the public clock or releasing
        # content. Unknown corporate actions with held shares halt the session.
        self.book.roll_day(available, available.date().isoformat() in self.clear_days)
        self.clock = available
        before_trades = len(self.trades)
        for o in self.orders.values():
            if o["status"] == "OPEN" and (dt(o["expiresAt"]) < available or dt(o["logicalSubmittedAt"]).date() < available.date()):
                o.update(status="EXPIRED", reason="EXPIRY_OR_DAY_ORDER", reservedCash=0.0)
        for bar in batch:
            if bar["kind"] != "BAR":
                continue
            capacity = math.floor(bar["volume"] * self.fees.participation)
            for o in self.orders.values():
                if o["status"] != "OPEN" or o["symbol"] != bar["symbol"]:
                    continue
                reason, fill = self._evaluate(o, bar, capacity)
                self.evaluations.append({"orderId": o["id"], "barId": bar["id"],
                                         "at": self.clock.isoformat(), "reason": reason})
                if not fill:
                    continue
                price, fees = fill
                execution_id = "exec_" + digest({"orderId": o["id"], "barId": bar["id"]})[:24]
                self.book.apply(o["id"], execution_id, o["symbol"], o["side"], o["quantity"], price, fees, self.clock)
                trade = dict(executionId=execution_id, orderId=o["id"], decisionId=o["decisionId"],
                             symbol=o["symbol"], side=o["side"], quantity=o["quantity"],
                             signalPrice=o["signalPrice"], orderLimitPrice=o["limitPrice"], executionPrice=price,
                             fees=fees, sourceOccurredAt=bar["sourceOccurredAt"],
                             historicalAvailableAt=bar["historicalAvailableAt"],
                             actualObtainedAt=bar["actualObtainedAt"], decisionSavedAt=o["decisionSavedAt"],
                             logicalSubmittedAt=o["logicalSubmittedAt"], earliestExecutionAt=o["earliestExecutionAt"],
                             simulatedExecutionAt=self.clock.isoformat(), appliedWallAt=now(),
                             barId=bar["id"], authorTrack=o["authorTrack"],
                             classification=self.classification, executionModel=self.fees.manifest()["model"])
                self.trades.append(trade)
                o.update(status="FILLED", executionId=execution_id, reservedCash=0.0, reason=reason)
                capacity -= o["quantity"]
            self.book.mark(bar["symbol"], bar["close"])
        self.__released.extend(copy.deepcopy(batch))
        self.__index = index
        nav = self.book.portfolio.total_value
        self.nav_path.append({"at": self.clock.isoformat(), "nav": nav})
        record = {"at": self.clock.isoformat(), "releasedCount": len(batch),
                  "cumulativeReleased": len(self.__released), "inputHash": self.view()["inputHash"],
                  "newTrades": len(self.trades) - before_trades, "nav": nav}
        self.trace.append(record)
        self._audit("EVENT_BATCH_RELEASED", dict(record, barIds=[e["id"] for e in batch],
                                                  nativeStateSha256=digest(self.book.state().encode())))
        return copy.deepcopy(record)

    @durable_operation
    def finish(self):
        if self.finished:
            return
        for o in self.orders.values():
            if o["status"] == "OPEN":
                o.update(status="UNFILLED_END_OF_DATA", reason="NO_MORE_EXECUTION_OBSERVATIONS", reservedCash=0.0)
        self.finished = True
        self._audit("SESSION_FINISHED", {"orders": list(self.orders.values()), "summary": self.book.summary()})

    def save_checkpoint(self, path):
        payload = {"manifestHash": self.manifest_hash, "clock": self.clock.isoformat(),
                   "index": self.__index, "releasedInputHash": digest(self.__released),
                   "nativeState": self.book.state(), "marks": self.book.proxy.marks,
                   "decisions": self.decisions, "jjReads": self.j_reads, "orders": self.orders,
                   "trades": self.trades, "evaluations": self.evaluations, "trace": self.trace,
                   "navPath": self.nav_path, "auditTip": self.audit_tip, "auditSequence": self.audit_sequence}
        write_json(path, {"payload": payload, "sha256": digest(payload)})

    def restore_checkpoint(self, path):
        import json
        from pathlib import Path
        obj=json.loads(Path(path).read_text(encoding="utf-8"))
        p=obj["payload"]
        if obj["sha256"] != digest(p) or p["manifestHash"] != self.manifest_hash:
            raise ValueError("CHECKPOINT_OR_DATASET_INTEGRITY_FAILURE")
        index=p["index"]
        prefix=self.__vault[:index]
        if not (0 <= index <= len(self.__vault)) or digest(prefix) != p["releasedInputHash"]:
            raise ValueError("CHECKPOINT_RELEASE_MISMATCH")
        clock=dt(p["clock"])
        if prefix and any(dt(e["historicalAvailableAt"]) > clock for e in prefix):
            raise ValueError("CHECKPOINT_FUTURE_RELEASE")
        # Persistent resumption must additionally bind the original journal.
        # This v0.1 restore is read-only/in-memory; no silent journal fork.
        if self.audit_path:
            raise ValueError("PERSISTENT_RESUME_NOT_IMPLEMENTED_READ_ONLY_RESTORE_ONLY")
        self.book=NativeBook(dt(self.start_at).date().isoformat(),self.calendar,self.initial_capital,
                             p["marks"],p["nativeState"])
        self.book.env.calendar_dt=self.book.env.trading_dt=clock
        self.clock=clock;self.__index=index;self.__released=copy.deepcopy(prefix)
        self.decisions=p["decisions"];self.j_reads=p["jjReads"];self.orders=p["orders"]
        self.trades=p["trades"];self.evaluations=p["evaluations"];self.trace=p["trace"];self.nav_path=p["navPath"]
        return self.book.summary()

    def report(self):
        peak, max_dd = self.initial_capital, 0.0
        for p in self.nav_path:
            peak = max(peak, p["nav"])
            max_dd = max(max_dd, (peak - p["nav"]) / peak)
        return {"classification": self.classification, "blind": False, "datasetAndCostHash": self.manifest_hash,
                "costAssumptions": self.fees.manifest(), "releasedEvents": len(self.__released),
                "releasedBatches": len(self.trace), "lastLogicalAt": self.clock.isoformat(),
                "decisions": copy.deepcopy(list(self.decisions.values())), "jjReads": copy.deepcopy(self.j_reads),
                "orders": copy.deepcopy(list(self.orders.values())), "trades": copy.deepcopy(self.trades),
                "evaluationReasons": dict(Counter(e["reason"] for e in self.evaluations)),
                "fees": money(sum(sum(t["fees"].values()) for t in self.trades)),
                "maxDrawdown": max_dd, "nativeSummary": self.book.summary(),
                "return": self.book.portfolio.total_value / self.initial_capital - 1,
                "performanceAttribution": "MECHANISM_OR_SEEN_HISTORY_NOT_INVESTMENT_SKILL_EVIDENCE",
                "persistentForwardAccountAffected": False}
