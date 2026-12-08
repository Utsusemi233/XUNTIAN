"""Candidate-scoped raw-price checks for the existing 2026 CSV material cache."""
from __future__ import annotations

from collections import Counter,defaultdict
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

from .adapter import _normalize,_window,symbol_id
from .catalog import HERE,TZ

ROOT=HERE/'new_downloads-20261107/feedback-2026-cross'
INDEX=ROOT/'index.csv'
VALIDATION=ROOT/'price-basis.json'
PRICES=('open','high','low','close')
TICK=.01


def _json_values(value):
    if isinstance(value,dict):return {str(k):_json_values(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [_json_values(v) for v in value]
    if isinstance(value,np.generic):value=value.item()
    if isinstance(value,float) and not np.isfinite(value):return None
    return value


@lru_cache(maxsize=2)
def _materials(path,modified,size):
    frame=pd.read_csv(path).astype(object).where(lambda x:pd.notna(x),None)
    grouped=defaultdict(list)
    for row in frame.to_dict('records'):grouped[row['symbol']].append(row)
    return grouped


def material_entries(symbol,lo,hi):
    if not INDEX.exists():return []
    stat=INDEX.stat();rows=_materials(str(INDEX),stat.st_mtime_ns,stat.st_size).get(symbol,[])
    last=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat()
    return [r for r in rows if lo.date().isoformat()<=r['day']<=last]


def native_material(entry):
    """Reuse Terra's exact member bytes, retaining its real extraction clock."""
    if entry['status']!='available_native_unverified':return pd.DataFrame()
    path=Path(entry['member_path']);body=path.read_bytes()
    if sha256(body).hexdigest()!=entry['member_sha256']:raise ValueError('2026 member cache changed: '+str(path))
    symbol=entry['symbol'];member=entry['source_member'].replace('\\','/')
    if not re.search(r'(?:^|/)1min/'+re.escape(symbol.lower())+r'\.csv$',member,re.IGNORECASE):
        raise ValueError('2026 material member/security identity mismatch')
    raw=pd.read_csv(io.BytesIO(body))
    if set(raw['日期'].astype(str))!={entry['day']}:raise ValueError('2026 material date mismatch')
    lo,hi=_window(entry['day'],entry['day'])
    source=entry['source_archive']+'!'+entry['source_member']
    frame=_normalize(raw,symbol,lo,hi,source,20,'cross_2026').drop(columns='_priority')
    return frame.sort_values('timestamp').reset_index(drop=True)


def valid_bars(frame,reference,unit):
    """Isolate bad bars without repairing prices or rejecting other windows."""
    frame=frame.copy();reasons=pd.Series('',index=frame.index)
    def exclude(mask,reason):
        old=reasons.loc[mask];reasons.loc[mask]=old+old.ne('').map({True:';',False:''})+reason
    minute=frame.timestamp.dt.hour*60+frame.timestamp.dt.minute
    regular=((minute.gt(570)&minute.le(690))|(minute.gt(780)&minute.le(900)))&frame.timestamp.dt.second.eq(0)&frame.timestamp.dt.microsecond.eq(0)
    exclude(~regular,'nonregular_label_auction_semantics_unverified')
    values=frame[[*PRICES,'volume_native','amount_native']]
    exclude(~(values.notna()&np.isfinite(values)).all(axis=1),'nonfinite_native_value')
    exclude(frame[list(PRICES)].le(0).any(axis=1),'nonpositive_price')
    exclude(frame.volume_native.le(0)|frame.amount_native.le(0),'nonpositive_volume_or_amount')
    exclude(frame.low.gt(frame[['open','close']].min(axis=1))|frame.high.lt(frame[['open','close']].max(axis=1)),'ohlc_ordering')
    exclude(frame.timestamp.duplicated(keep=False),'conflicting_or_duplicate_label')
    envelope=frame[list(PRICES)].lt(reference['low']-TICK-1e-6).any(axis=1)|frame[list(PRICES)].gt(reference['high']+TICK+1e-6).any(axis=1)
    exclude(envelope,'outside_independent_raw_daily_price_envelope')
    volume_tolerance=len(frame)*unit+abs(float(np.spacing(np.float32(reference['volume']))))
    exclude(frame.volume_native*unit>reference['volume']+volume_tolerance,'bar_volume_exceeds_independent_day_total')
    frame['volume_shares']=frame.volume_native*unit;frame['amount_yuan']=frame.amount_native
    frame['match_exclusion']=reasons;frame['input_valid']=reasons.eq('');frame['can_match']=frame.input_valid
    frame['interval_minutes']=1;frame['bar_start']=frame.timestamp-pd.Timedelta(minutes=1)
    return frame


def assess(frame,reference):
    """Check this day's raw scale and native quantity; never infer an fq ratio."""
    result=dict(status='raw_price_basis_unresolved',native_rows=len(frame),usable_regular_rows=0,
                execution_qualified=False,no_price_rescaling=True)
    if not reference or any(not np.isfinite(reference[k]) or reference[k]<=0 for k in [*PRICES,'volume']):
        result['reason']='missing_independent_raw_daily_reference';return result
    closing=frame.loc[frame.timestamp.dt.strftime('%H:%M:%S').eq('15:00:00')]
    if frame.empty or closing.empty:
        result['reason']='missing_native_open_or_closing_label';return result
    observed=dict(open=float(frame.open.iloc[0]),high=float(frame.high.max()),low=float(frame.low.min()),close=float(closing.close.iloc[-1]))
    result['daily_OHLC_differences']={k:observed[k]-reference[k] for k in PRICES}
    anchors={k:bool(np.isfinite(observed[k]) and abs(observed[k]-reference[k])<=TICK+1e-6) for k in PRICES}
    result['raw_daily_price_anchors']=anchors
    # The native 09:30 point has no established continuous-bar semantics. A
    # differing auction/open point does not invalidate independently matching
    # daily high, low and close; it remains native and cannot be matched.
    if not (anchors['close'] and (anchors['open'] or (anchors['high'] and anchors['low']))):
        result['reason']='native_open_close_or_high_low_close_not_supported_as_raw_yuan; no close-ratio repair';return result
    total=float(frame.volume_native.sum());candidates=[]
    for unit in (1,100):
        tolerance=len(frame)*unit+abs(float(np.spacing(np.float32(reference['volume']))))
        if abs(total*unit-reference['volume'])<=tolerance:candidates.append(unit)
    positive=frame.loc[frame.volume_native.gt(0)&frame.amount_native.gt(0)&frame.close.gt(0)]
    median_candidates=[]
    if len(positive):
        lower=float((positive.amount_native/((positive.volume_native+1)*reference['high'])).median())
        upper=float((positive.amount_native/((positive.volume_native-1).clip(lower=1e-12)*reference['low'])).median())
        median_candidates=[u for u in (1,100) if lower-1e-6<=u<=upper+1e-6]
        result['median_native_amount_volume_price_scale']=float((positive.amount_native/positive.volume_native/positive.close).median())
        result['unit_interval_from_positive_bars_and_day_price_envelope']=[lower,upper]
    unit=None;unit_basis=None
    if len(candidates)==1 and (not median_candidates or candidates[0] in median_candidates):
        unit=candidates[0];unit_basis='independent_day_volume_with_native_rounding_bound'
    elif not candidates and len(median_candidates)==1:
        unit=median_candidates[0];unit_basis='positive_bar_amount_volume_day_price_envelope; day-total discrepancy retained'
    if unit is None:
        result.update(status='native_quantity_scale_unresolved',reason='day-volume and native amount/price evidence do not establish one scale',
                      day_volume_scale_candidates=candidates,bar_scale_candidates=median_candidates);return result
    checked=valid_bars(frame,reference,unit)
    result.update(status='comparable_raw_window' if checked.input_valid.any() else 'no_usable_regular_rows',
        shares_per_native_unit=unit,quantity_basis=unit_basis,amount_unit='yuan; existing source-family evidence and per-window amount/volume checks',
        volume_precision='integer_native_quantity_rounding_retained',
        daily_volume_difference_shares=total*unit-reference['volume'],
        daily_amount_difference_yuan=float(frame.amount_native.sum()-reference['amount']) if np.isfinite(reference.get('amount',np.nan)) else None,
        usable_regular_rows=int(checked.input_valid.sum()),
        exclusion_counts=dict(Counter(reason for value in checked.match_exclusion if value for reason in value.split(';'))),
        price_basis='native_CSV_raw_yuan_empirically_supported_for_this_window',
        reference=reference)
    return result


@lru_cache(maxsize=2)
def _validation(path,modified,size):
    data=json.loads(Path(path).read_text('utf8'));grouped=defaultdict(list)
    for row in data['windows']:grouped[row['symbol']].append(row)
    return grouped


def read_cross_scoring_window(symbol,start,end,as_of=None):
    symbol=symbol_id(symbol);lo,hi=_window(start,end)
    result=dict(frame=pd.DataFrame(),unconverted=pd.DataFrame(),sources=[],gaps=[])
    if not VALIDATION.exists():return result
    cutoff=pd.Timestamp(as_of) if as_of is not None else None
    if cutoff is not None and cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    stat=VALIDATION.stat();entries=_validation(str(VALIDATION),stat.st_mtime_ns,stat.st_size).get(symbol,[])
    frames=[];unconverted=[]
    last=(hi-pd.Timedelta(nanoseconds=1)).date().isoformat()
    for entry in entries:
        if not lo.date().isoformat()<=entry['day']<=last:continue
        price_available=cutoff is None or cutoff>=pd.Timestamp(entry['validated_at'])
        if price_available:result['sources'].append(dict(family='cross_2026',**entry))
        else:result['sources'].append(dict(family='cross_2026',symbol=symbol,day=entry['day'],
            source_archive=entry.get('source_archive'),source_member=entry.get('source_member'),
            extracted_at=entry.get('extracted_at'),validated_at=entry['validated_at'],status='raw_price_check_not_available_at_cutoff'))
        if entry['material_status']!='available_native_unverified':
            result['gaps'].append(dict(family='cross_2026',day=entry['day'],reason=entry['material_status']));continue
        if cutoff is not None and cutoff<pd.Timestamp(entry['extracted_at']):
            result['gaps'].append(dict(family='cross_2026',day=entry['day'],reason='not_available_at_cutoff',observed_at=entry['extracted_at']));continue
        if entry['status']=='material_validation_failed':
            result['gaps'].append(dict(family='cross_2026',day=entry['day'],reason=entry['reason']));continue
        material=dict(entry,status=entry['material_status'])
        frame=native_material(material)
        supported=entry['status']=='comparable_raw_window' and price_available
        if supported:
            frame=valid_bars(frame,entry['reference'],entry['shares_per_native_unit'])
            frame['observed_at']=entry['validated_at'];frame['source_price_basis']=entry['price_basis']
            frames.append(frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)])
        else:
            unconverted.append(frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)])
            result['gaps'].append(dict(family='cross_2026',day=entry['day'],reason=entry['status'] if cutoff is None or cutoff>=pd.Timestamp(entry['validated_at']) else 'raw_price_check_not_available_at_cutoff'))
    if frames:result['frame']=pd.concat(frames,ignore_index=True).sort_values('timestamp')
    if unconverted:result['unconverted']=pd.concat(unconverted,ignore_index=True).sort_values('timestamp')
    return result


def _comparison(frame,reference,unit):
    regular=frame.loc[frame.timestamp.dt.strftime('%H:%M').ne('09:30')]
    aggregate=regular.set_index('timestamp').resample('5min',closed='right',label='right').agg(
        open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),bars=('code','count'))
    aggregate=aggregate.loc[aggregate.bars.eq(5)].reset_index()
    joined=aggregate.merge(reference,on='timestamp',suffixes=('_csv','_bs'))
    if joined.empty:return dict(common_complete_5m=0)
    delta={k:(joined[k+'_csv']-joined[k+'_bs']).abs() for k in PRICES}
    return dict(common_complete_5m=len(joined),price_disagreement_5m=int(pd.DataFrame(delta).gt(1e-7).any(axis=1).sum()),
                max_price_delta_yuan={k:float(v.max()) for k,v in delta.items()},
                comparison_scope='diagnostic only; original 1m retained, no 5m expansion or all-prices-equal gate')


def build_validation():
    if VALIDATION.exists():raise FileExistsError('Inspect/reuse the original validation before another build')
    from .baostock_view import read_baostock_window
    from .scoring_view import _references
    from .daily_history import BUNDLE
    index_body=INDEX.read_bytes();index=pd.read_csv(INDEX).astype(object).where(lambda x:pd.notna(x),None)
    prior_path=HERE/'benchmark-20x20-20261106/result.json';prior=json.loads(prior_path.read_text('utf8'))
    previous={(r['symbol'],r['day']):r for r in prior['records']}
    started=datetime.now(TZ).isoformat();z=np.load(BUNDLE,allow_pickle=False)
    dates={str(x):t for t,x in enumerate(z['days'])};symbols={str(x):j for j,x in enumerate(z['symbols'])}
    fields={k:z[k] for k in (*PRICES,'factor','volume','amount')};windows=[];count=0
    for symbol,group in index.groupby('symbol',sort=True):
        available=group.loc[group.status.eq('available_native_unverified')]
        references=[]
        if len(available):
            for path in _references(symbol,None):
                packet=read_baostock_window(symbol,available.day.min(),available.day.max(),reference_path=path)
                if len(packet['frame']):references.append((packet['frame'],dict(path=str(path),received_at=packet['upstream_received_at'],identity=packet['sources'])))
        for entry in group.to_dict('records'):
            row=dict(entry,material_status=entry['status'])
            if entry['status']!='available_native_unverified':
                row['status']=entry['status'];windows.append(row);continue
            try:
                frame=native_material(entry);t,j=dates.get(entry['day']),symbols.get(symbol)
                ref=None
                if t is not None and j is not None:
                    factor=float(fields['factor'][t,j])
                    if np.isfinite(factor) and factor>0:
                        ref={k:float(fields[k][t,j])/(factor if k in PRICES else 1) for k in (*PRICES,'volume','amount')}
                row.update(assess(frame,ref));old=previous.get((symbol,entry['day']))
                if old and old['source_member_sha256']==entry['member_sha256']:
                    row['prior_comparison_reused']=dict(path=str(prior_path),reference_path=old['reference_path'],
                        matched_bars=old['matched_bars'],exact_price_cells=old['exact_price_cells'],max_price_delta=old['max_price_delta'],
                        source_member_sha256=old['source_member_sha256'])
                elif row['status']=='comparable_raw_window':
                    for reference,metadata in references:
                        day_frame=reference.loc[reference.timestamp.dt.date.astype(str).eq(entry['day'])]
                        if len(day_frame):
                            row['existing_baostock_comparison']=dict(**metadata,**_comparison(frame,day_frame,row['shares_per_native_unit']));break
            except Exception as error:
                row.update(status='material_validation_failed',reason=repr(error),usable_regular_rows=0)
            windows.append(row);count+=1
            if count%250==0:print('candidate_material_checks',count,'/',int(index.status.eq('available_native_unverified').sum()),flush=True)
    finished=datetime.now(TZ).isoformat()
    for row in windows:row['validated_at']=finished
    summary=dict(requested_stock_days=len(index),material_stock_days=int(index.status.eq('available_native_unverified').sum()),
        comparable_stock_days=sum(r['status']=='comparable_raw_window' for r in windows),
        comparable_native_rows=sum(int(r['native_rows']) for r in windows if r['status']=='comparable_raw_window'),
        usable_regular_1m_rows=sum(r.get('usable_regular_rows',0) for r in windows),statuses=dict(Counter(r['status'] for r in windows)),
        units=dict(Counter(str(r.get('shares_per_native_unit')) for r in windows if r['status']=='comparable_raw_window')),
        prior_comparisons_reused=sum('prior_comparison_reused' in r for r in windows),
        new_existing_reference_comparisons=sum('existing_baostock_comparison' in r for r in windows),
        exclusion_counts=dict(sum((Counter(r.get('exclusion_counts',{})) for r in windows),Counter())))
    output=dict(started_at=started,formed_at=finished,index_path=str(INDEX),index_sha256=sha256(index_body).hexdigest(),
        daily_reference=str(BUNDLE),daily_reference_sha256=sha256(BUNDLE.read_bytes()).hexdigest(),
        previous_comparison=str(prior_path),previous_comparison_sha256=sha256(prior_path.read_bytes()).hexdigest(),
        summary=summary,windows=windows,execution_certificate_issued=False,models=0,network_requests=0,return_exam_runs=0)
    output=_json_values(output)
    VALIDATION.write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    (ROOT/'price-basis-summary.json').write_text(json.dumps({k:v for k,v in output.items() if k!='windows'},ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return output


if __name__=='__main__':build_validation()
