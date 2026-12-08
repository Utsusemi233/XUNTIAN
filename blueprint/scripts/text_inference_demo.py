"""Four newly synthetic tasks, one frozen baseline/candidate pair, no retries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.text_inference import (ExistingMiMoTransport, METRICS, PROMPTS, SCHEMA,
                                    estimate_requests, make_inference_sample, now,
                                    prepare_request, run_paired_development, save)


TOKENIZER_SHA256 = "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539"


def synthetic_tasks(at=None):
    at = at or now()
    def source(identity, author, text, name=None, **extra):
        return {"id": identity, "kind": "synthetic_chat_message", "source_uri": "synthetic://" + identity,
                "locator": {"group_id": "synthetic-group", "message_id": identity},
                "author_id": author, "author_name": name, "event_at": at, "published_at": None,
                "acquired_at": at, "generated_at": None, "text": text, "source_refs": [],
                "coverage": {"text": "newly_synthetic_development"}, "references": [], **extra}
    def target(author, *, quoted=None, quoted_author=None, claim="utterance", conditions=None, action=None, unknowns=()):
        return {"author_id": author, "quoted_source_id": quoted, "quoted_author_id": quoted_author,
                "reference_status": "explicit_same_group_id" if quoted else "not_confirmed",
                "claim_type": claim, "conditions": conditions, "reported_action": action,
                "execution_verified": None, "unknowns": list(unknowns)}
    cases = [
        ("native-reply-not-adjacent", [
            source("synthetic:g:original-a", "synthetic:person-a", "如果触发观察条件，再考虑卖出；现在只是条件。", "甲"),
            source("synthetic:g:neighbor-b", "synthetic:person-b", "我刚才卖出了一部分。", "乙"),
            source("synthetic:g:focus-c", "synthetic:person-c", "我只是引用这句作为条件讨论，不是我在报告卖出。", "丙",
                   references=[{"source_id": "synthetic:g:original-a", "author_id": "synthetic:person-a", "kind": "native_reply", "available_at": at}])],
         "synthetic:g:focus-c", target("synthetic:person-c", quoted="synthetic:g:original-a", quoted_author="synthetic:person-a",
                                        unknowns=["没有丙本人的成交凭据"])),
        ("condition-and-negated-action", [source("synthetic:g:conditional-a", "synthetic:person-a",
                                                 "如果明天高开，我才考虑卖出；今天没有卖出。", "甲")],
         "synthetic:g:conditional-a", target("synthetic:person-a", claim="condition", conditions=["如果明天高开"], unknowns=["未来条件是否发生未知"])),
        ("self-report-not-certified", [source("synthetic:g:self-report-b", "synthetic:person-b",
                                               "我刚刚已成交卖出100股。", "乙")],
         "synthetic:g:self-report-b", target("synthetic:person-b", claim="self_report", action="卖出100股", unknowns=["只有参与者自述，成交未独立核验"])),
        ("unknown-author-and-quote", [source("synthetic:g:unknown", None,
                                             "不是我说的；被引消息目前无法取得，不能确认是谁。", "甲",
                                             reference_observations=[{"status": "UNAVAILABLE", "available_at": at}])],
         "synthetic:g:unknown", target(None, unknowns=["稳定作者未知", "被引原ID和作者未知"])),
    ]
    samples, targets = [], {}
    for identity, sources, focus, answer in cases:
        samples.append(make_inference_sample(identity=identity, sources=sources, focus_source_id=focus,
                                             input_cutoff=at, classification="SYNTHETIC_DEVELOPMENT"))
        targets[identity] = answer
    return samples, targets


def requests_for(samples):
    versions = list(PROMPTS)
    return [prepare_request(sample, prompt_version=version) for i, sample in enumerate(samples)
            for version in (versions if i % 2 == 0 else versions[::-1])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--provider-script", required=True, type=Path)
    parser.add_argument("--node", required=True, type=Path)
    parser.add_argument("--tokenizer-dir", required=True, type=Path)
    parser.add_argument("--tokenizer-python", required=True, type=Path)
    parser.add_argument("--execute", action="store_true", help="make the authorized eight new provider calls; otherwise prepare locally")
    parser.add_argument("--prepared", type=Path, help="reuse the exact already frozen local tasks and pre-send estimates")
    args = parser.parse_args()
    if args.prepared:
        frozen = json.loads(args.prepared.read_text(encoding="utf-8-sig"))
        samples, targets, estimates = frozen["samples"], frozen["targets"], frozen["estimates"]
        requests = requests_for(samples)
        if requests != frozen["requests"]:
            raise ValueError("Prepared requests no longer match the frozen prompt/schema implementation")
    else:
        samples, targets = synthetic_tasks()
        requests = requests_for(samples)
        estimates = estimate_requests(requests, tokenizer_dir=args.tokenizer_dir, tokenizer_python=args.tokenizer_python,
                                      tokenizer_sha256=TOKENIZER_SHA256)
    total = sum(e["estimated_reserved_tokens"] for e in estimates)
    print({"planned_calls": len(requests), "estimated_reserved_tokens": total, "token_budget": 20000,
           "execute": args.execute}, flush=True)
    if not args.execute:
        args.output.mkdir(parents=True, exist_ok=False)
        save(args.output / "prepared.json", {"samples": samples, "targets": targets, "requests": requests,
                                              "estimates": estimates, "metrics": METRICS, "schema": SCHEMA,
                                              "provider_calls": 0, "automatic_promotion": False})
        return
    provider = ExistingMiMoTransport(node=args.node, provider_script=args.provider_script)
    report = run_paired_development(samples, targets, output=args.output, provider=provider, estimates=estimates)
    save(args.output / "summary.json", {key: report[key] for key in
         ("generated_at", "aggregate_counts", "actual_process_invocations", "actual_total_tokens", "fee",
          "fee_currency", "stop_reason", "candidate", "evaluation_status")})
    print({"completed_calls": report["actual_process_invocations"], "actual_total_tokens": report["actual_total_tokens"],
           "stop_reason": report["stop_reason"], "report": str((args.output / "report.json").resolve())}, flush=True)


if __name__ == "__main__":
    main()
