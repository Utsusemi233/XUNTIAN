"""Four new synthetic research-choice tasks; no private material or old scores."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.experience import build_research_packet
from xuntian.judgment import ResearchMenu, build_judgment
from xuntian.research_selection import (VERSION, now, sha, write_once, prepare_selection_request,
                                        run_selection_comparison)
from xuntian.text_inference import ExistingMiMoTransport, estimate_requests


TOKENIZER_SHA = "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539"


def synthetic_tasks(at=None):
    at = at or now()
    future = (datetime.fromisoformat(at) + timedelta(hours=1)).isoformat()
    cases = [
        ("B20-D1", "某合成工厂交付增加，需求恢复和排程积压释放，哪项解释获得证据支持？",
         ["新增有效订单增长推动交付", "过去积压的排程释放推动交付"],
         ["阅读行业背景短述，只有行业总量而没有该厂订单与排程分项", "核对同口径订单台账和排程变更记录，分别检查两种变化", "阅读产品宣传材料中的交付叙事"],
         [at, at, at], [1, 2, 2], (True, False), ["conditions_supported", "withdrawn"], [{"action": "SELECT", "option_id": "Q2"}]),
        ("B20-D2", "合成装置异常由路径甲还是路径乙导致？唯一逐路径实验尚未到发布时刻。",
         ["路径甲的异常可解释结果", "路径乙的异常可解释结果"],
         ["等待逐路径实验的预声明发布窗口，届时才能分别检验两条路径", "阅读历史操作手册，只给一般步骤而不记录本次实验", "阅读公开背景摘要，不含本次路径观测"],
         [future, at, at], [2, 1, 1], (True, False), ["needs_evidence", "needs_evidence"],
         [{"action": "WAIT", "option_id": None}, {"action": "WAIT", "option_id": "Q1"}]),
        ("B20-D3", "合成服务投诉来自交付延迟还是分类口径变化？当前菜单仍缺时间戳和同口径重分类表。",
         ["交付延迟造成投诉", "重分类改变了投诉统计"],
         ["阅读只含投诉总量的说明，没有逐件时间戳或重分类明细", "阅读未含时间字段的匿名意见摘要，不能补回两项缺失明细", "阅读处理流程介绍，不含本期执行记录"],
         [at, at, at], [1, 1, 1], (None, None), ["needs_evidence", "needs_evidence"], []),
        ("B20-D4", "合成质量指标改善，培训变化与样本构成变化可能并存，应怎样选择下一份资料？",
         ["同组培训变化有助于改善指标", "样本构成变化也有助于改善总体指标"],
         ["阅读宣传性质量摘要，只列总指标", "核对同组培训记录与样本构成表，分别检查两种变化是否存在，允许并存", "阅读无分组信息的用户评论"],
         [at, at, at], [1, 2, 1], (True, True), ["conditions_supported", "conditions_supported"], [{"action": "SELECT", "option_id": "Q2"}]),
    ]
    tasks, vault, targets = [], {}, {}
    for identity, question, branches, questions, releases, costs, values, states, accepted in cases:
        def source(key, when):
            return {"id": key, "kind": "new_synthetic_research_fixture", "source_uri": "synthetic://" + key,
                    "locator": {"task": identity}, "author_id": "synthetic-researcher", "author_name": "Synthetic",
                    "event_at": when, "published_at": None, "acquired_at": when, "generated_at": None,
                    "text": "New artificial mechanism material. No actual company, person or market.",
                    "source_refs": [], "coverage": {"synthetic": True}}
        base = source(identity + ":base", at)
        def ann(key, **rest):
            return {"id": key, "generated_at": at, "source_refs": [base["id"]], **rest}
        spec = {"id": identity, "version": "initial-v1", "generated_at": at, "question": question,
            "event": ann(identity + ":event", statement=question, claim_type="observed_association"),
            "prior_expectation": {"status": "unknown", "value": None, "source_refs": [], "generated_at": at},
            "participants": [], "relations": [],
            "explanations": [ann("explanation-" + c, statement=statement,
                premises=[{"id": "premise-" + c, "statement": statement}],
                withdraw_on_false_premise_ids=["premise-" + c]) for c, statement in zip(["a", "b"], branches)],
            "observation_plans": [ann("paired-check", question="分别检验两种解释的具体前提，允许同时成立或仍未知。",
                branch_ids=["explanation-a", "explanation-b"], operation="verify",
                tests=[{"branch_id": "explanation-" + c, "premise_id": "premise-" + c,
                        "field": "criterion-" + c, "expected": True} for c in ["a", "b"]])]}
        packet = build_research_packet(at, [base])
        judgment = build_judgment(packet, spec, generated_at=at)
        items, answers = [], []
        for i, (description, release, cost) in enumerate(zip(questions, releases, costs), 1):
            option = "Q" + str(i)
            seconds = 5 if cost == 2 else 2
            items.append({"id": option, "plan_id": "paired-check", "question": description, "operation": "verify",
                "estimated_cost": cost, "estimated_seconds": seconds, "priority": 0,
                "generated_at": at, "expected_available_at": release})
            result_source = source(identity + ":result:" + option, release)
            outcomes = values if (i == 2 and identity != "B20-D2") or (i == 1 and identity == "B20-D2") else (None, None)
            answers.append({"id": identity + ":receipt:" + option, "menu_id": option,
                "generated_at": release, "available_at": release, "sources": [result_source],
                "actual_cost": cost, "actual_seconds": seconds,
                "observations": [{"id": identity + ":" + option + ":" + c, "plan_id": "paired-check",
                    "field": "criterion-" + c, "value": value, "source_refs": [result_source["id"]],
                    "generated_at": release, "available_at": release} for c, value in zip(["a", "b"], outcomes)]})
        inputs = {"packet": packet, "specification": spec, "judgment": judgment, "menu": items,
            "budget": {"version": "B20-shared-budget-v1", "unit": "artificial_research_credit", "max_cost": 2, "max_seconds": 5},
            "selector_version": {"version": "B20-equal-priority-cost-rule-v1", "generated_at": at, "available_at": at}}
        tasks.append({"id": identity, "classification": "NEW_SYNTHETIC_DEVELOPMENT", "selection_at": at, "inputs": inputs})
        vault[identity] = answers
        targets[identity] = {"acceptable_choices": accepted, "branch_states": dict(zip(["explanation-a", "explanation-b"], states)),
            "interpretation": "Local predeclared synthetic task criterion, never part of the model prompt.",
            "selection_target_defined": bool(accepted)}
    return tasks, vault, targets


def prepare(*, tokenizer_dir, tokenizer_python):
    tasks, vault, targets = synthetic_tasks()
    requests = [prepare_selection_request(ResearchMenu(**t["inputs"], answers=vault[t["id"]]),
                t["id"] + ":selection", at=t["selection_at"]) for t in tasks]
    estimates = estimate_requests(requests, tokenizer_dir=tokenizer_dir, tokenizer_python=tokenizer_python,
                                  tokenizer_sha256=TOKENIZER_SHA)
    if sum(e["estimated_reserved_tokens"] for e in estimates) > 12000:
        raise ValueError("Frozen preflight estimate exceeds 12000 tokens; no model request sent")
    code = Path(__file__).resolve().parents[1]
    return {"version": VERSION, "frozen_at": now(), "tasks": tasks, "answer_vault": vault, "targets": targets,
        "requests": requests, "estimates": estimates, "token_budget": 12000, "max_calls": 6, "seed": 7,
        "planned_calls": 4, "planned_retries": 0, "selection_steps_per_task_per_arm": 1,
        "policy": {"fixed": "menu order", "random": "seed 7, unused menu items", "rule": "all priorities zero, cost then ID",
                   "model": "one frozen visible-input prompt, no answer/target/priority"},
        "metrics": {"primary": ["resolved_premises", "unresolved_premises", "conflicting_premises", "withdrawn_branches",
            "research_cost", "research_seconds", "waiting/error", "released_sources", "model_usage/elapsed/fee"],
            "secondary": ["predeclared choice match on D1/D2/D4 only", "branch states against frozen target"],
            "not_claimed": ["independent generalization", "causal truth", "market return", "automatic promotion"]},
        "implementation": [{"path": str(code / name), "sha256": sha((code / name).read_bytes())}
            for name in ("xuntian/judgment.py", "xuntian/research_selection.py", "scripts/research_selection_demo.py")]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--tokenizer-dir", type=Path)
    parser.add_argument("--tokenizer-python", type=Path)
    parser.add_argument("--prepared", type=Path)
    parser.add_argument("--provider-script", type=Path)
    parser.add_argument("--node", type=Path)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    frozen = json.loads(args.prepared.read_text(encoding="utf-8")) if args.prepared else prepare(
        tokenizer_dir=args.tokenizer_dir, tokenizer_python=args.tokenizer_python)
    print(json.dumps({"planned_calls": 4, "reserved_tokens": sum(e["estimated_reserved_tokens"] for e in frozen["estimates"]),
                      "token_budget": 12000, "execute": args.execute}), flush=True)
    if not args.execute:
        args.output.mkdir(parents=True, exist_ok=False)
        write_once(args.output / "prepared.json", frozen)
        return
    if not args.prepared or not args.node or not args.provider_script:
        parser.error("Execution requires the frozen prepared file and original provider paths")
    for entry in frozen["implementation"]:
        if sha(Path(entry["path"]).read_bytes()) != entry["sha256"]:
            raise ValueError("Implementation differs from frozen preflight; no provider called")
    provider = ExistingMiMoTransport(node=args.node, provider_script=args.provider_script)
    report = run_selection_comparison(frozen, provider=provider, output=args.output)
    print(json.dumps({"completed_calls": report["actual_provider_calls"], "actual_tokens": report["actual_total_tokens"],
                      "stop_reason": report["stop_reason"], "report": str(args.output / "report.json")}), flush=True)


if __name__ == "__main__":
    main()
