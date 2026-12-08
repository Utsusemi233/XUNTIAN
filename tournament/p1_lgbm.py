"""P1.1 native Alpha158 LightGBM. Standalone CLI; forward only appends our probabilities."""
import argparse
from datetime import date, datetime
import json
import sqlite3
import tempfile
from pathlib import Path

import lightgbm as lgb
import numpy as np
import pandas as pd

from long_inputs import PROVIDER
from p1_alpha import ROOT, historical_features, live_features
from tournament import DB, TZ, _deadline

ID = "ml-lgbm"
VERSION = "P1.1-alpha158-q504"
NOTE = "Alpha158，按题型、按季度训练，最多504个交易日的已成熟标签"
TEMPLATES = {
    "state": ("limit_up_increase","limit_down_over_30","height_not_lower","breadth_over_half",
              "turnover_increase","previous_limit_pool_positive","hs300_positive_5d","chinext_beats_hs300_5d"),
    "sector": ("remain_top10","beats_all_a"),
    "stock": ("promote",),
    "event": ("open_above_prev_close_2pct","outperform_size50_5d"),
}
PAIRS = {(f,t) for f,ts in TEMPLATES.items() for t in ts}
START = "2021-01-01"
SETTINGS = dict(n_estimators=80,num_leaves=15,learning_rate=.05,min_child_samples=80,
                reg_lambda=1,n_jobs=5,random_state=1105,verbosity=-1,force_col_wise=True)


def connect(readonly=False):
    return sqlite3.connect(f"file:{Path(DB).as_posix()}?mode={'ro' if readonly else 'rw'}",
                           uri=True,timeout=60)


def questions(db,mode):
    q = pd.read_sql_query("""SELECT q.qid,q.day,q.subject,q.family,q.template,q.created_at,q.status,
           q.outcome,q.resolved_at,q.resolve_date,b.prob AS baseline FROM questions q
           LEFT JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
           WHERE q.mode=? AND q.horizon_days BETWEEN 1 AND 5 ORDER BY q.day,q.qid""",db,params=(mode,))
    return q.loc[[pair in PAIRS for pair in zip(q.family,q.template)]].reset_index(drop=True)


def feature_keys(q):
    return pd.MultiIndex.from_arrays([q.day,np.where(q.family.eq("state"),"market",q.subject)],
                                      names=["day","subject"])


def design(q,x):
    if x.empty:
        return pd.DataFrame(index=q.index)
    aligned = x.reindex(feature_keys(q))
    aligned.index = q.index
    return aligned.astype("float32").replace([np.inf,-np.inf],np.nan)


def train(x,y):
    if len(y)<80 or y.nunique()<2:
        return None
    model = lgb.LGBMClassifier(**SETTINGS)
    model.fit(x,y.astype("int8"))
    return model.booster_


def period_bounds(period,calendar):
    start = period.start_time.date().isoformat()
    i = np.searchsorted(calendar,start)
    return calendar[max(0,i-504)],start


def fit_group(q,features,calendar,period,cutoff):
    prior,first = period_bounds(period,calendar)
    mask = q.day.ge(prior) & q.day.lt(first) & q.status.eq("resolved") & q.resolved_at.lt(cutoff)
    trained = {}
    for key,g in q.loc[mask].groupby(["family","template"]):
        x = design(g,features)
        good = x.notna().any(axis=1)
        model = train(x.loc[good],g.loc[good,"outcome"])
        if model is not None:
            trained[key] = model
    return trained


def predict(q,x,models):
    out = pd.Series(np.nan,index=q.index,dtype=float)
    for key,group in q.groupby(["family","template"]):
        if key not in models or x.empty:
            continue
        aligned = design(group,x)
        chosen = aligned.notna().any(axis=1)
        if chosen.any():
            valid = aligned.loc[chosen]
            probs = models[key].predict(valid,num_threads=4)
            out.loc[valid.index] = np.clip(probs,.02,.98)
    return out


def persist_models(period,models,cutoff):
    # A directory rename exposes all the quarter's models together. Never replace a fitted version.
    folder = ROOT/"models"/VERSION
    folder.mkdir(parents=True,exist_ok=True)
    final = folder/str(period)
    if final.exists():
        return
    from shutil import rmtree
    temp = Path(tempfile.mkdtemp(dir=folder))
    try:
        for (family,template),m in models.items():
            m.save_model(str(temp/f"{family}.{template}.txt"))
        (temp/"fit.json").write_text(json.dumps(dict(version=VERSION,quarter=str(period),cutoff=cutoff,
                                              models=len(models))),encoding="utf8")
        try:
            temp.rename(final)
        except FileExistsError:
            pass
    finally:
        if temp.exists():
            rmtree(temp)


def load_models(period):
    folder = ROOT/"models"/VERSION/str(period)
    if not (folder/"fit.json").exists():
        return None
    return {(f,t):lgb.Booster(model_file=str(folder/f"{f}.{t}.txt"))
            for f,t in PAIRS if (folder/f"{f}.{t}.txt").exists()}


def register(db):
    db.execute("INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)",(ID,"ml",VERSION,NOTE))
    value = db.execute("SELECT version FROM forecasters WHERE forecaster_id=?",(ID,)).fetchone()[0]
    if value!=VERSION:
        raise ValueError(f"{ID} 已登记其他版本 {value}，保留旧预测")


def summarize(q,calendar):
    import scoreboard
    scored = q.dropna(subset=["outcome","prob","baseline"])
    end = max(q.resolve_date[q.status.eq("resolved")])
    dates = calendar[calendar<=end][-40:]
    rows = []
    for span,group in [("full",scored),("last40",scored.loc[scored.resolve_date.isin(dates)])]:
        for (family,template),g in group.groupby(["family","template"]):
            pairs = zip(g.resolve_date,(g.prob-g.outcome)**2,(g.baseline-g.outcome)**2,g.prob,g.outcome)
            m = scoreboard._metrics(list(pairs))
            lo,hi = m["skill_ci95"] or (None,None)
            rows.append(dict(span=span,family=family,template=template,n=m["n"],days=m["n_settlement_days"],
                             brier=m["brier"],baseline_brier=m["baseline_brier"],skill=m["skill"],low=lo,
                             high=hi,ece=m["ece"]))
    return pd.DataFrame(rows)


def replay():
    with connect(True) as db:
        q = questions(db,"replay")
        existing = pd.read_sql_query("SELECT qid,prob FROM forecasts WHERE mode='replay' AND forecaster_id=?",
                                     db,params=(ID,)).set_index("qid").prob
        version = db.execute("SELECT version FROM forecasters WHERE forecaster_id=?",(ID,)).fetchone()
        if version and version[0]!=VERSION:
            raise ValueError(f"{ID} 已登记为 {version[0]}，不可覆盖")
    q["prob"] = q.qid.map(existing).astype(float)
    calendar = np.array((PROVIDER/"calendars/day.txt").read_text().splitlines())
    periods = pd.to_datetime(q.day).dt.to_period("Q")
    x = None
    for period,g in q.loc[q.day.ge(START)].groupby(periods):
        missing = g.loc[g.prob.isna()]
        if missing.empty:
            continue
        if x is None:
            x = historical_features()
        cutoff = g.created_at.min()
        models = load_models(period) or fit_group(q,x,calendar,period,cutoff)
        q.loc[missing.index,"prob"] = predict(missing,x,models)
        if period == periods.max():
            persist_models(period,models,cutoff)
        print(f"replay {period} {q.loc[missing.index,'prob'].notna().sum()} forecasts",flush=True)
    ready = q.dropna(subset=["prob"])
    new = ready.loc[~ready.qid.isin(existing.index)]
    with connect() as db:
        register(db)
        before = db.total_changes
        db.executemany("""INSERT OR IGNORE INTO forecasts(mode,qid,forecaster_id,prob,made_at,note,tokens)
                       VALUES('replay',?,?,?,?,?,0)""",
                       ((r.qid,ID,float(r.prob),r.created_at,VERSION) for r in new.itertuples()))
        added = db.total_changes-before
        if added!=len(new):
            stored = pd.read_sql_query("SELECT qid,prob FROM forecasts WHERE mode='replay' AND forecaster_id=?",
                                       db,params=(ID,)).set_index("qid").prob
            q["prob"] = q.qid.map(stored)
    scores = summarize(q,calendar)
    scores.to_csv(ROOT/"replay_scores.csv",index=False)
    eligible = q.loc[q.day.ge(START)].copy()
    eligible["predicted"] = eligible.prob.notna()
    coverage = eligible.groupby(["family","template"]).agg(issued=("qid","size"),predicted=("predicted","sum"))
    coverage.to_csv(ROOT/"replay_coverage.csv")
    return dict(version=VERSION,inserted=added,predicted=len(ready),issued=len(eligible),
                scored=int(ready[["baseline","outcome"]].notna().all(axis=1).sum()),
                model_quarter=str(periods.max()),templates=len(scores.loc[scores.span=="full"]))


def ensure_live_models(day,market,cutoff):
    period = pd.Period(day,freq="Q")
    stored = load_models(period)
    if stored is not None:
        return stored
    # Train on the same quarterly origin, including only prior live feature snapshots of real questions.
    with connect(True) as db:
        hist,live = questions(db,"replay"),questions(db,"forward")
    q = pd.concat([hist,live],ignore_index=True)
    quarter_start = period.start_time.date().isoformat()
    first = q.loc[q.day.ge(quarter_start),"created_at"].min()
    training_cutoff = min(first,cutoff) if pd.notna(first) else cutoff
    x = historical_features()
    if len(live):
        prior,_ = period_bounds(period,np.array(market.calendar))
        days = live.loc[live.day.ge(prior)&live.day.lt(quarter_start),"day"].unique()
        paths = [ROOT/"live_features"/f"{d}.parquet" for d in days]
        x = pd.concat([x,*[pd.read_parquet(p) for p in paths if p.exists()]])
    models = fit_group(q,x,np.array(market.calendar),period,training_cutoff)
    persist_models(period,models,training_cutoff)
    return models


def day_predictions(q,market,day,cutoff):
    groups = set(q.loc[q.family.eq("sector"),"subject"])
    if q.family.eq("state").any():
        groups.add("market")
    stocks = q.loc[q.family.isin(["stock","event"]),"subject"]
    x = live_features(market,day,stocks,groups)
    models = ensure_live_models(day,market,cutoff)
    return predict(q,x,models),x


def preview(day):
    from event_questions import event_questions
    from event_source import _buyback_bundle
    from market import Market, market_questions
    market = Market("forward")
    if not market.ready(day):
        raise ValueError("此日期尚无真实收盘行情")
    stamp = day+"T23:59:59+08:00"
    drafts = list(market_questions(market,day))
    prior = market.calendar[market.calendar.index(day)-1]
    buybacks = _buyback_bundle(date.fromisoformat(day),datetime.fromisoformat(prior+"T20:10:00+08:00")) or []
    # Only the complete buyback snapshot is available for this historical preview.
    drafts.extend(d for d in event_questions(market,day,buybacks,cutoff=stamp) if not d["features"]["control"])
    q = pd.DataFrame([dict(day=day,family=d["family"],template=d["template"],subject=d["subject"]) for d in drafts])
    q["prob"],_ = day_predictions(q,market,day,stamp)
    q.to_csv(ROOT/f"preview-{day}.csv",index=False)
    return dict(day=day,issued_to_db=0,forecast_writes=0,drafts=len(q),answered=int(q.prob.notna().sum()),
                by_family=q.groupby("family").prob.agg(["size","count"]).to_dict("index"))


def forward():
    from long_live import released
    from market import Market
    now = datetime.now(TZ)
    if now.date().isoformat()<"2026-11-10":
        return dict(status="waiting_P1")
    with connect(True) as db:
        day = db.execute("""SELECT max(day) FROM daily_runs WHERE mode='forward' AND issued>0 AND day<=?""",
                         (now.date().isoformat(),)).fetchone()[0]
        if not day or not released(day):
            return dict(status="waiting_P0_or_open_questions")
        q = pd.read_sql_query("""SELECT q.qid,q.day,q.subject,q.family,q.template,q.created_at FROM questions q
                  WHERE q.mode='forward' AND q.day=? AND q.created_at<=? AND q.status='open'
                  AND q.horizon_days BETWEEN 1 AND 5 AND NOT EXISTS (SELECT 1 FROM forecasts f
                  WHERE f.mode=q.mode AND f.qid=q.qid AND f.forecaster_id=?)""",db,
                  params=(day,now.isoformat(timespec="microseconds"),ID))
    q = q.loc[[pair in PAIRS for pair in zip(q.family,q.template)]].reset_index(drop=True)
    if q.empty:
        return dict(day=day,status="no_unanswered_questions")
    cutoff = q.created_at.min()
    market = Market("forward", as_of=datetime.fromisoformat(cutoff))
    deadline = _deadline(day,market.calendar)
    if now>=deadline or not market.ready(day):
        return dict(day=day,status="past_deadline_or_no_current_close")
    q["prob"],x = day_predictions(q,market,day,cutoff)
    ready = q.dropna(subset=["prob"])
    if ready.empty:
        return dict(day=day,status="abstain",eligible=len(q),added=0)
    # Keep the input of each real published forecast for the next quarter's retraining.
    folder = ROOT/"live_features"
    folder.mkdir(exist_ok=True)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        stamp = datetime.now(TZ)
        if stamp>=deadline:
            return dict(day=day,status="past_deadline")
        register(db)
        snap = folder/f"{day}.parquet"
        if snap.exists():
            previous = pd.read_parquet(snap)
            x = pd.concat([previous,x.loc[~x.index.isin(previous.index)]])
        tmp = snap.with_suffix(".tmp")
        x.to_parquet(tmp)
        tmp.replace(snap)
        before = db.total_changes
        db.executemany("""INSERT OR IGNORE INTO forecasts SELECT 'forward',q.qid,?,?,?, ?,0 FROM questions q
                     WHERE q.mode='forward' AND q.qid=? AND q.status='open' AND q.created_at<=?""",
                     ((ID,r.prob,stamp.isoformat(timespec="microseconds"),VERSION,r.qid,
                       stamp.isoformat(timespec="microseconds")) for r in ready.itertuples()))
        added = db.total_changes-before
        db.execute("UPDATE daily_runs SET forecasts=forecasts+? WHERE mode='forward' AND day=?",(added,day))
    return dict(day=day,eligible=len(q),added=added,abstained=len(q)-len(ready))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command",required=True)
    sub.add_parser("replay")
    sub.add_parser("forward")
    sub.add_parser("preview").add_argument("--day",required=True)
    args = parser.parse_args()
    result = preview(args.day) if args.command=="preview" else (replay() if args.command=="replay" else forward())
    print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=="__main__":
    main()
