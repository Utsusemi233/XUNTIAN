"""Paired #11-II promotion scores using only outcomes resolved before each fit/issue.
Run with Qlib's Python. The production database is read-only.
"""
import argparse
from collections import defaultdict
import json
import sqlite3

import numpy as np
import pandas as pd
from long_inputs import DATA, HERE


def questions():
    with sqlite3.connect(f"file:{(HERE/'tournament.sqlite').as_posix()}?mode=ro",uri=True) as db:
        return pd.read_sql_query("""
          SELECT q.day,q.subject,q.features,q.created_at,q.resolved_at,q.resolve_date,q.outcome,
                 b.prob AS baseline,r.prob AS rule_without
          FROM questions q JOIN forecasts b ON q.mode=b.mode AND q.qid=b.qid AND b.forecaster_id='baseline'
          JOIN forecasts r ON q.mode=r.mode AND q.qid=r.qid AND r.forecaster_id='rule-promote'
          WHERE q.mode='replay' AND q.template='promote' AND q.status='resolved'
            AND q.resolve_date<='2026-10-30' ORDER BY q.day,q.subject
        """,db)


def rule(q):
    # Fixed conditioning variable. A-shares know the preceding US session at issue.
    cells = []
    for row in q.itertuples():
        f = json.loads(row.features)
        if pd.isna(row.vix_close) or pd.isna(row.sp500_return):
            cells.append(None)
        else:
            state = (int(row.vix_close>=20),int(row.sp500_return<0))
            cells.append((min(f["height"],4),f["band"],f["cap_bin"],f["state"],*state))
    totals = defaultdict(lambda:[0,0])
    resolved = np.argsort(q.resolved_at.to_numpy(),kind="stable")
    clocks = q.resolved_at.to_numpy()
    y = q.outcome.to_numpy()
    out = q.rule_without.to_numpy(copy=True)
    j = 0
    for _, group in q.groupby("day",sort=True):
        cutoff = group.created_at.min()
        while j<len(q) and clocks[resolved[j]] < cutoff:
            i = resolved[j]
            if cells[i] is not None:
                c = totals[cells[i]]
                c[0] += 1
                c[1] += int(y[i])
            j += 1
        for i in group.index:
            if cells[i] is not None:
                n,w = totals[cells[i]]
                out[i] = np.clip((w+20*out[i])/(n+20),.02,.98)
    return out


def ml(q,external_cols):
    from lightgbm import LGBMClassifier
    alpha = pd.read_parquet(DATA/"promote_alpha158.parquet")
    fields = list(alpha.columns[2:])
    if len(fields)!=158:
        raise ValueError("expected native Alpha158")
    merged = q.merge(alpha,on=["day","subject"],how="left",validate="one_to_one")
    x = merged[fields+external_cols].to_numpy(dtype=np.float32)
    x[~np.isfinite(x)] = np.nan
    y = merged.outcome.to_numpy()
    model_cols = len(fields)
    result = np.full((len(merged),2),np.nan)
    quarters = pd.to_datetime(merged.day).dt.to_period("Q")
    calendar = np.sort(merged.day.unique())
    for period, g in merged.groupby(quarters):
        if period < pd.Period("2021Q1"):
            continue
        t = calendar.searchsorted(g.day.min())
        # Fixed two-year maximum training sample and quarterly retraining, no window search.
        ready = (merged.resolved_at < g.created_at.min()) & (merged.day >= calendar[max(0,t-504)])
        for col,k in [(model_cols,0),(x.shape[1],1)]:
            model = LGBMClassifier(n_estimators=80,num_leaves=15,learning_rate=.05,min_child_samples=80,
                                    reg_lambda=1,n_jobs=5,random_state=1105,verbosity=-1,force_col_wise=True)
            model.fit(x[ready,:col],y[ready])
            result[g.index,k] = np.clip(model.predict_proba(x[g.index,:col])[:,1],.02,.98)
    return result


def summary(frame):
    rows = []
    end40 = sorted(frame.resolve_date.unique())[-40]
    for rule_id, wo,wi in [("rule-promote","rule_without","rule_with"),("ml-lgbm","ml_without","ml_with")]:
        if wi not in frame:
            continue
        for scope, first in [("full","2021-01-01"),("last40",end40)]:
            group = frame.loc[frame.resolve_date.ge(first) & frame.day.ge("2021-01-01")].dropna(subset=[wo,wi])
            losses = group[["baseline",wo,wi]].sub(group.outcome,axis=0).pow(2)
            day = losses.groupby(group.resolve_date).sum().to_numpy()
            total = day.sum(axis=0)
            delta = (total[1]-total[2])/total[0]
            rng = np.random.default_rng(1105)
            boot = rng.integers(len(day),size=(2000,len(day)))
            draws = day[boot].sum(axis=1)
            lo,hi = np.quantile((draws[:,1]-draws[:,2])/draws[:,0],[.025,.975])
            rows.append(dict(scope=scope,forecaster=rule_id,n=len(group),days=len(day),start=group.day.min(),
                             end=group.resolve_date.max(),without=1-total[1]/total[0],
                             with_env=1-total[2]/total[0],delta=delta,low=lo,high=hi))
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--rules-only",action="store_true")
    args = parser.parse_args()
    env = pd.read_parquet(DATA/"external_asof.parquet")
    q = questions().join(env,on="day")
    q["rule_with"] = rule(q)
    if not args.rules_only:
        q[["ml_without","ml_with"]] = ml(q,list(env.columns))
    scores = summary(q)
    scores.to_csv(DATA/("env_rule_scores.csv" if args.rules_only else "env_scores.csv"),index=False)
    print(scores.round(5).to_string(index=False),flush=True)


if __name__=="__main__":
    main()
