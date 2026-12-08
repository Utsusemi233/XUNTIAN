"""Join the source clock and numerical clock at the actual experiment consumer."""

from .contracts import ContractError, parse_timestamp
from .experience import build_research_packet
from .experiment import run_three_way
from .memory import recall_experiences


def run_research(bundle, market_snapshot, event_signals=(), *, generated_at):
    cutoff = market_snapshot["cutoff"]
    mode = market_snapshot.get("availability_mode", "system_acquired")
    packet = build_research_packet(cutoff, bundle.get("sources", []), bundle.get("viewpoints", []),
                                   bundle.get("reflections", []), availability_mode=mode)
    visible = {obj["id"]: obj for kind in ("sources", "viewpoints", "reflections") for obj in packet[kind]}
    events, excluded = [], []
    for event in event_signals:
        refs = event.get("source_refs")
        reason = None
        if not isinstance(refs, list) or not refs:
            reason = "missing_event_evidence"
        elif any(ref not in visible for ref in refs):
            reason = "event_evidence_not_visible"
        elif not event.get("generated_at"):
            reason = "event_generation_unknown"
        elif not event.get("rule_version"):
            reason = "event_rule_unknown"
        if reason:
            excluded.append({"id": event.get("id"), "reason": reason})
            continue
        # A caller-supplied earlier timestamp cannot override the evidence clock.
        clocks = [event["generated_at"], *[visible[ref]["available_at"] for ref in refs]]
        if event.get("available_at"):
            clocks.append(event["available_at"])
        available_at = max(clocks, key=parse_timestamp)
        if parse_timestamp(available_at) > parse_timestamp(cutoff):
            excluded.append({"id": event.get("id"), "reason": "event_after_cutoff"})
            continue
        events.append({**event, "available_at": available_at})
    signals = run_three_way(market_snapshot, events, generated_at=generated_at)
    memory = recall_experiences(packet, bundle.get("experiences", []), bundle.get("memory_query"),
                                bundle.get("feedback", []))
    packet["recalled_experiences"] = memory["items"]
    packet["market_snapshot"] = market_snapshot
    return {"packet": packet, "signals": signals, "event_exclusions": excluded + signals["event_exclusions"]}
