"""Actual PaperLab/RQAlpha consumers, with explicitly synthetic market inputs."""
from copy import deepcopy
import json
import os
from pathlib import Path
import unittest

from scripts.simulation_demo import build_demo, seed, synthetic_inputs
from xuntian.simulation import ResearchSimulation, run_paired_pressure


PAPERLAB_SOURCE = Path(os.environ.get("XUNTIAN_PAPERLAB_SRC", str(
    Path(__file__).resolve().parents[2] / "private/runtime/PaperTradingLab/src")))


class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.v = synthetic_inputs()

    def engine(self, **kwargs):
        return ResearchSimulation(paperlab_source=PAPERLAB_SOURCE, account_id=kwargs.pop("account_id", "test"),
                                  **{k: self.v[k] for k in ("calendar", "start_at", "rules", "fees", "risk")},
                                  capital=kwargs.pop("capital", 100000), **kwargs)

    def execute(self, engine, intent=None, **kwargs):
        engine.register_intent(intent or self.v["intent"])
        result = engine.execute_open(kwargs.pop("session", self.v["session"]),
                                     kwargs.pop("quotes", self.v["quotes"]),
                                     kwargs.pop("capacities", self.v["capacities"]),
                                     as_of=kwargs.pop("as_of", self.v["as_of"]), **kwargs)
        return result["results"][0]

    def test_cash_inventory_conservation_and_real_native_fee_application(self):
        engine = self.engine()
        result = self.execute(engine)
        state = engine.state()
        self.assertEqual(state["engine"], "RQAlpha")
        self.assertEqual(state["engineVersion"], "6.4.2")
        self.assertEqual(result["filled_quantity"], 1000)
        self.assertEqual(result["fees"], {"commission": 5.0, "stamp_tax": 0.0, "transfer_fee": 0.1})
        self.assertAlmostEqual(state["cash"] + state["positions"][0]["quantity"] * 10 + state["execution_fees"], 100000)
        self.assertEqual(state["positions"][0]["sellableBeforeLabReservations"], 0)
        self.assertEqual(state["executions"], 1)
        self.assertEqual(result["account_after"]["executions"], 1)

    def test_intent_and_open_idempotency_survive_checkpoint(self):
        engine = self.engine()
        engine.register_intent(self.v["intent"])
        self.assertTrue(engine.register_intent(self.v["intent"])["idempotent_replay"])
        self.execute(engine)
        before = engine.state()
        restored = ResearchSimulation.from_checkpoint(json.loads(json.dumps(engine.checkpoint())), paperlab_source=PAPERLAB_SOURCE)
        self.assertTrue(restored.register_intent(self.v["intent"])["idempotent_replay"])
        replay = restored.execute_open(self.v["session"], self.v["quotes"], self.v["capacities"], as_of=self.v["as_of"])
        self.assertTrue(replay["idempotent_replay"])
        self.assertEqual(restored.state(), before)
        self.assertEqual(len(restored.trades), 1)

    def test_immutable_intent_target_and_open_versions(self):
        engine = self.engine()
        engine.register_intent(self.v["intent"])
        with self.assertRaisesRegex(ValueError, "INTENT_ID_CONFLICT"):
            engine.register_intent({**self.v["intent"], "target_quantity": 2000})
        with self.assertRaisesRegex(ValueError, "TARGET_VERSION_CONFLICT"):
            engine.register_intent({**self.v["intent"], "id": "other", "target_quantity": 2000})
        self.execute(engine)
        revised = deepcopy(self.v["quotes"])
        revised[0]["open"] = 10.1
        with self.assertRaisesRegex(ValueError, "OPEN_BATCH_CONFLICT"):
            engine.execute_open(self.v["session"], revised, self.v["capacities"], as_of=self.v["as_of"])

    def test_fixed_next_open_expiry_and_missed_day_are_not_shifted(self):
        ready = "2026-11-04T09:30:00+08:00"
        engine = self.engine()
        order = {**self.v["intent"], "decision_ready_at": ready, "valid_until": "2026-11-05T09:31:00+08:00"}
        saved = engine.register_intent(order)
        self.assertEqual(saved["entry_session"], "2026-11-05")
        expired = self.execute(self.engine(), {**self.v["intent"], "valid_until": "2026-11-04T09:30:00+08:00"})
        self.assertEqual(expired["status"], "EXPIRED")
        missed = self.execute(self.engine(), session="2026-11-05", quotes=[], capacities=[], as_of="2026-11-05T09:30:01+08:00")
        self.assertEqual(missed["reason"], "MISSED_FIXED_PLANNED_OPEN")
        self.assertEqual(missed["entry_session"], "2026-11-04")

    def test_missing_raw_observation_halt_zero_and_stale_do_not_fill(self):
        cases = [("price_basis", "adjusted_research", "RAW_CNY_QUOTE_REQUIRED"),
                 ("observed", False, "OPEN_NOT_OBSERVED"),
                 ("trade_status", "SUSPENDED", "SUSPENDED"),
                 ("trade_status", "UNKNOWN", "TRADING_STATUS_UNKNOWN"),
                 ("opening_volume_shares", 0, "NO_OPENING_TRADES"),
                 ("stale", True, "STALE_OR_NON_OPEN_OBSERVATION"),
                 ("available_at", "2026-11-04T10:00:00+08:00", "OPEN_QUOTE_NOT_YET_AVAILABLE")]
        for field, value, reason in cases:
            with self.subTest(field=field, value=value):
                quotes = deepcopy(self.v["quotes"])
                quotes[0][field] = value
                engine = self.engine()
                result = self.execute(engine, quotes=quotes)
                self.assertEqual(result["reason"], reason)
                self.assertEqual(engine.state()["cash"], 100000)
                self.assertEqual(engine.state()["execution_fees"], 0)
        self.assertEqual(self.execute(self.engine(), quotes=[])["reason"], "OPEN_QUOTE_MISSING")

    def test_price_bands_queue_and_fixed_limit(self):
        up = deepcopy(self.v["quotes"])
        up[0]["open"] = 11
        result = self.execute(self.engine(), {**self.v["intent"], "limit_price": 11}, quotes=up)
        self.assertEqual(result["reason"], "LIMIT_UP_QUEUE_UNKNOWN")
        down = deepcopy(self.v["quotes"])
        down[0]["open"] = 9
        engine = self.engine(initial_fills=[seed(3000)])
        result = self.execute(engine, {**self.v["intent"], "limit_price": 9}, quotes=down)
        self.assertEqual(result["reason"], "LIMIT_DOWN_QUEUE_UNKNOWN")
        self.assertEqual(self.execute(self.engine(), {**self.v["intent"], "limit_price": 9.99})["reason"],
                         "FIXED_LIMIT_NOT_MARKETABLE_AT_OPEN")
        bad = deepcopy(self.v["quotes"])
        bad[0]["open"] = 12
        engine = self.engine(initial_fills=[seed(3000)])
        result = self.execute(engine, quotes=bad)
        self.assertEqual(result["reason"], "OPEN_OUTSIDE_VERIFIED_DAILY_BAND")
        self.assertEqual(engine.state()["totalValue"], 100000)  # invalid mark was not released

    def test_unknown_or_mismatched_rule_fee_and_risk_never_invent_defaults(self):
        for group, field in (("rules", "tick_size"), ("rules", "order_acceptance_verified"),
                             ("rules", "opening_auction_limit_orders_supported"),
                             ("fees", "transfer_rate"), ("risk", "max_gross_weight")):
            with self.subTest(group=group):
                original = deepcopy(self.v)
                target = self.v[group][self.v["symbol"]][self.v["session"]] if group == "rules" else self.v[group]
                del target[field]
                engine = self.engine()
                result = self.execute(engine)
                self.assertEqual(result["filled_quantity"], 0)
                self.assertEqual(engine.total_fees, 0)
                self.v = original
        wrong = self.execute(self.engine(), {**self.v["intent"], "rule_version": "wrong"})
        self.assertEqual(wrong["reason"], "RULE_POLICY_UNKNOWN_OR_VERSION_MISMATCH")

    def test_explicit_capacity_partial_lot_and_no_daily_volume_fallback(self):
        for capacities in ([], [{**self.v["capacities"][0], "scope": "DAILY_TOTAL"}],
                           [{**self.v["capacities"][0], "available_at": "2026-11-04T15:00:00+08:00"}]):
            with self.subTest(capacities=capacities):
                result = self.execute(self.engine(), capacities=capacities)
                self.assertEqual(result["reason"], "OPENING_CAPACITY_UNKNOWN_NO_DAILY_VOLUME_FALLBACK")
        thin = [{**self.v["capacities"][0], "volume_shares": 1500}]
        engine = self.engine()
        result = self.execute(engine, capacities=thin)
        self.assertEqual(result["status"], "PARTIALLY_FILLED")
        self.assertEqual(result["filled_quantity"], 100)  # 150-share cap -> valid 100-share lot
        self.assertEqual(result["unfilled_quantity"], 900)
        self.assertEqual(engine.total_fees, 5.01)

    def test_open_capacity_is_shared_and_intent_priority_survives_json_sorting(self):
        engine = self.engine()
        first = {**self.v["intent"], "id": "z-first", "target_quantity": 600, "target_version": "one"}
        second = {**self.v["intent"], "id": "a-second", "target_quantity": 1000, "target_version": "two"}
        engine.register_intent(first)
        engine.register_intent(second)
        restored = ResearchSimulation.from_checkpoint(json.loads(json.dumps(engine.checkpoint(), sort_keys=True)), paperlab_source=PAPERLAB_SOURCE)
        cap = [{**self.v["capacities"][0], "volume_shares": 7000}]
        result = restored.execute_open(self.v["session"], self.v["quotes"], cap, as_of=self.v["as_of"])
        self.assertEqual([r["intent_id"] for r in result["results"]], ["z-first", "a-second"])
        self.assertEqual([r["filled_quantity"] for r in result["results"]], [600, 100])
        self.assertEqual(result["capacity_remaining"][self.v["symbol"]], 0)
        self.assertEqual(sum(t["filled_quantity"] for t in restored.trades), 700)

    def test_t_plus_1_inventory_and_next_session_native_rollover(self):
        engine = self.engine(initial_fills=[seed(3000, at=self.v["start_at"])])
        result = self.execute(engine)
        self.assertEqual(result["reason"], "T_PLUS_1_OR_INVENTORY")
        next_intent = {**self.v["intent"], "id": "next-day", "target_version": "next-day-v1", "target_quantity": 0,
                       "decision_ready_at": "2026-11-04T16:00:00+08:00", "valid_until": "2026-11-05T09:31:00+08:00"}
        quotes = [{**self.v["quotes"][0], "session": "2026-11-05", "observed_at": "2026-11-05T09:30:00+08:00",
                   "available_at": "2026-11-05T09:30:00+08:00"}]
        caps = [{**self.v["capacities"][0], "session": "2026-11-05"}]
        actions = {self.v["symbol"]: {"version": "synthetic-actions-v1", "source_refs": ["synthetic://no-actions"],
                   "available_at": "2026-11-05T09:00:00+08:00", "status": "NO_ACTIONS_VERIFIED",
                   "from_session": "2026-11-04", "through_session": "2026-11-05"}}
        result = self.execute(engine, next_intent, session="2026-11-05", quotes=quotes, capacities=caps,
                              as_of="2026-11-05T09:30:01+08:00", corporate_actions=actions)
        self.assertEqual(result["filled_quantity"], 3000)
        self.assertEqual(engine.state()["positions"], [])
        self.assertEqual(result["fees"], {"commission": 9.0, "stamp_tax": 15.0, "transfer_fee": 0.3})

    def test_carry_requires_explicit_no_action_evidence(self):
        engine = self.engine(initial_fills=[seed(3000)])
        self.execute(engine)
        order = {**self.v["intent"], "id": "next", "target_version": "next", "target_quantity": 0,
                 "decision_ready_at": "2026-11-04T16:00:00+08:00", "valid_until": "2026-11-05T09:31:00+08:00"}
        result = self.execute(engine, order, session="2026-11-05", as_of="2026-11-05T09:30:01+08:00", quotes=[], capacities=[])
        self.assertEqual(result["reason"], "CORPORATE_ACTIONS_UNKNOWN")
        self.assertEqual(result["filled_quantity"], 0)

    def test_cash_fees_quantity_and_post_fee_weight_limits(self):
        result = self.execute(self.engine(capital=1000))
        self.assertEqual(result["filled_quantity"], 0)
        self.v["risk"]["max_position_weight"] = 1.0
        self.v["risk"]["max_gross_weight"] = 1.0
        result = self.execute(self.engine(capital=2050))
        self.assertEqual(result["filled_quantity"], 200)
        self.assertAlmostEqual(result["account_after"]["cash"], 44.98)
        self.v["risk"]["max_position_quantity"] = 250
        result = self.execute(self.engine())
        self.assertEqual(result["filled_quantity"], 200)
        self.v["risk"]["max_position_quantity"] = 10000
        self.v["risk"]["max_position_weight"] = 0.2
        result = self.execute(self.engine(capital=10000))
        self.assertEqual(result["filled_quantity"], 100)  # fees make 200 shares exceed 20%
        self.assertLessEqual(1000 / result["account_after"]["totalValue"], 0.2)

    def test_explicit_different_lot_grid_and_odd_residual(self):
        rule = self.v["rules"][self.v["symbol"]][self.v["session"]]
        rule.update(buy_minimum=200, buy_increment=1)
        result = self.execute(self.engine(), {**self.v["intent"], "target_quantity": 201})
        self.assertEqual(result["filled_quantity"], 201)
        self.assertEqual(self.execute(self.engine(), {**self.v["intent"], "target_quantity": 199})["filled_quantity"], 0)
        engine = self.engine(initial_fills=[seed(75)])
        result = self.execute(engine, {**self.v["intent"], "target_quantity": 0})
        self.assertEqual(result["filled_quantity"], 75)
        self.assertEqual(engine.state()["positions"], [])

    def test_paired_accounts_keep_judgment_and_change_actions_without_cost_bias(self):
        demo = build_demo(PAPERLAB_SOURCE)
        scenarios = {s["scenario"]: s for s in demo["paired_pressure"]["scenarios"]}
        self.assertEqual(len({s["judgment_hash"] for s in scenarios.values()}), 1)
        results = {k: v["opening_result"]["results"][0] for k, v in scenarios.items()}
        self.assertEqual((results["empty"]["side"], results["high_position"]["side"]), ("BUY", "SELL"))
        self.assertEqual(results["near_drawdown_budget"]["reason"], "DRAWDOWN_ENTRY_BUDGET")
        self.assertEqual(results["t_plus_1_locked"]["filled_quantity"], 0)
        self.assertEqual(results["opening_capacity_limited_exit"]["filled_quantity"], 10000)
        self.assertEqual(results["opening_capacity_limited_exit"]["status"], "PARTIALLY_FILLED")
        for scenario in scenarios.values():
            market = scenario["opening_result"]["market_input"]
            self.assertEqual(market["quotes"], demo["inputs"]["quotes"])
            self.assertEqual(market["capacities"], demo["inputs"]["capacities"])
        lower, higher = results["same_state_lower_cost"], results["same_state_higher_cost"]
        for key in ("side", "filled_quantity", "fees", "judgment_hash"):
            self.assertEqual(lower[key], higher[key])
        self.assertEqual(lower["account_after"]["cash"], higher["account_after"]["cash"])
        self.assertNotEqual(lower["account_before"]["positions"][0]["averagePrice"], higher["account_before"]["positions"][0]["averagePrice"])
        self.assertEqual(demo["idempotency"]["before"], demo["idempotency"]["after"])
        json.dumps(demo, allow_nan=False)

    def test_paired_scenarios_cannot_silently_change_frozen_market(self):
        with self.assertRaisesRegex(ValueError, "MUST_BE_SHARED"):
            run_paired_pressure(self.v["judgment"], self.v["intent"],
                                [{"id": "changed", "capital": 100000, "capacities": []}],
                                paperlab_source=PAPERLAB_SOURCE,
                                **{k: self.v[k] for k in ("calendar", "start_at", "rules", "fees", "risk",
                                                         "session", "quotes", "capacities", "as_of")})


if __name__ == "__main__":
    unittest.main()
