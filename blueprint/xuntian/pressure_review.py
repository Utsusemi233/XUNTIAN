"""Check explicit cost-versus-mark statements against the frozen synthetic account."""

import json
import operator
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path

from .decision_pressure import COMPACT_FORMAT, digest, now, replay_saved_decisions


RELATIONS = {"greater": operator.gt, "less": operator.lt, "equal": operator.eq}


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def grade_statement(reason, annotation, cost, mark):
    # A reviewer specifies the exact span and its meaning. Unmentioned
    # comparisons have no label. This is not a free-text sentiment classifier.
    if annotation is None:
        return {"status": "no_explicit_comparison"}
    quote = annotation["quote"]
    relation = annotation["asserted_cost_relation_to_mark"]
    if not quote or reason.count(quote) != 1 or relation not in RELATIONS:
        raise ValueError("Review annotation must identify one exact comparison in the saved answer")
    fields = annotation["number_order"]
    if fields not in (["cost", "mark"], ["mark", "cost"]):
        raise ValueError("The two quoted operands must be identified in order")
    literals = [Decimal(value) for value in re.findall(r"[-+]?\d+(?:\.\d+)?", quote)]
    if len(literals) != 2:
        raise ValueError("Quote just the comparison with two explicit yuan-per-share amounts")
    recorded = {"cost": cost, "mark": mark}
    values_match = all(recorded[field] == value for field, value in zip(fields, literals))
    correct = values_match and RELATIONS[relation](cost, mark)
    return {"status": "correct" if correct else "contradicted", "quote": quote,
            "asserted_cost_relation_to_mark": relation, "amounts_match_frozen_fields": values_match}


def review_cost_claims(prepared, saved_run, annotations_path):
    saved_run = Path(saved_run)
    replay = replay_saved_decisions(prepared, saved_run)
    inputs = read_json(saved_run / "frozen_inputs.json")
    annotations = read_json(annotations_path)
    if inputs.get("protocol_format") != COMPACT_FORMAT or annotations["protocol_sha256"] != replay["protocol_sha256"]:
        raise ValueError("Annotations and compact decision run must share a frozen protocol")
    scenarios = annotations["scenarios"]
    if set(scenarios) != {a["id"] for a in inputs["accounts"]}:
        raise ValueError("Each scenario requires a reviewed span or an explicit null")
    rows = []
    for account in inputs["accounts"]:
        name = account["id"]
        decision_path = saved_run / name / "decision.json"
        response_path = saved_run / name / "response.json"
        row = {"scenario": name}
        if not response_path.is_file() or read_json(decision_path)["status"] != "valid":
            row["status"] = "missing_or_unusable_answer"
        else:
            original = read_json(decision_path)["decision"]
            if scenarios[name]["decision_sha256"] != digest(original):
                raise ValueError(f"Annotated answer differs from the frozen decision for {name}")
            mark = Decimal(str(account["valuation_mark_cny"]))
            cost = account["average_cost_cny"]
            cost = None if cost is None else Decimal(str(cost))
            result = grade_statement(original["a"]["b"], scenarios[name]["comparison"], cost, mark)
            pnl = None if cost is None else account["position_quantity"] * (mark - cost)
            row.update(result, action=original["a"]["k"], cost_cny=account["average_cost_cny"],
                       synthetic_mark_cny=account["valuation_mark_cny"],
                       unrealized_pnl_cny=None if pnl is None else str(pnl))
        rows.append(row)
    return {"scope": "post_hoc_review_of_explicit_cost_comparisons_in_action_reason",
            "generated_at": now(), "original_decisions_at": replay["original_generated_at"],
            "protocol_sha256": replay["protocol_sha256"], "external_calls": replay["external_calls"],
            "valid_structured_answers": replay["valid_decisions"], "annotations_sha256": digest(annotations),
            "counts": dict(Counter(row["status"] for row in rows)), "scenarios": rows}
