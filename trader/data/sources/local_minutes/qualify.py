"""Publish exact-window qualifications from existing bounded comparisons."""
from __future__ import annotations

from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from .catalog import HERE, TZ
from .validate import WORK, PROVIDER
from .benchmark import OUT


def _intervals(frame, symbol, day):
    path=WORK/'private/research/j-skill-export-20261105/raw-baostock-5m'/(symbol+'.json.gz')
    with gzip.open(path,'rt',encoding='utf8') as f:raw=json.load(f)
    ref=pd.DataFrame(raw['rows'],columns=raw['fields'])
    ref=ref.loc[ref.date.eq(day)].copy()
    ref['timestamp']=pd.to_datetime(ref.time.str[:14],format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
    regular=frame.loc[frame.timestamp.dt.strftime('%H:%M').ne('09:30')]
    aggregate=regular.set_index('timestamp').resample('5min',closed='right',label='right').agg(
        open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),
        volume=('volume_native','sum'),amount=('amount_native','sum'),bars=('code','count'))
    aggregate=aggregate.loc[aggregate.bars>0]
    joined=aggregate.reset_index().merge(ref,on='timestamp',suffixes=('_local','_bs'))
    for k in ('open','high','low','close','volume','amount'):
        joined[k+'_bs']=pd.to_numeric(joined[k+'_bs'])
    price_bad=pd.concat([(joined[k+'_local']-joined[k+'_bs']).abs().gt(1e-7) for k in ('open','high','low','close')],axis=1).any(axis=1)
    return joined,price_bad


def publish():
    target=HERE/'qualified-windows.json'
    if target.exists():raise FileExistsError('Keep the published qualification original')
    comparison=json.loads((HERE/'comparison.json').read_text('utf8'))
    windows=[]
    for sample in comparison['sampled_windows']:
        path=Path(sample['sample_file']);body=path.read_bytes()
        if sha256(body).hexdigest()!=sample['sample_sha256']:
            raise ValueError('Prior sample identity changed')
        frame=pd.read_csv(path)
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        daily=[d for d in comparison['daily_comparisons'] if d['case']==path.stem]
        for d in daily:
            if sample['family'] not in ('jq','gm','cross_2026') or d['max_price_delta']>.0001:
                continue
            if sample['conflict_rows'] or sample['errors']:
                continue
            blocked=[]
            evidence=['comparison.json: '+d['case']+' '+d['day']+' raw daily OHLC/volume/amount calibration']
            if sample['symbol']=='SH600176' and d['day']=='2026-08-03':
                joined,bad=_intervals(frame,sample['symbol'],d['day'])
                blocked=[dict(start_exclusive=(t-pd.Timedelta(minutes=5)).isoformat(),end_inclusive=t.isoformat(),reason='BaoStock_5m_high_low_disagreement')
                    for t in joined.loc[bad,'timestamp']]
                evidence.append('Existing GM/cross/HF labels + BaoStock 5m comparison; discrepant intervals excluded')
            windows.append(dict(id=sample['family']+'-'+sample['symbol']+'-'+d['day'],
                symbol=sample['symbol'],family=sample['family'],day=d['day'],
                sample_file=str(path),sample_sha256=sample['sample_sha256'],
                shares_per_native_unit=100 if sample['family']=='cross_2026' else 1,
                volume_precision='integer_lots_rounded' if sample['family']=='cross_2026' else 'source_shares',
                evidence=evidence,blocked_intervals=blocked,qualification_scope='native_raw_sample_only'))

    benchmark=json.loads((OUT/'result.json').read_text('utf8'))
    interval_counts=[]
    # Newly observed post-April data is qualified interval by interval, never
    # by granting an entire vendor/day merely because some prices agree.
    for r in benchmark['records']:
        frame=pd.read_csv(r['sample_file'])
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        joined,bad=_intervals(frame,r['symbol'],r['day'])
        auction=frame.loc[frame.timestamp.dt.strftime('%H:%M').eq('09:30')]
        first=joined.timestamp.eq(pd.Timestamp(r['day']+'T09:35:00',tz=TZ))
        joined.loc[first,'volume_local']+=auction.volume_native.sum()
        joined.loc[first,'amount_local']+=auction.amount_native.sum()
        volume_bad=(joined.volume_local*100-joined.volume_bs).abs().gt(600)
        amount_bad=(joined.amount_local-joined.amount_bs).abs().gt(1e-7)
        bad |= volume_bad | amount_bad | joined.bars.ne(5)
        exact=int((~bad).sum())
        interval_counts.append(dict(symbol=r['symbol'],day=r['day'],exact_ohlc_amount_quantity_intervals=exact,total_intervals=len(joined)))
        if not exact or len(joined)!=48:
            continue
        blocked=[dict(start_exclusive=(t-pd.Timedelta(minutes=5)).isoformat(),end_inclusive=t.isoformat(),reason='reference_price_or_quantity_disagreement')
            for t in joined.loc[bad,'timestamp']]
        windows.append(dict(id='cross_2026-'+r['symbol']+'-'+r['day'],symbol=r['symbol'],family='cross_2026',day=r['day'],
            sample_file=r['sample_file'],sample_sha256=r['sample_sha256'],shares_per_native_unit=100,
            volume_precision='integer_lots_rounded; up to 600-share five-minute calibration tolerance',
            evidence=['20x20 bounded comparison: all four aggregated prices and amount agree in permitted intervals; share difference <=600',
                '09:30 quantity shown separately in first-5m comparison; its row is never executable'],
            blocked_intervals=blocked,qualification_scope='only_reference_agreeing_5m_intervals_containing_native_1m_rows'))
    registry=dict(qualified_at=datetime.now(TZ).isoformat(),
        first_observed_by_adapter_at=comparison['sampled_windows'][0]['first_observed_by_adapter_at'],
        calendar_file=str(PROVIDER/'calendars/day.txt'),windows=windows,
        original_comparison_sha256=sha256((HERE/'comparison.json').read_bytes()).hexdigest(),
        benchmark_result_sha256=sha256((OUT/'result.json').read_bytes()).hexdigest(),
        benchmark_permitted_intervals=interval_counts,
        caveat='Empirical sample/window calibration, not exchange tick certification. Never extrapolate to other days or source members.')
    target.write_text(json.dumps(registry,ensure_ascii=False,indent=2),encoding='utf8')
    return dict(windows=len(windows),legacy_windows=sum(w['qualification_scope']=='native_raw_sample_only' for w in windows),
        benchmark_permitted_intervals=sum(i['exact_ohlc_amount_quantity_intervals'] for i in interval_counts),
        registry=str(target),qualified_at=registry['qualified_at'])


if __name__=='__main__':
    print(json.dumps(publish(),ensure_ascii=False))
