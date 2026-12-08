"""#18/#19 independent source coverage and fixed-rule inputs; no core writes."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import argparse,io,json,sys

import numpy as np
import pandas as pd
import requests
from decimal import Decimal,ROUND_HALF_UP

OUT=Path(__file__).resolve().parent;HERE=OUT.parent
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
from long_inputs import INDEX,PROVIDER,RESEARCH
TZ=timezone(timedelta(hours=8))
TARGETS={**{s:dict(name=n,secid='1.'+s[2:],kind='sector_index',tradable=False) for s,n in INDEX.items()},
 'SH000300':dict(name='沪深300',secid='1.000300',kind='index',tradable=False),
 'SH000922':dict(name='中证红利',secid='1.000922',kind='index',tradable=False),
 'SZ399006':dict(name='创业板指',secid='0.399006',kind='index',tradable=False),
 'SZ399986':dict(name='中证银行',secid='0.399986',kind='index',tradable=False),
 'SH510300':dict(name='沪深300ETF',secid='1.510300',kind='benchmark_etf',tradable=True),
 'SH515080':dict(name='中证红利ETF',secid='1.515080',kind='benchmark_etf',tradable=True),
 'SZ159915':dict(name='创业板ETF',secid='0.159915',kind='style_etf',tradable=True),
 'SH588170':dict(name='科创半导体ETF',secid='1.588170',kind='theme_etf',tradable=True)}
TARGETS.update({
 'SH588000':dict(name='科创50ETF',secid='1.588000',kind='style_etf',tradable=True),
 'SH588200':dict(name='科创芯片ETF',secid='1.588200',kind='theme_etf',tradable=True),
 'SH515050':dict(name='5GETF',secid='1.515050',kind='theme_etf',tradable=True)})


def save(path,body):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp')
    temp.write_text(json.dumps(body,ensure_ascii=False,allow_nan=False,indent=2),encoding='utf8');temp.replace(path)


def fetch_prices(symbol,end,out=OUT,adjustment=0,start_override=None,require_end=False):
    """Reuse the existing validated Eastmoney daily-kline contract. No intraday bars."""
    start='1990-01-01' if TARGETS[symbol]['tradable'] else '2014-01-01'
    if start_override:start=start_override
    p=out/'sources'/f'{symbol}-since-listing-{end}.json' if TARGETS[symbol]['tradable'] else out/'sources'/f'{symbol}-{end}.json'
    if adjustment:p=p.with_name(p.stem+'-qfq.json')
    if start_override:p=p.with_name(p.stem+'-session.json')
    if p.exists():
        cached=json.loads(p.read_text('utf8'))
        if not require_end or any(r['day']==end for r in cached['rows']):return cached
    target=TARGETS[symbol]
    response=requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get',params=dict(
        secid=target['secid'],klt=101,fqt=adjustment,beg=start.replace('-',''),end=end.replace('-',''),lmt=10000,
        fields1='f1,f2,f3,f4,f5,f6',fields2='f51,f52,f53,f54,f55,f56,f57'),timeout=(6,20))
    response.raise_for_status();body=response.json();data=body.get('data') or {}
    if data.get('code')!=symbol[2:]:raise ValueError(f'{symbol}: source identity missing')
    rows=[]
    for line in data.get('klines',[]):
        a=line.split(',')
        if not start<=a[0]<=end:continue
        row=dict(day=a[0],symbol=symbol,open=float(a[1]),close=float(a[2]),high=float(a[3]),low=float(a[4]),
            volume=float(a[5])*100,amount=float(a[6]))
        if not all(np.isfinite(row[k]) and row[k]>0 for k in ('open','high','low','close')):raise ValueError('invalid OHLC')
        if not row['low']<=min(row['open'],row['close'])<=max(row['open'],row['close'])<=row['high']:raise ValueError('OHLC ordering')
        rows.append(row)
    if not rows or require_end and not any(r['day']==end for r in rows):
        raise ValueError(f'{symbol}: requested prices unavailable through {end}')
    packet=dict(symbol=symbol,source_name=data.get('name'),requested_start=start,requested_end=end,
        observed_at=datetime.now(TZ).isoformat(),source=response.url,
        adjustment='provider_forward_adjusted_price_not_proven_total_return' if adjustment else 'unadjusted',rows=rows)
    save(p,packet);return packet


def fetch_macro(series,out=OUT):
    p=out/'sources'/f'{series}.csv';meta=p.with_suffix('.json')
    if not p.exists():
        url='https://fred.stlouisfed.org/graph/fredgraph.csv'
        r=requests.get(url,params=dict(id=series,cosd='2014-01-01'),timeout=(6,25));r.raise_for_status()
        frame=pd.read_csv(io.StringIO(r.text))
        if series not in frame:raise ValueError('missing FRED series')
        p.parent.mkdir(parents=True,exist_ok=True);p.write_text(r.text,encoding='utf8')
        save(meta,dict(source=r.url,observed_at=datetime.now(TZ).isoformat(),series=series,
            historical_release_vintages=False,release_policy='conservative_lag_assumption_not_historical_receipts'))
    return pd.read_csv(p)


def local_coverage(out=OUT):
    old=pd.read_csv(HERE/'p1_history/index_daily.csv')
    rows=[]
    for symbol,g in old.groupby('symbol'):
        rows.append(dict(source='p1_history/index_daily.csv',symbol=symbol,start=g.day.min(),end=g.day.max(),n=len(g),
            usable='open/close only; lacks high/low/volume/amount',clock='historical daily-close assumption'))
    cal=(PROVIDER/'calendars/day.txt').read_text().splitlines()
    rows.append(dict(source=str(PROVIDER),symbol='stock_provider',start=cal[0],end=cal[-1],n=len(cal),
        usable='A-share features; calendar is not proof of each stock/history; no sector/ETF bins',clock='historical provider'))
    ind=json.loads((HERE.parent/'handoff/claude/industry_by_date.json').read_text())['industry']
    dates=sorted({r['as_of'] for r in ind})
    rows.append(dict(source='handoff/claude/industry_by_date.json',symbol='CSRC_snapshots',start=dates[0],end=dates[-1],n=len(ind),
        usable='dated CSRC issuer classifications; NOT CSI index historical constituents',clock='as_of/vendor_date'))
    f=pd.read_csv(RESEARCH/'research-ABCD/B/v2/financial_snapshots.csv.gz')
    available=f.version_available_date.dropna().astype(str)
    rows.append(dict(source='financial_snapshots.csv.gz',symbol='parent_netprofit',start=available.min(),end=available.max(),n=len(f),
        usable='PARENTNETPROFIT levels plus version_available_date; growth_pct is deducted-single-quarter, cannot substitute',clock='use max of disclosed/version dates, after date-only disclosure'))
    env=pd.read_parquet(HERE/'env_features.parquet')
    rows.append(dict(source='env_features.parquet',symbol='environment',start=env.date.min(),end=env.date.max(),n=len(env),
        usable=f'{len(env.columns)} columns; exact existing core table, not assume external columns merged',clock='source_observed_at or explicit replay close assumption'))
    frame=pd.DataFrame(rows);frame.to_csv(out/'local_coverage.csv',index=False,encoding='utf-8-sig');return frame


def collect(end='2026-11-05',out=OUT):
    now=datetime.now(TZ)
    if end>now.date().isoformat() or (end==now.date().isoformat() and now.hour<15):raise ValueError('requested session not closed')
    out=Path(out);out.mkdir(parents=True,exist_ok=True);local_coverage(out)
    errors={};packets=[]
    def one(symbol):
        try:return symbol,fetch_prices(symbol,end,out),None
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc:return symbol,None,str(exc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for symbol,packet,error in pool.map(one,TARGETS):
            if error:errors[symbol]=error
            else:packets.append(packet)
    bars=[];coverage=[]
    for packet in packets:
        symbol=packet['symbol'];rows=packet['rows'];bars.extend([dict(r,observed_at=packet['observed_at']) for r in rows])
        coverage.append(dict(symbol=symbol,source_name=packet['source_name'],**TARGETS[symbol],
            first=rows[0]['day'],last=rows[-1]['day'],n=len(rows),observed_at=packet['observed_at']))
    frame=pd.DataFrame(bars)
    def adjusted(symbol):
        try:return symbol,fetch_prices(symbol,end,out,adjustment=1),None
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc:return symbol,None,str(exc)
    adjusted_rows=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for symbol,packet,error in pool.map(adjusted,[s for s,v in TARGETS.items() if v['tradable']]):
            if error:errors[symbol+'_qfq']=error
            else:
                adjusted_rows.extend([dict(day=r['day'],symbol=symbol,**{k+'_adj':r[k] for k in ('open','close','high','low')},
                    adjusted_observed_at=packet['observed_at']) for r in packet['rows']])
    if adjusted_rows:frame=frame.merge(pd.DataFrame(adjusted_rows),on=['day','symbol'],how='left',validate='one_to_one')
    if bars:
        calendar=(PROVIDER/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()
        frame=attach_prev_close(frame,calendar)
        frame.sort_values(['symbol','day']).to_parquet(out/'bars.parquet',index=False)
        frame.loc[frame.symbol.isin([s for s,v in TARGETS.items() if v['tradable']]),
            ['symbol','day','open','high','low','close','prev_close','volume','amount','observed_at']].sort_values(['symbol','day']).to_parquet(out/'etf_daily.parquet',index=False)
    pd.DataFrame(coverage).to_csv(out/'price_coverage.csv',index=False,encoding='utf-8-sig')
    for series in ('DGS10','DCOILBRENTEU'):
        try:fetch_macro(series,out)
        except (requests.RequestException,ValueError,KeyError) as exc:errors[series]=str(exc)
    save(out/'collection.json',dict(end=end,symbols=len(packets),errors=errors,generated_at=datetime.now(TZ).isoformat(),
        status='complete' if not errors else 'partial',production_written=False))
    print(json.dumps(dict(symbols=len(packets),rows=len(bars),errors=errors),ensure_ascii=False),flush=True)


def attach_prev_close(frame,calendar):
    previous={d:calendar[i-1] for i,d in enumerate(calendar) if i}
    lookup=frame.set_index(['symbol','day']).close
    keys=pd.MultiIndex.from_arrays([frame.symbol,frame.day.map(previous)],names=['symbol','day'])
    frame=frame.copy();frame['prev_close']=lookup.reindex(keys).to_numpy();return frame


def decorate_core_quotes(frame,out=OUT,adjusted=None):
    """Explicitly derived historic 10% limits for the two broad core ETFs."""
    frame=frame.copy();divs=pd.read_csv(out/'etf_dividends.csv')
    splits=json.loads((out/'etf_splits.json').read_text())
    if adjusted is None:
        bars=pd.read_parquet(out/'bars.parquet')
        adjusted=bars.loc[bars.symbol.isin(['SH510300','SH515080']),['symbol','day','close_adj']]
    for c in ('ma10','ma60','upper','lower','tick'):frame[c]=np.nan
    frame['source']='eastmoney_daily_kline_unadjusted';frame['limit_source']=None
    for symbol in ('SH510300','SH515080'):
        ids=frame.index[frame.symbol.eq(symbol)];f=frame.loc[ids].sort_values('day')
        adj=adjusted.loc[adjusted.symbol.eq(symbol)].set_index('day').close_adj
        # Rolling MA in signal-adjusted units, converted to the day's raw CNY.
        aligned=f.day.map(adj);factor=aligned.to_numpy()/f.close.to_numpy()
        for n in (10,60):frame.loc[f.index,f'ma{n}']=pd.Series(aligned.to_numpy()).rolling(n,min_periods=n).mean().to_numpy()/factor
        for i,row in f.iterrows():
            if pd.isna(row.prev_close):continue
            cash=divs.loc[divs.symbol.eq(symbol)&divs.ex_date.eq(row.day),'cash_dividend_cny_per_share'].sum()
            ratio=float(np.prod([e['new_shares_per_old_share'] for e in splits if e['symbol']==symbol and e['effective_date']==row.day]))
            reference=(float(row.prev_close)-float(cash))/ratio
            for field,multiplier in [('upper','1.1'),('lower','.9')]:
                value=(Decimal(str(reference))*Decimal(multiplier)).quantize(Decimal('.001'),rounding=ROUND_HALF_UP)
                frame.loc[i,field]=float(value)
            frame.loc[i,'tick']=.001;frame.loc[i,'limit_source']='derived_SSE_10pct_rule_with_cash_split_reference_and_half_up_001'
    return frame


def refresh_session(day,symbols=('SH510300','SH515080'),out=OUT):
    now=datetime.now(TZ)
    if day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):
        return dict(status='requested_session_not_closed',day=day)
    existing=pd.read_parquet(out/'etf_daily.parquet');fresh=[];adjusted=[]
    for symbol in symbols:
        packet=fetch_prices(symbol,day,out,start_override=day)
        rows=[dict(r,observed_at=packet['observed_at']) for r in packet['rows'] if r['day']==day]
        if len(rows)!=1:raise ValueError(f'{symbol}: exact closed session unavailable')
        fresh.extend(rows)
        q=fetch_prices(symbol,day,out,adjustment=1)
        adjusted.extend([dict(symbol=symbol,day=r['day'],close_adj=r['close']) for r in q['rows']])
    combined=pd.concat([existing,pd.DataFrame(fresh)],ignore_index=True).drop_duplicates(['symbol','day'],keep='last')
    calendar=(PROVIDER/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()
    combined=attach_prev_close(combined,calendar).sort_values(['symbol','day'])
    combined=decorate_core_quotes(combined,out,pd.DataFrame(adjusted))
    combined.to_parquet(out/'etf_daily.parquet',index=False)
    combined.loc[combined.day.eq(day)].to_csv(out/f'etf-quotes-{day}.csv',index=False,encoding='utf-8-sig')
    return dict(status='ok',day=day,symbols=symbols,quotes=str(out/f'etf-quotes-{day}.csv'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['coverage','collect','session'])
    parser.add_argument('--end',default='2026-11-05');args=parser.parse_args()
    if args.action=='coverage':OUT.mkdir(parents=True,exist_ok=True);print(local_coverage().to_string(index=False))
    elif args.action=='session':print(json.dumps(refresh_session(args.end),ensure_ascii=False))
    else:collect(args.end)
