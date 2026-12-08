"""Appendix six: native ETF bars and explicitly labelled index-return proxies."""
from pathlib import Path
from datetime import datetime
import json,sys
import pandas as pd
HERE=Path(__file__).resolve().parent;sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from model_exam_minutes import fetch_baostock
from trader.data.sources.local_minutes.baostock_view import read_baostock_window
from observation import atomic_json
from training_account import TZ
ROOT=HERE/'daily_exam_v2/model-v31-real-supp6'
PROXIES={'SH000300':'SH510300','SZ399006':'SZ159915'}
DAILY=HERE.parents[1]/'tournament/midline19/etf_daily.parquet'

def collect():
    daily=pd.read_parquet(DAILY);audit=[]
    for index,etf in PROXIES.items():
        ref=fetch_baostock(etf,ROOT/'market',start='2025-12-31',end='2026-11-06')
        f=read_baostock_window(etf,'2026-01-02','2026-11-06',reference_path=ref)['frame']
        for day,g in f.groupby(f.timestamp.dt.strftime('%Y-%m-%d')):
            d=daily[(daily.symbol==etf)&(daily.day==day)]
            if len(d)!=1:raise ValueError('ETF daily reference missing: '+etf+' '+day)
            last=g.sort_values('timestamp').iloc[-1]
            delta=abs(float(last.close)-float(d.iloc[0].close))
            readable=len(g)>=43 and last.timestamp.strftime('%H:%M')=='15:00' and delta<=.0051
            out=g.copy();out['previous_close']=float(d.iloc[0].prev_close)
            folder=ROOT/'market/indices'/day;folder.mkdir(parents=True,exist_ok=True)
            if readable:out.to_parquet(folder/(index+'.parquet'),index=False)
            meta=dict(day=day,index=index,proxy=etf,label='ETF代理',rows=len(g),reference=str(ref),daily_reference=str(DAILY),previous_close=float(d.iloc[0].prev_close),close=float(last.close),interval_minutes=5,observed_at=datetime.now(TZ).isoformat())
            meta.update(readable=readable,independent_close_delta=delta,close_tolerance_yuan=.0051)
            atomic_json(folder/(index+'.json'),meta);audit.append(meta)
        print(json.dumps(dict(etf=etf,days=sum(a['proxy']==etf for a in audit)),ensure_ascii=False),flush=True)
    atomic_json(ROOT/'market/etf-coverage.json',dict(rows=audit,label='ETF代理；原生5分钟，不制造指数点位',daily_source=str(DAILY)))
if __name__=='__main__':collect()
