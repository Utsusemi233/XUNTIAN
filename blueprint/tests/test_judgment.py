"""Evidence, hidden-answer selection, budgets and immutable judgment revisions."""
from copy import deepcopy
import json
import unittest

from scripts.judgment_demo import run_synthetic_menu, synthetic_inputs
from xuntian.experience import build_research_packet
from xuntian.judgment import ResearchMenu, build_judgment, judgment_at


class JudgmentTests(unittest.TestCase):
    def setUp(self):
        self.inputs = synthetic_inputs()

    def build(self, values=None, **kwargs):
        values = self.inputs if values is None else values
        return build_judgment(values["packet"], values["specification"],
                              generated_at=kwargs.pop("generated_at", "2026-11-05T10:00:00+08:00"), **kwargs)

    def choose_bridges(self, session, *, identity="selection"):
        session.select(identity, at="2026-11-05T10:00:01+08:00", mode="random", seed=7)
        return session.read(identity, at="2026-11-05T10:00:02+08:00")

    def test_actual_packet_clock_and_unknown_prior_are_preserved(self):
        self.assertEqual(self.inputs["judgment"]["prior_expectation"]["status"], "unknown")
        self.assertIsNone(self.inputs["judgment"]["prior_expectation"]["value"])
        self.assertFalse(self.inputs["judgment"]["trade_permission"])
        values = deepcopy(self.inputs)
        source = values["packet"]["sources"][0]
        source["acquired_at"] = "2026-11-05T11:00:00+08:00"
        values["packet"] = build_research_packet("2026-11-05T10:00:00+08:00", [source])
        self.assertEqual(self.build(values)["status"], "source_unavailable")
        hidden = judgment_at(self.inputs["judgment"], cutoff="2026-11-05T09:59:59+08:00")
        self.assertEqual(hidden["status"], "unavailable")
        self.assertNotIn("explanations", hidden)

    def test_later_price_or_unordered_record_cannot_become_original_expectation(self):
        values = deepcopy(self.inputs)
        values["specification"]["event"]["published_at"] = "2026-11-05T09:00:00+08:00"
        values["specification"]["prior_expectation"] = {
            "status": "known", "value": "inferred optimism", "source_refs": ["synthetic-base"],
            "generated_at": "2026-11-05T10:00:00+08:00", "recorded_at": "2026-11-05T09:30:00+08:00",
            "basis": "later_price_inference"}
        prior = self.build(values)["prior_expectation"]
        self.assertEqual(prior["status"], "unknown")
        self.assertIsNone(prior["value"])

    def test_predeclared_criteria_and_version_clocks_are_required(self):
        values = deepcopy(self.inputs)
        values["specification"]["observation_plans"][0]["generated_at"] = "2026-11-05T11:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "criteria are not yet available"):
            self.build(values)
        values = deepcopy(self.inputs)
        values["specification"]["observation_plans"][0]["tests"].pop()
        with self.assertRaisesRegex(ValueError, "own criterion"):
            self.build(values)
        values = deepcopy(self.inputs)
        values["selector_version"]["available_at"] = "2026-11-05T11:00:00+08:00"
        with self.assertRaisesRegex(ValueError, "Selector version"):
            ResearchMenu(**values).select("early", at="2026-11-05T10:00:01+08:00")

    def test_relation_attribution_conditions_lag_and_falsifiers_are_not_promoted(self):
        judgment = self.inputs["judgment"]
        relation = next(r for r in judgment["relations"] if r["id"] == "classification-edge")
        self.assertEqual(relation["claim_type"], "issuer_attribution")
        self.assertIsNone(relation["conditions"][0]["value"])
        self.assertTrue(relation["lag"])
        self.assertTrue(relation["falsifiers"])
        self.assertTrue(all(b["status"] == "needs_evidence" for b in judgment["explanations"]))
        self.assertNotIn("probability", judgment)
        self.assertNotIn("event_score", judgment)

    def test_selection_does_not_see_answer_and_keeps_question_pair_budget_rule(self):
        one = ResearchMenu(**self.inputs)
        changed = deepcopy(self.inputs)
        changed["answers"][1]["observations"][0]["value"] = False
        two = ResearchMenu(**changed)
        first = one.select("same", at="2026-11-05T10:00:01+08:00", mode="random", seed=7)
        second = two.select("same", at="2026-11-05T10:00:01+08:00", mode="random", seed=7)
        self.assertEqual(first, second)
        self.assertEqual(first["menu_id"], "bridges")
        self.assertEqual(first["distinguishes"], ["operating", "financial"])
        self.assertTrue(first["question"])
        self.assertEqual(first["budget_before"]["spent_cost"], 0)
        public = one.state(at="2026-11-05T10:00:01+08:00")
        self.assertNotIn("answers", public)
        self.assertNotIn("actual_cost", public["menu"][0])

    def test_only_selected_and_visible_source_results_are_released(self):
        values = deepcopy(self.inputs)
        # Selected reply has an extra assertion from a nonselected question.
        unrelated = deepcopy(values["answers"][0]["sources"][0])
        values["answers"][1]["sources"].append(unrelated)
        values["answers"][1]["observations"].append({
            "id": "unselected", "plan_id": "other-plan", "field": "operating_supported", "value": True,
            "generated_at": "2026-11-05T10:00:00+08:00", "available_at": "2026-11-05T10:00:00+08:00",
            "source_refs": [unrelated["id"]]})
        reply = self.choose_bridges(ResearchMenu(**values))
        self.assertEqual({s["id"] for s in reply["released_sources"]}, {"synthetic-result-bridges"})
        self.assertEqual(len(reply["observations"]), 2)
        self.assertEqual(reply["exclusions"][0]["reason"], "not_a_selected_predeclared_test")

    def test_future_window_waits_without_cost_and_old_cutoff_cannot_read_cached_future(self):
        session = ResearchMenu(**self.inputs)
        selection = session.select("future", at="2026-11-05T10:00:01+08:00", mode="rule")
        self.assertEqual(selection["operation"], "wait")
        waiting = session.read("future", at="2026-11-05T10:00:02+08:00")
        self.assertEqual(waiting["status"], "waiting")
        self.assertEqual(session.metrics()["actual_cost"], 0)
        ready = session.read("future", at="2026-11-05T11:00:01+08:00")
        self.assertEqual(ready["status"], "received")
        past = session.read("future", at="2026-11-05T10:30:00+08:00")
        self.assertEqual(past["status"], "waiting")
        self.assertEqual(past["observations"], [])
        self.assertEqual(session.metrics()["actual_cost"], 3)

    def test_budget_reservation_wait_and_actual_overrun_are_not_free(self):
        values = deepcopy(self.inputs)
        values["budget"]["max_cost"] = 1
        session = ResearchMenu(**values)
        selected = session.select("costly", at="2026-11-05T10:00:01+08:00", mode="random", seed=7)
        self.assertEqual(selected["reason"], "estimated_budget_exceeded")
        self.assertEqual(session.read("costly", at="2026-11-05T10:00:02+08:00")["observations"], [])
        self.assertEqual(session.metrics()["actual_cost"], 0)
        values = deepcopy(self.inputs)
        values["answers"][1]["actual_cost"] = 4
        session = ResearchMenu(**values)
        result = self.choose_bridges(session)
        self.assertEqual(result["status"], "budget_overrun")
        self.assertEqual(result["observations"], [])
        self.assertEqual(session.metrics()["actual_cost"], 4)
        self.assertFalse(session.export()["within_budget"])
        self.assertFalse(session.read("selection", at="2026-11-05T10:00:03+08:00")["charged_this_call"])
        self.assertEqual(session.metrics()["actual_cost"], 4)

    def test_revision_preserves_old_version_withdraws_on_declared_counterevidence(self):
        session = ResearchMenu(**self.inputs)
        original = json.dumps(session.history[0], sort_keys=True)
        self.choose_bridges(session)
        revised = session.revise("selection", revision_id="v2", generated_at="2026-11-05T10:00:03+08:00")
        self.assertEqual(json.dumps(session.history[0], sort_keys=True), original)
        self.assertEqual(revised["previous_id"], session.history[0]["id"])
        states = {b["id"]: b["status"] for b in revised["explanations"]}
        self.assertEqual(states, {"operating": "conditions_supported", "financial": "withdrawn"})
        self.assertEqual(revised["prior_expectation"]["status"], "unknown")
        self.assertFalse(revised["trade_permission"])
        replay = session.revise("selection", revision_id="v2", generated_at="2026-11-05T10:00:03+08:00")
        self.assertTrue(replay["idempotent_replay"])
        self.assertEqual(len(session.history), 2)
        self.assertEqual(session.metrics()["actual_cost"], 2)

    def test_conflicting_assertions_remain_conflict_and_unknown_stays_unknown(self):
        values = deepcopy(self.inputs)
        contradiction = deepcopy(values["answers"][1]["observations"][0])
        contradiction.update(id="conflicting-review", value=False)
        values["answers"][1]["observations"].append(contradiction)
        session = ResearchMenu(**values)
        self.choose_bridges(session)
        revised = session.revise("selection", revision_id="conflict", generated_at="2026-11-05T10:00:03+08:00")
        self.assertEqual(revised["status"], "conflicting_evidence")
        self.assertEqual(revised["explanations"][0]["premises"][0]["status"], "conflict")
        session = ResearchMenu(**self.inputs)
        session.select("background", at="2026-11-05T10:00:01+08:00", mode="fixed")
        session.read("background", at="2026-11-05T10:00:02+08:00")
        revised = session.revise("background", revision_id="unknown", generated_at="2026-11-05T10:00:03+08:00")
        self.assertTrue(all(b["status"] == "needs_evidence" for b in revised["explanations"]))

    def test_read_replay_is_not_charged_and_revision_cannot_precede_evidence(self):
        session = ResearchMenu(**self.inputs)
        self.choose_bridges(session)
        before = session.metrics()
        replay = session.read("selection", at="2026-11-05T10:00:05+08:00")
        self.assertFalse(replay["charged_this_call"])
        self.assertEqual(session.metrics(), before)
        with self.assertRaisesRegex(ValueError, "cannot precede"):
            session.revise("selection", revision_id="early", generated_at="2026-11-05T10:00:01+08:00")

    def test_source_generation_blocks_observation_even_if_response_arrived(self):
        values = deepcopy(self.inputs)
        values["answers"][1]["sources"][0]["generated_at"] = "2026-11-05T11:00:00+08:00"
        values["answers"][1]["sources"][0]["source_refs"] = ["synthetic-base"]
        session = ResearchMenu(**values)
        result = self.choose_bridges(session)
        self.assertEqual(result["observations"], [])
        self.assertEqual(result["released_sources"], [])
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(session.metrics()["actual_cost"], 2)

    def test_real_company_arithmetic_consumer_is_linked_without_probability(self):
        values = deepcopy(self.inputs)
        source = values["packet"]["sources"][0]
        period = {"year": 2026, "kind": "H1", "start": "2026-01-01", "end": "2026-06-30"}
        source["facts"] = {key: {"value": val, "unit": "CNY", "period": period, "symbol": "TEST"}
                           for key, val in (("revenue", 100), ("cost", 60))}
        values["packet"] = build_research_packet("2026-11-05T10:00:00+08:00", [source])
        case = {"id": "company", "symbol": "TEST", "base_period": period, "output_unit": "CNY", "segments": [
            {"id": "one", "revenue": {"source_ref": source["id"], "field": "revenue"},
             "cost": {"source_ref": source["id"], "field": "cost"}}], "assumptions": {
                 "generated_at": "2026-11-05T10:00:00+08:00", "years_ahead": 1,
                 "segments": {"one": {"annual_revenue_growth": 0.1, "annual_gross_margin_change_pp": 0}}}}
        values["specification"]["explanations"][0]["company_refs"] = ["company"]
        result = self.build(values, company_cases=[{"case": case}])
        output = result["company_scenarios"][0]["result"]["base"]
        self.assertEqual(output["status"], "computed")
        self.assertEqual(output["forecasts"][0]["total"]["gross_profit"], 44)
        self.assertEqual(result["explanations"][0]["company_links"][0]["status"], "computed")

    def test_fixed_random_rule_trials_report_only_task_metrics_and_actual_cost(self):
        result = run_synthetic_menu()
        trials = result["trials"]
        self.assertEqual([t["mode"] for t in trials], ["fixed", "random", "rule"])
        self.assertEqual([t["result"]["metrics"]["actual_cost"] for t in trials], [3, 2, 2])
        self.assertTrue(all(t["result"]["metrics"]["resolved_premises"] == 2 for t in trials))
        self.assertEqual(result["model_calls"], 0)
        self.assertFalse(result["blind_test"])
        with self.assertRaisesRegex(ValueError, "no model called"):
            ResearchMenu(**self.inputs).select("model", at="2026-11-05T10:00:01+08:00", mode="model")
        json.dumps(result, allow_nan=False)

    def test_existing_structural_recall_is_consumed_as_research_context(self):
        at = "2026-11-05T10:00:00+08:00"
        experience = {"id": "reviewed-example", "question": "bridge mechanism", "interpretation": "reviewed context",
                      "mechanism_tags": ["operating_bridge"], "context_tags": ["same_period"], "conditions": [],
                      "limits": ["context only"], "case_mode": "synthetic", "event_id": "synthetic-event",
                      "source_group_ids": ["synthetic-base"], "generated_at": at, "source_refs": ["synthetic-base"]}
        query = {"id": "reviewed-query", "mechanism_tags": ["operating_bridge"], "context_tags": ["same_period"],
                 "conditions": [], "limit": 2, "generated_at": at, "source_refs": ["synthetic-base"]}
        result = self.build(experiences=[experience], recall_query=query)
        self.assertEqual(result["memory"]["items"][0]["experience"]["id"], "reviewed-example")
        self.assertEqual(result["explanations"][0]["status"], "needs_evidence")
        self.assertFalse(result["trade_permission"])


if __name__ == "__main__":
    unittest.main()
