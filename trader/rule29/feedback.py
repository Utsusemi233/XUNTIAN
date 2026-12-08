"""Appendix V: nine closed-session style feedback observations, not an account.

Daily outcomes are dated by realization day. Real receipt/publication clocks
remain separate. Missing intraday events never become zero or closing proxies.
"""
from datetime import datetime,timedelta
from pathlib import Path
import argparse
import hashlib
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
OUT=HERE/'style_feedback'
DEFINITIONS=HERE/'feedback_definitions.json'
sys.path.insert(0,str(WORK/'tournament'))
sys.path.insert(0,str(HERE))
from market import Market,_active,_limits
try:
    from .observation import TZ,aware,file_time,source_info,atomic_json,clean
    from .engine import crossed_limit
except ImportError:
    from observation import TZ,aware,file_time,source_info,atomic_json,clean
    from engine import crossed_limit


def definitions():
    raw=DEFINITIONS.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()


def mean_cell(values,cohort_count,cohort_day,status='observed_daily'):
    values=pd.Series(values,dtype=float);values=values[np.isfinite(values)]
    return dict(value=float(values.mean()) if len(values) else None,sample_count=len(values),
        cohort_count=int(cohort_count),missing_count=int(cohort_count)-len(values),cohort_day=cohort_day,
        status=status if len(values) else 'no_observed_eligible_cohort',unit='fraction')


def count_cell(value,unknown,day):
    return dict(value=int(value),sample_count=int(value),unknown_count=int(unknown),cohort_day=day,
        status='observed_daily_partial_unknown_classification' if unknown else 'observed_daily',unit='stocks')


def crossed_reference(frame,reference):
    """A fixed pre-session reference; never selected with later closing gains."""
    reference=reference.reindex(frame.index)
    tick=frame.factor.abs()*.01
    active=_active(frame)&frame.factor.gt(0)
    sealed=(frame.low-frame.upper).abs().le(tick*.51)&(frame.high-frame.upper).abs().le(tick*.51)
    return active&reference.gt(0)&frame.low.le(reference-tick+tick*1e-7)&frame.high.ge(reference-tick*1e-7)&~sealed


def compute(frames,days,breaks=None):
    """Pure dated computation; returns rows and source-cohort identities."""
    breaks=breaks or {};rows=[];details={};prior=None;prior_day=None;up_prior=None
    setups_prior=None;tail_prior=None;reference_prior=None;closes=[]
    for day in days:
        f=frames(day);active=_active(f);up=_limits(f)
        height=f.board_height;first=up&height.eq(1)
        down=active&f.lower.gt(0)&(f['close']-f.lower).abs().le(f.factor.abs()*.0051)
        cell={}
        cell['first_board_count']=count_cell(first.sum(),(up&(height.lt(0)|height.isna())).sum(),day)
        cell['limit_down_count']=count_cell(down.sum(),(active&~f.lower.gt(0)).sum(),day)
        broken=breaks.get(day)
        cell['broken_board_rate']=dict(value=broken['value'] if broken else None,
            sample_count=None,broken_count=broken.get('broken_count') if broken else None,
            denominator_status='not_reported; PBS is the numerator',cohort_day=day,unit='fraction',
            status='supplier_reported_post_close' if broken else 'missing_verified_event_source',
            source=broken['source'] if broken else None)
        cell['floor_rebound_success_rate']=dict(value=None,sample_count=None,cohort_day=day,unit='fraction',
            status='requires_genuine_source_minute_event_and_complete_cohort; synthetic_OHLC_not_a_path')
        if prior is not None:
            today=f.reindex(prior.index);observed=_active(today)&today.prev_close.gt(0)
            premium=today['close']/today.prev_close-1
            cell['yesterday_limit_premium']=mean_cell(premium[up_prior&observed],up_prior.sum(),prior_day)
            multi=up_prior&prior.board_height.ge(2);known=_active(today)&today.upper.gt(0)
            cell['multiboard_promotion_rate']=mean_cell(_limits(today)[multi&known].astype(float),multi.sum(),prior_day)
            unresolved=int((up_prior&(prior.board_height.lt(0)|prior.board_height.isna())).sum())
            cell['multiboard_promotion_rate']['prior_board_classification_unknown']=unresolved
            if unresolved:cell['multiboard_promotion_rate']['status']='observed_known_multiboard_subset; prior_board_classification_partial'
            previous_first=up_prior&prior.board_height.eq(1)
            cell['first_board_next_premium']=mean_cell(premium[previous_first&observed],previous_first.sum(),prior_day)
            cell['first_board_next_premium']['prior_board_classification_unknown']=unresolved
            if unresolved:cell['first_board_next_premium']['status']='observed_known_firstboard_subset; prior_board_classification_partial'
            price_known=_active(today)&today['close'].gt(0)
            ma_return=today['close']/reference_prior-1
            cell['strong_ma5_next_return']=mean_cell(ma_return[setups_prior&price_known],setups_prior.sum(),prior_day,
                'daily_fixed_MA5_limit_mark_feedback_not_certified_fill')
            amplitude=today.high/prior['close']-1
            cell['tail_next_high_amplitude']=mean_cell(amplitude[tail_prior&price_known],tail_prior.sum(),prior_day,
                'daily_close_reference_next_high_opportunity_not_realized_return')
        else:
            for key in ('yesterday_limit_premium','multiboard_promotion_rate','first_board_next_premium',
                        'strong_ma5_next_return','tail_next_high_amplitude'):
                cell[key]=mean_cell([],0,None)
        if len(closes)>=5:
            history=pd.concat(closes[-5:],axis=1).reindex(f.index)
            ma=history.mean(axis=1).where(history.notna().all(axis=1)&history.gt(0).all(axis=1))
            reference=(ma/f.factor).round(2)*f.factor
        else:reference=pd.Series(np.nan,index=f.index)
        strong=up_prior.reindex(f.index,fill_value=False) if up_prior is not None else pd.Series(False,index=f.index)
        setups=strong&crossed_reference(f,reference)
        # The reference is known before s. No later reclaim/winner filter is used.
        tail=crossed_reference(f,f['close'])&~up
        details[day]=dict(ma5_candidates=[dict(symbol=s,reference_raw=float(reference[s]/f.loc[s,'factor'])) for s in f.index[setups]],
            tail_daily_reference_count=int(tail.sum()),strong_proxy='prior-session closing limit-up')
        rows.append(dict(day=day,market_closed_at=day+'T15:00:00+08:00',cells=clean(cell)))
        closes.append(f['close'].copy());closes=closes[-5:]
        prior=f;prior_day=day;up_prior=up;setups_prior=setups;tail_prior=tail;reference_prior=reference
    return rows,details


def read_breaks(cutoff,through):
    sys.path.insert(0,str(WORK/'trader/data/kpl'))
    import collector
    output={};sources={}
    for folder in sorted(collector.SNAPSHOTS.iterdir()):
        if not folder.is_dir() or folder.name>through or not list((folder/'kpl').glob('*/break_history_*.json')):continue
        packet=collector.read_snapshot(folder.name,'break_history',as_of=cutoff.isoformat())
        if not packet:continue
        path=Path(packet['source_path']);meta=json.loads(path.read_text('utf8'))
        entries=[e for e in meta['entries'] if e.get('kind')=='break_history' and e.get('status')=='ok']
        source=source_info(path,entries,cutoff)
        if source is None:continue
        identity='KPL_ZhangTingPoBan_'+folder.name;sources[identity]=source
        for page in packet['pages']:
            for item in page.get('info',[]):
                day=item['Day']
                if day>through:continue
                rate=float(item['TZB'])/100
                if not 0<=rate<=1:raise ValueError('Supplier broken-board percentage outside its unit')
                old=output.get(day)
                if old and old['available_at']>=source['available_at']:continue
                output[day]=dict(value=rate,broken_count=int(item['PBS']),source=identity,available_at=source['available_at'])
    return output,sources


def market_sources(market,days,cutoff):
    path=WORK/'handoff/claude/daily_ohlc.npz'
    if file_time(path)>cutoff:raise ValueError('Native daily bundle not yet locally available')
    sources={'daily_native':dict(path=str(path),available_at=file_time(path).isoformat(),
        scope='retrospective local bundle; no vintage local availability claim')}
    for day in days:
        if day not in market._obs:continue
        path,batch=market._obs[day];ready=max(aware(batch['observed_at']),file_time(path))
        if ready>cutoff:raise ValueError('Closing observation not available at cutoff')
        sources['daily_close_'+day]=dict(path=str(path),available_at=ready.isoformat(),observed_at=batch['observed_at'])
    return sources


def compact(packet):
    return dict(day=packet['day'],values={key:cell['value'] for key,cell in packet['cells'].items()},
        n={key:cell.get('sample_count') for key,cell in packet['cells'].items() if cell['unit']=='fraction'},
        signal_day=packet.get('signal_day'),
        cohort_rule='premium/MA5/tail: signal_day; counts/broken/floor: day',
        metric_kind=dict(strong_ma5_next_return='prior-limit-up proxy, fixed prior MA5, daily price feedback',
            tail_next_high_amplitude='closing reference to next high opportunity, not realized profit',
            first_board_count='confirmed first boards; unresolved height is separately reported',
            broken_board_rate='supplier reported rate; denominator unknown'),
        unknown_classification={key:cell['unknown_count'] for key,cell in packet['cells'].items() if cell.get('unknown_count',0)},
        broken_count=packet['cells']['broken_board_rate'].get('broken_count'),
        missing={key:cell['status'] for key,cell in packet['cells'].items() if cell['value'] is None},
        floor_coverage={k:packet['cells']['floor_rebound_success_rate'].get(k) for k in ('cohort_count','source_readable_count','complete_path_count','missing_count')},
        reaction_feedback=packet.get('reaction_feedback'),
        units='fractions except first_board_count/limit_down_count; high amplitude is opportunity, not realized profit',
        available_at=packet['available_at'],scope='post-close descriptive feedback; daily proxies are not executions')


def floor_history_lookup(cutoff,out=OUT):
    path=Path(out)/'floor-history/by-day.parquet'
    if not path.exists() or file_time(path)>cutoff:return {}
    f=pd.read_parquet(path)
    return {r.day:dict(floor=json.loads(r.floor_cell_json),reaction=json.loads(r.reaction_cell_json)) for r in f.itertuples()}


def _history_row(row,generated,digest):
    item=dict(day=row['day'],market_closed_at=row['market_closed_at'],local_available_at=generated,definition_sha256=digest)
    for key,c in row['cells'].items():
        item[key]=c['value'];item[key+'__n']=c.get('sample_count');item[key+'__status']=c['status']
        item[key+'__cohort_day']=c.get('cohort_day')
        for extra in ('cohort_count','missing_count','unknown_count','prior_board_classification_unknown','broken_count','source'):
            if extra in c:item[key+'__'+extra]=c[extra]
    if row.get('reaction_feedback'):
        c=row['reaction_feedback'];key='floor_rebound_t1_price_return'
        item[key]=c['value'];item[key+'__n']=c['sample_count'];item[key+'__cohort_day']=c['cohort_day'];item[key+'__status']=c['status']
    return item


def _update_daily_history(output,row,generated,digest,cutoff):
    """Append or refresh the current session without rebuilding earlier sessions."""
    output=Path(output);path=output/'by_day.parquet';item=_history_row(row,generated,digest)
    if path.exists():
        table=pd.read_parquet(path)
        if len(table):
            newest=table.day.max()
            if item['day']<newest:return None
            same=table.loc[table.day.eq(item['day'])]
            if len(same) and any(aware(v)>cutoff for v in same.local_available_at.dropna()):return None
        table=pd.concat([table.loc[~table.day.eq(item['day'])],pd.DataFrame([item])],ignore_index=True)
    else:table=pd.DataFrame([item])
    table=table.sort_values('day').reset_index(drop=True)
    table.to_parquet(path,index=False);table.to_csv(output/'by_day.csv',index=False,encoding='utf-8-sig')
    return table


def build(day=None,as_of=None,history=False,out=OUT):
    cutoff=aware(as_of) if as_of else datetime.now(TZ)
    spec,digest=definitions()
    if file_time(DEFINITIONS)>cutoff:raise ValueError('Frozen event definitions not available at cutoff')
    market=Market(mode='forward',as_of=cutoff)
    observed=sorted(set(market.days)|set(market._obs))
    available=[d for d in observed if d>='2020-01-01' and d<=cutoff.date().isoformat() and market.ready(d)]
    target=day or available[-1]
    if target not in available:raise ValueError('Feedback requires an actually closed and archived market session')
    days=[d for d in available if d<=target]
    if not history:days=days[-8:]
    breaks,break_sources=read_breaks(cutoff,target)
    def frame(d):return market._historical_frame(d) if d in market._dates and d not in market._obs else market.frame(d)
    rows,details=compute(frame,days,breaks)
    floors=floor_history_lookup(cutoff,out)
    for row in rows:
        if row['day'] in floors:
            row['cells']['floor_rebound_success_rate']=floors[row['day']]['floor']
            row['reaction_feedback']=floors[row['day']]['reaction']
    sources=market_sources(market,days,cutoff);sources.update(break_sources)
    sources['definitions']=dict(path=str(DEFINITIONS),sha256=digest,available_at=file_time(DEFINITIONS).isoformat())
    generated=datetime.now(TZ).isoformat();row=rows[-1]
    packet=dict(kind='rule29-style-feedback-v1',**row,signal_day=days[-2] if len(days)>1 else None,
        definition_sha256=digest,source_cutoff=cutoff.isoformat(),generated_at=generated,available_at=generated,
        sources=sources,daily_signal_cohort=details.get(days[-2],{}) if len(days)>1 else {},
        minute_assessment=None,model_calls=0,account_writes=False,return_exam_runs=0,
        replaces='16-cell environment description; not a new state grid',
        missing_scope='floor events require source-minute paths; unqualified U/Z archives are not used')
    output=Path(out);output.mkdir(parents=True,exist_ok=True)
    atomic_json(output/'latest.json',packet)
    atomic_json(output/'latest-input.json',compact(packet))
    labels={x['key']:x['label'] for x in spec['columns']}
    titles=['交易日']+[labels[x['key']] for x in spec['columns']]
    values=[target]
    for item in spec['columns']:
        cell=packet['cells'][item['key']];v=cell['value']
        display='缺项' if v is None else str(v) if cell['unit']=='stocks' else f'{v:.2%}'
        if cell.get('unknown_count',0):display+=f'（另{cell["unknown_count"]}未判）'
        values.append(display)
    markdown='九列按结果实现日记录；次日反馈均来自前一交易日信号，缺少的盘中事件不按零计。\n\n'
    markdown+='| '+' | '.join(titles)+' |\n| '+' | '.join(['---']*len(titles))+' |\n| '+' | '.join(values)+' |\n'
    markdown+='\n收盘参考和冲高幅度是价格反馈，不代表可成交净收益；当前缺地板翘板事件，次日结果未成熟时不进入前夜输入。\n'
    (output/'最新一行.md').write_text(markdown,encoding='utf8')
    if history:
        flat=[_history_row(r,generated,digest) for r in rows]
        table=pd.DataFrame(flat)
        table.to_parquet(output/'by_day.parquet',index=False)
        table.to_csv(output/'by_day.csv',index=False,encoding='utf-8-sig')
        atomic_json(output/'history.json',dict(kind=packet['kind'],rows=len(rows),first_day=days[0],last_day=target,
            available_at=generated,definition_sha256=digest,sources=sources,
            observed_counts={k:int(table[k].notna().sum()) for k in labels},
            model_calls=0,account_writes=False,return_exam_runs=0))
    else:
        table=_update_daily_history(output,row,generated,digest,cutoff)
        history_path=output/'history.json'
        if table is not None and history_path.exists():
            history_packet=json.loads(history_path.read_text('utf8'))
            history_packet.update(rows=len(table),first_day=table.day.iloc[0],last_day=table.day.iloc[-1],available_at=generated)
            history_packet['observed_counts']={k:int(table[k].notna().sum()) for k in labels}
            if 'floor_rebound_t1_price_return' in table:
                history_packet['supporting_feedback_counts']=dict(floor_rebound_t1_price_return=int(table.floor_rebound_t1_price_return.notna().sum()))
            history_packet['sources'].update(sources)
            atomic_json(history_path,history_packet)
    print(json.dumps(dict(path=str(output/'latest.json'),**compact(packet)),ensure_ascii=False),flush=True)
    return packet


def read_latest(as_of,out=OUT,compact_input=True):
    path=Path(out)/'latest.json'
    if not path.exists():return None
    packet=json.loads(path.read_text('utf8'));ready=max(aware(packet['available_at']),file_time(path))
    if ready>aware(as_of):return None
    if packet['day']>aware(as_of).date().isoformat():return None
    packet['available_at']=ready.isoformat()
    minutes=Path(out)/'latest-minute.json'
    if not compact_input and minutes.exists():
        extra=json.loads(minutes.read_text('utf8'))
        if extra['day']==packet['day'] and max(aware(extra['available_at']),file_time(minutes))<=aware(as_of):
            packet['minute_assessment']=extra
    return compact(packet) if compact_input else packet


def read_scoring_input(trade_day,as_of=None,out=OUT):
    """Read the latest earlier session's feedback for a scoring decision."""
    trade_day=datetime.strptime(str(trade_day),'%Y-%m-%d').date().isoformat()
    cutoff=aware(as_of) if as_of else datetime.now(TZ)
    keys=[item['key'] for item in definitions()[0]['columns']]
    training=Path(out)/'评分逐日输入.csv'
    if training.exists() and file_time(training)<=cutoff:
        sliced=pd.read_csv(training,dtype={'trade_day':str,'feedback_day':str})
        selected=sliced.loc[sliced.trade_day.eq(trade_day)]
        if len(selected):
            if len(selected)!=1:raise ValueError('Duplicate training feedback day')
            row=selected.iloc[0]
            if not isinstance(row.feedback_day,str) or row.feedback_day>=trade_day:
                raise ValueError('Training feedback must precede its decision day')
            def saved(name):
                v=row.get(name)
                return None if v is None or pd.isna(v) else v
            return clean(dict(trade_day=trade_day,feedback_day=row.feedback_day,
                available_at=file_time(training).isoformat(),values={k:saved(k) for k in keys},
                n={k:saved(k+'__n') for k in keys},source=str(training)))
    path=Path(out)/'by_day.parquet'
    if not path.exists() or file_time(path)>cutoff:return None
    table=pd.read_parquet(path)
    table=table.loc[table.day.lt(trade_day)&table.day.le(cutoff.date().isoformat())].sort_values('day')
    if table.empty:return None
    row=table.iloc[-1]
    available=max(aware(row['local_available_at']),file_time(path))
    if available>cutoff or aware(row['market_closed_at'])>cutoff:return None
    def value(name):
        v=row.get(name)
        return None if v is None or pd.isna(v) else v
    return clean(dict(trade_day=trade_day,feedback_day=row['day'],available_at=available.isoformat(),
        values={k:value(k) for k in keys},n={k:value(k+'__n') for k in keys},
        status={k:value(k+'__status') for k in keys},cohort_day={k:value(k+'__cohort_day') for k in keys},
        reaction_feedback=dict(value=value('floor_rebound_t1_price_return'),
            sample_count=value('floor_rebound_t1_price_return__n'),
            cohort_day=value('floor_rebound_t1_price_return__cohort_day')),
        source=str(path)))


def source_floor_event(frame,day,lower):
    """Only a genuine source frame can establish successive observed closes."""
    if frame.empty:return dict(status='no_source_rows')
    required={'bounded_estimate','source_price_basis','input_valid','interval_minutes','timestamp','close','volume_shares'}
    if not required.issubset(frame):return dict(status='not_a_genuine_source_frame')
    f=frame.loc[frame.timestamp.dt.date.astype(str).eq(day)].sort_values('timestamp')
    if f.empty or f.bounded_estimate.any() or f.source_price_basis.str.contains('bound|adverse',case=False).any():
        return dict(status='bounded_or_non_native_path_excluded')
    intervals=f.interval_minutes.unique()
    if len(intervals)!=1:return dict(status='mixed_source_granularity')
    interval=int(intervals[0])
    expected=pd.DatetimeIndex([pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
        for a,b in ((570,690),(780,900)) for m in range(a+interval,b+1,interval)])
    f=f.loc[f.timestamp.isin(expected)]
    price_cols=['open','high','low','close']
    zero=pd.Series(False,index=f.index)
    if set(price_cols).issubset(f):
        valid_quote=np.isfinite(f[price_cols]).all(axis=1)&f[price_cols].gt(0).all(axis=1)
        valid_quote &= f.low.le(f[['open','close']].min(axis=1))&f.high.ge(f[['open','close']].max(axis=1))
        zero=f.volume_shares.eq(0)&valid_quote
    known=f.input_valid&f.volume_shares.gt(0)|zero
    coverage=dict(interval_minutes=interval,observed_rows=len(f),expected_rows=len(expected),known_zero_trade_quote_slots=int(zero.sum()),
        missing_regular_label_count=len(expected.difference(pd.DatetimeIndex(f.timestamp))),invalid_source_bar_count=int((~known).sum()))
    if len(f)!=len(expected) or not pd.DatetimeIndex(f.timestamp).equals(expected) or not known.all():
        return dict(status='incomplete_source_path',**coverage)
    last=f.iloc[-1]
    f=f.loc[f.input_valid&f.volume_shares.gt(0)]
    at_floor=(f['close']-lower).abs().le(.0051)
    if not at_floor.any():return dict(status='observed_no_closed_bar_floor_event',**coverage)
    first=f.loc[at_floor,'timestamp'].iloc[0]
    later=f.loc[f.timestamp.gt(first)]
    success=bool((later['close']>lower+.0051).any() and last['close']>lower+.0051)
    return dict(status='observed_success' if success else 'observed_failure',**coverage,
        first_closed_floor_bar=first.isoformat(),session_last=last.timestamp.isoformat(),success=success,
        scope='source-native sampled closes; no within-bar path inference')


def summarize_floor_cohort(floors):
    """A full-cohort rate requires resolved native paths for every touch."""
    resolved=[];grains={};conflicts=0
    for row in floors:
        observed=[e for e in row['source_events'].values() if e['status'] in ('observed_success','observed_failure','observed_no_closed_bar_floor_event')]
        if not observed:continue
        grain=min(e['interval_minutes'] for e in observed)
        states={e['status'] for e in observed if e['interval_minutes']==grain}
        if len(states)!=1:conflicts+=1;continue
        resolved.append(next(iter(states)));grains[str(grain)]=grains.get(str(grain),0)+1
    events=sum(s in ('observed_success','observed_failure') for s in resolved)
    success=resolved.count('observed_success');rate=success/events if events else None
    return dict(floor_complete_stock_days=len(resolved),floor_unresolved_stock_days=len(floors)-len(resolved),floor_native_source_conflicts=conflicts,
        floor_closed_event_count=events,floor_success_count=success,floor_observed_source_success_rate=rate,
        floor_market_success_rate=rate if len(resolved)==len(floors) else None,floor_native_grain_stock_days=grains,
        floor_missing_reason='no observed closed-floor event denominator' if not events else None if len(resolved)==len(floors) else 'incomplete native source cohort; observed subset rate separately reported')


def assess_minutes(as_of=None,out=OUT):
    """Actual historical scoring consumer; reads local sources, never executes."""
    cutoff=aware(as_of) if as_of else datetime.now(TZ)
    packet=read_latest(cutoff,out,compact_input=False)
    if packet is None:raise ValueError('Publish mature daily feedback before minute assessment')
    sys.path.insert(0,str(WORK))
    from trader.data.sources.local_minutes.scoring_view import read_scoring_window
    market=Market(mode='forward',as_of=cutoff);day=packet['day'];signal=packet['signal_day']
    source_day=market.frame(signal);today=market.frame(day);rows=[]
    for candidate in packet['daily_signal_cohort'].get('ma5_candidates',[]):
        symbol=candidate['symbol'];limit=candidate['reference_raw']
        buy=read_scoring_window(symbol,signal,signal,side='buy',as_of=cutoff,
            decision_at=signal+'T09:15:00+08:00')
        sell=read_scoring_window(symbol,day,day,side='sell',as_of=cutoff,
            decision_at=day+'T09:15:00+08:00')
        b=buy['frame'];s=sell['frame'];matches=[]
        upper=source_day.loc[symbol,'upper']/source_day.loc[symbol,'factor']
        if len(b):
            for r in b.loc[b.can_match&b.volume_shares.gt(0)].itertuples():
                sealed=abs(r.low-upper)<=.0051 and abs(r.high-upper)<=.0051
                if crossed_limit('buy',limit,r.low,r.high,.01,sealed=sealed):matches.append(r)
        last=s.loc[s.can_match&s.timestamp.dt.strftime('%H:%M:%S').eq('15:00:00')] if len(s) else s
        result=None
        if matches and len(last):
            result=float(last.close.iloc[-1]*today.loc[symbol,'factor']/(limit*source_day.loc[symbol,'factor'])-1)
        rows.append(dict(symbol=symbol,signal_day=signal,outcome_day=day,reference_raw=limit,
            buy_status=buy['status'],sell_status=sell['status'],buy_interval=buy['interval_minutes'],sell_interval=sell['interval_minutes'],
            crossed_bound_bars=len(matches),first_bound_cross=matches[0].timestamp.isoformat() if matches else None,
            next_day_closing_bound_available=bool(len(last)),scoring_mark_feedback=result,
            source_frames_preserved=list(buy['source_frames']),buy_sources=buy['sources'],sell_sources=sell['sources'],
            gaps=buy['gaps']+sell['gaps'],execution_qualified=False,
            interpretation='fixed-limit crossing/closing mark on side-specific price bounds; no synthetic path or live fill claim'))
    floor_candidates=today.index[_active(today)&today.lower.gt(0)&(today.low-today.lower).abs().le(today.factor.abs()*.0051)]
    floors=[]
    for symbol in floor_candidates:
        native=read_scoring_window(symbol,day,day,side='buy',as_of=cutoff,decision_at=day+'T09:15:00+08:00')
        lower=float(today.loc[symbol,'lower']/today.loc[symbol,'factor'])
        events={}
        for name,f in native['source_frames'].items():events[name]=source_floor_event(f,day,lower)
        floors.append(dict(symbol=symbol,daily_low_screen_only=True,source_events=events,
            status=native['status'],source_intervals={k:sorted(set(map(int,v.interval_minutes))) for k,v in native['source_frames'].items()},
            gaps=native['gaps'],sources=native['sources'],synthetic_frame_used_for_event=False))
    values=[r['scoring_mark_feedback'] for r in rows if r['scoring_mark_feedback'] is not None]
    generated=datetime.now(TZ).isoformat()
    result=dict(kind='rule29-style-feedback-minute-subsets-v1',day=day,signal_day=signal,available_at=generated,
        source_cutoff=cutoff.isoformat(),ma5_daily_cohort=len(rows),ma5_with_scoring_marks=len(values),
        ma5_scoring_mark_feedback=float(np.mean(values)) if values else None,ma5_rows=clean(rows),
        floor_daily_low_screen=len(floors),floor_rows=clean(floors),
        **summarize_floor_cohort(floors),
        main_daily_row_replaced=False,account_writes=False,return_exam_runs=0,model_calls=0,
        mode='historical_scoring_only; never a live 1m execution input')
    atomic_json(Path(out)/'latest-minute.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('ma5_rows','floor_rows')},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--day');parser.add_argument('--history',action='store_true');parser.add_argument('--minutes',action='store_true');parser.add_argument('--scoring-day')
    args=parser.parse_args()
    if args.scoring_day:print(json.dumps(read_scoring_input(args.scoring_day),ensure_ascii=False))
    elif args.minutes:assess_minutes()
    else:build(args.day,history=args.history)
