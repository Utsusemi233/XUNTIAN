"""Existing public Midea research plus a separate synthetic finite-menu exercise."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.experience import build_research_packet
from xuntian.judgment import ResearchMenu, build_judgment


def synthetic_source(identity, at):
    return {"id": identity, "kind": "synthetic", "source_uri": "synthetic://" + identity,
            "locator": {"fixture": identity}, "author_id": "synthetic-author", "author_name": "Synthetic fixture",
            "event_at": at, "published_at": at, "acquired_at": at, "generated_at": None,
            "text": "Explicit artificial mechanism input.", "source_refs": [],
            "coverage": {"text": "synthetic", "verification": "synthetic_only"}}


def specification(at, refs, *, identity="synthetic-judgment", company_ref=None):
    def annotation(identity, **kwargs):
        return {"id": identity, "generated_at": at, "source_refs": list(refs), **kwargs}
    return {"id": identity, "version": "v1", "generated_at": at,
            "question": "分别核经营桥与金融分类桥；当前证据能否区分两项解释？",
            "event": annotation("operating-event", statement="已观察的经营与财务分类变化；影响方向仍需区分。", claim_type="observed_association"),
            "prior_expectation": {"status": "unknown", "value": None, "source_refs": [], "generated_at": at,
                                  "reason": "没有取得有事前时点的预期记录，不从后来行情反推。"},
            "participants": [annotation("issuer", role="issuer", claim_type="issuer_attribution",
                                         statement="发行人对经营及金融分类给出自身解释。", unknowns=["归因的量化桥仍待核对"]),
                             annotation("research-reader", role="researcher", claim_type="hypothesis",
                                         statement="研究者分别检查两项桥；投资者实际持仓与成本未知。", unknowns=["市场原预期", "个人账户状态"])],
            "relations": [annotation("operating-edge", origin="revenue/cost", destination="gross_profit", direction="mixed",
                                      conditions=[{"statement": "收入增速与成本增速需在同口径下比较", "value": None}],
                                      lag="下一次取得同口径桥接证据；具体日期未知", falsifiers=["口径不一致或后续数据否定该解释"], claim_type="hypothesis"),
                          annotation("classification-edge", origin="FX_and_derivative_classification", destination="reported_profit_split", direction="mixed",
                                      conditions=[{"statement": "汇兑损益与衍生工具收益的桥接可核对", "value": None}],
                                      lag="随相关附注取得", falsifiers=["同口径金融桥与发行人归因不符"], claim_type="issuer_attribution")],
            "explanations": [annotation("operating", statement="经营毛利压力可独立影响结果；其价格、结构和成本贡献仍需量化。",
                                        premises=[{"id": "operating-bridge", "statement": "同口径经营桥支持该解释"}],
                                        withdraw_on_false_premise_ids=["operating-bridge"], horizon="预声明的同口径后续观察",
                                        company_refs=[company_ref] if company_ref else []),
                             annotation("financial", statement="金融项目分类可以解释部分净利与扣非分化；这是待核量化的发行人归因。",
                                        premises=[{"id": "financial-bridge", "statement": "同口径金融桥支持该分类解释"}],
                                        withdraw_on_false_premise_ids=["financial-bridge"], horizon="预声明的同口径后续观察")],
            "observation_plans": [annotation("separate-bridges", question="取得同口径桥后，分别判断经营解释和金融分类解释是否获支持；两者允许并存。",
                                              branch_ids=["operating", "financial"], operation="verify",
                                              tests=[{"branch_id": "operating", "premise_id": "operating-bridge", "field": "operating_supported", "expected": True},
                                                     {"branch_id": "financial", "premise_id": "financial-bridge", "field": "financial_supported", "expected": True}])]}


def synthetic_inputs():
    at = "2026-11-05T10:00:00+08:00"
    source = synthetic_source("synthetic-base", at)
    packet = build_research_packet(at, [source])
    spec = specification(at, [source["id"]])
    judgment = build_judgment(packet, spec, generated_at=at)
    menu = [{"id": identity, "plan_id": "separate-bridges", "question": question, "operation": "verify",
             "estimated_cost": cost, "estimated_seconds": seconds, "priority": priority,
             "generated_at": at, "expected_available_at": release}
            for identity, question, cost, seconds, priority, release in
            [("background", "补读背景并记录区分字段是否仍未知", 1, 2, 1, at),
             ("bridges", "核对两项预声明桥接判据", 2, 5, 9, at),
             ("future", "等待预声明的未来资料窗口", 3, 8, 10, "2026-11-05T11:00:00+08:00")]]
    answers = []
    for identity, values, available in [("background", (None, None), at), ("bridges", (True, False), at),
                                         ("future", (True, True), "2026-11-05T11:00:00+08:00")]:
        evidence = synthetic_source("synthetic-result-" + identity, available)
        answers.append({"id": "receipt-" + identity, "menu_id": identity, "generated_at": available, "available_at": available,
                        "sources": [evidence], "actual_cost": next(m["estimated_cost"] for m in menu if m["id"] == identity),
                        "actual_seconds": next(m["estimated_seconds"] for m in menu if m["id"] == identity),
                        "observations": [{"id": identity + "-" + field, "plan_id": "separate-bridges", "field": field,
                                          "value": value, "source_refs": [evidence["id"]], "generated_at": available, "available_at": available}
                                         for field, value in zip(("operating_supported", "financial_supported"), values)]})
    return {"packet": packet, "specification": spec, "judgment": judgment, "menu": menu, "answers": answers,
            "budget": {"version": "synthetic-budget-v1", "unit": "artificial_research_credit", "max_cost": 3, "max_seconds": 8},
            "selector_version": {"version": "declared-priority-v1", "generated_at": at, "available_at": at}}


def run_synthetic_menu():
    values = synthetic_inputs()
    trials = []
    for mode in ("fixed", "random", "rule"):
        session = ResearchMenu(**values)
        for i in range(2):
            at = f"2026-11-05T10:00:{i * 10 + 1:02d}+08:00"
            choice = session.select(f"{mode}-{i}", at=at, mode=mode, seed=7 if mode == "random" else None)
            result = session.read(choice["id"], at=at)
            if result["status"] in {"received", "unknown"}:
                session.revise(choice["id"], revision_id=f"{mode}-revision-{i}", generated_at=at)
        trials.append({"mode": mode, "seed": 7 if mode == "random" else None, "result": session.export()})
    future = ResearchMenu(**values)
    before = future.select("future-check", at="2026-11-05T10:00:01+08:00", mode="rule")
    waiting = future.read(before["id"], at="2026-11-05T10:00:02+08:00")
    received = future.read(before["id"], at="2026-11-05T11:00:01+08:00")
    revised = future.revise(before["id"], revision_id="future-revision", generated_at="2026-11-05T11:00:02+08:00")
    replay = future.read(before["id"], at="2026-11-05T11:00:03+08:00")
    return {"classification": "SYNTHETIC_MENU_MECHANISM_ONLY", "inputs": values, "trials": trials,
            "future_window": {"selection": before, "waiting": waiting, "received": received,
                              "revision": revised, "replay": replay, "result": future.export()},
            "model_calls": 0, "economic_evaluation": "not_evaluated", "blind_test": False}


def build_demo(public_events):
    root = Path(public_events)
    inputs, provenance = {}, []
    for name in ("sources.json", "events.json", "company_case.json"):
        raw = (root / name).read_bytes()
        inputs[name] = json.loads(raw.decode("utf-8-sig"))
        provenance.append({"path": str((root / name).resolve()), "sha256": hashlib.sha256(raw).hexdigest()})
    read_completed = datetime.now(timezone.utc).isoformat()
    sources, events, company = inputs["sources.json"], inputs["events.json"], inputs["company_case.json"]
    packet = build_research_packet(read_completed, sources, events["viewpoints"])
    refs = events["events"][0]["source_refs"]
    annotated_at = datetime.now(timezone.utc).isoformat()
    spec = specification(annotated_at, refs, identity="midea-current-research", company_ref=company["case"]["id"])
    spec["event"].update(statement="美的2026H1经营变化与扣非/净利分化，沿B05已提取原件字段研究。",
                         event_at=None, published_at=None, publication_date="2026-08-28", claim_type="observed_association",
                         source_event_id=events["events"][0]["id"], actual_change=events["events"][0]["actual_change"])
    spec["prior_expectation"].update(reason=events["events"][0]["prior_expectation"]["explanation"])
    spec["participants"][0].update(source_refs=["public:midea:2026H1:company_explanation"],
                                   statement="美的将扣非净利润下降主要归因于汇兑损失及衍生工具收益的分类差异；纯FX桥与净敞口仍未知。")
    generated_at = datetime.now(timezone.utc).isoformat()
    judgment = build_judgment(packet, spec, generated_at=generated_at, company_cases=[company])
    completed_at = datetime.now(timezone.utc).isoformat()
    judgment.update(generated_at=completed_at, available_at=completed_at)
    return {"kind": "judgment_and_research_menu_demo", "public_case": {"packet": packet, "specification": spec,
              "judgment": judgment, "input_files": provenance, "local_read_completed_at": read_completed,
              "annotations_generated_at": annotated_at, "calculation_started_at": generated_at,
              "judgment_completed_at": completed_at,
              "scope": "current research on previously acquired public material; no expectation score or causal proof"},
            "synthetic_menu": run_synthetic_menu(), "exported_at": datetime.now(timezone.utc).isoformat()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public-events", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = build_demo(args.public_events)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "demo.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    judgment = report["public_case"]["judgment"]
    summary = {"public_judgment_id": judgment["id"], "generated_at": judgment["generated_at"],
               "prior_expectation": judgment["prior_expectation"]["status"], "judgment_status": judgment["status"],
               "company_base_status": judgment["company_scenarios"][0]["result"]["base"]["status"],
               "company_sensitivities": len(judgment["company_scenarios"][0]["result"]["sensitivities"]),
               "synthetic_trials": [{"mode": t["mode"], **t["result"]["metrics"]} for t in report["synthetic_menu"]["trials"]],
               "trade_permission": False, "model_calls": 0}
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
