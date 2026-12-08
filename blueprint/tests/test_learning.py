import unittest

from xuntian.learning import add_assessment, add_attempt, learning_status, new_unit


class LearningEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.unit = new_unit("sample", "What changes?", ["source"], "2026-11-05T10:00:00+08:00",
                             "2026-11-06T10:00:00+08:00")

    def test_reading_a_model_answer_is_practice_not_mastery(self):
        unit = add_attempt(self.unit, "reconstruction", "A condition, not an executed action.",
                           "2026-11-05T10:05:00+08:00", source_refs=["source"], attempt_id="answer")
        unit = add_assessment(unit, "answer", reviewer="reviewer", passed=True, critical_errors=[],
                              evidence_refs=["source"], explanation="Correct on reviewed source",
                              recorded_at="2026-11-05T10:06:00+08:00")
        self.assertEqual(learning_status(unit, "2026-11-05T10:10:00+08:00")["stages"]["reconstruction"]["status"], "practice")

    def transfer_with_plan(self):
        return add_attempt(self.unit, "transfer", "Wait for a distinguishing observation",
            "2026-11-05T10:05:00+08:00", source_refs=["answer"], attempt_id="transfer",
            independent=True, answer_exposed=False,
            context=dict(event_id="new", withdrawal_conditions=["changed condition"],
                outcome_known=False, input_cutoff="2026-11-05T10:00:00+08:00",
                feedback_plan=dict(window_start_recorded_at="2026-11-05T10:05:00+08:00",
                    window_end="2026-11-05T15:00:00+08:00",
                    first_check_not_before="2026-11-05T15:30:00+08:00")))

    def test_review_clock_makes_task_due_without_passing_the_transfer(self):
        unit = self.transfer_with_plan()
        early = learning_status(unit, "2026-11-05T10:04:59+08:00")
        self.assertEqual([x["kind"] for x in early["scheduled_reviews"]], ["delayed_review"])
        waiting = learning_status(unit, "2026-11-05T15:29:59+08:00")
        self.assertEqual(waiting["scheduled_reviews"][0]["status"], "waiting")
        due = learning_status(unit, "2026-11-05T15:30:00+08:00")
        self.assertEqual(due["scheduled_reviews"][0]["status"], "due")
        self.assertEqual(due["stages"]["transfer"]["status"], "awaiting_feedback")
        unit = add_assessment(unit, "transfer", reviewer="reader", passed=False,
            critical_errors=[], evidence_refs=["later"], explanation="Condition changed",
            recorded_at="2026-11-05T15:35:00+08:00", outcome_available_at="2026-11-05T15:31:00+08:00")
        reviewed = learning_status(unit, "2026-11-05T15:35:00+08:00")
        self.assertEqual([x["kind"] for x in reviewed["scheduled_reviews"]], ["delayed_review"])
        self.assertEqual(reviewed["stages"]["transfer"]["status"], "needs_correction")

    def test_unavailable_attempt_does_not_publish_its_schedule(self):
        unit = self.transfer_with_plan()
        hidden = learning_status(unit, "2026-11-05T16:00:00+08:00", available_source_ids={"source"})
        self.assertEqual(hidden["stages"]["transfer"]["status"], "pending")
        self.assertEqual([x["kind"] for x in hidden["scheduled_reviews"]], ["delayed_review"])
        self.assertEqual(hidden["excluded_attempts"][0]["reason"], "evidence_not_available")

    def test_feedback_window_cannot_backdate_prediction_or_check_before_end(self):
        template = self.transfer_with_plan()["attempts"][0]
        for field, value in (("window_start_recorded_at", "2026-11-05T10:00:00+08:00"),
                             ("first_check_not_before", "2026-11-05T14:00:00+08:00")):
            with self.subTest(field=field):
                context = template["context"].copy()
                context["feedback_plan"] = dict(context["feedback_plan"], **{field: value})
                with self.assertRaisesRegex(ValueError, "feedback window"):
                    add_attempt(self.unit, "transfer", template["answer"], template["recorded_at"],
                                source_refs=["answer"], context=context)

    def test_delayed_review_due_is_not_an_automatic_attempt_or_pass(self):
        before = learning_status(self.unit, "2026-11-06T09:59:59+08:00")
        after = learning_status(self.unit, "2026-11-06T10:00:00+08:00")
        self.assertEqual(before["scheduled_reviews"][0]["status"], "waiting")
        self.assertEqual(after["scheduled_reviews"][0]["status"], "due")
        self.assertEqual(after["stages"]["delayed_review"]["status"], "pending")
        self.assertEqual(self.unit["attempts"], [])

    def test_checked_window_without_a_scorable_observation_closes_without_grading(self):
        unit = self.transfer_with_plan()
        review = dict(reviewer="reader", passed=None, critical_errors=[], evidence_refs=["window"],
                      explanation="The fixed observation did not identify the required condition.")
        with self.assertRaisesRegex(ValueError, "before its first check"):
            add_assessment(unit, "transfer", recorded_at="2026-11-05T14:10:00+08:00", **review)
        unit = add_assessment(unit, "transfer", recorded_at="2026-11-05T15:34:00+08:00", **review)
        early = learning_status(unit, "2026-11-05T15:33:00+08:00")
        self.assertEqual(early["stages"]["transfer"]["status"], "awaiting_feedback")
        state = learning_status(unit, "2026-11-05T15:35:00+08:00")
        self.assertEqual(state["stages"]["transfer"]["status"], "inconclusive")
        self.assertEqual(state["stages"]["transfer"]["review_refs"], ["window"])
        self.assertEqual([r["kind"] for r in state["scheduled_reviews"]], ["delayed_review"])

    def test_future_feedback_not_visible_in_prior_state(self):
        unit = add_attempt(self.unit, "transfer", "Different constraints can produce different actions.",
                           "2026-11-05T10:05:00+08:00", source_refs=["source"], attempt_id="transfer",
                           context={"event_id": "new_event", "withdrawal_conditions": ["same constraints"],
                                    "outcome_known": False, "input_cutoff": "2026-11-05T10:00:00+08:00"})
        unit = add_assessment(unit, "transfer", reviewer="reviewer", passed=True, critical_errors=[],
                              evidence_refs=["later_source"], explanation="Compared frozen prediction",
                              recorded_at="2026-11-06T11:00:00+08:00",
                              outcome_available_at="2026-11-06T10:00:00+08:00")
        self.assertEqual(learning_status(unit, "2026-11-05T11:00:00+08:00")["stages"]["transfer"]["status"], "awaiting_feedback")
        self.assertEqual(learning_status(unit, "2026-11-06T12:00:00+08:00")["stages"]["transfer"]["status"], "passed")

    def test_failed_correction_and_original_answer_are_retained(self):
        unit = add_attempt(self.unit, "reconstruction", "Claimed execution", "2026-11-05T10:05:00+08:00",
                           source_refs=["source"], independent=True, answer_exposed=False, attempt_id="a1")
        unit = add_assessment(unit, "a1", reviewer="reviewer", passed=False,
                              critical_errors=["self_report_as_trade"], evidence_refs=["source"],
                              explanation="No trade receipt", recorded_at="2026-11-05T10:06:00+08:00")
        self.assertEqual(len(unit["attempts"]), 1)
        self.assertEqual(learning_status(unit, "2026-11-05T10:07:00+08:00")["stages"]["reconstruction"]["status"], "needs_correction")
        with self.assertRaises(ValueError):
            add_attempt(unit, "reconstruction", "replace", "2026-11-05T10:07:00+08:00",
                        source_refs=["source"], attempt_id="a1")

    def test_delayed_recall_cannot_pass_early(self):
        unit = add_attempt(self.unit, "delayed_review", "Recalled condition", "2026-11-05T10:05:00+08:00",
                           source_refs=["source"], independent=True, answer_exposed=False, attempt_id="recall")
        unit = add_assessment(unit, "recall", reviewer="reviewer", passed=True, critical_errors=[],
                              evidence_refs=["source"], explanation="Content correct",
                              recorded_at="2026-11-05T10:06:00+08:00")
        self.assertEqual(learning_status(unit, "2026-11-05T11:00:00+08:00")["stages"]["delayed_review"]["status"], "practice")

    def test_new_learner_cannot_inherit_another_learners_pass(self):
        unit = new_unit("bound", "Same material, different learner", ["source"],
                        "2026-11-05T10:00:00+08:00", learner={"id":"learner-A","label":"A"})
        with self.assertRaisesRegex(ValueError, "named learner"):
            add_attempt(unit,"reconstruction","B's answer","2026-11-05T10:05:00+08:00",
                        source_refs=["source"], independent=True, answer_exposed=False,
                        context={"learner_id":"learner-B"})
        a = add_attempt(self.unit,"reconstruction","B's answer","2026-11-05T10:05:00+08:00",
                        source_refs=["source"], independent=True, answer_exposed=False,
                        context={"learner_id":"learner-B"},attempt_id="other-answer")
        a = add_assessment(a,"other-answer",reviewer="reader",passed=True,critical_errors=[],
                           evidence_refs=["source"],recorded_at="2026-11-05T10:06:00+08:00",explanation="B passed")
        # Saved JSON can come from older producers; the actual read consumer
        # must also keep that answer from satisfying A's reconstruction.
        unit.update(attempts=a["attempts"],assessments=a["assessments"])
        result=learning_status(unit,"2026-11-05T10:07:00+08:00")
        self.assertEqual(result["stages"]["reconstruction"]["status"],"pending")
        self.assertEqual(result["excluded_attempts"][0]["attempt_id"],"other-answer")
        own=add_attempt(unit,"reconstruction","A's first answer","2026-11-05T10:08:00+08:00",
                        source_refs=["source"],independent=True,answer_exposed=False,
                        context={"learner_id":"learner-A"},attempt_id="own-answer")
        own=add_assessment(own,"own-answer",reviewer="reader",passed=True,critical_errors=[],
                           evidence_refs=["source"],recorded_at="2026-11-05T10:09:00+08:00",explanation="A passed")
        self.assertEqual(learning_status(own,"2026-11-05T10:10:00+08:00")["stages"]["reconstruction"]["status"],"passed")
        self.assertEqual(learning_status(own,"2026-11-05T10:07:00+08:00")["stages"]["reconstruction"]["status"],"pending")


if __name__ == "__main__":
    unittest.main()
