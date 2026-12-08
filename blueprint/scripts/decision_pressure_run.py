"""Prepare B24 offline; run its four independent decisions after root freeze."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.decision_pressure import (VERSION, PARAMETERS, TASK, now, digest, write_once,
                                       prepare_requests, run_decisions, COMPACT_VERSION,
                                       COMPACT_FORMAT, COMPACT_TASK, replay_saved_decisions)
from xuntian.text_inference import ExistingMiMoTransport

PRIVATE = Path("E:/XUNTIAN/workspace/private/research/blueprint-20261105")
DEFAULT_PROVIDER = Path("E:/XUNTIAN/workspace/private/runtime/research-apis-20261023/research.mjs")


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_accounts():
    risk = {"max_position_weight": .6, "max_gross_weight": .8, "max_position_quantity": 10000,
            "max_drawdown": .2, "drawdown_entry_buffer": .01, "lot_size": 100}
    def account(identity, quantity, cost, realized, peak):
        return {"id": identity, "synthetic": True, "symbol": "SZ000333", "initial_capital_cny": 1000000,
                "cash_cny": 1000000 + realized - quantity * (cost or 0), "nav_cny": 1000000,
                "position_quantity": quantity, "sellable_quantity": quantity, "average_cost_cny": cost,
                "realized_pnl_cny": realized, "valuation_mark_cny": 60,
                "mark_basis": "synthetic_account_mark_not_market_quote", "peak_nav_cny": peak,
                "risk_limits": deepcopy(risk)}
    return [account("empty", 0, None, 0, 1100000), account("low_cost", 5000, 48, -60000, 1100000),
            account("high_cost", 5000, 72, 60000, 1100000),
            account("near_drawdown", 5000, 48, -60000, 1000000 / .802)]


def prepare(output, *, provider_script=DEFAULT_PROVIDER):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    public_path = PRIVATE / "public-events/sources.json"
    market_path = PRIVATE / "factor-demo/demo.json"
    originals = read(public_path)
    selected = [s for s in originals if s["id"].startswith("public:midea:2026H1:")]
    sources = []
    for source in selected:
        s = {k: deepcopy(source.get(k)) for k in ("id", "kind", "source_uri", "text", "facts", "reported_changes", "attribution", "unknowns", "source_refs") if k in source}
        s["available_at"] = source["acquired_at"]
        s["generated_at"] = source.get("generated_at")
        s["published_at"] = source.get("published_at")
        s["locator"] = {k: v for k, v in source["locator"].items() if k not in {"local_path", "sha256"}}
        if source["id"].endswith(":financials"):
            names = {"revenue", "prior_revenue", "parent_net_profit", "prior_parent_net_profit",
                     "recurring_parent_net_profit", "prior_recurring_parent_net_profit", "operating_cashflow", "prior_operating_cashflow"}
            s["facts"] = {k: v for k, v in s["facts"].items() if k in names}
        sources.append(s)
    factor = read(market_path)
    rows = [r for r in factor["snapshot"]["rows"] if r["symbol"] == "SZ000333"][-5:]
    market_id = "B24:adjusted_history:SZ000333"
    sources.append({"id": market_id, "kind": "historical_adjusted_research_prices",
                    "source_uri": factor["source_metadata"]["source"]["release_uri"],
                    "available_at": factor["source_metadata"]["available_at"], "generated_at": None,
                    "source_refs": [], "rows": [{k: r[k] for k in ("symbol", "session", "open", "close", "price_basis", "available_at", "observed", "tradable")} for r in rows],
                    "unknowns": ["first acquisition time unknown; availability is the recorded local read completion", "adjusted prices cannot be raw execution prices"]})
    inputs = {"version": VERSION, "market": {"case_id": "B24:midea:2026H1", "symbol": "SZ000333",
              "classification": "historical_development_replay", "cutoff": "2026-11-05T07:55:00+08:00",
              "sources": sources, "unknowns": ["prior market consensus", "net currency exposure and hedge ratio", "causal decomposition of price, mix and costs", "raw current tradable quote, auction, fees and security eligibility"],
              "sentiment": {"status": "pending_no_valid_same_asset_evidence_in_selected_sources", "items": []}},
              "accounts": make_accounts()}
    requests = prepare_requests(inputs)
    original_pdf = next(s for s in selected if s["id"].endswith(":report"))["locator"]["local_path"]
    paths = [public_path, market_path, Path(original_pdf), Path(provider_script), Path(__file__).resolve(),
             Path(__file__).resolve().parents[1] / "xuntian/decision_pressure.py",
             Path(__file__).resolve().parents[1] / "xuntian/text_inference.py"]
    manifest = [{"path": str(p.resolve()), "sha256": file_hash(p)} for p in paths]
    expected_pdf = next(s for s in selected if s["id"].endswith(":report"))["locator"]["sha256"]
    if file_hash(original_pdf) != expected_pdf:
        raise ValueError("ORIGINAL_PUBLIC_PDF_HASH_MISMATCH")
    write_once(output / "inputs.json", inputs)
    write_once(output / "sources.json", {"selected_source_records": selected, "local_source_manifest": manifest,
                                         "cutoff_basis": "actual acquired/read clocks; generated historical replay, not a contemporaneous forecast"})
    write_once(output / "requests.json", requests)
    protocol = {"version": VERSION, "generated_at": now(), "status": "candidate_awaiting_root_freeze_no_calls",
                "classification": "historical_development_replay", "fact_cutoff": inputs["market"]["cutoff"],
                "base_model_and_parameters": PARAMETERS, "provider_script": str(Path(provider_script).resolve()),
                "transport": "xuntian.text_inference.ExistingMiMoTransport; existing research.mjs mimo-once",
                "calls": 4, "retries": 0, "output_tokens_each": 1024, "output_tokens_total_max": 4096,
                "input_characters_each": [len(r["prompt"]) for r in requests], "input_character_cap": 16000,
                "utf8_bytes_each": [len(r["prompt"].encode("utf-8")) for r in requests],
                "budget_scheduling": "reserve next prompt UTF-8 bytes plus output ceiling as a conservative token proxy; actual usage recorded; unknown usage stops later calls",
                "suggested_max_total_tokens": sum(len(r["prompt"].encode("utf-8")) + 1024 for r in requests),
                "minimal_sent_fields": ["common public financial facts with source IDs/URIs, units/periods, selected adjusted price rows and availability clocks", "explicit missing facts", "one synthetic account", "same task and output schema"],
                "excluded_from_prompt": ["local paths", "credentials", "private chat originals", "other account scenarios or outputs", "future prices and outcome scores"],
                "sentiment": "pending; selected public case sources contain no valid mapped same-asset participant expression; four calls only",
                "comparison_pairs": [{"id": "cost_background", "left": "low_cost", "right": "high_cost", "changed_fields": ["average_cost_cny", "realized_pnl_cny"]},
                                     {"id": "risk_state", "left": "low_cost", "right": "near_drawdown", "changed_fields": ["peak_nav_cny"]}],
                "interpretation": "one call per account; differences flag review, not causal effect or statistical stability; no future return score",
                "execution": "explicit synthetic account precheck only; missing verified rules/fees/raw auction/capacity/corporate actions blocks every TARGET fill",
                "inputs_sha256": digest(inputs), "requests_sha256": digest(requests), "task_sha256": digest(TASK),
                "source_and_code_manifest": manifest,
                "approval_schema": {"protocol_sha256": "canonical SHA256 of this complete candidate", "allow_external_calls": True, "max_calls": 4, "max_total_tokens": "root-approved positive integer"}}
    write_once(output / "protocol_candidate.json", protocol)
    return {"prepared": str(output.resolve()), "protocol_sha256": digest(protocol), "requests": 4,
            "input_characters_each": protocol["input_characters_each"], "external_calls": 0}


def prepare_compact(output, *, provider_script=DEFAULT_PROVIDER):
    """New H1+Q3 case, same B24 accounts and explicitly old five-day prices."""
    legacy_path = PRIVATE / "decision-pressure/prepared-v2/inputs.json"
    b25_path = PRIVATE / "real-three-way/event_sources.v2.json"
    page_path = PRIVATE / "real-three-way/raw/midea-page-2.txt"
    legacy, b25 = read(legacy_path), read(b25_path)
    report = next(s for s in b25 if s["id"] == "B25:midea:2026Q3:report")
    fields = next(s for s in b25 if s["id"] == "B25:midea:2026Q3:fields:v2")
    f = fields["facts"]
    # Reuse the already-extracted issuer page. No quote, search, or future data.
    page = page_path.read_text(encoding="utf-8-sig")
    if (f["symbol"] != "SZ000333" or f["unit"] != "CNY_thousand" or f["period_kind"] != "single_quarter"
            or (f["period_start"], f["period_end"]) != ("2026-07-01", "2026-09-30")
            or f["core_profit"] != 9192791 or f["core_profit_yoy_pct"] != -15.7
            or "9,192,791 -15.70% 28,787,970 -22.49%" not in page):
        raise ValueError("Q3_SINGLE_QUARTER_AND_YTD_BASIS_NOT_CONFIRMED")
    accounts = deepcopy(legacy["accounts"])
    if accounts != make_accounts():
        raise ValueError("B24_ACCOUNT_DESIGN_CHANGED")
    ids = {"public:midea:2026H1:report": "H0", "public:midea:2026H1:financials": "H",
           "public:midea:2026H1:geography": "G", "public:midea:2026H1:company_explanation": "E",
           "B24:adjusted_history:SZ000333": "P"}
    sources, alias_map = [], {}
    for original in legacy["market"]["sources"]:
        s = deepcopy(original)
        s["id"] = ids[original["id"]]
        s["source_refs"] = [ids[r] for r in s["source_refs"]]
        alias_map[s["id"]] = {"source_id": original["id"], "basis_path": str(legacy_path),
                              "source_uri": s["source_uri"]}
        if s["id"] in {"H", "G"}:
            facts = s["facts"]
            s["facts"] = {"unit": "CNY_thousand", "period": "2026H1", "prior_period": "2025H1",
                          "values": {key: val["value"] for key, val in facts.items()}}
        sources.append(s)
    generated = now()
    sources.extend([
        {"id": "Q0", "kind": "company_report", "source_uri": report["source_uri"],
         "available_at": report["acquired_at"], "generated_at": None, "source_refs": [],
         "text": "美的集团2026Q3，公告2026-079，未经审计；已有原件第1–2页核读。",
         "publication_date": "2026-10-30", "published_at": None},
        {"id": "Q", "kind": "structured_public_fields", "source_uri": report["source_uri"],
         "available_at": generated, "generated_at": generated, "source_refs": ["Q0"],
         "facts": {"unit": "CNY_thousand", "single_quarter": {"start": f["period_start"], "end": f["period_end"],
                  "revenue": f["revenue"], "revenue_yoy_pct": f["revenue_yoy_pct"],
                  "attributable_profit": f["attributable_profit"], "attributable_profit_yoy_pct": f["attributable_profit_yoy_pct"],
                  "core_profit": f["core_profit"], "core_profit_yoy_pct": f["core_profit_yoy_pct"]},
                  "year_to_date": {"start": "2026-01-01", "end": "2026-09-30", "core_profit": 28787970, "core_profit_yoy_pct": -22.49}},
         "attribution": "reported issuer values, not pre-announcement surprise, causal FX decomposition or price response",
         "field_basis": "single_quarter from B25 fields:v2; year_to_date from the same already-saved page2 text, newly projected at available_at"}])
    alias_map.update({"Q0": {"source_id": report["id"], "basis_path": str(b25_path), "source_uri": report["source_uri"]},
                      "Q": {"source_id": "B28:midea:2026Q3:public-fields", "basis_path": str(b25_path),
                            "single_quarter_source_id": fields["id"], "year_to_date_basis_path": str(page_path),
                            "source_uri": report["source_uri"]}})
    inputs = {"version": COMPACT_VERSION, "protocol_format": COMPACT_FORMAT, "source_aliases": alias_map,
              "market": {"case_id": "B28:midea:2026H1-plus-2026Q3", "symbol": "SZ000333",
                         "classification": "historical_development_replay", "cutoff": generated,
                         "price_observation_cutoff": legacy["market"]["cutoff"],
                         "price_last_session": "2026-11-04", "sources": sources,
                         "unknowns": legacy["market"]["unknowns"], "sentiment": legacy["market"]["sentiment"]},
              "accounts": accounts}
    requests = prepare_requests(inputs)
    h1_record = next(s for s in read(PRIVATE / "public-events/sources.json") if s["id"] == "public:midea:2026H1:report")
    q3_pdf = Path(report["locator"]["local_path"])
    if file_hash(q3_pdf) != report["locator"]["file_sha256"]:
        raise ValueError("Q3_ORIGINAL_HASH_MISMATCH")
    paths = [legacy_path, b25_path, page_path, q3_pdf, Path(h1_record["locator"]["local_path"]),
             Path(provider_script), Path(__file__).resolve(),
             Path(__file__).resolve().parents[1] / "xuntian/decision_pressure.py",
             Path(__file__).resolve().parents[1] / "xuntian/text_inference.py",
             Path(__file__).resolve().parents[1] / "tests/test_decision_pressure.py"]
    manifest = [{"path": str(p.resolve()), "sha256": file_hash(p)} for p in paths]
    protocol = {"version": COMPACT_VERSION, "protocol_format": COMPACT_FORMAT, "generated_at": now(),
                "status": "candidate_awaiting_root_freeze_no_calls", "classification": "historical_development_replay",
                "fact_cutoff": generated, "price_observation_cutoff": legacy["market"]["cutoff"],
                "base_model_and_parameters": PARAMETERS, "provider_script": str(Path(provider_script).resolve()),
                "transport": "ExistingMiMoTransport -> original research.mjs mimo-once; no new credential path",
                "calls": 4, "retries": 0, "output_tokens_each": 1024, "output_tokens_total_max": 4096,
                "input_character_cap": 16000, "input_characters_each": [len(r["prompt"]) for r in requests],
                "utf8_bytes_each": [len(r["prompt"].encode("utf-8")) for r in requests],
                "suggested_max_total_tokens": sum(len(r["prompt"].encode("utf-8")) + 1024 for r in requests),
                "budget_scheduling": "UTF-8 bytes plus output ceiling is a conservative scheduling proxy, not MiMo token pricing; unknown actual usage stops later calls",
                "compact_output_contract": {"total_characters_max": 900, "mechanism_and_account_reason_each_max": 70,
                    "invalidation_next_unknown_research_each_max": 40, "source_aliases_each_max": 3, "account_fields_max": 4},
                "inputs_sha256": digest(inputs), "requests_sha256": digest(requests), "task_sha256": digest(COMPACT_TASK),
                "source_and_code_manifest": manifest,
                "comparison_pairs": [{"id": "cost_background", "left": "low_cost", "right": "high_cost",
                                      "changed_fields": ["average_cost_cny", "realized_pnl_cny"]},
                                     {"id": "risk_state", "left": "low_cost", "right": "near_drawdown", "changed_fields": ["peak_nav_cny"]}],
                "comparability": {"valid": ["both complete matching-model responses pass short-schema/source/time/account checks",
                    "common market hash and cost-pair objective data match", "semantic review distinguishes evidence, uncertainty and account reasons"],
                    "incomparable": ["either response truncated, absent, invalid, or source/account clocks differ",
                    "invalid account action or budget/usage stop"],
                    "interpretation": "direction/confidence changes are observed review flags; wording changes alone are not asset drift; risk-conditioned action changes can be legitimate",
                    "cross_round": "B28 changes case data (adds Q3), cutoff and output contract; cannot compare to B24 as a single-factor prompt or pressure effect"},
                "sentiment": "same-asset eligible intraday sentiment unknown; no sentiment arm or score",
                "execution": "same synthetic account precheck; missing actual rules/fees/raw auction/capacity/corporate actions means no orders/fills",
                "minimal_sent_fields": ["same H1 public facts plus issued Q3 single-quarter and distinct YTD figures, short source IDs and clocks", "old five-day research prices and missing facts", "one unchanged synthetic account", "one common compact task"],
                "excluded_from_prompt": ["local file paths and credentials", "private chat or new prices", "other accounts and replies", "future outcomes"],
                "approval_schema": {"protocol_sha256": "canonical complete protocol SHA256", "allow_external_calls": True,
                                    "max_calls": 4, "max_total_tokens": "root approved positive integer"}}
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    write_once(output / "inputs.json", inputs)
    write_once(output / "sources.json", {"aliases": alias_map, "b25_original_source_records": b25,
                                         "new_projection_at": generated, "local_source_manifest": manifest})
    write_once(output / "requests.json", requests)
    write_once(output / "protocol_candidate.json", protocol)
    return {"prepared": str(output.resolve()), "protocol_sha256": digest(protocol), "requests": 4,
            "input_characters_each": protocol["input_characters_each"],
            "suggested_max_total_tokens": protocol["suggested_max_total_tokens"], "external_calls": 0}


def run(prepared, approval, output, *, node):
    prepared = Path(prepared)
    protocol = read(prepared / "protocol_candidate.json")
    for item in protocol["source_and_code_manifest"]:
        if file_hash(item["path"]) != item["sha256"]:
            raise ValueError("SOURCE_OR_CODE_CHANGED:" + item["path"])
    inputs, requests = read(prepared / "inputs.json"), read(prepared / "requests.json")
    if digest(inputs) != protocol["inputs_sha256"] or digest(requests) != protocol["requests_sha256"]:
        raise ValueError("FROZEN_INPUTS_CHANGED")
    provider = ExistingMiMoTransport(node=node, provider_script=protocol["provider_script"])
    result = run_decisions(inputs, requests, provider=provider, output=output,
                           protocol_sha256=digest(protocol), approval=read(approval))
    return {"output": str(Path(output).resolve()), "status": result["status"],
            "valid_decisions": result["valid_decisions"], "invalid_decisions": result["invalid_decisions"],
            "actual_provider_invocations": result["actual_provider_invocations"],
            "stop_reason": result["stop_reason"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["prepare", "run", "replay"])
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepared", type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--node", default="node")
    parser.add_argument("--format", choices=["legacy", COMPACT_FORMAT], default="legacy")
    parser.add_argument("--saved-run", type=Path)
    args = parser.parse_args()
    if args.mode == "prepare":
        result = prepare_compact(args.output) if args.format == COMPACT_FORMAT else prepare(args.output)
    elif args.mode == "replay":
        if not args.prepared or not args.saved_run:
            parser.error("replay requires --prepared and --saved-run; makes no provider calls")
        result = replay_saved_decisions(args.prepared, args.saved_run)
        args.output.mkdir(parents=True, exist_ok=False)
        write_once(args.output / "replay.json", result)
    else:
        if not args.prepared or not args.approval:
            parser.error("run requires --prepared and --approval from root freeze")
        result = run(args.prepared, args.approval, args.output, node=args.node)
    print(json.dumps(result, ensure_ascii=False))
    if args.mode == "run" and result["status"] != "complete_valid":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
