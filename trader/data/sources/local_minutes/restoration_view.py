"""Read the explicitly bounded, real-factor reconstructed research sample."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from .adapter import _window,symbol_id
from .catalog import HERE,TZ


def read_bounded_restoration(symbol,start,end,as_of=None):
    """Return estimates and rounding/factor bounds; never silently native OHLC.

    Published windows have genuine factors and recorded seller clocks, with
    empirical cross-vendor checks. Actual seller adjustment parameters remain
    unidentified, so these windows do not yet carry execution qualification.
    """
    symbol=symbol_id(symbol);lo,hi=_window(start,end)
    manifest=json.loads((HERE/'bounded-restoration-manifest-v2.json').read_text('utf8'))
    result=dict(symbol=symbol,status='no_bounded_restoration',frame=pd.DataFrame(),
        execution_qualified=False,formed_at=manifest['formed_at'],
        price_semantics='bounded raw-yuan reconstruction; original export parameters unproven')
    if as_of is not None:
        cutoff=pd.Timestamp(as_of)
        if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
        if cutoff<pd.Timestamp(manifest['formed_at']):
            result['status']='not_available_at_cutoff';return result
    for entry in manifest['windows']:
        if entry['symbol']!=symbol:continue
        path=Path(entry['path']);body=path.read_bytes()
        if sha256(body).hexdigest()!=entry['sha256']:raise ValueError('Reconstructed sample changed')
        frame=pd.read_csv(path)
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        frame=frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)].copy()
        frame=frame.rename(columns={k:'native_'+k for k in ('open','high','low','close')})
        result.update(frame=frame,status='bounded_raw_research' if len(frame) else 'empty_window',
            sources=entry['sources'],native_snapshot_sha256=entry['native_sha256'])
        return result
    return result
