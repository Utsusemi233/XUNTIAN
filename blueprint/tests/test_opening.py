"""Actual NativeBook consumers; all successful fills use synthetic evidence."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from scripts.opening_demo import synthetic_opening_inputs, engine, bind
from xuntian.experience import build_research_packet
from xuntian.opening import (SourceBoundOpeningSimulation, OBSERVED_REPLAY,
                            QUOTE_FIELDS, CAPACITY_FIELDS)
from xuntian.simulation import ResearchSimulation


PAPERLAB = Path(os.environ.get("XUNTIAN_PAPERLAB_SRC", str(
    Path(__file__).resolve().parents[2] / "private/runtime/PaperTradingLab/src")))


class OpeningTests(unittest.TestCase):
    def setUp(self):
        self.v = synthetic_opening_inputs()

    def engine(self, **kwargs):
        return engine(self.v, PAPERLAB, **kwargs)

    def execute(self, e=None, *, as_of=None, packet=None):
        e = e or self.engine()
        e.register_intent(self.v["intent"])
        return e, e.execute_open(self.v["session"], self.v["quotes"], self.v["capacities"],
                                as_of=as_of or self.v["as_of"], packet=packet)

    def update_bound(self, profile, field, value):
        profile[field] = value
        binding = profile["bindings"][field]
        source = next(s for s in self.v["evidence_sources"] if s["id"] == binding["source_ref"])
        source["facts"][binding["field"]]["value"] = value

    def test_ready_0924_and_0926_plan_different_fixed_auctions(self):
        e = self.engine()
        early = e.register_intent(self.v["intent"])
        self.assertEqual(early["entry_session"], "2026-11-04")
        self.assertEqual(early["opening_plan"]["submission_deadline"], "2026-11-04T09:25:00+08:00")
        later = deepcopy(self.v["intent"])
        later.update(id="late", target_version="late-v", decision_ready_at="2026-11-04T09:26:00+08:00",
                     valid_until="2026-11-05T09:26:00+08:00")
        self.assertEqual(e.register_intent(later)["entry_session"], "2026-11-05")
        exact = {**later, "id": "boundary", "decision_ready_at": "2026-11-04T09:25:00+08:00"}
        self.assertEqual(e.register_intent(exact)["entry_session"], "2026-11-05")

    def test_late_acquisition_waits_then_native_trade_preserves_0925_event(self):
        e = self.engine()
        before = e.checkpoint()
        e, waiting = self.execute(e, as_of="2026-11-04T09:25:30+08:00")
        self.assertEqual(waiting["status"], "WAITING_EVIDENCE")
        self.assertEqual(e.state()["executions"], 0)
        self.assertEqual(e.book.state(), before["payload"]["native_state"])
        self.assertFalse(e.opens)
        _, result = self.execute(e)
        fill = result["results"][0]
        self.assertEqual(fill["filled_quantity"], 1000)
        self.assertEqual(fill["simulated_execution_at"], "2026-11-04T09:25:00+08:00")
        self.assertEqual(fill["observed_result_at"], "2026-11-04T09:26:06+08:00")
        self.assertEqual(fill["opening_clocks"]["quote_at"], self.v["quotes"][0]["quote_at"])
        self.assertEqual(e.book.env.trading_dt.isoformat(), fill["simulated_execution_at"])
        self.assertEqual(e.state()["positions"][0]["sellableBeforeLabReservations"], 0)
        self.assertEqual(fill["fees"]["commission"], 5)
        self.assertAlmostEqual(e.state()["cash"] + 1000 * 10 + e.total_fees, 100000)
        self.assertEqual(e.trades[0]["opening_clocks"], fill["opening_clocks"])

    def test_wait_can_retry_same_fixed_day_without_moving_the_plan(self):
        e = self.engine()
        e.register_intent(self.v["intent"])
        for at in ("2026-11-04T09:24:30+08:00", "2026-11-04T09:26:02+08:00"):
            out = e.execute_open(self.v["session"], self.v["quotes"], self.v["capacities"], as_of=at)
            self.assertFalse(out["committed"])
        self.assertEqual(e.intents[self.v["intent"]["id"]]["entry_session"], self.v["session"])
        self.assertEqual(self.execute(e)[1]["results"][0]["status"], "FILLED")

    def test_nonauction_first_trade_and_missing_exact_event_cannot_masquerade(self):
        for field, value, reason in (("scope", "CONTINUOUS_FIRST_TRADE", "NOT_AN_OPENING_AUCTION_TRADE"),
                                      ("event_at", None, "EXACT_AUCTION_EVENT_TIME_NOT_ESTABLISHED"),
                                      ("event_at", "2026-11-04T09:30:00+08:00", "EXACT_AUCTION_EVENT_TIME_NOT_ESTABLISHED"),
                                      ("price_basis", "adjusted_research", "RAW_CNY_QUOTE_REQUIRED")):
            with self.subTest(field=field, value=value):
                self.setUp()
                self.update_bound(self.v["quotes"][0], field, value)
                e, out = self.execute()
                self.assertEqual(out["status"], "WAITING_EVIDENCE")
                self.assertTrue(any(reason in g for g in out["gaps"]))
                self.assertEqual(e.state()["executions"], 0)

    def test_old_session_cumulative_volume_and_missing_commission_refuse(self):
        cases = ("old_session", "daily_capacity", "commission", "missing_capacity")
        for case in cases:
            with self.subTest(case=case):
                self.setUp()
                if case == "old_session":
                    self.v["quotes"][0]["session"] = "2026-11-03"
                elif case == "daily_capacity":
                    self.update_bound(self.v["capacities"][0], "scope", "DAILY_CUMULATIVE")
                elif case == "commission":
                    del self.v["fees"]["commission_rate"]
                else:
                    self.v["capacities"] = []
                e, out = self.execute()
                self.assertEqual(out["status"], "WAITING_EVIDENCE")
                self.assertEqual(e.state()["cash"], 100000)
                self.assertEqual(e.total_fees, 0)

    def test_source_refs_alone_are_not_evidence_and_future_dependency_blocks(self):
        self.v["quotes"][0].pop("bindings")
        e, out = self.execute()
        self.assertTrue(any("MISSING_FIELD_BINDING" in g for g in out["gaps"]))
        self.setUp()
        source = next(s for s in self.v["evidence_sources"] if s["id"] == "synthetic-auction-print")
        source["source_refs"] = ["missing-original-print"]
        _, out = self.execute()
        self.assertTrue(any("missing_source_ref" in g for g in out["gaps"]))
        self.setUp()
        future = deepcopy(self.v["evidence_sources"][0])
        future.update(id="future-original", acquired_at="2026-11-04T10:00:00+08:00", source_refs=[])
        self.v["evidence_sources"].append(future)
        source = next(s for s in self.v["evidence_sources"] if s["id"] == "synthetic-auction-print")
        source["source_refs"] = ["future-original"]
        _, out = self.execute()
        self.assertTrue(any("after_cutoff" in g for g in out["gaps"]))

    def test_rule_cannot_establish_security_status_or_account_acceptance(self):
        rule = self.v["rules"][self.v["symbol"]][self.v["session"]]
        source = next(s for s in self.v["evidence_sources"] if s["id"] == rule["bindings"]["special_status"]["source_ref"])
        source["facts"]["special_status"]["role"] = "exchange_rule"
        _, out = self.execute()
        self.assertTrue(any("special_status:FACT_ROLE" in g for g in out["gaps"]))
        self.setUp()
        acceptance = self.v["intent"]["acceptance"]
        source = next(s for s in self.v["evidence_sources"] if s["id"] == acceptance["source_refs"][0])
        source["facts"]["order_acceptance_verified"]["context"]["account_id"] = "some-other-account"
        _, out = self.execute()
        self.assertTrue(any("order_acceptance_verified:FACT_SCOPE" in g for g in out["gaps"]))

    def test_policies_must_be_known_at_decision_not_merely_before_processing(self):
        risk = self.v["risk"]
        source = next(s for s in self.v["evidence_sources"] if s["id"] == risk["source_refs"][0])
        source.update(acquired_at="2026-11-04T09:24:30+08:00", generated_at="2026-11-04T09:24:30+08:00")
        risk.update(available_at=source["generated_at"], generated_at=source["generated_at"])
        _, out = self.execute()
        self.assertTrue(any("EVIDENCE_AFTER_REQUIRED_CUTOFF" in g for g in out["gaps"]))

    def test_judgment_dependencies_must_also_be_available_at_decision(self):
        ref = self.v["judgment"]["source_refs"][0]
        source = next(s for s in self.v["evidence_sources"] if s["id"] == ref)
        source.update(acquired_at="2026-11-04T09:24:30+08:00", generated_at="2026-11-04T09:24:30+08:00")
        e, out = self.execute()
        self.assertTrue(any(":judgment:EVIDENCE_AFTER_REQUIRED_CUTOFF" in g for g in out["gaps"]))
        self.assertFalse(e.opens)

    def test_future_packet_public_reconstruction_and_changed_fact_rejected(self):
        packet = build_research_packet("2026-11-04T10:00:00+08:00", self.v["evidence_sources"])
        with self.assertRaisesRegex(ValueError, "NONFUTURE_SYSTEM_ACQUIRED"):
            self.execute(packet=packet)
        packet["cutoff"] = self.v["as_of"]
        packet["availability_mode"] = "public_reconstruction"
        with self.assertRaisesRegex(ValueError, "NONFUTURE_SYSTEM_ACQUIRED"):
            self.execute(packet=packet)
        self.v["quotes"][0]["open"] = 10.1
        _, out = self.execute()
        self.assertTrue(any("open:BOUND_FACT_VALUE_MISMATCH" in g for g in out["gaps"]))

    def test_observed_classification_refuses_synthetic_evidence_and_seeds(self):
        e, out = self.execute(self.engine(classification=OBSERVED_REPLAY))
        self.assertTrue(any("SYNTHETIC_EVIDENCE" in g for g in out["gaps"]))
        self.assertEqual(e.state()["executions"], 0)
        with self.assertRaisesRegex(ValueError, "SYNTHETIC_INITIAL_INVENTORY"):
            self.engine(classification=OBSERVED_REPLAY, initial_fills=[{}])

    def test_native_consumer_terminal_refusal_keeps_cash_and_fees(self):
        self.v["intent"]["limit_price"] = 9.99
        e, out = self.execute()
        self.assertTrue(out["committed"])
        self.assertEqual(out["results"][0]["reason"], "FIXED_LIMIT_NOT_MARKETABLE_AT_OPEN")
        self.assertEqual(e.state()["cash"], 100000)
        self.assertEqual(e.total_fees, 0)

    def test_native_tplus1_two_predeclared_targets_and_shared_capacity(self):
        e = self.engine()
        e.register_intent(self.v["intent"])
        sell = deepcopy(self.v["intent"])
        sell.update(id="same-auction-sell", target_version="sell-v", target_quantity=0)
        new_sources = []
        rule = self.v["rules"][self.v["symbol"]][self.v["session"]]
        bind(sell["acceptance"], {"order_acceptance_verified": ("order_eligibility", "boolean")},
             {"symbol": self.v["symbol"], "session": self.v["session"], "market": rule["market"],
              "account_id": self.v["account_id"], "intent_id": sell["id"]}, "sell-eligibility", new_sources,
             acquired_at="2026-11-03T15:00:00+08:00")
        e.register_intent(sell)
        packet = build_research_packet(self.v["as_of"], new_sources)
        out = e.execute_open(self.v["session"], self.v["quotes"], self.v["capacities"], as_of=self.v["as_of"], packet=packet)
        self.assertEqual([r["filled_quantity"] for r in out["results"]], [1000, 0])
        self.assertEqual(out["results"][1]["reason"], "T_PLUS_1_OR_INVENTORY")
        self.assertEqual(e.state()["positions"][0]["sellableBeforeLabReservations"], 0)
        self.assertEqual(out["capacity_remaining"][self.v["symbol"]], 9000)
        self.assertEqual(e.total_fees, 5.10)

    def test_idempotency_checkpoint_and_execution_model_guard(self):
        e, out = self.execute()
        checkpoint = json.loads(json.dumps(e.checkpoint()))
        restored = SourceBoundOpeningSimulation.from_checkpoint(checkpoint, paperlab_source=PAPERLAB)
        self.assertEqual(restored.state(), e.state())
        self.assertTrue(restored.register_intent(self.v["intent"])["idempotent_replay"])
        _, replay = self.execute(restored)
        self.assertTrue(replay["idempotent_replay"])
        self.assertEqual(len(restored.trades), 1)
        with self.assertRaisesRegex(ValueError, "EXECUTION_MODEL_MISMATCH"):
            ResearchSimulation.from_checkpoint(checkpoint, paperlab_source=PAPERLAB)
        self.assertEqual(restored.state()["execution_fees"], out["account"]["execution_fees"])

    def test_native_next_day_settlement_requires_corporate_action_evidence(self):
        e, _ = self.execute()
        day, symbol = "2026-11-05", self.v["symbol"]
        ready, as_of = "2026-11-04T09:26:06+08:00", day + "T09:26:06+08:00"
        sell = deepcopy(self.v["intent"])
        sell.update(id="next-day-sell", target_version="next-sell-v", target_quantity=0,
                    decision_ready_at=ready, valid_until=day + "T09:25:10+08:00")
        sources = []
        market = self.v["clock_contract"]["market"]
        bind(sell["acceptance"], {"order_acceptance_verified": ("order_eligibility", "boolean")},
             {"symbol": symbol, "session": day, "market": market, "account_id": self.v["account_id"],
              "intent_id": sell["id"]}, "next-sell-eligibility", sources, acquired_at=ready)
        e.register_intent(sell)
        quote = deepcopy(self.v["quotes"][0])
        quote.update(session=day, event_at=day + "T09:25:00+08:00", quote_at=day + "T09:25:01+08:00",
                     acquired_at=day + "T09:26:00+08:00")
        bind(quote, QUOTE_FIELDS, {"symbol": symbol, "session": day}, "next-quote", sources,
             acquired_at=quote["acquired_at"], generated_at=day + "T09:26:05+08:00")
        capacity = deepcopy(self.v["capacities"][0])
        capacity.update(id="next-capacity", session=day, event_at=quote["event_at"])
        bind(capacity, CAPACITY_FIELDS, {"symbol": symbol, "session": day}, "next-capacity-source", sources,
             acquired_at=quote["acquired_at"], generated_at=quote["available_at"])
        packet = build_research_packet(as_of, sources)
        waiting = e.execute_open(day, [quote], [capacity], as_of=as_of, packet=packet)
        self.assertEqual(waiting["status"], "WAITING_EVIDENCE")
        self.assertEqual(e.book.env.trading_dt.date().isoformat(), "2026-11-04")
        action = {"status": "NO_ACTIONS_VERIFIED", "from_session": "2026-11-04", "through_session": day}
        bind(action, {k: ("corporate_actions", unit) for k, unit in
             (("status", "status"), ("from_session", "date"), ("through_session", "date"))},
             {"symbol": symbol}, "next-action", sources, acquired_at="2026-11-04T15:00:00+08:00")
        packet = build_research_packet(as_of, sources)
        out = e.execute_open(day, [quote], [capacity], as_of=as_of, packet=packet, corporate_actions={symbol: action})
        self.assertEqual(out["results"][0]["filled_quantity"], 1000)
        self.assertEqual(out["results"][0]["side"], "SELL")
        self.assertEqual(e.state()["positions"], [])
        self.assertEqual(e.state()["executions"], 2)

    def test_capacity_applies_research_participation_then_valid_lots(self):
        self.update_bound(self.v["capacities"][0], "volume_shares", 1500)
        e, out = self.execute()
        self.assertEqual(out["results"][0]["filled_quantity"], 100)
        self.assertEqual(out["results"][0]["status"], "PARTIALLY_FILLED")
        self.assertEqual(e.state()["positions"][0]["quantity"], 100)

    def test_missed_fixed_auction_does_not_fill_next_day(self):
        e = self.engine()
        e.register_intent(self.v["intent"])
        out = e.execute_open("2026-11-05", [], [], as_of="2026-11-05T09:26:00+08:00")
        self.assertEqual(out["results"][0]["reason"], "MISSED_FIXED_PLANNED_OPEN")
        self.assertEqual(e.state()["executions"], 0)


if __name__ == "__main__":
    unittest.main()
