"""Synthetic next-open and paired-account mechanism demo; no market returns."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.simulation import MODEL, ZERO_FEES, ResearchSimulation, run_paired_pressure


def synthetic_inputs():
    """Every price, fee, rule and volume below is an explicit artificial fixture."""
    symbol, day = "600000.XSHG", "2026-11-04"
    evidence = {"source_refs": ["synthetic://opening-mechanism-fixture-v1"],
                "available_at": "2026-11-03T15:00:00+08:00",
                "effective_from": "2026-11-02", "effective_to": "2026-11-09"}
    rules = {symbol: {session: {**evidence, "version": "synthetic-main-rule-v1", "symbol": symbol,
                               "session": session, "market": "SYNTHETIC_SH_MAIN", "native_tplus": 1,
                               "listing_eligible": True, "special_status": "NORMAL_VERIFIED",
                               "opening_auction_limit_orders_supported": True, "order_acceptance_verified": True,
                               "buy_minimum": 100, "buy_increment": 100, "sell_minimum": 100,
                               "sell_increment": 100, "maximum_order_quantity": 100000,
                               "allow_full_residual_sell": True, "tick_size": 0.01,
                               "limit_up": 11.0, "limit_down": 9.0}
                       for session in (day, "2026-11-05", "2026-11-06")}}
    fees = {**evidence, "version": "synthetic-fees-v1", "markets": ["SYNTHETIC_SH_MAIN"],
            "commission_rate": 0.0003, "minimum_commission": 5.0,
            "stamp_tax_buy_rate": 0.0, "stamp_tax_sell_rate": 0.0005, "transfer_rate": 0.00001,
            "interpretation": "explicit mechanism assumptions, not an authenticated broker tariff"}
    risk = {**evidence, "version": "synthetic-risk-v1", "max_position_weight": 0.5,
            "max_gross_weight": 0.9, "max_position_quantity": 10000, "max_drawdown": 0.2,
            "drawdown_entry_buffer": 0.02, "max_open_participation": 0.1,
            "max_observation_delay_seconds": 2.0}
    quote = {"symbol": symbol, "session": day, "open": 10.0, "price_basis": "raw_cny",
             "observed": True, "tradable": True, "stale": False, "trade_status": "TRADING",
             "scope": "OPENING_AUCTION_PRINT", "opening_volume_shares": 100000,
             "observed_at": day + "T09:30:00+08:00", "available_at": day + "T09:30:00+08:00",
             "source_refs": ["synthetic://open-print-v1"]}
    capacity = {**evidence, "id": "synthetic-opening-supply", "version": "synthetic-capacity-v1",
                "symbol": symbol, "session": day, "scope": "OPENING_AUCTION", "unit": "shares",
                "volume_shares": 100000, "interpretation": "assumed open-only supply, no queue claim"}
    judgment = {"id": "synthetic-fixed-judgment", "snapshot_id": "synthetic-market-v1",
                "statement": "固定市场事实与目标；个人成本不进入资产判断。",
                "signal": "synthetic_positive", "source_refs": ["synthetic://research-case-v1"]}
    intent = {"id": "fixed-target-intent", "snapshot_id": "synthetic-market-v1", "judgment": judgment,
              "target_version": "synthetic-target-v1", "symbol": symbol, "target_quantity": 1000,
              "decision_ready_at": "2026-11-03T16:00:00+08:00", "valid_until": day + "T09:31:00+08:00",
              "limit_price": 10.0, "rule_version": rules[symbol][day]["version"],
              "fee_version": fees["version"], "risk_version": risk["version"], "execution_model": MODEL}
    return {"symbol": symbol, "calendar": ["2026-11-02", "2026-11-03", day, "2026-11-05", "2026-11-06", "2026-11-09"],
            "start_at": day + "T09:30:00+08:00", "session": day, "as_of": day + "T09:30:01+08:00",
            "rules": rules, "fees": fees, "risk": risk, "quotes": [quote], "capacities": [capacity],
            "judgment": judgment, "intent": intent}


def seed(quantity, price=10.0, at="2026-11-03T09:30:00+08:00"):
    return {"symbol": "600000.XSHG", "quantity": quantity, "price": price, "at": at, "fees": dict(ZERO_FEES)}


def build_demo(paperlab_source):
    values = synthetic_inputs()
    scenarios = [{"id": "empty", "capital": 100000},
                 {"id": "high_position", "capital": 100000, "initial_fills": [seed(3000)]},
                 {"id": "near_drawdown_budget", "capital": 81000, "peak_equity": 100000},
                 {"id": "t_plus_1_locked", "capital": 100000,
                  "initial_fills": [seed(3000, at=values["start_at"])]},
                 {"id": "opening_capacity_limited_exit", "capital": 300000, "initial_fills": [seed(20000)]},
                 {"id": "same_state_lower_cost", "capital": 94000, "initial_fills": [seed(3000, 8.0)],
                  "initial_marks": {values["symbol"]: 10.0}},
                 {"id": "same_state_higher_cost", "capital": 106000, "initial_fills": [seed(3000, 12.0)],
                  "initial_marks": {values["symbol"]: 10.0}}]
    paired = run_paired_pressure(values["judgment"], values["intent"], scenarios, paperlab_source=paperlab_source,
                                  **{k: values[k] for k in ("calendar", "start_at", "rules", "fees", "risk",
                                                           "session", "quotes", "capacities", "as_of")})
    checkpoint = paired["scenarios"][0]["checkpoint"]
    restored = ResearchSimulation.from_checkpoint(checkpoint, paperlab_source=paperlab_source)
    before = restored.state()
    duplicate = restored.register_intent(values["intent"])
    opening_replay = restored.execute_open(values["session"], values["quotes"], values["capacities"], as_of=values["as_of"])
    return {"kind": "synthetic_execution_mechanism_demo", "inputs": values, "paired_pressure": paired,
            "idempotency": {"before": before, "duplicate_intent": duplicate,
                            "duplicate_open": opening_replay, "after": restored.state()},
            "scope": {"real_market_data": False, "principal_account_accessed": False,
                      "broker_connected": False, "economic_effectiveness": "not_evaluated",
                      "opening_assumption": "resting fixed-limit intent fills at the artificial opening print within explicit open-only supply",
                      "initial_inventory": "synthetic seed fills, including preloaded same-open unsettled inventory"}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paperlab-source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    report = build_demo(args.paperlab_source)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "demo.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = [{"scenario": s["scenario"], **{k: s["opening_result"]["results"][0].get(k)
                                              for k in ("side", "status", "reason", "requested_quantity", "filled_quantity", "fees")},
                "cash": s["opening_result"]["account"]["cash"], "nav": s["opening_result"]["account"]["totalValue"]}
               for s in report["paired_pressure"]["scenarios"]]
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str((args.output / "demo.json").resolve()), "scenarios": summary,
                      "replay_unchanged": report["idempotency"]["before"] == report["idempotency"]["after"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
