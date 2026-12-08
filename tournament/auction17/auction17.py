"""#17-2 offline auction questions. Never touches daily paths or production writes.

Read 接口.md for decision-day alignment and fixed gap bins. Only original
signal-day Alpha158 plus next opening gap enters ML; new target, new probabilities.
"""
from __future__ import annotations
import argparse
from bisect import bisect_left,bisect_right
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pandas as pd

OUT=Path(__file__).resolve().parent
HERE=OUT.parent
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
from market import Market
from predictors import WEIGHT
from p1_lgbm import SETTINGS,train
from scoreboard import _metrics
from risk_return import QUESTION_COLUMNS,FORECAST_COLUMNS,SCHEMA,_json,_number,TZ

TEMPLATE='auction_net_return_positive_2d'
VERSION='auction17-alpha158-plus-g-q504'
START='2020-08-03';ML_START='2021-01-01';END='2026-10-30';FEE=.002
G_LABELS=('<-3%','[-3%,0)','[0,3%)','[3%,6%)','>=6%_nonlimit','opening_limit_void')
EXTRA_COLUMNS=('signal_day','decision_day','forecast_deadline','entry_day','entry_price','signal_close','entry_prev_close','entry_upper',
    'exit_price','net_return','g','g_bin','band','actual_height','paper_eligible')


def auction_observation(row):
    """Whitelist only fields available at the opening auction, never day HLCV."""
    opening,previous,upper,factor=(_number(row,c) for c in ('open','prev_close','upper','factor'))
    if opening is None or previous is None or min(opening,previous)<=0:
        return dict(g=None,g_bin=None,entry_price=opening,entry_prev_close=previous,entry_upper=upper)
    if upper is None or upper<=0:
        return dict(g=opening/previous-1,g_bin=None,entry_price=opening,entry_prev_close=previous,entry_upper=upper)
    limit=opening>=upper-.0051*abs(factor or 1.)
    # Price comparisons avoid cancellation at exact -3/0/3/6 percent boundaries.
    cell=5 if limit else bisect_right([previous*r for r in (.97,1.,1.03,1.06)],opening)
    return dict(g=opening/previous-1,g_bin=G_LABELS[cell],entry_price=opening,entry_prev_close=previous,entry_upper=upper)


def label_outcome(opening,close):
    if opening is None or close is None or min(opening,close)<=0:return None,None
    return int(close>opening*(1+FEE)),close/opening-1-FEE


def build_questions(market,source=HERE/'risk_return/history.sqlite',end=END):
    """Reuse only original pool/features and execution labels, no old probability."""
    with sqlite3.connect(f'file:{Path(source).as_posix()}?mode=ro',uri=True) as db:
        original=pd.read_sql_query("SELECT q.*,e.* FROM questions q JOIN executions e USING(mode,qid) WHERE template='net_return_positive_2d' ORDER BY day,subject",db)
    original=original.loc[:,~original.columns.duplicated()]
    records=[];excluded=defaultdict(int)
    for day,group in original.groupby('day',sort=True):
        position=bisect_left(market.calendar,day)
        entry=market.calendar[position+1];exit_day=market.calendar[position+2]
        if entry>end:excluded['decision_after_end']+=len(group);continue
        # This day frame contains later columns, but only the whitelist above is consumed.
        frame=market.frame(entry) if market.ready(entry) else pd.DataFrame()
        previous=market.frame(day)
        for old in group.to_dict('records'):
            features=json.loads(old['features']);height=features.get('height');band=features.get('band')
            if band not in (10,20):excluded[f'band_{band}']+=1;continue
            if height is None or height<1:excluded['unknown_height']+=1;continue
            subject=old['subject'];row=frame.loc[subject] if subject in frame.index else {}
            observation=auction_observation(row)
            created=entry+'T09:25:01+08:00';status=old['status'];outcome=old['outcome']
            resolved_at=old['resolved_at'];note=old['resolution_note']
            net=old['net_return'];exit_price=old['exit_price']
            if observation['g_bin']=='opening_limit_void':
                status='void';outcome=None;resolved_at=entry+'T09:25:02+08:00';note='opening_limit'
            elif status=='resolved':
                outcome,net=label_outcome(observation['entry_price'],exit_price)
                if outcome is None:raise ValueError('resolved original lacks execution prices')
            if status=='open':outcome=None;resolved_at=None
            signal_close=_number(previous.loc[subject],'close') if subject in previous.index else None
            features=dict(features,g=observation['g'],g_bin=observation['g_bin'],actual_height=height)
            # SQLite/pandas integer NULLs become NaN; normalize scalar label values.
            outcome=int(outcome) if outcome is not None and pd.notna(outcome) else None
            rule=dict(_auction17=True,signal_day=day,decision_day=entry,subject=subject,horizon=2,
                fee=FEE,entry='auction_open_proxy',opening_limit='void',paper_eligible=True)
            records.append(dict(mode='replay',qid=f'{day}:stock:{TEMPLATE}:{subject}',day=day,
                created_at=created,family='stock',template=TEMPLATE,subject=subject,
                text=f'{subject}已知9:25开盘跳空，开盘入场至第2交易日收盘扣0.2%后为正吗？',
                rule=rule,features=features,horizon_days=2,resolve_date=exit_day,base_rate=None,status=status,
                outcome=outcome,resolved_at=resolved_at,resolution_note=note,signal_day=day,decision_day=entry,
                entry_day=entry,forecast_deadline=entry+'T09:30:00+08:00',signal_close=signal_close,exit_price=exit_price,net_return=net,band=band,
                actual_height=height,paper_eligible=True,**observation))
    return records,dict(excluded)


def baseline_cell(q):return (q['band'],q['actual_height'],q['g_bin'])


def promote_cells(q):
    f=q['features'];h=min(int(q['actual_height']),4);g=q['g_bin'];band=q['band']
    return [('height-g',h,g),('height-band-g',h,band,g),
        ('full-g',h,band,f.get('cap_bin'),f.get('state'),g)]


class AuctionFrequencies:
    def __init__(self):self.base=defaultdict(lambda:[0,0]);self.promote=defaultdict(lambda:[0,0])
    def observe(self,q):
        if q['g_bin'] is None or q['g_bin']=='opening_limit_void':return
        for counter,keys in [(self.base,[baseline_cell(q)]),(self.promote,promote_cells(q))]:
            for key in keys:counter[key][0]+=1;counter[key][1]+=q['outcome']
    def predict(self,q):
        if q['g_bin'] is None or q['g_bin']=='opening_limit_void':return None,[]
        n,yes=self.base.get(baseline_cell(q),(0,0))
        if not n:return None,[]
        raw=yes/n;p=raw;support=n
        for cell in promote_cells(q):
            size,hits=self.promote.get(cell,(0,0))
            if size:p=(hits+WEIGHT*p)/(size+WEIGHT);support=size
        return raw,[('baseline',float(np.clip(raw,.02,.98)),_json(dict(n=n,cell=baseline_cell(q)))),
            ('rule-promote',float(np.clip(p,.02,.98)),_json(dict(n=support,weight=WEIGHT,g_bin=q['g_bin'])))]


def frequency_forecasts(records):
    labels=sorted((q for q in records if q['status']=='resolved'),key=lambda q:q['resolved_at'])
    history=AuctionFrequencies();i=0;forecasts=[]
    for q in sorted(records,key=lambda q:(q['created_at'],q['qid'])):
        while i<len(labels) and labels[i]['resolved_at']<q['created_at']:
            history.observe(labels[i]);i+=1
        raw,predictions=history.predict(q);q['base_rate']=raw
        for name,p,note in predictions:
            forecasts.append(dict(mode='replay',qid=q['qid'],forecaster_id=name,prob=p,made_at=q['created_at'],note=note,tokens=0))
    return forecasts


def stock_alpha():
    files=[HERE/'p1_history/promote_alpha158.parquet',HERE/'p1_history/lgbm_v1/stock_extra.parquet']
    table=pd.concat([pd.read_parquet(p) for p in files],ignore_index=True)
    return table.drop_duplicates(['day','subject'],keep='last').set_index(['day','subject']).astype('float32')


def design(q,alpha):
    keys=pd.MultiIndex.from_arrays([q.signal_day,q.subject],names=['day','subject'])
    x=alpha.reindex(keys);x.index=q.index;x=x.copy();x['g']=q.g.astype('float32')
    return x.replace([np.inf,-np.inf],np.nan)


def ml_forecasts(records,calendar,out):
    import lightgbm as lgb
    q=pd.DataFrame(records);alpha=stock_alpha();x=design(q,alpha)
    # A gap alone is not a substitute for the original stock feature vector.
    valid=x.drop(columns='g').notna().any(axis=1)&q.g.notna()&q.g_bin.notna()&q.g_bin.ne('opening_limit_void')
    periods=pd.to_datetime(q.decision_day).dt.to_period('Q');forecasts=[];fits=[]
    for period in sorted(periods.unique()):
        target=q.loc[(periods==period)&q.decision_day.ge(ML_START)&valid]
        if target.empty:continue
        cutoff=target.created_at.min();first=period.start_time.date().isoformat()
        prior=calendar[max(0,bisect_left(calendar,first)-504)]
        mask=q.decision_day.ge(prior)&q.decision_day.lt(first)&q.status.eq('resolved')&q.resolved_at.lt(cutoff)&valid
        training=q.loc[mask];model=train(x.loc[mask],training.outcome)
        fit=dict(quarter=str(period),cutoff=cutoff,quarter_start=first,window_start=prior,n=len(training),
            max_decision_day=training.decision_day.max() if len(training) else None,
            max_resolved_at=training.resolved_at.max() if len(training) else None,
            max_signal_day=training.signal_day.max() if len(training) else None,
            feature_columns=list(x.columns),settings=SETTINGS,status='cold_start' if model is None else 'trained',version=VERSION)
        if model is not None:
            folder=out/'models'/str(period);folder.mkdir(parents=True,exist_ok=True)
            model.save_model(str(folder/f'{TEMPLATE}.txt'))
            probs=np.clip(model.predict(x.loc[target.index],num_threads=4),.02,.98)
            for (_,row),p in zip(target.iterrows(),probs):
                forecasts.append(dict(mode='replay',qid=row.qid,forecaster_id='ml-lgbm',prob=float(p),
                    made_at=row.created_at,note=_json(dict(version=VERSION,quarter=str(period),cutoff=cutoff,n=len(training))),tokens=0))
            (folder/'fit.json').write_text(_json(fit),encoding='utf8')
        fits.append(fit);print(_json(dict(stage='fit',quarter=str(period),n=len(training),predicted=len(target),forecasts=len(forecasts))),flush=True)
    (out/'training.json').write_text(_json(fits),encoding='utf8')
    return forecasts,dict(alpha_columns=len(alpha.columns),feature_columns=len(x.columns),original_alpha_missing=int((~x.drop(columns='g').notna().any(axis=1)).sum()))


def save_history(records,forecasts,out):
    path=out/'history.sqlite'
    if path.exists():raise FileExistsError(path)
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        # Replace the unused #16 execution shape with the new decision clock fields.
        db.execute('DROP TABLE executions')
        types={c:'REAL' for c in EXTRA_COLUMNS}
        for c in ('signal_day','decision_day','forecast_deadline','entry_day','g_bin'):types[c]='TEXT'
        for c in ('band','actual_height','paper_eligible'):types[c]='INTEGER'
        db.execute('CREATE TABLE executions(mode TEXT,qid TEXT,'+','.join(c+' '+types[c] for c in EXTRA_COLUMNS)+',PRIMARY KEY(mode,qid))')
        for table,cols,data in [('questions',QUESTION_COLUMNS,records),('forecasts',FORECAST_COLUMNS,forecasts)]:
            values=[tuple(_json(r[c]) if c in ('rule','features') else r[c] for c in cols) for r in data]
            db.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",values)
        db.executemany('INSERT INTO executions VALUES ('+','.join('?' for _ in range(2+len(EXTRA_COLUMNS)))+')',
            [(r['mode'],r['qid'],*[r[c] for c in EXTRA_COLUMNS]) for r in records])
        db.executemany('INSERT INTO forecasters VALUES (?,?,?,?)',[
            ('baseline','baseline','auction17-exact-height-gap','同band×实际板高×g档已成熟频率，空格弃答'),
            ('rule-promote','rule','auction17-promote-gap','原三级条件追加g档，固定20权重'),
            ('ml-lgbm','ml',VERSION,'原信号日个股Alpha158+g，新目标固定季度模型')])


def metrics(g):
    result=_metrics(list(zip(g.resolve_date,(g.prob-g.outcome)**2,(g.baseline_prob-g.outcome)**2,g.prob,g.outcome)))
    lo,hi=result['skill_ci95'] or (None,None)
    return dict(n=result['n'],days=result['n_settlement_days'],brier=result['brier'],baseline_brier=result['baseline_brier'],
        skill=result['skill'],low=lo,high=hi,ece=result['ece'])


def eligible_pairs(pairs):
    g=pairs.loc[pairs.status.eq('resolved')].dropna(subset=['prob','baseline_prob','outcome','resolved_at'])
    return g.loc[g.made_at.ge(g.created_at)&g.made_at.lt(g.forecast_deadline)&g.made_at.lt(g.resolved_at)]


def money_selection(out=OUT):
    """Reuse P2's pre-existing matured-40-day best single, with the 09:30 reader.

    Keep question day=signal day. The money consumer must key entry selections
    by decision_day, while the risk cap remains the same previously available cap.
    """
    from p2_aggregate import replay as select
    from scoreboard import _instant,_forecast
    calendar=Market('replay').calendar
    table=pd.read_parquet(out/'paired_predictions.parquet')
    cutoff=_instant(END+'T23:59:59.999999+08:00');questions={}
    for r in table.to_dict('records'):
        created=_instant(r['created_at'])
        if created is None or created>cutoff:continue
        qid=r['qid'];resolved=_instant(r['resolved_at'])
        if qid not in questions:
            settled=r['status']=='resolved' and resolved is not None and created<resolved<=cutoff and r['resolve_date']<=END
            questions[qid]=dict(qid=qid,day=r['day'],created=created,created_at=r['created_at'],family='stock',
                template=TEMPLATE,subject=r['subject'],resolve_date=r['resolve_date'],outcome=r['outcome'],
                resolved=resolved if settled else None,p={})
        p,error=_forecast(r['prob'],r['made_at'],_instant(r['forecast_deadline']),
            resolved or _instant('2099-01-01T00:00:00+08:00'),cutoff)
        if not error and _instant(r['made_at'])>=created:questions[qid]['p'][r['forecaster_id']]=p
    chosen,weights=select([q for q in questions.values() if 'baseline' in q['p']],calendar)
    chosen['signal_day']=chosen.day;chosen['decision_day']=chosen.created_at.str[:10]
    chosen['forecast_deadline']=chosen.decision_day+'T09:30:00+08:00'
    chosen.to_csv(out/'auction_probabilities.csv.gz',index=False)
    weights['signal_day']=weights.day
    mapping=chosen.groupby('day').decision_day.first().to_dict();weights['decision_day']=weights.day.map(mapping)
    weights.to_csv(out/'selection_rolling_skill.csv.gz',index=False)
    last40=set(d for d in calendar if d<=END);last40=set(sorted(last40)[-40:])
    scores=[]
    valid=chosen.loc[chosen.settled].dropna(subset=['outcome'])
    for span,group in [('full',valid),('p2_2021_2026',valid.loc[valid.decision_day.ge(ML_START)]),
                       ('last40',valid.loc[valid.resolve_date.isin(last40)])]:
        g=group.assign(prob=group.best_single,baseline_prob=group.baseline)
        scores.append(dict(span=span,forecaster_id='mature40_best_single',**metrics(g)))
    pd.DataFrame(scores).to_csv(out/'selection_scores.csv',index=False,encoding='utf-8-sig')
    print(_json(dict(stage='money_selection',questions=len(chosen),best_ids=chosen.best_id.value_counts().to_dict())),flush=True)


def export(out=OUT):
    with sqlite3.connect(f'file:{(out/"history.sqlite").as_posix()}?mode=ro',uri=True) as db:
        questions=pd.read_sql_query('SELECT q.*,e.* FROM questions q JOIN executions e USING(mode,qid)',db)
        pairs=pd.read_sql_query("""SELECT q.*,e.*,f.forecaster_id,f.prob,f.made_at,f.note,b.prob baseline_prob
            FROM questions q JOIN executions e USING(mode,qid) JOIN forecasts f USING(mode,qid)
            LEFT JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'""",db)
    questions=questions.loc[:,~questions.columns.duplicated()];pairs=pairs.loc[:,~pairs.columns.duplicated()]
    notes=pairs.note.map(json.loads)
    for name,key in [('model_cutoff','cutoff'),('model_quarter','quarter'),('training_n','n')]:pairs[name]=notes.map(lambda n:n.get(key))
    questions.to_parquet(out/'questions.parquet',index=False);pairs.to_parquet(out/'paired_predictions.parquet',index=False)
    questions.groupby(['g_bin','status'],dropna=False).size().unstack(fill_value=0).to_csv(out/'counts.csv',encoding='utf-8-sig')
    scored=eligible_pairs(pairs)
    last40=sorted(d for d in questions.resolve_date.unique() if d<=END)[-40:];scores=[]
    for span,g in [('full',scored),('p2_2021_2026',scored.loc[scored.decision_day.ge(ML_START)]),('last40',scored.loc[scored.resolve_date.isin(last40)])]:
        for name,group in g.groupby('forecaster_id'):scores.append(dict(span=span,forecaster_id=name,**metrics(group)))
    pd.DataFrame(scores).to_csv(out/'skill.csv',index=False,encoding='utf-8-sig')
    annual=[]
    for (year,name),g in scored.groupby([scored.decision_day.str[:4],'forecaster_id']):annual.append(dict(year=year,forecaster_id=name,**metrics(g)))
    pd.DataFrame(annual).to_csv(out/'annual_scores.csv',index=False,encoding='utf-8-sig')
    # Daily paired loss sums let the money/selection consumer reveal only matured days.
    daily=scored.assign(loss=(scored.prob-scored.outcome)**2,base_loss=(scored.baseline_prob-scored.outcome)**2)
    d=daily.groupby(['resolve_date','forecaster_id']).agg(n=('qid','size'),loss_sum=('loss','sum'),baseline_loss_sum=('base_loss','sum'),
        mean_prob=('prob','mean'),outcome_rate=('outcome','mean'),max_resolved_at=('resolved_at','max')).reset_index()
    d['brier']=d.loss_sum/d.n;d['baseline_brier']=d.baseline_loss_sum/d.n;d['skill']=1-d.loss_sum/d.baseline_loss_sum
    d.to_csv(out/'daily_scores.csv',index=False,encoding='utf-8-sig')
    gap=[]
    for (cell,name),g in scored.groupby(['g_bin','forecaster_id']):gap.append(dict(g_bin=cell,forecaster_id=name,**metrics(g)))
    pd.DataFrame(gap).to_csv(out/'gap_scores.csv',index=False,encoding='utf-8-sig')
    print(pd.DataFrame(scores).to_string(index=False),flush=True)


def replay(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'history.sqlite').exists():raise FileExistsError('completed history exists; use export')
    market=Market('replay');records,excluded=build_questions(market)
    print(_json(dict(stage='questions',n=len(records),excluded=excluded)),flush=True)
    forecasts=frequency_forecasts(records);frequency_count=len(forecasts)
    ml,coverage=ml_forecasts(records,market.calendar,out);forecasts.extend(ml)
    save_history(records,forecasts,out)
    (out/'run.json').write_text(_json(dict(status='complete',questions=len(records),forecasts=len(forecasts),
        frequency_forecasts=frequency_count,ml_forecasts=len(ml),excluded=excluded,**coverage,
        generated_at=datetime.now(TZ).isoformat(),input_source='risk_return/history.sqlite; original stock Alpha158',
        production_written=False,clock='historical_daily_open_0925_proxy',old_probabilities_reused=False)),encoding='utf8')
    export(out);money_selection(out)
    print(_json(dict(stage='done',questions=len(records),forecasts=len(forecasts))),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['replay','export','money-selection'])
    parser.add_argument('--out',type=Path,default=OUT);args=parser.parse_args()
    if args.action=='replay':replay(args.out)
    elif args.action=='money-selection':money_selection(args.out)
    else:export(args.out)
