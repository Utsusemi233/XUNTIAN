"""Closed-session price diagnostics and source-backed abnormal-move distances.

Exchange publication/reset history is a separate input. Missing history never
becomes zero events or a confirmed regulatory distance. No account writes.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import time

import pandas as pd

from ..local_minutes.daily_history import BUNDLE, DailyHistory, number
from .event_history import read_events

TZ=timezone(timedelta(hours=8))
HERE=Path(__file__).resolve().parent
TRADER=HERE.parents[2]
SSE='https://www.sse.com.cn/lawandrules/sselawsrules2025/trade/universal/c/c_20260424_10816492.shtml'
SZSE='https://www.szse.cn/www/lawrules/rule/stock/t20260424_620190.html'
EFFECTIVE='2026-07-06'


def benchmark_for(symbol):
    if symbol.startswith(('SH688','SH689')):return 'SH000688'
    if symbol.startswith(('SZ300','SZ301')):return 'SZ399102'
    if symbol.startswith(('SH600','SH601','SH603','SH605')):return 'SH000002'
    if symbol.startswith(('SZ000','SZ001','SZ002','SZ003')):return 'SZ399107'
    return None


def required_live_benchmarks(symbols):
    return sorted({benchmark_for(s) for s in symbols if benchmark_for(s)})


def _benchmarks(cutoff):
    result={};sources=[]
    for path in sorted((HERE/'evidence/benchmarks').glob('*.json')):
        raw=json.loads(path.read_text('utf-8'))
        if raw.get('error_code')!='0' or pd.Timestamp(raw['received_at'])>cutoff:continue
        sources.append(dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),
                            received_at=raw['received_at'],symbol=raw['symbol'],rows=len(raw['rows'])))
        for values in raw['rows']:
            row=dict(zip(raw['fields'],values));value=number(row.get('close'))
            if value is not None and value>0:
                key=(raw['symbol'],row['date']);old=result.get(key)
                if old is None or pd.Timestamp(raw['received_at'])>=pd.Timestamp(old[1]['received_at']):
                    result[key]=(value,sources[-1])
    return result,sources


def _traded_on(history,symbol,day,cutoff):
    c=history.symbols.get(symbol)
    if c is None:return False
    if day in history.dates:
        t=history.dates[day];close=number(history.field('close')[t,c]);volume=number(history.field('volume')[t,c])
        return close is not None and volume is not None and min(close,volume)>0
    stored=history.forward.get(day)
    if not stored or pd.Timestamp(stored[1]['observed_at'])>cutoff:return False
    q=stored[1].get('quotes',{}).get(symbol,{})
    return (str(q.get('source_time',''))[:8]==day.replace('-','') and
            (number(q.get('close')) or 0)>0 and (number(q.get('volume')) or 0)>0)


def _last_traded_before(history,symbol,day,cutoff):
    return next((d for d in reversed(history.calendar) if d<day and _traded_on(history,symbol,d,cutoff)),None)


def _resumptions(history,day,cutoff):
    path=HERE/'resumptions.json'
    if not path.exists():return {}
    return {r['symbol']:r for r in json.loads(path.read_text('utf-8'))
            if r['resumed_on']<=day and pd.Timestamp(r['observed_at'])<=cutoff and
            _traded_on(history,r['symbol'],r['resumed_on'],cutoff)}


def _stock_return(history,symbol,base,end,cutoff,resume_day=None):
    c=history.symbols.get(symbol);b=history.dates.get(base)
    if c is None or b is None:return None,'missing_normalized_base_close'
    start=number(history.field('close')[b,c])
    if start is None or start<=0:return None,'missing_normalized_base_close'
    if end in history.dates:
        close=number(history.field('close')[history.dates[end],c])
        return (close/start-1,None) if close is not None and close>0 else (None,'missing_normalized_end_close')
    pos=history.calendar.index(end);previous=history.calendar[pos-1]
    if end==resume_day and not _traded_on(history,symbol,previous,cutoff):
        previous=_last_traded_before(history,symbol,end,cutoff)
        if previous is None:return None,'missing_pre_resumption_reference_close'
    prior,reason=_stock_return(history,symbol,base,previous,cutoff,resume_day)
    if prior is None:return None,reason
    stored=history.forward.get(end)
    if not stored:return None,'missing_closed_session_snapshot'
    _,snapshot=stored
    if pd.Timestamp(snapshot['observed_at'])>cutoff:return None,'stock_snapshot_not_available_at_cutoff'
    quote=snapshot.get('quotes',{}).get(symbol,{})
    if str(quote.get('source_time',''))[:8]!=end.replace('-',''):return None,'stale_or_missing_quote_day'
    close,prev=number(quote.get('close')),number(quote.get('prev_close'))
    if close is None or prev is None or min(close,prev)<=0:return None,'missing_exchange_previous_close_reference'
    # Chain the exchange previous-close reference across the final session,
    # rather than inventing the missing day's corporate-action factor.
    return (1+prior)*close/prev-1,None


def _window(history,indices,symbol,benchmark,day,length,cutoff,threshold_up,threshold_down,reset_from=None,resume_day=None):
    end=history.calendar.index(day);first=end-length+1
    if reset_from:
        later=[i for i,d in enumerate(history.calendar) if d>=reset_from]
        if not later:return dict(status='reset_after_calendar')
        first=max(first,later[0])
    if first<=0 or first>end:return dict(status='insufficient_sessions')
    c=history.symbols.get(symbol)
    if c is None:return dict(status='stock_not_in_normalized_bundle')
    for session in history.calendar[first:end+1]:
        if session in history.dates:
            t=history.dates[session];price=number(history.field('close')[t,c]);volume=number(history.field('volume')[t,c])
            if price is None or volume is None or min(price,volume)<=0:
                return dict(status='missing_or_nontraded_stock_session',gap_day=session)
        elif session in history.forward:
            q=history.forward[session][1].get('quotes',{}).get(symbol,{})
            if not q.get('volume') or q.get('seasoned') is False:return dict(status='nontraded_or_unseasoned_snapshot',gap_day=session)
    base=history.calendar[first-1]
    stock_base=base
    if history.calendar[first]==resume_day and not _traded_on(history,symbol,base,cutoff):
        stock_base=_last_traded_before(history,symbol,resume_day,cutoff)
        if stock_base is None:return dict(status='missing_pre_resumption_reference_close')
    stock,reason=_stock_return(history,symbol,stock_base,day,cutoff,resume_day)
    a,b=indices.get((benchmark,base)),indices.get((benchmark,day))
    if stock is None or a is None or b is None:
        return dict(status=reason or 'missing_required_class_index',base_day=base,end_day=day)
    index=b[0]/a[0]-1;deviation=100*(stock-index)
    return dict(status='available',base_day=base,stock_base_reference_day=stock_base,
        first_day=history.calendar[first],end_day=day,
        sessions=end-first+1,stock_return_pct=100*stock,index_return_pct=100*index,deviation_pp=deviation,
        up_threshold_pp=threshold_up,down_threshold_pp=threshold_down,
        up_distance_pp=threshold_up-deviation,down_distance_pp=deviation-threshold_down,
        static_index_up_price_headroom_pct=100*((1+index+threshold_up/100)/(1+stock)-1),
        static_index_down_price_headroom_pct=100*((1+index+threshold_down/100)/(1+stock)-1))


def _within_distance(history,indices,symbol,benchmark,day,length,cutoff,up,down,reset_from,events,resume_day=None):
    if reset_from and reset_from>day:
        return dict(status='awaiting_next_session_after_publication',counter_restarts_on=reset_from)
    end=history.calendar.index(day);first=max(end-length+1,history.calendar.index(reset_from) if reset_from else 0)
    excluded=[x for x in events if x['kind'].startswith('exempt_') and history.calendar[first]<=x['publication_day']<=day]
    if excluded:return dict(status='window_contains_exchange_exempt_session',events=excluded)
    windows=[_window(history,indices,symbol,benchmark,day,n,cutoff,up,down,reset_from,resume_day) for n in range(1,end-first+2)]
    gaps=[x for x in windows if x['status']!='available']
    if gaps:return dict(status='price_history_gap',gaps=gaps)
    return dict(status='source_backed_closed_price_estimate',counter_restarts_on=reset_from,
        windows_checked=len(windows),
        up=min(windows,key=lambda x:x['static_index_up_price_headroom_pct']),
        down=max(windows,key=lambda x:x['static_index_down_price_headroom_pct']),
        index_assumption='current_index_held_constant_for_price_headroom; not a prediction',
        precision='mature float32 normalized stock history plus actual close/previous-close reference')


def read_abnormal_context(symbols,day='2026-11-06',*,as_of=None):
    """Read closed-day context for explicitly requested stocks and ETFs.

    Complete official exchange publication ranges establish observed reset
    dates and event counts. Price-derived distances remain estimates, separate
    from published values. These are not intraday observations.
    """
    now=datetime.now(TZ);cutoff=pd.Timestamp(as_of or now.isoformat())
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    if cutoff>pd.Timestamp(now):raise ValueError('as_of cannot be in the future')
    history=DailyHistory();indices,index_sources=_benchmarks(cutoff);rows=[]
    try:
        if day not in history.calendar:raise ValueError('Requested day is not in the exchange calendar')
        if cutoff<pd.Timestamp(day+'T15:00:00+08:00'):raise ValueError('Closed-session context requires a post-close cutoff')
        day_index=history.calendar.index(day);event_days=history.calendar[max(0,day_index-29):day_index+1]
        publications=read_events(event_days,cutoff)
        resumptions=_resumptions(history,day,cutoff)
        for symbol in sorted(set(symbols)):
            benchmark=benchmark_for(symbol)
            row=dict(symbol=symbol,market_day=day,benchmark=benchmark,
                source_kind='closed_session_context',intraday_recognition_usable=False,
                actual_live_quote_clock=None,official_price_distance=None,same_direction_events_10d=None,
                closed_session_price_distance=None,
                official_reset_history_status='missing',rolling_without_reset_diagnostics=None)
            if benchmark is None:
                row['status']='not_applicable_or_unmapped_instrument';rows.append(row);continue
            row['rules']=dict(effective_from=EFFECTIVE,url=SSE if symbol.startswith('SH') else SZSE)
            row['stock_sources']=[dict(path=str(BUNDLE),price_basis='mature_normalized_close_for_corporate_action_adjusted_interval_return',
                                       historical_first_received_at=None)]
            if day in history.forward:
                path,snapshot=history.forward[day];quote=snapshot.get('quotes',{}).get(symbol,{})
                if pd.Timestamp(snapshot['observed_at'])<=cutoff:
                    row['stock_sources'].append(dict(path=str(path),received_at=snapshot['observed_at'],
                        supplier_time=quote.get('source_time'),price_basis='raw_close_divided_by_exchange_previous_close_reference',
                        close=quote.get('close'),previous_close_reference=quote.get('prev_close'),
                        source_seasoned_flag=quote.get('seasoned')))
                else:row['stock_sources'].append(dict(path=str(path),received_at=snapshot['observed_at'],status='not_available_at_cutoff'))
            if day<EFFECTIVE:
                row['status']='historical_rule_version_not_loaded';rows.append(row);continue
            ordinary=30 if benchmark in ('SH000688','SZ399102') else 20
            terms=[('ordinary',3,ordinary,-ordinary),('severe_10d',10,100,-50),('severe_30d',30,200,-70)]
            row['rolling_without_reset_diagnostics']={name:_window(history,indices,symbol,benchmark,day,n,cutoff,up,down)
                for name,n,up,down in terms}
            row['status']='closed_session_diagnostics'
            row['gaps']=['exchange_publication_and_reset_history_not_yet_loaded',
                         'listing_exemption_and_resumption_state_not_yet_verified']
            board='sse_star' if benchmark=='SH000688' else 'sse_main' if symbol.startswith('SH') else 'szse'
            if publications['coverage'][board]['complete']:
                own=[x for x in publications['events'] if x['symbol']==symbol]
                ordinary_events=[x for x in own if x['kind'].startswith('ordinary_')]
                severe_events=[x for x in own if x['kind'].startswith('severe_')]
                def reset_after(records):
                    if not records:return None
                    latest=max(x['publication_day'] for x in records)
                    return history.calendar[history.calendar.index(latest)+1]
                ordinary_reset,severe_reset=reset_after(ordinary_events),reset_after(severe_events)
                resumption=resumptions.get(symbol);resume_day=resumption['resumed_on'] if resumption else None
                if resumption:
                    ordinary_reset=max(ordinary_reset or resume_day,resume_day)
                    severe_reset=max(severe_reset or resume_day,resume_day)
                    row['resumption']=resumption
                row.update(official_reset_history_status='complete_published_range',published_events=own,
                    reset_dates=dict(ordinary_from=ordinary_reset,severe_from=severe_reset),gaps=[])
                first=max(event_days[-10],severe_reset or event_days[-10])
                row['same_direction_events_10d']=dict(
                    up=sum(first<=x['publication_day']<=day and x['kind']=='ordinary_up' for x in own),
                    down=sum(first<=x['publication_day']<=day and x['kind']=='ordinary_down' for x in own),
                    required=3 if ordinary==30 else 4,source='complete exchange-publication archive')
                if severe_reset and severe_reset>day:
                    row['same_direction_events_10d']=dict(status='awaiting_next_session_after_publication',
                        counter_restarts_on=severe_reset,up=None,down=None,required=3 if ordinary==30 else 4)
                row['closed_session_price_distance']={name:_within_distance(history,indices,symbol,benchmark,day,n,cutoff,up,down,
                    ordinary_reset if name=='ordinary' else severe_reset,own,resume_day) for name,n,up,down in terms}
            rows.append(row)
        return dict(formed_at=now.isoformat(),as_of=cutoff.isoformat(),market_day=day,rows=rows,
            benchmark_sources=index_sources,required_live_benchmarks=required_live_benchmarks(symbols),
            event_coverage=publications['coverage'],event_sources=publications['sources'],
            live_recognition_status='unknown_without_current_stock_and_benchmark_receipt_clocks',
            historical_first_publication_proven=False,account_writes=0,model_calls=0)
    finally:history.close()


def current_scope():
    """Read current books and existing candidate artifacts without altering them."""
    positions=set();pending=set();candidate=set();sources=[]
    path=TRADER/'books.sqlite'
    if path.exists():
        with sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True) as db:
            for _,body in db.execute('SELECT id,state FROM books'):
                state=json.loads(body)
                if state.get('retired'):continue
                positions.update(x['symbol'] for x in state.get('lots',[]))
                pending.update(x['symbol'] for x in state.get('orders',[]) if x.get('status')=='pending')
        sources.append(str(path))
    path=TRADER/'rule29/output/proposals.json'
    if path.exists():
        raw=json.loads(path.read_text('utf-8'));candidate.update(x['symbol'] for x in raw['proposals'])
        sources.append(str(path))
    return dict(positions=sorted(positions),pending=sorted(pending),candidates=sorted(candidate),sources=sources)


def publish_current(day='2026-11-06'):
    scope=current_scope();symbols=sorted(set(scope['positions']+scope['pending']+scope['candidates']))
    result=read_abnormal_context(symbols,day);result['scope']=scope
    target=HERE/'latest.json';target.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    return result


def _packets(market_day,cutoff):
    """Return locally published, available versions in chronological order."""
    date.fromisoformat(market_day)
    paths=[HERE/'latest.json',*sorted((HERE/'supplements'/market_day).glob('*.json'))]
    found=[]
    for path in paths:
        if not path.exists():continue
        raw=json.loads(path.read_text('utf-8'))
        if raw.get('market_day')==market_day and pd.Timestamp(raw['formed_at'])<=cutoff:
            found.append((pd.Timestamp(raw['formed_at']),path,raw))
    return sorted(found,key=lambda item:item[0])


def publish_requested(symbols,market_day,*,refresh=False):
    """Publish only requested missing rows; refresh explicitly after inputs change.

    This uses existing local evidence only. The reader remains side-effect free.
    """
    wanted=sorted(set(symbols));date.fromisoformat(market_day)
    if any(not isinstance(s,str) or len(s)!=8 or s[:2] not in ('SH','SZ','BJ') or not s[2:].isdigit() for s in wanted):
        raise ValueError('symbols require exchange-prefixed six-digit codes')
    now=datetime.now(TZ);existing={}
    for _,_,packet in _packets(market_day,pd.Timestamp(now)):
        existing.update((row['symbol'],row) for row in packet['rows'])
    selected=wanted if refresh else [symbol for symbol in wanted if symbol not in existing]
    if not selected:
        return dict(status='reused',market_day=market_day,requested=wanted,published=[],reused=wanted,path=None)
    result=read_abnormal_context(selected,market_day,as_of=now.isoformat())
    result['scope']=dict(requested=wanted,published=selected,reused=[s for s in wanted if s not in selected],refresh=refresh)
    created=datetime.now(TZ);ready=created+timedelta(seconds=3)
    result['formed_at']=ready.isoformat()
    folder=HERE/'supplements'/market_day;folder.mkdir(parents=True,exist_ok=True)
    path=folder/(created.strftime('%Y%m%dT%H%M%S%f%z')+'.json')
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
    temporary.replace(path)
    remaining=(ready-datetime.now(TZ)).total_seconds()
    if remaining<=0:raise RuntimeError('publication availability bound exceeded')
    time.sleep(remaining)
    return dict(status='published',market_day=market_day,requested=wanted,published=selected,
                reused=result['scope']['reused'],path=str(path),available_at=result['formed_at'])


def read_scenario_fields(symbols,market_day,as_of):
    """A small closed-day field view; never export broker lists or live claims."""
    cutoff=pd.Timestamp(as_of)
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    packets=_packets(market_day,cutoff)
    if not packets:
        path=HERE/'latest.json'
        if not path.exists():return dict(status='context_missing',rows=[])
        raw=json.loads(path.read_text('utf-8'))
        if raw['market_day']!=market_day:return dict(status='different_market_day',rows=[])
        return dict(status='not_available_at_cutoff',rows=[])
    wanted=set(symbols);selected={}
    for stamp,_,raw in packets:
        for row in raw['rows']:
            if row['symbol'] in wanted:selected[row['symbol']]=(stamp,row)
    rows=[]
    for _,row in sorted(selected.values(),key=lambda item:item[1]['symbol']):
        item={k:row[k] for k in ['symbol','market_day','status','benchmark','intraday_recognition_usable','actual_live_quote_clock']}
        if row.get('resumption'):item['resumed_on']=row['resumption']['resumed_on']
        if row.get('gaps'):item['gaps']=row['gaps']
        unavailable={name:dict(value) for name,value in (row.get('rolling_without_reset_diagnostics') or {}).items()
                     if value.get('status')!='available'} if row.get('gaps') else {}
        if unavailable:item['diagnostic_gaps']=unavailable
        item['event_counts_10d']=row['same_direction_events_10d']
        item['price_distances']={}
        for name,value in (row.get('closed_session_price_distance') or {}).items():
            compact={k:value[k] for k in ('status','counter_restarts_on') if k in value}
            if value.get('gaps'):
                compact['gap_reasons']=sorted({g['status'] for g in value['gaps']})
                gap_days=sorted({g.get('gap_day') or g.get('base_day') for g in value['gaps'] if g.get('gap_day') or g.get('base_day')})
                if gap_days:compact['gap_span']=[gap_days[0],gap_days[-1]]
            for side in ('up','down'):
                if side in value:
                    w=value[side];compact[side]=dict(price_headroom_pct=w['static_index_'+side+'_price_headroom_pct'],
                        deviation_pp=w['deviation_pp'],distance_pp=w[side+'_distance_pp'],sessions=w['sessions'])
            item['price_distances'][name]=compact
        rows.append(item)
    available=max((stamp for stamp,_ in selected.values()),default=packets[-1][0]).isoformat()
    return dict(status='closed_session_fields',market_day=market_day,available_at=available,
        source_kind='closed_session_context',rows=rows,missing_symbols=sorted(wanted-{r['symbol'] for r in rows}),
        required_live_benchmarks=required_live_benchmarks(symbols),
        live_status='unknown_without_same_day_stock_and_class_index_receipt_clocks')


if __name__=='__main__':
    result=publish_current()
    print(json.dumps(dict(path=str(HERE/'latest.json'),rows=len(result['rows']),holdings=len(result['scope']['positions']),
        candidates=len(result['scope']['candidates']),official_distances=sum(x['official_price_distance'] is not None for x in result['rows'])),ensure_ascii=False))
