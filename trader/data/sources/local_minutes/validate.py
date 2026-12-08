"""Bounded local comparisons; no network, model, strategy or source writes."""
from __future__ import annotations

from datetime import datetime
import gzip
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .adapter import read_window, symbol_id, _catalog
from .catalog import HERE, CATALOG, TZ

WORK = HERE.parents[3]
PROVIDER = Path(json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'))['provider'])


def local_daily(symbol, day):
    calendar = (PROVIDER/'calendars/day.txt').read_text('utf8').splitlines()
    values = {}
    for field in ('open', 'high', 'low', 'close', 'volume', 'amount', 'factor'):
        raw = np.fromfile(PROVIDER/'features'/symbol.lower()/(field+'.day.bin'), dtype='<f4')
        index = calendar.index(day)-int(raw[0])+1
        values[field] = float(raw[index]) if 1 <= index < len(raw) else float('nan')
    factor = values['factor']
    return {**{k:values[k]/factor for k in ('open', 'high', 'low', 'close')},
            'volume_shares': values['volume']*factor*100,
            'amount_yuan': values['amount']*1000, 'factor': factor}


def compare_existing_5m(frame, symbol, day):
    path = WORK/'private/research/j-skill-export-20261105/raw-baostock-5m'/(symbol+'.json.gz')
    with gzip.open(path, 'rt', encoding='utf8') as file:
        raw = json.load(file)
    if raw['error']:
        raise ValueError('Existing five-minute reference has a recorded source error')
    reference = pd.DataFrame(raw['rows'], columns=raw['fields'])
    reference = reference.loc[reference.date.eq(day)].copy()
    reference['timestamp'] = pd.to_datetime(reference.time.str[:14], format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
    for key in ('open', 'high', 'low', 'close', 'volume', 'amount'):
        reference[key] = pd.to_numeric(reference[key])
    aggregate = frame.set_index('timestamp').resample('5min', closed='right', label='right').agg(
        open=('open','first'), high=('high','max'), low=('low','min'), close=('close','last'),
        volume=('volume_native','sum'), amount=('amount_native','sum'), bars=('code','count'))
    aggregate = aggregate.loc[aggregate.bars>0]
    matched = aggregate.reset_index().merge(reference, on='timestamp', suffixes=('_gm','_bs'))
    differences = {key:dict(count=int(((matched[key+'_gm']-matched[key+'_bs']).abs()>1e-8).sum()),
                           max_delta=float((matched[key+'_gm']-matched[key+'_bs']).abs().max()))
                   for key in ('open','high','low','close')}
    return dict(symbol=symbol, day=day, pair='GM 1m aggregated to existing BaoStock 5m',
                minute_rows=len(frame), aggregated_bars=len(aggregate), reference_bars=len(reference),
                matched_labels=len(matched), every_group_has_5_minutes=bool(aggregate.bars.eq(5).all()),
                aggregation='right-closed, right-labelled five-minute intervals; only nonempty intervals',
                field_differences=differences,
                max_volume_delta=float((matched.volume_gm-matched.volume_bs).abs().max()),
                max_amount_delta=float((matched.amount_gm-matched.amount_bs).abs().max()),
                reference_source=str(path))


def run():
    output = HERE/'samples'
    output.mkdir(exist_ok=True)
    cases = [
        ('SH600000', '2026-03-31', '2026-04-01', 'jq'),
        ('SZ300750', '2026-03-31', '2026-04-01', 'jq'),
        ('SH688256', '2025-11-04', '2025-11-04', 'jq'),
        ('SZ300750', '2020-08-21', '2020-08-24', 'jq'),
        ('SH600000', '2016-03-31', '2016-03-31', 'jq'),
        ('SH600000', '2026-04-16', '2026-04-16', 'jq'),
        ('SH588200', '2026-07-20', '2026-07-21', 'gm'),
        ('SH600000', '2026-08-11', '2026-08-11', 'gm'),
        ('SH600176', '2026-08-03', '2026-08-03', 'gm'),
        ('SH600000', '2026-08-11', '2026-08-11', 'cross_2026'),
        ('SH600176', '2026-08-03', '2026-08-03', 'cross_2026'),
        ('SH600000', '2026-09-04', '2026-09-04', 'cross_2026'),
        ('SH600000', '2026-04-24', '2026-04-24', 'csv_native'),
        ('SZ300750', '2026-04-24', '2026-04-24', 'csv_native'),
    ]
    daily = pd.read_parquet(WORK/'tournament/midline19/bars.parquet')
    results, comparisons, frames = [], [], {}
    for symbol, start, end, family in cases:
        key = f'{family}-{symbol}-{start}-{end}'
        packet = read_window(symbol, start, end, family)
        frame = packet['frame']
        frames[key] = frame
        result = {k:v for k,v in packet.items() if k not in ('frame', 'duplicates', 'conflicts')}
        result.update(start=start, end=end, rows=len(frame))
        target = output/(key+'.csv')
        frame.to_csv(target, index=False, encoding='utf-8-sig')
        result.update(sample_file=str(target), sample_sha256=sha256(target.read_bytes()).hexdigest())
        if not packet['conflicts'].empty:
            packet['conflicts'].to_csv(output/(key+'-conflicts.csv'), index=False, encoding='utf-8-sig')
        for day, group in frame.groupby(frame.timestamp.dt.date):
            day = str(day)
            actual = dict(open=float(group.open.iloc[0]), high=float(group.high.max()),
                          low=float(group.low.min()), close=float(group.close.iloc[-1]))
            if symbol == 'SH588200':
                row = daily.loc[daily.symbol.eq(symbol) & daily.day.eq(day)].iloc[0]
                reference = {**{k:float(row[k]) for k in actual},
                             'volume_shares':float(row.volume), 'amount_yuan':float(row.amount)}
                ref_source = 'existing Eastmoney raw daily; midline19/bars.parquet'
            else:
                reference = local_daily(symbol, day)
                ref_source = 'existing Qlib: OHLC/factor, volume*factor*100, amount*1000'
            volume = float(group.volume_native.sum())
            amount = float(group.amount_native.sum())
            record = dict(case=key, symbol=symbol, day=day, family=family, bars=len(group),
                first_label=group.timestamp.min().isoformat(), last_label=group.timestamp.max().isoformat(),
                observed_ohlc=actual, reference_ohlc={k:reference[k] for k in actual},
                max_price_delta=max(abs(actual[k]-reference[k]) for k in actual),
                volume_native=volume, reference_volume_shares=reference['volume_shares'],
                shares_per_native_unit_in_sample=reference['volume_shares']/volume if volume else None,
                volume_delta_assuming_scale1=volume-reference['volume_shares'],
                volume_delta_assuming_scale100=volume*100-reference['volume_shares'],
                amount_native=amount, reference_amount_yuan=reference['amount_yuan'],
                amount_relative_delta=amount/reference['amount_yuan']-1 if reference['amount_yuan'] else None,
                reference_source=ref_source,
                zero_volume_bars=int((group.volume_native==0).sum()))
            comparisons.append(record)
        results.append(result)
        print(key, packet['status'], 'rows', len(frame), 'conflict_rows', packet.get('conflict_rows'), flush=True)

    minute_checks = []
    for symbol, day in [('SH600176', '2026-08-03'), ('SH600000', '2026-08-11')]:
        gm = frames[f'gm-{symbol}-{day}-{day}']
        cross = frames[f'cross_2026-{symbol}-{day}-{day}']
        matched = gm.merge(cross, on='timestamp', suffixes=('_gm', '_cross'))
        minute_checks.append(dict(symbol=symbol, day=day, pair='GM vs second local 2026 source',
            gm_rows=len(gm), other_rows=len(cross), matched_labels=len(matched),
            max_same_label_price_delta=max(float((matched[k+'_gm']-matched[k+'_cross']).abs().max())
                                           for k in ('open', 'high', 'low', 'close')),
            max_same_label_close_delta=float((matched.close_gm-matched.close_cross).abs().max()),
            gm_volume_total=float(gm.volume_native.sum()), cross_volume_total_times100=float(cross.volume_native.sum()*100),
            gm_amount_total=float(gm.amount_native.sum()), cross_amount_total=float(cross.amount_native.sum())))
        hf_path = WORK/'private/research/j-skill-export-20261105/raw-hf-1m'/(symbol+'.json.gz')
        if hf_path.exists():
            with gzip.open(hf_path, 'rt', encoding='utf8') as f:
                hf = pd.DataFrame(json.load(f)['rows'])
            hf['timestamp'] = pd.to_datetime(hf.timestamp)
            hf = hf.loc[hf.timestamp.dt.date.astype(str).eq(day)]
            matched = gm.merge(hf, on='timestamp', suffixes=('_gm', '_hf'))
            minute_checks.append(dict(symbol=symbol, day=day, pair='GM vs existing J HF archive',
                gm_rows=len(gm), other_rows=len(hf), matched_labels=len(matched),
                max_same_label_price_delta=max(float((matched[k+'_gm']-matched[k+'_hf']).abs().max())
                                               for k in ('open', 'high', 'low', 'close')),
                gm_volume_total=float(gm.volume_native.sum()), hf_volume_total=float(hf.volume.sum()),
                hf_source=str(hf_path)))
    minute_checks.append(compare_existing_5m(frames['gm-SH600176-2026-08-03-2026-08-03'],
                                            'SH600176', '2026-08-03'))

    # Actual receipt cutoff and exact intraday window; these reads use local files only.
    old = read_window('SH600000', '2026-03-31', '2026-03-31', as_of='2026-11-06T21:34:46.402761+08:00')
    assert old['status'] == 'not_available_at_cutoff' and old['frame'].empty
    narrow = read_window('600000.XSHG', '2026-03-31T09:31:00+08:00', '2026-03-31T09:35:00+08:00')
    assert len(narrow['frame']) == 5
    assert symbol_id('SZ300750') == 'SZ300750'
    try:
        read_window('600000', '2026-03-31', '2026-03-31')
    except ValueError:
        pass
    else:
        raise AssertionError('Ambiguous bare code accepted')
    result = dict(generated_at=datetime.now(TZ).isoformat(), source_catalog=str(CATALOG),
                  sampled_windows=results, daily_comparisons=comparisons, minute_comparisons=minute_checks,
                  functional_checks='receipt cutoff, inclusive intraday window, explicit security identity passed',
                  research_only=True, historical_exam_rerun=False, seller_code_executed=False,
                  production_data_modified=False)
    (HERE/'comparison.json').write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
    return dict(windows=len(results), sampled_rows=sum(r['rows'] for r in results),
                daily_comparisons=len(comparisons), minute_comparisons=minute_checks)


if __name__ == '__main__':
    print(json.dumps(run(), ensure_ascii=False))
