"""Evidence-bound structural recall and feedback routing.

Tags and conditions are reviewed annotations. Retrieval changes attention, never
the truth of a source, mastery of a method, or an account's trading permission.
"""
from .contracts import ContractError, json_copy, parse_timestamp


ERROR_LAYERS = {
    "missing_source": "source", "availability": "source",
    "identity": "extraction", "semantics": "extraction",
    "analogy": "memory", "procedure": "prompt",
    "mechanism": "research", "pricing": "research",
    "timing": "strategy", "position": "strategy", "execution": "execution",
}


def _visibility(record, visible, cutoff, extra_clocks=()):
    refs = record.get("source_refs")
    if not isinstance(refs, list) or not refs:
        raise ContractError("Memory and feedback require source_refs")
    if any(ref not in visible for ref in refs):
        return None, "evidence_not_visible"
    clocks = [record["generated_at"], *extra_clocks,
              *[visible[ref]["available_at"] for ref in refs]]
    if any(clock is None for clock in clocks):
        return None, "evidence_time_unknown"
    at = max(clocks, key=parse_timestamp)
    return (at, None) if parse_timestamp(at) <= cutoff else (at, "after_cutoff")


def _conditions(rows):
    result = {}
    for row in rows:
        if not row.get("id") or not row.get("statement"):
            raise ContractError("Memory condition requires id and statement")
        if row.get("value") is not None and type(row["value"]) is not bool:
            raise ContractError("Condition value must be true, false or null")
        if row["id"] in result:
            raise ContractError("Duplicate condition id: " + row["id"])
        result[row["id"]] = row
    return result


def recall_experiences(packet, experiences=(), query=None, feedback=()):
    """Recall explicit analogies and counterexamples at one source cutoff.

    One counterexample slot is reserved when the supplied query asks for at
    least two records. The remainder follows deterministic structural overlap
    and recency. A match is a retrieval reason, not causal validation.
    """
    cutoff = parse_timestamp(packet["cutoff"])
    visible = {x["id"]: x for kind in ("sources", "viewpoints", "reflections") for x in packet[kind]}
    records, exclusions, seen = {}, [], set()
    for item in experiences:
        identity = item["id"]
        if identity in seen:
            raise ContractError("Duplicate experience id: " + identity)
        seen.add(identity)
        required = ("question", "interpretation", "mechanism_tags", "context_tags", "conditions", "limits",
                    "case_mode", "event_id", "source_group_ids", "generated_at", "source_refs")
        if any(key not in item for key in required):
            raise ContractError("Incomplete experience: " + identity)
        if item["case_mode"] not in ("retrospective", "prospective", "synthetic"):
            raise ContractError("Unknown experience case_mode")
        _conditions(item["conditions"])
        at, reason = _visibility(item, visible, cutoff)
        if reason:
            exclusions.append({"id": identity, "reason": reason})
            continue
        records[identity] = {**json_copy(item), "available_at": at}

    actions = []
    for item in feedback:
        if item["experience_id"] not in records:
            exclusions.append({"id": item["id"], "reason": "experience_not_visible"})
            continue
        if item.get("error_kind") not in ERROR_LAYERS:
            raise ContractError("Unknown feedback error_kind")
        if not item.get("lesson") or not item.get("version_refs"):
            raise ContractError("Feedback requires a lesson and version_refs")
        at, reason = _visibility(item, visible, cutoff, (item.get("evidence_available_at"),
                                  records[item["experience_id"]]["available_at"]))
        if reason:
            exclusions.append({"id": item["id"], "reason": reason})
            continue
        actions.append({**json_copy(item), "available_at": at,
                        "target_layer": ERROR_LAYERS[item["error_kind"]],
                        "status": "candidate", "automatic_promotion": False})

    if query is None:
        return {"query": None, "items": [], "feedback": actions, "exclusions": exclusions}
    # A query can itself contain a newly learned condition; it has its own clock.
    query_at, reason = _visibility(query, visible, cutoff)
    if reason:
        exclusions.append({"id": query["id"], "reason": "query_" + reason})
        return {"query": None, "items": [], "feedback": actions, "exclusions": exclusions}
    count = query.get("limit", 6)
    if type(count) is not int or not 1 <= count <= 50:
        raise ContractError("Recall limit must be an integer from 1 to 50")
    conditions = _conditions(query.get("conditions", []))
    protocol = query.get("retrieval_protocol")
    required = set()
    if protocol is not None:
        if not isinstance(protocol, dict) or protocol.get("version") != "required-conditions-v2":
            raise ContractError("Unknown retrieval protocol")
        ids = protocol.get("required_condition_ids")
        if (not isinstance(ids, list) or not ids or any(not isinstance(key, str) for key in ids)
                or len(set(ids)) != len(ids) or not set(ids).issubset(conditions)):
            raise ContractError("Required recall conditions must name distinct query conditions")
        required = set(ids)
    mechanisms = set(query.get("mechanism_tags", []))
    contexts = set(query.get("context_tags", []))
    ranked = []
    for row in records.values():
        mechanism_matches = sorted(mechanisms.intersection(row["mechanism_tags"]))
        context_matches = sorted(contexts.intersection(row["context_tags"]))
        if not mechanism_matches and not context_matches:
            continue
        matches, mismatches, unknowns = [], [], []
        candidate_conditions = _conditions(row["conditions"])
        for identity, condition in conditions.items():
            prior = candidate_conditions.get(identity)
            if prior is None or prior.get("value") is None or condition.get("value") is None:
                unknowns.append(identity)
            elif prior["value"] == condition["value"]:
                matches.append(identity)
            else:
                mismatches.append(identity)
        relation = "counterexample" if mismatches or (context_matches and not mechanism_matches) else "analogy"
        rank_basis = [len(mechanism_matches), len(context_matches), len(matches)]
        if required:
            if required.intersection(mismatches):
                relation = "counterexample"
            elif mechanism_matches and required.issubset(matches):
                relation = "analogy"
            else:
                relation = "related_unverified"
            rank_basis.insert(0, {"analogy": 2, "counterexample": 1, "related_unverified": 0}[relation])
        ranked.append({"experience": row, "relation": relation,
                       "mechanism_matches": mechanism_matches, "context_matches": context_matches,
                       "matching_conditions": matches, "different_conditions": mismatches,
                       "unknown_conditions": unknowns,
                       "rank_basis": rank_basis,
                       "feedback_ids": [a["id"] for a in actions if a["experience_id"] == row["id"]]})
    ranked.sort(key=lambda r: (tuple(-x for x in r["rank_basis"]),
                              -parse_timestamp(r["experience"]["available_at"]).timestamp(), r["experience"]["id"]))
    selected = ranked[:count]
    counterexample = next((r for r in ranked if r["relation"] == "counterexample"), None)
    if count >= 2 and counterexample and not any(r["relation"] == "counterexample" for r in selected):
        selected[-1] = counterexample
    return {"query": {**json_copy(query), "available_at": query_at}, "items": selected,
            "feedback": actions, "exclusions": exclusions,
            "ranking_rule": ("required-conditions-v2; reserve one counterexample; recency breaks ties" if required
                             else "reviewed-structural-overlap-v1; reserve one counterexample; recency breaks ties")}
