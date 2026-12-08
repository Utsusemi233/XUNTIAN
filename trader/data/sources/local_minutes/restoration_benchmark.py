"""Real-factor, bounded 2020 candidate-window reconstruction and comparison."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
import zipfile

import numpy as np
import pandas as pd

from .adapter import read_window,_catalog
from .catalog import HERE,CATALOG,TZ
from .validate import PROVIDER

OUT=HERE/'restoration-20x20-2020'
SDK='E:/XUNTIAN/workspace/private/notebook_working/D_证券比赛/J神认知链研究库/05_新版JSkill研究/2026-09-12_历史全市场研究版/data/sdk-deps'
START,END,SELECTION_DAY='2020-08-03','2020-08-28','2020-07-31'


def plan():
    OUT.mkdir(exist_ok=True)
    path=OUT/'plan.json'
    if path.exists():return json.loads(path.read_text('utf8'))
    calendar=(PROVIDER/'calendars/day.txt').read_text('utf8').splitlines()
    index=calendar.index(SELECTION_DAY)
    candidates=[]
    for directory in (PROVIDER/'features').iterdir():
        symbol=directory.name.upper()
        if not directory.is_dir() or not symbol.startswith(('SH600','SH601','SH603','SH688','SZ000','SZ001','SZ002','SZ003','SZ300')):continue
        file=directory/'amount.day.bin'
        if not file.exists():continue
        with file.open('rb') as f:
            first=int(np.frombuffer(f.read(4),dtype='<f4')[0]);offset=index-first
            if offset<0:continue
            f.seek((offset+1)*4);body=f.read(4)
        if len(body)!=4:continue
        amount=float(np.frombuffer(body,dtype='<f4')[0])*1000
        if np.isfinite(amount) and amount>0:candidates.append((amount,symbol))
    candidates.sort(reverse=True)
    result=dict(start=START,end=END,selection_day=SELECTION_DAY,
        pool='preceding-session amount top20, a subset of the authorized amount top100; no future returns used',
        days=[d for d in calendar if START<=d<=END],
        selected=[dict(symbol=s,preceding_amount_yuan=a) for a,s in candidates[:20]],
        created_at=datetime.now(TZ).isoformat(),provider=str(PROVIDER))
    assert len(result['days'])==20
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    return result


def fetch_references(continue_missing=False,cohort_path=None):
    p=json.loads(Path(cohort_path).read_text('utf8')) if cohort_path else plan()
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(25)
    login=bs.login()
    if login.error_code!='0':raise RuntimeError(login.error_msg)
    consecutive_failed_symbols=0
    try:
        for item in p['selected']:
            symbol=item['symbol'];code=symbol[:2].lower()+'.'+symbol[2:]
            failed_symbol=False
            for kind in ('factors','bars5'):
                target=OUT/(symbol+'-'+kind+'.json')
                if target.exists():
                    old=json.loads(target.read_text('utf8'))
                    if old.get('error_code')!='0':
                        if not continue_missing:raise RuntimeError('Prior failed receipt: '+str(target))
                        failed_symbol=True
                    continue
                rec=dict(symbol=symbol,kind=kind,requested_at=datetime.now(TZ).isoformat())
                if kind=='factors':
                    rec.update(start='1990-01-01',end='2026-04-03')
                    query=bs.query_adjust_factor(code,start_date=rec['start'],end_date=rec['end'])
                else:
                    rec.update(start=START,end=END,frequency='5',adjustflag='3')
                    query=bs.query_history_k_data_plus(code,'date,time,code,open,high,low,close,volume,amount,adjustflag',
                        start_date=START,end_date=END,frequency='5',adjustflag='3')
                rows=[]
                while query.error_code=='0' and query.next():rows.append(query.get_row_data())
                rec.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg,received_at=datetime.now(TZ).isoformat())
                target.write_text(json.dumps(rec,ensure_ascii=False,indent=2),encoding='utf8')
                print(symbol,kind,len(rows),'error',query.error_code,flush=True)
                if query.error_code!='0':
                    if not continue_missing:raise RuntimeError(query.error_msg)
                    failed_symbol=True
                    break
            consecutive_failed_symbols=consecutive_failed_symbols+1 if failed_symbol else 0
            if consecutive_failed_symbols>=3:
                raise RuntimeError('Three consecutive securities failed; unrequested references remain explicit')
    finally:bs.logout()


def compare(result_name='result.json',cohort_path=None):
    p=json.loads(Path(cohort_path).read_text('utf8')) if cohort_path else plan()
    catalog=_catalog(str(CATALOG));records=[]
    target=OUT/result_name
    if target.exists():raise FileExistsError(target)
    for item in p['selected']:
        symbol=item['symbol'];saved=OUT/(symbol+'-comparison.json')
        if saved.exists():
            records.extend(json.loads(saved.read_text('utf8')));continue
        paths=[OUT/(symbol+'-'+kind+'.json') for kind in ('factors','bars5')]
        reference_status=[]
        for path in paths:
            if not path.exists():reference_status.append('not_requested')
            else:
                receipt=json.loads(path.read_text('utf8'))
                reference_status.append('available' if receipt.get('error_code')=='0' and receipt.get('rows') else 'source_failed_or_empty')
        if reference_status!=['available','available']:
            records.extend(dict(symbol=symbol,day=day,status='missing_reference',reference_status=reference_status) for day in p['days'])
            continue
        native_path=OUT/(symbol+'-native.csv')
        packet_path=OUT/(symbol+'-native-metadata.json')
        if native_path.exists() and packet_path.exists():
            packet=json.loads(packet_path.read_text('utf8'))
            if sha256(native_path.read_bytes()).hexdigest()!=packet['native_sha256']:raise ValueError('Native snapshot changed')
            frame=pd.read_csv(native_path)
        else:
            packet=read_window(symbol,START,END,family='jq')
            frame=packet.pop('frame');packet.pop('duplicates');packet.pop('conflicts')
            frame.to_csv(native_path,index=False,encoding='utf-8-sig')
            packet['native_sha256']=sha256(native_path.read_bytes()).hexdigest()
            packet_path.write_text(json.dumps(packet,ensure_ascii=False,indent=2),encoding='utf8')
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        # Actual saved_at is retained as a naive seller clock, never called a
        # historical publication/receipt clock. The date anchors an explicit
        # factor hypothesis, which is then checked against the raw reference.
        clocks=[]
        source_names=set(frame.source_file)
        for source in source_names:
            if '!' not in source:continue
            archive,member=source.split('!',1)
            meta=next((m for m in catalog['backfill_members'] if m['archive']==archive and m['member']==member),None)
            if meta:
                with zipfile.ZipFile(archive) as z:body=z.read(meta['metadata_member'])
                clock=json.loads(body)['saved_at']
                clocks.append(dict(source=source,saved_at_naive=clock,metadata_member=meta['metadata_member'],metadata_sha256=sha256(body).hexdigest()))
        factors=json.loads((OUT/(symbol+'-factors.json')).read_text('utf8'))
        factors=pd.DataFrame(factors['rows'],columns=factors['fields'])
        factors['backAdjustFactor']=pd.to_numeric(factors.backAdjustFactor)
        raw=json.loads((OUT/(symbol+'-bars5.json')).read_text('utf8'))
        reference=pd.DataFrame(raw['rows'],columns=raw['fields'])
        reference['timestamp']=pd.to_datetime(reference.time.str[:14],format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
        for k in ('open','high','low','close','volume','amount'):reference[k]=pd.to_numeric(reference[k])
        window_records=[];converted=[]
        for day,group in frame.groupby(frame.timestamp.dt.date):
            day=str(day);g=group.copy()
            if not clocks:
                window_records.append(dict(symbol=symbol,day=day,status='missing_export_anchor_clock'));continue
            anchors={c['saved_at_naive'][:10] for c in clocks if c['source'] in set(g.source_file)}
            available=factors.loc[factors.dividOperateDate.le(day)]
            if available.empty or not anchors:
                window_records.append(dict(symbol=symbol,day=day,status='missing_factor_or_anchor'));continue
            fd=float(available.iloc[-1].backAdjustFactor)
            refs={float(factors.loc[factors.dividOperateDate.le(a)].iloc[-1].backAdjustFactor) for a in anchors}
            if len(refs)!=1:
                window_records.append(dict(symbol=symbol,day=day,status='multiple_anchor_factors'));continue
            fr=refs.pop();scale=fd/fr
            # Published factors have six decimals. Add factor quantization and
            # native two-decimal price rounding to the uncertainty interval.
            sl=(fd-.0000005)/(fr+.0000005);su=(fd+.0000005)/(fr-.0000005)
            for k in ('open','high','low','close'):
                g[k+'_raw_estimate']=g[k]/scale
                g[k+'_raw_lower']=(g[k]-.005000001)/su
                g[k+'_raw_upper']=(g[k]+.005000001)/sl
            g['volume_shares_estimate']=g.volume_native*scale
            g['volume_shares_lower']=g.volume_native*sl
            g['volume_shares_upper']=g.volume_native*su
            g['factor_ratio']=scale
            # Conservative crossing inputs, distinct from reconstructed OHLC.
            g['minute_low_for_buy']=g.low_raw_upper
            g['minute_high_for_sell']=g.high_raw_lower
            g['execution_qualified']=False
            converted.append(g)
            rules={k+'_'+bound:(k+'_raw_'+bound,op) for k,op in [('open','first'),('high','max'),('low','min'),('close','last')] for bound in ('lower','upper')}
            rules.update(volume_lower=('volume_shares_lower','sum'),volume_upper=('volume_shares_upper','sum'),amount=('amount_native','sum'),bars=('code','count'))
            aggregate=g.set_index('timestamp').resample('5min',closed='right',label='right').agg(**rules)
            aggregate=aggregate.loc[aggregate.bars>0]
            ref=reference.loc[reference.date.eq(day)]
            joined=aggregate.reset_index().merge(ref,on='timestamp')
            price_covered={k:joined[k].ge(joined[k+'_lower']-1e-7)&joined[k].le(joined[k+'_upper']+1e-7) for k in ('open','high','low','close')}
            vc=joined.volume.ge(joined.volume_lower-1)&joined.volume.le(joined.volume_upper+1)
            ac=(joined.amount_x-joined.amount_y).abs().le(1)
            all_covered=pd.DataFrame(price_covered).all(axis=1)&vc&ac&joined.bars.eq(5)
            window_records.append(dict(symbol=symbol,day=day,status='bounded_factor_reconstruction_research',native_rows=len(g),
                factor_day=fd,reference_factor=fr,reference_dates_naive=sorted(anchors),factor_ratio=scale,
                matched_5m_bars=len(joined),price_bounds_covered={k:int(v.sum()) for k,v in price_covered.items()},
                volume_bounds_covered=int(vc.sum()),amount_within_1_yuan=int(ac.sum()),all_bounds_covered_bars=int(all_covered.sum()),
                original_export_parameters_proven=False,clock_evidence=clocks,
                normalization='BaoStock cumulative backAdjustFactor(day)/backAdjustFactor(seller saved_at date); explicit empirical hypothesis',
                factor_source_file=str(OUT/(symbol+'-factors.json')),raw_reference_file=str(OUT/(symbol+'-bars5.json')),
                zero_volume_rows=int(g.volume_native.eq(0).sum())))
        if converted:pd.concat(converted,ignore_index=True).to_csv(OUT/(symbol+'-bounded-raw.csv'),index=False,encoding='utf-8-sig')
        saved.write_text(json.dumps(window_records,ensure_ascii=False,indent=2),encoding='utf8')
        records.extend(window_records)
        print(symbol,'native rows',len(frame),'days',len(window_records),'compared',flush=True)
    valid=[r for r in records if 'matched_5m_bars' in r]
    summary=dict(stocks=len(p['selected']),sessions=len(p['days']),stock_days=len(records),compared_stock_days=len(valid),
        matched_5m_bars=sum(r['matched_5m_bars'] for r in valid),
        price_bounds_covered={k:sum(r['price_bounds_covered'][k] for r in valid) for k in ('open','high','low','close')},
        volume_bounds_covered=sum(r['volume_bounds_covered'] for r in valid),amount_within_1_yuan=sum(r['amount_within_1_yuan'] for r in valid),
        all_bounds_covered_bars=sum(r['all_bounds_covered_bars'] for r in valid),
        zero_volume_rows=sum(r['zero_volume_rows'] for r in valid),
        original_export_parameters_proven=False,execution_qualification_granted=False,
        reference_clock='Seller naive saved_at date is explicitly recorded; its relationship to the actual JQ adjustment reference remains empirically tested, not supplied metadata.',
        finished_at=datetime.now(TZ).isoformat())
    target.write_text(json.dumps(dict(summary=summary,records=records),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False),flush=True)


if __name__=='__main__':
    fetch_references();compare()
