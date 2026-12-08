"""Side-specific historical scoring inputs under #29 Appendix IV.

This reader does not issue execution certificates. It preserves source-native
paths and compares different resolutions only on complete common 5m windows.
"""
from __future__ import annotations

from hashlib import sha256
from functools import lru_cache
import gzip
import json
from pathlib import Path

import pandas as pd

from .adapter import _window, symbol_id, read_window
from .baostock_view import RAW, read_baostock_window
from .catalog import HERE, TZ
from .execution import REGISTRY, read_execution_window
from .restoration_view import read_bounded_restoration
from .training_coverage import read_training_window, OUT as TRAINING_OUT
from .training_restoration import read_training_restoration
from .cross_2026_view import read_cross_scoring_window
from .feedback_gap_fill import read_gap_fill_window,RAW as FEEDBACK_GAP_RAW
from .daily_history import FORWARD

SWITCH_DAY = '2026-04-01'
PRICES = ('open', 'high', 'low', 'close')
FORECAST_RAW = HERE.parents[1] / 'forecast_paths/20261106/raw-baostock-5m'
FEEDBACK_RAW = HERE / 'feedback-coverage-20261105-20261106/raw-baostock-5m'
TRAINING_EXIT = TRAINING_OUT / 'account-p00-exit-gaps-20261107'
TRAINING_CHAIN_EXIT = TRAINING_OUT / 'account-p00-chain-exit-gaps-20261107'
FEEDBACK_EXIT = FEEDBACK_GAP_RAW.parent.parent / 'exit-gap-fill'
YEAR_SAMPLE = HERE / 'new_downloads-20261107/raw-year-20x20/comparison.json'


@lru_cache(maxsize=2)
def _closed_session_evidence(identities):
    rows=[]
    for name,_,_ in identities:
        with gzip.open(name,'rt',encoding='utf8') as handle:raw=json.load(handle)
        day,clock=raw.get('day'),raw.get('observed_at')
        if day and clock and raw.get('session') and pd.Timestamp(clock)>=pd.Timestamp(day+'T15:00:00+08:00'):
            rows.append(dict(day=day,observed_at=clock,source_file=name))
    return rows


def _scoring_calendar(frozen,frames,cutoff):
    """Extend diagnostics from actual observations, leaving frozen files intact."""
    identities=tuple((str(p),p.stat().st_size,p.stat().st_mtime_ns) for p in sorted(FORWARD.glob('*.json.gz')))
    available=cutoff if cutoff is not None else pd.Timestamp.now(tz=TZ)
    evidence=[r for r in _closed_session_evidence(identities) if pd.Timestamp(r['observed_at'])<=available]
    observed={str(d) for f in frames.values() if len(f) for d in f.loc[f.input_valid,'timestamp'].dt.date}
    confirmed=observed|{r['day'] for r in evidence}
    calendar={d[:10] for d in frozen};last=max(calendar)
    additions={d for d in confirmed if d>last}
    provider_meta=HERE.parents[3]/'private/research/market-patterns-20261105/market-cache.json'
    if confirmed and provider_meta.exists():
        provider=Path(json.loads(provider_meta.read_text('utf8'))['provider'])
        path=provider/'calendars/day_future.txt'
        if path.exists():additions.update(d[:10] for d in path.read_text('utf-8-sig').splitlines() if last<d[:10]<=max(confirmed))
    return sorted(calendar|additions),dict(frozen_through=last,extended_sessions=sorted(additions),
        basis='unchanged_frozen_calendar_plus_observed_source_sessions_and_received_closed_session_evidence',
        closed_session_evidence=evidence)


def _cutoff(value):
    if value is None:
        return None
    value = pd.Timestamp(value)
    if value.tzinfo is None:
        raise ValueError('as_of and decision_at require timezone')
    return value.tz_convert(TZ)


def _regular(stamp, interval):
    minute = stamp.hour * 60 + stamp.minute
    return (stamp.second == 0 and stamp.microsecond == 0 and
            (570 < minute <= 690 or 780 < minute <= 900) and
            minute % interval == 0)


def _valid(frame):
    values = frame[[*PRICES, 'volume_shares']]
    return (values.notna().all(axis=1) & values.abs().lt(float('inf')).all(axis=1) &
            values.gt(0).all(axis=1) &
            frame.low.le(frame[['open', 'close']].min(axis=1)) &
            frame.high.ge(frame[['open', 'close']].max(axis=1)))


def _source(frame, name, interval, observed, basis, *, bounded=False):
    frame = frame.copy()
    frame['source_id'] = name
    frame['interval_minutes'] = interval
    frame['observed_at'] = observed
    frame['source_price_basis'] = basis
    frame['bounded_estimate'] = bounded
    frame['input_valid'] = _valid(frame)
    frame['input_valid'] &= frame.timestamp.map(lambda t: _regular(t, interval))
    frame['input_valid'] &= ~frame.timestamp.duplicated(keep=False)
    return frame


@lru_cache(maxsize=2)
def _exit_5m_index(path,modified,size):
    frame=pd.read_csv(path,dtype=str).fillna('')
    return [r for r in frame.to_dict('records') if r['status']=='source_native_5m_usable']


def _exit_5m_rows():
    path=FEEDBACK_EXIT/'baostock-5m-keys.csv'
    if not path.exists():return []
    stat=path.stat()
    return _exit_5m_index(str(path),stat.st_mtime_ns,stat.st_size)


def _references(symbol, paths):
    if paths is not None:
        return list(dict.fromkeys(Path(p) for p in paths))
    # Reuse actual archives; this function never fetches or infers a new date.
    options = [RAW / (symbol + '.json.gz'),
               HERE / 'restoration-20x20-2020' / (symbol + '-bars5.json')]
    options.extend(sorted(FORECAST_RAW.glob(symbol + '-*.json')))
    options.extend(sorted((TRAINING_OUT/'baostock').glob(symbol + '-*.json')))
    options.extend(sorted(FEEDBACK_RAW.glob(symbol + '-*.json')))
    options.extend(sorted(FEEDBACK_GAP_RAW.glob(symbol + '-*.json')))
    for directory in (TRAINING_EXIT,TRAINING_CHAIN_EXIT):
        options.extend(sorted((directory/'raw-baostock-5m').glob(symbol + '-*.json')))
    options.extend(Path(r['source_receipt']) for r in _exit_5m_rows() if r['symbol']==symbol)
    return [p for p in options if p.exists()]


def _year_sample(symbol, lo, hi, cutoff):
    """Reuse the fixed 20x20 raw CSV sample, without re-reading annual ZIPs."""
    if not YEAR_SAMPLE.exists():
        return None, None
    manifest = json.loads(YEAR_SAMPLE.read_text('utf8'))
    for entry in manifest['sources']:
        if entry['symbol'] != symbol:
            continue
        if pd.Timestamp(entry['last']) < lo or pd.Timestamp(entry['first']) >= hi:
            return None, None
        observed = entry['observed_at']
        if cutoff is not None and cutoff < pd.Timestamp(observed):
            return None, dict(family='year_csv_sample', status='not_available_at_cutoff', observed_at=observed)
        path = Path(entry['sample'])
        body = path.read_bytes()
        if sha256(body).hexdigest() != entry['sample_sha256']:
            raise ValueError('Raw annual sample changed: ' + str(path))
        frame = pd.read_csv(path)
        frame['timestamp'] = pd.to_datetime(frame.timestamp, utc=True).dt.tz_convert(TZ)
        frame = frame.loc[frame.timestamp.ge(lo) & frame.timestamp.lt(hi)].copy()
        frame['volume_shares'] = frame.volume_native * 100
        frame['amount_yuan'] = frame.amount_native
        frame['source_file'] = str(path)
        meta = dict(family='year_csv_sample', source_file=str(path), sha256=entry['sample_sha256'],
                    observed_at=observed, rows=len(frame), native_volume_unit='lots', shares_per_native_unit=100,
                    price_basis='native_csv_raw_yuan_empirically_compared_in_fixed_20x20',
                    execution_certificate_issued=False)
        return _source(frame, 'year_csv_sample', 1, observed, meta['price_basis']), meta
    return None, None


def _aggregate(frame, interval):
    if frame.empty or interval == 1 or int(frame.interval_minutes.iloc[0]) == interval:
        return frame
    rows = []
    for end, group in frame.groupby(frame.timestamp.dt.ceil('5min')):
        group = group.sort_values('timestamp')
        expected = pd.date_range(end - pd.Timedelta(minutes=4), end, freq='min')
        if len(group) != 5 or not pd.DatetimeIndex(group.timestamp).equals(expected):
            continue
        row = group.iloc[0].to_dict()
        row.update(timestamp=end, open=group.open.iloc[0], high=group.high.max(),
                   low=group.low.min(), close=group.close.iloc[-1],
                   volume_shares=group.volume_shares.sum(),
                   amount_yuan=group.amount_yuan.sum() if 'amount_yuan' in group else None,
                   interval_minutes=5, input_valid=bool(group.input_valid.all()),
                   aggregation='five_complete_source_native_1m_bars')
        rows.append(row)
    return pd.DataFrame(rows, columns=frame.columns.union(['aggregation']))


def read_scoring_window(symbol, start, end, side, as_of=None, decision_at=None,
                        reference_paths=None):
    """Read a historical scoring window, with adverse prices for buy or sell.

    Before 2026-04-01 prefer comparable JQ inputs; thereafter prefer genuine
    BaoStock 5m. A raw source can stand alone. A conditional factor estimate
    needs a raw corroborating source. Unknown native adjustment is returned as
    a gap, never numerically mixed with raw yuan. Every original frame remains
    available in source_frames, with source clocks and native resolution.
    """
    if side not in ('buy', 'sell'):
        raise ValueError('side must be buy or sell')
    symbol = symbol_id(symbol)
    lo, hi = _window(start, end)
    cutoff, decision = _cutoff(as_of), _cutoff(decision_at)
    frames, sources, gaps, unconverted = {}, [], [], {}
    calendar = Path(json.loads(REGISTRY.read_text('utf8'))['calendar_file']).read_text('utf8').splitlines()
    training = read_training_window(symbol, start, end, as_of=as_of)
    sources.extend(training['sources'])
    gaps.extend(training['gaps'])
    before = lo < pd.Timestamp(SWITCH_DAY, tz=TZ)
    if before:
        stop = min(hi, pd.Timestamp(SWITCH_DAY, tz=TZ))
        qualified = read_execution_window(symbol, lo, stop - pd.Timedelta(nanoseconds=1), 'jq', as_of=as_of)
        frame = qualified['frame']
        if len(frame):
            observed = qualified['qualified_at']
            frames['jq_checked'] = _source(frame, 'jq_checked', 1, observed,
                                          'raw_yuan_checked_in_existing_window')
            sources.append(dict(family='jq_checked', observed_at=observed,
                                coverage=qualified['coverage'], rows=len(frame)))
        bounded = read_bounded_restoration(symbol, lo, stop - pd.Timedelta(nanoseconds=1), as_of=as_of)
        if len(bounded['frame']):
            frame = bounded['frame'].copy()
            # Apply the existing real-factor rounding bounds on the adverse side.
            suffix = 'upper' if side == 'buy' else 'lower'
            for key in PRICES:
                frame[key] = frame[key + '_raw_' + suffix]
            frame['volume_shares'] = frame.volume_shares_lower
            frame['amount_yuan'] = frame.amount_native
            frames['jq_bounded'] = _source(frame, 'jq_bounded', 1, bounded['formed_at'],
                'conditional_real_factor_raw_yuan_bound; export_fq_parameters_unproven', bounded=True)
            sources.append(dict(family='jq_bounded', observed_at=bounded['formed_at'],
                                sources=bounded['sources'], rows=len(frame), raw_price_exact=False))
        restored = read_training_restoration(symbol, lo, stop - pd.Timedelta(nanoseconds=1), as_of=as_of)
        sources.extend(restored['sources'])
        gaps.extend(restored['gaps'])
        mapped = restored['frame']
        if len(mapped):
            frame = mapped.copy()
            suffix = 'upper' if side == 'buy' else 'lower'
            for key in PRICES:
                frame[key] = frame[key + '_raw_' + suffix]
            frame['volume_shares'] = frame.volume_shares_lower
            frames['jq_training_bounded'] = _source(frame, 'jq_training_bounded', 1,
                frame.observed_at, 'conditional_real_factor_raw_yuan_bound; actual_export_parameters_unproven', bounded=True)
        wanted = {d[:10] for d in calendar if lo.date().isoformat() <= d[:10] <= (stop-pd.Timedelta(nanoseconds=1)).date().isoformat()}
        cached = bool(training['requested_cohort_days']) and wanted.issubset(training['cached_jq_days'])
        if cached:
            native_frame = training['jq'].copy()
            if len(native_frame) and len(mapped):
                converted = pd.MultiIndex.from_frame(mapped[['timestamp','source_file']])
                native_frame = native_frame.loc[~pd.MultiIndex.from_frame(native_frame[['timestamp','source_file']]).isin(converted)]
            if len(native_frame):
                unconverted['jq_native'] = native_frame
                gaps.append(dict(family='jq', reason='native_adjustment_and_raw_yuan_mapping_unproven', rows=len(native_frame)))
        elif not frames or training['requested_cohort_days']:
            # The full existing JQ catalog remains readable, even where the raw
            # price mapping is still missing. Do not silently pretend it is raw.
            native = read_window(symbol, lo, stop - pd.Timedelta(nanoseconds=1), 'jq', as_of=as_of)
            sources.append(dict(family='jq_native_unconverted', status=native['status'],
                                rows=len(native['frame']), sources=native['sources']))
            if len(native['frame']):
                unconverted['jq_native'] = native['frame']
                gaps.append(dict(family='jq', reason='native_adjustment_and_raw_yuan_mapping_unproven',
                                 rows=len(native['frame'])))

    exit_5m={str(Path(r['source_receipt'])):r for r in _exit_5m_rows() if r['symbol']==symbol}
    for index, path in enumerate(_references(symbol, reference_paths)):
        indexed=exit_5m.get(str(path))
        if indexed:
            if not lo.date().isoformat()<=indexed['day']<=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat():continue
            available=max(pd.Timestamp(indexed['received_at']),pd.Timestamp(indexed['validated_at']))
            if cutoff is not None and cutoff<available:
                gaps.append(dict(family='baostock_5m',reason='not_available_at_cutoff',source_file=str(path),
                    received_at=indexed['received_at'],validated_at=indexed['validated_at'],available_at=available.isoformat()))
                continue
        packet = read_baostock_window(symbol, start, end, as_of=as_of, reference_path=path)
        observed=packet.get('upstream_received_at')
        if indexed:
            if not packet['sources'] or packet['sources'][0]['sha256']!=indexed['source_sha256']:
                raise ValueError('Indexed feedback exit receipt changed: '+str(path))
            observed=available.isoformat()
        meta = dict(family='baostock_5m', status=packet['status'], source_file=str(path),
                    observed_at=observed, rows=len(packet['frame']),
                    source_identity=packet['sources'])
        if indexed:meta.update(upstream_received_at=packet.get('upstream_received_at'),
            validated_at=indexed['validated_at'],index_file=str(FEEDBACK_EXIT/'baostock-5m-keys.csv'))
        sources.append(meta)
        if len(packet['frame']):
            name = 'baostock_5m_' + str(index)
            frame = _source(packet['frame'], name, 5, observed,
                            'BaoStock_adjustflag_3_unadjusted_yuan')
            # Preserve genuine source exclusions. No cross-vendor exact-match gate.
            frame['input_valid'] &= packet['frame'].can_match.to_numpy()
            frames[name] = frame
        elif packet['status'] not in ('empty_window', 'missing_reference'):
            gaps.append(dict(family='baostock_5m', reason=packet['status'], source_file=str(path)))
    annual, meta = _year_sample(symbol, lo, hi, cutoff)
    if meta:
        sources.append(meta)
    if annual is not None and len(annual):
        frames['year_csv_sample'] = annual
    annual = training['annual']
    if len(annual):
        frames['training_annual_csv'] = _source(annual, 'training_annual_csv', 1,
            annual.observed_at, 'annual_CSV_raw_yuan_research_support_for_this_specific_day')
    cross=read_cross_scoring_window(symbol,start,end,as_of=as_of)
    sources.extend(cross['sources']);gaps.extend(cross['gaps'])
    if len(cross['frame']):
        frame=cross['frame']
        frames['cross_2026_raw']=_source(frame,'cross_2026_raw',1,frame.observed_at,
            'native_CSV_raw_yuan_empirically_supported_for_this_window')
        frames['cross_2026_raw']['input_valid'] &= frame.input_valid.to_numpy()
    if len(cross['unconverted']):unconverted['cross_2026_native']=cross['unconverted']
    supplement=read_gap_fill_window(symbol,start,end,as_of=as_of)
    sources.extend(supplement['sources']);gaps.extend(supplement['gaps'])
    if len(supplement['frame']):
        frame=supplement['frame']
        # Keep the established 2026 raw-path slot consumed by raw_event_frame.
        # Each row retains its actual annual-Parquet source_family and file.
        prepared=_source(frame,'cross_2026_raw',1,frame.observed_at,
            'native_annual_Parquet_raw_yuan_supported_for_this_requested_day')
        prepared['input_valid'] &= frame.input_valid.to_numpy()
        frames['cross_2026_raw']=pd.concat([frames['cross_2026_raw'],prepared],ignore_index=True).sort_values('timestamp') if 'cross_2026_raw' in frames else prepared
    if len(supplement['unconverted']):unconverted['annual_2026_parquet_native']=supplement['unconverted']
    exits=read_gap_fill_window(symbol,start,end,as_of=as_of,plan_path=FEEDBACK_EXIT/'plan.json')
    sources.extend(exits['sources']);gaps.extend(exits['gaps'])
    if len(exits['frame']):
        frame=exits['frame']
        previous=frames.get('cross_2026_raw')
        if previous is not None:
            frame=frame.loc[~frame.timestamp.isin(previous.timestamp)]
        if len(frame):
            prepared=_source(frame,'cross_2026_raw',1,frame.observed_at,
                'prepared_native_raw_yuan_supported_for_this_requested_feedback_exit_day')
            prepared['input_valid'] &= frame.input_valid.to_numpy()
            frames['cross_2026_raw']=pd.concat([previous,prepared],ignore_index=True).sort_values('timestamp') if previous is not None else prepared
    if len(exits['unconverted']):unconverted['feedback_exit_native_unconverted']=exits['unconverted']
    for directory in (TRAINING_EXIT,TRAINING_CHAIN_EXIT):
        exits=read_gap_fill_window(symbol,start,end,as_of=as_of,plan_path=directory/'plan.json')
        sources.extend(exits['sources']);gaps.extend(exits['gaps'])
        if len(exits['frame']):
            frame=exits['frame']
            prepared=_source(frame,'training_annual_csv',1,frame.observed_at,
                'native_annual_Parquet_raw_yuan_supported_for_this_requested_training_exit_day')
            prepared['input_valid'] &= frame.input_valid.to_numpy()
            frames['training_annual_csv']=pd.concat([frames['training_annual_csv'],prepared],ignore_index=True).sort_values('timestamp') if 'training_annual_csv' in frames else prepared
        if len(exits['unconverted']):
            old=unconverted.get('training_exit_native_unconverted',pd.DataFrame())
            unconverted['training_exit_native_unconverted']=pd.concat([old,exits['unconverted']],ignore_index=True)

    # A genuine 5m source may only be compared with a complete 5m aggregate.
    # Its high/low is never copied into each of the five constituent minutes.
    interval = 5 if any(k.startswith('baostock_5m_') for k in frames) else 1
    comparable = {k: _aggregate(f, interval) for k, f in frames.items()}
    stacked = [f for f in comparable.values() if len(f)]
    rows = []
    if stacked:
        for stamp, group in pd.concat(stacked, ignore_index=True).groupby('timestamp'):
            usable = group.loc[group.input_valid].copy()
            raw = usable.loc[~usable.bounded_estimate]
            if raw.empty:
                gaps.append(dict(timestamp=stamp.isoformat(), reason='no_valid_raw_price_source'))
                continue
            day = stamp.date().isoformat()
            preferred = 'jq' if day < SWITCH_DAY else 'baostock_5m'
            candidates = usable.loc[usable.source_id.str.startswith(preferred)]
            if candidates.empty:
                candidates = raw
            primary = candidates.iloc[0]
            choose = usable[list(PRICES)].max if side == 'buy' else usable[list(PRICES)].min
            prices = choose(axis=0).to_dict()
            observed = max(pd.Timestamp(x) for x in usable.observed_at)
            start_at = stamp - pd.Timedelta(minutes=interval)
            reason = 'bar_started_before_decision' if decision is not None and start_at < decision else ''
            rows.append(dict(timestamp=stamp, bar_start=start_at, code=symbol, side=side,
                interval_minutes=interval, **prices,
                volume_shares=float(raw.volume_shares.min()),
                amount_yuan=primary.get('amount_yuan'),
                primary_source=primary.source_id, source_ids=sorted(usable.source_id.tolist()),
                source_count=len(usable), price_disagreement=any(usable[k].nunique() > 1 for k in PRICES),
                observed_at=observed.isoformat(), can_match=not reason, match_exclusion=reason,
                price_basis='side_specific_adverse_raw_yuan_scoring_bound',
                source_file=';'.join(sorted(set(str(x) for x in usable.source_file))),
                execution_qualified=False))
    result = pd.DataFrame(rows)
    calendar,calendar_evidence=_scoring_calendar(calendar,frames,cutoff)
    requested = [d[:10] for d in calendar
                 if lo.date().isoformat() <= d[:10] <= (hi-pd.Timedelta(nanoseconds=1)).date().isoformat()]
    coverage = []
    for day in requested:
        expected = pd.DatetimeIndex([pd.Timestamp(day, tz=TZ) + pd.Timedelta(minutes=m)
            for a, b in ((570, 690), (780, 900)) for m in range(a+interval, b+1, interval)])
        expected = expected[(expected >= lo) & (expected < hi)]
        group = result.loc[result.timestamp.dt.date.astype(str).eq(day)] if len(result) else result
        actual = pd.DatetimeIndex(group.timestamp) if len(group) else pd.DatetimeIndex([], tz=TZ)
        coverage.append(dict(day=day, rows=len(group),
            matchable_rows=int(group.can_match.sum()) if len(group) else 0,
            source_disagreement_rows=int(group.price_disagreement.sum()) if len(group) else 0,
            interval_minutes=interval,
            missing_regular_labels=[x.isoformat() for x in expected.difference(actual)]))
    return dict(symbol=symbol, family='scoring_adverse', side=side, frame=result,
                source_frames=frames, unconverted_source_frames=unconverted,
                sources=sources, gaps=gaps, coverage=coverage,
                missing_sessions=[x['day'] for x in coverage if not x['rows']],
                outside_calendar=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat() > calendar[-1][:10],
                calendar_evidence=calendar_evidence,calendar_covered_through=calendar[-1][:10],
                status='scoring_window' if len(result) else 'no_comparable_raw_window',
                interval_minutes=interval, mode='historical_scoring_only',
                policy_switch_day=SWITCH_DAY, execution_certificate_issued=False,
                historical_first_publication_proven=False,
                execution_contract='side-specific historical scoring inputs; caller owns one-tick crossing, sealed limits, T+1, costs and size')
