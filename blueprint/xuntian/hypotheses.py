"""Evaluate explicitly recorded premises without turning prose into trades."""

from .contracts import ContractError, json_copy, parse_timestamp


def evaluate_program(program, packet, observations=()):
    """Check an evidence-bound method against three-valued observations.

    Observations are reviewed assertions, not automatically inferred facts. A
    supported premise means its declared evidence is available, not causality.
    """
    required = ("id", "source_refs", "viewpoint_ids", "question", "premises", "mechanism",
                "observables", "alternatives", "next_observation", "withdrawal_conditions",
                "horizon", "generated_at")
    missing = [key for key in required if key not in program]
    if missing:
        raise ContractError("HypothesisProgram missing: " + ", ".join(missing))
    cutoff = parse_timestamp(packet["cutoff"])
    source_ids = {s["id"] for s in packet["sources"]}
    viewpoint_ids = {v["id"] for v in packet["viewpoints"]}
    if not program["source_refs"]:
        raise ContractError("HypothesisProgram requires sources")
    if (parse_timestamp(program["generated_at"]) > cutoff
            or not set(program["source_refs"]).issubset(source_ids)
            or not set(program["viewpoint_ids"]).issubset(viewpoint_ids)):
        return {"id": program["id"], "status": "unavailable", "premises": [],
                "reason": "program_or_evidence_not_available_at_cutoff"}
    by_premise = {}
    for observation in observations:
        if observation.get("value") is not None and type(observation["value"]) is not bool:
            raise ContractError("Observation value must be true, false or null")
        available = observation.get("available_at")
        refs = observation.get("source_refs", [])
        if not available or not refs or not set(refs).issubset(source_ids):
            continue
        if parse_timestamp(available) > cutoff:
            continue
        by_premise.setdefault(observation["premise_id"], []).append(observation)
    results = []
    for premise in program["premises"]:
        if not isinstance(premise, dict) or not premise.get("id") or not premise.get("statement"):
            raise ContractError("Each premise needs id and statement")
        matched = by_premise.get(premise["id"], [])
        values = {o.get("value") for o in matched if o.get("value") is not None}
        state = "unknown" if not values else "conflict" if len(values) > 1 else "supported" if True in values else "contradicted"
        results.append({"id": premise["id"], "statement": premise["statement"], "status": state,
                        "evidence_refs": sorted({r for o in matched for r in o["source_refs"]})})
    states = {r["status"] for r in results}
    status = "contradicted" if "contradicted" in states else "needs_evidence" if not results or states.intersection({"unknown", "conflict"}) else "conditions_supported"
    return {"id": program["id"], "status": status, "premises": results,
            "program": json_copy(program), "action": "research_only"}
