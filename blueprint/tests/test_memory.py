import unittest
from copy import deepcopy

from xuntian.application import state_at
from xuntian.experience import build_research_packet
from xuntian.memory import recall_experiences


class MemoryConsumerTests(unittest.TestCase):
    def setUp(self):
        self.at = "2026-11-04T18:00:00+08:00"
        self.source = dict(id="s", kind="text", source_uri="test://source", locator={}, author_id="a",
            author_name="Actor", event_at=self.at, published_at=None, acquired_at=self.at,
            generated_at=None, source_refs=[], text="Synthetic evidence", coverage={})
        self.packet = build_research_packet(self.at, [self.source])
        self.case = dict(id="e", question="What permits exit?", interpretation="Conditions differ",
            mechanism_tags=["exit_constraint"], context_tags=["rebound"], source_refs=["s"], generated_at=self.at,
            conditions=[dict(id="sellable", statement="Inventory is sellable", value=True)], limits=["Synthetic"],
            case_mode="synthetic", event_id="event-a", source_group_ids=["original-a"])
        self.query = dict(id="q", source_refs=["s"], generated_at=self.at, mechanism_tags=["exit_constraint"],
            context_tags=["rebound"], conditions=self.case["conditions"], limit=2)

    def test_counterexample_is_retained_with_matching_cases(self):
        other = {**deepcopy(self.case), "id": "b"}
        counter = {**deepcopy(self.case), "id": "z"}
        counter["conditions"][0]["value"] = False
        result = recall_experiences(self.packet, [self.case, other, counter], self.query)
        self.assertEqual([r["relation"] for r in result["items"]], ["analogy", "counterexample"])
        self.assertEqual(result["items"][1]["different_conditions"], ["sellable"])

    def test_unknown_condition_never_counts_as_agreement(self):
        self.case["conditions"][0]["value"] = None
        result = recall_experiences(self.packet, [self.case], self.query)
        self.assertEqual(result["items"][0]["matching_conditions"], [])
        self.assertEqual(result["items"][0]["unknown_conditions"], ["sellable"])

    def test_required_condition_cannot_be_replaced_by_a_matching_tag(self):
        self.case["conditions"] = []
        baseline = recall_experiences(self.packet, [self.case], self.query)
        self.assertEqual(baseline["items"][0]["relation"], "analogy")
        query = dict(self.query, retrieval_protocol={"version":"required-conditions-v2",
                                                     "required_condition_ids":["sellable"]})
        candidate = recall_experiences(self.packet, [self.case], query)
        self.assertEqual(candidate["items"][0]["relation"], "related_unverified")
        self.assertEqual(candidate["items"][0]["unknown_conditions"], ["sellable"])

    def test_later_feedback_does_not_rewrite_earlier_recall(self):
        feedback = dict(id="f", experience_id="e", source_refs=["s"], generated_at=self.at,
            evidence_available_at="2026-11-05T18:00:00+08:00", error_kind="identity",
            lesson="Follow original reply id", version_refs={"annotation": "v1"})
        result = recall_experiences(self.packet, [self.case], self.query, [feedback])
        self.assertEqual(result["feedback"], [])
        self.packet["cutoff"] = "2026-11-05T18:00:00+08:00"
        result = recall_experiences(self.packet, [self.case], self.query, [feedback])
        self.assertEqual(result["feedback"][0]["target_layer"], "extraction")
        self.assertFalse(result["feedback"][0]["automatic_promotion"])
        self.assertEqual(self.case["interpretation"], "Conditions differ")

    def test_application_cannot_retrieve_case_or_query_before_annotation(self):
        bundle = dict(title="Test", built_at=self.at, sources=[self.source], experiences=[self.case], memory_query=self.query)
        before = state_at(bundle, "2026-11-04T17:59:59+08:00")
        self.assertEqual(before["memory"]["items"], [])
        after = state_at(bundle, self.at)
        self.assertEqual(after["memory"]["items"][0]["experience"]["id"], "e")


if __name__ == "__main__":
    unittest.main()
