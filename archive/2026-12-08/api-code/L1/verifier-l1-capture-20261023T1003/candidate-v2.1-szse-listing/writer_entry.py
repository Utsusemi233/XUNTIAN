"""Explicit future-writer API. Import/direct CLI never selects an account.

No init, create, reset, plan import or funding API is exposed here.
Profile labels and package hashes are not authentication or a writer ACK.
"""
from pathlib import Path
import copy
import hashlib
import importlib.util
import json
import re

ROOT = Path(__file__).resolve().parent
ENTRY_SCHEMA = "EXPLICIT_EXISTING_FUTURE_L1_V2_WRITER_PROFILE"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _module(name):
    path = ROOT/(name+".py")
    spec = importlib.util.spec_from_file_location("_candidate_"+name+"_"+sha(path.read_bytes())[:16], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _verify_package(expected_manifest_sha):
    if type(expected_manifest_sha) is not str or not re.fullmatch(r"[0-9a-f]{64}", expected_manifest_sha):
        raise ValueError("EXPLICIT_PACKAGE_MANIFEST_SHA_REQUIRED")
    raw = (ROOT/"candidate_manifest.json").read_bytes()
    if sha(raw) != expected_manifest_sha:
        raise ValueError("CANDIDATE_MANIFEST_HASH_MISMATCH")
    manifest = json.loads(raw)
    if manifest.get("schema") != "FUTURE_L1_V2_CANDIDATE_FILES_NOT_DEPLOYMENT":
        raise ValueError("CANDIDATE_MANIFEST_SCHEMA_MISMATCH")
    for entry in manifest["files"]:
        path = (ROOT/entry["path"]).resolve()
        if not path.is_relative_to(ROOT.resolve()) or path.name in {"cli.py", "journal.jsonl", "state.json"}:
            raise ValueError("CANDIDATE_FILE_PATH_REJECTED")
        content = path.read_bytes()
        if len(content) != entry["bytes"] or sha(content) != entry["sha256"]:
            raise ValueError("CANDIDATE_FILE_HASH_MISMATCH_"+entry["path"])


def bind_explicit(profile):
    required = {"schema", "writerIdentity", "accountDirectory", "accountId", "genesisSha256",
                "packageManifestSha256", "executionModel", "valuationPolicy", "valuationCodeIdentity"}
    if type(profile) is not dict or set(profile) != required or profile["schema"] != ENTRY_SCHEMA:
        raise ValueError("EXPLICIT_COMPLETE_EXISTING_WRITER_PROFILE_REQUIRED")
    _verify_package(profile["packageManifestSha256"])
    directory = Path(profile["accountDirectory"])
    if not directory.is_absolute() or directory.resolve().is_relative_to(ROOT.resolve()):
        raise ValueError("EXISTING_ACCOUNT_OUTSIDE_CANDIDATE_PACKAGE_REQUIRED")
    execution, valuation = _module("future_l1"), _module("valuation_v2")
    if execution.model_identity(profile["executionModel"].get("policy", {})) != profile["executionModel"]:
        raise ValueError("COMPLETE_CANDIDATE_EXECUTION_MODEL_REQUIRED")
    if profile["valuationPolicy"] != valuation.POLICY or profile["valuationCodeIdentity"] != valuation.code_identity():
        raise ValueError("COMPLETE_CANDIDATE_VALUATION_IDENTITY_REQUIRED")
    common = {name: copy.deepcopy(profile[name]) for name in ("writerIdentity", "accountDirectory", "accountId", "genesisSha256")}
    engine_path = str(ROOT/"engine/src/paperlab")
    executable = execution.bind_existing(dict(common, schema="FUTURE_L1_BINDING_V1", enginePackageDir=engine_path))
    valuator = valuation.bind_existing(dict(common, schema="EXPLICIT_VALUATION_BINDING_V1", enginePackageDir=engine_path,
        valuationPolicy=copy.deepcopy(valuation.POLICY), codeIdentity=valuation.code_identity()))
    return ExistingWriter(executable, valuator, copy.deepcopy(profile))


class ExistingWriter:
    """Sequential calls by the original writer; no account creation methods."""
    def __init__(self, executable, valuator, profile):
        self._execution, self._valuation, self._profile = executable, valuator, profile

    def _frozen_plan(self, ref):
        _verify_package(self._profile["packageManifestSha256"])
        if type(ref) is not dict or set(ref) != {"path", "sha256"} or not re.fullmatch(r"[0-9a-f]{64}", str(ref["sha256"])):
            raise ValueError("EXACT_FROZEN_PLAN_REFERENCE_REQUIRED")
        name = Path(ref["path"]).name
        if not name.lower().endswith(".json") or re.search(r"credential|providers|secret|\.env", name, re.I):
            raise ValueError("FROZEN_PLAN_PATH_REJECTED")
        # Uses the unchanged project resolver. No account read in this helper.
        raw = self._execution.engine.storage.read_plan_source_bytes(ref["path"], ref["sha256"])
        plan = json.loads(raw.decode("utf-8-sig"))
        if (plan.get("classification") != "FORWARD_PLAN" or plan.get("authorTrack") != "PRINCIPAL" or
            plan.get("executionModel") != self._profile["executionModel"]):
            raise ValueError("EXACT_CANDIDATE_FROZEN_PRINCIPAL_PLAN_REQUIRED")
        return plan

    def stage(self, plan_ref, order, source_references, *, deadline_at=None):
        plan = self._frozen_plan(plan_ref)
        if order.get("planId") != plan.get("id") or order not in plan.get("orders", []):
            raise ValueError("EXACT_ORDER_FROM_SUPPLIED_FROZEN_PLAN_REQUIRED")
        self._execution._required_writer_plan = {"id": plan["id"], "sha256": plan_ref["sha256"]}
        try:
            return self._execution.stage(order, source_references, deadline_at=deadline_at)
        finally:
            self._execution._required_writer_plan = None

    def observe(self, plan_ref, request, *, deadline_at=None):
        plan = self._frozen_plan(plan_ref)
        if request.get("orderId") not in {order["id"] for order in plan.get("orders", [])}:
            raise ValueError("OBSERVED_ORDER_MUST_BELONG_TO_SUPPLIED_FROZEN_PLAN")
        self._execution._required_writer_plan = {"id": plan["id"], "sha256": plan_ref["sha256"]}
        try:
            return self._execution.observe(request, deadline_at=deadline_at)
        finally:
            self._execution._required_writer_plan = None

    def value(self, request, *, deadline_at=None):
        _verify_package(self._profile["packageManifestSha256"])
        return self._valuation.value(request, deadline_at=deadline_at)


if __name__ == "__main__":
    print(json.dumps({"status": "UNBOUND_EXPLICIT_FUTURE_L1_V2_WRITER", "accountActions": 0,
                      "networkCalls": 0, "newPlansOrOrders": 0, "fundingApi": False}))
