"""Fill the fixed feedback remainder using existing native sources and BaoStock."""
from __future__ import annotations

from collections import Counter,defaultdict
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
import zlib

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from .adapter import _window,symbol_id
from .catalog import TZ
from .cross_2026_view import ROOT,VALIDATION,PRICES,assess,valid_bars,_json_values
from .training_coverage import _dump

OUT=ROOT/'gap-fill'
PLAN=OUT/'plan.json'
RAW=OUT/'raw-baostock-5m'
COLLECTION=OUT/'collection.json'
FIELDS='date,time,code,open,high,low,close,volume,amount,adjustflag'


def prepare():
    if PLAN.exists():return json.loads(PLAN.read_text('utf8'))
    from .baostock_view import read_baostock_window
    from .scoring_view import _references
    from .daily_history import BUNDLE
    from .execution import REGISTRY
    base=json.loads(VALIDATION.read_text('utf8'))
    entries=[dict(symbol=r['symbol'],day=r['day'],previous_status=r['status'])
             for r in base['windows'] if r['status']!='comparable_raw_window']
    assert len(entries)==1370
    OUT.mkdir(exist_ok=True);RAW.mkdir(exist_ok=True);(OUT/'native-1m').mkdir(exist_ok=True)
    grouped=defaultdict(list)
    for r in entries:grouped[r['symbol']].append(r)
    for symbol,group in sorted(grouped.items()):
        days={r['day'] for r in group};found=defaultdict(list)
        for path in _references(symbol,None):
            packet=read_baostock_window(symbol,min(days),max(days),reference_path=path)
            if len(packet['frame']):
                for day,frame in packet['frame'].groupby(packet['frame'].timestamp.dt.date):
                    if str(day) in days and frame.can_match.any():
                        found[str(day)].append(dict(path=str(path),received_at=packet['upstream_received_at'],
                            rows=len(frame),usable_rows=int(frame.can_match.sum()),identity=packet['sources']))
        for r in group:
            if found[r['day']]:r.update(status='reused_baostock',references=found[r['day']])
    index_path=Path('E:/Xuntian-Compute/data-source-packages/baidu/archive-index.json')
    archive_index=json.loads(index_path.read_text('utf8'))
    archive=next(r for r in archive_index if '1m_price_zip' in r['source'] and r['source'].endswith('2026.zip'))
    directory=Path(archive['destination']);receipt_path=directory/'_extraction_receipt.json'
    receipt=json.loads(receipt_path.read_text('utf8'));members={r['name']:r for r in receipt['members']}
    z=np.load(BUNDLE,allow_pickle=False);dates={str(x):t for t,x in enumerate(z['days'])};symbols={str(x):j for j,x in enumerate(z['symbols'])}
    fields={k:z[k] for k in (*PRICES,'factor','volume','amount')}
    for day in sorted({r['day'] for r in entries if 'status' not in r}):
        path=directory/(day.replace('-','')+'.parquet')
        if not path.exists():continue
        requests=[r for r in entries if r['day']==day and 'status' not in r]
        body=path.read_bytes();identity=members[path.name]
        if len(body)!=identity['bytes'] or f'{zlib.crc32(body)&0xffffffff:08x}'!=identity['crc32']:
            raise ValueError('Extracted local source no longer matches original member: '+str(path))
        codes=[r['symbol'][2:]+'.'+r['symbol'][:2] for r in requests]
        table=pq.read_table(path,filters=[('code','in',codes)]).to_pandas()
        for r in requests:
            symbol=r['symbol'];native=table.loc[table.code.eq(symbol[2:]+'.'+symbol[:2])].copy()
            if native.empty:
                r['local_attempt']=dict(status='local_member_has_no_security',path=str(path));continue
            frame=pd.DataFrame(dict(timestamp=pd.to_datetime(native.trade_time).dt.tz_localize(TZ),
                code=symbol,**{k:native[k] for k in PRICES},volume_native=native.vol,amount_native=native.amount,
                source_file=str(path),source_family='annual_2026_parquet')).sort_values('timestamp').reset_index(drop=True)
            if set(frame.timestamp.dt.date.astype(str))!={day}:raise ValueError('Local source date mismatch')
            t,j=dates.get(day),symbols.get(symbol);reference=None
            if t is not None and j is not None:
                factor=float(fields['factor'][t,j])
                if np.isfinite(factor) and factor>0:
                    reference={k:float(fields[k][t,j])/(factor if k in PRICES else 1) for k in (*PRICES,'volume','amount')}
            assessment=assess(frame,reference)
            if assessment['status']=='comparable_raw_window':
                assessment['price_basis']='native_annual_Parquet_raw_yuan_supported_for_this_requested_day'
            if assessment['status']=='comparable_raw_window':frame=valid_bars(frame,reference,assessment['shares_per_native_unit'])
            target=OUT/'native-1m'/f'{symbol}-{day}.parquet';frame.to_parquet(target,index=False)
            r['local_attempt']=dict(**assessment,source_file=str(path),source_sha256=sha256(body).hexdigest(),
                original_archive=archive['source'],member_identity=identity,extraction_receipt=str(receipt_path),
                observed_at=datetime.now(TZ).isoformat(),window_file=str(target),window_sha256=sha256(target.read_bytes()).hexdigest())
            if assessment['status']=='comparable_raw_window':r['status']='reused_local_1m'
        print('local_remainder',day,len(requests),flush=True)
    frozen=Path(json.loads(REGISTRY.read_text('utf8'))['calendar_file']).read_text('utf8').splitlines()
    calendar=sorted({d[:10] for d in frozen}|{r['day'] for r in entries});position={d:i for i,d in enumerate(calendar)}
    requests=[]
    for symbol,group in sorted(grouped.items()):
        needed=sorted(r['day'] for r in group if 'status' not in r);segments=[]
        for day in needed:
            if segments and position[day]==position[segments[-1][-1]]+1:segments[-1].append(day)
            else:segments.append([day])
        for days in segments:
            path=RAW/f'{symbol}-{days[0]}-{days[-1]}.json'
            requests.append(dict(symbol=symbol,start=days[0],end=days[-1],requested_stock_days=days,path=str(path)))
    for r in entries:
        if 'status' not in r:r['status']='needs_baostock'
    result=_json_values(dict(formed_at=datetime.now(TZ).isoformat(),fixed_remainder_stock_days=1370,
        original_validation=str(VALIDATION),original_validation_sha256=sha256(VALIDATION.read_bytes()).hexdigest(),
        local_archive_index=str(index_path),daily_reference=base['daily_reference'],daily_reference_sha256=base['daily_reference_sha256'],
        summary=dict(Counter(r['status'] for r in entries)),windows=entries,requests=requests,
        request_policy='merge only consecutive required trading dates per security; no completed 7944 keys requested',
        execution_certificate_issued=False))
    _dump(PLAN,result);print(json.dumps(dict(summary=result['summary'],network_groups=len(requests))),flush=True)
    return result


def collect():
    """Use the existing serial SDK/adjustflag=3 contract; retain each receipt once."""
    from .restoration_benchmark import SDK
    plan=prepare();requests=plan['requests'];receipts=[]
    pending=[r for r in requests if not Path(r['path']).exists()]
    if not pending:return dict(status='all_requests_have_receipts',requests=len(requests))
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(25)
    login=bs.login()
    if login.error_code!='0':
        _dump(COLLECTION,dict(status='login_failed',error_code=login.error_code,error_msg=login.error_msg,received_at=datetime.now(TZ).isoformat()))
        raise RuntimeError('Saved login failure; no request or retry issued')
    try:
        for request in requests:
            path=Path(request['path'])
            if path.exists():raw=json.loads(path.read_text('utf8'))
            else:
                raw=dict(**{k:v for k,v in request.items() if k!='path'},kind='bars5',frequency='5',adjustflag='3',
                    source='BaoStock',requested_at=datetime.now(TZ).isoformat(),request_scope=plan.get('request_scope','fixed feedback remainder, consecutive required dates only'))
                rows=[]
                try:
                    query=bs.query_history_k_data_plus(request['symbol'][:2].lower()+'.'+request['symbol'][2:],FIELDS,
                        start_date=request['start'],end_date=request['end'],frequency='5',adjustflag='3')
                    while query.error_code=='0' and query.next():rows.append(query.get_row_data())
                    raw.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg)
                except Exception as error:raw.update(fields=FIELDS.split(','),rows=rows,error_code='exception',error_msg=repr(error))
                raw['received_at']=datetime.now(TZ).isoformat();_dump(path,raw)
            receipts.append(dict(**request,rows=len(raw['rows']),error_code=raw['error_code'],received_at=raw['received_at']))
            _dump(COLLECTION,dict(status='collecting',formed_at=datetime.now(TZ).isoformat(),planned_groups=len(requests),receipts=receipts))
            print(plan.get('progress_label','feedback_remainder'),len(receipts),'/',len(requests),request['symbol'],request['start'],request['end'],len(raw['rows']),raw['error_code'],flush=True)
            if raw['error_code']!='0':raise RuntimeError('Saved failed receipt; stop without retrying unchanged conditions')
    finally:bs.logout()
    result=dict(status='completed',formed_at=datetime.now(TZ).isoformat(),planned_groups=len(requests),receipts=receipts)
    _dump(COLLECTION,result);return result


@lru_cache(maxsize=4)
def _plan(path,modified,size):return json.loads(Path(path).read_text('utf8'))


def read_gap_fill_window(symbol,start,end,as_of=None,plan_path=None):
    symbol=symbol_id(symbol);lo,hi=_window(start,end)
    result=dict(frame=pd.DataFrame(),unconverted=pd.DataFrame(),sources=[],gaps=[])
    plan_file=Path(plan_path) if plan_path is not None else PLAN
    if not plan_file.exists():return result
    stat=plan_file.stat();plan=_plan(str(plan_file),stat.st_mtime_ns,stat.st_size);frames=[];unknown=[]
    cutoff=pd.Timestamp(as_of) if as_of is not None else None
    if cutoff is not None and cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    for r in plan['windows']:
        if r['symbol']!=symbol or not lo.date().isoformat()<=r['day']<=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat():continue
        meta=r.get('local_attempt')
        if not meta or not meta.get('window_file'):continue
        if cutoff is not None and cutoff<pd.Timestamp(meta['observed_at']):
            result['gaps'].append(dict(family=meta.get('source_family','annual_2026_parquet'),day=r['day'],reason='not_available_at_cutoff',observed_at=meta['observed_at']));continue
        path=Path(meta['window_file'])
        if sha256(path.read_bytes()).hexdigest()!=meta['window_sha256']:raise ValueError('Prepared feedback source changed: '+str(path))
        frame=pd.read_parquet(path);frame=frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)].copy()
        result['sources'].append(dict(family=meta.get('source_family','annual_2026_parquet'),symbol=symbol,day=r['day'],**meta))
        if meta['status']=='comparable_raw_window':
            frame['observed_at']=meta['observed_at'];frames.append(frame)
        else:unknown.append(frame)
    if frames:result['frame']=pd.concat(frames,ignore_index=True).sort_values('timestamp')
    if unknown:result['unconverted']=pd.concat(unknown,ignore_index=True).sort_values('timestamp')
    return result


if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='prepare':prepare()
    else:collect()
