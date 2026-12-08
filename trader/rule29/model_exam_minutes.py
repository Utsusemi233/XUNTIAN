"""Native 2026 exam bars: JQ January--April, BaoStock five minutes thereafter.

This is a retrospective source delivery. Received clocks are retained separately
from market bar ends; five-minute bars are never expanded into invented minutes.
"""
from collections import defaultdict,Counter
from datetime import datetime
from pathlib import Path
import argparse,gzip,json,sys
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK)]
from observation import atomic_json
from training_account import TZ
from trader.data.sources.local_minutes.adapter import read_window
from trader.data.sources.local_minutes.baostock_view import read_baostock_window

OUT=HERE/'daily_exam_v2/model-v31-real-supp5/market'
FIELDS='date,time,code,open,high,low,close,volume,amount,adjustflag'


def named_bundle():
    import pickle
    from board_rolling import inputs
    path=OUT.parent/'extended-inputs'
    if not (path/'coverage.json').exists():return inputs()[0]
    mapped=path/'readonly-buffers'
    if (mapped/'source.json').exists():
        from model_bundle_cache import load
        identity=json.loads((mapped/'source.json').read_text('utf8'));stat=(path/'bundle.pkl').stat()
        if identity['size']!=stat.st_size or identity['mtime_ns']!=stat.st_mtime_ns:raise ValueError('Readonly replay cache differs from source; rebuild before starting')
        b=load(mapped)
    else:
        with (path/'bundle.pkl').open('rb') as stream:b=pickle.load(stream)
    provider=Path(json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'))['provider'])
    calendar=(provider/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()
    next_day=next(d for d in calendar if d>b['days'][-1])
    b['execution_calendar']=b['days']+[next_day]
    return b


def normalize(frame,interval,source):
    f=frame.copy()
    if f.empty:return f
    f=f.rename(columns={'volume_native':'volume_shares','amount_native':'amount_yuan'})
    for k in ('open','high','low','close','volume_shares','amount_yuan'):f[k]=pd.to_numeric(f[k],errors='coerce')
    minute=f.timestamp.dt.hour*60+f.timestamp.dt.minute
    regular=minute.between(571,690)|minute.between(781,900)
    valid=regular&np.isfinite(f[['open','high','low','close','volume_shares','amount_yuan']]).all(axis=1)
    valid&=f[['open','high','low','close']].gt(0).all(axis=1)&f.volume_shares.ge(0)&f.amount_yuan.ge(0)
    valid&=f.low.le(f[['open','close']].min(axis=1))&f.high.ge(f[['open','close']].max(axis=1))
    if f.timestamp.duplicated().any():raise ValueError('Conflicting native bar ends')
    f['input_valid']=valid;f['can_match']=valid&f.volume_shares.gt(0)&f.amount_yuan.gt(0)
    f['volume_native']=f.volume_shares;f['interval_minutes']=interval
    f['bar_start']=f.timestamp-pd.Timedelta(minutes=interval)
    f['source_id']=source;f['bounded_estimate']=False
    return f.sort_values('timestamp').reset_index(drop=True)


def check_day(f,expected):
    if f.empty:return dict(readable=False,reason='empty_native_day',rows=0)
    interval=int(f.interval_minutes.iloc[0]);valid=f.loc[f.input_valid]
    coverage=len(valid)/(240//interval)
    final=valid.loc[valid.timestamp.dt.strftime('%H:%M').eq('15:00')]
    difference=abs(float(final.close.iloc[-1])-expected['close']) if len(final) else None
    okay=coverage>=.9 and difference is not None and difference<=.011
    return dict(readable=okay,reason='native_raw_day' if okay else 'incomplete_or_raw_close_mismatch',rows=len(f),valid_rows=len(valid),interval_minutes=interval,bar_coverage=coverage,raw_close_difference=difference)


def pools(b):
    """Same empty-account named pool as RealInput, without paid model calls."""
    from model_real_input import RealInput,OUT as OLD
    reader=RealInput(b,datetime.now(TZ),OLD)
    state=dict(cash=1e7,lots=[],marks={},claims={})
    result=[]
    for t,day in enumerate(b['days']):
        if not '2026-01-02'<=day<='2026-11-06':continue
        _,key=reader.build(t-1,state,day,{})
        result.extend(dict(symbol=s,day=day,role='named_candidate') for s in sorted(key['assets']))
    return result


def fetch_baostock(symbol,root=OUT,*,start='2026-01-05',end='2026-11-06',fetch=True):
    legacy=Path(root)/'baostock'/f'{symbol}.json'
    if legacy.exists():
        raw=json.loads(legacy.read_text('utf8'))
        if raw.get('error_code')=='0' and raw.get('start','9999')<=start and raw.get('end','')>=end:return legacy
    path=Path(root)/'baostock'/f'{symbol}-{start}-{end}.json';path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        r=json.loads(path.read_text('utf8'))
        if r.get('error_code')=='0':return path
        network=r.get('error_code')=='10002007' or r.get('error_code')=='exception' and any(word in r.get('error_msg','').lower() for word in ('timeout','timed out','connection','network'))
        if not fetch or not network:raise ValueError('Inspect the saved failed BaoStock request: '+str(path))
        path.rename(path.with_name(path.stem+'-failed-before-'+datetime.now(TZ).strftime('%Y%m%dT%H%M%S%f')+'.json'))
    if not fetch or symbol.startswith('BJ'):return None  # BaoStock does not cover Beijing.
    import baostock as bs
    r=dict(symbol=symbol,start=start,end=end,frequency='5',adjustflag='3',requested_at=datetime.now(TZ).isoformat())
    import time
    from model_replay_runtime import transient
    attempts=[]
    for attempt in range(5):
        rows=[];retryable=False
        try:
            login=bs.login()
            if login.error_code!='0':
                r.update(fields=FIELDS.split(','),rows=[],error_code=login.error_code,error_msg=login.error_msg);retryable=login.error_code=='10002007'
            else:
                query=bs.query_history_k_data_plus(symbol[:2].lower()+'.'+symbol[2:],FIELDS,start_date=r['start'],end_date=r['end'],frequency='5',adjustflag='3')
                while query.error_code=='0' and query.next():rows.append(query.get_row_data())
                r.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg);retryable=query.error_code=='10002007'
        except Exception as exc:r.update(fields=FIELDS.split(','),rows=rows,error_code='exception',error_msg=repr(exc));retryable=transient(exc)
        finally:
            try:bs.logout()
            except Exception as exc:r['logout_warning']=repr(exc)
        attempts.append(dict(attempt=attempt+1,error_code=r['error_code'],error_msg=r['error_msg'],partial_rows=rows if r['error_code']!='0' else [],received_at=datetime.now(TZ).isoformat()))
        if r['error_code']=='0' or not retryable:break
        if attempt<4:time.sleep(2**(attempt+1))
    r['network_attempts']=attempts
    r['received_at']=datetime.now(TZ).isoformat();atomic_json(path,r)
    if r['error_code']!='0':raise RuntimeError(f'BaoStock request failed after {len(attempts)} attempts; raw packet retained: '+str(path))
    return path


def materialize(b,requests,root=OUT,*,write_summary=True):
    root=Path(root);root.mkdir(parents=True,exist_ok=True);names={s:j for j,s in enumerate(b['symbols'])};dates={d:t for t,d in enumerate(b['days'])}
    groups=defaultdict(list)
    for row in requests:groups[(row['symbol'],row['day'][:7])].append(row)
    results=[]
    for serial,((symbol,month),keys) in enumerate(sorted(groups.items(),key=lambda x:(x[0][1],x[0][0])),1):
        pending=[]
        for row in keys:
            meta=root/'bars'/row['day']/(symbol+'.json')
            if meta.exists():results.append(json.loads(meta.read_text('utf8')))
            else:pending.append(row)
        if not pending:continue
        first=min(r['day'] for r in pending);last=max(r['day'] for r in pending);frame=pd.DataFrame();source=[]
        if month<='2026-04':
            p=read_window(symbol,first,last,family='jq');source=p['sources']
            if p['status']!='conflicts_present':frame=normalize(p['frame'],1,'JQ_native_1m')
        reference=None
        for row in pending:
            day=row['day'];t=dates[day];j=names[symbol]
            expected={k:round(float(b['data'][k][t,j]/b['data']['factor'][t,j]),2) for k in ('open','high','low','close')}
            g=frame.loc[frame.timestamp.dt.date.astype(str).eq(day)].copy() if len(frame) else pd.DataFrame()
            audit=check_day(g,expected);selected_source=source
            if not audit['readable'] and float(b['data']['amount'][t,j])>0:
                if reference is None:reference=fetch_baostock(symbol,root,start=first,end=last)
                if reference:
                    p=read_baostock_window(symbol,day,day,reference_path=reference)
                    other=normalize(p['frame'],5,'BaoStock_native_5m');other_audit=check_day(other,expected)
                    if other_audit['readable']:g=other;audit=other_audit;selected_source=p['sources']
            record=dict(**row,**audit,observed_at=datetime.now(TZ).isoformat(),source=selected_source,expected_raw=expected,price_scaling='none',source_role='retrospective_exam_native_bars')
            amount=float(b['data']['amount'][t,j])
            if np.isfinite(amount) and amount==0:record.update(nontrading_daily=True)
            folder=root/'bars'/day;folder.mkdir(parents=True,exist_ok=True)
            if audit['readable']:
                path=folder/(symbol+'.parquet');g.to_parquet(path,index=False);record['path']=str(path)
            atomic_json(folder/(symbol+'.json'),record);results.append(record)
        print(json.dumps(dict(group=serial,total_groups=len(groups),symbol=symbol,month=month,readable=sum(r['readable'] for r in results),processed=len(results)),ensure_ascii=False),flush=True)
        if write_summary:atomic_json(root/'coverage.json',coverage(results,requests))
    result=coverage(results,requests)
    if write_summary:atomic_json(root/'coverage.json',result)
    return result


def coverage(rows,requests):
    active=[r for r in rows if not r.get('nontrading_daily')];good=sum(r['readable'] for r in active)
    by_day={}
    for day in sorted({r['day'] for r in requests}):
        needed=[r for r in requests if r['day']==day];known=[r for r in active if r['day']==day]
        by_day[day]=dict(requested=len(needed),readable=sum(r['readable'] for r in known),confirmed_coverage=sum(r['readable'] for r in known)/len(needed))
    return dict(status='complete' if len(rows)==len(requests) else 'collecting',requested_stockdays=len(requests),processed_stockdays=len(rows),active_stockdays=len(active),readable_stockdays=good,coverage=good/len(active) if active else 0,confirmed_coverage=good/len(requests) if requests else 0,by_day=by_day,nontrading_stockdays=len(rows)-len(active),intervals=dict(Counter(str(r.get('interval_minutes')) for r in active if r['readable'])),failed=[dict(symbol=r['symbol'],day=r['day'],reason=r['reason']) for r in active if not r['readable']])


class ExamMinutes:
    def __init__(self,b,cutoff,root=OUT):self.b=b;self.cutoff=cutoff;self.root=Path(root);self.audit=[];self.inventory=[]
    def read(self,symbol,t):
        day=self.b['days'][t];meta=self.root/'bars'/day/(symbol+'.json')
        if not meta.exists():materialize(self.b,[dict(symbol=symbol,day=day,role='runtime_holding')],self.root,write_summary=False)
        r=json.loads(meta.read_text('utf8'));self.audit.append(r)
        f=pd.read_parquet(r['path']) if r['readable'] else pd.DataFrame()
        if f.empty:return f,dict(buy=f.copy(),sell=f.copy())
        scores=f.loc[f.can_match].copy();return f,dict(buy=scores.copy(),sell=scores.copy())


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--five-days',action='store_true');a=p.parse_args()
    b=named_bundle();requests=pools(b)
    if a.five_days:requests=[r for r in requests if r['day']<='2026-01-09']
    OUT.mkdir(parents=True,exist_ok=True);atomic_json(OUT/('five-day-requests.json' if a.five_days else 'requests.json'),requests)
    print(json.dumps(materialize(b,requests),ensure_ascii=False),flush=True)
