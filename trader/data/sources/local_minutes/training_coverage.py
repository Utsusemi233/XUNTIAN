"""Materialize actual training requests through the scorer's existing reader.

The annual CSV parser belongs to rule29.entry_training_audit. This module
stores its requested windows and provenance, and exposes them to the existing
adverse-price reader. It neither defines events nor issues certificates.
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import sys

import pandas as pd

from .adapter import _window, read_window, symbol_id
from .catalog import HERE, TZ, CATALOG

OUT = HERE / 'training-coverage-2021-2023'
MANIFEST = OUT / 'coverage.json'
WORK = HERE.parents[3]
PLANS = WORK / 'trader/rule29/daily_exam_v2/entry-audit/training-plans.csv'


def _dump(path, value):
    body = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(body, encoding='utf8')
    temp.replace(path)


@lru_cache(maxsize=2)
def _manifest(path, modified, size):
    return json.loads(Path(path).read_text('utf8'))


def read_training_window(symbol, start, end, as_of=None):
    """Return prepared native windows; clocks are actual adapter read times."""
    symbol = symbol_id(symbol)
    lo, hi = _window(start, end)
    result = dict(annual=pd.DataFrame(), jq=pd.DataFrame(), sources=[], gaps=[],
                  cached_jq_days=[], requested_cohort_days=[])
    if not MANIFEST.exists():
        return result
    stat = MANIFEST.stat()
    manifest = _manifest(str(MANIFEST), stat.st_mtime_ns, stat.st_size)
    cutoff = pd.Timestamp(as_of) if as_of is not None else None
    if cutoff is not None and cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    families = {'annual': [], 'jq': []}
    for entry in manifest['windows']:
        if entry['symbol'] != symbol or not lo.date().isoformat() <= entry['day'] <= (hi-pd.Timedelta(nanoseconds=1)).date().isoformat():
            continue
        result['requested_cohort_days'].append(entry['day'])
        for family in families:
            meta = entry[family]
            if cutoff is not None and cutoff < pd.Timestamp(meta['observed_at']):
                result['gaps'].append(dict(family='training_' + family, day=entry['day'],
                    reason='not_available_at_cutoff', observed_at=meta['observed_at']))
                continue
            result['sources'].append(dict(family='training_' + family, day=entry['day'], **meta))
            if family == 'jq' and meta.get('attempted'):
                result['cached_jq_days'].append(entry['day'])
            if not meta.get('window_file'):
                result['gaps'].append(dict(family='training_' + family, day=entry['day'], reason=meta['status']))
                continue
            path = OUT / meta['window_file']
            if sha256(path.read_bytes()).hexdigest() != meta['window_sha256']:
                raise ValueError('Prepared training source changed: ' + str(path))
            frame = pd.read_parquet(path)
            frame = frame.loc[frame.timestamp.ge(lo) & frame.timestamp.lt(hi)].copy()
            if len(frame):
                families[family].append(frame)
    for family, frames in families.items():
        if frames:
            result[family] = pd.concat(frames, ignore_index=True).sort_values('timestamp')
    return result


def build():
    """Freeze every current plan's entry-day data, without calling its trigger."""
    if MANIFEST.exists():
        raise FileExistsError('Reuse the original build/output before starting another materialization')
    import numpy as np
    audit_path = WORK / 'trader/rule29/entry_training_audit.py'
    sys.path.insert(0, str(WORK))
    sys.path.insert(0, str(audit_path.parent))
    from entry_training_audit import LocalResearchMinutes

    started = datetime.now(TZ).isoformat()
    plan_body = PLANS.read_bytes()
    plans = pd.read_csv(PLANS)
    if not plans.entry_day.between('2021-01-01', '2023-12-31').all():
        raise ValueError('The current request includes dates outside training')
    if plans.duplicated(['symbol', 'entry_day']).any():
        raise ValueError('Current plan keys changed; retain their request mapping before deduplication')
    OUT.mkdir(exist_ok=True)
    (OUT / 'windows').mkdir(exist_ok=True)
    daily_path = WORK / 'handoff/claude/daily_ohlc.npz'
    bundle = np.load(daily_path, allow_pickle=True)
    days = {str(d)[:10]: t for t, d in enumerate(bundle['days'])}
    symbols = {str(s): j for j, s in enumerate(bundle['symbols'])}
    fields = {k: bundle[k] for k in ('open', 'high', 'low', 'close', 'factor', 'volume', 'amount')}
    reader = LocalResearchMinutes(datetime.now(TZ))
    receipt_cache = {}
    identity = dict(started_at=started, request_file=str(PLANS), request_sha256=sha256(plan_body).hexdigest(),
        reused_reader=str(audit_path), reader_sha256=sha256(audit_path.read_bytes()).hexdigest(),
        daily_reference=str(daily_path), daily_reference_sha256=sha256(daily_path.read_bytes()).hexdigest(),
        jq_catalog=str(CATALOG), jq_catalog_sha256=sha256(CATALOG.read_bytes()).hexdigest(),
        scope='all current training plan entry-days, including original ineligible flags; no new candidate selection',
        account_runs=0, model_calls=0, event_runs=0, execution_certificates_issued=0)
    windows = []
    groups = list(plans.groupby(['symbol', plans.entry_day.str[:4]], sort=True))
    groups.sort(key=lambda x: (not bool(x[1].eligible_signal_close_plan.any()), x[1].entry_day.min(), x[0]))
    for group_index, ((symbol, year), group) in enumerate(groups, 1):
        try:
            jq = read_window(symbol, group.entry_day.min(), group.entry_day.max(), 'jq')
        except Exception as error:
            jq = dict(frame=pd.DataFrame(), status='source_read_failed', sources=[], errors=[repr(error)])
        jq_observed = datetime.now(TZ).isoformat()
        for plan in group.sort_values('entry_day').to_dict('records'):
            day = plan['entry_day']; t, j = days[day], symbols[symbol]
            expected = {k: float(fields[k][t, j]) for k in ('open', 'high', 'low', 'close', 'factor')}
            frame, meta = reader.read(symbol, day, expected)
            observed = datetime.now(TZ).isoformat()
            meta['observed_at'] = observed
            meta['reader_availability_at'] = meta.pop('available_at', None)
            meta['observed_at_basis'] = 'actual first materializer read; not CSV mtime or historical publication'
            meta['rows'] = len(frame)
            meta['execution_qualified'] = False
            if meta.get('path'):
                receipt = Path(meta['path']).parent / '_extraction_receipt.json'
                if str(receipt) not in receipt_cache:
                    raw_receipt = json.loads(receipt.read_text('utf8'))
                    receipt_cache[str(receipt)] = {m['name']: m for m in raw_receipt['members']}
                meta['extraction_member'] = receipt_cache[str(receipt)].get(Path(meta['path']).name)
                meta['extraction_receipt'] = str(receipt)
            if len(frame):
                frame = frame.copy()
                frame['observed_at'] = observed
                frame['source_price_basis'] = 'annual_CSV_raw_yuan_research_support_for_this_specific_day'
                volume = frame.loc[frame.volume_native.gt(0) & frame.close.gt(0)]
                meta['amount_volume_price_native_multiplier_median'] = float((volume.amount_yuan / volume.volume_native / volume.close).median()) if len(volume) else None
                meta['shares_per_native_unit'] = 100
                meta['quantity_basis'] = 'existing source-family lots convention; per-window amount/volume diagnostic retained; not an execution capacity certificate'
                meta['daily_volume_shares_difference'] = float(frame.volume_shares.sum() - fields['volume'][t,j])
                meta['daily_amount_difference_yuan'] = float(frame.amount_yuan.sum() - fields['amount'][t,j])
                meta['valid_regular_rows'] = int(frame.input_valid.sum())
                meta['nonmatchable_rows'] = int((~frame.input_valid).sum())
                meta['price_basis_support'] = 'reuse scorer specific-day raw-close check and existing source-family evidence; full OHLC discrepancies retained, no ratio rescaling or source-wide qualification'
                name = f'windows/{symbol}-{day}-annual.parquet'
                frame.to_parquet(OUT / name, index=False)
                meta.update(window_file=name, window_sha256=sha256((OUT / name).read_bytes()).hexdigest())
            jf = jq['frame']
            if len(jf):
                jf = jf.loc[jf.timestamp.dt.date.astype(str).eq(day)].copy()
            jm = dict(status=jq['status'], observed_at=jq_observed, attempted=True, rows=len(jf),
                      sources=jq['sources'], errors=jq.get('errors', []),
                      price_basis='native_source_adjustment_unverified; no ratio conversion',
                      execution_qualified=False)
            if len(jf):
                name = f'windows/{symbol}-{day}-jq.parquet'
                jf.to_parquet(OUT / name, index=False)
                jm.update(window_file=name, window_sha256=sha256((OUT / name).read_bytes()).hexdigest())
            windows.append(dict(symbol=symbol, day=day, card_id=plan['card_id'], signal_day=plan['signal_day'],
                active_after=plan['active_after'], eligible_signal_close_plan=bool(plan['eligible_signal_close_plan']),
                annual=meta, jq=jm))
        reader.cache.clear()
        if group_index % 10 == 0 or group_index == len(groups):
            print(json.dumps(dict(groups=group_index,total_groups=len(groups),windows=len(windows),
                annual_readable=sum(bool(w['annual'].get('window_file')) for w in windows),
                jq_native_readable=sum(bool(w['jq'].get('window_file')) for w in windows)),ensure_ascii=False),flush=True)
            _dump(OUT/'progress.json',dict(**identity, status='materializing', windows=windows))
    summary = dict(requested_plan_rows=len(plans),requested_stock_days=len(windows),symbols=plans.symbol.nunique(),
        annual_readable_stock_days=sum(bool(w['annual'].get('window_file')) for w in windows),
        annual_native_rows=sum(w['annual']['rows'] for w in windows),
        annual_valid_regular_rows=sum(w['annual'].get('valid_regular_rows',0) for w in windows),
        jq_native_readable_stock_days=sum(bool(w['jq'].get('window_file')) for w in windows),
        jq_native_rows=sum(w['jq']['rows'] for w in windows),
        eligible_requested_stock_days=sum(w['eligible_signal_close_plan'] for w in windows),
        eligible_annual_readable_stock_days=sum(w['eligible_signal_close_plan'] and bool(w['annual'].get('window_file')) for w in windows),
        annual_statuses=dict(Counter(w['annual']['status'] for w in windows)),
        by_year={year:dict(requested=sum(w['day'].startswith(year) for w in windows),
            annual_readable=sum(w['day'].startswith(year) and bool(w['annual'].get('window_file')) for w in windows)) for year in ('2021','2022','2023')})
    final = dict(**identity, formed_at=datetime.now(TZ).isoformat(), status='completed', summary=summary,
        request_unchanged=sha256(PLANS.read_bytes()).hexdigest()==identity['request_sha256'],
        reader_file_unchanged=sha256(audit_path.read_bytes()).hexdigest()==identity['reader_sha256'],windows=windows)
    _dump(MANIFEST,final)
    _dump(OUT/'summary.json',{k:v for k,v in final.items() if k!='windows'})
    pd.DataFrame([dict(symbol=w['symbol'],day=w['day'],card_id=w['card_id'],signal_day=w['signal_day'],
        eligible_signal_close_plan=w['eligible_signal_close_plan'],annual_status=w['annual']['status'],
        annual_rows=w['annual']['rows'],annual_valid_regular_rows=w['annual'].get('valid_regular_rows',0),
        jq_native_rows=w['jq']['rows'],annual_file=w['annual'].get('window_file'),
        annual_observed_at=w['annual']['observed_at']) for w in windows]).to_csv(OUT/'available-windows.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return final


if __name__ == '__main__':
    build()
