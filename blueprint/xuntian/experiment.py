"""Comparable signal branches, next-open research labels and purged splits.

There is deliberately no simulated account or execution-return calculation.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math

from .factors import compute_factors
from .market import (index_rows, next_planned_session, price_problem, session_at,
                     timestamp, validate_calendar)


SIGNAL_RULE = {
    "version": "event-gate-v1",
    "event_only": "arithmetic mean of visible applicable structured event scores in [-1,1]",
    "combined": "factor score if known event mean >= 0; otherwise no signal",
    "negative_event": "combined withheld; event_only preserves negative research score",
    "unknown_event": "null, never neutral zero; combined withheld",
    "missing_factor": "factor_only and combined withheld",
    "execution": "signals_only; next-open matching is not connected",
}


def run_three_way(snapshot: dict, event_signals: list[dict] | None = None, *,
                  generated_at: str | None = None, decision_ready_at: str | None = None) -> dict:
    """Produce factor_only/event_only/combined on one frozen input and budget.

    Structured events require symbol, score, source_refs and available_at.
    event_id groups symbol annotations of the same event; source_group_ids names
    original/repost lineages (defaults to source_refs when no lineage is given).
    Optional applicable=False keeps a known observation out of its stated scope.
    An unavailable or absent observation leaves event state unknown. Text is never
    converted to a score here. Negative scores are research signals, not shorts.
    """
    generated_at = generated_at or datetime.now(timezone.utc).isoformat()
    generated = timestamp(generated_at)
    cutoff = timestamp(snapshot["cutoff"])
    if generated < cutoff:
        raise ValueError("signal generation cannot precede snapshot cutoff")
    ready_times = [snapshot["cutoff"], generated_at]
    if decision_ready_at is not None:
        ready_times.append(decision_ready_at)
    ready = max(ready_times, key=timestamp)
    factors = compute_factors(snapshot)
    factor_map = {r["symbol"]: r for r in factors["rows"]}
    eligibility = {r["symbol"]: r for r in snapshot["eligibility"]}
    visible = {symbol: [] for symbol in snapshot["universe"]}
    exclusions = []
    for event in event_signals or []:
        score = event.get("score")
        if (isinstance(score, bool) or not isinstance(score, (int, float))
                or not math.isfinite(score) or not -1 <= score <= 1):
            raise ValueError("structured event score must be finite and in [-1,1]")
        if not isinstance(event.get("source_refs"), list) or not event["source_refs"]:
            raise ValueError("structured event requires source_refs")
        if any(not isinstance(ref, str) or not ref.strip() for ref in event["source_refs"]):
            raise ValueError("source_refs must be nonempty source ID strings")
        if event.get("event_id") is not None and (not isinstance(event["event_id"], str) or not event["event_id"].strip()):
            raise ValueError("event_id must be a nonempty string")
        if "source_group_ids" in event and (not isinstance(event["source_group_ids"], list)
                or any(not isinstance(g, str) or not g.strip() for g in event["source_group_ids"])):
            raise ValueError("source_group_ids must be source lineage ID strings")
        at = event.get("available_at")
        symbol = event["symbol"]
        reason = None
        if at is None:
            reason = "unknown_event_availability"
        elif timestamp(at) > cutoff:
            reason = "event_after_cutoff"
        if event.get("generated_at") is not None and timestamp(event["generated_at"]) > cutoff:
            reason = "event_annotation_after_cutoff"
        if symbol not in visible:
            reason = "outside_universe"
        elif event.get("applicable", True) is not True:
            reason = "event_conditions_not_applicable"
        if reason:
            exclusions.append({"id": event.get("id"), "symbol": symbol, "reason": reason})
        else:
            visible[symbol].append(dict(event))
    branches = {name: [] for name in ("factor_only", "event_only", "combined")}
    for symbol in snapshot["universe"]:
        events = visible[symbol]
        event_score = math.fsum(e["score"] for e in events) / len(events) if events else None
        factor_score = factor_map[symbol]["factor_score"]
        market_ok = eligibility[symbol]["research_eligible"]
        for name in branches:
            score, status = None, "signal"
            if not market_ok:
                status = "market_ineligible"
            elif name == "factor_only":
                score = factor_score
                if score is None:
                    status = "missing_factor"
            elif event_score is None:
                status = "unknown_event"
            elif name == "event_only":
                score = event_score
            elif factor_score is None:
                status = "missing_factor"
            elif event_score < 0:
                status = "negative_event_gate"
            else:
                score = factor_score
            branches[name].append({"symbol": symbol, "score": score, "status": status,
                                   "event_state": "known" if events else "unknown",
                                   "event_score": event_score,
                                   "event_ids": list(dict.fromkeys(e.get("event_id") or e.get("id")
                                                                     for e in events if e.get("event_id") or e.get("id"))),
                                   "source_group_ids": list(dict.fromkeys(g for e in events
                                                                           for g in e.get("source_group_ids", e["source_refs"]))),
                                   "source_refs": list(dict.fromkeys(ref for e in events for ref in e["source_refs"])),
                                   "events": events if name != "factor_only" else []})
    common = {"snapshot_id": snapshot["id"], "cutoff": snapshot["cutoff"],
              "session": snapshot["session"], "availability_mode": snapshot["availability_mode"],
              "universe": list(snapshot["universe"]), "risk_budget": snapshot["risk_budget"],
              "generated_at": generated_at, "decision_ready_at": ready,
              "entry_session": next_planned_session(snapshot["calendar"], ready),
              "execution_semantics": "signals_only_next_open_consumer_pending"}
    return {"generated_at": generated_at, "common": common, "rule": dict(SIGNAL_RULE), "factors": factors,
            "branches": {name: {**common, "name": name, "rows": rows}
                         for name, rows in branches.items()}, "event_exclusions": exclusions}


def build_labels(rows: list[dict], calendar: list[str], *, symbols: list[str],
                 decision_ready_at: str, as_of: str, benchmark_symbol: str | None = None) -> dict:
    """Label fixed d open -> d+4 close, visible only once truly mature.

    Missing entry/endpoint prices never shift either session. Availability uses
    both consumed observations plus the planned endpoint close. Optional benchmark
    labels use exactly the same schedule and price basis, without filling gaps.
    """
    days = validate_calendar(calendar)
    indexed = index_rows(rows, days)
    now = timestamp(as_of)
    ready = timestamp(decision_ready_at)
    if now < ready:
        raise ValueError("evaluation as_of cannot precede decision readiness")
    entry = next_planned_session(days, decision_ready_at)
    start_index = days.index(entry) if entry else None
    endpoint = days[start_index + 4] if start_index is not None and start_index + 4 < len(days) else None

    def label(symbol):
        result = {"symbol": symbol, "decision_ready_at": decision_ready_at,
                  "entry_session": entry, "endpoint_session": endpoint,
                  "scheduled_close_at": session_at(endpoint).isoformat() if endpoint else None,
                  "mature_at": None, "status": "calendar_exhausted", "value": None,
                  "price_basis": None, "target": "d_open_to_d_plus_4_close"}
        if endpoint is None:
            return result
        open_row, close_row = indexed.get((symbol, entry)), indexed.get((symbol, endpoint))
        end_time = session_at(endpoint)
        if now < end_time:
            result["status"] = "pending"
            return result
        for row, field in ((open_row, "open"), (close_row, "close")):
            problem = price_problem(row, field)
            if problem:
                result["status"] = "unavailable"
                result["reason"] = f"{field}:{problem}"
                return result
        if open_row["price_basis"] != close_row["price_basis"]:
            result.update(status="unavailable", reason="mixed_price_basis")
            return result
        result["price_basis"] = open_row["price_basis"]
        if result["price_basis"] != "adjusted_research":
            result.update(status="unavailable", reason="label_requires_adjusted_research")
            return result
        if open_row.get("available_at") is None or close_row.get("available_at") is None:
            result.update(status="unknown_availability", reason="label_observation_availability_unknown")
            return result
        maturity = max(end_time, timestamp(open_row["available_at"]), timestamp(close_row["available_at"]))
        result["mature_at"] = maturity.isoformat()
        if maturity > now:
            result["status"] = "pending"
            return result
        result.update(status="matured", value=close_row["close"] / open_row["open"] - 1)
        return result

    benchmark = label(benchmark_symbol) if benchmark_symbol else None
    output = []
    for symbol in symbols:
        item = label(symbol)
        item["excess_value"] = None
        item["excess_mature_at"] = None
        if (benchmark and item["status"] == benchmark["status"] == "matured"
                and item["price_basis"] == benchmark["price_basis"]):
            item["excess_value"] = item["value"] - benchmark["value"]
            item["excess_mature_at"] = max(item["mature_at"], benchmark["mature_at"], key=timestamp)
        output.append(item)
    return {"decision_ready_at": decision_ready_at, "as_of": as_of,
            "entry_session": entry, "endpoint_session": endpoint,
            "benchmark": benchmark, "rows": output, "kind": "research_labels_not_account_returns"}


def purged_time_split(samples: list[dict], splits: list[dict], *, as_of: str,
                      label_field: str = "value") -> dict:
    """Assign [start,end) decisions and purge late labels and cross-set events.

    Each sample has id, decision_ready_at, label (from build_labels), and optional
    event_ids/source_group_ids. Shared groups touching two sets purge all affected
    members, rather than moving a later event into an earlier period.
    label_field='excess_value' additionally requires benchmark maturity.
    """
    if label_field not in {"value", "excess_value"}:
        raise ValueError("unsupported label field")
    now = timestamp(as_of)
    parsed, names = [], set()
    for split in splits:
        start, end = timestamp(split["start"]), timestamp(split["end"])
        if start >= end or split["name"] in names:
            raise ValueError("invalid split range or duplicate name")
        if parsed and start < parsed[-1][2]:
            raise ValueError("splits must be ordered without overlap")
        names.add(split["name"])
        parsed.append((split["name"], start, end))
    assigned, excluded, groups, ids = [], [], {}, set()
    for sample in samples:
        if sample["id"] in ids:
            raise ValueError("duplicate sample id")
        ids.add(sample["id"])
        decision = timestamp(sample["decision_ready_at"])
        target = next(((n, end) for n, start, end in parsed if start <= decision < end), None)
        group_keys = (["event:" + g for g in sample.get("event_ids", [])]
                      + ["source:" + g for g in sample.get("source_group_ids", [])])
        # Include unscorable group members when detecting event reuse across sets.
        if target:
            for key in group_keys:
                groups.setdefault(key, set()).add(target[0])
        label = sample["label"]
        maturity = label.get("excess_mature_at" if label_field == "excess_value" else "mature_at")
        reason = None
        if target is None:
            reason = "outside_splits"
        elif label.get("status") != "matured" or label.get(label_field) is None or maturity is None:
            reason = "unmatured_or_unavailable_label"
        elif timestamp(maturity) > now:
            reason = "label_after_evaluation_as_of"
        elif timestamp(maturity) >= target[1]:
            reason = "label_crosses_split_boundary"
        if reason:
            excluded.append({"id": sample["id"], "reason": reason})
        else:
            assigned.append((sample, target[0], group_keys))
    conflicts = {g for g, sets in groups.items() if len(sets) > 1}
    result = {name: [] for name, _, _ in parsed}
    for sample, name, keys in assigned:
        if any(g in conflicts for g in keys):
            excluded.append({"id": sample["id"], "reason": "event_group_crosses_splits"})
        else:
            result[name].append(sample)
    return {"splits": result, "excluded": excluded, "as_of": as_of,
            "label_field": label_field, "conflicting_groups": sorted(conflicts)}
