"""Locked decision-time checks; no source certification or account access."""
from datetime import datetime, timedelta

TIMING_GUARD = "LOCKED_FORWARD_TIMING_20261023"
R006_ID = "principal_ysc2_20261023_r006_demingli_v1"
R006_SHA = "270f1ef86c53269986382403f6480172ca9164711d9c9230e349c2515e1eb86f"


def instant(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("EXECUTION_TIMING_TIMEZONE_REQUIRED")
    return value


def check_deadline(at, deadline_at=None, *, not_before=None):
    at = instant(at)
    if not_before is not None and at < instant(not_before):
        raise ValueError("EXECUTION_CLOCK_MOVED_BACKWARD")
    if deadline_at is not None and at > instant(deadline_at):
        raise ValueError("EXECUTION_DEADLINE_EXCEEDED")
    return at


def check_stage_time(plan, order, at, deadline_at=None, *, not_before=None):
    """Called under the ledger lock immediately before accepting new intent.

    The sampled instant is also the persisted stagedAt. Return/IO completion
    time is separate. An explicit deadline can only tighten the frozen plan.
    """
    at = check_deadline(at, deadline_at, not_before=not_before)
    if at < instant(plan["decisionSavedAt"]):
        raise ValueError("ORDER_STAGE_BEFORE_PLAN_SAVE_DENIED")
    if plan.get("executionNotBefore") and at < instant(plan["executionNotBefore"]):
        raise ValueError("ORDER_STAGE_BEFORE_EXECUTION_WINDOW")
    last = plan.get("preStageResearchCondition", {}).get("stageNoLaterThan")
    if last is not None and at > instant(last):
        raise ValueError("FROZEN_STAGE_DEADLINE_EXCEEDED")
    if at >= instant(order["expiresAt"]):
        raise ValueError("ORDER_ALREADY_EXPIRED")
    if plan.get("decisionScopeExpiresAt") and at >= instant(plan["decisionScopeExpiresAt"]):
        raise ValueError("PLAN_SCOPE_EXPIRED")
    return at


def check_fill_time(plan, order, bar, at, deadline_at=None, *, not_before=None):
    """Check the actual simulated-fill decision, after source reading/matching.

    Only the exact frozen R006 has the ten-second observation policy below.
    Other plans retain their own rules; explicit deadlines and expiry still
    apply. This function never turns a bar into qualified source evidence.
    """
    at = check_deadline(at, deadline_at, not_before=not_before)
    check_stage_time(plan, order, instant(order["stagedAt"]))
    if at >= instant(order["expiresAt"]):
        raise ValueError("ORDER_EXPIRED_BEFORE_SIMULATED_EXECUTION")
    if plan.get("decisionScopeExpiresAt") and at >= instant(plan["decisionScopeExpiresAt"]):
        raise ValueError("PLAN_EXPIRED_BEFORE_SIMULATED_EXECUTION")
    if at < instant(order["stagedAt"]):
        raise ValueError("EXECUTION_CLOCK_PRECEDES_STAGE")
    end, received = instant(bar["endAt"]), instant(bar["actualObtainedAt"])
    if max(end, received) > at:
        raise ValueError("SOURCE_NOT_YET_AVAILABLE_AT_EXECUTION")
    if (at - end).total_seconds() > 120 or (at - received).total_seconds() > 120:
        raise ValueError("SOURCE_STALE_AT_SIMULATED_EXECUTION")
    if plan.get("id") == R006_ID:
        if plan.get("fileSha256") != R006_SHA:
            raise ValueError("FROZEN_R006_TIMING_POLICY_HASH_MISMATCH")
        spec = plan["observationPlan"]
        intervals = [tuple(instant(x) for x in s.split("/")) for s in spec["barIntervals"]]
        pair = (instant(bar["startAt"]), instant(bar["endAt"]))
        matches = [i for i, candidate in enumerate(intervals) if candidate == pair]
        if len(matches) != 1 or len(spec["targetCalls"]) != len(intervals):
            raise ValueError("FROZEN_OBSERVATION_INTERVAL_REQUIRED")
        due = instant(spec["targetCalls"][matches[0]])
        # Original R006 latePolicy: each call may be at most ten seconds late.
        if not due <= at <= due + timedelta(seconds=10):
            raise ValueError("FROZEN_OBSERVATION_WINDOW_EXCEEDED")
    return at
