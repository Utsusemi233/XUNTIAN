import argparse
import io
import json
import sys
import unittest
from pathlib import Path

from .adapter import load_existing_minutes
from .replay import Replay
from .storage import AccountStore, canonical, now, write_json

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / "data/accounts/paper_cny_10000000_v1"


def new_run(label):
    p = ROOT / "data/runs" / (now().replace(":", "").replace("+", "_") + "_" + label)
    p.mkdir(parents=True, exist_ok=False)
    return p


def save_run(r, directory, extra=None, finish=True):
    if finish:
        r.finish()
    r.save_checkpoint(directory / "checkpoint.json")
    report = dict(r.report(), **(extra or {}))
    report["runDirectory"] = str(directory)
    write_json(directory / "report.json", report)
    with (directory / "nav.jsonl").open("w", encoding="utf-8") as f:
        for p in r.nav_path:
            f.write(canonical(p)+"\n")
    return report


def synthetic_demo(pause_after_buy=False):
    # Explicit artificial fixture. These are not stock-market prices or ideas.
    from datetime import datetime, timedelta
    symbol="600000.XSHG"
    days=["2026-10-19","2026-10-20","2026-10-21"]
    events=[]; rules={symbol:{}}
    for day in days[1:]:
        rules[symbol][day]=dict(historicalAvailableAt=day+"T09:00:00+08:00",evidence="SYNTHETIC_ONLY",
                               market="SH_MAIN",listingAndEligibilityVerified=True,corporateActionsClear=True,
                               minimumQuantity=100,quantityIncrement=100,maximumLimitQuantity=1_000_000,
                               specialStatus="NORMAL_VERIFIED",orderAcceptanceVerified=True,
                               tickSize=.01,limitUp=11.,limitDown=9.)
        for i in range(4):
            end=datetime.fromisoformat(day+"T09:31:00+08:00")+timedelta(minutes=i)
            events.append(dict(id=day+str(i),kind="BAR",symbol=symbol,
                               startAt=(end-timedelta(minutes=1)).isoformat(),endAt=end.isoformat(),
                               sourceOccurredAt=end.isoformat(),historicalAvailableAt=(end+timedelta(seconds=1)).isoformat(),
                               actualObtainedAt="2026-10-22T01:00:00+08:00",availabilityEvidence="SYNTHETIC_ONLY",
                               open=10.,high=10.2,low=9.8,close=10.,volume=100000,
                               volumeUnit="SHARES_VERIFIED",tradeStatus="TRADING",adjustment="UNADJUSTED_VERIFIED",session="CONTINUOUS"))
    directory=new_run("synthetic")
    r=Replay(events,"2026-10-20T09:29:00+08:00",days,rules=rules,corporate_actions_clear_days=days,
             classification="SYNTHETIC",audit_path=directory/"audit.jsonl")
    r.step()
    r.freeze("synthetic_buy","MECHANISM_ONLY","Artificial accounting check; no investment thesis.",r.view()["inputHash"])
    r.submit("buy","synthetic_buy",symbol,"BUY",100,10.5,"2026-10-20T15:00:00+08:00")
    r.step();r.step()
    if pause_after_buy:
        return save_run(r,directory,{"pausedAfterSyntheticBuy":True},finish=False)
    r.freeze("same_day_sell","MECHANISM_ONLY","Artificial T+1 rejection check.",r.view()["inputHash"])
    r.submit("same_day_sell","same_day_sell",symbol,"SELL",100,9.5,"2026-10-20T15:00:00+08:00")
    r.step();r.step()
    r.freeze("next_day_sell","MECHANISM_ONLY","Artificial settled-inventory sell check.",r.view()["inputHash"])
    r.submit("next_day_sell","next_day_sell",symbol,"SELL",100,9.5,"2026-10-21T15:00:00+08:00")
    while r.step() is not None:
        pass
    return save_run(r,directory)


def diagnostic():
    directory=new_run("seen_9_symbols")
    events,manifest=load_existing_minutes()
    write_json(directory/"source_manifest.json",manifest)
    r=Replay(events,"2026-10-20T09:29:00+08:00",["2026-10-19","2026-10-20"],
             classification="HISTORICAL_SEEN_DIAGNOSTIC",source_manifest=manifest,audit_path=directory/"audit.jsonl")
    r.step()  # first complete simultaneous batch only, then commit probes
    view=r.view()
    r.freeze("mechanical_probe_only","MECHANISM_ONLY",
             "Fixed nine-symbol adapter probe, 100 shares each. Not an independent/JJ market decision; no profit claim.",
             view["inputHash"])
    for e in view["events"]:
        # Limit derived ONLY from that first released observation. Future
        # outcomes never choose the pool, order, price or expiry.
        limit=round(e["close"]*1.01,2)
        r.submit("probe_"+e["symbol"],"mechanical_probe_only",e["symbol"],"BUY",100,limit,"2026-10-20T15:01:00+08:00")
    while r.step() is not None:
        pass
    return save_run(r,directory,{"sourceCoverage":manifest,"economicBranchComparison":"NOT_RUN_NO_FROZEN_MARKET_DECISIONS"})


def check(pattern="test*.py"):
    suite=unittest.defaultTestLoader.discover(str(ROOT/"tests"),pattern=pattern)
    stream=io.StringIO()
    result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
    prefix=(pattern.removeprefix("test_").removesuffix(".py")+"_tests") if pattern.startswith("test_") and pattern.endswith(".py") else "test_results"
    log=ROOT/"data"/(prefix+".txt" if prefix!="test_results" else "last_tests.txt")
    log.write_text(stream.getvalue(),encoding="utf-8")
    report={"checkedAt":now(),"testsRun":result.testsRun,"failures":len(result.failures),"errors":len(result.errors),
            "passed":result.wasSuccessful(),"logPath":str(log)}
    write_json(ROOT/"data"/(prefix+".json"),report)
    if not result.wasSuccessful():
        print(stream.getvalue(),file=sys.stderr)
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("command",choices=["init-account","status","check","synthetic","diagnostic","resume","freeze-plan","stage-order","observe-once","cancel-order","capture-once"])
    parser.add_argument("--run",type=Path)
    parser.add_argument("--file",type=Path)
    parser.add_argument("--order-id")
    parser.add_argument("--deadline-at",help="Aware deadline enforced inside the ledger lock; cannot widen frozen windows")
    parser.add_argument("--steps",type=int,default=0)
    parser.add_argument("--pause-after-buy",action="store_true")
    parser.add_argument("--pattern",default="test*.py")
    parser.add_argument("--symbol")
    parser.add_argument("--end-at")
    parser.add_argument("--kind",choices=["bundle","minute","book","bands"],default="bundle")
    args=parser.parse_args();cmd=args.command
    if args.deadline_at is not None and cmd not in ("stage-order","observe-once"):
        parser.error("--deadline-at only applies to stage-order or observe-once")
    if cmd=="init-account":
        report=AccountStore(STORE).init_or_restore()
        write_json(ROOT/"data/account_receipt.json",report)
    elif cmd=="status":
        store=AccountStore(STORE);book,p,events=store.restore()
        report=store.receipt(book,p,events,False)
    elif cmd=="check":
        report=check(args.pattern)
    elif cmd=="synthetic":
        report=synthetic_demo(args.pause_after_buy)
    elif cmd=="diagnostic":
        report=diagnostic()
    elif cmd=="resume":
        if not args.run or not 0 <= args.steps <= 1000:
            parser.error("resume requires --run and 0 <= --steps <= 1000")
        r=Replay.resume(args.run)
        exhausted=False
        for _ in range(args.steps):
            if r.step() is None:
                exhausted=True;break
        report=save_run(r,args.run,{"resumedFromJournal":True},finish=exhausted)
    elif cmd=="freeze-plan":
        if not args.file:parser.error("--file required")
        report=AccountStore(STORE).commit_plan(args.file)
    elif cmd=="observe-once":
        from .forward import observe_once
        if not args.file:parser.error("--file required")
        report=observe_once(AccountStore(STORE),json.loads(args.file.read_text(encoding="utf-8-sig")),deadline_at=args.deadline_at)
    elif cmd=="cancel-order":
        if not args.order_id:parser.error("--order-id required")
        report=AccountStore(STORE).cancel_order(args.order_id)
    elif cmd=="capture-once":
        from .capture import capture_once
        if not args.symbol or not args.end_at:parser.error("--symbol and --end-at required")
        report=capture_once(args.symbol,args.end_at,ROOT/"data/source_captures",args.kind)
    else:
        if not args.file:parser.error("--file required")
        request=json.loads(args.file.read_text(encoding="utf-8-sig"))
        if "orders" in request:
            candidates=[o for o in request["orders"] if not args.order_id or o["id"]==args.order_id]
            if len(candidates)!=1:parser.error("select exactly one frozen order using --order-id")
            request=candidates[0]
        report=AccountStore(STORE).stage_order(request,deadline_at=args.deadline_at)
    write_json(ROOT/"data"/(cmd.replace("-","_")+"_latest.json"),report)
    # concise console receipt; full records remain in the run directory
    keys=("accountId","summary","orders","trades","fees","executionStatus") if cmd in ("status","init-account") else (
          "classification","releasedEvents","releasedBatches","fees","nativeSummary","evaluationReasons","runDirectory",
          "testsRun","failures","errors","passed")
    if cmd in ("freeze-plan","stage-order"):
        keys=("id","authorTrack","status","reservedCash","importedAt","stagedAt")
    if cmd=="observe-once":
        keys=("id","status","expiredOrderIds","sourceGaps","accountSummary","reservedCash")
    if cmd=="capture-once":
        keys=("symbol","endAt","sourcePolicyVersion","requests","summaries","directory","accountTouched","executionAttempted")
    out={k:(len(report[k]) if k in ("orders","trades") and isinstance(report[k],list) else report[k]) for k in keys if k in report}
    if "trades" in report and isinstance(report["trades"],list):out["tradeCount"]=len(report["trades"])
    print(json.dumps(out,ensure_ascii=False,indent=2))
    if cmd=="check" and not report["passed"]:
        raise SystemExit(1)


if __name__=="__main__":
    main()
