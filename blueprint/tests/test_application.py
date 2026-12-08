import unittest

from xuntian.application import state_at
from xuntian.learning import add_assessment, add_attempt, new_unit


class ApplicationBoundaryTests(unittest.TestCase):
    def test_learning_answer_and_review_wait_for_their_own_evidence(self):
        def source(identity, at, refs=()):
            return dict(id=identity, kind="text", source_uri="test://"+identity,
                        locator={}, author_id=None, author_name=None, event_at=None,
                        published_at=None, acquired_at=at, generated_at=at if refs else None,
                        source_refs=list(refs), text=identity, coverage={})
        original = source("original", "2026-11-05T09:00:00+08:00")
        later = source("later", "2026-11-05T11:00:00+08:00")
        answer = source("answer", "2026-11-05T10:00:00+08:00", ["later"])
        review = source("review", "2026-11-05T12:00:00+08:00")
        unit = new_unit("unit", "Question", ["original"], "2026-11-05T09:30:00+08:00")
        unit = add_attempt(unit, "reconstruction", "Answer depends on later source",
                           "2026-11-05T10:01:00+08:00", source_refs=["answer"],
                           independent=True, answer_exposed=False, attempt_id="a")
        unit = add_assessment(unit, "a", reviewer="reader", passed=True, critical_errors=[],
                              evidence_refs=["review"], recorded_at="2026-11-05T10:02:00+08:00",
                              explanation="Review depends on its own source")
        bundle = dict(title="Test", built_at="2026-11-05T12:00:00+08:00",
                      sources=[original, later, answer, review], learning_units=[unit])
        before = state_at(bundle, "2026-11-05T10:30:00+08:00")["learning"][0]
        self.assertEqual(before["stages"]["reconstruction"]["status"], "pending")
        self.assertNotIn("answer", before["stages"]["reconstruction"])
        ready = state_at(bundle, "2026-11-05T11:00:00+08:00")["learning"][0]
        self.assertEqual(ready["stages"]["reconstruction"]["status"], "awaiting_review")
        reviewed = state_at(bundle, "2026-11-05T12:00:00+08:00")["learning"][0]
        self.assertEqual(reviewed["stages"]["reconstruction"]["status"], "passed")

    def test_company_bridge_waits_for_extraction_and_preserves_unknown_causality(self):
        source = dict(id="bridge", kind="text", source_uri="test://report", locator={},
                      author_id=None, author_name="Issuer", event_at=None, published_at=None,
                      acquired_at="2026-11-05T08:40:00+08:00", generated_at=None,
                      source_refs=[], text="Comparable-period figures", coverage={})
        report = dict(generated_at="2026-11-05T09:30:00+08:00", source_refs=["bridge"],
                      gross_profit_change=1338162, causal_contributions=None)
        bundle = dict(title="Test", built_at=report["generated_at"], sources=[source],
                      company_evidence_report=report)
        self.assertIsNone(state_at(bundle,"2026-11-05T09:29:59+08:00")["company_evidence"])
        visible = state_at(bundle,"2026-11-05T09:30:00+08:00")["company_evidence"]
        self.assertEqual(visible["gross_profit_change"], 1338162)
        self.assertIsNone(visible["causal_contributions"])
        visible["gross_profit_change"] = 0
        self.assertEqual(report["gross_profit_change"], 1338162)
        source["acquired_at"] = "2026-11-05T10:00:00+08:00"
        self.assertIsNone(state_at(bundle,"2026-11-05T09:30:00+08:00")["company_evidence"])

    def test_propagation_recomputes_visible_facts_at_its_frozen_cutoff(self):
        cutoff, generated = "2026-11-05T10:20:00+08:00", "2026-11-05T10:21:00+08:00"
        def scope(metric):
            return dict(object="synthetic-company",period=dict(year=2026,kind="H1",start="2026-01-01",end="2026-06-30"),
                        currency="CNY",basis="consolidated",unit="CNY",metric=metric)
        source = dict(id="financials",kind="synthetic",source_uri="test://financials",locator={},
                      author_id=None,author_name="Synthetic",event_at=None,published_at=None,
                      acquired_at="2026-11-05T10:19:00+08:00",generated_at=None,source_refs=[],text="Synthetic financials",coverage={},
                      facts={"revenue":dict(scope("revenue"),value=10),"cost":dict(scope("cost"),value=3)})
        nodes = [dict(id=field,kind="fact",scope=scope(field),selector=dict(source_ref="financials",field=field)) for field in ("revenue","cost")]
        nodes.append(dict(id="gross-profit",kind="calculation",operation="sum",scope=scope("gross-profit")))
        edges = [dict(id=field+"-edge",**{"from":field,"to":"gross-profit"},direction=direction,
                      claim_type="arithmetic",unit="CNY",conditions=[],falsifiers=[],
                      lag=dict(seconds=0,basis="same reporting period"),source_refs=["financials"])
                 for field,direction in (("revenue","positive"),("cost","negative"))]
        specification=dict(id="company-bridge",version="v1",generated_at=generated,nodes=nodes,edges=edges,
                           branches=[dict(id="bridge",claim_type="arithmetic",outputs=["gross-profit"])])
        bundle=dict(title="Test",built_at=generated,sources=[source],
                    propagation_cases=[dict(title="Synthetic bridge",input_cutoff=cutoff,generated_at=generated,specification=specification)])
        self.assertEqual(state_at(bundle,cutoff)["propagations"],[])
        def gross(as_of):
            graph=state_at(bundle,as_of)["propagations"][0]["result"]
            return next(n for n in graph["nodes"] if n["id"]=="gross-profit")
        self.assertEqual(gross(generated)["value"],7,gross(generated))
        source["facts"]["cost"]["value"]=5
        self.assertEqual(gross(generated)["value"],5)
        source["facts"]["cost"]["available_at"]="2026-11-05T10:22:00+08:00"
        self.assertIsNone(gross("2026-11-05T10:30:00+08:00")["value"])
        self.assertEqual(gross("2026-11-05T10:30:00+08:00")["status"],"unknown")

    def test_model_selection_result_waits_for_response_evidence(self):
        source = dict(id="model-response", kind="model_response", source_uri="test://response",
                      locator={}, author_id=None, author_name="Model", event_at=None,
                      published_at=None, acquired_at="2026-11-05T10:20:00+08:00", generated_at=None,
                      source_refs=[], text="Preserved provider response", coverage={})
        report = dict(generated_at="2026-11-05T10:19:00+08:00", source_refs=["model-response"],
                      trials=[dict(mode="model", chosen_menu_id="one")], model_cost=None)
        bundle = dict(title="Test", built_at=report["generated_at"], sources=[source],
                      development_reports={"research_selection_model":report})
        self.assertNotIn("research_selection_model",state_at(bundle,"2026-11-05T10:19:30+08:00")["development_reports"])
        visible = state_at(bundle,"2026-11-05T10:20:00+08:00")["development_reports"]["research_selection_model"]
        self.assertIsNone(visible["model_cost"])
        visible["trials"][0]["chosen_menu_id"] = "changed"
        self.assertEqual(report["trials"][0]["chosen_menu_id"],"one")
        report["generated_at"] = "2026-11-05T10:21:00+08:00"
        self.assertNotIn("research_selection_model",state_at(bundle,"2026-11-05T10:20:00+08:00")["development_reports"])

    def test_opening_readiness_waits_for_report_and_all_evidence(self):
        source = dict(id="quote", kind="market_quote", source_uri="test://quote", locator={},
                      author_id=None, author_name="Provider", event_at="2026-11-05T08:30:00+08:00",
                      published_at=None, acquired_at="2026-11-05T09:20:00+08:00", generated_at=None,
                      source_refs=[], text="Pre-auction zero price", coverage={})
        report = dict(generated_at="2026-11-05T09:19:00+08:00", source_refs=["quote"],
                      rows=[dict(status="WAITING_EVIDENCE", executions=0)])
        bundle = dict(title="Test", built_at=report["generated_at"], sources=[source],
                      opening_execution_report=report, opening_route_report=report)
        self.assertIsNone(state_at(bundle,"2026-11-05T09:18:00+08:00")["opening_execution"])
        self.assertIsNone(state_at(bundle,"2026-11-05T09:19:30+08:00")["opening_execution"])
        self.assertIsNone(state_at(bundle,"2026-11-05T09:19:30+08:00")["opening_route"])
        visible = state_at(bundle,"2026-11-05T09:20:00+08:00")["opening_execution"]
        self.assertEqual(visible["rows"][0]["executions"], 0)
        self.assertEqual(state_at(bundle,"2026-11-05T09:20:00+08:00")["opening_route"]["rows"][0]["executions"], 0)
        visible["rows"][0]["status"] = "changed"
        self.assertEqual(report["rows"][0]["status"], "WAITING_EVIDENCE")
        report["generated_at"] = "2026-11-05T09:21:00+08:00"
        self.assertIsNone(state_at(bundle,"2026-11-05T09:20:00+08:00")["opening_execution"])
        self.assertIsNone(state_at(bundle,"2026-11-05T09:20:00+08:00")["opening_route"])

    def test_ui_and_export_hide_new_learning_and_experiment_from_old_cutoff(self):
        source = dict(id="s", kind="text", source_uri="test://original", locator={}, author_id="a",
                      author_name="Actor", event_at="2026-11-04T09:00:00+08:00", published_at=None,
                      acquired_at="2026-11-04T17:00:00+08:00", generated_at=None,
                      source_refs=[], text="Synthetic source", coverage={})
        unit = new_unit("unit", "What changed?", ["s"], "2026-11-04T18:00:00+08:00")
        bundle = dict(title="Test", built_at="2026-11-04T18:00:00+08:00", sources=[source],
                      learning_units=[unit], experiment={"generated_at":"2026-11-04T18:00:00+08:00","rows":[]})
        before = state_at(bundle, "2026-11-04T16:00:00+08:00")
        self.assertEqual(before["packet"]["sources"], [])
        self.assertEqual(before["learning"], [])
        self.assertIsNone(before["experiment"])
        after = state_at(bundle, "2026-11-04T18:00:00+08:00")
        self.assertEqual(len(after["packet"]["sources"]), 1)
        self.assertEqual(len(after["learning"]), 1)

    def test_event_and_membership_wait_for_their_annotations(self):
        source = dict(id="s", kind="text", source_uri="test://original", locator={}, author_id="a",
                      author_name="Issuer", event_at="2026-11-04T09:00:00+08:00", published_at=None,
                      acquired_at="2026-11-04T17:00:00+08:00", generated_at=None,
                      source_refs=[], text="Synthetic event", coverage={})
        bundle = dict(title="Test", built_at="2026-11-04T18:00:00+08:00", sources=[source],
                      events=[dict(id="event",source_refs=["s"],generated_at="2026-11-04T18:00:00+08:00")],
                      membership=dict(source_refs=["s"],normalized_at="2026-11-04T18:00:00+08:00"))
        before=state_at(bundle,"2026-11-04T17:30:00+08:00")
        self.assertEqual(before["events"],[])
        self.assertIsNone(before["membership"])
        after=state_at(bundle,"2026-11-04T18:00:00+08:00")
        self.assertEqual(after["events"][0]["id"],"event")
        self.assertIsNotNone(after["membership"])

    def test_later_outcome_requires_evidence_and_does_not_fill_scores(self):
        source = dict(id="later", kind="text", source_uri="test://later", locator={}, author_id=None,
                      author_name="Provider", event_at=None, published_at=None,
                      acquired_at="2026-11-05T08:00:00+08:00", generated_at=None,
                      source_refs=[], text="Wrong date response", coverage={})
        outcome = dict(id="o", source_refs=["later"], generated_at="2026-11-05T08:05:00+08:00",
                       evidence_available_at="2026-11-05T08:10:00+08:00", status="pending",
                       observation={"excess_return":None}, scores={"brier_score":None})
        judgment = dict(id="j", source_refs=["later"], generated_at="2026-11-05T08:05:00+08:00",
                        recorded_at="2026-10-30T10:00:00+08:00", probabilities={"neutral":1.0})
        bundle = dict(title="Test", built_at=outcome["generated_at"], sources=[source],
                      outcomes=[outcome], legacy_judgments=[judgment])
        old = state_at(bundle,"2026-11-04T20:00:00+08:00")
        self.assertEqual(old["outcomes"],[])
        self.assertEqual(old["legacy_judgments"],[])
        self.assertEqual(state_at(bundle,"2026-11-05T08:09:59+08:00")["outcomes"],[])
        after = state_at(bundle,"2026-11-05T08:10:00+08:00")
        self.assertEqual(after["outcomes"][0]["status"],"pending")
        self.assertIsNone(after["outcomes"][0]["scores"]["brier_score"])
        self.assertEqual(after["legacy_judgments"][0]["recorded_at"],judgment["recorded_at"])
        after["legacy_judgments"][0]["probabilities"]["neutral"] = 0
        self.assertEqual(judgment["probabilities"]["neutral"],1.0)


if __name__ == "__main__":
    unittest.main()
