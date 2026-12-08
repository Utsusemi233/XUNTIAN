"""Full daily-touch denominator and native floor/T+1 price feedback.

Local research readers only. No collector, portfolio, model or exam.
"""
from concurrent.futures import ThreadPoolExecutor,ProcessPoolExecutor
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import gzip
import io
import argparse
import json
import re
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(HERE.parents[1]))
from feedback import Market,_active,OUT,TZ,source_floor_event,definitions,atomic_json,clean
from entry_training_audit import LocalResearchMinutes,raw_event_frame,fallback_metadata,scoring_frame,INDEX
from entry_events import trigger
from engine import Parameters,BUY_TYPES,exit_intent
from trader.data.sources.local_minutes.scoring_view import read_scoring_window,RAW,FORECAST_RAW,YEAR_SAMPLE

ROOT=OUT/'floor-history'
PARAMETERS=Parameters(startup_confirmation=2,retreat_share_drop=.2,arbitrage_deadline='10:00',grid_source='existing original-p00, fixed before full feedback outcomes')
KEYS=('open','high','low','close','factor','upper','lower')


def daily_frame(m,day):
    return m._historical_frame(day) if day in m._dates and day not in m._obs else m.frame(day)


def enumerate_candidates(cutoff):
    m=Market(mode='forward',as_of=cutoff)
    days=[d for d in sorted(set(m.days)|set(m._obs)) if d>='2020-01-01' and m.ready(d)]
    records=[];f=daily_frame(m,days[0])
    for i,day in enumerate(days):
        next_day=days[i+1] if i+1<len(days) else None
        after=daily_frame(m,next_day) if next_day else None
        hit=_active(f)&f.factor.gt(0)&f.lower.gt(0)&f.low.le(f.lower+f.factor.abs()*.0051)&f.high.ge(f.lower-f.factor.abs()*.0051)
        for symbol,r in f.loc[hit].iterrows():
            q=after.loc[symbol] if after is not None and symbol in after.index else None
            records.append(dict(symbol=symbol,day=day,year=day[:4],band=f'{round(float(r.band)):d}%' if pd.notna(r.band) else 'unknown',
                **{k:float(r[k]) for k in KEYS},next_day=next_day,
                **{'next_'+k:float(q[k]) if q is not None else None for k in KEYS}))
        f=after
    return pd.DataFrame(records),days


def existing_comparable_keys():
    """Inventory existing local reader windows, never fetch or infer prices."""
    from trader.data.sources.local_minutes.execution import REGISTRY
    from trader.data.sources.local_minutes.training_coverage import MANIFEST,OUT as TRAINING
    keys=set();inventory=[]
    for p in (REGISTRY,MANIFEST):
        if p.exists():
            x=json.loads(p.read_text('utf8'));keys.update((r['symbol'],r['day']) for r in x['windows'])
            inventory.append(dict(path=str(p),sha256=sha256(p.read_bytes()).hexdigest()))
    cross=HERE.parents[0]/'data/sources/local_minutes/new_downloads-20261107/feedback-2026-cross/price-basis.json'
    if cross.exists():
        x=json.loads(cross.read_text('utf8'))
        accepted=[r for r in x['windows'] if r['status']=='comparable_raw_window']
        keys.update((r['symbol'],r['day']) for r in accepted)
        inventory.append(dict(path=str(cross),sha256=sha256(cross.read_bytes()).hexdigest(),
            formed_at=x['formed_at'],comparable_windows=len(accepted),
            status_filter='comparable_raw_window'))
    if YEAR_SAMPLE.exists():
        x=json.loads(YEAR_SAMPLE.read_text('utf8'))
        for r in x['sources']:
            f=pd.read_csv(r['sample'],usecols=['timestamp'])
            keys.update((r['symbol'],d) for d in f.timestamp.str[:10].unique())
        inventory.append(dict(path=str(YEAR_SAMPLE),sha256=sha256(YEAR_SAMPLE.read_bytes()).hexdigest()))
    paths=list(RAW.glob('*.json*'))+list(FORECAST_RAW.glob('*.json*'))
    paths+=list((TRAINING/'baostock').glob('*.json'))
    from trader.data.sources.local_minutes.catalog import HERE as MINUTE_HOME
    paths+=list((MINUTE_HOME/'restoration-20x20-2020').glob('*-bars5.json'))
    paths+=list((MINUTE_HOME/'feedback-coverage-20261105-20261106/raw-baostock-5m').glob('*.json*'))
    for p in paths:
        body=gzip.decompress(p.read_bytes()) if p.name.endswith('.gz') else p.read_bytes()
        x=json.loads(body);fields=x.get('fields',[])
        if not {'date','time','close','high','low'}.issubset(fields):continue
        symbol=x.get('symbol')
        if not symbol:
            match=re.match(r'(SH\d{6}|SZ\d{6}|BJ\d{6})',p.name)
            symbol=match.group(0) if match else None
        if not symbol:continue
        dates={r[fields.index('date')] for r in x.get('rows',[])}
        keys.update((symbol,d) for d in dates)
        inventory.append(dict(path=str(p),sha256=sha256(p.read_bytes()).hexdigest(),symbol=symbol,days=len(dates),received_at=x.get('received_at')))
    return keys,inventory


def empty_packet():return dict(frame=pd.DataFrame(),source_frames={},sources=[],gaps=[],interval_minutes=1)


def read_case(reader,record,prefix,cutoff,comparable):
    day=record['day'] if not prefix else record['next_day'];symbol=record['symbol']
    expected={k:record[prefix+k] for k in KEYS}
    native,meta=reader.read(symbol,day,expected)
    packet=read_scoring_window(symbol,day,day,side='buy' if not prefix else 'sell',as_of=cutoff,
        decision_at=day+'T09:15:00+08:00') if (symbol,day) in comparable else empty_packet()
    if native.empty:
        native,name=raw_event_frame(packet)
        meta=fallback_metadata(native,name,packet,meta)
    return native,meta,packet


def scores_for(native,packet,side):
    if native.empty:return pd.DataFrame()
    if len(packet['frame']):return scoring_frame(native,packet,side)
    return native.loc[native.input_valid&native.volume_native.gt(0)].copy()


def morning_exit(native,scores,r,reference):
    if native.empty or scores.empty:return dict(exit_status='missing_next_session_native_price_path')
    day=r['next_day'];gross=round(reference*r['factor']/r['next_factor'],2)
    deadline=pd.Timestamp(day+'T'+PARAMETERS.arbitrage_deadline+':00+08:00')
    quotes=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.le(deadline)&native['close'].gt(gross+.0051)].sort_values('timestamp')
    if len(quotes):
        quote=quotes.iloc[0];stamp=quote.timestamp;limit=round(float(quote['close']),2);event=dict(morning_rise=True)
    else:stamp=deadline;limit=gross;event=dict(morning_rise=False,breakeven_limit=gross)
    intent=exit_intent(dict(buy_type=BUY_TYPES[0],entry_day=r['day'],quantity=100,sellable_quantity=100),
        dict(day=day,timestamp=stamp.isoformat(),holding_session=1,exit_limit=limit,**event),PARAMETERS)
    q=scores.loc[scores.bar_start.ge(stamp)&scores.can_match&scores.volume_native.gt(0)]
    lower=r['next_lower']/r['next_factor']
    sealed=(q.low-lower).abs().le(.0051)&(q.high-lower).abs().le(.0051)
    cross=q.high.ge(limit+.01-.01e-7)&q.low.le(limit+.01e-7)&~sealed
    found=q.loc[cross].iloc[0] if cross.any() and intent['status']=='sell_proposal' else None
    return dict(exit_status='observed_later_sell_price_cross' if found is not None else 'morning_contract_limit_not_observed_crossing',
        exit_signal_at=stamp.isoformat(),exit_reference_raw=limit,exit_first_cross_at=found.timestamp.isoformat() if found is not None else None,
        exit_interval_minutes=int(found.interval_minutes) if found is not None else None,
        exit_reference_gross_price_change=limit*r['next_factor']/(reference*r['factor'])-1 if found is not None else None,
        exit_intent_reason=intent['reason'])


def scan_group(records,cutoff,comparable):
    reader=LocalResearchMinutes(cutoff,date_range=('2020-01-01',cutoff.date().isoformat()))
    rows=[];files={};comparisons=[]
    for r in records:
        native,meta,packet=read_case(reader,r,'',cutoff,comparable)
        row={k:r[k] for k in ('symbol','day','year','band','next_day')}
        row.update(source_status=meta['status'],source_path=meta.get('path'),source_sha256=meta.get('sha256'),
            raw_close_difference=meta.get('daily_raw_close_difference'),source_available_at=meta.get('available_at'),
            source_readable=not native.empty,synthetic_frame_used_for_event=False,execution_qualified=False)
        for key in ('fallback_source','acquired_at','validated_at','source_archive','source_member','cache_path','native_status','annual_source_diagnostic'):
            row['source_'+key]=meta.get(key)
        if meta.get('sha256'):files[meta['path']]=dict(path=meta['path'],sha256=meta['sha256'],available_at=meta['available_at'])
        if native.empty:
            row.update(path_status='missing_comparable_native_path',entry_status='unobserved',exit_status='no_observed_entry')
            rows.append(row);continue
        row['native_interval_minutes']=int(native.interval_minutes.iloc[0]);row['native_rows']=len(native)
        row['native_source_files']=';'.join(sorted(set(native.source_file)))
        floor=source_floor_event(native,r['day'],r['lower']/r['factor'])
        row.update(path_status=floor['status'],floor_success=floor.get('success'),
            complete_path=floor['status'].startswith('observed_'),observed_valid_rows=int(native.input_valid.sum()))
        for key in ('known_zero_trade_quote_slots','missing_regular_label_count','invalid_source_bar_count','expected_rows'):
            row[key]=floor.get(key)
        raw=native.loc[native.input_valid&native.volume_native.gt(0)].sort_values('timestamp')
        at_floor=(raw['close']-r['lower']/r['factor']).abs().le(.0051)
        row['observed_closed_floor']=bool(at_floor.any())
        row['first_observed_floor_at']=raw.loc[at_floor,'timestamp'].iloc[0].isoformat() if at_floor.any() else None
        scores=scores_for(native,packet,'buy')
        plan=dict(card_id='floor_rebound_arbitrage',symbol=r['symbol'],signal_day=r['day'],entry_day=r['day'],active_after=r['day']+'T09:15:00+08:00')
        event=trigger(plan,native,scores,r['upper']/r['factor'],r['lower']/r['factor'])
        row.update(entry_status=event['status'],leave_confirmed_at=event['trigger_at'],entry_reference_raw=event['reference_raw'],
            first_buy_price_cross_at=event['first_cross_at'],entry_interval_minutes=event.get('scoring_interval_minutes'))
        if packet['sources']:comparisons.append(dict(symbol=r['symbol'],day=r['day'],side='buy',sources=packet['sources'],gaps=packet['gaps']))
        if not event['first_cross_at']:row['exit_status']='no_observed_entry'
        elif pd.isna(r['next_day']):row['exit_status']='next_session_not_mature'
        elif not (r['next_close'] and np.isfinite(r['next_close']) and r['next_close']>0):row['exit_status']='missing_next_session_daily_close'
        else:
            row['floor_rebound_t1_price_return']=r['next_close']/(event['reference_raw']*r['factor'])-1
            row['price_feedback_matures_at']=r['next_day']+'T15:00:00+08:00'
            after,after_meta,sell_packet=read_case(reader,r,'next_',cutoff,comparable)
            sell_scores=scores_for(after,sell_packet,'sell')
            row.update(morning_exit(after,sell_scores,r,event['reference_raw']))
            row['next_source_status']=after_meta['status'];row['next_native_source_files']=';'.join(sorted(set(after.source_file))) if len(after) else None
            for key in ('path','sha256','available_at','fallback_source','acquired_at','validated_at','source_archive','source_member','cache_path','native_status','annual_source_diagnostic'):
                row['next_source_'+key]=after_meta.get(key)
            if after_meta.get('sha256'):files[after_meta['path']]=dict(path=after_meta['path'],sha256=after_meta['sha256'],available_at=after_meta['available_at'])
            if sell_packet['sources']:comparisons.append(dict(symbol=r['symbol'],day=r['next_day'],side='sell',sources=sell_packet['sources'],gaps=sell_packet['gaps']))
        rows.append(row)
    return rows,list(files.values()),comparisons


def repair_band_labels():
    mapping={'500%':'5%','1000%':'10%','2000%':'20%','3000%':'30%'}
    changed={}
    for stem in ('daily-touch-candidates','events'):
        f=pd.read_parquet(ROOT/(stem+'.parquet'));before=f.band.value_counts().to_dict()
        f['band']=f.band.replace(mapping)
        f.to_parquet(ROOT/(stem+'.parquet'),index=False);f.to_csv(ROOT/(stem+'.csv'),index=False,encoding='utf-8-sig')
        changed[stem]=dict(before=before,after=f.band.value_counts().to_dict())
    run=json.loads((ROOT/'run.json').read_text('utf8'));run['band_unit_correction']=dict(reason='Market.band is already percentage points; remove extra x100',tables=changed,source_windows_rechecked=0)
    atomic_json(ROOT/'run.json',run)
    return changed


CLOCKS=tuple(f'{m//60:02d}:{m%60:02d}:00' for a,b in ((570,690),(780,900)) for m in range(a+1,b+1))


def _audit_annual_slots(job):
    """Read a source-year once for completeness only; no entry/exit matcher."""
    path,digest,records=job;body=Path(path).read_bytes()
    if sha256(body).hexdigest()!=digest:raise ValueError('Annual input changed since the native event scan')
    f=pd.read_csv(io.BytesIO(body),usecols=['时间','开盘价','收盘价','最高价','最低价','成交量'])
    f=f.drop_duplicates('时间');positions=f.groupby(f['时间'].str[:10],sort=False).indices
    for c in ('开盘价','收盘价','最高价','最低价','成交量'):f[c]=pd.to_numeric(f[c],errors='coerce')
    results=[]
    for r in records:
        g=f.iloc[positions.get(r['day'],[])].copy();g['clock']=g['时间'].str[11:]
        g=g.loc[g.clock.isin(CLOCKS)].sort_values('clock');clocks=list(g.clock)
        prices=g[['开盘价','最高价','最低价','收盘价']].to_numpy(float)
        volume=g['成交量'].to_numpy(float);close=g['收盘价'].to_numpy(float)
        valid=np.isfinite(prices).all(axis=1)&(prices>0).all(axis=1)
        if len(g):valid &= (prices[:,2]<=np.minimum(prices[:,0],prices[:,3]))&(prices[:,1]>=np.maximum(prices[:,0],prices[:,3]))
        positive=np.isfinite(volume)&(volume>0)&valid;zero=np.isfinite(volume)&(volume==0)&valid
        missing=len(set(CLOCKS)-set(clocks));invalid=int((~(positive|zero)).sum())
        complete=clocks==list(CLOCKS) and invalid==0 and int(positive.sum())==int(r['observed_valid_rows'])
        result=dict(symbol=r['symbol'],day=r['day'],complete_path=complete,
            known_zero_trade_quote_slots=int(zero.sum()),missing_regular_label_count=missing,invalid_source_bar_count=invalid,
            observed_valid_rows=int(positive.sum()),expected_rows=240,floor_success=None)
        if not complete:result['path_status']='incomplete_source_path'
        else:
            floor=positive&(np.abs(close-r['lower_raw'])<=.0051)
            if not floor.any():result['path_status']='observed_no_closed_bar_floor_event'
            else:
                first=int(np.flatnonzero(floor)[0]);success=bool((positive[first+1:]&(close[first+1:]>r['lower_raw']+.0051)).any() and close[-1]>r['lower_raw']+.0051)
                result.update(path_status='observed_success' if success else 'observed_failure',floor_success=success)
        results.append(result)
    return results


def repair_zero_trade_completeness():
    """Reclassify source slots; reuse all saved entry/exit/price observations."""
    table=pd.read_parquet(ROOT/'events.parquet');run=json.loads((ROOT/'run.json').read_text('utf8'))
    candidates=pd.read_parquet(ROOT/'daily-touch-candidates.parquet').set_index(['symbol','day'])
    if 'strict_positive_path_status' in table:raise ValueError('Slot repair already applied; reuse its result')
    before=table.drop(columns=['path_status','floor_success','complete_path']).copy()
    table['strict_positive_path_status']=table.path_status;table['strict_positive_complete_path']=table.complete_path
    selected=table.loc[table.source_readable&table.source_status.eq('research_raw_price_window')&table.path_status.eq('incomplete_source_path')]
    jobs=[]
    for path,g in selected.groupby('source_path',sort=True):
        records=[]
        for r in g.itertuples():
            q=candidates.loc[(r.symbol,r.day)]
            records.append(dict(symbol=r.symbol,day=r.day,lower_raw=q.lower/q.factor,observed_valid_rows=r.observed_valid_rows))
        jobs.append((path,g.source_sha256.iloc[0],records))
    audits=[]
    print(f'Completeness repair: {len(selected)} cached case records, {len(jobs)} source-years; no entry/exit/mark recomputation',flush=True)
    with ProcessPoolExecutor(max_workers=4) as pool:
        for i,rows in enumerate(pool.map(_audit_annual_slots,jobs,chunksize=8),1):
            audits.extend(rows)
            if i%1000==0:print(f'slot metadata {i}/{len(jobs)} source-years',flush=True)
    # The small existing raw fallback subset is read through its original API.
    others=table.loc[table.source_readable&~table.source_status.eq('research_raw_price_window')&table.path_status.eq('incomplete_source_path')]
    cutoff=datetime.now(TZ)
    for r in others.itertuples():
        packet=read_scoring_window(r.symbol,r.day,r.day,side='buy',as_of=cutoff,decision_at=r.day+'T09:15:00+08:00')
        native,_=raw_event_frame(packet);q=candidates.loc[(r.symbol,r.day)]
        state=source_floor_event(native,r.day,q.lower/q.factor)
        audits.append(dict(symbol=r.symbol,day=r.day,path_status=state['status'],floor_success=state.get('success'),complete_path=state['status'].startswith('observed_'),
            known_zero_trade_quote_slots=state.get('known_zero_trade_quote_slots'),missing_regular_label_count=state.get('missing_regular_label_count'),invalid_source_bar_count=state.get('invalid_source_bar_count')))
    audit=pd.DataFrame(audits);audit.to_parquet(ROOT/'source-slot-audit.parquet',index=False)
    positions={(r.symbol,r.day):i for i,r in enumerate(table.itertuples())}
    for c in ('known_zero_trade_quote_slots','missing_regular_label_count','invalid_source_bar_count','expected_rows'):
        if c not in table:table[c]=np.nan
    for r in audits:
        i=positions[r['symbol'],r['day']]
        for key,value in r.items():
            if key not in ('symbol','day','observed_valid_rows'):table.at[i,key]=value
    pd.testing.assert_frame_equal(before,table[before.columns],check_dtype=False)
    table.to_parquet(ROOT/'events.parquet',index=False);table.to_csv(ROOT/'events.csv',index=False,encoding='utf-8-sig')
    _,digest=definitions();run['initial_strict_positive_scan']=dict(definition_sha256=run['definition_sha256'],path_status_counts=run['path_status_counts'])
    run.update(definition_sha256=digest,available_at=datetime.now(TZ).isoformat(),path_status_counts=table.path_status.value_counts().to_dict(),
        zero_slot_correction=dict(audited_case_rows=len(audit),source_year_files=len(jobs),entry_exit_price_observations_reused=True,marks_recomputed=0))
    atomic_json(ROOT/'run.json',run)
    print(json.dumps(run['zero_slot_correction'],ensure_ascii=False),flush=True)
    print(json.dumps(run['path_status_counts'],ensure_ascii=False),flush=True)
    return run


def aggregate_and_publish():
    """Overlay these two observations; retain the other eight daily columns."""
    table=pd.read_parquet(ROOT/'events.parquet');run=json.loads((ROOT/'run.json').read_text('utf8'))
    for key in ('complete_path','observed_closed_floor'):
        table[key]=table[key].fillna(False).astype(bool)
    spec,digest=definitions()
    if run['definition_sha256']!=digest:raise ValueError('Definitions changed after this native scan')
    historical=pd.read_parquet(OUT/'by_day.parquet').sort_values('day').reset_index(drop=True)
    old_other=historical.drop(columns=[c for c in historical if c.startswith('floor_rebound')]).copy()
    for suffix in ('__cohort_day','__status'):
        historical['floor_rebound_t1_price_return'+suffix]=pd.Series(None,index=historical.index,dtype=object)
    historical['floor_rebound_t1_price_return']=np.nan
    historical['floor_rebound_t1_price_return__n']=0
    summaries=[];groupings=[];lookup={};days=list(historical.day)
    for year,g in table.groupby('year'):
        for band,b in g.groupby('band'):
            for grain,x in b.groupby('native_interval_minutes',dropna=False):
                events=x.path_status.isin(['observed_success','observed_failure'])
                n=int(events.sum());success=int(x.path_status.eq('observed_success').sum())
                returns=x.floor_rebound_t1_price_return.dropna()
                groupings.append(dict(year=year,band=band,native_interval_minutes=grain,daily_touch_candidates=len(x),
                    source_readable=int(x.source_readable.sum()),complete_paths=int(x.complete_path.fillna(False).sum()),
                    closed_floor_event_count=n,success=success,success_rate=success/n if n else None,
                    observed_buy_price_crosses=int(x.first_buy_price_cross_at.notna().sum()),
                    t1_closing_price_feedback_n=len(returns),t1_closing_price_feedback_mean=float(returns.mean()) if len(returns) else None,
                    observed_sell_price_crosses=int(x.exit_status.eq('observed_later_sell_price_cross').sum())))
    by_signal={d:g for d,g in table.groupby('day')}
    by_result={d:g for d,g in table.loc[table.first_buy_price_cross_at.notna()&table.next_day.notna()].groupby('next_day')}
    for i,day in enumerate(days):
        g=by_signal.get(day,table.iloc[:0]);known=g.path_status.isin(['observed_success','observed_failure'])
        n=int(known.sum());success=int(g.path_status.eq('observed_success').sum());complete=int(g.complete_path.fillna(False).sum())
        floor=dict(value=success/n if n else None,sample_count=n,success_count=success,cohort_count=len(g),
            source_readable_count=int(g.source_readable.sum()),complete_path_count=complete,
            complete_no_floor_event_count=int(g.path_status.eq('observed_no_closed_bar_floor_event').sum()),
            missing_count=len(g)-complete,partial_observed_floor_count=int((g.observed_closed_floor.fillna(False)&~g.complete_path.fillna(False)).sum()),
            cohort_day=day,unit='fraction',status='observed_complete_native_path_subset' if n else 'no_complete_observed_floor_event_denominator',
            scope='rate among complete source-native sampled closed-floor events; all daily touches and unknown paths retained separately')
        q=by_result.get(day,table.iloc[:0]);v=q.floor_rebound_t1_price_return.dropna()
        reaction=dict(value=float(v.mean()) if len(v) else None,sample_count=len(v),cohort_count=len(q),missing_count=len(q)-len(v),
            cohort_day=days[i-1] if i else None,unit='fraction',
            status='matured_next_close_price_proxy_on_observed_fixed_buy_crosses' if len(v) else 'no_matured_observed_reaction_price_cohort',
            sell_price_cross_count=int(q.exit_status.eq('observed_later_sell_price_cross').sum()),
            exit_path_missing_count=int(q.exit_status.eq('missing_next_session_native_price_path').sum()))
        prior=by_signal.get(days[i-1],table.iloc[:0]) if i else table.iloc[:0]
        reaction.update(daily_touch_candidate_count=len(prior),signal_source_readable_count=int(prior.source_readable.sum()),
            source_unobserved_touch_count=int((~prior.source_readable).sum()))
        lookup[day]=dict(floor=floor,reaction=reaction)
        summaries.append(dict(day=day,floor_cell_json=json.dumps(floor,ensure_ascii=False),reaction_cell_json=json.dumps(reaction,ensure_ascii=False),
            floor_rebound_success_rate=floor['value'],floor_rebound_t1_price_return=reaction['value']))
    pd.DataFrame(summaries).to_parquet(ROOT/'by-day.parquet',index=False)
    stratified=pd.DataFrame(groupings)
    stratified.to_csv(ROOT/'year-band-grain.csv',index=False,encoding='utf-8-sig')
    missing=[]
    for r in table.loc[~table.source_readable].itertuples():
        missing.append(dict(symbol=r.symbol,day=r.day,role='floor_event_and_entry',year=r.year,band=r.band,reason=r.source_status,known_source=r.source_path,
            signal_day=r.day,possible_outcome_day=r.next_day))
    for r in table.loc[table.exit_status.eq('missing_next_session_native_price_path')].itertuples():
        missing.append(dict(symbol=r.symbol,day=r.next_day,role='T_plus_one_morning_exit',year=str(r.next_day)[:4],band=r.band,reason=r.next_source_status,known_source=r.next_native_source_files,
            signal_day=r.day,possible_outcome_day=r.next_day))
    gaps=pd.DataFrame(missing).drop_duplicates(['symbol','day','role'])
    previous=days[-2] if len(days)>1 else None
    gaps['priority_latest_signal']=gaps.signal_day.eq(previous)
    gaps=gaps.sort_values(['priority_latest_signal','day','symbol'],ascending=[False,False,True])
    gaps.to_csv(ROOT/'minute-source-gaps.csv',index=False,encoding='utf-8-sig')
    # Known legal zero-trade quotes are complete slots; real missing/invalid slots stay separate.
    table.loc[table.source_readable&~table.complete_path.fillna(False),['symbol','day','band','native_interval_minutes','native_rows','observed_valid_rows','path_status','native_source_files']].to_csv(ROOT/'partial-native-paths.csv',index=False,encoding='utf-8-sig')
    generated=datetime.now(TZ).isoformat()
    for i,r in historical.iterrows():
        floor=lookup[r.day]['floor'];reaction=lookup[r.day]['reaction'];key='floor_rebound_success_rate'
        historical.at[i,key]=floor['value'];historical.at[i,key+'__n']=floor['sample_count'];historical.at[i,key+'__status']=floor['status']
        for name in ('cohort_count','missing_count','source_readable_count','complete_path_count','success_count','partial_observed_floor_count'):
            historical.at[i,key+'__'+name]=floor[name]
        key='floor_rebound_t1_price_return'
        historical.at[i,key]=reaction['value'];historical.at[i,key+'__n']=reaction['sample_count']
        historical.at[i,key+'__cohort_day']=reaction['cohort_day'];historical.at[i,key+'__status']=reaction['status']
    unchanged=[c for c in old_other if c not in ('definition_sha256','local_available_at')]
    pd.testing.assert_frame_equal(old_other[unchanged],historical[unchanged],check_dtype=False)
    historical['definition_sha256']=digest;historical['local_available_at']=generated
    historical.to_parquet(OUT/'by_day.parquet',index=False);historical.to_csv(OUT/'by_day.csv',index=False,encoding='utf-8-sig')
    packet=json.loads((OUT/'latest.json').read_text('utf8'));day=packet['day']
    packet['cells']['floor_rebound_success_rate']=lookup[day]['floor'];packet['reaction_feedback']=lookup[day]['reaction']
    packet.update(definition_sha256=digest,available_at=generated,generated_at=generated,source_cutoff=run['source_cutoff'])
    packet['sources']['floor_history']=dict(path=str(ROOT/'run.json'),available_at=run['available_at'],definition_sha256=digest)
    packet['sources']['definitions']=dict(path=str(HERE/'feedback_definitions.json'),sha256=digest,available_at=generated)
    from feedback import compact
    atomic_json(OUT/'latest.json',packet);atomic_json(OUT/'latest-input.json',compact(packet))
    labels=[x['label'] for x in spec['columns']];values=[]
    for x in spec['columns']:
        c=packet['cells'][x['key']];v=c['value'];text='缺项' if v is None else str(v) if c['unit']=='stocks' else f'{v:.2%}'
        if c.get('unknown_count'):text+=f'（另{c["unknown_count"]}未判）'
        values.append(text)
    (OUT/'最新一行.md').write_text('九列按已成熟结果记录，原生翘板率附全触地分母及覆盖；反核次日收盘价格代理另附。\n\n| 交易日 | '+' | '.join(labels)+' |\n| '+' | '.join(['---']*10)+' |\n| '+day+' | '+' | '.join(values)+' |\n',encoding='utf8')
    h=json.loads((OUT/'history.json').read_text('utf8'));h.update(available_at=generated,definition_sha256=digest)
    h['sources']['floor_history']=packet['sources']['floor_history'];h['observed_counts']['floor_rebound_success_rate']=int(historical.floor_rebound_success_rate.notna().sum())
    h['supporting_feedback_counts']=dict(floor_rebound_t1_price_return=int(historical.floor_rebound_t1_price_return.notna().sum()))
    atomic_json(OUT/'history.json',h)
    result=dict(run,publication_at=generated,source_gap_stock_days=len(gaps[['symbol','day']].drop_duplicates()),
        daily_floor_rate_rows=int(historical.floor_rebound_success_rate.notna().sum()),
        daily_reaction_price_feedback_rows=int(historical.floor_rebound_t1_price_return.notna().sum()),
        overall_complete_floor_events=int(table.path_status.isin(['observed_success','observed_failure']).sum()),
        overall_floor_success=int(table.path_status.eq('observed_success').sum()),other_eight_daily_columns_unchanged=True)
    result['native_cross_source_event_conflicts']=dict(value=None,status='not exhaustively measured; native-event rates use the designated source path, not a claimed cross-source consensus')
    annual=table.source_status.eq('research_raw_price_window')&table.source_readable
    result['native_primary_source_counts']=dict(annual_csv=int(annual.sum()),
        existing_raw_1m_fallback=int((~annual&table.source_readable&table.native_interval_minutes.eq(1)).sum()),
        existing_raw_5m_fallback=int((~annual&table.source_readable&table.native_interval_minutes.eq(5)).sum()))
    atomic_json(ROOT/'summary.json',result)
    text=f"# 全触地候选反核反馈首版\n\n{run['first_day']}—{run['last_day']}共 {len(historical):,} 个交易日、{len(table):,} 个日线触地候选，没有截取成功样例。原价原生分钟可读 {int(table.source_readable.sum()):,} 个；完整合法原生时槽路径 {int(table.complete_path.fillna(False).sum()):,} 个，缺源 {int((~table.source_readable).sum()):,} 个。完整路径的已观察收盘地板事件 {result['overall_complete_floor_events']:,} 个，其中收盘离板成功 {result['overall_floor_success']:,} 个。\n\n"
    text+=f"固定离板报价在后续完整栏被穿过 {int(table.first_buy_price_cross_at.notna().sum()):,} 个；成熟次日收盘价格反馈 {int(table.floor_rebound_t1_price_return.notna().sum()):,} 个，既有早盘退出参考随后被穿过 {int(table.exit_status.eq('observed_later_sell_price_cross').sum()):,} 个。次日收盘反馈保留未穿过早盘卖价时的持有标记，不只统计能卖出的情形；这些是价格代理，不是净策略收益。\n\n"
    text+='| 年份 | 日线涨跌幅制度 | 触地候选 | 原生可读 | 完整路径 | 已观察地板事件 | 收盘离板成功 | 次日价格反馈n | 次日价格均反馈 |\n| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |\n'
    for (year,band),g in table.groupby(['year','band']):
        v=g.floor_rebound_t1_price_return.dropna();mean=f'{v.mean():.2%}' if len(v) else '缺项'
        text+=f"| {year} | {band} | {len(g)} | {int(g.source_readable.sum())} | {int(g.complete_path.fillna(False).sum())} | {int(g.path_status.isin(['observed_success','observed_failure']).sum())} | {int(g.path_status.eq('observed_success').sum())} | {len(v)} | {mean} |\n"
    text+='\n制度直接沿用原日线当日 band（原值已为百分数，已修复额外乘100的标签错误），包含10%、20%及5%/30%等，未另拟合分类阈值。`year-band-grain.csv`另拆1m/5m；不同粒度不互相伪装。缺源清单为`minute-source-gaps.csv`，可读但确缺标签或存在无效栏的路径列在`partial-native-paths.csv`；`source-slot-audit.parquet`区分合法零量报价、真实缺栏和无效OHLC。旧全正量判断保留为`strict_positive_path_status`，已知零量报价栏是无成交时槽，不生成地板事件、穿价或成交。\n\n'
    text+='九列的翘板率分母是完整原生路径中出现收盘地板的事件；全日线触地分母、可读/不完整路径及完整路径无收盘地板均另留。部分可见的地板和离板顺序可支持固定限价价格观察，但没有混进严格完整路径成功率。合成不利价只评分，不能生成事件顺序。年度CSV复用原源家族、具体日原收盘核对及原标签解释，不是全源执行认证；已有可比JQ/原价BaoStock沿既有读口和不利价规则使用。当前原生事件按指定源路径计，多源事件一致性未穷尽核对，冲突数保持未知，不冒称零。\n\n'
    text+='反核次日收盘代理按结果实现日入行，0为字面正负分界。它与原MA5价格反馈共用收盘标记口径；原有早盘冲高/10:00截止卖法另记录意图及后续穿价。J原话没有给出净费口径及未穿价仓位估值，须带读，当前不把代理称为已实现反核利润。\n\n'
    text+='原`反馈阶梯.md/csv`只用当时已成熟的状态，比较之后第1–3交易日信号、再下一日成熟的反馈。按日平均的条件比较不是全部股票机会加权，也不作因果或完整净策略判断。其他八列历史值复用，模型、账户和收益考试均为0。\n'
    (ROOT/'首版覆盖.md').write_text(text,encoding='utf8')
    print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


def update_received_windows(keys,receipt_paths=()):
    """After delivery, consume only candidate/exit windows affected by it."""
    keys=set(keys);cutoff=datetime.now(TZ)
    table=pd.read_parquet(ROOT/'events.parquet')
    candidates=pd.read_parquet(ROOT/'daily-touch-candidates.parquet')
    affected={(r.symbol,r.day) for r in table.itertuples() if (r.symbol,r.day) in keys or
        (pd.notna(r.first_buy_price_cross_at) and (r.symbol,r.next_day) in keys)}
    selected=candidates.loc[[(r.symbol,r.day) in affected for r in candidates.itertuples()]]
    comparable,inventory=existing_comparable_keys();comparable.update(keys)
    rows=[];sources=[];checks=[]
    for _,g in selected.groupby(['symbol','year']):
        batch,files,comparisons=scan_group(g.to_dict('records'),cutoff,comparable)
        rows.extend(batch);sources.extend(files);checks.extend(comparisons)
    retained=table.loc[[(r.symbol,r.day) not in affected for r in table.itertuples()]]
    updated=pd.concat([retained,pd.DataFrame(rows)],ignore_index=True).sort_values(['day','symbol']).reset_index(drop=True)
    if len(updated)!=len(table) or updated[['symbol','day']].duplicated().any():raise ValueError('Received-window update changed the frozen candidate denominator')
    updated.to_parquet(ROOT/'events.parquet',index=False);updated.to_csv(ROOT/'events.csv',index=False,encoding='utf-8-sig')
    run=json.loads((ROOT/'run.json').read_text('utf8'))
    run.setdefault('initial_source_cutoff',run['source_cutoff']);run['source_cutoff']=cutoff.isoformat();run['available_at']=datetime.now(TZ).isoformat()
    if run.get('received_window_update'):
        run.setdefault('prior_received_window_updates',[]).append(run['received_window_update'])
    run.update(source_readable=int(updated.source_readable.sum()),path_status_counts=updated.path_status.value_counts().to_dict(),
        observed_entry_price_crosses=int(updated.first_buy_price_cross_at.notna().sum()),
        matured_t1_close_feedback=int(updated.floor_rebound_t1_price_return.notna().sum()),exit_status_counts=updated.exit_status.value_counts().to_dict(),
        received_window_update=dict(candidate_rows_rechecked=len(selected),original_candidate_rows_reused=len(retained),
            affected_keys=[dict(symbol=s,day=d) for s,d in sorted(affected)],
            receipts=[dict(path=str(p),sha256=sha256(Path(p).read_bytes()).hexdigest()) for p in receipt_paths]))
    atomic_json(ROOT/'run.json',run)
    provenance=json.loads((ROOT/'sources.json').read_text('utf8'))
    if provenance.get('received_window_update'):
        provenance.setdefault('prior_received_window_updates',[]).append(provenance['received_window_update'])
    provenance['received_window_update']=dict(available_at=run['available_at'],annual_source_files=sources,comparisons=clean(checks),inventory=inventory)
    atomic_json(ROOT/'sources.json',provenance)
    print(json.dumps(run['received_window_update'],ensure_ascii=False),flush=True)
    return run


def build():
    ROOT.mkdir(parents=True,exist_ok=True);cutoff=datetime.now(TZ);spec,digest=definitions()
    if 'floor_history' not in spec:raise ValueError('Write observation definitions before computing')
    candidates,days=enumerate_candidates(cutoff)
    candidates.to_parquet(ROOT/'daily-touch-candidates.parquet',index=False)
    candidates.to_csv(ROOT/'daily-touch-candidates.csv',index=False,encoding='utf-8-sig')
    comparable,inventory=existing_comparable_keys()
    groups=[g.to_dict('records') for _,g in candidates.groupby(['symbol','year'],sort=True)]
    atomic_json(ROOT/'run.json',dict(status='running',started_at=cutoff.isoformat(),candidate_rows=len(candidates),annual_groups=len(groups),
        definition_sha256=digest,first_day=days[0],last_day=days[-1],workers=4,model_calls=0,account_runs=0,return_exam_runs=0))
    print(f'Full floor feedback: {len(candidates)} daily touches; {len(groups)} symbol-years; existing comparable keys {len(comparable)}',flush=True)
    rows=[];files={};comparisons=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i,(batch,sources,checks) in enumerate(pool.map(lambda g:scan_group(g,cutoff,comparable),groups),1):
            rows.extend(batch);files.update((x['path'],x) for x in sources);comparisons.extend(checks)
            if i%200==0:print(f'floor progress {i}/{len(groups)} groups; {len(rows)} candidates consumed',flush=True)
    table=pd.DataFrame(rows).sort_values(['day','symbol']).reset_index(drop=True)
    table.to_parquet(ROOT/'events.parquet',index=False)
    table.to_csv(ROOT/'events.csv',index=False,encoding='utf-8-sig')
    atomic_json(ROOT/'sources.json',dict(available_at=datetime.now(TZ).isoformat(),archive_index_path=str(INDEX),archive_index_sha256=sha256(INDEX.read_bytes()).hexdigest(),
        annual_source_files=list(files.values()),existing_comparable_inventory=inventory,comparisons=clean(comparisons)))
    result=dict(status='completed_native_scan',available_at=datetime.now(TZ).isoformat(),source_cutoff=cutoff.isoformat(),definition_sha256=digest,
        candidate_rows=len(candidates),event_rows=len(table),annual_groups=len(groups),first_day=days[0],last_day=days[-1],
        source_readable=int(table.source_readable.sum()),path_status_counts=table.path_status.value_counts().to_dict(),
        observed_entry_price_crosses=int(table.first_buy_price_cross_at.notna().sum()),
        matured_t1_close_feedback=int(table.floor_rebound_t1_price_return.notna().sum()),
        exit_status_counts=table.exit_status.value_counts().to_dict(),model_calls=0,account_runs=0,return_exam_runs=0)
    atomic_json(ROOT/'run.json',result);print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--repair-slots',action='store_true');parser.add_argument('--publish',action='store_true');args=parser.parse_args()
    if args.repair_slots:repair_band_labels();repair_zero_trade_completeness()
    elif args.publish:aggregate_and_publish()
    else:build()
