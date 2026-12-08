"""Learning records keep practice, reviewed understanding and transfer distinct.

Assessments are explicit reviewer records. This module checks evidence structure
and timing; it does not claim to grade semantic correctness automatically.
"""

from copy import deepcopy
from uuid import uuid4

from .contracts import parse_timestamp as _time


STAGES = ("source_review", "reconstruction", "counterexample", "transfer", "delayed_review")
CRITICAL_ERRORS = {"identity", "chronology", "condition_as_fact", "self_report_as_trade", "lookahead"}


def new_unit(unit_id, question, source_refs, created_at, delayed_review_due_at=None, *, learner=None):
    if not unit_id or not question or not source_refs:
        raise ValueError("unit needs id, question and source references")
    created = _time(created_at)
    if delayed_review_due_at and _time(delayed_review_due_at) <= created:
        raise ValueError("delayed review must follow creation")
    if learner is not None and (not isinstance(learner, dict) or not learner.get("id") or not learner.get("label")):
        raise ValueError("named learner needs id and label")
    return {"id": unit_id, "question": question, "source_refs": list(source_refs),
            "created_at": created_at, "delayed_review_due_at": delayed_review_due_at,
            "attempts": [], "assessments": [], "learner": deepcopy(learner)}


def add_attempt(unit, stage, answer, recorded_at, *, source_refs, independent=False,
                answer_exposed=True, context=None, attempt_id=None):
    if stage not in STAGES or not answer or not source_refs:
        raise ValueError("attempt needs a supported stage, answer and evidence references")
    if type(independent) is not bool or type(answer_exposed) is not bool:
        raise ValueError("independence flags must be booleans")
    if independent and answer_exposed:
        raise ValueError("an exposed answer cannot be an independent attempt")
    at = _time(recorded_at)
    if at < _time(unit["created_at"]):
        raise ValueError("attempt predates unit")
    result = deepcopy(unit)
    attempt_id = attempt_id or str(uuid4())
    if any(a["id"] == attempt_id for a in unit["attempts"]):
        raise ValueError("attempt id already exists; retain the first answer")
    context = deepcopy(context or {})
    if unit.get("learner") and context.get("learner_id") != unit["learner"]["id"]:
        raise ValueError("attempt must belong to the unit's named learner")
    if stage == "transfer":
        if not context.get("event_id") or not context.get("withdrawal_conditions"):
            raise ValueError("transfer needs event identity and withdrawal conditions")
        if type(context.get("outcome_known")) is not bool:
            raise ValueError("transfer must state whether its outcome is known")
        if not context.get("input_cutoff") or _time(context["input_cutoff"]) > at:
            raise ValueError("transfer input cutoff must not exceed recorded time")
        if context.get("feedback_plan"):
            _feedback_window(context["feedback_plan"], recorded_at)
    result["attempts"].append({"id": attempt_id, "stage": stage, "answer": answer,
        "recorded_at": recorded_at, "source_refs": list(source_refs),
        "independent": independent, "answer_exposed": answer_exposed, "context": context})
    return result


def add_assessment(unit, attempt_id, *, reviewer, passed, critical_errors,
                   evidence_refs, recorded_at, explanation, outcome_available_at=None):
    attempt = next((a for a in unit["attempts"] if a["id"] == attempt_id), None)
    if not attempt or not reviewer or not evidence_refs or not explanation:
        raise ValueError("assessment requires an existing answer, reviewer and evidence")
    plan = attempt["context"].get("feedback_plan") if attempt["stage"] == "transfer" else None
    inconclusive = passed is None and plan and not critical_errors
    if (type(passed) is not bool and not inconclusive) or not isinstance(critical_errors, list):
        raise ValueError("a scheduled transfer review may be inconclusive; other assessments require a boolean")
    if any(e not in CRITICAL_ERRORS for e in critical_errors):
        raise ValueError("unknown critical error category")
    if passed and critical_errors:
        raise ValueError("critical errors require correction before passing")
    at = _time(recorded_at)
    if inconclusive and at < _time(_feedback_window(plan, attempt["recorded_at"])["due_at"]):
        raise ValueError("the scheduled observation cannot be closed before its first check")
    if at < _time(attempt["recorded_at"]):
        raise ValueError("assessment predates answer")
    if outcome_available_at and at < _time(outcome_available_at):
        raise ValueError("feedback not yet available at assessment time")
    if attempt["stage"] == "transfer" and passed:
        if not outcome_available_at or _time(outcome_available_at) <= _time(attempt["recorded_at"]):
            raise ValueError("transfer assessment needs a later available outcome")
    result = deepcopy(unit)
    result["assessments"].append({"attempt_id": attempt_id, "reviewer": reviewer,
        "passed": passed, "critical_errors": list(critical_errors),
        "evidence_refs": list(evidence_refs), "recorded_at": recorded_at,
        "explanation": explanation, "outcome_available_at": outcome_available_at})
    return result


def _feedback_window(plan, recorded_at):
    """Use the declared first check; the clock alone never proves an outcome."""
    start = plan["window_start_recorded_at"]
    end = plan["window_end"]
    due = plan["first_check_not_before"]
    if _time(start) != _time(recorded_at) or not _time(start) < _time(end) <= _time(due):
        raise ValueError("feedback window must start at the saved answer and end by its first check")
    return dict(start=start, end=end, due_at=due)


def learning_status(unit, as_of, *, available_source_ids=None):
    """Return review status at a cutoff, without exposing later answers/reviews."""
    cutoff = _time(as_of)
    if _time(unit["created_at"]) > cutoff:
        return {"id": unit["id"], "status": "not_created", "stages": {}}
    attempts = [a for a in unit["attempts"] if _time(a["recorded_at"]) <= cutoff]
    excluded = []
    if available_source_ids is not None:
        available_source_ids = set(available_source_ids)
        excluded.extend({"attempt_id": a["id"], "reason": "evidence_not_available"} for a in attempts
                        if not a.get("source_refs") or not set(a["source_refs"]).issubset(available_source_ids))
        attempts = [a for a in attempts if a.get("source_refs")
                    and set(a["source_refs"]).issubset(available_source_ids)]
    if unit.get("learner"):
        excluded.extend({"attempt_id": a["id"], "reason": "different_or_unknown_learner"} for a in attempts
                        if a.get("context", {}).get("learner_id") != unit["learner"]["id"])
        attempts = [a for a in attempts if a.get("context", {}).get("learner_id") == unit["learner"]["id"]]
    reviews = [r for r in unit["assessments"] if _time(r["recorded_at"]) <= cutoff
               and (not r.get("outcome_available_at") or _time(r["outcome_available_at"]) <= cutoff)
               and (available_source_ids is None or r.get("evidence_refs")
                    and set(r["evidence_refs"]).issubset(available_source_ids))]
    stages = {}
    scheduled_reviews = []
    for stage in STAGES:
        stage_attempts = [a for a in attempts if a["stage"] == stage]
        result = {"status": "pending", "attempt_id": None, "reason": "no_attempt"}
        # A later correction attempt supersedes a prior pass, while retaining it.
        if stage_attempts:
            a = max(enumerate(stage_attempts), key=lambda x: (_time(x[1]["recorded_at"]), x[0]))[1]
            rs = [r for r in reviews if r["attempt_id"] == a["id"]]
            result = {"status": "awaiting_review", "attempt_id": a["id"], "reason": "no_assessment"}
            if rs:
                r = max(enumerate(rs), key=lambda x: (_time(x[1]["recorded_at"]), x[0]))[1]
                review_status = {True: "passed", False: "needs_correction", None: "inconclusive"}
                result.update(status=review_status[r["passed"]], reason=r["explanation"],
                              critical_errors=r["critical_errors"], review_refs=list(r["evidence_refs"]))
            if stage in ("reconstruction", "delayed_review") and not a["independent"]:
                result.update(status="practice", reason="answer_was_not_independent")
            if stage == "transfer":
                context = a["context"]
                if context["outcome_known"]:
                    result.update(status="practice", reason="outcome_already_known")
                elif not rs:
                    result.update(status="awaiting_feedback", reason="frozen_before_feedback")
            if stage == "delayed_review":
                due = unit.get("delayed_review_due_at")
                if not due or _time(a["recorded_at"]) < _time(due):
                    result.update(status="practice", reason="delay_not_satisfied")
            result["answer"] = a["answer"]
            result["source_refs"] = a["source_refs"]
            plan = a.get("context", {}).get("feedback_plan")
            if stage == "transfer" and result["status"] == "awaiting_feedback" and plan:
                window = _feedback_window(plan, a["recorded_at"])
                scheduled_reviews.append(dict(id=unit["id"]+":feedback:"+a["id"],
                    kind="transfer_feedback", unit_id=unit["id"], attempt_id=a["id"],
                    due_at=window["due_at"], observation_window=dict(start=window["start"], end=window["end"]),
                    source_refs=list(a["source_refs"])))
        stages[stage] = result
    due = unit.get("delayed_review_due_at")
    if due and stages["delayed_review"]["status"] in ("pending", "practice", "needs_correction"):
        scheduled_reviews.append(dict(id=unit["id"]+":delayed", kind="delayed_review",
            unit_id=unit["id"], attempt_id=None, due_at=due,
            observation_window=None, source_refs=list(unit["source_refs"])))
    for item in scheduled_reviews:
        item["status"] = "due" if _time(item["due_at"]) <= cutoff else "waiting"
    mastered = all(v["status"] == "passed" for v in stages.values())
    return {"id": unit["id"], "status": "mastery_evidenced" if mastered else "in_progress",
            "learner": deepcopy(unit.get("learner")), "excluded_attempts": excluded,
            "stages": stages, "scheduled_reviews": scheduled_reviews,
            "next_stages": [k for k, v in stages.items() if v["status"] != "passed"],
            "interpretation": "reviewer evidence for this unit; not investment performance"}
