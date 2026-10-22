"""Read-only source inventory for the verifier handoff; never executes the lab."""
import ast
import hashlib
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

OUT = Path(__file__).resolve().parent
LAB = Path(r"E:\Xuntian\PaperTradingLab")
RESEARCH = Path(r"E:\Xuntian\Research")
MAIN = RESEARCH / "2026-10-19_夜间全市场剧本研究"
LOGS = Path(r"D:\17835\Documents\证券比赛\J神认知链研究库\05_新版JSkill研究\2026-09-15_靳卫萍学习录音")
ACCOUNT = LAB / "data/accounts/paper_cny_10000000_v1"
CHAT = Path(r"C:\Users\17835\.codex\sessions\2026\10\22\rollout-2026-10-22T01-39-12-01a15f8b-b0d9-7b70-a3b8-9844f42e2d53.jsonl")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def save(name, value):
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def iter_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from iter_strings(item)


def fingerprint(path, category):
    a = path.stat()
    data = path.read_bytes()
    b = path.stat()
    return {
        "path": str(path), "category": category, "bytes": len(data), "sha256": sha(data),
        "mtimeNsAtRead": b.st_mtime_ns,
        "stableDuringRead": a.st_size == b.st_size == len(data) and a.st_mtime_ns == b.st_mtime_ns,
        "copiedToHandoff": False,
    }


def main():
    captured = datetime.now().astimezone().isoformat()
    journal = ACCOUNT / "journal.jsonl"
    raw = journal.read_bytes()
    assert raw.endswith(b"\n"), "journal trailing newline required"
    events = [json.loads(line) for line in raw.splitlines()]
    previous = "0" * 64
    for i, event in enumerate(events, 1):
        body = {k: v for k, v in event.items() if k != "hash"}
        assert event["sequence"] == i and event["previousHash"] == previous
        assert sha(canonical(body).encode()) == event["hash"]
        assert sha(event["payload"]["nativeState"].encode()) == event["payload"]["nativeStateSha256"]
        assert event["payload"]["accountId"] == "paper_cny_10000000_v1"
        previous = event["hash"]
    payload = events[-1]["payload"]
    assert load(ACCOUNT / "state.json") == payload
    assert len(events) == 13 and previous == "8728ac3e30f55ff9d8c79b239053ac5370c328f7168c14f5b26d603159b75c88"
    assert payload["summary"]["cash"] == payload["summary"]["totalValue"] == 10000000
    assert payload["summary"]["positions"] == [] and payload["trades"] == [] and payload["fees"] == 0
    assert len(payload["plans"]) == 5 and len(payload["orders"]) == 1
    assert payload["orders"][0]["status"] == "CANCELLED" and payload["orders"][0]["reservedCash"] == 0

    scopes = [
        (LAB, "lab_source_data_vendor"),
        (RESEARCH / "2026-10-22_千万模拟账户与无前视回放", "engineering_reports_and_originals"),
        (MAIN / "150_0940市场复核与新模拟计划/验证员新计划回执", "p150_execution"),
        (MAIN / "151_新旧JJ同输入前瞻与当前反馈/上市资格缺口修复", "p151_listing_fix"),
        (MAIN / "153_午前修复与买方变化/模拟实操回执", "p153_execution"),
        (MAIN / "157_午后执行前推演与来源学习/模拟执行准备", "p157_preparation"),
        (MAIN / "158_午后第一反应与模拟执行/实际模拟执行", "p158_execution"),
        (MAIN / "161_午后路径与存储业务核对/模拟执行准备", "p161_preparation"),
        (MAIN / "161_午后路径与存储业务核对/实际模拟执行", "p161_execution"),
        (MAIN / "162_反弹扩散与限价机会成本/执行源契约离线诊断", "p162_diagnosis"),
        (MAIN / "163_尾盘检验与来源补课/分钟源契约取证", "p163_contract_evidence"),
    ]
    paths = {}
    for root, category in scopes:
        if root.exists():
            for path in root.rglob("*"):
                if path.is_file() and not any(x in {".venv", "__pycache__", ".git"} for x in path.relative_to(root).parts):
                    paths[str(path)] = (path, category)
    for path in [LOGS / "用户对话原文_持续追加.md", LOGS / "助手核心回复_持续追加.md"]:
        if path.exists():
            paths[str(path)] = (path, "shared_append_only_conversation_log")
    for plan in payload["plans"].values():
        for key in ["sourcePath", "sourceBytesArchive", "inputReference", "researchReference"]:
            if plan.get(key):
                p = Path(plan[key])
                if p.is_file():
                    paths[str(p)] = (p, "formal_plan_original_or_reference")

    refs, missing, blocked = [], [], []
    scanned = set()
    # Follow exact existing file-valued references only, inside project evidence roots.
    # Never inspect configuration/credential contents or expand arbitrary directories.
    for depth in range(12):
        pending = [(p, c) for p, c in list(paths.values()) if str(p) not in scanned and p.suffix.lower() == ".json"]
        if not pending:
            break
        for p, category in pending:
            scanned.add(str(p))
            if p.stat().st_size > 20_000_000:
                continue
            try:
                obj = load(p)
            except (ValueError, UnicodeError):
                continue
            for s in iter_strings(obj):
                if not re.match(r"^[ED]:[\\/]", s) or "\n" in s or len(s) > 1200:
                    continue
                q = Path(s)
                if not (str(q).lower().startswith(str(RESEARCH).lower()) or str(q).lower().startswith(str(LAB).lower())):
                    continue
                if any(x.lower() in {".env", "auth.json", "config.toml", "credentials.json"} for x in q.parts):
                    blocked.append({"from": str(p), "path": str(q), "reason": "configuration_location_only"})
                    continue
                edge = {"from": str(p), "to": str(q), "depth": depth + 1, "exists": q.exists(), "isFile": q.is_file()}
                refs.append(edge)
                if q.is_file() and str(q) not in paths:
                    paths[str(q)] = (q, "external_evidence_reference")
                elif not q.exists():
                    missing.append(edge)

    entries = [fingerprint(p, c) for p, c in sorted(paths.values(), key=lambda x: str(x[0]).lower())]
    save("artifact_inventory.json", {
        "schemaVersion": 1, "capturedAt": captured, "scope": "complete verifier-owned scopes plus exact JSON file-reference closure",
        "originalsMovedOrModified": False, "originalArtifactsCopied": False,
        "excluded": [".venv binaries", "__pycache__", ".git", "credential contents", "other roles' complete global freeze inventory"],
        "scopes": [{"path": str(p), "category": c, "exists": p.exists()} for p, c in scopes],
        "files": entries,
        "stats": {"files": len(entries), "bytes": sum(x["bytes"] for x in entries), "categories": dict(Counter(x["category"] for x in entries))},
        "mutableFiles": "developer and shared conversation logs are append-only; hash is the captured byte snapshot, not a future live-file guarantee",
    })
    unique_refs = {(x["from"], x["to"]): x for x in refs}
    save("external_reference_graph.json", {"capturedAt": captured, "edges": list(unique_refs.values()), "missing": missing, "blockedConfigurationReferences": blocked,
          "limitation": "exact file-valued JSON references only; Markdown inline paths and code constants additionally listed in README/code_platform_inventory, not claimed automatically closed"})

    plans = []
    for plan in sorted(payload["plans"].values(), key=lambda x: x["importedAt"]):
        a, b = Path(plan["sourcePath"]), Path(plan["sourceBytesArchive"])
        assert sha(a.read_bytes()) == sha(b.read_bytes()) == plan["fileSha256"]
        plans.append({k: plan[k] for k in ["id", "decisionSavedAt", "importedAt", "decisionScopeExpiresAt", "fileSha256", "sourcePath", "sourceBytesArchive", "orders", "preStageResearchCondition"] if k in plan})
    save("account_and_formal_freezes.json", {
        "capturedAt": captured, "accountId": payload["accountId"], "sourceDirectory": str(ACCOUNT),
        "authority": "journal.jsonl; state.json is a cache", "journalEvents": len(events), "journalTip": previous,
        "journalSha256": sha(raw), "summary": payload["summary"], "initialCapital": payload["initialCapital"],
        "createdAt": payload["createdAt"], "performanceStartNotBefore": payload["performanceStartNotBefore"],
        "fees": payload["fees"], "trades": payload["trades"], "orders": payload["orders"], "formalPlans": plans,
        "observations": [{k: v.get(k) for k in ["id", "status", "observedAt", "sourceGaps"]} for v in payload.get("observations", {}).values()],
        "calendarStatus": payload["calendarStatus"], "accountCalendar": payload["calendar"],
        "noNativeEngineRestoreRunThisTask": True, "validationThisTask": "pure JSON hash-chain/nativeState-digest/cache consistency; no engine invocation, no experiment",
        "accountFiles": [fingerprint(p, "authoritative_account_original") for p in sorted(ACCOUNT.rglob("*")) if p.is_file()],
    })

    runs = []
    decisions = []
    for directory in sorted((LAB / "data/runs").iterdir()):
        audit = directory / "audit.jsonl"
        if not audit.exists():
            continue
        rows = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()]
        decisions += [{"run": str(directory), "sequence": r["sequence"], "kind": r.get("kind", r.get("event")),
                       "recordedAt": r.get("recordedAt"), "logicalAt": r.get("logicalAt"), "hash": r["hash"], "payload": r["payload"]}
                      for r in rows if r.get("kind", r.get("event")) == "DECISION_FROZEN"]
        runs.append({"directory": str(directory), "schemaVersion": rows[0].get("schemaVersion", 1),
                     "auditEvents": len(rows), "auditSha256": sha(audit.read_bytes()), "tip": rows[-1]["hash"],
                     "eventCounts": dict(Counter(r.get("kind", r.get("event", "?")) for r in rows)),
                     "classification": "isolated synthetic or seen-history diagnosis; never formal account performance",
                     "resumeNowAuthorized": False})
    save("isolated_runs_and_freezes.json", {"capturedAt": captured, "runs": runs, "frozenDecisions": decisions,
          "globalProjectFreezes": "P151/P155 and other independent/JJ/historical freezes belong to commander/research handoffs; not re-frozen or re-scored here"})

    test_records = []
    for f in sorted((LAB / "tests").glob("test*.py")):
        tree = ast.parse(f.read_text(encoding="utf-8-sig"))
        test_records.append({"path": str(f), "sha256": sha(f.read_bytes()),
                             "declaredTestMethods": sum(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_") for n in ast.walk(tree))})
    reports = []
    for name in ["test_results.json", "forward_tests.json", "contract_v2_tests.json", "star_tests.json", "listing_evidence_tests.json", "chinext_tests.json", "listing_table_tests.json"]:
        p = LAB / "data" / name
        v = load(p)
        reports.append({"path": str(p), "sha256": sha(p.read_bytes()), **{k: v.get(k) for k in ["testsRun", "passed", "failures", "errors"]}})
    save("test_evidence_inventory.json", {"capturedAt": captured, "executedThisTask": False,
          "meaning": "saved historical Windows results by batch; not a fresh all-tests pass or Linux acceptance", "testFiles": test_records, "historicalReports": reports})

    # Register original chat bytes, not raw credential-bearing tool transcripts in a cloud payload.
    threads = [
        ("01a15f8b-b0d9-7b70-a3b8-9844f42e2d53", "千万投资实操验证员", "verifier", CHAT),
        ("01a1548d-9822-7e01-8860-c56df3551eb1", "第一任指挥官", "commander", Path(r"C:\Users\17835\.codex\sessions\2026\10\19\rollout-2026-10-19T22-25-28-01a1548d-9822-7e01-8860-c56df3551eb1.jsonl")),
        ("01a15c73-f03f-7533-a046-1164fe65b28e", "预期研究分析员接续", "research_peer", Path(r"C:\Users\17835\.codex\sessions\2026\10\21\rollout-2026-10-21T11-14-24-01a15c73-f03f-7533-a046-1164fe65b28e.jsonl")),
    ]
    chat_entries = [{"threadId": tid, "title": title, "role": role, "hostId": "local", **fingerprint(p, "original_chat_append_only")}
                    for tid, title, role, p in threads]
    own_raw = CHAT.read_bytes()
    own_records = []
    for line in own_raw.splitlines():
        try:
            own_records.append(json.loads(line))
        except ValueError:
            continue  # active runtime may be appending a final partial record
    spawn_calls, messages = [], []
    for index, record in enumerate(own_records, 1):
        v = record.get("payload", {})
        if v.get("type") not in ("function_call", "custom_tool_call"):
            continue
        name = v.get("name", "")
        s = v.get("arguments", v.get("input", ""))
        if not isinstance(s, str):
            s = json.dumps(s)
        if name in {"spawn_agent", "collaboration.spawn_agent", "create_thread", "fork_thread"}:
            spawn_calls.append({"line": index, "name": name})
        if re.search(r"tools\.mcp__codex_app__send_message_to_thread\s*\(", s):
            target = re.search(r'threadId\s*:\s*["\']([0-9a-f-]{36})["\']', s)
            if target:
                messages.append({"sourceLine": index, "targetThreadId": target.group(1)})
    save("original_chat_registry.json", {"capturedAt": captured, "verifiedVisibleRoleThreads": chat_entries,
          "otherProjectPeerVisible": {"threadId": "01a16160-18ee-7000-82c1-2ca550a3c732", "title": "寻找微信接入与群聊读取方案", "relation": "same project peer, not this verifier's child"},
          "migrationSetupThreadVisible": {"threadId": "01a1627d-7020-7694-8a71-eea1f6e1e097", "title": "设置 XUNTIAN", "hostId": "durable", "relation": "visible setup chat; not verified destination identity binding"},
          "ownRuntimeActualSpawnCallsFound": spawn_calls, "ownRuntimeMessageTargets": messages,
          "subagentConclusion": "no spawn_agent/create_thread/fork_thread call observed as a direct tool call in this verifier original runtime; commander-level children not exhaustively audited",
          "originalChatContentsCopied": False, "credentialPolicy": "locations and captured byte hashes only; do not commit raw runtime transcripts without separate secret review",
          "destinationIndependentIdentityValidated": False, "destinationHost": "耀世汐绪 (remote-control:env_e_6ad5f27da5ec832d8a06509bf37636d6); target availability/runtime not probed by this role"})

    runtime = load(OUT / "runtime_inventory.json")
    (OUT / "requirements-observed-windows.txt").write_text(
        "# Observed Windows runtime including inherited system-site-packages. NOT a Linux lockfile.\n" +
        "\n".join(x["name"] + "==" + x["version"] for x in runtime["packages"]) + "\n", encoding="utf-8")
    (OUT / "requirements-direct-candidate.txt").write_text(
        "# Candidate direct dependencies only; Linux installation/build/lock NOT tested.\n# Existing Windows versions; resolve transitives in an isolated destination environment.\nrqalpha==6.4.2\npypdf==6.10.0\n", encoding="utf-8")
    save("credential_locations.json", {"valuesExported": False, "localLocations": [
        {"path": r"C:\Users\17835\.codex\config.toml", "exists": Path(r"C:\Users\17835\.codex\config.toml").exists(), "contentReadOrCopied": False,
         "use": "Codex MCP/runtime configuration; recreate destination bindings separately"}],
        "paperlabAnonymousCapture": "current capture.py uses existing anonymous endpoints, not an API-secret store",
        "connectedServices": "configured connector account credentials are app-managed; path is not assumed/exported",
        "notPresent": [r"E:\Xuntian\.env", r"E:\Xuntian\ResearchAPIs\.env"],
        "notInspected": "other roles' external API configurations remain under their handoff; no invented path or copied values"})
    final_hashes = {str(p.relative_to(ACCOUNT)): sha(p.read_bytes()) for p in ACCOUNT.rglob("*") if p.is_file()}
    start_hashes = {str(Path(x["path"]).relative_to(ACCOUNT)): x["sha256"] for x in load(OUT / "account_and_formal_freezes.json")["accountFiles"]}
    assert start_hashes == final_hashes
    p163 = load(MAIN / "163_尾盘检验与来源补课/分钟源契约取证/只读边界后核对.json")
    formal_sources = {p.name: sha(p.read_bytes()) for p in (LAB / "src/paperlab").glob("*.py")}
    assert final_hashes == p163["accountFilesAfter"]
    assert formal_sources == p163["formalSourcesAfter"]
    save("handoff_validation.json", {"completedAt": datetime.now().astimezone().isoformat(), "accountFilesUnchanged": len(final_hashes),
          "journalHashChainValid": True, "cacheEqualsLastPayload": True, "journalTip": previous, "journalEvents": len(events),
          "planOriginalArchiveHashPairsVerified": len(plans), "artifactFiles": len(entries), "artifactBytes": sum(x["bytes"] for x in entries),
          "externalReferenceEdges": len(unique_refs), "missingExactJsonReferences": len(missing), "formalSourceFiles": len(list((LAB / "src/paperlab").glob("*.py"))),
          "testFiles": len(test_records), "testMethodsStatic": sum(x["declaredTestMethods"] for x in test_records),
          "historicalSavedTestReports": len(reports), "isolatedRuns": len(runs), "isolatedFrozenDecisions": len(decisions),
          "rawChatOriginalsRegistered": len(chat_entries), "runtimePackagesObserved": len(runtime["packages"]),
          "newMarketRequests": 0, "newExperiments": 0, "testsExecuted": 0, "accountMutations": 0,
          "accountAndFormalSourceBytesEqualP163CompletedBaseline": True,
          "formalSourceSha256": formal_sources,
          "linuxExecutionValidated": False, "cloudPushed": False, "destinationDeployed": False,
          "independentDestinationChatIdentityValidated": False})
    print(json.dumps(load(OUT / "handoff_validation.json"), ensure_ascii=False))


if __name__ == "__main__":
    main()
