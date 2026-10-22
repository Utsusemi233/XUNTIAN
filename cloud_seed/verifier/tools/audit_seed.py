"""Offline stdlib-only acceptance of this seed. No market/engine/account writes."""
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path, PurePosixPath


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def main():
    root = Path(__file__).resolve().parents[1]
    manifest_raw = (root / "seed_manifest.json").read_bytes()
    manifest = json.loads(manifest_raw)
    baseline_raw = (root / "baseline/account_and_formal_freezes.json").read_bytes()
    baseline = json.loads(baseline_raw)
    listed = json.loads((root / "repository_file_list.json").read_text(encoding="utf-8"))["seedRelativeFiles"]
    actual = sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())
    if actual != sorted(listed):
        raise ValueError("FILE_SET_DIFFERS_FROM_PRIVATE_REPOSITORY_ALLOWLIST")
    payload_hashes = {}
    for entry in manifest["immutableFiles"]:
        relative = PurePosixPath(entry["seedRelativePath"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("UNSAFE_MANIFEST_PATH")
        target = root.joinpath(*relative.parts).resolve(strict=True)
        if not target.is_relative_to(root) or target.is_symlink():
            raise ValueError("IMMUTABLE_PAYLOAD_OUTSIDE_SEED")
        raw = target.read_bytes()
        if sha(raw) != entry["sha256"] or len(raw) != entry["bytes"]:
            raise ValueError("IMMUTABLE_SEED_BYTES_DIFFER: " + relative.as_posix())
        payload_hashes[relative.as_posix()] = sha(raw)
    account = root / "PaperTradingLab/data/accounts/paper_cny_10000000_v1"
    account_before = {p.relative_to(account).as_posix(): sha(p.read_bytes()) for p in account.rglob("*") if p.is_file()}
    completed = subprocess.run([
        sys.executable, "-I", "-S", "-B", str(root / "tools/verify_account_readonly.py"),
        "--account-dir", str(account), "--baseline", str(root / "baseline/account_and_formal_freezes.json"),
    ], check=True, capture_output=True, text=True, encoding="utf-8")
    account_result = json.loads(completed.stdout)
    spec = importlib.util.spec_from_file_location("seed_windows_path_resolver", root / "adaptation/windows_paths.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    resolver = module.OriginalPathResolver(root)
    mapping = json.loads((root / "path_mapping.json").read_text(encoding="utf-8"))
    for entry in mapping["entries"]:
        resolver.resolve(entry["windowsOriginalPath"], entry["sha256"])
    alias_checks = 0
    for plan in baseline["formalPlans"]:
        alias = resolver.resolve(plan["sourcePath"], plan["fileSha256"])
        archived = resolver.resolve(plan["sourceBytesArchive"], plan["fileSha256"])
        if alias != archived:
            raise ValueError("PLAN_ORIGINAL_ALIAS_NOT_IDENTICAL_ARCHIVE")
        alias_checks += 1
    negative_checks = 0
    try:
        resolver.resolve("E:/Xuntian/not-copied-for-migration.json")
    except module.NeededOriginalError:
        negative_checks += 1
    else:
        raise ValueError("MISSING_ORIGINAL_WAS_SILENTLY_ACCEPTED")
    try:
        resolver.resolve("E:/Xuntian/../private/config.toml")
    except ValueError:
        negative_checks += 1
    else:
        raise ValueError("TRAVERSAL_ORIGINAL_WAS_ACCEPTED")
    try:
        resolver.resolve(mapping["entries"][0]["windowsOriginalPath"], "0" * 64)
    except ValueError:
        negative_checks += 1
    else:
        raise ValueError("WRONG_EXPECTED_HASH_WAS_ACCEPTED")
    if account_before != {p.relative_to(account).as_posix(): sha(p.read_bytes()) for p in account.rglob("*") if p.is_file()}:
        raise ValueError("ACCOUNT_MUTATED_DURING_READ_ONLY_AUDIT")
    for relative, expected in payload_hashes.items():
        if sha((root / relative).read_bytes()) != expected:
            raise ValueError("PAYLOAD_CHANGED_DURING_AUDIT")
    if sha((root / "seed_manifest.json").read_bytes()) != sha(manifest_raw) or (root / "baseline/account_and_formal_freezes.json").read_bytes() != baseline_raw:
        raise ValueError("MANIFEST_OR_BASELINE_CHANGED_DURING_AUDIT")
    print(json.dumps({
        "status": "READ_ONLY_SEED_ACCEPTED_LOCALLY", "platform": sys.platform, "python": sys.version,
        "immutablePayloadFilesVerified": len(payload_hashes), "repositoryListedFiles": len(actual),
        "sourceFiles": manifest["copiedCounts"]["formalSourceFiles"], "accountResult": account_result,
        "mappedOriginalPathsVerified": len(mapping["entries"]), "planSourceAliasesVerified": alias_checks,
        "resolverNegativeChecks": negative_checks, "accountFilesBeforeAfterEqual": True,
        "payloadBeforeAfterEqual": True, "seedManifestSha256": sha(manifest_raw),
        "rqalphaImported": False, "originalEnginePatched": False, "networkRequests": 0,
        "experimentsResumed": False, "ordersSubmitted": 0, "filesWrittenByAuditor": 0,
        "linuxRuntimeAccepted": sys.platform.startswith("linux"),
        "linuxEngineOrMarketExecutionAccepted": False,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
