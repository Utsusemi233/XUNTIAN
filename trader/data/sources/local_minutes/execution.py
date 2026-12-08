"""Read only individually qualified, immutable minute snapshots.

This is a data contract for the #29 one-tick matcher, not an order/fill engine.
The original read_window remains an unmodified native research reader.
"""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from .adapter import _window, symbol_id
from .catalog import HERE, TZ

REGISTRY = HERE / 'qualified-windows.json'


def _regular(day):
    return pd.DatetimeIndex([pd.Timestamp(day, tz=TZ) + pd.Timedelta(minutes=m)
        for lo, hi in ((570, 690), (780, 900)) for m in range(lo + 1, hi + 1)])


def read_execution_window(symbol, start, end, family='jq', as_of=None, decision_at=None):
    """Return qualified native bars plus per-bar matchability and missing coverage.

    No implicit fallback to another date, stock or vendor. as_of is the actual
    local observation cutoff; omission means post-hoc historical research.
    decision_at excludes bars that began before an intraminute decision.
    """
    symbol = symbol_id(symbol)
    lo, hi = _window(start, end)
    registry = json.loads(REGISTRY.read_text('utf8'))
    observed = pd.Timestamp(registry['first_observed_by_adapter_at'])
    result = dict(symbol=symbol, family=family, frame=pd.DataFrame(), coverage=[],
        first_observed_by_adapter_at=observed.isoformat(),
        qualified_at=registry['qualified_at'], mode='posthoc_research' if as_of is None else 'receipt_cutoff',
        status='no_qualified_window', missing_sessions=[],
        execution_contract='one_tick_inputs_only; caller owns sealed limits, T+1, fees, size and sellability',
        historical_first_publication_proven=False)
    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            raise ValueError('as_of requires timezone')
        if cutoff < observed:
            result['status'] = 'not_available_at_cutoff'
            return result
        if cutoff < pd.Timestamp(registry['qualified_at']):
            result['status'] = 'not_qualified_at_cutoff'
            return result
    decision = pd.Timestamp(decision_at) if decision_at is not None else None
    if decision is not None and decision.tzinfo is None:
        raise ValueError('decision_at requires timezone')
    frames = []
    for cert in registry['windows']:
        if cert['symbol'] != symbol or cert['family'] != family:
            continue
        day_start = pd.Timestamp(cert['day'], tz=TZ)
        if day_start >= hi or day_start + pd.Timedelta(days=1) <= lo:
            continue
        path = Path(cert['sample_file'])
        body = path.read_bytes()
        if sha256(body).hexdigest() != cert['sample_sha256']:
            raise ValueError('Qualified snapshot changed: ' + str(path))
        frame = pd.read_csv(path)
        frame['timestamp'] = pd.to_datetime(frame.timestamp, utc=True).dt.tz_convert(TZ)
        frame = frame.loc[frame.timestamp.dt.date.astype(str).eq(cert['day']) &
                          frame.timestamp.ge(lo) & frame.timestamp.lt(hi)].copy()
        frame['bar_start'] = frame.timestamp - pd.Timedelta(minutes=1)
        frame['price_basis'] = 'unadjusted_yuan_empirically_checked_in_this_window'
        frame['volume_shares'] = frame.volume_native * cert['shares_per_native_unit']
        frame['volume_precision'] = cert['volume_precision']
        frame['amount_yuan'] = frame.amount_native
        frame['match_exclusion'] = ''

        def exclude(mask, reason):
            old = frame.loc[mask, 'match_exclusion']
            frame.loc[mask, 'match_exclusion'] = old + old.ne('').map({True: ';', False: ''}) + reason

        regular = _regular(cert['day'])
        exclude(~frame.timestamp.isin(regular), 'nonregular_label_auction_semantics_unverified')
        finite = frame[['open', 'high', 'low', 'close', 'volume_native', 'amount_native']].apply(
            lambda s: s.notna() & s.abs().lt(float('inf'))).all(axis=1)
        exclude(~finite, 'nonfinite_value')
        exclude(frame[['open','high','low','close']].le(0).any(axis=1), 'nonpositive_price')
        exclude(frame.volume_native.le(0) | frame.amount_native.le(0), 'nonpositive_volume_or_amount')
        exclude((frame.low > frame[['open', 'close']].min(axis=1)) |
                (frame.high < frame[['open', 'close']].max(axis=1)), 'ohlc_ordering')
        if 'paused' in frame:
            exclude(frame.paused.fillna(0).ne(0), 'source_paused')
        for interval in cert.get('blocked_intervals', []):
            exclude(frame.timestamp.gt(pd.Timestamp(interval['start_exclusive'])) &
                    frame.timestamp.le(pd.Timestamp(interval['end_inclusive'])), interval['reason'])
        if decision is not None:
            exclude(frame.bar_start.lt(decision), 'bar_started_before_decision')
        frame['can_match'] = frame.match_exclusion.eq('')
        frame['certificate_id'] = cert['id']
        expected = regular[(regular >= lo) & (regular < hi)]
        missing = expected.difference(pd.DatetimeIndex(frame.timestamp))
        result['coverage'].append(dict(certificate_id=cert['id'], day=cert['day'],
            rows=len(frame), matchable_rows=int(frame.can_match.sum()),
            exclusion_counts=frame.loc[~frame.can_match,'match_exclusion'].value_counts().to_dict(),
            missing_regular_labels=[t.isoformat() for t in missing],
            evidence=cert['evidence'], shares_per_native_unit=cert['shares_per_native_unit'],
            no_price_conversion=True, label_semantics='minute_end; extra 09:30 retained and excluded'))
        frames.append(frame)
    # The existing exchange calendar distinguishes missing sessions from weekends.
    calendar = Path(registry['calendar_file']).read_text('utf8').splitlines()
    requested = {d[:10] for d in calendar if lo.date().isoformat() <= d[:10] <= (hi-pd.Timedelta(nanoseconds=1)).date().isoformat()}
    covered = {c['day'] for c in result['coverage']}
    result['missing_sessions'] = sorted(requested - covered)
    result['calendar_covered_through'] = calendar[-1][:10]
    result['outside_calendar'] = (hi-pd.Timedelta(nanoseconds=1)).date().isoformat() > calendar[-1][:10]
    if frames:
        result['frame'] = pd.concat(frames, ignore_index=True).sort_values('timestamp').reset_index(drop=True)
        holes = any(c['missing_regular_labels'] or c['matchable_rows']<c['rows'] for c in result['coverage'])
        result['status'] = 'qualified_partial_coverage' if holes or result['missing_sessions'] else 'qualified_window'
    return result


def candidate_windows(requests, as_of=None):
    """Bind dated candidates/J mentions to the exact requested market windows.

    Each request explicitly supplies symbol/start/end/family/decision_at. No
    historical re-dating of today's candidates and no invented trading signal.
    """
    packets, coverage = [], []
    for request in requests:
        if request['family']=='scoring_adverse':
            from .scoring_view import read_scoring_window
            packet=read_scoring_window(request['symbol'],request['start'],request['end'],request['side'],
                as_of=as_of,decision_at=request['decision_at'],reference_paths=request.get('reference_paths'))
        elif request['family']=='baostock_5m':
            from .baostock_view import read_baostock_window
            packet=read_baostock_window(request['symbol'],request['start'],request['end'],
                as_of=as_of,decision_at=request['decision_at'],reference_path=request.get('reference_path'))
        else:
            packet = read_execution_window(request['symbol'], request['start'], request['end'],
                request['family'], as_of=as_of, decision_at=request['decision_at'])
        packets.append(packet)
        coverage.append(dict(request_id=request.get('request_id'), symbol=packet['symbol'],
            start=str(request['start']), end=str(request['end']), family=request['family'],
            side=request.get('side'), interval_minutes=packet.get('interval_minutes',1),
            decision_at=str(request['decision_at']), status=packet['status'],
            rows=len(packet['frame']), matchable_rows=int(packet['frame'].can_match.sum()) if len(packet['frame']) else 0,
            missing_sessions=packet.get('missing_sessions',[]), outside_calendar=packet.get('outside_calendar'),
            evidence=request.get('evidence')))
    return dict(packets=packets, coverage=coverage)


def proposal_windows(proposals_path, entry_day, family='jq', as_of=None, side=None):
    """Read actual Sol proposals and request their explicit later entry session.

    This consumes the original output, never runs proposal generation or writes
    the strategy's files. Parameter variants share one market-data request.
    """
    path=Path(proposals_path)
    body=path.read_bytes()
    proposals=json.loads(body)
    signal_day=proposals['day']
    if pd.Timestamp(entry_day).date()<=pd.Timestamp(signal_day).date():
        raise ValueError('The actual proposals require next session or later')
    if family=='scoring_adverse' and side not in ('buy','sell'):
        raise ValueError('Scoring proposals require an explicit buy or sell side')
    requests=[]
    for symbol in sorted({p['symbol'] for p in proposals['proposals']}):
        requests.append(dict(request_id=signal_day+':'+symbol,symbol=symbol,
            start=entry_day,end=entry_day,family=family,side=side,decision_at=signal_day+'T15:00:00+08:00',
            evidence=dict(proposals_path=str(path),proposals_sha256=sha256(body).hexdigest(),signal_day=signal_day)))
    result=candidate_windows(requests,as_of=as_of)
    result.update(signal_day=signal_day,entry_day=entry_day,proposal_rows=len(proposals['proposals']),
        distinct_symbols=len(requests),proposal_sha256=sha256(body).hexdigest())
    return result
