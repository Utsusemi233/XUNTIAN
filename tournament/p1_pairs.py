"""Compare actual model responses on identical forward questions and the same input batch."""
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, time
import json

import numpy as np

from scoreboard import BOOTSTRAP_REPS, BOOTSTRAP_SEED, TZ, WINDOW_SESSIONS, _instant, _probability

PAIRS = [('llm-stress','llm-calm'),('llm-lidaxiao','llm-generic'),('llm-jskill','llm-generic')]


def delta_interval(losses):
    """Resample entire settlement days; multiple stocks on one date remain together."""
    totals=defaultdict(list)
    for day,delta in losses:totals[day].append(delta)
    if len(totals)<2:return None
    sizes=np.array([len(v) for v in totals.values()])
    sums=np.array([sum(v) for v in totals.values()])
    rng=np.random.default_rng(BOOTSTRAP_SEED)
    sample=rng.integers(len(sums),size=(BOOTSTRAP_REPS,len(sums)))
    values=sums[sample].sum(axis=1)/sizes[sample].sum(axis=1)
    return np.quantile(values,[.025,.975]).tolist()


def compare(db,as_of,calendar):
    cutoff=datetime.combine(date.fromisoformat(as_of),time.max,TZ)
    calendar=sorted(calendar)
    end=bisect_right(calendar,as_of)
    if not end or not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='p1_model_calls'").fetchone():
        return []
    start=calendar[max(0,end-WINDOW_SESSIONS)]
    results=[]
    for a,b in PAIRS:
        raw=db.execute("""SELECT q.day,q.created_at,q.family,q.resolve_date,q.resolved_at,q.outcome,q.status,
                   fa.prob,fb.prob,fa.made_at,fb.made_at
            FROM questions q JOIN forecasts fa ON fa.mode=q.mode AND fa.qid=q.qid AND fa.forecaster_id=?
            JOIN forecasts fb ON fb.mode=q.mode AND fb.qid=q.qid AND fb.forecaster_id=?
            JOIN p1_model_calls ca ON ca.day=q.day AND ca.forecaster_id=fa.forecaster_id
            JOIN p1_model_calls cb ON cb.day=q.day AND cb.forecaster_id=fb.forecaster_id
            WHERE q.mode='forward' AND q.day BETWEEN ? AND ? AND ca.batch_at=cb.batch_at
              AND ca.model=cb.model AND ca.status IN ('complete','partial') AND cb.status IN ('complete','partial')
            ORDER BY q.day,q.qid""",(a,b,start,as_of))
        groups=defaultdict(lambda:[[],[],[]])
        for day,created,family,due,settled,outcome,status,x,y,x_at,y_at in raw:
            ci=bisect_right(calendar,day)
            if ci==len(calendar):continue
            deadline=datetime.combine(date.fromisoformat(calendar[ci]),time(9,15),TZ)
            submitted=(_instant(x_at),_instant(y_at))
            created=_instant(created)
            x,y=_probability(x),_probability(y)
            if x is None or y is None or not created or any(
                t is None or t<created or t>=deadline or t>cutoff for t in submitted):continue
            shifts,flips,losses=groups[family]
            shifts.append(abs(x-y))
            flips.append((x>.5 and y<.5) or (y>.5 and x<.5))
            settled=_instant(settled)
            if (status=='resolved' and outcome in (0,1) and settled is not None and
                    max(submitted)<settled<=cutoff and due<=as_of):
                losses.append((due,(x-outcome)**2-(y-outcome)**2))
        for family,(shifts,flips,losses) in sorted(groups.items()):
            results.append(dict(pair=(a,b),family=family,answered=len(shifts),mean_abs_delta=float(np.mean(shifts)),
                                flips=sum(flips),resolved=len(losses),brier_delta=(
                                    sum(x for _,x in losses)/len(losses) if losses else None),ci=delta_interval(losses)))
    return results


def render(db,as_of,calendar):
    data=compare(db,as_of,calendar)
    title='\n\n## 同题比较的人格预测\n\n'
    if not data:return title+'截至 '+as_of+'，同批、同模型的真实前向配对题为 0。\n'+rejected_report(db,as_of)
    lines=[title+'取最近 40 个出题交易日。概率差为绝对差的均值；方向翻转要求双方严格位于 50% 两侧。'
           'Brier 差为前者减后者，负值表示前者更准；区间按同一到期日整组重抽。','',
           '|比较|家族|共同答题|平均概率差|方向翻转|已结算配对|Brier 差|95% 区间|',
           '|---|---|---:|---:|---:|---:|---:|---|']
    for x in data:
        ci=x['ci']; delta=x['brier_delta']
        lines.append('|{} / {}|{}|{}|{:.1%}|{}|{}|{}|{}|'.format(*x['pair'],x['family'],x['answered'],
                     x['mean_abs_delta'],x['flips'],x['resolved'],'—' if delta is None else f'{delta:+.4f}',
                     '—' if ci is None else f'[{ci[0]:+.4f}, {ci[1]:+.4f}]'))
    return '\n'.join(lines)+'\n'+rejected_report(db,as_of)


def rejected_report(db,as_of):
    rows=db.execute("""SELECT features,status,outcome,resolved_at FROM questions WHERE mode='forward'
                        AND family='rejected' AND template='beats_hs300_3d' AND day<=?""",(as_of,))
    status_by_model=defaultdict(lambda:[0,0,0,0])
    for raw,status,outcome,settled in rows:
        sources={d['forecaster_id'] for d in json.loads(raw).get('explicit_rejections',[])}
        mature=bool(settled and settled[:10]<=as_of)
        for model in sorted(sources):
            counts=status_by_model[model]
            counts[0]+=1
            if mature and status=='resolved' and outcome in (0,1):
                counts[1]+=1
                counts[2]+=outcome
            elif mature and status=='void':
                counts[3]+=1
    if not status_by_model:return ''
    lines=['','### 人格明确放弃的股票','',
           '同一人格同日同股计一次。跑赢指次日开盘至第三个交易日收盘，扣费后超过沪深300。',
           '','|人格|拒绝数|已结算|其中跑赢|作废|待结算|','|---|---:|---:|---:|---:|---:|']
    for model,(total,done,wins,void) in sorted(status_by_model.items()):
        rate=f'{wins}（{wins/done:.1%}）' if done else '—'
        lines.append(f'|{model}|{total}|{done}|{rate}|{void}|{total-done-void}|')
    return '\n'.join(lines)+'\n'
