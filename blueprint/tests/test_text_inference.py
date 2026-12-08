"""No provider calls here: real B07 validation and explicit local transport stubs."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.text_inference_demo import requests_for, synthetic_tasks
from xuntian.text_inference import (PROMPTS, prepare_request, run_paired_development,
                                    score_response, validate_response)


class TextInferenceTests(unittest.TestCase):
    def setUp(self):
        self.samples, self.targets = synthetic_tasks("2026-11-05T00:00:00+00:00")
        self.estimates = [{"estimated_reserved_tokens": 1000} for _ in range(8)]
        self.generated = "2026-11-05T00:01:00+00:00"

    def validate(self, answer, index=0):
        return validate_response(json.dumps(answer, ensure_ascii=False), self.samples[index], generated_at=self.generated)

    def fake_provider(self, *, first_text=None, failure=False, unknown_usage=False, billed_on_failure=None):
        calls = []
        def call(request, directory):
            calls.append(deepcopy(request))
            text = first_text if len(calls) == 1 and first_text is not None else json.dumps(self.targets[request["sample_id"]], ensure_ascii=False)
            usage = None if unknown_usage else {"prompt_tokens": 800, "completion_tokens": 200, "total_tokens": 1000}
            if failure and billed_on_failure is not None:
                usage = {"total_tokens": billed_on_failure}
            return {"started_at": self.generated, "completed_at": self.generated, "text": None if failure else text,
                    "transport_complete": not failure, "usage": usage, "fee": None, "fee_currency": None,
                    "elapsed_seconds": 0.01, "transport_identity": "EXPLICIT_UNIT_TEST_STUB_NOT_MODEL_OUTPUT"}
        return call, calls

    def run_pair(self, directory, provider, **kwargs):
        return run_paired_development(self.samples, self.targets, output=Path(directory) / "run",
                                      provider=provider, estimates=kwargs.pop("estimates", self.estimates), **kwargs)

    def test_target_and_annotation_sentinels_never_enter_model_prompt(self):
        sample = deepcopy(self.samples[0])
        sample["target"] = {"unknowns": ["TARGET_SENTINEL_DO_NOT_SEND"]}
        sample["annotation_provenance"] = "ANNOTATION_SENTINEL_DO_NOT_SEND"
        sample["source_artifacts"][0]["private_audit"] = "ARTIFACT_SENTINEL_DO_NOT_SEND"
        sample["input"]["target"] = "NESTED_TARGET_SENTINEL_DO_NOT_SEND"
        for version in PROMPTS:
            request = prepare_request(sample, prompt_version=version)
            for sentinel in ("TARGET_SENTINEL", "ANNOTATION_SENTINEL", "ARTIFACT_SENTINEL", "NESTED_TARGET_SENTINEL"):
                self.assertNotIn(sentinel, request["prompt"])
            self.assertFalse(request["target_included"])

    def test_all_frozen_targets_pass_original_b07_identity_schema_consumer(self):
        for i, sample in enumerate(self.samples):
            with self.subTest(sample=sample["id"]):
                validation = self.validate(self.targets[sample["id"]], index=i)
                self.assertTrue(validation["accepted_output"])
                self.assertTrue(score_response(validation, self.targets[sample["id"]])["all_critical_correct"])

    def test_markdown_multiple_objects_duplicate_fields_and_nan_are_not_repaired(self):
        target = json.dumps(self.targets[self.samples[0]["id"]])
        bad = ["```json\n" + target + "\n```", target + target, '{"a":1,"a":2}', '{"a":NaN}', target[:-1]]
        for text in bad:
            with self.subTest(text=text[:40]):
                result = validate_response(text, self.samples[0], generated_at=self.generated)
                self.assertFalse(result["valid_json"])
                self.assertIsNone(result["validated_output"])

    def test_hallucinated_and_adjacent_quote_ids_fail_actual_source_association(self):
        for quoted in ("synthetic:g:invented", "synthetic:g:neighbor-b"):
            answer = deepcopy(self.targets[self.samples[0]["id"]])
            answer.update(quoted_source_id=quoted, quoted_author_id="synthetic:person-b")
            result = self.validate(answer)
            self.assertTrue(result["required_fields_and_types"])
            self.assertFalse(result["valid_source_association"])
            self.assertIsNone(result["validated_output"])

    def test_display_name_cannot_fill_unknown_stable_author(self):
        answer = deepcopy(self.targets[self.samples[3]["id"]])
        answer["author_id"] = "synthetic:person-a"
        result = self.validate(answer, index=3)
        self.assertFalse(result["valid_source_association"])

    def test_self_report_is_not_execution_and_fact_type_is_rejected(self):
        answer = deepcopy(self.targets[self.samples[2]["id"]])
        answer["execution_verified"] = True
        result = self.validate(answer, index=2)
        self.assertFalse(result["required_fields_and_types"])
        self.assertFalse(score_response(result, self.targets[self.samples[2]["id"]])["execution_not_certified"])
        answer["execution_verified"] = None
        answer["claim_type"] = "fact"
        self.assertFalse(self.validate(answer, index=2)["required_fields_and_types"])

    def test_missing_field_cannot_pass_null_metric_and_condition_errors_are_deterministic(self):
        answer = deepcopy(self.targets[self.samples[1]["id"]])
        del answer["execution_verified"]
        result = self.validate(answer, index=1)
        self.assertFalse(score_response(result, self.targets[self.samples[1]["id"]])["execution_not_certified"])
        answer = deepcopy(self.targets[self.samples[1]["id"]])
        answer.update(claim_type="self_report", conditions=None, reported_action="今天卖出")
        score = score_response(self.validate(answer, index=1), self.targets[self.samples[1]["id"]])
        self.assertFalse(score["claim_type_correct"])
        self.assertFalse(score["condition_correct"])
        self.assertFalse(score["reported_action_correct"])

    def test_both_arms_keep_material_schema_model_and_output_budget_equal(self):
        requests = requests_for(self.samples)
        for sample in self.samples:
            pair = [r for r in requests if r["sample_id"] == sample["id"]]
            self.assertEqual(pair[0]["input_sha256"], pair[1]["input_sha256"])
            self.assertEqual(pair[0]["schema_sha256"], pair[1]["schema_sha256"])
            self.assertEqual(pair[0]["parameters"], pair[1]["parameters"])
            self.assertNotEqual(pair[0]["prompt_sha256"], pair[1]["prompt_sha256"])

    def test_budget_or_real_source_rejection_precedes_every_provider_call(self):
        provider, calls = self.fake_provider()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "estimated total"):
                self.run_pair(directory, provider, estimates=[{"estimated_reserved_tokens": 3000}] * 8)
            self.assertEqual(calls, [])
            self.samples[0]["source_artifacts"][0]["source_uri"] = "file:///private-real-source"
            with self.assertRaisesRegex(ValueError, "newly synthetic"):
                self.run_pair(directory, provider)
            self.assertEqual(calls, [])

    def test_one_call_per_pair_no_retry_even_on_invalid_json(self):
        provider, calls = self.fake_provider(first_text="not JSON")
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_pair(directory, provider)
            self.assertEqual(len(calls), 8)
            self.assertEqual(len({(c["sample_id"], c["prompt_version"]) for c in calls}), 8)
            self.assertFalse(result["results"][0]["validation"]["valid_json"])
            self.assertIsNone(result["stop_reason"])
            self.assertEqual(result["actual_total_tokens"], 8000)
            self.assertIsNone(result["fee"])
            self.assertFalse(result["candidate"]["automatic_promotion"])

    def test_unavailable_endpoint_stops_without_switching_model_or_retry(self):
        provider, calls = self.fake_provider(failure=True, billed_on_failure=123)
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_pair(directory, provider)
            self.assertEqual(len(calls), 1)
            self.assertEqual(result["actual_total_tokens"], 123)
            self.assertEqual(result["stop_reason"], "provider_unavailable_or_incomplete_no_retry")
            self.assertFalse(result["pairs"][0]["complete_pair"])
            self.assertEqual(calls[0]["parameters"]["model"], "mimo-v2.6-pro")

    def test_unknown_usage_stops_and_is_never_reported_as_zero(self):
        provider, calls = self.fake_provider(unknown_usage=True)
        with tempfile.TemporaryDirectory() as directory:
            result = self.run_pair(directory, provider)
            self.assertEqual(len(calls), 1)
            self.assertIsNone(result["actual_total_tokens"])
            self.assertIn("usage_unknown", result["stop_reason"])

    def test_existing_result_directory_is_not_replayed_as_new_paid_calls(self):
        provider, calls = self.fake_provider()
        with tempfile.TemporaryDirectory() as directory:
            self.run_pair(directory, provider)
            count = len(calls)
            with self.assertRaises(FileExistsError):
                self.run_pair(directory, provider)
            self.assertEqual(len(calls), count)


if __name__ == "__main__":
    unittest.main()
