"""Independent, read-only #15-4 causal probability aggregation, 2021-2026.

All rule-/ml- forecasts available on a question are eligible. Positive trailing
40-session skill weights logits. A best single is chosen from the same past
skills. The historical deployment uses the aggregate only when its previously
resolved rolling Brier beats the previously chosen best-single stream; otherwise
it uses that best single. Full-period results never choose historical weights.
"""
from bisect import bisect_right
from collections import defaultdict
from datetime import datetime
from pathlib import Path
import json
import math
import sqlite3
import argparse

import numpy as np
import pandas as pd

from scoreboard import _instant,_metrics,_forecast,BOOTSTRAP_REPS,BOOTSTRAP_SEED

HERE=Path(__file__).resolve().parent
OUT=HERE/'p2_replay'
START,END='2021-01-01','2026-10-30'
STATES=('breadth_over_half','chinext_beats_hs300_5d','height_not_lower','hs300_positive_5d',
    'limit_down_over_30','limit_up_increase','previous_limit_pool_positive','turnover_increase')


def read_questions(db,calendar,templates=None):
    wanted=tuple(templates or ('promote',*STATES))
    query="""SELECT q.qid,q.day,q.created_at,q.family,q.template,q.subject,q.resolve_date,
        q.status,q.outcome,q.resolved_at,f.forecaster_id,f.prob,f.made_at
        FROM questions q LEFT JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid
        WHERE q.mode='replay' AND q.template IN ("""+','.join('?' for _ in wanted)+") AND q.day<=? ORDER BY q.qid"
    cursor=db.execute(query,(*wanted,END));names=[c[0] for c in cursor.description]
    questions={};cutoff=_instant(END+'T23:59:59.999999+08:00')
    for values in cursor:
        r=dict(zip(names,values));qid=r['qid']
        if qid not in questions:
            created=_instant(r['created_at']);resolved=_instant(r['resolved_at'])
            i=bisect_right(calendar,r['day'])
            if created is None or created>cutoff or i==len(calendar):continue
            valid=(r['status']=='resolved' and r['outcome'] in (0,1) and resolved is not None
                and created<resolved<=cutoff and r['resolve_date'] in calendar
                and r['resolve_date']<=END and resolved.date().isoformat()>=r['resolve_date'])
            questions[qid]=dict(qid=qid,day=r['day'],created=created,created_at=r['created_at'],family=r['family'],
                template=r['template'],subject=r['subject'],resolve_date=r['resolve_date'],outcome=r['outcome'],
                resolved=resolved if valid else None,p={})
        q=questions[qid]
        name=r['forecaster_id']
        if name is None or (name!='baseline' and not name.startswith(('rule-','ml-'))):continue
        # Resolution can be beyond the evaluation interval; deadlines still apply.
        end=_instant(r['resolved_at']) or _instant('2099-01-01T00:00:00+08:00')
        deadline=_instant(calendar[bisect_right(calendar,r['day'])]+'T09:15:00+08:00')
        p,error=_forecast(r['prob'],r['made_at'],deadline,end,cutoff)
        if not error:q['p'][name]=p
    return [q for q in questions.values() if 'baseline' in q['p']]


class Window:
    def __init__(self):
        self.days=defaultdict(lambda:defaultdict(lambda:np.zeros(3)))

    def add(self,template,name,day,p,y,base):
        self.days[template,name][day] += ((p-y)**2,(base-y)**2,1)

    def stats(self,template,first):
        result={}
        for (tpl,name),days in self.days.items():
            if tpl!=template:continue
            for d in list(days):
                if d<first:del days[d]
            if days:
                loss,base,n=sum(days.values())
                result[name]=dict(n=int(n),brier=float(loss/n),skill=float(1-loss/base) if base>0 else None)
        return result


def replay(questions,calendar):
    ordered=sorted(questions,key=lambda q:(q['created'],q['qid']))
    labels=sorted((q for q in questions if q['resolved'] is not None),key=lambda q:q['resolved'])
    history=Window();made={};result=[];weights=[];i=0
    batches=defaultdict(list)
    for q in ordered:batches[q['created']].append(q)
    for created,batch in sorted(batches.items()):
        while i<len(labels) and labels[i]['resolved']<created:
            q=labels[i];p=q['p'];base=p['baseline'];y=q['outcome']
            for name,prob in p.items():history.add(q['template'],name,q['resolve_date'],prob,y,base)
            for name,prob in made.get(q['qid'],{}).items():history.add(q['template'],name,q['resolve_date'],prob,y,base)
            i+=1
        day=batch[0]['day'];pos=bisect_right(calendar,day)
        first=calendar[max(0,pos-40)]
        by_template={tpl:history.stats(tpl,first) for tpl in {q['template'] for q in batch}}
        for tpl,s in sorted(by_template.items()):
            for name,stat in sorted(s.items()):weights.append(dict(day=day,template=tpl,forecaster=name,**stat))
        for q in batch:
            stats=by_template[q['template']];p=q['p'];base=p['baseline']
            candidates={name:stats[name]['skill'] for name in p if name!='baseline' and name in stats
                        and stats[name]['skill'] is not None and stats[name]['skill']>0}
            if candidates:
                best=sorted(candidates,key=lambda n:(-candidates[n],n))[0]
                total=sum(candidates.values())
                logit=sum(w*math.log(np.clip(p[n],.02,.98)/(1-np.clip(p[n],.02,.98))) for n,w in candidates.items())/total
                aggregate=1/(1+math.exp(-logit));single=p[best]
            else:
                best='baseline';aggregate=single=base
            previous_a=stats.get('_aggregate');previous_b=stats.get('_best')
            use_aggregate=bool(previous_a and previous_b and previous_a['n']==previous_b['n']
                               and previous_a['brier']<previous_b['brier'])
            deployed=aggregate if use_aggregate else single
            made[q['qid']]={'_aggregate':aggregate,'_best':single,'_deployed':deployed}
            result.append(dict(qid=q['qid'],day=day,created_at=q['created_at'],family=q['family'],template=q['template'],
                subject=q['subject'],resolve_date=q['resolve_date'],outcome=q['outcome'],settled=q['resolved'] is not None,
                baseline=base,ml_lgbm=p.get('ml-lgbm',np.nan),rule_promote=p.get('rule-promote',np.nan),
                aggregate=aggregate,best_single=single,deployed=deployed,best_id=best,
                use_aggregate=use_aggregate,positive=bool(candidates),weights=json.dumps(candidates,sort_keys=True)))
    return pd.DataFrame(result),pd.DataFrame(weights)


def paired_delta(frame,left,right):
    group=frame.dropna(subset=[left,right,'baseline','outcome'])
    if not len(group):return dict(n=0,delta=None,ci95=None)
    day=group.groupby('resolve_date').apply(lambda g:pd.Series(dict(
        delta=((g[right]-g.outcome)**2-(g[left]-g.outcome)**2).sum(),
        base=((g.baseline-g.outcome)**2).sum())),include_groups=False).to_numpy()
    sums=day.sum(axis=0)
    if sums[1]<=0:return dict(n=len(group),delta=None,ci95=None)
    rng=np.random.default_rng(BOOTSTRAP_SEED)
    draw=day[rng.integers(len(day),size=(BOOTSTRAP_REPS,len(day)))].sum(axis=1)
    ci=np.quantile(draw[:,0]/draw[:,1],[.025,.975]).tolist() if len(day)>1 and (draw[:,1]>0).all() else None
    return dict(n=len(group),delta=float(sums[0]/sums[1]),ci95=ci)


def summarize(frame,calendar):
    f=frame.loc[(frame.day>=START)&(frame.day<=END)&frame.settled&frame.template.eq('promote')]
    last40=set([d for d in calendar if d<=END][-40:])
    results=[];differences=[];correlations=[]
    for scope,g in [('full',f),('last40',f.loc[f.resolve_date.isin(last40)])]:
        paired=g.dropna(subset=['ml_lgbm','rule_promote'])
        correlations.append(dict(scope=scope,n=len(paired),pearson=float(paired.ml_lgbm.corr(paired.rule_promote))))
        for name in ('baseline','ml_lgbm','rule_promote','aggregate','best_single','deployed'):
            h=paired.dropna(subset=[name])
            pairs=[(r.resolve_date,(getattr(r,name)-r.outcome)**2,(r.baseline-r.outcome)**2,getattr(r,name),int(r.outcome)) for r in h.itertuples()]
            metrics=_metrics(pairs)
            results.append(dict(scope=scope,forecaster=name,**{k:metrics[k] for k in ('n','brier','baseline_brier','skill','skill_ci95','ece')}))
        for right in ('ml_lgbm','best_single'):
            differences.append(dict(scope=scope,left='aggregate',right=right,**paired_delta(paired,'aggregate',right)))
    return dict(correlations=correlations,scores=results,differences=differences)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension-db',type=Path)
    args=parser.parse_args()
    from tournament import _calendar
    OUT.mkdir(parents=True,exist_ok=True)
    source=args.extension_db or HERE/'tournament.sqlite'
    templates=('hs300_entry_adverse_gt3_5d','hs300_amplitude_above_median20_1d',
               'csi1000_return_lt_minus3_5d','net_return_positive_2d') if args.extension_db else None
    if args.extension_db:
        state=json.loads(source.with_name('run.json').read_text('utf8'))
        if state.get('status')!='complete':raise RuntimeError('Extension producer has not completed')
    with sqlite3.connect(f"file:{source.as_posix()}?mode=ro",uri=True) as db:
        questions=read_questions(db,_calendar(),templates)
    predictions,weights=replay(questions,_calendar())
    if args.extension_db:
        predictions.to_csv(OUT/'extension-probabilities.csv.gz',index=False)
        weights.to_csv(OUT/'extension-rolling-skill.csv.gz',index=False)
        print(json.dumps(dict(extension_questions=len(predictions),templates=sorted(predictions.template.unique())),ensure_ascii=False))
        return
    predictions.to_csv(OUT/'probabilities.csv.gz',index=False)
    weights.to_csv(OUT/'rolling-skill.csv.gz',index=False)
    result=summarize(predictions,_calendar())
    (OUT/'aggregation.json').write_text(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2),'utf8')
    pd.DataFrame(result['scores']).to_csv(OUT/'aggregation-scores.csv',index=False)
    pd.DataFrame(result['differences']).to_csv(OUT/'aggregation-differences.csv',index=False)
    print(json.dumps(dict(questions=len(predictions),**result),ensure_ascii=False,allow_nan=False),flush=True)


if __name__=='__main__':main()
