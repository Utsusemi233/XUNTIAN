"""Pure model routing. No imports of account, native, source reader or network."""
import json

BAR = "LATER_COMPLETE_BAR_CLOSE_ADVERSE_TICK_V1"
FUTURE_L1 = "RAW_SINA_L1_FIXED_SMALL_CAP_ADVERSE_TICK_RESEARCH_V1"
FUTURE_INTEGRATION = "FUTURE_RAW_L1_JOURNAL_NATIVE_V1_20261023"
LEGACY_MANIFEST = {
    "commissionRate": .0003, "minimumCommission": 5.0,
    "commissionIncludesExchangeHandling": True, "slippageBps": 5.0,
    "maximumBarParticipation": .01, "partialFills": False, "model": BAR,
    "rates": "SH_SZ_A_SHARE_ONLY_2022_07_01_ONWARD",
}


def route(plan):
    if type(plan) is not dict:
        raise ValueError("EXACT_FROZEN_PLAN_REQUIRED_FOR_MODEL_ROUTING")
    if "executionModel" not in plan:
        return "BAR"  # original undeclared plans keep the original bar contract
    model = plan["executionModel"]
    if type(model) is str:
        if model == BAR:
            return "BAR"
        if model == FUTURE_L1:
            return "FUTURE_L1"  # dedicated port still requires the complete identity
        raise ValueError("UNKNOWN_EXPLICIT_EXECUTION_MODEL")
    if type(model) is dict:
        if model == {"id": BAR} or model == LEGACY_MANIFEST:
            return "BAR"
        if model.get("id") == FUTURE_L1 and model.get("integration") == FUTURE_INTEGRATION:
            if "model" in model and model["model"] != FUTURE_L1:
                raise ValueError("CONFLICTING_EXPLICIT_EXECUTION_MODEL")
            return "FUTURE_L1"
    # Explicit null/empty/malformed metadata is not the legacy absent-key case.
    raise ValueError("UNKNOWN_OR_MALFORMED_EXPLICIT_EXECUTION_MODEL")


def require_generic_bar_plan(plan):
    selected = route(plan)
    if selected != "BAR":
        raise ValueError("FUTURE_L1_REQUIRES_DEDICATED_STAGE_NO_BAR_FALLBACK")
    return selected


def generic_stage_preflight(payload, request, digest):
    """Called under the real ledger lock, before ANY expiration/commit.

    An exact existing non-bar/unknown-model order is an authoritative old fact,
    not a new stage. Preserve that fact without expiring or recosting anything.
    Legacy/bar replay continues through the original code unchanged.
    """
    if type(request) is not dict or not isinstance(request.get("id"), str) or not request["id"]:
        raise ValueError("ORDER_ID_REQUIRED")
    old = next((o for o in payload["orders"] if o["id"] == request["id"]), None)
    plan = payload.get("plans", {}).get(request.get("planId"))
    if old:
        if old.get("requestHash") != digest(request):
            raise ValueError("IMMUTABLE_ORDER_ID_CONFLICT")
        try:
            selected = route(plan)
        except ValueError:
            return old  # read back the exact persisted fact; do not invent a model
        if selected != "BAR" or bar_intent_reason(plan,old) is not None:
            return old
        return None
    if not plan or request not in plan.get("orders", []):
        raise ValueError("EXACT_FROZEN_ORDER_TERMS_REQUIRED")
    require_generic_bar_plan(plan)
    require_bar_intent(plan,dict(request,costAssumptions=request.get("costAssumptions",LEGACY_MANIFEST)))
    return None


def bar_intent_reason(plan, order):
    """Read the authoritative plan AND persisted intent; no source-ready flags."""
    try:
        if route(plan) != "BAR":
            return "PLAN_MODEL_REQUIRES_NON_BAR_ROUTE"
    except ValueError:
        return "PLAN_MODEL_UNKNOWN_OR_MISSING"
    # Original bar intents have no integration tag. No new tag is silently
    # accepted as legacy; an added integration requires a future registry entry.
    if "executionIntegration" in order:
        return "ORDER_INTEGRATION_NOT_REGISTERED_FOR_BAR"
    if "executionModel" in order:
        try:
            if route({"executionModel":order["executionModel"]}) != "BAR":
                return "ORDER_MODEL_REQUIRES_NON_BAR_ROUTE"
        except ValueError:
            return "ORDER_MODEL_UNKNOWN"
    if order.get("costAssumptions") != LEGACY_MANIFEST:
        return "ORDER_COST_POLICY_NOT_COMPATIBLE_BAR"
    return None


def require_bar_intent(plan, order):
    reason = bar_intent_reason(plan, order)
    if reason is not None:
        raise ValueError(reason)


def partition_bar_intents(payload):
    """Compatible pending intents and all non-bar history for mark protection."""
    compatible, skipped = [], []
    for order in payload["orders"]:
        reason = bar_intent_reason(payload.get("plans",{}).get(order.get("planId")),order)
        if reason is not None:
            skipped.append({"orderId":order["id"],"planId":order.get("planId"),"symbol":order.get("symbol"),
                            "status":order.get("status"),"reason":reason})
        elif order["status"] == "STAGED_AWAITING_EXECUTION_EVIDENCE":
            compatible.append(order)
    return compatible, skipped


def expire_bar_intents(store, payload, wall):
    compatible, _ = partition_bar_intents(payload)
    # Preserve the existing expiry implementation, but give it only compatible
    # bar intents. Foreign/unknown orders remain the exact same dict objects.
    return store.expire_pending({"orders":compatible,"plans":payload.get("plans",{})},wall)


def dispatch_stage(plan, request, *, bar_stage, l1_stage=None, references=None, deadline_at=None):
    """Explicit writer integration hook; no account/profile or default live port.

    The patched generic stage independently checks its authoritative frozen
    journal plan; the dedicated L1 port independently checks its full identity.
    This selector is not source qualification, a freeze or a writer ACK.
    """
    if request not in plan.get("orders", []):
        raise ValueError("EXACT_FROZEN_ORDER_TERMS_REQUIRED")
    selected = route(plan)
    if selected == "BAR":
        if not callable(bar_stage):
            raise ValueError("EXPLICIT_BAR_STAGE_REQUIRED")
        return bar_stage(request, deadline_at=deadline_at)
    if not callable(l1_stage):
        raise ValueError("FUTURE_L1_PORT_REQUIRED_NO_BAR_FALLBACK")
    if references is None:
        raise ValueError("FUTURE_L1_ACTUAL_REFERENCES_REQUIRED")
    return l1_stage(request, references, deadline_at=deadline_at)


if __name__ == "__main__":
    print(json.dumps({"status": "UNBOUND_PURE_ROUTER", "accountActions": 0, "networkCalls": 0}))
