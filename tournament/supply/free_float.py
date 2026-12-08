"""Build observed free-float market values from the existing daily-basic pack.

Tushare daily_basic free_share is in 10,000 shares; close/factor restores yuan.
No missing share, price, or industry value is filled with zero or forward-filled.
Market and industry sums are explicitly labelled as covered subtotals.
"""
from collections import defaultdict
from pathlib import Path
import json,re,tarfile
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
BASE=WORK/'private/research/market-patterns-20261105'
PRICE=WORK/'handoff/claude/daily_ohlc.npz'
PROVIDER=WORK/'private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider'
ARCHIVE=BASE/'inputs/daily_basic_qlib_features.tar.gz'
INDUSTRY=WORK/'handoff/claude/industry_by_date.json'

def main():
    calendar=(PROVIDER/'calendars/day.txt').read_text(encoding='utf-8-sig').splitlines()
    with np.load(PRICE) as z:
        mask=z['days']>='2020-08-01'; days=z['days'][mask];symbols=z['symbols']
        close=z['close'][mask];factor=z['factor'][mask]
        bj=z['is_bj'].astype(bool)
    listed={}
    for line in (PROVIDER/'instruments/all.txt').read_text(encoding='utf-8-sig').splitlines():
        symbol,begin,end=line.split()
        listed[symbol]=(begin,end)
    begins=np.array([listed.get(s,('9999-12-31',''))[0] for s in symbols])
    ends=np.array([listed.get(s,('',''))[1] for s in symbols])
    idx=np.array([np.searchsorted(calendar,d) if d<=calendar[-1] else -1 for d in days])
    valid_days=idx>=0
    lookup={s.lower():j for j,s in enumerate(symbols)}
    free=np.full(close.shape,np.nan,dtype=np.float32)
    pattern=re.compile(r'daily_basic/features/([a-z]{2}\d{6})/free_share\.day\.bin$')
    loaded=0
    with tarfile.open(ARCHIVE,'r|gz') as stream:
        for member in stream:
            match=pattern.fullmatch(member.name)
            if not match or match[1] not in lookup:continue
            values=np.frombuffer(stream.extractfile(member).read(),dtype='<f4')
            if len(values)<2:continue
            first=int(values[0]);pos=idx-first+1
            usable=valid_days & (pos>=1) & (pos<len(values))
            free[usable,lookup[match[1]]]=values[pos[usable]]
            loaded+=1
    priceok=np.isfinite(close)&(close>0)&np.isfinite(factor)&(factor>0)
    freeok=np.isfinite(free)&(free>0)
    covered=priceok&freeok
    vals=np.full(close.shape,np.nan,dtype=np.float64)
    np.divide(close,factor,out=vals,where=covered)
    vals[covered]*=free[covered].astype(float)*10000
    np.savez_compressed(HERE/'free-float-stock-values.npz',days=days,symbols=symbols,free_float_yuan=vals)
    data=json.loads(INDUSTRY.read_text(encoding='utf8'))
    snapshots=defaultdict(dict)
    for row in data['industry']:
        if row.get('industry') and row.get('vendor_date','')<=row['as_of']:
            snapshots[row['as_of']][row['symbol']]=row['industry']
    dates=sorted(snapshots); groupnames=sorted({v for m in snapshots.values() for v in m.values()});groups={v:i for i,v in enumerate(groupnames)}
    market_rows=[]; industry_rows=[]
    for i,day in enumerate(days):
        eligible=priceok[i];complete=covered[i]
        snapidx=np.searchsorted(dates,day,side='right')-1
        mapping=snapshots[dates[snapidx]] if snapidx>=0 else {}
        gid=np.array([groups.get(mapping.get(s),-1) for s in symbols],dtype=int)
        market_rows.append(dict(day=day,price_observed=int(eligible.sum()),free_covered=int(complete.sum()),
            free_missing_on_price_universe=int((eligible&~complete).sum()),
            covered_subtotal_yuan=float(np.nansum(vals[i])) if complete.any() else np.nan,
            provider_active_sh_sz=int((((begins<=day)&(ends>=day))&~bj).sum()) if day<=calendar[-1] else np.nan,
            provider_active_sh_sz_no_price=int((((begins<=day)&(ends>=day))&~bj&~eligible).sum()) if day<=calendar[-1] else np.nan,
            provider_active_bj_no_price=int((((begins<=day)&(ends>=day))&bj&~eligible).sum()) if day<=calendar[-1] else np.nan,
            industry_snapshot=dates[snapidx] if snapidx>=0 else '',
            industry_unmapped_price_symbols=int((eligible&(gid<0)).sum())))
        for g in np.unique(gid[eligible & (gid>=0)]):
            in_group=gid==g; ec=eligible&in_group; ok=complete&in_group
            industry_rows.append(dict(day=day,industry=groupnames[g],snapshot=dates[snapidx],
                price_observed=int(ec.sum()),free_covered=int(ok.sum()),
                free_missing_on_price_universe=int((ec&~ok).sum()),
                covered_subtotal_yuan=float(np.nansum(vals[i,ok])) if ok.any() else np.nan))
    market=pd.DataFrame(market_rows);industry=pd.DataFrame(industry_rows)
    market.to_csv(HERE/'free-float-market-coverage.csv',index=False,encoding='utf-8-sig')
    industry.to_csv(HERE/'free-float-industry-coverage.csv.gz',index=False,encoding='utf-8-sig')
    print('free-share files',loaded,'days',len(days),'valid values',int(covered.sum()),
          'market days with any',int((market.free_covered>0).sum()),
          'missing_on_price_days',int((market.free_missing_on_price_universe>0).sum()),flush=True)

if __name__=='__main__':main()
