"""Point-in-time state and actual native execution/reward consumer checks."""
from copy import deepcopy
from datetime import date, timedelta
import importlib.util
import json
import os
from pathlib import Path
import sys
import unittest

from scripts.policy_demo import synthetic_episode_inputs
from xuntian.market import build_snapshot, session_at
from xuntian.policy import (PolicyEpisode, compare_policies, decide_policy, freeze_features,
                            make_gym_env, nav_reward, research_features)
from xuntian.research import run_research


PAPERLAB_SOURCE = Path(os.environ.get("XUNTIAN_PAPERLAB_SRC", str(
    Path(__file__).resolve().parents[2] / "private/runtime/PaperTradingLab/src")))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.inputs = synthetic_episode_inputs(PAPERLAB_SOURCE)

    def episode(self, values=None):
        inputs = self.inputs if values is None else values
        return PolicyEpisode(paperlab_source=PAPERLAB_SOURCE, **{k: v for k, v in inputs.items() if k != "policies"})

    def features(self, frame=None, **kwargs):
        frame = frame or self.inputs["frames"][1]
        return freeze_features(frame["features"], names=self.inputs["feature_names"],
                               cutoff=kwargs.pop("cutoff", frame["cutoff"]), versions=kwargs.pop("versions", self.inputs["versions"]),
                               evidence=frame["evidence"], **kwargs)

    def test_news_reflection_and_unmatured_label_are_not_in_prior_state(self):
        result = self.features()
        self.assertEqual(result["values"]["factor_score"], 1)
        for name in ("news_score", "reflection_score", "label_feedback"):
            self.assertTrue(result["missing_mask"][name])
            self.assertIsNone(result["values"][name])
        reasons = {r["id"]: r["reason"] for r in result["exclusions"]}
        self.assertEqual(reasons["late-news"], "feature_after_cutoff")
        self.assertEqual(reasons["late-reflection-1"], "feature_after_cutoff")
        self.assertEqual(reasons["pending-label-1"], "label_not_matured")
        changed = deepcopy(self.inputs["frames"][1])
        next(r for r in changed["features"] if r["id"] == "late-news")["value"] = 999
        self.assertEqual(result, self.features(changed))

    def test_missing_sentiment_is_not_known_neutral_zero(self):
        missing = self.features(self.inputs["frames"][1])
        neutral = self.features(self.inputs["frames"][2])
        self.assertIsNone(missing["values"]["sentiment"])
        self.assertTrue(missing["missing_mask"]["sentiment"])
        self.assertEqual(neutral["values"]["sentiment"], 0)
        self.assertFalse(neutral["missing_mask"]["sentiment"])

    def test_dependency_clock_recurses_and_unknown_evidence_stays_missing(self):
        frame = deepcopy(self.inputs["frames"][1])
        news = next(r for r in frame["features"] if r["id"] == "late-news")
        news["source_refs"] = ["derived-early"]
        frame["evidence"].append({"id": "derived-early", "available_at": "2026-11-04T14:00:00+08:00",
                                  "source_refs": ["late-news-source"]})
        self.assertTrue(self.features(frame)["missing_mask"]["news_score"])
        frame["evidence"] = [s for s in frame["evidence"] if s["id"] != "late-news-source"]
        result = self.features(frame)
        self.assertEqual(next(r["reason"] for r in result["exclusions"] if r["id"] == "late-news"), "feature_evidence_unknown")

    def test_own_generation_and_version_clocks_cannot_be_overridden(self):
        for component in ("features", "model", "prompt", "policy"):
            versions = deepcopy(self.inputs["versions"])
            versions[component]["generated_at"] = "2026-11-10T00:00:00+08:00"
            with self.subTest(component=component), self.assertRaisesRegex(ValueError, "VERSION_AFTER_STATE_CUTOFF"):
                self.features(versions=versions)
        frame = deepcopy(self.inputs["frames"][1])
        frame["features"][0]["generated_at"] = "2026-11-04T16:00:01+08:00"
        self.assertIsNone(self.features(frame)["values"]["factor_score"])

    def test_mature_label_requires_both_maturity_and_own_availability(self):
        frame = deepcopy(self.inputs["frames"][1])
        record = next(r for r in frame["features"] if r["kind"] == "label")
        record.update(status="matured", mature_at="2026-11-04T15:50:00+08:00")
        self.assertEqual(self.features(frame)["values"]["label_feedback"], 0.2)
        record["available_at"] = "2026-11-04T17:00:00+08:00"
        self.assertIsNone(self.features(frame)["values"]["label_feedback"])

    def test_research_adapter_consumes_actual_b02_and_research_output(self):
        days, day = [], date(2026, 9, 28)
        while len(days) < 25:
            if day.weekday() < 5:
                days.append(day.isoformat())
            day += timedelta(days=1)
        rows = [{"symbol": "SH600000", "session": d, "open": 1 + i / 100, "close": 1 + i / 100,
                 "observed": True, "tradable": True, "price_basis": "adjusted_research",
                 "available_at": session_at(d).isoformat()} for i, d in enumerate(days)]
        cutoff = days[-1] + "T16:00:00+08:00"
        generated = days[-1] + "T16:00:01+08:00"
        snapshot = build_snapshot(rows, days, session=days[-1], cutoff=cutoff, universe=["SH600000"])
        research = run_research({}, snapshot, generated_at=generated)
        adapted = research_features(research, research_symbol="SH600000", feature_version="features-v1")
        names = ["momentum_20", "factor_score", "event_score", "sentiment"]
        versions = deepcopy(self.inputs["versions"])
        for component in versions.values():
            component.update(generated_at=days[0] + "T09:00:00+08:00", available_at=days[0] + "T09:00:00+08:00")
        old = freeze_features(adapted["records"], names=names, cutoff=cutoff, versions=versions, evidence=adapted["evidence"])
        self.assertTrue(old["missing_mask"]["momentum_20"])
        visible = freeze_features(adapted["records"], names=names, cutoff=days[-1] + "T16:00:02+08:00",
                                   versions=versions, evidence=adapted["evidence"])
        self.assertIsNotNone(visible["values"]["momentum_20"])
        self.assertEqual(visible["values"]["factor_score"], 0.0)
        self.assertTrue(visible["missing_mask"]["event_score"])
        self.assertTrue(visible["missing_mask"]["sentiment"])

    def test_observation_has_masks_objective_account_and_no_future_open(self):
        episode = self.episode()
        state = episode.state()
        self.assertNotIn("execution", state)
        self.assertNotIn("quotes", state)
        self.assertNotIn("averagePrice", state["account"])
        self.assertEqual(len(state["observation_vector"]), 2 * len(self.inputs["feature_names"]) + 6)
        idx = state["observation_layout"].index("missing:sentiment")
        self.assertEqual(state["observation_vector"][idx], 1)
        self.assertEqual(state["account"]["nav_cny"], 100000)

    def test_first_trajectory_wait_fill_wait_rejection_and_native_exit(self):
        episode = self.episode()
        policy = self.inputs["policies"][0]
        while not episode.ended:
            state = episode.state()
            episode.step(decide_policy(state, policy), transition_id=state["id"])
        trace = episode.trajectory()
        rows = trace["transitions"]
        self.assertEqual([r["action"]["kind"] for r in rows], ["WAIT", "TARGET", "WAIT", "TARGET", "TARGET"])
        self.assertEqual([r["reward"]["value"] for r in rows], [0.0, -5.11, -300.0, -1200.0, 490.15])
        self.assertEqual(rows[3]["execution"]["results"][0]["reason"], "LIMIT_DOWN_QUEUE_UNKNOWN")
        self.assertEqual(rows[3]["reward"]["fees_already_in_nav_cny"], 0)
        self.assertEqual(trace["native_account"]["positions"], [])
        self.assertEqual(trace["native_account"]["execution_fees"], 14.96)
        self.assertEqual(trace["native_account"]["engine"], "RQAlpha")
        self.assertAlmostEqual(trace["total_reward"], trace["native_account"]["totalValue"] - 100000)
        self.assertEqual(trace["native_account"]["totalValue"], 98985.04)
        with self.assertRaisesRegex(RuntimeError, "FINISHED"):
            episode.step({"kind": "WAIT"})

    def test_replayed_transition_is_not_a_second_execution_or_reward(self):
        episode = self.episode()
        first = episode.step({"kind": "TARGET", "target_quantity": 1000}, transition_id="synthetic-transition-0")
        account = episode.engine.state()
        reward = episode.trajectory()["total_reward"]
        replay = episode.step({"kind": "TARGET", "target_quantity": 1000}, transition_id=first["id"])
        self.assertTrue(replay["idempotent_replay"])
        self.assertFalse(replay["reward_eligible_this_call"])
        self.assertEqual(episode.engine.state(), account)
        self.assertEqual(episode.trajectory()["total_reward"], reward)
        self.assertEqual(len(episode.transitions), 1)

    def test_cash_capacity_lots_and_t_plus_one_are_left_to_native_execution(self):
        episode = self.episode()
        result = episode.step({"kind": "TARGET", "target_quantity": 1000000})
        fill = result["execution"]["results"][0]
        self.assertEqual(fill["status"], "PARTIALLY_FILLED")
        self.assertEqual(fill["filled_quantity"] % 100, 0)
        self.assertLessEqual(fill["filled_quantity"], 10000)
        self.assertGreaterEqual(result["account_after"]["cash"], 0)
        self.assertEqual(result["account_after"]["positions"][0]["sellableBeforeLabReservations"], 0)

    def test_unavailable_valuation_stops_reward_instead_of_fabricating_zero(self):
        values = deepcopy(self.inputs)
        values["frames"][1]["execution"]["quotes"][0]["observed"] = False
        episode = self.episode(values)
        episode.step({"kind": "TARGET", "target_quantity": 1000})
        result = episode.step({"kind": "WAIT"})
        self.assertIsNone(result["reward"]["value"])
        self.assertTrue(result["truncated"])
        self.assertFalse(result["reward_eligible_this_call"])
        self.assertIsNone(episode.trajectory()["total_reward"])
        self.assertFalse(episode.trajectory()["complete_horizon"])

    def test_net_nav_reward_does_not_charge_fees_twice_and_risk_terms_are_explicit(self):
        episode = self.episode()
        result = episode.step({"kind": "TARGET", "target_quantity": 1000})
        self.assertEqual(result["reward"]["base_delta_cny"], -5.1)
        self.assertEqual(result["reward"]["value"], -5.1)
        config = {**self.inputs["reward_config"], "drawdown_increase_coefficient": 2.0, "scale": 0.1}
        reward = nav_reward(result["account_before"], result["account_after"], config=config, initial_capital=100000)
        self.assertAlmostEqual(reward["value"], -1.53)
        config = {**self.inputs["reward_config"], "rejection_penalty_cny": 2}
        penalty = nav_reward(result["account_after"], result["account_after"], config=config,
                              initial_capital=100000, execution_statuses=["UNFILLED"])
        self.assertEqual(penalty["value"], -2)
        with self.assertRaisesRegex(ValueError, "REWARD_CONFIGURATION"):
            nav_reward(result["account_before"], result["account_after"], config={**config, "fee_penalty": 1}, initial_capital=100000)

    def test_wait_and_target_share_fixed_next_open_and_bad_action_does_not_mutate(self):
        episode = self.episode()
        before = episode.engine.state()
        with self.assertRaises(ValueError):
            episode.step({"kind": "TARGET", "target_quantity": -1})
        self.assertEqual(before, episode.engine.state())
        changed = deepcopy(self.inputs)
        changed["frames"][0]["execution"]["session"] = "2026-11-05"
        with self.assertRaisesRegex(ValueError, "NEXT_PLANNED_OPEN"):
            self.episode(changed).step({"kind": "WAIT"})

    def test_cash_and_simple_rule_comparison_share_initial_state_market_and_costs(self):
        result = compare_policies(paperlab_source=PAPERLAB_SOURCE, **self.inputs)
        self.assertTrue(result["comparable_complete_horizon"])
        trajectories = [p["trajectory"] for p in result["policies"]]
        self.assertEqual(len({t["initial_checkpoint_hash"] for t in trajectories}), 1)
        for i in range(5):
            markets = [t["transitions"][i]["execution"]["market_input"] for t in trajectories]
            self.assertEqual(markets[0], markets[1])
            self.assertEqual(markets[1], markets[2])
        self.assertEqual([t["total_reward"] for t in trajectories], [-1014.96, 0.0, -505.1])
        future = deepcopy(self.inputs)
        future["policies"][0]["generated_at"] = "2026-11-10T00:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "VERSION_AFTER_STATE_CUTOFF"):
            compare_policies(paperlab_source=PAPERLAB_SOURCE, **future)

    def test_actual_gym_steps_use_final_native_observation_and_terminal_reward_once(self):
        if importlib.util.find_spec("gymnasium") is None:
            existing = Path(os.environ.get("XUNTIAN_GYM_SITE_PACKAGES", str(
                Path(sys.executable).resolve().parents[2] / "finrl-env-20261026/Lib/site-packages")))
            if not existing.is_dir():
                self.skipTest("Existing Gym environment is not available; no dependency installed")
            sys.path.append(str(existing))
        gym = make_gym_env(self.episode(), target_quantities=(0, 1000))
        observation, _ = gym.reset(seed=0)
        self.assertTrue(gym.observation_space.contains(observation))
        rewards = []
        for action in (0, 2, 0, 1, 1):
            observation, reward, done, truncated, info = gym.step(action)
            rewards.append(reward)
            self.assertFalse(truncated)
            self.assertTrue(info["reward_valid"])
            self.assertTrue(gym.observation_space.contains(observation))
        self.assertTrue(done)
        self.assertAlmostEqual(sum(rewards), -1014.96)
        self.assertAlmostEqual(float(observation[-5]), 98985.04, places=2)  # terminal NAV, not prior state
        with self.assertRaises(RuntimeError):
            gym.step(0)
        observation, _ = gym.reset(seed=0)
        self.assertAlmostEqual(float(observation[-5]), 100000)
        gym.close()


if __name__ == "__main__":
    unittest.main()
