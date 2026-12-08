"""Completed-bar index quotes and observed Shanghai/Shenzhen limit counts."""
from datetime import datetime
from pathlib import Path
import json,sys
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK)]
from model_exam_minutes import OUT as MARKET,fetch_baostock
from observation import atomic_json
from training_account import TZ
from trader.data.sources.local_minutes.catalog import CATALOG,footer_identity
from trader.data.sources.local_minutes.baostock_view import read_baostock_window


def grid(day):
    return pd.DatetimeIndex([pd.Timestamp(day+'T'+f'{m//60:02}:{m%60:02}'+':00',tz=TZ) for a,z in ((570,690),(780,900)) for m in range(a+5,z+1,5)])


def build_counts(b,days,root=MARKET,*,fetch_missing=True):
    root=Path(root);folder=root/'counts';folder.mkdir(exist_ok=True,parents=True)
    days=[d for d in days if not (folder/(d+'.parquet')).exists()]
    if not days:return
    names={s:j for j,s in enumerate(b['symbols'])};dates={d:t for t,d in enumerate(b['days'])};frames={d:[] for d in days};seen={d:set() for d in days};mismatch=[];sources=[]
    catalog=json.loads(CATALOG.read_text('utf8'));lo=min(days);hi=max(days)
    for entry in catalog['parquet']:
        if not any(g.get('time_min','')[:10]<=hi and g.get('time_max','')[:10]>=lo for g in entry['row_groups']):continue
        path=Path(entry['path'])
        if path.stat().st_size!=entry['bytes'] or footer_identity(path)!=entry['footer_sha256']:raise ValueError('JQ source identity changed')
        tc=entry['time_column'];cc=entry['code_column'];f=pq.read_table(path,columns=[tc,cc,'close'],filters=[(tc,'>=',pd.Timestamp(lo)),(tc,'<',pd.Timestamp(hi)+pd.Timedelta(days=1))]).to_pandas()
        if f.empty:continue
        f=f.rename(columns={tc:'timestamp',cc:'native_code'});f['day']=f.timestamp.dt.strftime('%Y-%m-%d')
        sources.append(str(path))
        for (day,code),g in f.groupby(['day','native_code'],sort=False):
            if day not in frames:continue
            symbol={'XSHG':'SH','XSHE':'SZ'}.get(str(code).split('.')[-1],'')+str(code).split('.')[0]
            if symbol not in names or symbol in seen[day]:continue
            t=dates[day];j=names[symbol];factor=b['data']['factor'][t,j]
            if not (b['data']['amount'][t,j]>0 and np.isfinite(factor) and factor>0):continue
            final=g.loc[g.timestamp.dt.strftime('%H:%M').eq('15:00')]
            if final.empty or abs(float(final.close.iloc[-1])-round(float(b['data']['close'][t,j]/factor),2))>.011:
                mismatch.append((symbol,day));continue
            series=g.drop_duplicates('timestamp').set_index('timestamp').close.sort_index();series.index=series.index.tz_localize(TZ)
            prices=series.reindex(grid(day),method='ffill').to_numpy(float)
            upper=round(float(b['data']['upper'][t,j]/factor),2);lower=round(float(b['data']['lower'][t,j]/factor),2)
            if not (np.isfinite(upper) and np.isfinite(lower) and upper>lower>0):continue
            frames[day].append((symbol,prices,upper,lower));seen[day].add(symbol)
    # Raw JQ price bases that fail the independent day close use genuine
    # unadjusted five-minute references; no close-ratio price restoration.
    for symbol,day in sorted(set(mismatch)):
        if symbol in seen[day]:continue
        ref=fetch_baostock(symbol,root,start=min(days),end=max(days),fetch=fetch_missing)
        if ref is None:continue
        packet=read_baostock_window(symbol,day,day,reference_path=ref);f=packet['frame']
        if f.empty:continue
        t=dates[day];j=names[symbol];factor=b['data']['factor'][t,j]
        final=f.loc[f.timestamp.dt.strftime('%H:%M').eq('15:00')]
        if final.empty or abs(float(final.close.iloc[-1])-round(float(b['data']['close'][t,j]/factor),2))>.011:continue
        prices=f.set_index('timestamp').close.sort_index().reindex(grid(day),method='ffill').to_numpy(float)
        upper=round(float(b['data']['upper'][t,j]/factor),2);lower=round(float(b['data']['lower'][t,j]/factor),2)
        if not (np.isfinite(upper) and np.isfinite(lower) and upper>lower>0):continue
        frames[day].append((symbol,prices,upper,lower));seen[day].add(symbol)
    for day,rows in frames.items():
        t=dates[day];D=b['data'];expected=sum(s.startswith(('SH','SZ')) and np.isfinite(D['upper'][t,j]) and np.isfinite(D['lower'][t,j]) and D['upper'][t,j]>D['lower'][t,j]>0 and D['amount'][t,j]>0 for j,s in enumerate(b['symbols']))
        ups=np.zeros(48,dtype=int);downs=ups.copy();observed=ups.copy()
        for symbol,prices,upper,lower in rows:
            valid=np.isfinite(prices);observed+=valid;ups+=valid&(prices>=upper-.005);downs+=valid&(prices<=lower+.005)
        f=pd.DataFrame(dict(timestamp=grid(day),limit_up_count=ups,limit_down_count=downs,limit_count_missing=expected-observed,observed_stocks=observed))
        f.to_parquet(folder/(day+'.parquet'),index=False)
        atomic_json(folder/(day+'.json'),dict(day=day,universe='沪深A股、有涨跌幅限制且当日有交易；不含北交所',expected_stocks=int(expected),readable_stocks=len(rows),source_files=sources,price_basis='native raw prices checked against independent day close; no scaling',clock='every count uses only last completed native bar at or before its five-minute label',missing_semantics='counts are observed lower bounds; comparisons retain unknown members as an interval, never treat missing as zero'))
        print(json.dumps(dict(market_counts=day,observed=len(rows),expected=int(expected)),ensure_ascii=False),flush=True)


class MarketMinutes:
    def __init__(self,b,root=MARKET):self.b=b;self.root=Path(root);self.day=None;self.frame=None;self.indices={}
    def load(self,t):
        day=self.b['days'][t]
        if self.day==day:return
        self.day=day;path=self.root/'counts'/(day+'.parquet');self.frame=pd.read_parquet(path) if path.exists() else pd.DataFrame()
        self.indices={}
        for symbol in ('SH000300','SZ399006'):
            path=self.root/'indices'/day/(symbol+'.parquet')
            if path.exists():self.indices[symbol]=pd.read_parquet(path)
    def points(self,t):
        self.load(t);stamps=list(self.frame.timestamp) if len(self.frame) else []
        stamps += [stamp for f in self.indices.values() for stamp in f.timestamp]
        return [s.isoformat() for s in stamps]
    def events(self,t,at):
        self.load(t);stamp=pd.Timestamp(at);result=[];day=self.b['days'][t]
        common=dict(day=day,kind='minute',start_at=(stamp-pd.Timedelta(minutes=5)).isoformat(),end_at=at,observed_at=datetime.now(TZ).isoformat(),source='native_completed_market_bars')
        if len(self.frame):
            rows=self.frame.loc[self.frame.timestamp.eq(stamp)]
            if len(rows):result.append(dict(common,symbol='$market',**{k:int(rows.iloc[-1][k]) for k in ('limit_up_count','limit_down_count','limit_count_missing')}))
        for symbol,f in self.indices.items():
            rows=f.loc[f.timestamp.eq(stamp)]
            if len(rows):
                seen=f.loc[f.timestamp.le(stamp)].sort_values('timestamp')
                result.append(dict(common,symbol=symbol,price=float(rows.iloc[-1]['close']),previous_close=float(rows.iloc[-1]['previous_close']),open=float(seen.iloc[0]['open']),high=float(seen.high.max()),low=float(seen.low.min()),
                    bar_low=float(rows.iloc[-1]['low']),bar_high=float(rows.iloc[-1]['high']),amount_yuan=float(seen.amount_yuan.sum()),
                    bar_amount_yuan=float(rows.iloc[-1]['amount_yuan']),amount_is_cumulative=True,interval_minutes=int(rows.iloc[-1].get('interval_minutes',5))))
        return result


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--local-only',action='store_true');args=parser.parse_args()
    from board_rolling import inputs
    b,*_=inputs();build_counts(b,[d for d in b['days'] if '2026-01-05'<=d<='2026-01-09'],fetch_missing=not args.local_only)
