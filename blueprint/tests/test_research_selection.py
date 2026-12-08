"""Stub-only model-choice contracts and the actual menu read/revise consumer."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.research_selection_demo import synthetic_tasks
from xuntian.judgment import ResearchMenu
from xuntian.research_selection import (consume_choice, now, prepare_selection_request,
    run_selection_comparison, run_failed_choice_repairs, select_with_model, sha)


def decision(option="Q2", action="SELECT"):
    return {"action": action, "option_id": option, "distinguishes": ["explanation-a", "explanation-b"],
            "expected_difference": "分别核两项前提；可一真一假、并存或仍未知。", "rationale": "按问题覆盖、预算和可得窗口选资料。"}


class Stub:
    identity = {"transport": "local_stub_no_network"}

    def __init__(self, choice=None, *, complete=True, usage=100, callback=None):
        self.choice, self.complete, self.usage, self.callback = choice, complete, usage, callback
        self.calls = 0

    def __call__(self, request, path):
        self.calls += 1
        if self.callback:
            self.callback(request, Path(path))
        choice = self.choice
        if choice is None:
            choice = decision(None, "WAIT") if request["selection_id"].startswith(("B20-D2", "B20-D3")) else decision()
        return {"transport_complete": self.complete, "started_at": now(), "completed_at": now(),
                "response_model": "mimo-v2.6-pro", "text": choice if isinstance(choice, str) else json.dumps(choice),
                "usage": {"total_tokens": self.usage} if self.usage is not None else None,
                "fee": None, "fee_currency": None, "elapsed_seconds": 0.01, "errors": []}


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.tasks, self.vault, self.targets = synthetic_tasks()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def menu(self, i=0):
        task = self.tasks[i]
        return ResearchMenu(**task["inputs"], answers=self.vault[task["id"]])

    def select(self, menu=None, provider=None, i=0, name="model"):
        t = self.tasks[i]
        return select_with_model(menu or self.menu(i), t["id"] + ":selection", at=t["selection_at"],
                                  provider=provider or Stub(), output=self.root / name)

    def test_projection_never_exposes_vault_targets_priorities_or_test_answers(self):
        t = self.tasks[0]
        self.vault[t["id"]][0]["sources"][0]["text"] = "ANSWER_VAULT_CANARY"
        t["inputs"]["judgment"]["event"]["target"] = "HIDDEN_TARGET_CANARY"
        t["inputs"]["selector_version"]["private_rule"] = "PRIORITY_CANARY"
        req = prepare_selection_request(self.menu(), "one", at=t["selection_at"])
        for word in ["ANSWER_VAULT_CANARY", "HIDDEN_TARGET_CANARY", "PRIORITY_CANARY", '"priority"', '"expected":', '"actual_cost"']:
            self.assertNotIn(word, req["prompt"])
        changed = deepcopy(self.vault[t["id"]])
        changed[1]["observations"][0]["value"] = False
        other = ResearchMenu(**t["inputs"], answers=changed)
        self.assertEqual(req, prepare_selection_request(other, "one", at=t["selection_at"]))

    def test_prompt_declares_the_array_type_that_validator_requires(self):
        req = prepare_selection_request(self.menu(), "typed", at=self.tasks[0]["selection_at"])
        schema = json.loads(req["prompt"].split("\nschema=", 1)[1].split("\nvisible_input=", 1)[0])
        self.assertEqual(schema["properties"]["distinguishes"]["type"], "array")
        self.assertEqual(schema["properties"]["distinguishes"]["items"]["type"], "string")

    def test_original_response_choice_and_selection_exist_before_real_read(self):
        menu = self.menu()
        picked = self.select(menu)
        directory = self.root / "model"
        self.assertTrue(all((directory / n).exists() for n in ["request.json", "response.json", "frozen_choice.json", "selection.json"]))
        self.assertEqual(menu.metrics()["actual_cost"], 0)
        self.assertFalse(menu.reads)
        out = consume_choice(menu, picked["selection"], output=directory / "outcome.json")
        self.assertEqual(menu.metrics()["resolved_premises"], 2)
        self.assertEqual(out["revision"]["explanations"][1]["status"], "withdrawn")
        self.assertLessEqual(picked["frozen_choice"]["frozen_at"], out["read_at"])

    def test_wait_future_and_insufficient_keep_unknown_without_spending(self):
        for i in [1, 2]:
            menu = self.menu(i)
            picked = self.select(menu, i=i, name="wait-" + str(i))
            self.assertEqual(picked["selection"]["reason"], "model_chose_wait")
            out = consume_choice(menu, picked["selection"], output=self.root / ("wait-out-" + str(i) + ".json"))
            self.assertEqual(out["receipt"]["status"], "waiting")
            self.assertEqual(menu.metrics()["actual_cost"], 0)
            self.assertEqual(len(menu.history), 1)

    def test_selecting_future_option_uses_existing_release_gate(self):
        menu = self.menu(1)
        picked = self.select(menu, Stub(decision("Q1")), i=1)
        self.assertEqual(picked["selection"]["reason"], "await_predeclared_future_release")
        out = consume_choice(menu, picked["selection"], output=self.root / "future.json")
        self.assertEqual(out["receipt"]["reason"], "result_not_yet_available")
        self.assertEqual(out["receipt"]["observations"], [])
        self.assertEqual(menu.metrics()["actual_cost"], 0)

    def test_budget_refusal_and_actual_overrun_remain_native_contracts(self):
        self.tasks[0]["inputs"]["menu"][1]["estimated_cost"] = 3
        menu = self.menu()
        picked = self.select(menu)
        self.assertEqual(picked["selection"]["reason"], "estimated_budget_exceeded")
        out = consume_choice(menu, picked["selection"], output=self.root / "budget.json")
        self.assertFalse(out["receipt"]["charged_this_call"])
        self.tasks[0]["inputs"]["menu"][1]["estimated_cost"] = 2
        self.vault[self.tasks[0]["id"]][1]["actual_cost"] = 3
        menu = self.menu()
        picked = self.select(menu, name="overrun")
        out = consume_choice(menu, picked["selection"], output=self.root / "overrun.json")
        self.assertEqual(out["receipt"]["status"], "budget_overrun")
        self.assertEqual(out["receipt"]["observations"], [])
        self.assertIsNone(out["revision"])
        self.assertEqual(menu.metrics()["actual_cost"], 3)

    def test_unknown_id_pair_and_extra_boolean_result_are_rejected_without_read(self):
        invalid = [decision("not-in-menu"), {**decision(), "distinguishes": ["explanation-a", "invented"]},
                   {**decision(), "observations": {"criterion-a": True}}, {**decision(None, "WAIT"), "option_id": "Q1"}]
        for i, value in enumerate(invalid):
            menu = self.menu()
            out = self.select(menu, Stub(value), name="invalid-" + str(i))
            self.assertEqual(out["status"], "error")
            self.assertFalse(menu.selections)
            self.assertFalse(menu.reads)
            self.assertEqual(menu.metrics()["actual_cost"], 0)

    def test_not_generated_menu_option_cannot_be_selected_by_id(self):
        self.tasks[0]["inputs"]["menu"][2]["generated_at"] = self.tasks[1]["inputs"]["menu"][0]["expected_available_at"]
        out = self.select(provider=Stub(decision("Q3")))
        self.assertEqual(out["status"], "error")
        self.assertIn("not-yet-visible", out["frozen_choice"]["errors"][0])

    def test_free_text_boolean_is_not_a_reviewed_observation(self):
        value = {**decision("Q1"), "rationale": "criterion-a=true，这只是我猜的，不是读到的。"}
        menu = self.menu()
        picked = self.select(menu, Stub(value))
        out = consume_choice(menu, picked["selection"], output=self.root / "rationale.json")
        self.assertTrue(all(o["value"] is None for o in out["receipt"]["observations"]))
        self.assertTrue(all(b["status"] == "needs_evidence" for b in out["revision"]["explanations"]))

    def test_competing_explanations_can_both_remain_supported(self):
        menu = self.menu(3)
        picked = self.select(menu, i=3)
        out = consume_choice(menu, picked["selection"], output=self.root / "coexist.json")
        self.assertEqual([b["status"] for b in out["revision"]["explanations"]], ["conditions_supported"] * 2)
        self.assertEqual(menu.metrics()["withdrawn_branches"], 0)

    def test_replay_uses_same_raw_files_no_provider_or_cost_again(self):
        menu, provider = self.menu(), Stub()
        first = self.select(menu, provider)
        path = self.root / "model"
        raw_bytes = (path / "response.json").read_bytes()
        out = consume_choice(menu, first["selection"], output=path / "outcome.json")
        replay = self.select(menu, provider)
        again = consume_choice(menu, replay["selection"], output=path / "outcome.json")
        self.assertEqual(provider.calls, 1)
        self.assertFalse(replay["provider_invoked_this_call"])
        self.assertFalse(again["receipt"]["charged_this_call"])
        self.assertEqual(out["session"]["metrics"], again["session"]["metrics"])
        self.assertEqual(len(menu.history), 2)
        self.assertEqual((path / "response.json").read_bytes(), raw_bytes)

    def test_version_state_and_artifact_conflicts_do_not_reinvoke_provider(self):
        menu, provider = self.menu(), Stub()
        picked = self.select(menu, provider)
        changed = deepcopy(picked["frozen_choice"])
        changed["input_state_hash"] = "bad"
        fresh = self.menu()
        with self.assertRaisesRegex(ValueError, "input state changed"):
            fresh.select(self.tasks[0]["id"] + ":selection", at=changed["frozen_at"], mode="model", model_decision=changed)
        menu.menu[0]["question"] = "revised descriptor"
        with self.assertRaisesRegex(ValueError, "artifact conflict"):
            self.select(menu, provider)
        self.assertEqual(provider.calls, 1)

    def test_transport_failure_bad_json_and_wrong_model_are_preserved(self):
        for i, provider in enumerate([Stub(complete=False), Stub("not JSON")]):
            out = self.select(provider=provider, name="bad-" + str(i))
            self.assertEqual(out["status"], "error")
            self.assertTrue((self.root / ("bad-" + str(i)) / "response.json").is_file())
            self.select(provider=provider, name="bad-" + str(i))
            self.assertEqual(provider.calls, 1)

    def test_unfinished_attempt_requires_original_handle_inspection(self):
        (self.root / "model").mkdir()
        provider = Stub()
        with self.assertRaisesRegex(ValueError, "unfinished"):
            self.select(provider=provider)
        self.assertEqual(provider.calls, 0)

    def test_unavailable_selector_and_changed_inputs_fail_before_provider(self):
        provider = Stub()
        self.tasks[0]["inputs"]["selector_version"]["available_at"] = self.tasks[1]["inputs"]["menu"][0]["expected_available_at"]
        with self.assertRaisesRegex(ValueError, "not yet generated"):
            self.select(provider=provider)
        self.assertEqual(provider.calls, 0)
        menu = self.menu(3)
        menu.menu[0]["estimated_cost"] = 9
        with self.assertRaisesRegex(ValueError, "inputs changed"):
            self.select(menu, provider, i=3)

    def test_wrong_response_model_is_an_error_with_original_text_retained(self):
        class WrongModel(Stub):
            def __call__(self, request, path):
                return {**super().__call__(request, path), "response_model": "different-model"}
        out = self.select(provider=WrongModel())
        self.assertEqual(out["status"], "error")
        self.assertIn("Returned model", out["frozen_choice"]["errors"][0])
        self.assertEqual(json.loads((self.root / "model/response.json").read_text())["response_model"], "different-model")

    def prepared(self):
        req = [prepare_selection_request(self.menu(i), t["id"] + ":selection", at=t["selection_at"])
               for i, t in enumerate(self.tasks)]
        return {"tasks": self.tasks, "answer_vault": self.vault, "targets": self.targets, "requests": req,
                "estimates": [{"estimated_reserved_tokens": 1000} for _ in req], "token_budget": 12000,
                "max_calls": 6, "seed": 7, "metrics": {"scope": "synthetic development"}}

    def test_four_arm_stub_comparison_has_same_inputs_cost_separation_and_replay(self):
        provider = Stub()
        report = run_selection_comparison(self.prepared(), provider=provider, output=self.root / "trial")
        self.assertEqual(provider.calls, 4)
        self.assertEqual(report["actual_total_tokens"], 400)
        self.assertEqual(report["aggregate"]["model"]["resolved_premises"], 4)
        self.assertEqual(report["aggregate"]["model"]["research_cost"], 4)
        self.assertEqual(report["aggregate"]["random"]["research_cost"], 6)
        self.assertIsNone(report["model_fee"])
        self.assertTrue(all(t["replay"]["cost_unchanged"] for r in report["tasks"] for t in r["trials"] if t["replay"]))
        self.assertFalse(report["model_words_used_as_observations"])
        future = report["tasks"][1]["trials"][0]
        self.assertEqual(future["selection"]["menu_id"], "Q1")
        self.assertEqual(future["decision_action"], "SELECT")
        self.assertEqual(future["effective_action"], "WAIT")
        self.assertTrue(future["choice_matches_predeclared_target"])

    def test_budget_preflight_prevents_any_provider_call_and_failed_usage_stops(self):
        prepared, provider = self.prepared(), Stub()
        prepared["estimates"][0]["estimated_reserved_tokens"] = 12000
        with self.assertRaisesRegex(ValueError, "reserved-token"):
            run_selection_comparison(prepared, provider=provider, output=self.root / "over")
        self.assertEqual(provider.calls, 0)
        provider = Stub(usage=None)
        report = run_selection_comparison(self.prepared(), provider=provider, output=self.root / "unknown")
        self.assertEqual(provider.calls, 1)
        self.assertEqual(report["stop_reason"], "transport_failed_or_usage_unknown_no_retry")
        self.assertIsNone(report["actual_total_tokens"])

    def test_two_failure_repairs_preserve_original_scores_and_total_six_call_cap(self):
        prepared = self.prepared()
        bad = {**decision(), "distinguishes": "explanation-a, explanation-b"}
        original = run_selection_comparison(prepared, provider=Stub(bad), output=self.root / "original")
        path = self.root / "original/report.json"
        raw = path.read_bytes()
        identities = ["B20-D1", "B20-D4"]
        by_id = {t["id"]: (i, t) for i, t in enumerate(self.tasks)}
        repair = {"original_report_path": str(path), "original_report_sha256": sha(raw),
                  "original_prepared_sha256": sha(prepared), "task_ids": identities,
                  "requests": [prepare_selection_request(self.menu(by_id[k][0]), k + ":selection", at=by_id[k][1]["selection_at"]) for k in identities],
                  "estimates": [{"estimated_reserved_tokens": 1000}] * 2}
        provider = Stub()
        fixed = run_failed_choice_repairs(prepared, repair, provider=provider, output=self.root / "repair")
        self.assertEqual(fixed["cumulative_provider_calls"], 6)
        self.assertEqual(provider.calls, 2)
        self.assertEqual(fixed["aggregate"]["model"]["resolved_premises"], 4)
        self.assertTrue(all(r["model_status"] == "error" for r in original["tasks"]))
        self.assertEqual(path.read_bytes(), raw)


if __name__ == "__main__":
    unittest.main()
