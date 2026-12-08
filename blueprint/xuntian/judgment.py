"""Evidence-bound competing judgments and a finite, budgeted research menu.

Research operations are verify/calculate/wait. No scores, probabilities, causal
certificates or trading permission are inferred from missing information.
"""
from __future__ import annotations

from decimal import Decimal
import hashlib
import json
import random

from .company import run_company_case
from .contracts import ContractError, json_copy, parse_timestamp, validate_research_packet
from .experience import build_research_packet
from .hypotheses import evaluate_program
from .memory import recall_experiences


METRICS = {"version": "declared-categorical-research-metrics-v1",
           "measures": ["resolved_premises", "conflicting_premises", "withdrawn_branches",
                        "actual_cost", "actual_seconds"],
           "interpretation": "evidence-task progress and recorded cost; no accuracy or economic claim"}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _nonnegative(value):
    if type(value) not in (int, float) or not Decimal(str(value)).is_finite() or value < 0:
        raise ContractError("Expected finite nonnegative research cost/time")
    return Decimal(str(value))


def _visible(record, visible, at, *, allow_empty=False):
    refs = record.get("source_refs")
    if not isinstance(refs, list) or (not refs and not allow_empty):
        raise ContractError("Annotation requires explicit source_refs")
    if any(ref not in visible for ref in refs):
        return None, "evidence_not_in_packet"
    clocks = [record.get("generated_at"), record.get("available_at", record.get("generated_at")),
              *[visible[ref].get("available_at") for ref in refs]]
    if any(t is None for t in clocks):
        return None, "annotation_clock_unknown"
    available = max(clocks, key=parse_timestamp)
    if parse_timestamp(available) > at:
        return None, "annotation_after_generated_at"
    return {**json_copy(record), "available_at": available}, None


def build_judgment(packet, specification, *, generated_at, company_cases=(),
                   observations=(), experiences=(), recall_query=None, feedback=()):
    """Build a new research judgment from one actual packet and reviewed annotations.

    generated_at is the new judgment clock, not the original evidence cutoff.
    All criterion tests are declared in specification before any menu answer.
    """
    packet = validate_research_packet(packet)
    spec = json_copy(specification)
    at = parse_timestamp(generated_at)
    if at < parse_timestamp(packet["cutoff"]):
        raise ContractError("Judgment cannot precede its evidence cutoff")
    if not spec.get("id") or not spec.get("version") or not spec.get("question"):
        raise ContractError("Judgment id, version and question are required")
    if not spec.get("generated_at") or parse_timestamp(spec["generated_at"]) > at:
        raise ContractError("Judgment specification is not yet generated")
    visible = {o["id"]: o for kind in ("sources", "viewpoints", "reflections") for o in packet[kind]}
    exclusions = []

    def annotation(record, *, allow_empty=False):
        value, reason = _visible(record, visible, at, allow_empty=allow_empty)
        if reason:
            exclusions.append({"id": record.get("id"), "reason": reason})
        return value

    event = annotation(spec["event"])
    prior = spec.get("prior_expectation", {})
    if prior.get("status") in {"unknown", "not_observed"}:
        prior = annotation({**prior, "source_refs": prior.get("source_refs", [])}, allow_empty=True)
        if prior is not None:
            prior.update(status="unknown", value=None)
    else:
        prior = annotation(prior)
        event_time = event.get("event_at") or event.get("published_at") if event else None
        if (prior is None or prior.get("value") is None or not prior.get("recorded_at") or not event_time
                or prior.get("basis") != "contemporaneous_expectation_record"
                or parse_timestamp(prior["recorded_at"]) >= parse_timestamp(event_time)):
            prior = {"status": "unknown", "value": None, "source_refs": [], "generated_at": generated_at,
                     "reason": "prior_expectation_or_pre_event_chronology_not_established"}
    if prior is None:
        prior = {"status": "unknown", "value": None, "source_refs": [], "generated_at": generated_at,
                 "reason": "expectation_annotation_not_available"}
    if event is None:
        return {"id": spec["id"] + ":" + spec["version"], "version": spec["version"], "generated_at": generated_at,
                "available_at": generated_at, "packet_id": packet["id"], "evidence_cutoff": packet["cutoff"],
                "availability_mode": packet["availability_mode"], "question": spec["question"], "event": None,
                "prior_expectation": {"status": "unknown", "value": None, "source_refs": []},
                "participants": [], "relations": [], "explanations": [], "observation_plans": [],
                "company_scenarios": [], "memory": {"items": []}, "exclusions": exclusions,
                "research_operations": ["wait"], "trade_permission": False, "status": "source_unavailable"}
    participants = [v for r in spec.get("participants", []) if (v := annotation(r)) is not None]
    relations = []
    for record in spec.get("relations", []):
        if record.get("direction") not in {"positive", "negative", "mixed", "unknown"}:
            raise ContractError("Relation direction must be explicit")
        if not all(key in record for key in ("conditions", "lag", "falsifiers", "claim_type")):
            raise ContractError("Relation needs conditions, lag, falsifiers and claim_type")
        if record["claim_type"] not in {"hypothesis", "issuer_attribution", "observed_association", "arithmetic"}:
            raise ContractError("Causal status must stay attributed or hypothetical")
        value = annotation(record)
        if value is not None:
            relations.append(value)
    branches = spec.get("explanations", [])
    branch_ids = [b["id"] for b in branches]
    if len(branches) < 2 or len(set(branch_ids)) != len(branch_ids):
        raise ContractError("At least two distinct competing explanations are required")
    plans = spec.get("observation_plans", [])
    plan_ids, covered, premise_ids = set(), set(), {}
    for branch in branches:
        premise_ids[branch["id"]] = {p["id"] for p in branch["premises"]}
        if not branch["premises"] or len(premise_ids[branch["id"]]) != len(branch["premises"]):
            raise ContractError("Explanation premises must be unique and explicit")
        if not set(branch.get("withdraw_on_false_premise_ids", [])) <= premise_ids[branch["id"]]:
            raise ContractError("Withdrawal condition references an unknown premise")
    for plan in plans:
        if plan["id"] in plan_ids or plan.get("operation") not in {"verify", "calculate", "wait"}:
            raise ContractError("Unique observation plan and research-only operation required")
        plan_ids.add(plan["id"])
        if (len(set(plan.get("branch_ids", []))) < 2 or not set(plan["branch_ids"]) <= set(branch_ids)
                or not plan.get("question") or not plan.get("tests")):
            raise ContractError("Observation must predeclare which two explanations it distinguishes")
        for test in plan["tests"]:
            if (test.get("branch_id") not in plan["branch_ids"]
                    or test.get("premise_id") not in premise_ids[test["branch_id"]]
                    or not test.get("field") or type(test.get("expected")) is not bool):
                raise ContractError("Observation tests require explicit boolean criteria and valid premise IDs")
        if {test["branch_id"] for test in plan["tests"]} != set(plan["branch_ids"]):
            raise ContractError("Each distinguished branch requires its own criterion")
        covered.update(plan["branch_ids"])
        if annotation(plan) is None:
            raise ContractError("Distinguishing criteria are not yet available")
    if set(branch_ids) - covered:
        raise ContractError("Every explanation needs a predeclared distinguishing observation")
    # Current annotations can be generated after the frozen packet cutoff. Only
    # its already visible sources are retained when evaluating the new program.
    evaluation_packet = build_research_packet(generated_at, packet["sources"], packet["viewpoints"], packet["reflections"],
                                               availability_mode=packet["availability_mode"])
    checks = []
    for observation in observations:
        if observation.get("value") is not None and type(observation["value"]) is not bool:
            raise ContractError("Reviewed observation must be true, false or null")
        value = annotation(observation)
        if value is not None:
            checks.append(value)
    outputs = []
    for branch in branches:
        value = annotation(branch)
        if value is None:
            outputs.append({"id": branch["id"], "status": "unavailable", "premises": []})
            continue
        program = {"id": spec["id"] + ":" + branch["id"], "source_refs": branch["source_refs"], "viewpoint_ids": [],
                   "question": spec["question"], "premises": branch["premises"], "mechanism": branch["statement"],
                   "observables": [p["question"] for p in plans if branch["id"] in p["branch_ids"]],
                   "alternatives": [b["statement"] for b in branches if b["id"] != branch["id"]],
                   "next_observation": [p["id"] for p in plans if branch["id"] in p["branch_ids"]],
                   "withdrawal_conditions": branch.get("withdraw_on_false_premise_ids", []),
                   "horizon": branch.get("horizon"), "generated_at": branch["generated_at"]}
        assertions = []
        for plan in plans:
            for test in plan["tests"]:
                if test["branch_id"] != branch["id"]:
                    continue
                for check in checks:
                    if check.get("plan_id") == plan["id"] and check.get("field") == test["field"]:
                        assertions.append({"premise_id": test["premise_id"], "value":
                                           None if check["value"] is None else check["value"] == test["expected"],
                                           "available_at": check["available_at"], "source_refs": check["source_refs"]})
        assessed = evaluate_program(program, evaluation_packet, assertions)
        withdrawn = [p["id"] for p in assessed["premises"] if p["status"] == "contradicted"
                     and p["id"] in branch.get("withdraw_on_false_premise_ids", [])]
        outputs.append({**value, "status": "withdrawn" if withdrawn else assessed["status"],
                        "withdrawn_premises": withdrawn, "premises": assessed["premises"],
                        "program_evaluation": assessed, "interpretation": "declared evidence test; not proof of causality"})
    company = []
    for case in company_cases:
        result = run_company_case(case["case"], packet["sources"], cutoff=packet["cutoff"], generated_at=generated_at,
                                  sensitivities=case.get("sensitivities", []), availability_mode=packet["availability_mode"])
        company.append({"id": case["case"]["id"], "result": result})
    company_map = {row["id"]: row for row in company}
    for branch in outputs:
        branch["company_links"] = [{"id": ref, "status": company_map[ref]["result"]["base"]["status"] if ref in company_map else "reference_not_supplied"}
                                   for ref in branch.get("company_refs", [])]
    memory = recall_experiences(evaluation_packet, experiences, recall_query, feedback)
    return {"id": spec["id"] + ":" + spec["version"], "version": spec["version"], "generated_at": generated_at,
            "available_at": generated_at, "packet_id": packet["id"], "evidence_cutoff": packet["cutoff"],
            "availability_mode": packet["availability_mode"], "question": spec["question"], "event": event,
            "prior_expectation": prior, "participants": participants, "relations": relations,
            "explanations": outputs, "observation_plans": json_copy(plans), "company_scenarios": company,
            "memory": memory, "exclusions": exclusions, "research_operations": ["verify", "calculate", "wait"],
            "trade_permission": False, "status": "source_unavailable" if event is None else
            "conflicting_evidence" if any(p["status"] == "conflict" for b in outputs for p in b["premises"]) else
            "criteria_resolved" if outputs and all(b["status"] in {"withdrawn", "conditions_supported"} for b in outputs) else "needs_evidence"}


def judgment_at(judgment, *, cutoff):
    if max(parse_timestamp(judgment[k]) for k in ("available_at", "generated_at")) > parse_timestamp(cutoff):
        return {"id": judgment["id"], "status": "unavailable", "reason": "judgment_after_cutoff"}
    return json_copy(judgment)


def research_session_at(report, *, cutoff):
    """Project a saved, actually executed menu journal without later costs or revisions."""
    boundary = parse_timestamp(cutoff)
    candidates = [judgment_at(j, cutoff=cutoff) for j in report["judgment_versions"]]
    candidates = [j for j in candidates if j["status"] != "unavailable"]
    identities = {j["id"] for j in candidates}
    selections = [json_copy(s) for s in report["selections"]
                  if parse_timestamp(s["generated_at"]) <= boundary and s["judgment_id"] in identities]
    if not selections:
        return None
    selection_ids = {s["id"] for s in selections}
    reads = [json_copy(r) for r in report["reads"] if r["selection_id"] in selection_ids
             and max(parse_timestamp(r[k]) for k in ("available_at", "generated_at")) <= boundary]
    receipts = {r["id"]: r for r in reads}
    versions, visible_versions = [], set()
    for row in candidates:
        if row.get("revision_basis") and (row["revision_basis"] not in receipts
                                         or row.get("previous_id") not in visible_versions):
            continue
        versions.append(row)
        visible_versions.add(row["id"])
    if not versions:
        return None
    spent_cost = sum((_nonnegative(r["actual_cost"]) for r in receipts.values()), Decimal(0))
    spent_seconds = sum((_nonnegative(r["actual_seconds"]) for r in receipts.values()), Decimal(0))
    budget = json_copy(report["budget"])
    return {"id": report["id"], "scope": report.get("scope"), "cutoff": cutoff,
            "cost_scope": report.get("cost_scope") if receipts else None,
            "judgment_versions": versions, "current_judgment": json_copy(versions[-1]),
            "selections": selections, "reads": reads, "budget": budget,
            "within_budget": spent_cost <= _nonnegative(budget["max_cost"])
                             and spent_seconds <= _nonnegative(budget["max_seconds"]),
            "actual_cost": float(spent_cost), "actual_seconds": float(spent_seconds),
            "trade_permission": False}


class ResearchMenu:
    """One finite local menu. Selection never reads the separate answer vault."""

    def __init__(self, *, packet, specification, judgment, menu, answers=(), budget, selector_version):
        self.packet = validate_research_packet(packet)
        self.specification, self.menu = json_copy(specification), json_copy(menu)
        self.history = [json_copy(judgment)]
        self.budget, self.selector_version = json_copy(budget), json_copy(selector_version)
        for key in ("max_cost", "max_seconds"):
            _nonnegative(budget[key])
        if not budget.get("unit") or not budget.get("version"):
            raise ContractError("Explicit budget unit and version required")
        plans = {p["id"] for p in judgment["observation_plans"]}
        self._items = {}
        for item in self.menu:
            if set(item) - {"id", "plan_id", "question", "operation", "estimated_cost", "estimated_seconds",
                            "priority", "generated_at", "expected_available_at"}:
                raise ContractError("Menu descriptors cannot carry answers or hidden result fields")
            if item["id"] in self._items or item["plan_id"] not in plans or item["operation"] not in {"verify", "calculate", "wait"}:
                raise ContractError("Invalid menu item or observation plan")
            _nonnegative(item["estimated_cost"]); _nonnegative(item["estimated_seconds"])
            self._items[item["id"]] = item
        self._answers = {}
        for answer in answers:
            if answer["menu_id"] not in self._items or answer["menu_id"] in self._answers:
                raise ContractError("One immutable result per menu item is required")
            _nonnegative(answer["actual_cost"]); _nonnegative(answer["actual_seconds"])
            self._answers[answer["menu_id"]] = json_copy(answer)
        self.selections, self.reads, self.revisions, self.receipts = {}, {}, {}, {}
        self.clock = judgment["available_at"]
        self.spent_cost = self.spent_seconds = Decimal(0)
        self._released_sources, self._observations, self._reserved = {}, [], {}
        self._binding = _hash({"specification": self.specification, "menu": self.menu,
                               "budget": self.budget, "selector": self.selector_version})

    def state(self, *, at):
        if parse_timestamp(at) < parse_timestamp(self.clock):
            raise ContractError("Research session clock rewind; inspect preserved judgment versions instead")
        head = judgment_at(self.history[-1], cutoff=at)
        if head["status"] == "unavailable":
            raise ContractError("Judgment not available at selection time")
        items = [json_copy(i) for i in self.menu if parse_timestamp(i["generated_at"]) <= parse_timestamp(at)]
        return json_copy({"judgment": head, "menu": items, "budget": self.budget,
                "spent_cost": float(self.spent_cost), "spent_seconds": float(self.spent_seconds),
                "reserved_cost": float(sum((v[0] for v in self._reserved.values()), Decimal(0))),
                "reserved_seconds": float(sum((v[1] for v in self._reserved.values()), Decimal(0))),
                "predeclared_metrics": METRICS, "selector_version": self.selector_version})

    def select(self, selection_id, *, at, mode="rule", seed=None, model_decision=None):
        request = {"id": selection_id, "at": at, "mode": mode, "seed": seed}
        if mode == "model":
            request["model_decision"] = json_copy(model_decision)
        if selection_id in self.selections:
            old = self.selections[selection_id]
            if old["request_hash"] != _hash(request):
                raise ContractError("Immutable selection ID conflict")
            return {**json_copy(old), "idempotent_replay": True}
        if self._binding != _hash({"specification": self.specification, "menu": self.menu,
                                   "budget": self.budget, "selector": self.selector_version}):
            raise ContractError("Frozen research-menu inputs changed")
        if mode not in {"fixed", "random", "rule", "model"}:
            raise ContractError("Only fixed, seeded random or declared-rule selection implemented; no model called")
        if mode == "model":
            if not isinstance(model_decision, dict):
                raise ContractError("Frozen model selection required; no model called by ResearchMenu.select")
            required = {"selection_id", "input_cutoff", "frozen_at", "input_state_hash",
                        "request_sha256", "response_sha256", "decision", "provider", "model"}
            if (not required <= model_decision.keys() or model_decision["selection_id"] != selection_id
                    or parse_timestamp(model_decision["input_cutoff"]) > parse_timestamp(model_decision["frozen_at"])
                    or parse_timestamp(model_decision["frozen_at"]) > parse_timestamp(at)):
                raise ContractError("Model receipt identity or freeze clock mismatch")
            input_state = self.state(at=model_decision["input_cutoff"])
            if _hash(input_state) != model_decision["input_state_hash"]:
                raise ContractError("Model selection input state changed")
            from .research_selection import project_state, validate_choice
            used_ids = [r["menu_id"] for r in self.selections.values() if r.get("menu_id")]
            validate_choice(model_decision["decision"], project_state(input_state, at=model_decision["input_cutoff"], used_ids=used_ids))
        if (not self.selector_version.get("version") or any(not self.selector_version.get(k) for k in ("generated_at", "available_at"))
                or max(parse_timestamp(self.selector_version[k]) for k in ("generated_at", "available_at")) > parse_timestamp(at)):
            raise ContractError("Selector version is not yet generated")
        state = self.state(at=at)
        used = {r["menu_id"] for r in self.selections.values() if r.get("menu_id")}
        candidates = [i for i in state["menu"] if i["id"] not in used]
        selected = None
        if candidates:
            if mode == "model":
                option = model_decision["decision"]["option_id"]
                selected = next((i for i in candidates if i["id"] == option), None)
            elif mode == "fixed":
                selected = candidates[0]
            elif mode == "random":
                if type(seed) is not int:
                    raise ContractError("Random selector requires an explicit integer seed")
                selected = random.Random(seed).choice(candidates)
            else:
                selected = sorted(candidates, key=lambda i: (-i["priority"], i["estimated_cost"], i["id"]))[0]
        record = {**request, "request_hash": _hash(request), "generated_at": at,
                  "judgment_id": self.history[-1]["id"], "before_result_state_hash": _hash(state),
                  "selector_version": self.selector_version, "selection_rule":
                  {"fixed": "declared_menu_order", "random": "fixed_seed_choice", "rule": "declared_priority_then_estimated_cost",
                   "model": "frozen_model_choice_before_read"}[mode],
                  "menu_id": selected["id"] if selected else None, "operation": "wait", "status": "waiting",
                  "reason": "no_remaining_questions", "question": selected["question"] if selected else None,
                  "budget_before": {k: state[k] for k in ("spent_cost", "spent_seconds", "reserved_cost", "reserved_seconds")}}
        if mode == "model":
            record.update(model_decision=json_copy(model_decision), model_decision_sha256=_hash(model_decision))
            if model_decision["decision"]["action"] == "WAIT":
                record["reason"] = "model_chose_wait"
        if selected:
            plan = next(p for p in self.history[-1]["observation_plans"] if p["id"] == selected["plan_id"])
            record.update(plan_id=plan["id"], distinguishes=plan["branch_ids"], tests=json_copy(plan["tests"]),
                          estimated_cost=selected["estimated_cost"], estimated_seconds=selected["estimated_seconds"])
            if (self.spent_cost + Decimal(str(state["reserved_cost"])) + _nonnegative(selected["estimated_cost"]) > _nonnegative(self.budget["max_cost"])
                    or self.spent_seconds + Decimal(str(state["reserved_seconds"])) + _nonnegative(selected["estimated_seconds"]) > _nonnegative(self.budget["max_seconds"])):
                record["reason"] = "estimated_budget_exceeded"
            elif selected.get("expected_available_at") and parse_timestamp(selected["expected_available_at"]) > parse_timestamp(at):
                record["reason"] = "await_predeclared_future_release"
            else:
                record.update(status="selected_before_read", reason="declared_question_within_budget", operation=selected["operation"])
                self._reserved[selection_id] = (_nonnegative(selected["estimated_cost"]), _nonnegative(selected["estimated_seconds"]))
        self.selections[selection_id] = json_copy(record)
        self.clock = at
        return json_copy(record)

    def read(self, selection_id, *, at):
        """Release only the selected response and visible source-backed observations."""
        selection = self.selections[selection_id]
        if parse_timestamp(at) < parse_timestamp(selection["generated_at"]):
            raise ContractError("Read cannot precede the frozen selection")
        if selection_id in self.reads:
            if parse_timestamp(self.reads[selection_id]["available_at"]) > parse_timestamp(at):
                return {"selection_id": selection_id, "status": "waiting", "reason": "receipt_after_requested_cutoff",
                        "released_sources": [], "observations": [], "charged_this_call": False}
            return {**json_copy(self.reads[selection_id]), "charged_this_call": False, "idempotent_replay": True}
        if parse_timestamp(at) < parse_timestamp(self.clock):
            raise ContractError("Research read clock rewind")
        self.clock = at
        menu_id = selection.get("menu_id")
        answer = self._answers.get(menu_id)
        if selection["reason"] == "model_chose_wait":
            return {"selection_id": selection_id, "status": "waiting", "reason": "model_chose_wait",
                    "released_sources": [], "observations": [], "charged_this_call": False}
        if selection["reason"] == "estimated_budget_exceeded" or not answer:
            return {"selection_id": selection_id, "status": "waiting", "reason": selection["reason"] if answer else "result_not_obtained",
                    "released_sources": [], "observations": [], "charged_this_call": False}
        if (not answer.get("available_at") or not answer.get("generated_at") or
                max(parse_timestamp(answer[k]) for k in ("available_at", "generated_at")) > parse_timestamp(at)):
            return {"selection_id": selection_id, "status": "waiting", "reason": "result_not_yet_available",
                    "released_sources": [], "observations": [], "charged_this_call": False}
        receipt_id = answer["id"]
        if receipt_id in self.receipts:
            if self.receipts[receipt_id]["answer_hash"] != _hash(answer):
                raise ContractError("Immutable research receipt conflict")
            receipt = {**json_copy(self.receipts[receipt_id]), "selection_id": selection_id, "charged_this_call": False}
            self.reads[selection_id] = receipt
            self._reserved.pop(selection_id, None)
            return json_copy(receipt)
        packet = build_research_packet(at, [*self.packet["sources"], *self._released_sources.values(), *answer.get("sources", [])],
                                       self.packet["viewpoints"], self.packet["reflections"], availability_mode=self.packet["availability_mode"])
        visible = {s["id"]: s for s in packet["sources"]}
        observations, exclusions = [], []
        fields = {t["field"] for t in selection["tests"]}
        for observation in answer.get("observations", []):
            if observation.get("plan_id") != selection["plan_id"] or observation.get("field") not in fields:
                exclusions.append({"id": observation.get("id"), "reason": "not_a_selected_predeclared_test"})
                continue
            if observation.get("value") is not None and type(observation["value"]) is not bool:
                raise ContractError("Menu outcomes are reviewed boolean/null assertions")
            value, reason = _visible(observation, visible, parse_timestamp(at))
            if reason:
                exclusions.append({"id": observation.get("id"), "reason": reason})
            else:
                observations.append(value)
        self.spent_cost += _nonnegative(answer["actual_cost"])
        self.spent_seconds += _nonnegative(answer["actual_seconds"])
        self._reserved.pop(selection_id, None)
        overrun = self.spent_cost > _nonnegative(self.budget["max_cost"]) or self.spent_seconds > _nonnegative(self.budget["max_seconds"])
        source_ids, pending = set(), [r for o in observations for r in o["source_refs"]]
        while pending:
            identity = pending.pop()
            if identity in source_ids:
                continue
            source_ids.add(identity)
            pending.extend(visible.get(identity, {}).get("source_refs", []))
        source_ids.intersection_update(s["id"] for s in answer.get("sources", []))
        released = [s for s in packet["sources"] if s["id"] in source_ids] if not overrun else []
        receipt = {"id": receipt_id, "answer_hash": _hash(answer), "selection_id": selection_id,
                   "menu_id": menu_id, "generated_at": at, "available_at": at,
                   "status": "budget_overrun" if overrun else "received" if observations else "unknown",
                   "actual_cost": answer["actual_cost"], "actual_seconds": answer["actual_seconds"],
                   "spent_cost": float(self.spent_cost), "spent_seconds": float(self.spent_seconds),
                   "released_sources": released, "observations": observations if not overrun else [],
                   "exclusions": exclusions, "charged_this_call": True, "budget_violation": overrun}
        self.receipts[receipt_id] = json_copy(receipt)
        self.reads[selection_id] = json_copy(receipt)
        self._released_sources.update({s["id"]: s for s in released})
        self._observations.extend(observations if not overrun else [])
        return json_copy(receipt)

    def revise(self, selection_id, *, revision_id, generated_at):
        request_hash = _hash({"selection_id": selection_id, "revision_id": revision_id, "generated_at": generated_at})
        if revision_id in self.revisions:
            old = self.revisions[revision_id]
            if old["request_hash"] != request_hash:
                raise ContractError("Immutable judgment revision conflict")
            return {**json_copy(old), "idempotent_replay": True}
        receipt = self.reads.get(selection_id)
        if not receipt or receipt["status"] not in {"received", "unknown"}:
            raise ContractError("Only an actually received in-budget result can revise judgment")
        if parse_timestamp(generated_at) < max(parse_timestamp(receipt["available_at"]), parse_timestamp(self.history[-1]["generated_at"]), parse_timestamp(self.clock)):
            raise ContractError("Revision cannot precede its evidence or previous version")
        packet = build_research_packet(generated_at, [*self.packet["sources"], *self._released_sources.values()],
                                       self.packet["viewpoints"], self.packet["reflections"], availability_mode=self.packet["availability_mode"])
        spec = {**self.specification, "version": revision_id}
        value = build_judgment(packet, spec, generated_at=generated_at, observations=self._observations)
        value.update(previous_id=self.history[-1]["id"], previous_hash=_hash(self.history[-1]),
                     company_scenarios=json_copy(self.history[-1]["company_scenarios"]),
                     memory=json_copy(self.history[-1]["memory"]),
                     revision_basis=receipt["id"], request_hash=request_hash)
        links = {b["id"]: b.get("company_links", []) for b in self.history[-1]["explanations"]}
        for branch in value["explanations"]:
            branch["company_links"] = json_copy(links.get(branch["id"], []))
        self.history.append(json_copy(value))
        self.revisions[revision_id] = json_copy(value)
        self.clock = generated_at
        return json_copy(value)

    def metrics(self):
        branches = self.history[-1]["explanations"]
        states = [p["status"] for b in branches for p in b["premises"]]
        return {"specification": METRICS, "resolved_premises": sum(s in {"supported", "contradicted"} for s in states),
                "conflicting_premises": states.count("conflict"), "withdrawn_branches": sum(b["status"] == "withdrawn" for b in branches),
                "actual_cost": float(self.spent_cost), "actual_seconds": float(self.spent_seconds)}

    def export(self):
        return {"judgment_versions": json_copy(self.history), "selections": json_copy(list(self.selections.values())),
                "reads": json_copy(list(self.reads.values())), "budget": self.budget,
                "within_budget": self.spent_cost <= _nonnegative(self.budget["max_cost"]) and self.spent_seconds <= _nonnegative(self.budget["max_seconds"]),
                "metrics": self.metrics(), "trade_permission": False}
