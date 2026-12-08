"""Historical interpretation study; no formal forward forecasts or cash trades."""
from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from interpret_teachers20 import OUT, WORK, TZ, QUESTIONS

sys.path.insert(0,str(WORK/'tournament'))
from scoreboard import _metrics

AS_OF='2026-11-05'


def canonical_question(question):
    # The style and industry lists name the same IT index/horizon twice.
    return 'it_excess_20d' if question=='SH000993_excess_20d' else question


def targets(key):
    if key=='hs300_positive_5d':return 'SH000300',5,'positive'
    if key=='hs300_drawdown_gt5_20d':return 'SH000300',20,'closing_drawdown'
    root,_,end=key.rpartition('_');h=int(end.removesuffix('d'))
    asset=root.removesuffix('_excess')
    return {'dividend':'SH000922','it':'SH000993','chinext':'SZ399006'}.get(asset,asset),h,'excess'


def study():
    bars=pd.read_parquet(WORK/'tournament/midline19/bars.parquet')
    bars=bars.loc[bars.day.le(AS_OF)].drop_duplicates(['symbol','day']).set_index(['symbol','day']).sort_index()
    calendar=sorted(bars.loc['SH000300'].index)
    open_prices=bars.open.unstack('symbol').reindex(calendar)
    closes=bars.close.unstack('symbol').reindex(calendar)
    labels={};history=defaultdict(list)
    for qid in QUESTIONS:
        symbol,h,metric=targets(qid)
        if symbol not in closes:continue
        for i,day in enumerate(calendar):
            if day<'2020-08-01' or i+h>=len(calendar):continue
            entry,end=calendar[i+1],calendar[i+h]
            op=open_prices.at[entry,symbol];close=closes.at[end,symbol]
            bop=open_prices.at[entry,'SH000300'];bc=closes.at[end,'SH000300']
            if not all(np.isfinite(v) and v>0 for v in (op,close,bop,bc)):continue
            if metric=='closing_drawdown':
                path=np.r_[op,closes[symbol].iloc[i+1:i+h+1].to_numpy()]
                if not np.isfinite(path).all() or (path<=0).any():continue
                value=float(np.max(1-path/np.maximum.accumulate(path)))
                outcome=int(value>.05)
            else:
                value=float(close/op-1-(bc/bop-1 if metric=='excess' else 0))
                outcome=int(value>0)
            label=dict(day=day,entry_day=entry,end_day=end,outcome=outcome,value=value)
            labels[day,qid]=label;history[qid].append(label)
    raw=[]
    for file in sorted((OUT/'signals').glob('*.json')):
        r=json.loads(file.read_text('utf8'));t=datetime.fromisoformat(r['published_at']).astimezone(TZ)
        day=t.date().isoformat();pos=bisect_left(calendar,day)
        if pos<len(calendar) and calendar[pos]==day and (t.hour,t.minute,t.second)>(20,10,0):pos+=1
        if pos>=len(calendar):continue
        signal_day=calendar[pos]
        applicable={s['question_id'] for s in r['signals'] if s['applicable']}
        for s in r['signals']:
            if not s['applicable']:continue
            qid=canonical_question(s['question_id'])
            if qid!=s['question_id'] and qid in applicable:continue
            raw.append(dict(speaker=r['speaker'],day=signal_day,question_id=qid,source_question_id=s['question_id'],score=s['score'],
                            literal_score=s['literal_score'],material_id=r['id'],published_at=r['published_at'],
                            quote=s['quote'],interpretation=s.get('interpretation'),uncertainty=s.get('uncertainty')))
    groups=defaultdict(list)
    for r in raw:groups[r['speaker'],r['day'],r['question_id']].append(r)
    cases=[];by_speaker=defaultdict(list)
    for (speaker,day,qid),group in sorted(groups.items(),key=lambda kv:(kv[0][1],kv[0][0],kv[0][2])):
        # A speaker discussing the same question more than once on the same day
        # supplies one signal; contradictory readings remain an average, not extra N.
        # Directive20 calibrates the literal score. Interpretation is retained
        # as explanation, rather than choosing signal direction in advance.
        literal=float(np.mean([r['literal_score'] for r in group]));score=literal
        context_score=float(np.mean([r['score'] for r in group]))
        label=labels.get((day,qid))
        past=[x for x in history[qid] if x['end_day']<day][-250:]
        base=float(np.mean([x['outcome'] for x in past])) if past else .5
        prior=[c for c in by_speaker[speaker,qid] if c.get('end_day') and c['end_day']<day]
        mapped=base;kind='baseline_under_30'
        if len(prior)>=30 and len({x['score'] for x in prior})>1:
            fit=IsotonicRegression(increasing='auto',out_of_bounds='clip',y_min=.02,y_max=.98)
            fit.fit([x['score'] for x in prior],[x['outcome'] for x in prior])
            mapped=float(fit.predict([score])[0]);kind='isotonic_ascending' if fit.increasing_ else 'isotonic_descending'
        c=dict(speaker=speaker,day=day,question_id=qid,score=score,literal_score=literal,context_score=context_score,
               material_n=len(group),material_ids=','.join(r['material_id'] for r in group),
               period='2026-07以后' if day>='2026-07-01' else '2026-07以前',
               baseline=base,prior_mature_days=len(prior),mapping=kind,prob_mapped=mapped,
               prob_as_said=.5+.2*score,prob_reverse=.5-.2*score,
               status='mature' if label else 'unmatured_or_missing_price')
        if label:c.update(label)
        cases.append(c);by_speaker[speaker,qid].append(c)
    frame=pd.DataFrame(cases)
    result=[]
    if not frame.empty:
        for (speaker,qid,period),g in frame.loc[frame.status.eq('mature')].groupby(['speaker','question_id','period']):
            for mode in ('mapped','as_said','reverse'):
                pairs=[(r.end_day,(getattr(r,'prob_'+mode)-r.outcome)**2,(r.baseline-r.outcome)**2,
                        getattr(r,'prob_'+mode),r.outcome) for r in g.itertuples()]
                metrics=_metrics(pairs)
                months=len({p[0][:7] for p in pairs})
                # The 20/60-session outcomes overlap. A tiny cluster of adjacent
                # dates is not independent evidence for a narrow confidence band.
                interval=(_metrics([(d[:7],loss,base,p,y) for d,loss,base,p,y in pairs])['skill_ci95']
                          if months>=5 else None)
                result.append(dict(speaker=speaker,question_id=qid,period=period,mode=mode,
                    **{k:metrics[k] for k in ('n','n_settlement_days','skill','brier','baseline_brier')},
                    skill_ci95=interval,n_settlement_months=months,
                    ci_note='按结算月分块；少于5个月不估区间，重叠期限不当独立样本',
                    mapping_used_n=int(g.mapping.str.startswith('isotonic').sum())))
    (OUT/'historical-signals.json').write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf8')
    frame.to_csv(OUT/'historical-cases.csv',index=False,encoding='utf-8-sig')
    (OUT/'historical-scores.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    alert=[]
    for (speaker,day,qid),group in sorted(groups.items()):
        if speaker=='李大霄' and qid=='hs300_drawdown_gt5_20d':
            alert.append(dict(day=day,li_alert=max(r['literal_score'] for r in group),
                              material_ids=[r['material_id'] for r in group],
                              published_at=max(r['published_at'] for r in group),
                              interpretation='historical_model_reading_not_forward_signal'))
    (OUT/'li-alert-history.json').write_text(json.dumps(alert,ensure_ascii=False,indent=2),encoding='utf8')
    return dict(material_files=len(list((OUT/'signals').glob('*.json'))),applicable_readings=len(raw),
                speaker_day_questions=len(cases),mature=int(frame.status.eq('mature').sum()) if len(frame) else 0,
                calibrated_cases=int(frame.mapping.str.startswith('isotonic').sum()) if len(frame) else 0,
                alert_days=len(alert),as_of=AS_OF,artifact=str(OUT/'historical-scores.json'))


if __name__=='__main__':print(json.dumps(study(),ensure_ascii=False))
