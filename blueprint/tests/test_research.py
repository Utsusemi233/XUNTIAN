import unittest

from xuntian.market import build_snapshot
from xuntian.research import run_research


class ResearchJoinTests(unittest.TestCase):
    def source(self, acquired_at):
        return dict(id="event-original", kind="text", source_uri="test://source", locator={},
                    author_id="author", author_name="Author", event_at="2026-11-04T09:00:00+08:00",
                    published_at=None, acquired_at=acquired_at, generated_at=None, text="Synthetic event",
                    source_refs=[], coverage={"text": "synthetic"})

    def setUp(self):
        self.snapshot = build_snapshot([dict(symbol="A", session="2026-11-04", open=10, close=11,
            observed=True, tradable=True, price_basis="adjusted_research", available_at="2026-11-04T15:01:00+08:00")],
            ["2026-11-04", "2026-11-05"], session="2026-11-04", cutoff="2026-11-04T16:00:00+08:00", universe=["A"])
        self.event = dict(id="annotation", symbol="A", score=1, source_refs=["event-original"],
                          available_at="2026-11-04T09:00:00+08:00", generated_at="2026-11-04T15:30:00+08:00",
                          rule_version="synthetic-event-rule-v1")

    def test_event_cannot_forge_earlier_availability_than_its_source(self):
        result = run_research({"sources": [self.source("2026-11-04T17:00:00+08:00")]}, self.snapshot,
                              [self.event], generated_at="2026-11-04T16:01:00+08:00")
        self.assertEqual(result["event_exclusions"][0]["reason"], "event_evidence_not_visible")
        self.assertEqual(result["signals"]["branches"]["event_only"]["rows"][0]["status"], "unknown_event")

    def test_current_source_and_annotation_reach_all_branches_with_one_snapshot(self):
        result = run_research({"sources": [self.source("2026-11-04T15:15:00+08:00")]}, self.snapshot,
                              [self.event], generated_at="2026-11-04T16:01:00+08:00")
        branches = result["signals"]["branches"]
        self.assertEqual(branches["event_only"]["rows"][0]["score"], 1)
        self.assertEqual(len({b["snapshot_id"] for b in branches.values()}), 1)
        self.assertEqual(branches["event_only"]["rows"][0]["events"][0]["available_at"], self.event["generated_at"])


if __name__ == "__main__":
    unittest.main()
