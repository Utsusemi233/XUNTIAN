"""Fixed #19 rules, nullable inputs, and a read-only #22 candidate packet."""
from pathlib import Path
from datetime import datetime
import argparse,json,re,tarfile,sys

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar
from pandas.tseries.offsets import CustomBusinessDay

OUT=Path(__file__).resolve().parent;HERE=OUT.parent
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
if str(OUT) not in sys.path:sys.path.insert(0,str(OUT))
from inputs import TARGETS,PROVIDER,RESEARCH,TZ,save
from market import Market


def nullable_condition(condition,required):
    return condition.where(required.notna().all(axis=1),pd.NA).astype('boolean')


def price_features(bars,calendar,profit=None):
    splits=json.loads((OUT/'etf_splits.json').read_text()) if (OUT/'etf_splits.json').exists() else []
    parts=[]
    for symbol,raw in bars.groupby('symbol'):
        f=raw.set_index('day').reindex([d for d in calendar if raw.day.min()<=d<=raw.day.max()]).copy()
        f['symbol']=symbol
        f['raw_close']=f.close
        if TARGETS[symbol]['tradable']:
            # Reuse provider split/dividend adjusted OHLC for chart ratios; raw
            # CNY marks remain separate for orders and cash-event accounting.
            for c in ('open','high','low','close'):f[c]=f[c+'_adj']
            factor=pd.Series(1.,index=f.index)
            for event in splits:
                if event['symbol']==symbol:factor.loc[factor.index>=event['effective_date']]*=event['new_shares_per_old_share']
            f['volume_raw']=f.volume;f['volume']=f.volume/factor
        high120=f.high.rolling(120,min_periods=120).max();ma250=f.close.rolling(250,min_periods=250).mean()
        f['drawdown120']=f.close/high120-1
        f['ma250_distance']=f.close/ma250-1
        f['volume5_to60']=f.volume.rolling(5,min_periods=5).mean()/f.volume.rolling(60,min_periods=60).mean()
        f['amount_to60']=f.amount/f.amount.rolling(60,min_periods=60).mean()
        f['close_above_low']=f.close/f.low-1
        f['return5']=f.close/f.close.shift(5)-1
        f['return20']=f.close/f.close.shift(20)-1
        f['ma60_distance']=f.close/f.close.rolling(60,min_periods=60).mean()-1
        f['goodprice']=nullable_condition((f.close<=high120*.75)&(f.close>=ma250*.92)&(f.close<=ma250*1.08)&(f.volume5_to60<.6),
            f[['drawdown120','ma250_distance','volume5_to60']])
        req=pd.concat([f.drawdown120.shift(1).rename('prior_drawdown'),f[['amount_to60','close_above_low']]],axis=1)
        f['capitulation']=nullable_condition((f.close.shift(1)<=high120.shift(1)*.75)&(f.amount_to60>=2)&(f.close>f.low*1.03),req)
        f['prosperity']=pd.Series(pd.NA,index=f.index,dtype='boolean')
        if profit is not None and symbol in profit.symbol.unique():
            p=profit.loc[profit.symbol.eq(symbol)].set_index('day')
            f['median_parent_yoy_pct']=p.median_parent_yoy_pct.reindex(f.index)
            f['profit_coverage']=p.coverage.reindex(f.index)
            f['prosperity']=(f.median_parent_yoy_pct>20).where(f.median_parent_yoy_pct.notna()).astype('boolean')
        f['combo']=f.prosperity&(f.goodprice|f.capitulation)
        f['prosperity_reason']='dated_CSRC_proxy_parent_yoy' if profit is not None and symbol in profit.symbol.unique() else 'parent_profit_or_proxy_membership_unavailable'
        f.index.name='day';parts.append(f.reset_index())
    return pd.concat(parts,ignore_index=True)


def bank_signals(features):
    close=features.pivot(index='day',columns='symbol',values='close')
    spread=(close.SZ399986/close.SZ399986.shift(5)-1)-(close.SH000993/close.SH000993.shift(5)-1)
    cell=pd.Series(pd.NA,index=close.index,dtype='Int64')
    valid=spread.notna();cell.loc[valid]=np.where(spread[valid]<-.03,0,np.where(spread[valid]>.03,2,1))
    return pd.DataFrame(dict(day=close.index,bank_minus_it_5d=spread,bank_seesaw_bin=cell)).reset_index(drop=True)


def align_us10(calendar,out=OUT):
    source=pd.read_csv(out/'sources/DGS10.csv').dropna(subset=['DGS10'])
    day_col=source.columns[0];business=CustomBusinessDay(calendar=USFederalHolidayCalendar())
    rows=[]
    for d,v in source[[day_col,'DGS10']].itertuples(index=False,name=None):
        # H15's current release contains the preceding business day's observation.
        # Use the next US federal business day at the official 16:15 ET release.
        at=(pd.Timestamp(d)+business+pd.Timedelta(hours=16,minutes=15)).tz_localize('America/New_York').tz_convert('Asia/Shanghai')
        rows.append(dict(value_date=d,us10y_pct=float(v),available_at=at.isoformat(),key=at.tz_localize(None)))
    points=pd.DataFrame(rows).sort_values('key')
    targets=pd.DataFrame(dict(day=calendar));targets['key']=pd.to_datetime(targets.day)+pd.Timedelta(hours=20,minutes=10)
    aligned=pd.merge_asof(targets,points,on='key',direction='backward',tolerance=pd.Timedelta(days=10)).drop(columns='key')
    aligned['us10y_change5_bp']=(aligned.us10y_pct-aligned.us10y_pct.shift(5))*100
    aligned['us10y_clock']='H15_next_US_business_day_1615_ET_assumption_not_vintage_receipts'
    return aligned


def environment_features(calendar,out=OUT):
    env=pd.read_parquet(HERE/'env_features.parquet').set_index('date').reindex(calendar)
    f=align_us10(calendar,out).set_index('day')
    external=pd.read_parquet(HERE/'p1_history/external_asof.parquet')
    if 'day' in external:external=external.set_index('day')
    f['cn10y_pct']=external.cn10y_pct.reindex(calendar)
    f['cn_us10y_spread_pp']=f.cn10y_pct-f.us10y_pct
    f['turnover_yuan']=env.turnover_yuan
    f['turnover5_to60']=f.turnover_yuan.rolling(5,min_periods=5).mean()/f.turnover_yuan.rolling(60,min_periods=60).mean()
    # FRED oil observations have no historical release vintages here. Never date
    # an observed Brent price as if it had been public on its observation day.
    f['brent_change5']=np.nan
    rising=nullable_condition(f.us10y_change5_bp>=15,f[['us10y_change5_bp']])
    oil=pd.Series(pd.NA,index=f.index,dtype='boolean')
    low=nullable_condition(f.turnover5_to60<1.,f[['turnover5_to60']])
    f['li_defense']=(rising|oil)&low
    f['li_defense_reason']='Brent_history_release_clock_missing; US10_branch_usable_under_stated_release_assumption'
    f.index.name='day';return f.reset_index()


def parent_profit_asof(day):
    """True parent NP levels, using only disclosed versions available by that day."""
    cols=['symbol','period','NOTICE_DATE','version_available_date','PARENTNETPROFIT']
    f=pd.read_csv(RESEARCH/'research-ABCD/B/v2/financial_snapshots.csv.gz',usecols=cols)
    f=f.dropna(subset=['NOTICE_DATE','version_available_date','PARENTNETPROFIT'])
    f['available_date']=f[['NOTICE_DATE','version_available_date']].max(axis=1)
    # Date-only announcement becomes usable the following calendar day.
    f=f.loc[f.available_date.lt(day)].sort_values('available_date').drop_duplicates(['symbol','period'],keep='last')
    latest=f.sort_values('period').groupby('symbol',sort=False).tail(1).copy()
    previous=f.set_index(['symbol','period']).PARENTNETPROFIT
    prior_period=(pd.to_datetime(latest.period)-pd.DateOffset(years=1)).dt.strftime('%Y-%m-%d')
    keys=pd.MultiIndex.from_arrays([latest.symbol,prior_period])
    base=previous.reindex(keys).to_numpy()
    latest['parent_netprofit_yoy_pct']=np.where(np.isfinite(base)&(base!=0),(latest.PARENTNETPROFIT.to_numpy()-base)/np.abs(base)*100,np.nan)
    return latest[['symbol','period','available_date','PARENTNETPROFIT','parent_netprofit_yoy_pct']]


def latest_csrc_leaders(day,out=OUT):
    """Dated CSRC candidates only; never represent these as CSI constituents."""
    calendar=(PROVIDER/'calendars/day.txt').read_text().splitlines();date=max(d for d in calendar if d<=day)
    t=calendar.index(date);values={};pattern=re.compile(r'daily_basic/features/([a-z]{2}\d{6})/(free_share|total_share|total_mv).day.bin')
    with tarfile.open(RESEARCH/'inputs/daily_basic_qlib_features.tar.gz','r|gz') as archive:
        for item in archive:
            match=pattern.fullmatch(item.name)
            if not match:continue
            a=np.frombuffer(archive.extractfile(item).read(),dtype='<f4');pos=t-int(a[0])+1
            if 1<=pos<len(a) and np.isfinite(a[pos]) and a[pos]>0:
                values.setdefault(match[1].upper(),{})[match[2]]=float(a[pos])
    cap=pd.DataFrame.from_dict(values,orient='index');cap.index.name='symbol'
    cap['free_float_cap_cny_est']=cap.total_mv*cap.free_share/cap.total_share*10000
    ind=json.loads((HERE.parent/'handoff/claude/industry_by_date.json').read_text())['industry']
    ind=pd.DataFrame(ind);ind=ind.loc[ind.as_of.le(day)&ind.vendor_date.le(day)].sort_values('as_of').drop_duplicates('symbol',keep='last')
    merged=ind.merge(cap.reset_index(),on='symbol',how='inner').dropna(subset=['free_float_cap_cny_est'])
    merged=merged.loc[merged.industry.notna()&merged.industry.ne('')]
    merged=merged.sort_values(['industry','free_float_cap_cny_est','symbol'],ascending=[True,False,True])
    merged['rank']=merged.groupby('industry').cumcount()+1
    merged=merged.loc[merged['rank'].le(3)].merge(parent_profit_asof(day),on='symbol',how='left')
    merged['cap_date']=date;merged['membership_basis']='dated_CSRC_classification_NOT_CSI_index_membership'
    merged['tradable_candidate_only']=True
    market=Market('forward');quote_day=day if market.ready(day) else max(d for d in market.days if d<=day)
    frame=market.frame(quote_day);merged['quote_day']=quote_day
    merged['band']=merged.symbol.map(frame.band.to_dict())
    merged.to_csv(out/'leaders_csrc_latest.csv',index=False,encoding='utf-8-sig');return merged


def build(out=OUT):
    bars=pd.read_parquet(out/'bars.parquet');market=Market('replay')
    calendar=[d for d in market.calendar if bars.day.min()<=d<=bars.day.max()]
    profit=pd.read_parquet(out/'industry_profit.parquet') if (out/'industry_profit.parquet').exists() else None
    features=price_features(bars,calendar,profit);bank=bank_signals(features);env=environment_features(calendar,out)
    features.to_parquet(out/'asset_features.parquet',index=False);bank.to_parquet(out/'bank_features.parquet',index=False)
    env.to_parquet(out/'macro_features.parquet',index=False)
    day=bars.day.max();leaders=latest_csrc_leaders(day,out)
    latest=features.loc[features.day.eq(day)].copy()
    latest['name']=latest.symbol.map({s:v['name'] for s,v in TARGETS.items()})
    latest['tradable']=latest.symbol.map({s:v['tradable'] for s,v in TARGETS.items()})
    latest.to_csv(out/'latest_candidates.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(day=day,assets=len(latest),leaders=len(leaders),
        goodprice=int(latest.goodprice.fillna(False).sum()),capitulation=int(latest.capitulation.fillna(False).sum()),
        features=str(out/'asset_features.parquet')),ensure_ascii=False),flush=True)


if __name__=='__main__':build()
