"""Extend the existing real-factor rounding bounds to actual training windows."""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
import zipfile

import pandas as pd

from .adapter import _window, symbol_id
from .catalog import HERE, CATALOG, TZ
from .training_coverage import OUT, MANIFEST, PLANS, _dump

MAPPED = OUT / 'jq-restoration.json'


def fetch_factors():
    """Request only actual candidates with an archived seller-clock segment."""
    from .restoration_benchmark import SDK
    catalog = json.loads(CATALOG.read_text('utf8'))
    plans = pd.read_csv(PLANS)
    wanted = set()
    for r in plans.itertuples():
        code = r.symbol[2:] + '.' + {'SH':'XSHG','SZ':'XSHE','BJ':'XBSE'}[r.symbol[:2]]
        if any(code in e['codes'] and e['declared_start'][:10] <= r.entry_day <= e['declared_end'][:10]
               for e in catalog['backfill_members']):
            wanted.add(r.symbol)
    target = OUT / 'factors'
    target.mkdir(exist_ok=True)
    old = HERE / 'restoration-20x20-2020'
    missing = [s for s in sorted(wanted) if not (old/(s+'-factors.json')).exists() and not (target/(s+'.json')).exists()]
    print(json.dumps(dict(actual_candidate_symbols=len(wanted),new_factor_requests=len(missing))),flush=True)
    if not missing:
        return
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(25)
    login = bs.login()
    if login.error_code != '0':
        raise RuntimeError(login.error_msg)
    try:
        for symbol in missing:
            record = dict(symbol=symbol,kind='factors',start='1990-01-01',end='2026-04-03',
                          requested_at=datetime.now(TZ).isoformat())
            query = bs.query_adjust_factor(symbol[:2].lower()+'.'+symbol[2:],
                start_date=record['start'],end_date=record['end'])
            rows = []
            while query.error_code == '0' and query.next():
                rows.append(query.get_row_data())
            record.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg,
                          received_at=datetime.now(TZ).isoformat())
            _dump(target/(symbol+'.json'),record)
            print(symbol,len(rows),query.error_code,flush=True)
            if query.error_code != '0':
                raise RuntimeError('Saved actual failure; inspect this receipt before another request')
    finally:
        bs.logout()


def fetch_missing_raw():
    """Fill only requested days whose extracted annual stock file is absent."""
    from .restoration_benchmark import SDK
    from .baostock_view import read_baostock_window
    from .scoring_view import _references
    manifest=json.loads(MANIFEST.read_text('utf8'))
    missing=[w for w in manifest['windows'] if not w['annual'].get('window_file')]
    needed=[];records=[]
    for w in missing:
        available=[]
        for path in _references(w['symbol'],None):
            packet=read_baostock_window(w['symbol'],w['day'],w['day'],reference_path=path)
            if len(packet['frame']):available.append(str(path))
        if available:
            records.append(dict(symbol=w['symbol'],day=w['day'],eligible_signal_close_plan=w['eligible_signal_close_plan'],status='existing_raw_reference',sources=available))
        else:needed.append(w)
    target=OUT/'baostock';target.mkdir(exist_ok=True)
    groups=list(pd.DataFrame(needed).groupby(['symbol',pd.DataFrame(needed).day.str[:4]])) if needed else []
    groups.sort(key=lambda x:(not x[1].eligible_signal_close_plan.any(),x[1].day.min()))
    requests=[]
    for (symbol,year),group in groups:
        prior=target/f'{symbol}-{year}.json'
        if prior.exists() and json.loads(prior.read_text('utf8'))['error_code']!='0':
            # Preserve the failed range. Request only its actual candidate days,
            # through a fresh serial session, rather than retrying the range.
            requests.extend(((symbol,day),part) for day,part in group.groupby('day'))
        else:requests.append(((symbol,year),group))
    groups=requests
    print(json.dumps(dict(missing_annual_stock_days=len(missing),already_referenced=len(records),requested_groups=len(groups))),flush=True)
    if not groups:
        _dump(OUT/'raw-gap-references.json',dict(formed_at=datetime.now(TZ).isoformat(),records=records,status='completed',
            requested_stock_days=len(missing),readable_stock_days=len(records)))
        return
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(25)
    login=bs.login()
    if login.error_code!='0':raise RuntimeError(login.error_msg)
    try:
        for (symbol,year),group in groups:
            path=target/f'{symbol}-{year}.json'
            if path.exists():
                raw=json.loads(path.read_text('utf8'))
            else:
                raw=dict(symbol=symbol,kind='bars5',start=group.day.min(),end=group.day.max(),
                    frequency='5',adjustflag='3',requested_at=datetime.now(TZ).isoformat(),
                    requested_stock_days=sorted(group.day.tolist()),
                    request_scope='only actual training requests missing the annual stock CSV; original bounded-range response retained')
                query=bs.query_history_k_data_plus(symbol[:2].lower()+'.'+symbol[2:],
                    'date,time,code,open,high,low,close,volume,amount,adjustflag',
                    start_date=raw['start'],end_date=raw['end'],frequency='5',adjustflag='3')
                rows=[]
                while query.error_code=='0' and query.next():rows.append(query.get_row_data())
                raw.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg,
                           received_at=datetime.now(TZ).isoformat())
                _dump(path,raw)
            for w in group.to_dict('records'):
                packet=read_baostock_window(symbol,w['day'],w['day'],reference_path=path)
                records.append(dict(symbol=symbol,day=w['day'],eligible_signal_close_plan=w['eligible_signal_close_plan'],
                    status=packet['status'],rows=len(packet['frame']),sources=packet['sources'],
                    source_error=packet.get('source_error'),received_at=packet.get('upstream_received_at')))
            print(symbol,year,len(raw['rows']),raw['error_code'],flush=True)
            _dump(OUT/'raw-gap-references.json',dict(formed_at=datetime.now(TZ).isoformat(),records=records,status='collecting'))
            if raw['error_code']!='0':raise RuntimeError('Saved source failure; inspect before another request')
    finally:bs.logout()
    _dump(OUT/'raw-gap-references.json',dict(formed_at=datetime.now(TZ).isoformat(),records=records,status='completed',
        requested_stock_days=len(missing),readable_stock_days=sum(r['status'] in ('source_native_5m','existing_raw_reference') for r in records)))


def build(continue_missing=False):
    if MAPPED.exists() and not continue_missing:
        raise FileExistsError('Reuse the existing mapping before running another')
    previous=json.loads(MAPPED.read_text('utf8')) if MAPPED.exists() else None
    previous_sha256=sha256(MAPPED.read_bytes()).hexdigest() if previous else None
    existing={(w['symbol'],w['day']):w for w in previous['windows']} if previous else {}
    manifest = json.loads(MANIFEST.read_text('utf8'))
    catalog = json.loads(CATALOG.read_text('utf8'))
    by_source = {e['archive']+'!'+e['member']: e for e in catalog['backfill_members']}
    clocks, factors, windows = {}, {}, []
    for request in manifest['windows']:
        symbol, day = request['symbol'], request['day']
        prior=existing.get((symbol,day))
        if prior is not None and not any(s['status']=='missing_real_factor' for s in prior['segments']):
            windows.append(prior);continue
        result = dict(symbol=symbol,day=day,eligible_signal_close_plan=request['eligible_signal_close_plan'],
                      status='missing_export_anchor_clock',rows=0,segments=[])
        jm = request['jq']
        if not jm.get('window_file'):
            result['status'] = 'missing_native_jq_window';windows.append(result);continue
        frame = pd.read_parquet(OUT/jm['window_file'])
        reconstructed = []
        for source, group in frame.groupby('source_file'):
            segment = dict(source_file=source,native_rows=len(group),status='missing_export_anchor_clock')
            entry = by_source.get(source)
            if entry is None:
                result['segments'].append(segment);continue
            if source not in clocks:
                with zipfile.ZipFile(entry['archive']) as archive:
                    body = archive.read(entry['metadata_member'])
                clock = json.loads(body).get('saved_at')
                clocks[source] = dict(saved_at_naive=clock,metadata_member=entry['metadata_member'],
                    metadata_sha256=sha256(body).hexdigest(),observed_at=datetime.now(TZ).isoformat())
            evidence = clocks[source]
            segment['clock_evidence'] = evidence
            anchor = (evidence['saved_at_naive'] or '')[:10]
            if not anchor:
                result['segments'].append(segment);continue
            if symbol not in factors:
                options = [HERE/'restoration-20x20-2020'/(symbol+'-factors.json'),OUT/'factors'/(symbol+'.json')]
                path = next((p for p in options if p.exists()),None)
                if path is not None:
                    raw = json.loads(path.read_text('utf8'))
                    table = pd.DataFrame(raw['rows'],columns=raw['fields'])
                    if raw.get('error_code') == '0' and len(table):
                        table['backAdjustFactor'] = pd.to_numeric(table.backAdjustFactor)
                        factors[symbol] = (path,raw,table)
            if symbol not in factors:
                segment['status']='missing_real_factor';result['segments'].append(segment);continue
            path, raw, table = factors[symbol]
            segment.update(factor_source=str(path),factor_sha256=sha256(path.read_bytes()).hexdigest(),
                           factor_received_at=raw['received_at'])
            fd_rows = table.loc[table.dividOperateDate.le(day)]
            fr_rows = table.loc[table.dividOperateDate.le(anchor)]
            if fd_rows.empty or fr_rows.empty or anchor > raw['end']:
                segment['status']='factor_does_not_cover_day_or_anchor';result['segments'].append(segment);continue
            fd,fr = float(fd_rows.iloc[-1].backAdjustFactor),float(fr_rows.iloc[-1].backAdjustFactor)
            if min(fd,fr) <= .0000005:
                segment['status']='invalid_real_factor';result['segments'].append(segment);continue
            scale = fd/fr
            sl,su = (fd-.0000005)/(fr+.0000005),(fd+.0000005)/(fr-.0000005)
            g = group.copy()
            for key in ('open','high','low','close'):
                g[key+'_raw_estimate']=g[key]/scale
                g[key+'_raw_lower']=(g[key]-.005000001)/su
                g[key+'_raw_upper']=(g[key]+.005000001)/sl
            g['volume_shares_lower']=g.volume_native*sl
            g['volume_shares_upper']=g.volume_native*su
            g['factor_ratio']=scale
            g['amount_yuan']=g.amount_native
            g['observed_at']=datetime.now(TZ).isoformat()
            g['execution_qualified']=False
            reconstructed.append(g)
            segment.update(status='conditional_real_factor_rounding_bounds',factor_day=fd,reference_factor=fr,
                factor_ratio=scale,anchor_date_naive=anchor,original_export_parameters_proven=False,
                normalization='same existing hypothesis: BaoStock backAdjustFactor(day)/backAdjustFactor(seller saved_at date)')
            result['segments'].append(segment)
        if reconstructed:
            bounded = pd.concat(reconstructed,ignore_index=True).sort_values('timestamp')
            result.update(status='conditional_real_factor_rounding_bounds',rows=len(bounded))
            annual = request['annual']
            if annual.get('window_file'):
                reference = pd.read_parquet(OUT/annual['window_file'])
                reference = reference.loc[reference.input_valid]
                joined = bounded.merge(reference,on='timestamp',suffixes=('_jq','_csv'))
                result['raw_corroborating_source'] = annual['window_file']
                result['common_regular_1m_rows'] = len(joined)
                result['price_bounds_cover_csv_rows'] = {k:int((joined[k+'_csv'].ge(joined[k+'_raw_lower']-1e-7)&joined[k+'_csv'].le(joined[k+'_raw_upper']+1e-7)).sum()) for k in ('open','high','low','close')}
                result['source_disagreements_retained'] = True
            else:
                result['raw_corroborating_source'] = None
            name = f'windows/{symbol}-{day}-jq-bounded.parquet'
            bounded.to_parquet(OUT/name,index=False)
            result.update(window_file=name,window_sha256=sha256((OUT/name).read_bytes()).hexdigest(),
                          observed_at=datetime.now(TZ).isoformat())
        windows.append(result)
    summary = dict(requested_stock_days=len(windows),
        bounded_stock_days=sum(bool(w.get('window_file')) for w in windows),
        bounded_native_1m_rows=sum(w['rows'] for w in windows),
        bounded_with_raw_corroboration_stock_days=sum(bool(w.get('window_file')) and bool(w.get('raw_corroborating_source')) for w in windows),
        eligible_bounded_with_raw_corroboration_stock_days=sum(w['eligible_signal_close_plan'] and bool(w.get('window_file')) and bool(w.get('raw_corroborating_source')) for w in windows),
        statuses=dict(Counter(w['status'] for w in windows)),
        segment_statuses=dict(Counter(s['status'] for w in windows for s in w['segments'])),
        by_year={year:sum(w['day'].startswith(year) and bool(w.get('window_file')) for w in windows) for year in ('2021','2022','2023')})
    output=dict(formed_at=datetime.now(TZ).isoformat(),coverage_sha256=sha256(MANIFEST.read_bytes()).hexdigest(),
        previous_mapping_sha256=previous_sha256,
        summary=summary,original_export_parameters_proven=False,execution_qualified=False,
        no_future_closing_ratio_used=True,windows=windows)
    _dump(MAPPED,output)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return output


def read_training_restoration(symbol,start,end,as_of=None):
    symbol=symbol_id(symbol);lo,hi=_window(start,end)
    result=dict(frame=pd.DataFrame(),sources=[],gaps=[])
    if not MAPPED.exists():return result
    manifest=json.loads(MAPPED.read_text('utf8'))
    cutoff=pd.Timestamp(as_of) if as_of is not None else None
    if cutoff is not None and cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    frames=[]
    for entry in manifest['windows']:
        if entry['symbol']!=symbol or not lo.date().isoformat()<=entry['day']<=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat():continue
        if not entry.get('window_file'):
            result['gaps'].append(dict(family='jq_training_bounded',day=entry['day'],reason=entry['status'],segments=entry['segments']));continue
        if cutoff is not None and cutoff<pd.Timestamp(entry['observed_at']):
            result['gaps'].append(dict(family='jq_training_bounded',day=entry['day'],reason='not_available_at_cutoff',observed_at=entry['observed_at']));continue
        path=OUT/entry['window_file']
        if sha256(path.read_bytes()).hexdigest()!=entry['window_sha256']:raise ValueError('Prepared JQ bounds changed')
        frame=pd.read_parquet(path)
        frame=frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)].copy()
        frame=frame.rename(columns={k:'native_'+k for k in ('open','high','low','close')})
        frame['observed_at']=entry['observed_at']
        frames.append(frame)
        result['sources'].append(dict(family='jq_training_bounded',**entry))
    if frames:result['frame']=pd.concat(frames,ignore_index=True).sort_values('timestamp')
    return result


if __name__=='__main__':
    if '--fetch' in sys.argv:fetch_factors()
    elif '--raw-gaps' in sys.argv:fetch_missing_raw()
    else:build(continue_missing='--continue-missing' in sys.argv)
