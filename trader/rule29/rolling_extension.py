"""Extend the frozen rolling inputs with archived July--October observations."""
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import argparse
import json
import pickle
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import prepare,TZ
from kpl_exam import WORK,STATE_CODE,corporate_actions
from template_history import load_packets
from observation_states import reconstruct
from candidate_diagnosis import run as diagnose
from observation import atomic_json

OUT=HERE/'daily_exam_v2/board-classes-v2/rolling/extended-inputs'
END='2026-10-30'


def extend_actions(original,updated):
    """Keep earlier event identities when later ex-dates enter the calendar."""
    def key(e):return tuple(e[k] for k in ('j','record','ex','cash','bonus'))
    known={key(e):e['id'] for e in original['events']}
    serial=max(known.values(),default=-1)+1;records=defaultdict(list);ex=defaultdict(list)
    for e in updated['events']:
        identity=known.get(key(e))
        if identity is None:identity=serial;serial+=1
        e['id']=identity;records[e['record']].append(e);ex[e['ex']].append(e)
    updated.update(records=dict(records),ex=dict(ex))
    return updated


def build(out=OUT,end=END,*,extra_daily=None,source_cutoff=None):
    OUT=Path(out);END=end
    OUT.mkdir(parents=True,exist_ok=True);path=OUT/'bundle.pkl'
    if path.exists():return json.loads((OUT/'coverage.json').read_text('utf8'))
    b=prepare(frozen_diagnosis=True);old_days=list(b['days']);n0=len(old_days)
    original=json.loads((HERE/'daily_exam_v2/account-training-five-types-v1/summary.json').read_text('utf8'))
    cutoff=source_cutoff or datetime.fromisoformat(original['source_cutoff'])
    packets,_=load_packets(cutoff,END)
    # The accepted prefix stays frozen; only the later provider tail is added.
    old_topics=list(b['topics']);extra=sorted({tag for d,p in packets.items() if d>old_days[-1]
        for row in p['rows'].values() for tag in row['tags']} - set(old_topics))
    b['topics']=old_topics+extra;topics={tag:k for k,tag in enumerate(b['topics'])};K=len(topics)
    with np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:
        days=[str(d) for d in z['days'] if str(d)<=END];n=len(days)
        assert days[:n0]==old_days and [str(s) for s in z['symbols']]==b['symbols']
        tail=None
        if extra_daily is not None:
            import gzip
            with gzip.open(extra_daily,'rt',encoding='utf8') as stream:tail=json.load(stream)
            if not tail.get('session') or tail['day']<=days[-1] or tail['day']>END or tail['observed_at']<tail['day']+'T15:00':raise ValueError('Invalid completed daily tail')
            days.append(tail['day']);n+=1
            last_factor=z['factor'][n-2].astype(np.float64);prior_raw=z['close'][n-2]/last_factor
            next_factor=last_factor.copy()
            for j,symbol in enumerate(b['symbols']):
                q=tail['quotes'].get(symbol,{})
                if q and (q.get('prev_close') or 0)>0 and np.isfinite(prior_raw[j]) and prior_raw[j]>0:next_factor[j]*=prior_raw[j]/q['prev_close']
        for field,old in list(b['data'].items()):
            value=z[field][:n-(1 if tail else 0)].astype(np.float64)
            if tail:
                extra=np.full(len(b['symbols']),np.nan)
                for j,symbol in enumerate(b['symbols']):
                    q=tail['quotes'].get(symbol,{})
                    if not q or str(q.get('source_time',''))[:8]!=tail['day'].replace('-',''):continue
                    if field=='factor':extra[j]=next_factor[j]
                    elif field=='amount':extra[j]=q.get('amount_yuan',np.nan)
                    elif field=='volume' and q.get('volume') is not None:extra[j]=q['volume']*100
                    elif field in ('open','high','low','close','upper','lower') and q.get(field) is not None:extra[j]=q[field]*next_factor[j]
                value=np.vstack([value,extra])
            if not np.array_equal(value[:n0],old,equal_nan=True):raise ValueError('Frozen daily prefix changed: '+field)
            b['data'][field]=value
    b['days']=days;D=b['data'];C=D['close'];N=len(b['symbols']);factor=D['factor']
    for field in ('open','high','low','close','upper','lower'):
        value=np.round(D[field]/factor,2)
        assert np.array_equal(value[:n0],b['raw'][field],equal_nan=True)
        b['raw'][field]=value
    b['mark']=pd.DataFrame(b['raw']['close']).where(lambda x:x>0).ffill().to_numpy()
    previous=np.vstack([np.full(N,np.nan),C[:-1]])
    valid=np.isfinite(C)&(C>0)&np.isfinite(previous)&(previous>0)&np.isfinite(D['amount'])&(D['amount']>0)
    up=valid&(np.abs(C-D['upper'])<=np.abs(factor)*.0051)
    height=np.zeros((n,N),np.int16);streak=np.zeros(N,np.int16)
    for t in range(n):streak=np.where(up[t],streak+1,0);height[t]=streak
    assert np.array_equal(height[:n0],b['height'])
    b['height']=height
    for field,window in (('ma5',5),('ma10',10)):
        value=pd.DataFrame(C).rolling(window,min_periods=window).mean().to_numpy()
        assert np.array_equal(value[:n0],b[field],equal_nan=True)
        b[field]=value
    turnover=np.where(valid&np.array([s.startswith(('SH','SZ')) for s in b['symbols']]),D['amount'],0).sum(axis=1)
    ratio=turnover/pd.Series(turnover).shift(1).rolling(60,min_periods=60).median().to_numpy()
    assert np.array_equal(ratio[:n0],b['volume_ratio'],equal_nan=True)
    b['volume_ratio']=ratio
    capacity=pd.DataFrame(D['amount']).shift(1).rolling(5,min_periods=5).mean().to_numpy()*.02
    assert np.array_equal(capacity[:n0],b['capacity'],equal_nan=True)
    b['capacity']=capacity
    b['corporate']=extend_actions(b['corporate'],corporate_actions(days,b['symbols'],OUT))
    for field in ('state','episodes','revision_state','revision_episodes'):
        b[field]=np.pad(b[field],((0,0),(0,n-n0),(0,K-len(old_topics))),constant_values=-1 if 'episodes' in field else 0)
    for prefix in ('short_','legacy_',''):
        for field in ('theme_rank','theme_share','theme_leader'):
            key=prefix+field;fill=32767 if field=='theme_rank' else -1 if field=='theme_leader' else 0
            b[key]=np.pad(b[key],((0,n-n0),(0,K-len(old_topics))),constant_values=fill)
    for key in ('candidates','original_candidates','revision_candidates'):
        b[key]=[list(rows)+[[] for _ in range(n-n0)] for rows in b[key]]
    final=pd.DataFrame({k:D[k][-1] for k in ('open','high','low','close','upper','lower','factor','amount')},index=b['symbols'])
    final['prev_close']=previous[-1]
    market=SimpleNamespace(symbols=b['symbols'],_dates={d:t for t,d in enumerate(days)},data=D,_prev=previous)
    seen=[]
    def collect(t,day,latest,facts,results,metrics,leaders,ret,limit,active):
        if t<n0:return
        if t:b['revision_episodes'][:,t]=b['revision_episodes'][:,t-1]
        for rank,tag in enumerate(sorted(metrics,key=lambda x:(-metrics[x]['share'],x)),1):
            k=topics[tag];b['short_theme_rank'][t,k]=rank
            b['short_theme_share'][t,k]=metrics[tag]['share'];b['short_theme_leader'][t,k]=leaders[tag]
        for tag,rs in results.items():
            k=topics[tag]
            for pi,r in enumerate(rs):
                b['revision_state'][pi,t,k]=STATE_CODE[r['state']]
                if r['state_changed']:b['revision_episodes'][pi,t,k]=t
        b['state'][:,t]=b['revision_state'][:,t];b['episodes'][:,t]=b['revision_episodes'][:,t]
        for field in ('theme_rank','theme_share','theme_leader'):b[field][t]=b['short_'+field][t]
        seen.append(dict(day=day,provider=packets[day]['provider'],tagged_stocks=len(latest),active_topics=len(metrics)))
    reconstruct(market,packets,days,final,{},[],on_day=collect)
    # Existing ranking/leadership consumers use the short, dated pools. Legacy
    # arrays are retained for compatibility but no legacy strategy is fitted.
    for field in ('theme_rank','theme_share','theme_leader'):b['legacy_'+field][n0:]=b['short_'+field][n0:]
    with path.with_suffix('.tmp').open('wb') as stream:pickle.dump(b,stream,protocol=pickle.HIGHEST_PROTOCOL)
    path.with_suffix('.tmp').replace(path)
    old=pd.read_csv(HERE/'daily_exam_v2/board-classes-v2/rolling/decision-facts/candidate-diagnosis-2020-2026.csv')
    diagnose(start=old_days[-1],end=END,out=OUT/'tail-diagnosis',bundle=b,packets=packets)
    tail=pd.read_csv(OUT/'tail-diagnosis/candidate-diagnosis-2026-2026.csv')
    rows=pd.concat([old.loc[old.day.le(old_days[-1])],tail.loc[tail.day.gt(old_days[-1])]],ignore_index=True)
    rows.to_csv(OUT/'decision-facts.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(seen).to_csv(OUT/'tail-coverage.csv',index=False,encoding='utf-8-sig')
    missing=[d for d in days[n0:] if d not in packets]
    result=dict(end=days[-1],frozen_prefix_end=old_days[-1],source_cutoff=cutoff.isoformat(),tail_sessions=n-n0,
        tail_labeled_sessions=len(seen),missing_label_days=missing,extra_topics=len(extra),decision_rows=len(rows),
        extra_daily=str(extra_daily) if extra_daily else None,
        note='原始日价及既有数组前缀逐项不变；尾段复用原reconstruct和已归档混合标签，缺标签不制造候选；额外完成日原价来自保留快照，因子只按已知前收除权参考衔接，不用当日收盘倒推')
    atomic_json(OUT/'coverage.json',result);return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.parse_args()
    print(json.dumps(build(),ensure_ascii=False),flush=True)
