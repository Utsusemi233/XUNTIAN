"""V2 clock/evidence mechanism fixtures and read-only B14 admission results."""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.simulation_demo import synthetic_inputs, build_demo as build_v1_demo
from xuntian.opening import (AUCTION_MODEL, OBSERVED_REPLAY, SourceBoundOpeningSimulation,
    CLOCK_FIELDS, RULE_FIELDS, FEE_FIELDS, RISK_FIELDS, QUOTE_FIELDS, CAPACITY_FIELDS)
from xuntian.simulation import CLASSIFICATION


def bind(profile, fields, context, identity, sources, *, acquired_at, generated_at=None,
         synthetic=True, dependencies=(), source_uri=None, text=None):
    """Explicit extracted fields; dependencies preserve the original acquisition clock."""
    generated_at = generated_at or acquired_at
    source = {"id": identity, "kind": "synthetic_fixture" if synthetic else "extracted_execution_facts",
              "source_uri": source_uri or "synthetic://" + identity,
              "locator": {"field_mapping": sorted(fields)}, "author_id": "B15-research",
              "author_name": "B15 research", "event_at": None, "published_at": None,
              "acquired_at": acquired_at, "generated_at": generated_at, "source_refs": list(dependencies),
              "text": text or "Artificial mechanism inputs; no observed market claim.",
              "coverage": {"synthetic": synthetic},
              "facts": {k: {"value": deepcopy(profile[k]), "role": role, "unit": unit,
                            "context": deepcopy(context)} for k, (role, unit) in fields.items() if k in profile}}
    sources.append(source)
    profile.update(version=profile.get("version", identity), generated_at=generated_at,
                   available_at=generated_at, source_refs=[identity],
                   bindings={k: {"source_ref": identity, "field": k} for k in fields if k in profile})
    return profile


def synthetic_opening_inputs():
    v = synthetic_inputs()
    symbol, day, account = v["symbol"], v["session"], "auction-mechanism"
    known = "2026-11-03T15:00:00+08:00"
    sources = []
    bind({"statement": v["judgment"]["statement"]}, {"statement": ("research_assumption", "text")},
         {}, v["judgment"]["source_refs"][0], sources, acquired_at=known)
    market = v["rules"][symbol][day]["market"]
    clock = {"version": "synthetic-auction-clock-v2", "market": market,
             "effective_from": "2026-11-02", "effective_to": "2026-11-09",
             "auction_start": "09:15:00", "submission_deadline": "09:25:00", "auction_event": "09:25:00"}
    bind(clock, {k: ("exchange_rule", "local_time") for k in CLOCK_FIELDS}, {"market": market},
         "synthetic-clock", sources, acquired_at=known)
    for session, rule in v["rules"][symbol].items():
        bind(rule, RULE_FIELDS, {"symbol": symbol, "session": session, "market": market},
             "synthetic-rules-" + session, sources, acquired_at=known)
    v["fees"]["commission_inclusions"] = "ALL_IN_BROKER_EXCHANGE_REGULATORY"
    bind(v["fees"], FEE_FIELDS, {"account_id": account, "market": market},
         "synthetic-account-fees", sources, acquired_at=known)
    v["risk"]["version"] = "synthetic-auction-risk-v2"
    v["intent"]["risk_version"] = v["risk"]["version"]
    bind(v["risk"], RISK_FIELDS, {"account_id": account}, "synthetic-research-risk", sources, acquired_at=known)
    quote = v["quotes"][0]
    quote.pop("observed_at")
    quote.update(event_at=day + "T09:25:00+08:00", quote_at=day + "T09:25:01+08:00",
                 acquired_at=day + "T09:26:00+08:00")
    bind(quote, QUOTE_FIELDS, {"symbol": symbol, "session": day}, "synthetic-auction-print", sources,
         acquired_at=quote["acquired_at"], generated_at=day + "T09:26:05+08:00")
    capacity = v["capacities"][0]
    capacity.update(event_at=quote["event_at"])
    bind(capacity, CAPACITY_FIELDS, {"symbol": symbol, "session": day}, "synthetic-auction-volume", sources,
         acquired_at=quote["acquired_at"], generated_at=quote["available_at"])
    v["intent"].update(execution_model=AUCTION_MODEL, decision_ready_at=day + "T09:24:00+08:00",
                         valid_until=day + "T09:25:10+08:00", acceptance={"order_acceptance_verified": True})
    bind(v["intent"]["acceptance"], {"order_acceptance_verified": ("order_eligibility", "boolean")},
         {"symbol": symbol, "session": day, "market": market, "account_id": account,
          "intent_id": v["intent"]["id"]}, "synthetic-order-eligibility", sources, acquired_at=known)
    v.update(start_at=day + "T09:24:00+08:00", as_of=day + "T09:26:06+08:00", clock_contract=clock,
             evidence_sources=sources, account_id=account)
    return v


def engine(values, paperlab_source, **kwargs):
    return SourceBoundOpeningSimulation(paperlab_source=paperlab_source, capital=kwargs.pop("capital", 100000),
        **{k: values[k] for k in ("account_id", "calendar", "start_at", "rules", "fees", "risk",
                                  "clock_contract", "evidence_sources")}, **kwargs)


def actual_admission(evidence_dir, paperlab_source, *, as_of):
    """Use the B14 finite slice as acquired; never refresh or infer missing fields."""
    evidence_dir = Path(evidence_dir)
    paths = {k: evidence_dir / k for k in ("sources.json", "quotes.normalized.json", "execution_requirements.json")}
    raw_sources = json.loads(paths["sources.json"].read_text(encoding="utf-8-sig"))
    quotes = json.loads(paths["quotes.normalized.json"].read_text(encoding="utf-8-sig"))
    requirements = json.loads(paths["execution_requirements.json"].read_text(encoding="utf-8-sig"))
    artifacts = {k: {"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for k, p in paths.items()}
    day = "2026-11-05"
    rows = []
    for row in quotes["rows"]:
        symbol = row["native_symbol"]
        market = "SSE" if symbol.endswith("XSHG") else "SZSE"
        sources = deepcopy(raw_sources)
        clock = {"version": "B15-B14-clock-extraction-v2", "market": market,
                 "effective_from": requirements["official_general_facts"]["rule_effective_from"],
                 "effective_to": day, "auction_start": "09:15:00", "submission_deadline": "09:25:00",
                 "auction_event": "09:25:00"}
        refs = ["B14-" + market + "-RULES-2026", "B14-" + market + "-NOTICE-2026"]
        bind(clock, {k: ("exchange_rule", "local_time") for k in CLOCK_FIELDS}, {"market": market},
             "B15-clock-" + market, sources, acquired_at=as_of, synthetic=False, dependencies=refs,
             source_uri="research://B15/B14-clock-extraction/" + market,
             text="B14 2026 rule clauses: SSE 2.4.2/3.3.1 or SZSE 2.3.2. Nominal auction boundary only; no security print timestamp.")
        account = "B15-admission-" + symbol
        # Only the research risk policy is declared here. Commission and market
        # status stay absent rather than being completed with fixture defaults.
        risk = {"version": "B15-research-risk-v2", "effective_from": day, "effective_to": day,
                "max_position_weight": 0.5, "max_gross_weight": 0.9, "max_position_quantity": 10000,
                "max_drawdown": 0.2, "drawdown_entry_buffer": 0.02, "max_open_participation": 0.01,
                "max_observation_delay_seconds": 2.0}
        bind(risk, RISK_FIELDS, {"account_id": account}, "B15-risk-" + symbol, sources,
             acquired_at=as_of, synthetic=False, source_uri="research://B15/declared-risk/" + symbol,
             text="Research assumption: 1% ex-post auction participation ceiling; no queue guarantee or market fact.")
        e = SourceBoundOpeningSimulation(paperlab_source=paperlab_source, account_id=account,
              calendar=["2026-11-04", day, "2026-11-06"], start_at=as_of, capital=100000,
              rules={}, fees={}, risk=risk, clock_contract=clock, evidence_sources=sources,
              classification=OBSERVED_REPLAY)
        intent = {"id": "admission-only-" + symbol, "snapshot_id": "B14-finite-quote-slice",
                  "judgment": {"statement": "Admission-only input probe; no investment judgment or order recommendation."},
                  "target_version": "B15-no-fill-probe", "symbol": symbol, "target_quantity": 100,
                  "decision_ready_at": as_of, "valid_until": "2026-11-06T09:26:00+08:00",
                  "limit_price": 1.0, "rule_version": "MISSING", "fee_version": "MISSING",
                  "risk_version": risk["version"], "execution_model": AUCTION_MODEL}
        plan = e.register_intent(intent)
        candidate = deepcopy(row["consumer_candidate"])
        candidate.update(event_at=None, quote_at=row["quote_at"], acquired_at=row["acquired_at"])
        result = e.execute_open(day, [candidate], [], as_of=as_of)
        rows.append({"symbol": symbol, "raw_source_id": row["source_id"], "raw_quote_at": row["quote_at"],
                     "raw_acquired_at": row["acquired_at"], "raw_opening_event_at": None,
                     "plan": plan, "admission": result, "native_executions": e.state()["executions"],
                     "readiness_input": {"account_id": account, "calendar": e.config["calendar"],
                         "start_at": as_of, "capital": 100000, "rules": {}, "fees": {}, "risk": risk,
                         "clock_contract": clock, "evidence_sources": sources,
                         "classification": OBSERVED_REPLAY, "intent": intent, "session": day,
                         "quotes": [candidate], "capacities": [], "as_of": as_of,
                         "probe_limit_price_is_research_placeholder": True}})
    return {"kind": "ACTUAL_EVIDENCE_ADMISSION_ONLY", "as_of": as_of, "artifacts": artifacts,
            "rows": rows, "market_refreshes": 0, "filled_quantity": 0,
            "scope": "Isolated admission probes; current B14 records contain no auction print, no brokerage order, no return measurement."}


def build_demo(paperlab_source, evidence_dir=None):
    v = synthetic_opening_inputs()
    e = engine(v, paperlab_source)
    plan = e.register_intent(v["intent"])
    before = e.state()
    waiting = e.execute_open(v["session"], v["quotes"], v["capacities"], as_of=v["session"] + "T09:25:30+08:00")
    fill = e.execute_open(v["session"], v["quotes"], v["capacities"], as_of=v["as_of"])
    restored = SourceBoundOpeningSimulation.from_checkpoint(e.checkpoint(), paperlab_source=paperlab_source)
    replay = restored.execute_open(v["session"], v["quotes"], v["capacities"], as_of=v["as_of"])
    late = deepcopy(v)
    late["intent"].update(decision_ready_at=v["session"] + "T09:26:00+08:00", valid_until="2026-11-05T09:26:00+08:00")
    late_plan = engine(late, paperlab_source).register_intent(late["intent"])
    old = build_v1_demo(paperlab_source)
    summary = [{"scenario": row["scenario"], "filled_quantity": row["opening_result"]["results"][0]["filled_quantity"],
                "fees": row["opening_result"]["account"]["execution_fees"], "nav": row["opening_result"]["account"]["totalValue"]}
               for row in old["paired_pressure"]["scenarios"]]
    result = {"kind": CLASSIFICATION, "model": AUCTION_MODEL, "inputs": v, "plan_0924": plan,
              "plan_0926": late_plan, "before": before, "before_acquisition": waiting,
              "after_acquisition": fill, "checkpoint_replay": replay, "v1_compatibility": summary,
              "scope": "Synthetic mechanism evidence only; no trading effectiveness or realized return claim."}
    if evidence_dir:
        result["actual_evidence_admission"] = actual_admission(evidence_dir, paperlab_source,
            as_of=datetime.now(timezone.utc).isoformat())
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paperlab-source", required=True, type=Path)
    parser.add_argument("--evidence-dir", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = build_demo(args.paperlab_source, args.evidence_dir)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "demo.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    if "actual_evidence_admission" in result:
        actual = result["actual_evidence_admission"]
        (args.output / "actual-readiness-inputs.json").write_text(json.dumps(
            {"as_of": actual["as_of"], "artifacts": actual["artifacts"],
             "inputs": [r["readiness_input"] for r in actual["rows"]]}, ensure_ascii=False, indent=2), encoding="utf-8")
        (args.output / "actual-admission.json").write_text(json.dumps(
            {**actual, "rows": [{k: v for k, v in r.items() if k != "readiness_input"} for r in actual["rows"]]},
            ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {"model": AUCTION_MODEL, "synthetic_filled": result["after_acquisition"]["results"][0]["filled_quantity"],
               "synthetic_event_at": result["after_acquisition"]["results"][0]["simulated_execution_at"],
               "synthetic_processed_at": result["after_acquisition"]["results"][0]["observed_result_at"],
               "v1_compatibility": result["v1_compatibility"],
               "actual": [{"symbol": r["symbol"], "status": r["admission"]["status"],
                            "gaps": r["admission"]["gaps"], "executions": r["native_executions"]}
                          for r in result.get("actual_evidence_admission", {}).get("rows", [])]}
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "actual"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
