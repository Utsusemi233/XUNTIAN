"""Frozen, time-gated policy states -> explicit actions -> native NAV rewards.

This is a consumer of ResearchSimulation, not a second broker or training loop.
Optional Gym integration maps its JSON observations/actions to numeric spaces.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math

from .market import next_planned_session, timestamp
from .simulation import CLASSIFICATION, MODEL, ResearchSimulation


def _copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _version_clock(versions, cutoff):
    for name in ("features", "model", "prompt", "policy"):
        value = versions.get(name)
        if not isinstance(value, dict) or not value.get("id") or not value.get("version"):
            raise ValueError("FROZEN_VERSION_REQUIRED:" + name)
        if not value.get("generated_at") or not value.get("available_at"):
            raise ValueError("VERSION_CLOCK_UNKNOWN:" + name)
        if max(timestamp(value[k]) for k in ("generated_at", "available_at")) > cutoff:
            raise ValueError("VERSION_AFTER_STATE_CUTOFF:" + name)


def freeze_features(records, *, names, cutoff, versions, evidence=()):
    """Select only visible versions of numeric features; preserve missing masks.

    Source-backed news/reflections/sentiment/labels require all source_refs in
    evidence with known availability. A label additionally requires a known
    mature_at and status=matured. Unknown and zero remain different states.
    """
    boundary = timestamp(cutoff)
    _version_clock(versions, boundary)
    if len(names) != len(set(names)):
        raise ValueError("DUPLICATE_FEATURE_NAME")
    sources = {s["id"]: s for s in evidence}
    if len(sources) != len(evidence):
        raise ValueError("DUPLICATE_FEATURE_EVIDENCE_ID")
    visible, exclusions, ids = {n: [] for n in names}, [], set()
    source_cache = {}

    def source_clocks(ref, visiting):
        if ref in visiting:
            raise ValueError("CYCLIC_POLICY_FEATURE_EVIDENCE")
        if ref in source_cache:
            return source_cache[ref]
        source = sources.get(ref)
        if not source or source.get("available_at") is None:
            return None
        clocks = [timestamp(source["available_at"])]
        if source.get("generated_at"):
            clocks.append(timestamp(source["generated_at"]))
        for dependency in source.get("source_refs", []):
            inherited = source_clocks(dependency, visiting | {ref})
            if inherited is None:
                return None
            clocks.extend(inherited)
        source_cache[ref] = clocks
        return clocks

    for record in records:
        identity, name = record["id"], record["name"]
        if identity in ids:
            raise ValueError("DUPLICATE_FEATURE_RECORD_ID")
        ids.add(identity)
        if name not in visible:
            continue
        reason, clocks = None, []
        if record.get("version") != versions["features"]["version"]:
            reason = "feature_version_mismatch"
        for key in ("generated_at", "available_at", "evidence_available_at"):
            if record.get(key) is None:
                reason = reason or "feature_clock_unknown"
            else:
                clocks.append(timestamp(record[key]))
        refs = record.get("source_refs", [])
        if record.get("kind") in {"news", "reflection", "sentiment", "label"} and not refs:
            reason = reason or "feature_evidence_missing"
        for ref in refs:
            inherited = source_clocks(ref, set())
            if inherited is None:
                reason = reason or "feature_evidence_unknown"
                continue
            clocks.extend(inherited)
        if record.get("kind") == "label":
            if record.get("status") != "matured" or not record.get("mature_at"):
                reason = reason or "label_not_matured"
            else:
                clocks.append(timestamp(record["mature_at"]))
        if clocks and max(clocks) > boundary:
            reason = reason or "feature_after_cutoff"
        if record.get("value") is None:
            reason = reason or "feature_missing"
        elif not _finite(record["value"]):
            raise ValueError("FEATURE_MUST_BE_FINITE_NUMERIC_OR_NULL")
        if reason:
            exclusions.append({"id": identity, "name": name, "reason": reason})
        else:
            visible[name].append((timestamp(record["generated_at"]), max(clocks), identity, record))
    values, missing, selected = {}, {}, []
    for name in names:
        chosen = max(visible[name], key=lambda x: x[:3]) if visible[name] else None
        values[name] = chosen[3]["value"] if chosen else None
        missing[name] = chosen is None
        if chosen:
            selected.append({"id": chosen[2], "name": name, "kind": chosen[3].get("kind"),
                             "generated_at": chosen[3]["generated_at"],
                             "effective_available_at": chosen[1].isoformat(),
                             "source_refs": list(chosen[3].get("source_refs", []))})
    return {"cutoff": cutoff, "names": list(names), "values": values,
            "missing_mask": missing, "selected": selected, "exclusions": exclusions,
            "normalization": "identity_no_statistics_fitted"}


def research_features(research, *, research_symbol, feature_version):
    """Consume B02/research.py output, keeping computed and source clocks.

    No sentiment classifier is invented. event_score is an event feature, and a
    missing sentiment record remains missing in any schema that requests it.
    """
    signals, packet = research["signals"], research["packet"]
    generated = signals["common"]["generated_at"]
    factors = next(r for r in signals["factors"]["rows"] if r["symbol"] == research_symbol)
    snapshot = packet["market_snapshot"]
    market_ref = "market:" + snapshot["id"]
    evidence = [{"id": market_ref, "available_at": factors.get("available_at"), "generated_at": None}]
    evidence.extend(_copy(o) for kind in ("sources", "viewpoints", "reflections") for o in packet.get(kind, []))
    records = []
    for name, value in {**factors["raw"], "factor_score": factors["factor_score"]}.items():
        records.append({"id": snapshot["id"] + ":" + research_symbol + ":" + name,
                        "name": name, "kind": "factor", "value": value, "version": feature_version,
                        "generated_at": generated, "available_at": generated,
                        "evidence_available_at": factors.get("available_at"), "source_refs": [market_ref]})
    event = next(r for r in signals["branches"]["event_only"]["rows"] if r["symbol"] == research_symbol)
    event_times = [e["available_at"] for e in event["events"] if e.get("available_at")]
    records.append({"id": snapshot["id"] + ":" + research_symbol + ":event_score", "name": "event_score",
                    "kind": "news", "value": event["event_score"], "version": feature_version,
                    "generated_at": generated, "available_at": generated,
                    "evidence_available_at": max(event_times, key=timestamp) if event_times else None,
                    "source_refs": event["source_refs"]})
    return {"records": records, "evidence": evidence, "snapshot_id": snapshot["id"],
            "research_symbol": research_symbol, "generated_at": generated}


def nav_reward(before, after, *, config, initial_capital, execution_statuses=(), valuation_complete=True):
    """Reward already-net native NAV change; paid fees are never deducted twice."""
    allowed = {"version", "generated_at", "available_at", "scale", "drawdown_increase_coefficient", "rejection_penalty_cny"}
    if set(config) != allowed or not config.get("version"):
        raise ValueError("EXPLICIT_REWARD_CONFIGURATION_REQUIRED")
    for key in ("scale", "drawdown_increase_coefficient", "rejection_penalty_cny"):
        if not _finite(config[key]) or config[key] < 0:
            raise ValueError("INVALID_REWARD_WEIGHT")
    if config["scale"] <= 0:
        raise ValueError("REWARD_SCALE_MUST_BE_POSITIVE")
    fees = round(after["execution_fees"] - before["execution_fees"], 6)
    if not valuation_complete:
        return {"status": "unavailable_valuation", "value": None, "base_delta_cny": None,
                "fees_already_in_nav_cny": fees, "eligible_for_learning": False,
                "version": config["version"]}
    base = round(after["totalValue"] - before["totalValue"], 6)
    drawdown = config["drawdown_increase_coefficient"] * max(0, after["drawdown"] - before["drawdown"]) * initial_capital
    rejected = sum(s in {"UNFILLED", "EXPIRED", "REJECTED"} for s in execution_statuses)
    rejection = config["rejection_penalty_cny"] * rejected
    return {"status": "available", "base_delta_cny": base,
            "drawdown_penalty_cny": round(drawdown, 6), "rejection_penalty_cny": rejection,
            "fees_already_in_nav_cny": fees, "value": round((base - drawdown - rejection) * config["scale"], 9),
            "eligible_for_learning": True, "version": config["version"]}


def _objective(account, symbol):
    position = next((p for p in account["positions"] if p["symbol"] == symbol), None)
    return {"cash_cny": account["cash"], "nav_cny": account["totalValue"],
            "position_quantity": position["quantity"] if position else 0,
            "sellable_quantity": position["sellableBeforeLabReservations"] if position else 0,
            "drawdown": account["drawdown"], "paid_fees_cny": account["execution_fees"]}


class PolicyEpisode:
    """One ordered synthetic trajectory; the opening vault is never in state()."""

    def __init__(self, *, paperlab_source, initial_checkpoint, frames, feature_names,
                 versions, reward_config, symbol):
        self.paperlab_source = paperlab_source
        self.initial_checkpoint = _copy(initial_checkpoint)
        self._frames, self.feature_names = _copy(frames), list(feature_names)
        self.versions, self.reward_config, self.symbol = _copy(versions), _copy(reward_config), symbol
        if not frames or len({f["id"] for f in frames}) != len(frames):
            raise ValueError("UNIQUE_NONEMPTY_TRAJECTORY_FRAMES_REQUIRED")
        cutoffs = [timestamp(f["cutoff"]) for f in frames]
        if any(a >= b for a, b in zip(cutoffs, cutoffs[1:])):
            raise ValueError("TRAJECTORY_CUTOFFS_MUST_INCREASE")
        for frame in frames:
            if timestamp(frame["generated_at"]) < timestamp(frame["cutoff"]):
                raise ValueError("STATE_GENERATION_PRECEDES_CUTOFF")
        self._binding = _hash({"frames": self._frames, "versions": self.versions,
                               "reward": self.reward_config, "feature_names": self.feature_names, "symbol": symbol})
        self.reset()

    def reset(self):
        self.engine = ResearchSimulation.from_checkpoint(self.initial_checkpoint, paperlab_source=self.paperlab_source)
        if self.engine.config["classification"] != CLASSIFICATION:
            raise ValueError("SYNTHETIC_POLICY_EPISODE_REQUIRED")
        nav_reward(self.engine.state(), self.engine.state(), config=self.reward_config,
                   initial_capital=self.engine.config["capital"])
        self.index, self.transitions, self._state_cache = 0, [], None
        self._records = {}
        self.ended = False
        return self.state()

    def state(self):
        if self.ended or self.index >= len(self._frames):
            return None
        if self._state_cache is not None:
            return _copy(self._state_cache)
        frame = self._frames[self.index]
        boundary = timestamp(frame["cutoff"])
        if timestamp(self.engine.clock) > boundary:
            raise ValueError("ACCOUNT_STATE_AFTER_FEATURE_CUTOFF")
        for key in ("generated_at", "available_at"):
            if not self.reward_config.get(key) or timestamp(self.reward_config[key]) > boundary:
                raise ValueError("REWARD_CONFIGURATION_AFTER_CUTOFF_OR_UNKNOWN")
        features = freeze_features(frame.get("features", []), names=self.feature_names, cutoff=frame["cutoff"],
                                   versions=self.versions, evidence=frame.get("evidence", []))
        account = self.engine.state()
        objective = _objective(account, self.symbol)
        # Missing values get a numeric transport placeholder AND a separate mask.
        vector = [features["values"][n] if not features["missing_mask"][n] else 0.0 for n in self.feature_names]
        vector += [float(features["missing_mask"][n]) for n in self.feature_names]
        vector += [float(v) for v in objective.values()]
        layout = ["feature:" + n for n in self.feature_names] + ["missing:" + n for n in self.feature_names] + list(objective)
        state = {"id": frame["id"], "snapshot_id": frame["snapshot_id"], "symbol": self.symbol,
                 "cutoff": frame["cutoff"], "generated_at": frame["generated_at"],
                 "features": features, "account": objective, "account_observed_at": self.engine.clock,
                 "account_hash": _hash(account), "versions": self.versions, "version_hash": _hash(self.versions),
                 "observation_vector": vector, "observation_layout": layout,
                 "normalization": "identity_frozen_no_training_statistics", "classification": CLASSIFICATION}
        self._state_cache = _copy(state)
        return _copy(state)

    def step(self, action, *, transition_id=None):
        """WAIT is valid; TARGET is a frozen desired quantity, not a fill promise."""
        request = _copy(action)
        if request.get("kind") not in {"WAIT", "TARGET"} or (request["kind"] == "TARGET" and
                (type(request.get("target_quantity")) is not int or request["target_quantity"] < 0)):
            raise ValueError("WAIT_OR_NONNEGATIVE_INTEGER_TARGET_REQUIRED")
        if transition_id in self._records:
            old = self._records[transition_id]
            if old["action_hash"] != _hash(request):
                raise ValueError("IMMUTABLE_POLICY_TRANSITION_CONFLICT")
            return {**_copy(old), "idempotent_replay": True, "applied_this_call": False, "reward_eligible_this_call": False}
        if self.ended:
            raise RuntimeError("POLICY_EPISODE_FINISHED_RESET_REQUIRED")
        frame = self._frames[self.index]
        transition_id = transition_id or frame["id"]
        if transition_id != frame["id"]:
            raise ValueError("TRANSITION_ID_MUST_MATCH_CURRENT_FRAME")
        if self._binding != _hash({"frames": self._frames, "versions": self.versions,
                                   "reward": self.reward_config, "feature_names": self.feature_names, "symbol": self.symbol}):
            raise ValueError("FROZEN_POLICY_EPISODE_CHANGED")
        state = self.state()
        before = self.engine.state()
        if state["account_hash"] != _hash(before):
            raise ValueError("ACCOUNT_CHANGED_AFTER_POLICY_OBSERVATION")
        ready = max(frame["cutoff"], frame["generated_at"], key=timestamp)
        opening = frame["execution"]
        if opening["session"] != next_planned_session(self.engine.config["calendar"], ready):
            raise ValueError("FRAME_MUST_USE_FIXED_NEXT_PLANNED_OPEN")
        if self.index + 1 < len(self._frames) and timestamp(opening["as_of"]) > timestamp(self._frames[self.index + 1]["cutoff"]):
            raise ValueError("EXECUTION_OBSERVATION_AFTER_NEXT_DECISION")
        intent = None
        if request["kind"] == "TARGET":
            terms = frame["intent_terms"]
            intent = {**terms, "id": "policy:" + transition_id,
                      "symbol": self.symbol, "snapshot_id": frame["snapshot_id"],
                      "judgment": {"id": "judgment:" + transition_id, "snapshot_id": frame["snapshot_id"],
                                   "feature_values": state["features"]["values"],
                                   "missing_mask": state["features"]["missing_mask"], "versions": self.versions},
                      "target_version": self.versions["policy"]["version"] + ":" + transition_id,
                      "target_quantity": request["target_quantity"], "decision_ready_at": ready,
                      "execution_model": MODEL}
            self.engine.register_intent(intent)
        result = self.engine.execute_open(opening["session"], opening["quotes"], opening["capacities"],
                                           as_of=opening["as_of"], corporate_actions=opening.get("corporate_actions"))
        after = self.engine.state()
        reward = nav_reward(before, after, config=self.reward_config, initial_capital=self.engine.config["capital"],
                            execution_statuses=[r["status"] for r in result["results"]],
                            valuation_complete=result["valuation_complete"])
        self.index += 1
        self.ended = self.index >= len(self._frames) or not reward["eligible_for_learning"]
        self._state_cache = None
        record = {"id": transition_id, "state": state, "action": request, "action_hash": _hash(request),
                  "intent": intent, "execution": result, "account_before": before, "account_after": after,
                  "reward": {**reward, "available_at": opening["as_of"]}, "done": self.ended,
                  "terminal_observation_vector": state["observation_vector"][:2 * len(self.feature_names)] + list(_objective(after, self.symbol).values()),
                  "truncated": not reward["eligible_for_learning"], "idempotent_replay": False,
                  "applied_this_call": True, "reward_eligible_this_call": reward["eligible_for_learning"]}
        self.transitions.append(_copy(record))
        self._records[transition_id] = _copy(record)
        return {**_copy(record), "next_state": self.state()}

    def trajectory(self):
        eligible = all(r["reward"]["eligible_for_learning"] for r in self.transitions)
        return {"classification": CLASSIFICATION, "versions": self.versions, "version_hash": _hash(self.versions),
                "episode_hash": self._binding, "initial_checkpoint_hash": self.initial_checkpoint["sha256"],
                "transitions": _copy(self.transitions), "steps": len(self.transitions),
                "complete_horizon": self.index == len(self._frames), "reward_available": eligible,
                "total_reward": round(sum(r["reward"]["value"] for r in self.transitions), 9) if eligible else None,
                "native_account": self.engine.state(), "native_checkpoint": self.engine.checkpoint(),
                "training_status": "NOT_TRAINED_SYNTHETIC_MECHANISM_TRACE"}


def decide_policy(state, specification):
    """Small frozen baselines and a numeric-feature gate; no learned weights."""
    kind = specification["kind"]
    if kind == "cash":
        target = 0
    elif kind == "fixed_target":
        target = specification["target_quantity"]
    elif kind == "feature_gate":
        name = specification["feature"]
        if state["features"]["missing_mask"].get(name, True):
            return {"kind": "WAIT", "reason": "feature_missing"}
        score = state["features"]["values"][name]
        if score == 0:
            return {"kind": "WAIT", "reason": "known_neutral_feature"}
        target = specification["target_quantity"] if score > 0 else 0
    else:
        raise ValueError("UNREGISTERED_FIXED_POLICY_KIND")
    if target == state["account"]["position_quantity"]:
        return {"kind": "WAIT", "reason": "already_at_target"}
    return {"kind": "TARGET", "target_quantity": target, "reason": kind}


def compare_policies(*, paperlab_source, initial_checkpoint, frames, feature_names, versions,
                     reward_config, symbol, policies):
    """Clone exactly one native start and share all market/cost inputs."""
    trajectories = []
    for specification in policies:
        policy_versions = _copy(versions)
        policy_versions["policy"] = {key: specification[key] for key in ("id", "version", "generated_at", "available_at")}
        episode = PolicyEpisode(paperlab_source=paperlab_source, initial_checkpoint=initial_checkpoint,
                                frames=frames, feature_names=feature_names, versions=policy_versions,
                                reward_config=reward_config, symbol=symbol)
        while not episode.ended:
            state = episode.state()
            episode.step(decide_policy(state, specification), transition_id=state["id"])
        trajectories.append({"policy": _copy(specification), "trajectory": episode.trajectory()})
    return {"classification": CLASSIFICATION, "initial_checkpoint_hash": initial_checkpoint["sha256"],
            "shared_frames_hash": _hash(frames), "shared_reward_config": _copy(reward_config),
            "comparable_complete_horizon": all(t["trajectory"]["complete_horizon"] and t["trajectory"]["reward_available"] for t in trajectories),
            "policies": trajectories, "economic_evaluation": "NOT_EVALUATED_SYNTHETIC_ONLY"}


def make_gym_env(episode, *, target_quantities=(0, 1000)):
    """Optional thin Gymnasium consumer; no trainer, fitting or FinRL ledger."""
    import gymnasium as gym
    import numpy as np
    targets = list(target_quantities)
    if any(type(q) is not int or q < 0 for q in targets):
        raise ValueError("INVALID_DISCRETE_POLICY_TARGETS")

    class NativePolicyGym(gym.Env):
        def __init__(self):
            self.episode = episode
            self.action_space = gym.spaces.Discrete(len(targets) + 1)
            self.observation_space = gym.spaces.Box(low=-np.inf, high=np.inf,
                                                   shape=(len(episode.state()["observation_vector"]),), dtype=np.float32)
            self._last = None

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            state = self.episode.reset()
            self._last = np.asarray(state["observation_vector"], dtype=np.float32)
            return self._last.copy(), {"policy_state": state, "training_allowed": False}

        def step(self, action):
            if not self.action_space.contains(action):
                raise ValueError("ACTION_OUTSIDE_DISCRETE_TARGET_SPACE")
            action = int(action)
            request = {"kind": "WAIT"} if action == 0 else {"kind": "TARGET", "target_quantity": targets[action - 1]}
            transition = self.episode.step(request)
            state = transition["next_state"]
            if state is not None:
                self._last = np.asarray(state["observation_vector"], dtype=np.float32)
            else:
                self._last = np.asarray(transition["terminal_observation_vector"], dtype=np.float32)
            reward = transition["reward"]
            # Unavailable valuation ends the rollout. Zero is only a required
            # transport placeholder, explicitly ineligible as a learning sample.
            value = reward["value"] if reward["eligible_for_learning"] else 0.0
            return (self._last.copy(), float(value), bool(transition["done"] and not transition["truncated"]),
                    bool(transition["truncated"]), {"transition": transition, "reward_valid": reward["eligible_for_learning"],
                                                   "training_allowed": False})

    return NativePolicyGym()
