"""Read the compact current snapshot and the later-acquired historical series."""
from __future__ import annotations
from datetime import date,datetime
import json
from pathlib import Path
import pandas as pd
from .enrich import RUN
from .history import OUT,TZ
from .capture_mx import ROOT

COMPACTS=(RUN/'compact-v5.json',RUN/'compact-v4.json',RUN/'compact-v3.json',RUN/'compact-v2.json')
HISTORIES=(OUT/'manifest-v7.json',OUT/'manifest-v6.json',OUT/'manifest-v5.json',OUT/'manifest-v4.json',OUT/'manifest-v3.json',OUT/'manifest-v2.json')


def _clock(as_of):
    t=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if t.tzinfo is None or t.utcoffset() is None:raise ValueError('as_of requires timezone')
    return t


def read_latest(as_of,through_day=None):
    """Return the compact immutable packet only after its actual availability."""
    t=_clock(as_of)
    candidates=[]
    paths=set(COMPACTS)
    paths.update(ROOT.glob('*/market_background/*/compact-*.json'))
    for path in paths:
        if path.exists():
            d=json.loads(path.read_text(encoding='utf8'))
            if (d.get('schema')=='market-background-compact-v1'
                    and datetime.fromisoformat(d['available_at'])<=t
                    and d.get('market_day','9999-99-99')<=min(t.astimezone(TZ).date().isoformat(),through_day or '9999-99-99')):
                candidates.append((d['market_day'],datetime.fromisoformat(d['available_at']),d))
    return max(candidates,key=lambda x:(x[0],x[1]))[2] if candidates else None


def read_history(as_of,start_day,end_day):
    """Return retrospective history after acquisition; this is not a past vintage."""
    t=_clock(as_of);start=date.fromisoformat(start_day);end=date.fromisoformat(end_day)
    if start>end:raise ValueError('start day exceeds end day')
    m=None; selected=None
    for path in HISTORIES:
        if path.exists():
            candidate=json.loads(path.read_text(encoding='utf8'))
            if datetime.fromisoformat(candidate['available_at'])<=t:
                m=candidate;selected=path;break
    if m is None:return None
    end=min(end,t.astimezone(datetime.fromisoformat(m['available_at']).tzinfo).date())
    if end<start:raise ValueError('requested interval is after cutoff')
    s,e=start.strftime('%Y%m%d'),end.strftime('%Y%m%d'); sd,ed=start.isoformat(),end.isoformat()
    f=pd.read_parquet(m['etf_flow_path']);f=f[(f.trade_date>=s)&(f.trade_date<=e)]
    b=pd.read_parquet(m['bank_tech_path']);b=b[(b.day>=sd)&(b.day<=ed)]
    v=pd.read_parquet(m['stock_turnover_path']);v=v[(v.date>=sd)&(v.date<=ed)]
    r=pd.read_parquet(m['margin_path']);r=r[(r.trade_date.astype(str)>=s)&(r.trade_date.astype(str)<=e)]
    # Daily captures are available only after their own receipt and publication.
    rows={};conflicts=set();effective_at=_clock(m['available_at'])
    for item in r.to_dict('records'):
        key=(str(item['trade_date']),item['exchange_id']);rows[key]=item
    for path in ROOT.glob('*/market_background/daily-*/detail.json'):
        detail=json.loads(path.read_text(encoding='utf8'))
        if _clock(detail['available_at'])>t:continue
        for item in detail.get('margin_rows',[]):
            key=(str(item.get('trade_date','')),item.get('exchange_id'))
            if not (s<=key[0]<=e and key[1] in ('SSE','SZSE') and _clock(item['observed_at'])<=t):continue
            if key in conflicts:continue
            previous=rows.get(key)
            if previous is not None and any(abs(float(previous[c])-float(item[c]))>1 for c in ('rzye','rqye','rzrqye')):
                rows.pop(key,None);conflicts.add(key);effective_at=max(effective_at,_clock(detail['available_at']))
            elif previous is None:
                rows[key]=item;effective_at=max(effective_at,_clock(detail['available_at']))
    r=pd.DataFrame(list(rows.values()),columns=list(dict.fromkeys([*r.columns,'exchange_id','trade_date','rzye','rqye','rzrqye','observed_at','source'])))
    world={}
    for kind,meta in m['overseas'].items():
        df=pd.read_csv(meta['path'])
        if kind=='semiconductor':
            datecol='observation_date' if 'observation_date' in df else 'DATE'
            df=df.rename(columns={datecol:'day','NASDAQSOX':'close'})
            df['close']=pd.to_numeric(df['close'],errors='coerce');df=df.dropna(subset=['close'])
        df=df[(df.day>=sd)&(df.day<=ed)].copy()
        world[kind]=df
    return {'mode':'retrospective_current_source_vintage','available_at':effective_at.isoformat(),
            'published_at':None,'manifest_path':str(selected),'etf_flows':f,'bank_tech':b,
            'stock_turnover':v,'margin':r,'margin_conflicts':sorted(conflicts),'overseas':world,
            'warning':'历史值为事后取得；缺逐项真实发布时间，不作为当时已知证明。'}


def read_daily(as_of,start_day,end_day):
    """Read the saved one-row-per-session background table after publication."""
    cutoff=_clock(as_of);start=date.fromisoformat(start_day);end=date.fromisoformat(end_day)
    if start>end:raise ValueError('start day exceeds end day')
    options=[]
    for path in OUT.glob('daily-background-*.json'):
        meta=json.loads(path.read_text(encoding='utf8'))
        if _clock(meta['available_at'])<=cutoff:options.append((meta['available_at'],meta))
    if not options:return None
    meta=max(options,key=lambda x:x[0])[1]
    end=min(end,cutoff.astimezone(TZ).date())
    if end<start:raise ValueError('requested interval is after cutoff')
    table=pd.read_parquet(meta['path'])
    table=table.loc[table.day.between(start.isoformat(),end.isoformat())].reset_index(drop=True)
    return dict(mode='retrospective_current_source_vintage',available_at=meta['available_at'],
                source_cutoff=meta['source_cutoff'],frame=table,path=meta['path'],
                meaning=meta['meaning'])
