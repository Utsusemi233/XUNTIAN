"""Real scoring-view consumer on the already fixed 20x20 minute source subset."""
from datetime import datetime
from pathlib import Path
import hashlib
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from feedback import WORK,OUT,TZ,aware,Market,compute,source_floor_event,atomic_json,clean,file_time
from engine import crossed_limit

SPEC=HERE/'feedback_minute_definitions.json'
SAMPLE=WORK/'trader/data/sources/local_minutes/restoration-20x20-2020'


def crosses(frame,limit,upper,after):
    if frame.empty:return []
    hits=[]
    for r in frame.loc[frame.can_match&frame.volume_shares.gt(0)&frame.bar_start.ge(after)].itertuples():
        sealed=abs(r.low-upper)<=.0051 and abs(r.high-upper)<=.0051
        if crossed_limit('buy',limit,r.low,r.high,.01,sealed=sealed):hits.append(r)
    return hits


def build(as_of=None,out=OUT):
    cutoff=aware(as_of) if as_of else datetime.now(TZ)
    if file_time(SPEC)>cutoff:raise ValueError('Minute event definitions not yet available')
    final=json.loads((SAMPLE/'result-final-cohort.json').read_text('utf8'))
    symbols=sorted({r['symbol'] for r in final['records']});plan=json.loads((SAMPLE/'plan.json').read_text('utf8'))
    days=plan['days'];market=Market(mode='forward',as_of=cutoff)
    stop=market.days.index(days[-1]);start=market.days.index(days[0]);span=market.days[max(0,start-7):stop+1]
    frames={d:market._historical_frame(d) for d in span}
    _,details=compute(frames.__getitem__,span)
    sys.path.insert(0,str(WORK))
    from trader.data.sources.local_minutes.scoring_view import read_scoring_window
    rows=[];floor_rows=[];sources={}
    for symbol in symbols:
        buy=read_scoring_window(symbol,days[0],days[-1],side='buy',as_of=cutoff,
            decision_at=days[0]+'T09:15:00+08:00')
        sell=read_scoring_window(symbol,days[0],days[-1],side='sell',as_of=cutoff,
            decision_at=days[0]+'T09:15:00+08:00')
        sources[symbol]=dict(buy_sources=buy['sources'],sell_sources=sell['sources'],gaps=buy['gaps']+sell['gaps'],
            source_frames_preserved=list(buy['source_frames']),buy_coverage=buy['coverage'],sell_coverage=sell['coverage'])
        b=buy['frame'];s=sell['frame']
        for day in days:
            lower=float(frames[day].loc[symbol,'lower']/frames[day].loc[symbol,'factor'])
            for name,f in buy['source_frames'].items():
                event=source_floor_event(f,day,lower)
                floor_rows.append(dict(symbol=symbol,day=day,source=name,**event))
        for signal,outcome in zip(days[:-1],days[1:]):
            # Skip any non-consecutive pair, never jump a missing outcome day.
            if market.calendar[market.calendar.index(signal)+1]!=outcome:continue
            fb=frames[signal].loc[symbol];fd=frames[outcome].loc[symbol]
            upper=float(fb.upper/fb.factor)
            bb=b.loc[b.timestamp.dt.date.astype(str).eq(signal)] if len(b) else b
            ss=s.loc[s.timestamp.dt.date.astype(str).eq(outcome)&s.can_match] if len(s) else s
            factor=float(fd.factor/fb.factor)
            candidates={x['symbol']:x['reference_raw'] for x in details[signal]['ma5_candidates']}
            if symbol in candidates:
                limit=candidates[symbol];hits=crosses(bb,limit,upper,pd.Timestamp(signal+'T09:15:00+08:00'))
                close=ss.loc[ss.timestamp.dt.strftime('%H:%M:%S').eq('15:00:00')] if len(ss) else ss
                value=float(close.close.iloc[-1]*factor/limit-1) if hits and len(close) else None
                rows.append(dict(metric='strong_ma5_next_return',symbol=symbol,signal_day=signal,outcome_day=outcome,
                    reference_raw=limit,decision_at=signal+'T09:15:00+08:00',crossed_bars=len(hits),
                    first_bound_cross=hits[0].timestamp.isoformat() if hits else None,value=value,
                    entry_interval=buy['interval_minutes'],outcome_interval=sell['interval_minutes'],
                    kind='fixed_limit_next_close_price_bound_feedback',execution_qualified=False))
            decision=pd.Timestamp(signal+'T14:40:00+08:00')
            anchor=bb.loc[bb.timestamp.eq(decision)&bb.can_match&bb.volume_shares.gt(0)] if len(bb) else bb
            limit=float(anchor.close.iloc[-1]) if len(anchor) else None
            hits=crosses(bb,limit,upper,decision) if limit else []
            value=float(ss.high.max()*factor/limit-1) if hits and len(ss) else None
            rows.append(dict(metric='tail_next_high_amplitude',symbol=symbol,signal_day=signal,outcome_day=outcome,
                reference_raw=limit,decision_at=decision.isoformat(),crossed_bars=len(hits),
                first_bound_cross=hits[0].timestamp.isoformat() if hits else None,value=value,
                entry_interval=buy['interval_minutes'],outcome_interval=sell['interval_minutes'],
                kind='fixed_1440_quote_limit_then_next_high_opportunity_not_realized_profit',execution_qualified=False))
        print('minute feedback consumed '+symbol,flush=True)
    table=pd.DataFrame(rows);floors=pd.DataFrame(floor_rows);summary={}
    for metric,g in table.groupby('metric'):
        valid=g.loc[g.value.notna()]
        summary[metric]=dict(eligible_cohort=len(g),scoring_observed=len(valid),
            mean=float(valid.value.mean()) if len(valid) else None,missing=len(g)-len(valid),
            kind=g.kind.iloc[0])
    groups=[]
    if len(floors):
        complete=floors.loc[floors.status.isin(['observed_success','observed_failure','observed_no_closed_bar_floor_event'])]
        for interval,g in complete.groupby('interval_minutes'):
            unique=[];conflicts=0
            for _,x in g.groupby(['symbol','day']):
                states=set(x.status)
                if len(states)>1:conflicts+=1;continue
                unique.append(x.iloc[0])
            events=[r for r in unique if r.status in ('observed_success','observed_failure')]
            success=sum(r.status=='observed_success' for r in events)
            groups.append(dict(native_interval_minutes=int(interval),complete_stock_days=len(unique),
                source_conflict_stock_days=conflicts,closed_floor_event_stock_days=len(events),success=success,
                success_rate=success/len(events) if events else None,scope='fixed 20-stock sample only'))
    output=Path(out);output.mkdir(parents=True,exist_ok=True)
    table.to_csv(output/'minute-fixed-20x20.csv',index=False,encoding='utf-8-sig')
    floors.to_csv(output/'floor-source-fixed-20x20.csv',index=False,encoding='utf-8-sig')
    result=dict(kind='style-feedback-fixed-minute-subset-v1',available_at=datetime.now(TZ).isoformat(),source_cutoff=cutoff.isoformat(),
        definition_sha256=hashlib.sha256(SPEC.read_bytes()).hexdigest(),source_cohort=str(SAMPLE/'result-final-cohort.json'),
        stocks=len(symbols),source_sessions=len(days),first_signal=days[0],last_outcome=days[-1],
        summary=summary,floor_native_grain_groups=groups,sources=clean(sources),
        scope='post-acquisition subset price-bound feedback; composite is not a real path; native floor sources retain sampled paths; no portfolio performance',
        live_execution_input=False,primary_nine_column_values_replaced=False,account_writes=False,return_exam_runs=0,model_calls=0)
    atomic_json(output/'minute-fixed-20x20.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='sources'},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':build()
