"""A common consumer for source, learning and numerical research outputs."""

from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path

from .contracts import parse_timestamp
from .experience import build_research_packet
from .hypotheses import evaluate_program
from .learning import learning_status
from .research import run_research
from .event_research import run_event_research
from .memory import recall_experiences
from .company import quarter_cash_bridge, run_company_case
from .judgment import build_judgment, research_session_at
from .propagation import build_propagation


def load_bundle(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def state_at(bundle, cutoff=None):
    latest = datetime.now(timezone.utc).isoformat()
    cutoff = cutoff or latest
    packet = build_research_packet(cutoff, bundle.get("sources", []),
                                   bundle.get("viewpoints", []), bundle.get("reflections", []))
    packet["sources"].sort(key=lambda s: (s.get("event_at") or "9999", s["id"]))
    methods = [evaluate_program(program, packet, bundle.get("observations", []))
               for program in bundle.get("hypotheses", [])]
    methods = [m for m in methods if m["status"] != "unavailable"]
    packet["hypotheses"] = [m["program"] for m in methods]
    memory = recall_experiences(packet, bundle.get("experiences", []), bundle.get("memory_query"),
                                bundle.get("feedback", []))
    packet["recalled_experiences"] = memory["items"]
    learning = []
    source_ids = {s["id"] for s in packet["sources"]}
    visible_ids = source_ids | {v["id"] for v in packet["viewpoints"]}
    def visible_record(row, clock="generated_at"):
        return (row.get(clock) is not None and parse_timestamp(row[clock]) <= parse_timestamp(cutoff)
                and bool(row.get("source_refs")) and set(row["source_refs"]).issubset(visible_ids)
                and set(row.get("viewpoint_ids", [])).issubset(visible_ids))
    events = [deepcopy(e) for e in bundle.get("events", []) if visible_record(e)]
    outcomes = [deepcopy(row) for row in bundle.get("outcomes", [])
                if visible_record(row) and row.get("evidence_available_at")
                and parse_timestamp(row["evidence_available_at"]) <= parse_timestamp(cutoff)]
    legacy_judgments = [deepcopy(row) for row in bundle.get("legacy_judgments", [])
                        if visible_record(row)]
    judgments = []
    for case in bundle.get("judgment_cases", []):
        if parse_timestamp(case["generated_at"]) > parse_timestamp(cutoff):
            continue
        inputs = build_research_packet(case["input_cutoff"], bundle.get("sources", []),
                                       bundle.get("viewpoints", []), bundle.get("reflections", []))
        judgments.append(build_judgment(inputs, case["specification"], generated_at=case["generated_at"],
                                        company_cases=case.get("company_cases", []),
                                        observations=case.get("observations", [])))
    research_sessions = []
    for report in bundle.get("research_sessions", []):
        session = research_session_at(report, cutoff=cutoff)
        if session is None:
            continue
        research_sessions.append(session)
        initial_id = session["judgment_versions"][0]["id"]
        judgments = [j for j in judgments if j["id"] != initial_id]
        judgments.append(deepcopy(session["current_judgment"]))
    propagations = []
    for case in bundle.get("propagation_cases", []):
        if parse_timestamp(case["generated_at"]) > parse_timestamp(cutoff):
            continue
        inputs = build_research_packet(case["input_cutoff"], bundle.get("sources", []),
                                       bundle.get("viewpoints", []), bundle.get("reflections", []))
        propagations.append({"title": case.get("title", "公司数值与研究分支"),
                             "result": build_propagation(inputs, case["specification"], generated_at=case["generated_at"])})
    membership = bundle.get("membership")
    membership = deepcopy(membership) if membership and visible_record(membership, "normalized_at") else None
    company = bundle.get("company")
    if company and parse_timestamp(company["generated_at"]) <= parse_timestamp(cutoff):
        company = run_company_case(company["case"], bundle.get("sources", []),
                                   cutoff=company["cutoff"], generated_at=company["generated_at"],
                                   sensitivities=company.get("sensitivities", []))
    else:
        company = None
    company_evidence = bundle.get("company_evidence_report")
    company_evidence = deepcopy(company_evidence) if company_evidence and visible_record(company_evidence) else None
    company_cash = []
    sources_by_id = {s["id"]: s for s in packet["sources"]}
    for row in bundle.get("company_cash_cases", []):
        if visible_record(row) and row["facts_ref"] in row["source_refs"]:
            facts = sources_by_id[row["facts_ref"]]["facts"]
            company_cash.append({**deepcopy(row), "cash": quarter_cash_bridge(facts)})
    teacher_materials = bundle.get("teacher_materials")
    if teacher_materials and parse_timestamp(teacher_materials["generated_at"]) > parse_timestamp(cutoff):
        teacher_materials = None
    simulation = bundle.get("simulation_report")
    if simulation and parse_timestamp(simulation["generated_at"]) > parse_timestamp(cutoff):
        simulation = None
    opening = bundle.get("opening_execution_report")
    opening = deepcopy(opening) if opening and visible_record(opening) else None
    opening_route = bundle.get("opening_route_report")
    opening_route = deepcopy(opening_route) if opening_route and visible_record(opening_route) else None
    development_reports = {}
    for name in ("text_tasks", "text_inference", "policy", "research_selection"):
        report = bundle.get("development_reports", {}).get(name)
        if report and parse_timestamp(report["generated_at"]) <= parse_timestamp(cutoff):
            development_reports[name] = deepcopy(report)
    for name in ("research_selection_model", "decision_pressure", "text_training",
                 "memory_comparison", "memory_query_comparison", "source_sentiment",
                 "l1_execution", "trained_policy", "company_expectation", "forward_evaluation",
                 "dividend_implementation", "cost_comparison", "industry_coverage",
                 "public_company_review", "daily_market_release"):
        report = bundle.get("development_reports", {}).get(name)
        if report and visible_record(report):
            development_reports[name] = deepcopy(report)
    pressure_runs = [deepcopy(row) for row in bundle.get("decision_pressure_runs", []) if visible_record(row)]
    if "decision_pressure" in development_reports:
        pressure_runs.insert(0, development_reports["decision_pressure"])
    for unit in bundle.get("learning_units", []):
        if not set(unit["source_refs"]).issubset(source_ids):
            continue
        value = learning_status(unit, cutoff, available_source_ids=source_ids)
        if value["status"] != "not_created":
            value["question"] = unit["question"]
            learning.append(value)
    review_queue = sorted((dict(item, question=unit["question"], learner=unit["learner"])
                           for unit in learning for item in unit["scheduled_reviews"]),
                          key=lambda item: (parse_timestamp(item["due_at"]), item["id"]))
    experiment = bundle.get("experiment")
    if experiment:
        at = experiment.get("generated_at")
        experiment = deepcopy(experiment) if at and parse_timestamp(at) <= parse_timestamp(cutoff) else None
    snapshot = bundle.get("market_snapshot")
    if experiment and snapshot:
        joined = run_research(bundle, snapshot, bundle.get("event_signals", []),
                              generated_at=experiment["generated_at"])
        packet["market_snapshot"] = deepcopy(snapshot)
        experiment["research_packet_id"] = joined["packet"]["id"]
        experiment["source_cutoff"] = joined["packet"]["cutoff"]
        experiment["event_exclusions"] = joined["event_exclusions"]
        experiment["signals"] = joined["signals"]
        for row in experiment["rows"]:
            for branch in ("factor_only", "event_only", "combined"):
                signal = next(s for s in joined["signals"]["branches"][branch]["rows"]
                              if s["symbol"] == row["symbol"])
                row[branch] = signal["score"] if signal["score"] is not None else (
                    "事件待补" if signal["status"] == "unknown_event" else signal["status"])
    research_runs = []
    for record in bundle.get("research_runs", []):
        if not visible_record(record):
            continue
        refs = set(record["source_refs"])
        inputs = {"sources": [s for s in bundle["sources"] if s["id"] in refs]}
        joined = run_event_research(inputs, record["snapshot"], record["events"],
                                    generated_at=record["signals_generated_at"])
        snapshot = record["snapshot"]
        signals = joined["signals"]
        rows = {}
        for branch, values in signals["branches"].items():
            for row in values["rows"]:
                rows.setdefault(row["symbol"], {})[branch] = {"score": row["score"], "status": row["status"]}
        assessment = record.get("assessment")
        research_runs.append({"id": record["id"], "generated_at": record["generated_at"],
                              "title": record.get("title", "家电行业三路研究"),
                              "snapshot_id": snapshot["id"], "cutoff": snapshot["cutoff"],
                              "session": snapshot["session"], "source_refs": record["source_refs"],
                              "entry_session": record["entry_session"], "endpoint_session": record["endpoint_session"],
                              "rows": rows, "event_admission": joined["event_admission"],
                              "assessment": deepcopy(assessment) if assessment and visible_record(assessment) else None})
    return {"title": bundle["title"], "description": bundle.get("description", ""),
            "built_at": bundle["built_at"], "latest_cutoff": latest, "packet": packet,
            "methods": methods, "learning": learning, "review_queue": review_queue,
            "memory": memory, "experiment": experiment, "research_runs": research_runs,
            "events": events, "membership": membership, "company": company,
            "company_evidence": company_evidence,
            "company_cash": company_cash,
            "growth_company_cases": [deepcopy(r) for r in bundle.get("growth_company_cases", []) if visible_record(r)],
            "teacher_materials": deepcopy(teacher_materials), "simulation": deepcopy(simulation),
            "opening_execution": opening,
            "opening_route": opening_route,
            "development_reports": development_reports, "decision_pressure_runs": pressure_runs, "outcomes": outcomes,
            "legacy_judgments": legacy_judgments, "judgments": judgments,
            "research_sessions": research_sessions, "propagations": propagations}
