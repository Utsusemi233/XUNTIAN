"""Export a real local Qlib package demonstration, without trades or backtest PnL."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.experiment import build_labels, run_three_way
from xuntian.market import build_snapshot, load_qlib_daily, validate_calendar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--symbols", nargs="+", required=True)
    parser.add_argument("--events", type=Path, help="JSON array of pre-annotated structured event signals")
    parser.add_argument("--history-sessions", type=int, default=45)
    args = parser.parse_args()
    if args.history_sessions < 21:
        parser.error("--history-sessions must be at least 21")
    args.output.mkdir(parents=True, exist_ok=True)
    observed_calendar = validate_calendar((args.provider / "calendars/day.txt").read_text(encoding="utf-8-sig").splitlines())
    planned_path = args.provider / "calendars/day_future.txt"
    planned = validate_calendar(planned_path.read_text(encoding="utf-8-sig").splitlines()) if planned_path.exists() else observed_calendar
    if planned[:len(observed_calendar)] != observed_calendar:
        raise ValueError("planned and observed calendar prefixes disagree")
    start = observed_calendar[-min(args.history_sessions, len(observed_calendar))]
    end = observed_calendar[-1]
    release_path = args.provider.parent / "release.json"
    release = json.loads(release_path.read_text(encoding="utf-8-sig")) if release_path.exists() else {}
    asset = next((a for a in release.get("assets", []) if a["name"] == "qlib_bin.tar.gz"), {})
    source = {"release_uri": release.get("html_url"), "release_tag": release.get("tag_name"),
              "release_published_at": release.get("published_at"), "asset_created_at": asset.get("created_at"),
              "asset_updated_at": asset.get("updated_at"), "asset_digest": asset.get("digest"),
              "first_acquired_at": None,
              "first_acquisition_evidence": "precise first acquisition not present in package metadata; filesystem mtime not used"}
    loaded = load_qlib_daily(args.provider, args.symbols, start=start, end=end, source_metadata=source)
    read_completed_at = datetime.now(timezone.utc).isoformat()
    # This is a newly observed local read, not an invented historical download.
    for row in loaded["rows"]:
        row["available_at"] = read_completed_at
    loaded["metadata"].update(available_at=read_completed_at, local_read_completed_at=read_completed_at,
                              availability_basis="this_local_read_not_first_acquisition")
    calendar = [d for d in planned if d >= start]
    universe = [s.upper() for s in args.symbols]
    snapshot = build_snapshot(loaded["rows"], calendar, session=end, cutoff=read_completed_at, universe=universe,
                              source_metadata=loaded["metadata"],
                              universe_metadata={"status": "explicit_engineering_symbols",
                                                 "historical_industry_membership": "not_established"})
    events = json.loads(args.events.read_text(encoding="utf-8-sig")) if args.events else []
    generated_at = datetime.now(timezone.utc).isoformat()
    run = run_three_way(snapshot, events, generated_at=generated_at)
    labels = build_labels(loaded["rows"], calendar, symbols=universe,
                          decision_ready_at=run["common"]["decision_ready_at"], as_of=generated_at)
    # A historical cutoff cannot see a package acquired/read later, including its old rows.
    historical_cutoff = end + "T15:30:00+08:00"
    historical = build_snapshot(loaded["rows"], calendar, session=end, cutoff=historical_cutoff, universe=universe)
    report = {"kind": "engineering_only_signal_and_label_demo", "source_metadata": loaded["metadata"],
              "snapshot": snapshot, "signals": run, "labels": labels,
              "historical_cutoff_check": {"cutoff": historical_cutoff,
                                           "eligible_count": sum(e["research_eligible"] for e in historical["eligibility"]),
                                           "exclusions": historical["exclusions"]},
              "coverage": {"industry_membership": "not_established", "public_event_chain": "not_established",
                           "event_input": "provided_structured_annotations" if events else "absent_unknown",
                           "first_acquired_at": None, "execution": "next_open_consumer_not_connected"}}
    (args.output / "demo.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary = {"output": str((args.output / "demo.json").resolve()), "snapshot_id": snapshot["id"],
               "session": end, "symbols": universe, "rows": len(loaded["rows"]),
               "complete_factors": len(run["factors"]["common_universe"]),
               "entry_session": labels["entry_session"], "endpoint_session": labels["endpoint_session"],
               "label_statuses": {r["symbol"]: r["status"] for r in labels["rows"]},
               "historical_eligible_count": report["historical_cutoff_check"]["eligible_count"]}
    (args.output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
