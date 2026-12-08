"""#11-II date-aligned free-source updates; data only, predictors stay unchanged.

prepare writes a separate staging copy, reusing external_asof.parquet unchanged.
collect saves actual source receipts without publishing features. update writes
the single shared env_features.parquet only after the existing P1 release gate.
Missing publication clocks use actual receipt as an upper bound, never a
fabricated historical receipt. The ten historical feature definitions stay fixed.
"""
import argparse
from bisect import bisect_right
from datetime import datetime, timedelta
from pathlib import Path
import csv
import io
import json
import math
import zipfile

import pandas as pd
import requests

import external_environment as sources
from env_features import DEFAULT, COLUMNS, _read_frame, _write, read_env_features
from scoreboard import TZ, _instant

HERE=Path(__file__).resolve().parent
DATA=HERE/'p1_history'
LIVE=HERE/'external_live'
RECEIPTS=LIVE/'observations.jsonl'
STAGING=DATA/'env_features-preparation.parquet'
FIELDS=('cn10y_pct','usdcny_fix','dr007_pct','hs300_etf_510300_nav_yi',
    'hs300_equity_bond_spread_pp','vix_close','sp500_return','shsz_margin_change',
    'if_front_basis','im_front_basis')
MAX_AGE={k:5 for k in FIELDS}
MAX_AGE.update(hs300_etf_510300_nav_yi=125,if_front_basis=0,im_front_basis=0)


class SessionFetch:
    """One immutable source response per requested closed session, with receipt."""
    def __init__(self, day):
        self.folder=LIVE/'sources'/day
        self.received=[]

    def __call__(self,key,url,params=None,kind=None,headers=None):
        self.folder.mkdir(parents=True,exist_ok=True)
        p=self.folder/key
        meta=p.with_name(p.name+'.json.meta')
        if p.exists() and meta.exists():
            self.received.append(json.loads(meta.read_text('utf8'))['observed_at'])
            return p.read_bytes()
        response=requests.get(url,params=params,headers=headers,timeout=(5,20))
        response.raise_for_status()
        raw=response.content
        if kind=='json':response.json()
        if kind=='zip' and not zipfile.is_zipfile(io.BytesIO(raw)):raise ValueError('source is not an archive')
        observed=datetime.now(TZ).isoformat(timespec='microseconds')
        p.write_bytes(raw)
        self.received.append(observed)
        meta.write_text(json.dumps(dict(url=response.url,
            observed_at=observed),ensure_ascii=False,indent=2),'utf8')
        return raw


def _next(day,calendar):
    i=bisect_right(calendar,day)
    if i>=len(calendar):raise ValueError('Calendar has no next session')
    return calendar[i]


def _series(values):
    s=pd.Series(dict(values),dtype=float)
    s.index=pd.to_datetime(s.index)
    return s.sort_index()


def collect(day,calendar,fetcher=None):
    """Collect one closed session. No historical as-of/receipt time is backdated."""
    now=datetime.now(TZ)
    if day not in calendar or day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):
        raise ValueError('Requested session has not closed')
    fetcher=fetcher or SessionFetch(day)
    events=[];errors={}
    def add(feature,value,value_day,usable,source,published=None,basis='receipt_upper_bound'):
        value=float(value)
        if not math.isfinite(value):return
        events.append(dict(feature=feature,value=value,value_date=value_day,usable_from=usable,
            published_at=published,clock_basis=basis,source=source))
    def run(name,fn):
        try:fn()
        except (requests.RequestException,ValueError,KeyError,TypeError,IndexError,zipfile.BadZipFile) as exc:
            errors[name]=str(exc)[:240]
    year=int(day[:4]);target=pd.Timestamp(day)
    bonds={};pe={}
    def bond():
        bonds.update({str(pd.Timestamp(d).date()):float(v) for d,v in sources.bond(year,fetcher)})
        eligible=[d for d in bonds if d<day]
        if eligible:
            d=max(eligible)
            add('cn10y_pct',bonds[d],d,_next(d,calendar)+'T00:00:00+08:00',
                'https://yield.chinabond.com.cn/cbweb-mn/yc/downYearBzqx')
    run('cn10y_pct',bond)
    def fx():
        s=_series(sources.fx(pd.Period(day[:7],freq='M'),fetcher)).loc[:day].dropna()
        if len(s):
            d=str(s.index[-1].date())
            add('usdcny_fix',s.iloc[-1],d,d+'T09:15:00+08:00',
                'https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew')
    run('usdcny_fix',fx)
    def dr():
        url='https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/prr-md.json'
        obj=json.loads(fetcher('dr007.json',url,kind='json'))
        published=_instant(obj['data']['showDateCN'])
        for r in obj['records']:
            if r['productCode']=='DR007':
                d=datetime.strptime(r['date'],'%y-%m-%d').date().isoformat()
                add('dr007_pct',r['weightedRate'],d,_next(d,calendar)+'T00:00:00+08:00',url,
                    published.isoformat(),basis='source_release_clock')
    run('dr007_pct',dr)
    def us():
        f=sources.us_data(fetcher)
        for k in ('vix_close','sp500_return'):
            s=f[k].loc[:day].dropna()
            if len(s):
                usable=s.index[-1]
                d=str((usable-pd.Timedelta(days=1)).date())
                url=('https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv' if k=='vix_close'
                     else 'https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500')
                add(k,s.iloc[-1],d,str(usable.date())+'T07:00:00+08:00',url)
    run('us_overnight',us)
    def margin():
        f=pd.DataFrame(sources.financing(year,fetcher),columns=['day','market','balance'])
        f['balance']=pd.to_numeric(f.balance)
        s=f.pivot(index='day',columns='market',values='balance').reindex(columns=['001','007']).sum(axis=1,min_count=2)
        eligible=s.loc[s.index<day].dropna()
        if len(eligible):
            d=max(eligible.index);i=calendar.index(d)
            prior=calendar[i-1] if i else None
            if prior in s.index and s[prior]>0:
                add('shsz_margin_change',s[d]/s[prior]-1,d,_next(d,calendar)+'T00:00:00+08:00',
                    'https://datacenter-web.eastmoney.com/api/data/v1/get')
    run('shsz_margin_change',margin)
    def assets():
        items=sources.etf_assets(fetcher,with_dates=True)
        eligible=[r for r in items if r[0]<=target]
        if eligible:
            usable,value,period,published=max(eligible,key=lambda r:r[0])
            add('hs300_etf_510300_nav_yi',value,period,str(usable.date())+'T00:00:00+08:00',
                'https://api.fund.eastmoney.com/f10/JJGG',str(published.date())+'T23:59:59.999999+08:00',
                basis='source_publication_date_next_day')
    run('hs300_etf_510300_nav_yi',assets)
    def equity():
        pe.update({str(pd.Timestamp(d).date()):(p,c) for d,p,c in sources.csi_pe(year,fetcher)})
        eligible=[d for d in pe if d in bonds and d<day]
        if eligible:
            d=max(eligible)
            add('hs300_equity_bond_spread_pp',100/pe[d][0]-bonds[d],d,_next(d,calendar)+'T00:00:00+08:00',
                'https://www.csindex.com.cn/csindex-home/perf/index-perf')
    run('hs300_equity_bond_spread_pp',equity)
    def futures():
        compact=day.replace('-','')
        url=f'http://www.cffex.com.cn/sj/hqsj/rtj/{compact[:6]}/{compact[6:]}/{compact}_1.csv'
        raw=fetcher('cffex-daily.csv',url)
        records=list(csv.DictReader(io.StringIO(raw.decode('gb18030').lstrip('\ufeff'))))
        records=[{k.strip():str(v).strip() for k,v in r.items() if k is not None} for r in records]
        csi='https://www.csindex.com.cn/csindex-home/perf/index-perf'
        for product,code,feature in [('IF','000300','if_front_basis'),('IM','000852','im_front_basis')]:
            import re
            chain=sorted((r['合约代码'],r) for r in records if re.fullmatch(product+r'\d{4}',r.get('合约代码',''))
                         and float(r.get('成交量','0') or 0)>0)
            if not chain:continue
            if product=='IF' and day in pe:
                spot=pe[day][1]
            else:
                obj=json.loads(fetcher(f'csi-{code}.json',csi,dict(indexCode=code,startDate=compact,endDate=compact),kind='json'))
                valid=[r for r in obj['data'] if str(pd.Timestamp(r['tradeDate']).date())==day]
                spot=float(valid[-1]['close'])
            add(feature,float(chain[0][1]['今收盘'])/spot-1,day,day+'T15:15:00+08:00',url+' + '+csi)
    run('if_im_front_basis',futures)
    received=max(fetcher.received) if getattr(fetcher,'received',None) else datetime.now(TZ).isoformat(timespec='microseconds')
    for e in events:e['observed_at']=received
    return events,errors


def save_receipts(events,path=RECEIPTS):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    old=path.read_text('utf8').splitlines() if path.exists() else []
    known={_receipt_key(json.loads(s)) for s in old if s}
    with path.open('a',encoding='utf8') as f:
        for event in events:
            line=json.dumps(event,ensure_ascii=False,allow_nan=False,sort_keys=True)
            key=_receipt_key(event)
            if key not in known:f.write(line+'\n');known.add(key)


def _receipt_key(event):
    return json.dumps({k:v for k,v in event.items() if k!='observed_at'},sort_keys=True,ensure_ascii=False)


def read_receipts(path=RECEIPTS):
    known={}
    for s in Path(path).read_text('utf8').splitlines() if Path(path).exists() else []:
        if not s:continue
        row=json.loads(s);key=_receipt_key(row)
        if key not in known or _instant(row['observed_at']) < _instant(known[key]['observed_at']):known[key]=row
    return list(known.values())


def merge_history(frame,history=None):
    history=_read_frame(DATA/'external_asof.parquet') if history is None else history.copy()
    history=history.rename(columns={'day':'date'})
    if not set(FIELDS)<=set(history):raise ValueError('Expected the existing ten external columns')
    old=frame.set_index('date').copy()
    source=history.set_index('date')
    for k in FIELDS:
        if k not in old:old[k]=float('nan')
        old[k]=old[k].combine_first(source[k].reindex(old.index))
        if k+'__available_at' not in old:old[k+'__available_at']=pd.NA
    if 'external_alignment' not in old:old['external_alignment']=pd.NA
    common=old.index.intersection(source.index)
    old.loc[common,'external_alignment']='legacy_release_day_alignment'
    return old.reset_index()


def apply_receipts(frame,day,cutoff,events):
    """Only receipts already known by cutoff; no numeric zero for missing values."""
    cutoff=_instant(cutoff)
    if cutoff is None:raise ValueError('Invalid cutoff')
    if cutoff.date().isoformat()!=day:raise ValueError('Live cutoff must belong to the target session date')
    out=frame.copy();mask=out.date.eq(day)
    if mask.sum()!=1:raise ValueError('Environment must contain exactly one target row')
    for feature in FIELDS:
        valid=[]
        for e in events:
            if e['feature']!=feature:continue
            clocks=[_instant(e.get(k)) for k in ('observed_at','usable_from')]
            published=_instant(e.get('published_at'))
            if published is not None:clocks.append(published)
            if any(t is None for t in clocks) or max(clocks)>=cutoff:continue
            age=(pd.Timestamp(day)-pd.Timestamp(e['value_date'])).days
            if not 0<=age<=MAX_AGE[feature] or not math.isfinite(float(e['value'])):continue
            valid.append((e['value_date'],max(clocks),e))
        out.loc[mask,feature]=float('nan')
        out.loc[mask,feature+'__available_at']=pd.NA
        if valid:
            _,available,e=max(valid,key=lambda x:(x[0],x[1]))
            out.loc[mask,feature]=float(e['value'])
            out.loc[mask,feature+'__available_at']=available.isoformat(timespec='microseconds')
    out.loc[mask,'external_alignment']='actual_receipt_and_release'
    return out


def prepare(path=STAGING,base=DEFAULT):
    if Path(path).resolve()==Path(DEFAULT).resolve():raise ValueError('prepare cannot publish the shared table')
    before=read_env_features(base)
    merged=merge_history(before)
    _write(merged,path)
    after=read_env_features(path)
    pd.testing.assert_frame_equal(before.loc[:,list(COLUMNS)],after.loc[:,list(COLUMNS)])
    return dict(status='prepared_only',path=str(path),rows=len(after),base_columns=len(COLUMNS),
                external_columns=len(FIELDS),non_null={k:int(after[k].notna().sum()) for k in FIELDS})


def update(day=None):
    from long_live import released
    from tournament import _calendar
    now=datetime.now(TZ);day=day or now.date().isoformat()
    if day!=now.date().isoformat() or not released(day):return dict(status='not_released',start='2026-11-10',day=day)
    if (now.hour,now.minute)<(20,10):return dict(status='before_daily_release',day=day)
    events,errors=collect(day,_calendar())
    save_receipts(events)
    before=read_env_features()
    merged=apply_receipts(merge_history(before),day,datetime.now(TZ).isoformat(),read_receipts())
    _write(merged,DEFAULT)
    after=read_env_features()
    pd.testing.assert_frame_equal(before.loc[:,list(COLUMNS)],after.loc[:,list(COLUMNS)])
    row=after.loc[after.date.eq(day)].iloc[0]
    return dict(status='updated_data_only',day=day,available=[k for k in FIELDS if pd.notna(row[k])],
                missing=[k for k in FIELDS if pd.isna(row[k])],errors=errors)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['prepare','collect','update'])
    parser.add_argument('--day')
    args=parser.parse_args()
    if args.action=='prepare':result=prepare()
    elif args.action=='update':result=update(args.day)
    else:
        from tournament import _calendar
        calendar=_calendar();now=datetime.now(TZ)
        day=args.day or max(d for d in calendar if d<now.date().isoformat() or (d==now.date().isoformat() and now.hour>=15))
        events,errors=collect(day,calendar);save_receipts(events)
        result=dict(status='receipts_only',day=day,observations=len(events),features=[e['feature'] for e in events],errors=errors)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False))


if __name__=='__main__':main()
