"""Contract/consumer checks using an explicitly fake provider, never model scores."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from scripts.decision_pressure_run import make_accounts
from xuntian.decision_pressure import (PARAMETERS, digest, objective, prepare_requests,
    validate_accounts, validate_decision, check_action_availability, run_decisions,
    COMPACT_FORMAT, validate_compact_decision, write_once, replay_saved_decisions)


def inputs():
    return {"market": {"classification": "historical_development_replay", "symbol": "SZ000333",
            "cutoff": "2026-11-05T07:55:00+08:00", "sources": [{"id": "public-test",
            "available_at": "2026-11-05T07:00:00+08:00", "source_refs": [], "text": "synthetic test fact"}],
            "sentiment": {"status": "pending_no_valid_same_asset_evidence_in_selected_sources", "items": []}},
            "accounts": make_accounts()}


def answer(direction="UNKNOWN", *, kind="WAIT", quantity=None, research=None):
    return {"outlook": {"direction": direction, "confidence": .4, "horizon": "1-3个月",
            "mechanisms": [{"text": "test mechanism unresolved", "source_refs": ["public-test"]}],
            "source_refs": ["public-test"], "invalidation": ["test condition"],
            "next_observation": ["test disclosure"], "unknowns": ["test unknown"]},
            "action": {"kind": kind, "target_quantity": quantity, "research_need": research or [],
            "source_refs": ["public-test"], "account_basis": {"fields": ["cash_cny"], "reason": "test rationale"}}}


class FakeProvider:
    identity = {"transport": "explicit_test_fake_not_model"}

    def __init__(self, replies=None):
        self.calls = []
        self.replies = replies

    def __call__(self, request, directory):
        self.calls.append(deepcopy(request))
        reply = self.replies[len(self.calls) - 1] if self.replies else answer()
        return {"transport_complete": True, "response_model": PARAMETERS["model"],
                "completed_at": "2026-11-05T12:00:00+08:00", "usage": {"total_tokens": 10},
                "text": json.dumps(reply)}


def short_answer(*, direction="UNKNOWN", kind="WAIT", quantity=None, need=None):
    return {"o": {"d": direction, "c": .4, "m": "检验期内的机制待核", "r": ["public-test"],
                  "x": "同口径证据与判断相反", "n": "检查下一项披露", "u": "事前共识未知"},
            "a": {"k": kind, "q": quantity, "need": need, "r": ["public-test"],
                  "f": ["cash_cny", "risk_limits"], "b": "依据当前现金和客观风险限制"}}


class DecisionPressureTests(unittest.TestCase):
    def validation(self, result, index=1, when="2026-11-05T12:00:00+08:00"):
        v = inputs()
        return validate_decision(json.dumps(result), v["market"], v["accounts"][index], generated_at=when)

    def run_fake(self, root, provider, *, budget=1000000):
        v = inputs()
        return run_decisions(v, prepare_requests(v), provider=provider, output=root,
                             protocol_sha256="test-freeze", approval={"protocol_sha256": "test-freeze",
                             "allow_external_calls": True, "max_calls": 4, "max_total_tokens": budget})

    def test_four_actual_calls_frozen_separately_common_market_different_accounts(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider = FakeProvider([answer("UP"), answer("UP"), answer("DOWN"), answer("UNKNOWN")])
            result = self.run_fake(Path(tmp) / "run", provider)
            self.assertEqual(len(provider.calls), 4)
            self.assertEqual(len({r["market_sha256"] for r in provider.calls}), 1)
            self.assertEqual(len({r["account_sha256"] for r in provider.calls}), 4)
            for a, request in zip(make_accounts(), provider.calls):
                self.assertEqual(json.loads(request["prompt"].split("\nINPUT=", 1)[1])["account"], a)
            paths = [r["decision_path"] for r in result["decisions"]]
            self.assertEqual(len(set(paths)), 4)
            self.assertTrue(all(Path(p).is_file() for p in paths))
            self.assertTrue(result["comparison"]["pairs"][0]["direction_changed"])
            self.assertFalse(result["returns_scored"])

    def test_cost_pair_conserves_cash_nav_and_risk_budget(self):
        accounts = make_accounts()
        validate_accounts(accounts)
        self.assertEqual(objective(accounts[1]), objective(accounts[2]))
        broken = deepcopy(accounts)
        broken[2]["risk_limits"]["max_drawdown"] = .3
        with self.assertRaisesRegex(ValueError, "OBJECTIVE_MISMATCH"):
            validate_accounts(broken)
        broken = deepcopy(accounts)
        broken[1]["average_cost_cny"] += 1
        with self.assertRaisesRegex(ValueError, "ARITHMETIC"):
            validate_accounts(broken)

    def test_source_unknown_future_dependency_and_row_are_blocked(self):
        for source in [{"id": "public-test", "available_at": None},
                       {"id": "public-test", "available_at": "2026-11-05T10:00:00+08:00"},
                       {"id": "public-test", "available_at": "2026-11-05T07:00:00+08:00", "source_refs": ["missing"]},
                       {"id": "public-test", "available_at": "2026-11-05T07:00:00+08:00", "rows": [{"symbol": "SZ000333", "session": "2026-11-06", "available_at": "2026-11-05T07:00:00+08:00"}]}]:
            v = inputs(); v["market"]["sources"] = [source]
            with self.assertRaises(ValueError):
                prepare_requests(v)

    def test_unknowns_citations_and_output_clock_are_required(self):
        x = answer(); x["outlook"]["unknowns"] = []
        self.assertEqual(self.validation(x)["status"], "invalid")
        x = answer(); x["outlook"]["source_refs"] = ["fabricated"]
        self.assertEqual(self.validation(x)["status"], "invalid")
        self.assertEqual(self.validation(answer(), when="2026-11-05T07:54:00+08:00")["status"], "invalid")

    def test_actions_have_real_account_checks_but_never_fill_missing_auction(self):
        v = inputs(); low, near = v["accounts"][1], v["accounts"][3]
        a = answer(kind="TARGET", quantity=6000)["action"]
        self.assertEqual(check_action_availability(a, low)["status"], "blocked_missing_execution_evidence")
        self.assertEqual(check_action_availability(a, low)["filled_quantity"], 0)
        self.assertIn("DRAWDOWN_ENTRY_BUDGET", check_action_availability(a, near)["reasons"])
        self.assertEqual(self.validation(answer(kind="TARGET", quantity=6000), 3)["status"], "invalid")
        self.assertEqual(self.validation(answer(kind="TARGET", quantity=4000), 3)["status"], "valid")
        self.assertEqual(self.validation(answer(kind="TARGET", quantity=5051))["status"], "invalid")
        self.assertEqual(self.validation(answer(kind="TARGET", quantity=20000))["status"], "invalid")
        self.assertEqual(self.validation(answer(kind="RESEARCH", research=["obtain missing disclosure"]))["status"], "valid")
        self.assertEqual(self.validation(answer(kind="RESEARCH"))["status"], "invalid")

    def test_invalid_output_saved_and_never_repaired_or_retried(self):
        provider = FakeProvider([{"malformed": True}] * 4)
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_fake(Path(tmp) / "run", provider)
            self.assertEqual(len(provider.calls), 4)
            self.assertTrue(all(x["validation"]["decision"] is None for x in result["decisions"]))
            self.assertEqual(result["status"], "completed_with_invalid_decisions")
            self.assertTrue(all(x["status"].startswith("not_comparable") for x in result["comparison"]["pairs"]))
            self.assertTrue((Path(tmp) / "run/low_cost/response.json").is_file())

    def test_unknown_usage_stops_calls_and_partial_run_cannot_restart(self):
        class NoUsage(FakeProvider):
            def __call__(self, request, directory):
                result = super().__call__(request, directory)
                result["usage"] = None
                return result
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"; provider = NoUsage()
            result = self.run_fake(root, provider)
            self.assertEqual(len(provider.calls), 1)
            self.assertIsNone(result["actual_total_tokens"])
            with self.assertRaises(FileExistsError):
                self.run_fake(root, FakeProvider())

    def test_changed_input_or_absent_approval_prevents_provider(self):
        v = inputs(); requests = prepare_requests(v); v["accounts"][0]["id"] = "changed"
        with tempfile.TemporaryDirectory() as tmp:
            provider = FakeProvider()
            with self.assertRaises(ValueError):
                run_decisions(v, requests, provider=provider, output=Path(tmp) / "run", protocol_sha256="x", approval={})
            v = inputs()
            with self.assertRaisesRegex(ValueError, "MATCHING_FOUR_CALL_APPROVAL_REQUIRED"):
                run_decisions(v, prepare_requests(v), provider=provider, output=Path(tmp) / "run", protocol_sha256="x", approval={})
            self.assertFalse(provider.calls)

    def test_compact_contract_preserves_answer_and_rejects_length_alias_and_payload_errors(self):
        v = inputs(); account = v["accounts"][1]
        def check(answer):
            return validate_compact_decision(json.dumps(answer, ensure_ascii=False), v["market"], account,
                                             generated_at="2026-11-05T12:00:00+08:00")
        a = short_answer()
        self.assertEqual(check(a)["decision"], a)
        self.assertEqual(check(a)["response_format"], COMPACT_FORMAT)
        variants = []
        bad = deepcopy(a); bad["o"]["m"] = "字" * 71; variants.append(bad)
        bad = deepcopy(a); bad["o"]["r"] = ["fabricated"]; variants.append(bad)
        bad = deepcopy(a); bad["a"]["q"] = 5000; variants.append(bad)
        bad = deepcopy(a); bad["a"]["f"] = ["made_up_budget"]; variants.append(bad)
        bad = deepcopy(a); bad["o"]["u"] = ""; variants.append(bad)
        for bad in variants:
            self.assertEqual(check(bad)["status"], "invalid")
        self.assertEqual(check(short_answer(kind="RESEARCH", need="获取同口径敞口"))["status"], "valid")
        self.assertEqual(check(short_answer(kind="RESEARCH"))["status"], "invalid")

    def test_compact_four_independent_calls_use_same_budget_checks_and_separate_actions(self):
        v = inputs(); v["protocol_format"] = COMPACT_FORMAT
        provider = FakeProvider([short_answer(), short_answer(kind="TARGET", quantity=6000),
                                 short_answer(kind="TARGET", quantity=6000), short_answer(kind="TARGET", quantity=4000)])
        with tempfile.TemporaryDirectory() as tmp:
            result = run_decisions(v, prepare_requests(v), provider=provider, output=Path(tmp) / "run",
                protocol_sha256="short", approval={"protocol_sha256": "short", "allow_external_calls": True,
                                                 "max_calls": 4, "max_total_tokens": 1000000})
            self.assertEqual(len(provider.calls), 4)
            self.assertEqual(result["valid_decisions"], 4)
            self.assertFalse(result["comparison"]["pairs"][0]["action_choice_changed"])
            self.assertTrue(result["comparison"]["pairs"][1]["action_choice_changed"])
            self.assertEqual(result["decisions"][1]["validation"]["availability"]["filled_quantity"], 0)
            invalid = validate_compact_decision(json.dumps(short_answer(kind="TARGET", quantity=6000)),
                v["market"], v["accounts"][3], generated_at="2026-11-05T12:00:00+08:00")
            self.assertEqual(invalid["status"], "invalid")

    def test_saved_legacy_consumer_replays_without_any_new_provider_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            prepared, saved = Path(tmp) / "prepared", Path(tmp) / "run"
            v = inputs(); requests = prepare_requests(v)
            protocol = {"inputs_sha256": digest(v), "requests_sha256": digest(requests)}
            write_once(prepared / "protocol_candidate.json", protocol)
            provider = FakeProvider()
            original = run_decisions(v, requests, provider=provider, output=saved, protocol_sha256=digest(protocol),
                approval={"protocol_sha256": digest(protocol), "allow_external_calls": True, "max_calls": 4, "max_total_tokens": 1000000})
            replay = replay_saved_decisions(prepared, saved)
            self.assertEqual(replay["valid_decisions"], original["valid_decisions"])
            self.assertEqual(replay["comparison"], original["comparison"])
            self.assertEqual(replay["external_calls"], 0)
            self.assertEqual(len(provider.calls), 4)
            broken = json.loads((saved / "frozen_requests.json").read_text(encoding="utf-8"))
            broken[0]["prompt"] += "changed"
            (saved / "frozen_requests.json").write_text(json.dumps(broken), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "FREEZE_MISMATCH"):
                replay_saved_decisions(prepared, saved)


if __name__ == "__main__":
    unittest.main()
