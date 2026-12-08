"""Read genuine BaoStock archives while preserving their five-minute interval."""
from __future__ import annotations

import gzip
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from .adapter import _window, symbol_id
from .catalog import TZ

RAW = Path('E:/XUNTIAN/workspace/private/research/j-skill-export-20261105/raw-baostock-5m')


def read_baostock_window(symbol,start,end,as_of=None,decision_at=None,reference_path=None):
    """Use source-native 5m OHLC; never expand it into artificial 1m paths."""
    symbol=symbol_id(symbol);lo,hi=_window(start,end)
    path=Path(reference_path) if reference_path is not None else RAW/(symbol+'.json.gz')
    packet=dict(symbol=symbol,family='baostock_5m',interval_minutes=5,
        frame=pd.DataFrame(),status='missing_reference',sources=[],
        historical_first_publication_proven=False,
        execution_contract='source_native_5m_one_tick_inputs; caller owns sealed limits, T+1, costs and size')
    if not path.exists():return packet
    opener=gzip.open if path.suffix=='.gz' else open
    with opener(path,'rt',encoding='utf8') as f:raw=json.load(f)
    packet['sources']=[dict(source_file=str(path),sha256=sha256(path.read_bytes()).hexdigest())]
    received=raw.get('fetched_at') or raw.get('received_at')
    error=raw.get('error') or (raw.get('error_msg') if raw.get('error_code','0')!='0' else None)
    packet.update(upstream_received_at=received,source_error=error)
    frequency=raw.get('frequency','5' if raw.get('kind')=='bars5' else None)
    adjustflag=raw.get('adjustflag','3' if raw.get('kind')=='bars5' else None)
    if error or received is None or str(adjustflag)!='3' or str(frequency)!='5':
        packet['status']='source_contract_failed';return packet
    if as_of is not None:
        cutoff=pd.Timestamp(as_of)
        if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
        if cutoff<pd.Timestamp(received):
            packet['status']='not_available_at_cutoff';return packet
    frame=pd.DataFrame(raw['rows'],columns=raw['fields'])
    if frame.empty:
        packet['status']='empty_window'
        return packet
    frame['timestamp']=pd.to_datetime(frame.time.str[:14],format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
    frame=frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)].copy()
    for key in ('open','high','low','close','volume','amount'):
        frame[key]=pd.to_numeric(frame[key],errors='coerce')
    frame=frame.rename(columns={'volume':'volume_shares','amount':'amount_yuan','code':'source_code'})
    frame['code']=symbol
    frame['bar_start']=frame.timestamp-pd.Timedelta(minutes=5)
    frame['source_file']=str(path)
    frame['price_basis']='BaoStock_adjustflag_3_unadjusted_yuan'
    frame['match_exclusion']=''
    valid=frame[['open','high','low','close','volume_shares','amount_yuan']].notna().all(axis=1)
    valid &= frame[['open','high','low','close','volume_shares','amount_yuan']].abs().lt(float('inf')).all(axis=1)
    valid &= frame.volume_shares.gt(0)&frame.amount_yuan.gt(0)&frame.low.gt(0)
    valid &= frame.low.le(frame[['open','close']].min(axis=1))&frame.high.ge(frame[['open','close']].max(axis=1))
    valid &= ~frame.timestamp.duplicated(keep=False)
    valid &= frame.source_code.str.replace('.','',regex=False).str.upper().eq(symbol)
    valid &= frame.date.eq(frame.timestamp.dt.date.astype(str))&frame.adjustflag.eq('3')
    labels={f'{m//60:02}:{m%60:02}' for a,b in ((570,690),(780,900)) for m in range(a+5,b+1,5)}
    valid &= frame.timestamp.dt.strftime('%H:%M').isin(labels)
    frame.loc[~valid,'match_exclusion']='invalid_or_nontrading_source_bar'
    if decision_at is not None:
        decision=pd.Timestamp(decision_at)
        if decision.tzinfo is None:raise ValueError('decision_at requires timezone')
        early=frame.bar_start.lt(decision)
        frame.loc[early,'match_exclusion']='bar_started_before_decision'
    frame['can_match']=frame.match_exclusion.eq('')
    packet.update(frame=frame,status='source_native_5m' if len(frame) else 'empty_window',
        sources=[dict(source_file=str(path),sha256=sha256(path.read_bytes()).hexdigest())],
        daily_rows={str(d):len(g) for d,g in frame.groupby(frame.timestamp.dt.date)},
        observed_label_coverage='reported per day; absent bars remain absent')
    return packet
