import unittest

from xuntian.hypotheses import evaluate_program


class HypothesisTests(unittest.TestCase):
    def setUp(self):
        self.packet = {"cutoff": "2026-11-05T10:00:00+08:00", "sources": [{"id": "a"}], "viewpoints": []}
        self.program = {"id": "method", "source_refs": ["a"], "viewpoint_ids": [], "question": "Conditions?",
                        "premises": [{"id": "p", "statement": "Known constraints"}], "mechanism": "Compare participants",
                        "observables": [], "alternatives": [], "next_observation": "Account statement",
                        "withdrawal_conditions": ["Unverified identity"], "horizon": "one case",
                        "generated_at": "2026-11-05T09:00:00+08:00"}

    def test_missing_is_unknown_and_conflicting_sources_remain_conflicting(self):
        self.assertEqual(evaluate_program(self.program, self.packet)["status"], "needs_evidence")
        observations = [{"premise_id": "p", "value": v, "source_refs": ["a"],
                         "available_at": "2026-11-05T09:30:00+08:00"} for v in (True, False)]
        self.assertEqual(evaluate_program(self.program, self.packet, observations)["premises"][0]["status"], "conflict")

    def test_later_reconstruction_is_unavailable_in_earlier_packet(self):
        self.program["generated_at"] = "2026-11-05T10:01:00+08:00"
        result = evaluate_program(self.program, self.packet)
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("program", result)

    def test_late_observation_cannot_complete_a_premise(self):
        later = [{"premise_id": "p", "value": True, "source_refs": ["a"],
                  "available_at": "2026-11-05T10:01:00+08:00"}]
        self.assertEqual(evaluate_program(self.program, self.packet, later)["status"], "needs_evidence")


if __name__ == "__main__":
    unittest.main()
