"""Verify a migrated account copy using stdlib only. Never creates/edits files."""
import argparse
import hashlib
import json
from pathlib import Path, PureWindowsPath


def digest(value):
    data = value if isinstance(value, bytes) else json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def read_stable(path):
    before = path.stat()
    raw = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(raw) != after.st_size:
        raise ValueError("SOURCE_CHANGED_DURING_READ: " + str(path))
    return raw


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account-dir", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    args = parser.parse_args()
    base = json.loads(read_stable(args.baseline).decode("utf-8-sig"))
    raw = read_stable(args.account_dir / "journal.jsonl")
    if not raw or not raw.endswith(b"\n"):
        raise ValueError("JOURNAL_TRUNCATED_OR_EMPTY")
    events = [json.loads(x) for x in raw.splitlines()]
    previous = "0" * 64
    for index, event in enumerate(events, 1):
        body = {k: v for k, v in event.items() if k != "hash"}
        if event["sequence"] != index or event["previousHash"] != previous or digest(body) != event["hash"]:
            raise ValueError("JOURNAL_INTEGRITY_FAILURE")
        p = event["payload"]
        if p["accountId"] != base["accountId"] or digest(p["nativeState"].encode()) != p["nativeStateSha256"]:
            raise ValueError("NATIVE_STATE_OR_ACCOUNT_ID_FAILURE")
        previous = event["hash"]
    if previous != base["journalTip"] or len(events) != base["journalEvents"] or digest(raw) != base["journalSha256"]:
        raise ValueError("JOURNAL_DIFFERS_FROM_MIGRATION_BASELINE")
    payload = events[-1]["payload"]
    if json.loads(read_stable(args.account_dir / "state.json").decode("utf-8-sig")) != payload:
        raise ValueError("STATE_CACHE_DIFFERS_FROM_JOURNAL")
    expected_files = {}
    source_root = PureWindowsPath(base["sourceDirectory"])
    for item in base["accountFiles"]:
        relative = PureWindowsPath(item["path"]).relative_to(source_root)
        expected_files["/".join(relative.parts)] = item["sha256"]
    actual_files = {
        p.relative_to(args.account_dir).as_posix(): digest(read_stable(p))
        for p in args.account_dir.rglob("*") if p.is_file()
    }
    if actual_files != expected_files:
        raise ValueError("ACCOUNT_FILE_SET_OR_BYTES_DIFFER_FROM_BASELINE")
    for plan in payload["plans"].values():
        archive = args.account_dir / "plan_sources" / (plan["fileSha256"] + ".json")
        if digest(read_stable(archive)) != plan["fileSha256"]:
            raise ValueError("IMMUTABLE_PLAN_ARCHIVE_FAILURE")
    if payload["summary"] != base["summary"] or payload["orders"] != base["orders"] or payload["trades"] != base["trades"] or payload["fees"] != base["fees"]:
        raise ValueError("ACCOUNT_TERMINAL_STATE_DIFFERS_FROM_BASELINE")
    # No RQAlpha import, no native restore, no interpretation of live trade eligibility.
    print(json.dumps({
        "status": "READ_ONLY_BYTE_AND_CHAIN_VERIFIED", "accountId": payload["accountId"],
        "accountFiles": len(actual_files), "journalEvents": len(events), "journalTip": previous,
        "summary": payload["summary"], "formalPlans": len(payload["plans"]),
        "orders": len(payload["orders"]), "trades": len(payload["trades"]), "fees": payload["fees"],
        "rqalphaNativeRestoreTested": False, "filesWritten": 0,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
