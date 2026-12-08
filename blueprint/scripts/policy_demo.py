"""Run synthetic clocked policy trajectories through the existing native ledger."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import importlib.metadata
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.simulation_demo import synthetic_inputs
from xuntian.policy import PolicyEpisode, compare_policies, make_gym_env
from xuntian.simulation import ResearchSimulation


def synthetic_episode_inputs(paperlab_source):
    base = synthetic_inputs()
    symbol = base["symbol"]
    decisions = ["2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
    sessions = ["2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10"]
    prices = [10.0, 10.5, 10.2, 9.0, 9.5]
    scores = [None, 1.0, 0.0, -1.0, -1.0]
    # Frozen artificial order terms, independent of the later opening prints.
    limits = [11.0, 11.0, 9.0, 9.0, 9.0]
    version_at = "2026-11-03T10:00:00+08:00"
    versions = {name: {"id": identity, "version": version, "generated_at": version_at, "available_at": version_at}
                for name, identity, version in (("features", "synthetic-numeric-schema", "features-v1"),
                                                ("model", "deterministic-rule-no-trained-weights", "fixed-untrained-v1"),
                                                ("prompt", "structured-input-no-llm-call", "no-prompt-v1"),
                                                ("policy", "feature-gate", "feature-gate-v1"))}
    reward = {"version": "net-native-nav-v1", "generated_at": version_at, "available_at": version_at,
              "scale": 1.0, "drawdown_increase_coefficient": 0.0, "rejection_penalty_cny": 0.0}
    template = base["rules"][symbol][sessions[0]]
    base["rules"][symbol] = {d: {**template, "session": d, "effective_to": sessions[-1]} for d in sessions}
    for group in ("fees", "risk"):
        base[group]["effective_to"] = sessions[-1]
    calendar = ["2026-11-02", *decisions, sessions[-1]]
    engine = ResearchSimulation(paperlab_source=paperlab_source, account_id="synthetic-policy-common-start",
                                calendar=calendar, start_at=decisions[0] + "T16:00:00+08:00", capital=100000,
                                rules=base["rules"], fees=base["fees"], risk=base["risk"])
    frames = []
    for i, (decision, session, price, score) in enumerate(zip(decisions, sessions, prices, scores)):
        cutoff = decision + "T16:00:00+08:00"
        source = {"id": f"synthetic-source-{i}", "available_at": decision + "T15:30:00+08:00", "generated_at": None}
        record = {"id": f"score-{i}", "name": "factor_score", "kind": "factor", "value": score,
                  "version": "features-v1", "generated_at": decision + "T15:40:00+08:00",
                  "available_at": decision + "T15:40:00+08:00", "evidence_available_at": source["available_at"],
                  "source_refs": [source["id"]]}
        records = [record]
        if i == 1:
            # The declared old clock cannot override the later original source.
            records.append({**record, "id": "late-news", "name": "news_score", "kind": "news", "value": -1,
                            "source_refs": ["late-news-source"]})
        if i >= 2:
            records.append({**record, "id": f"sentiment-{i}", "name": "sentiment", "kind": "sentiment", "value": 0})
        evidence = [source, {"id": "late-news-source", "available_at": "2026-11-04T17:00:00+08:00", "generated_at": None}]
        records.append({**record, "id": f"late-reflection-{i}", "name": "reflection_score", "kind": "reflection", "value": 1,
                        "generated_at": session + "T10:00:00+08:00"})
        records.append({**record, "id": f"pending-label-{i}", "name": "label_feedback", "kind": "label", "value": 0.2,
                        "status": "pending", "mature_at": "2026-11-16T15:10:00+08:00"})
        quotes = [{**base["quotes"][0], "session": session, "open": price,
                   "observed_at": session + "T09:30:00+08:00", "available_at": session + "T09:30:00+08:00"}]
        caps = [{**base["capacities"][0], "session": session, "effective_to": sessions[-1]}]
        actions = {symbol: {"version": "synthetic-clear-actions-v1", "source_refs": ["synthetic://no-actions"],
                            "available_at": session + "T09:00:00+08:00", "status": "NO_ACTIONS_VERIFIED",
                            "from_session": decisions[0], "through_session": session}}
        frames.append({"id": f"synthetic-transition-{i}", "snapshot_id": f"synthetic-market-{decision}",
                       "cutoff": cutoff, "generated_at": decision + "T16:00:01+08:00",
                       "features": records, "evidence": evidence,
                       "intent_terms": {"valid_until": session + "T09:31:00+08:00", "limit_price": limits[i],
                                        "rule_version": template["version"], "fee_version": base["fees"]["version"],
                                        "risk_version": base["risk"]["version"]},
                       "execution": {"session": session, "quotes": quotes, "capacities": caps,
                                     "as_of": session + "T09:30:01+08:00", "corporate_actions": actions}})
    policies = [{"id": "feature-gate", "kind": "feature_gate", "version": "feature-gate-v1", "feature": "factor_score", "target_quantity": 1000},
                {"id": "cash", "kind": "cash", "version": "cash-v1"},
                {"id": "fixed-target", "kind": "fixed_target", "version": "fixed-target-v1", "target_quantity": 1000}]
    for policy in policies:
        policy.update(generated_at=version_at, available_at=version_at)
    return {"initial_checkpoint": engine.checkpoint(), "frames": frames, "versions": versions,
            "feature_names": ["factor_score", "sentiment", "news_score", "reflection_score", "label_feedback"],
            "reward_config": reward, "symbol": symbol, "policies": policies}


def build_demo(paperlab_source, *, with_gym=False):
    values = synthetic_episode_inputs(paperlab_source)
    comparison = compare_policies(paperlab_source=paperlab_source, **values)
    result = {"kind": "synthetic_policy_mechanism_demo", "exported_at": datetime.now(timezone.utc).isoformat(),
              "inputs": values, "comparison": comparison,
              "training": {"started": False, "historical_training": "awaiting_point_in_time_data",
                           "independent_evaluation": "awaiting_qualified_new_data", "model_weights_updated": False},
              "gym": {"status": "not_requested"}}
    if with_gym:
        episode = PolicyEpisode(paperlab_source=paperlab_source, **{k: v for k, v in values.items() if k != "policies"})
        gym = make_gym_env(episode, target_quantities=(0, 1000))
        observation, info = gym.reset(seed=0)
        records = []
        for action in (0, 2, 0, 1, 1):
            observation, reward, terminated, truncated, info = gym.step(action)
            records.append({"action": action, "reward": reward, "terminated": terminated, "truncated": truncated,
                            "reward_valid": info["reward_valid"], "observation_in_space": gym.observation_space.contains(observation),
                            "native_nav": info["transition"]["account_after"]["totalValue"]})
        result["gym"] = {"status": "ran_actual_gym_steps_with_native_book", "gymnasium_version": importlib.metadata.version("gymnasium"),
                         "steps": records, "trajectory": episode.trajectory(), "training_started": False}
        gym.close()
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paperlab-source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gym", action="store_true")
    parser.add_argument("--gym-site-packages", type=Path, help="reuse an existing environment for this process only")
    args = parser.parse_args()
    if args.gym_site_packages:
        sys.path.append(str(args.gym_site_packages.resolve()))
    report = build_demo(args.paperlab_source, with_gym=args.gym)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "demo.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = {"classification": report["comparison"]["classification"],
               "comparable": report["comparison"]["comparable_complete_horizon"],
               "policies": [{"policy": p["policy"]["id"], "steps": p["trajectory"]["steps"],
                             "total_reward": p["trajectory"]["total_reward"],
                             "final_nav": p["trajectory"]["native_account"]["totalValue"],
                             "fees": p["trajectory"]["native_account"]["execution_fees"],
                             "terminal_positions": p["trajectory"]["native_account"]["positions"]}
                            for p in report["comparison"]["policies"]], "gym_status": report["gym"]["status"],
               "training_started": False}
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
