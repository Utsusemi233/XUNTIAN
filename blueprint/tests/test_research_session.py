"""A saved live research journal must not expose later answers or costs."""
from copy import deepcopy
import json
import unittest

from scripts.judgment_demo import synthetic_inputs
from xuntian.application import state_at
from xuntian.judgment import ResearchMenu, research_session_at


class ResearchSessionTests(unittest.TestCase):
    def setUp(self):
        session = ResearchMenu(**synthetic_inputs())
        session.select("s", at="2026-11-05T10:00:01+08:00", mode="random", seed=7)
        session.read("s", at="2026-11-05T10:00:02+08:00")
        session.revise("s", revision_id="reviewed", generated_at="2026-11-05T10:00:03+08:00")
        self.report = {"id":"session", "scope":"synthetic", **session.export()}
        self.bundle = dict(title="Test", built_at="2026-11-05T10:00:03+08:00",
                           research_sessions=[self.report])

    def test_actual_application_switches_versions_only_after_evidence_and_revision(self):
        before = state_at(self.bundle,"2026-11-05T10:00:00+08:00")
        self.assertEqual(before["research_sessions"],[])
        selected = state_at(self.bundle,"2026-11-05T10:00:01+08:00")
        view = selected["research_sessions"][0]
        self.assertEqual(view["actual_cost"],0)
        self.assertEqual(view["reads"],[])
        self.assertEqual(len(view["judgment_versions"]),1)
        self.assertNotIn("synthetic-result-bridges",json.dumps(view))
        received = state_at(self.bundle,"2026-11-05T10:00:02+08:00")
        self.assertEqual(received["research_sessions"][0]["actual_cost"],2)
        self.assertEqual(received["judgments"][0]["status"],"needs_evidence")
        revised = state_at(self.bundle,"2026-11-05T10:00:03+08:00")
        self.assertEqual(len(revised["research_sessions"][0]["judgment_versions"]),2)
        self.assertEqual([b["status"] for b in revised["judgments"][0]["explanations"]],
                         ["conditions_supported","withdrawn"])
        revised["judgments"][0]["explanations"][0]["status"]="changed"
        self.assertEqual(self.report["judgment_versions"][-1]["explanations"][0]["status"],"conditions_supported")

    def test_duplicate_receipt_is_not_double_cost_and_late_generation_is_hidden(self):
        report=deepcopy(self.report)
        report["reads"].append(deepcopy(report["reads"][0]))
        report["judgment_versions"][-1]["generated_at"]="2026-11-05T10:01:00+08:00"
        view=research_session_at(report,cutoff="2026-11-05T10:00:03+08:00")
        self.assertEqual(view["actual_cost"],2)
        self.assertEqual(view["actual_seconds"],5)
        self.assertEqual(len(view["judgment_versions"]),1)


if __name__ == "__main__":
    unittest.main()
