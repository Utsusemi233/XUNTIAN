"""Read existing market archives into explicit intraday events; no ledger writes."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import argparse
import json
import math
import re

TZ=timezone(timedelta(hours=8))


def price_points(day,cutoff,quotes,point,*,conditional_only=False):
    """Actual open/close snapshots, never a day's high/low execution path."""
    cutoff=datetime.fromisoformat(cutoff) if isinstance(cutoff,str) else cutoff
    end=datetime.fromisoformat(day+('T09:30:00+08:00' if point=='open' else 'T15:00:00+08:00'))
    if point not in ('open','close') or not 0<=(cutoff-end).total_seconds()<=60:return []
    events=[]
    for symbol,q in quotes.items():
        if q.get('day',day)!=day or not q.get(point) or not q.get('observed_at') or not q.get('source'):continue
        observed=datetime.fromisoformat(q['observed_at'])
        if observed>cutoff or observed.date().isoformat()!=day:continue
        event=dict(symbol=symbol,day=day,kind='price_point',point=point,end_at=end.isoformat(),
            observed_at=q['observed_at'],source=q['source'],price_basis=q.get('price_basis','unadjusted'),
            can_match=True,price=q[point],previous_close=q.get('prev_close'),
            upper=q.get('upper'),lower=q.get('lower'),tick=q.get('tick',.01),conditional_only=conditional_only)
        for key in ('mainline_strength_rank','mainline_turnover_rank','mainline_state','promoted','broken_board'):
            if key in q:event[key]=q[key]
        events.append(event)
    return events


def _raw(packet):
    folder=Path(packet['source_path']).parent
    parts=[]
    for row in packet['metadata'].get('http',[]):
        if row.get('file'):parts.append((folder/row['file']).read_bytes().decode('gb18030'))
    return '\n'.join(parts)


def _bands(packet,day,cutoff):
    if not packet:return {}
    result={}
    for symbol,body in re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"\r\n]*)";',_raw(packet)):
        f=body.split('~')
        if len(f)<49 or f[2]!=symbol[2:]:continue
        try:
            at=datetime.strptime(f[30],'%Y%m%d%H%M%S').replace(tzinfo=TZ)
            upper,lower=float(f[47]),float(f[48])
        except ValueError:continue
        if at.date().isoformat()!=day or at>cutoff or not all(math.isfinite(x) and x>0 for x in (upper,lower)):continue
        result[symbol.upper()]=dict(upper=upper,lower=lower,limits_observed_at=packet['available_at'])
    return result


def completed_minute_observation(rows,symbol,day,cutoff,source,reference=None):
    # The subsequent supplier label proves that the preceding bar has closed.
    # Use the later of the possible end clocks; the newest bar remains open.
    current={r['supplier_time']:r for r in rows if r['supplier_time'][:10]==day and r.get('interval_minutes')==1
             and datetime.fromisoformat(r['received_at'])<=cutoff}
    labels=sorted(current)
    if len(labels)<2:return None
    row=current[labels[-2]]
    start=datetime.fromisoformat(labels[-2]);end=start+timedelta(minutes=1)
    successor=current[labels[-1]]
    received=max(datetime.fromisoformat(r['received_at']) for r in (row,successor))
    if datetime.fromisoformat(labels[-1])>received or not start<end<=datetime.fromisoformat(labels[-1]):return None
    if not ('09:30'<=start.strftime('%H:%M')<'11:30' or '13:00'<=start.strftime('%H:%M')<'14:57'):return None
    if any(not isinstance(row.get(k),(int,float)) or not math.isfinite(row[k]) or row[k]<=0 for k in ('open','high','low','close')):return None
    event=dict(symbol=symbol,day=day,kind='minute',interval_minutes=1,start_at=start.isoformat(),end_at=end.isoformat(),
               observed_at=received.isoformat(),source=source,price_basis='unadjusted',can_match=False,
               match_exclusion='completed_bar_observation_only',confirmed_by=labels[-1],
               traded_bar=isinstance(row.get('volume'),(int,float)) and row['volume']>0,
               bar_low=row['low'],bar_high=row['high'],
               **{k:row[k] for k in ('open','high','low','close')})
    # A 09:31 first supplier label is confirmed by its successor, just like
    # a 09:30 label. Keep the conservative end_at and actual receipt time.
    # If the 3-row poll starts mid-session it cannot identify the first bar.
    first_label=labels[0]
    first_clock=first_label[11:16]
    prior_session=any(r['supplier_time'][:10]<day for r in rows)
    is_first=start.isoformat()==first_label and (first_clock=='09:30' or first_clock=='09:31' and prior_session)
    if is_first:
        event.update(opening_proxy_price=row['open'],opening_proxy_label=first_label)
    if is_first and row.get('amount_raw') is not None:
        try:amount=float(row['amount_raw'])
        except (ValueError,TypeError):amount=None
        if amount is not None and math.isfinite(amount) and amount>0:
            event.update(bar_amount_yuan=amount,opening_proxy_amount=amount)
    # Only a complete set of same-session bars can supply B's cumulative curve.
    if row.get('amount_raw') is not None:
        from .market_references import reference_curves
        import pandas as pd
        limits=(('09:30','11:30'),('13:00','14:57'))
        stamps=[t for t in labels[:-1] if any(a<=t[11:16]<b for a,b in limits) and t<=labels[-2]]
        expected=sum(max(0,(min(end,datetime.fromisoformat(day+'T'+b+':00+08:00'))-
                             datetime.fromisoformat(day+'T'+a+':00+08:00')).total_seconds()//60) for a,b in limits)
        if len(stamps)==expected and len({t[:16] for t in stamps})==len(stamps):
            f=pd.DataFrame([dict(timestamp=pd.Timestamp(t)+pd.Timedelta(minutes=1),open=current[t]['open'],
                                 amount_yuan=current[t].get('amount_raw')) for t in stamps])
            f['amount_yuan']=pd.to_numeric(f['amount_yuan'],errors='coerce')
            if f.amount_yuan.ge(0).all() and f.amount_yuan.map(math.isfinite).all():
                curve,_=reference_curves(f)
                event.update(amount_yuan=curve[end.strftime('%H:%M')],amount_is_cumulative=True)
    if reference:
        event['previous_close']=reference['previous_close']
        event['observed_at']=max(event['observed_at'],reference['observed_at'])
    return event


def observed_limit_counts(events):
    """Lower bounds from distinct traded A shares with a confirmed bar and official daily bands."""
    groups={}
    for event in events:
        if (event.get('match_exclusion')!='completed_bar_observation_only' or not event.get('traded_bar')
                or 'at_limit_up' not in event or 'at_limit_down' not in event
                or not re.fullmatch(r'(?:SH(?:60|68)|SZ(?:00|30))\d{4}',event['symbol'])):continue
        groups.setdefault(event['end_at'],{})[event['symbol']]=event
    result=[]
    for end,members in groups.items():
        rows=list(members.values());base=rows[0]
        derived=dict(symbol='$market',kind='minute',day=base['day'],interval_minutes=1,start_at=base['start_at'],
            end_at=end,observed_at=max(e['observed_at'] for e in rows),confirmed_by=max(e['confirmed_by'] for e in rows),
            source='sina_completed_bars_and_tencent_daily_bands',members=sorted(members),
            limit_up_count=sum(e['at_limit_up'] for e in rows),limit_down_count=sum(e['at_limit_down'] for e in rows),
            limit_count_missing=None,coverage='沪深已观测股票下界；其余股票数未知',can_match=False,
            match_exclusion='completed_bar_observation_only')
        if all(e.get('qualification_ref') for e in rows):derived['qualification_ref']=base['qualification_ref']
        result.append(derived)
    return result


def quote_events(quotes,day,wanted,limits):
    events=[]
    if quotes:
        raw_frames=dict(re.findall(r'var hq_str_((?:sh|sz|bj)\d{6})="([^"\r\n]*)";',_raw(quotes)))
        for r in quotes['rows']:
            symbol=r['symbol'].upper()
            if symbol not in wanted:continue
            f=raw_frames.get(symbol.lower(),'').split(',')
            event=dict(symbol=symbol,day=day,kind='quote',end_at=r['supplier_time'],observed_at=r['received_at'],
                source=quotes['source_path'],price_basis='unadjusted',price=r['last_price'],
                previous_close=r['previous_close'],open=r['open'],high=r['high'],low=r['low'],
                bid_price1=r['bid_price1'],ask_price1=r['ask_price1'],can_match=r.get('trade_state_raw')=='00',
                auction_price_verified=False,tick=.001 if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else .01)
            # Sina's native order-book slots are retained explicitly; they do
            # not turn an auction indicative last field into a matched price.
            if len(f)>21:
                try:event.update(bid_quantity1=float(f[10]),ask_quantity1=float(f[20]))
                except ValueError:pass
            event.update(limits.get(symbol,{}))
            if '09:25'<=event['end_at'][11:16]<'09:30':
                from .auction_capture import native_result
                event['auction_price_verified']=bool(native_result(r,day,'sina',event['source'],datetime.fromisoformat(event['observed_at'])))
            event['entry_book_verified']=event['can_match'] and bool(event.get('ask_quantity1'))
            events.append(event)
    return events


def archived_live_events(day,cutoff,symbols,*,execution_from=None):
    """Deliver current receipts using the supplier convention in force on the day."""
    from .data.sources.live_market import read
    cutoff=datetime.fromisoformat(cutoff) if isinstance(cutoff,str) else cutoff
    quotes=read(day,'quotes',cutoff,provider='sina')
    limits=_bands(read(day,'quotes',cutoff,provider='tencent'),day,cutoff)
    wanted={s.upper() for s in symbols};missing=[]
    events=quote_events(quotes,day,wanted,limits)
    references={e['symbol']:e for e in events if e['end_at'][:10]==day and e.get('previous_close')}
    from .data.sources.live_market.qualification import verified_events
    if day>='2026-11-09':
        from .data.sources.live_market.native_minutes import polls
        current=[];snapshots={}
        for _,batch,forming in polls(day,cutoff,wanted,since=cutoff.replace(second=0,microsecond=0)):
            current.extend(e for e in batch if not (execution_from and e.get('can_match')
                           and datetime.fromisoformat(e['start_at'])<execution_from))
            snapshots.update(forming)
        events.extend(current)
        qualification=dict(status='sina_end_label_received_at_or_after',eligible_symbols=sorted(wanted),
            qualified_bars=sum(e.get('can_match',False) for e in current),
            observed_bars=sum(e['symbol']!='$market' and not e.get('can_match') for e in current),
            forming_price_snapshots=snapshots)
        admitted=[]
    else:
        admitted,qualification=verified_events(day,cutoff,wanted,limits)
    admitted_symbols={e['symbol'] for e in admitted}
    for event in admitted:
        if event['symbol'] in references:
            reference=references[event['symbol']];event['previous_close']=reference['previous_close']
            event['session_price_bounds']=dict(day=day,low=reference['low'],high=reference['high'],known_at=reference['observed_at'],source=reference['source'])
            event['observed_at']=max(event['observed_at'],reference['observed_at'])
        events.append(dict(event,can_match=False,match_exclusion='completed_bar_observation_only',traded_bar=True))
        if event['can_match']:events.append(event)
    for symbol in sorted(wanted):
        if not any(e['symbol']==symbol for e in events):missing.append(dict(symbol=symbol,status='missing_quote'))
        if symbol in set(qualification.get('eligible_symbols',[])):continue
        minutes=read(day,'minutes',cutoff,provider='sina',symbol=symbol,interval=1)
        if not minutes:continue
        closed=completed_minute_observation(minutes['rows'],symbol,day,cutoff,minutes['source_path'],references.get(symbol))
        if closed:
            bands=limits.get(symbol,{})
            if bands and bands['limits_observed_at']<=cutoff.isoformat():
                closed.update(bands)
                closed['observed_at']=max(closed['observed_at'],bands['limits_observed_at'])
                closed['at_limit_up']=closed['close']>=bands['upper']-.005
                closed['at_limit_down']=closed['close']<=bands['lower']+.005
                closed.update(upper_limit=bands['upper'],lower_limit=bands['lower'])
            events.append(closed)
        for r in minutes['rows']:
            if r['supplier_time'][:10]!=day:continue
            event=dict(r,symbol=symbol,day=day,kind='minute',end_at=r['supplier_time'],observed_at=r['received_at'],
                source=minutes['source_path'],price_basis='unadjusted',can_match=bool(r.get('can_match',False)),
                match_exclusion='live_minute_start_end_convention_unverified')
            event.update(limits.get(symbol,{}));events.append(event)
    if day<'2026-11-09':events.extend(observed_limit_counts(events))
    qualified=any(e['kind']=='minute' and e.get('can_match') for e in events)
    for e in list(events):
        if e['kind']!='quote':continue
        e.update(can_match=False,match_exclusion='fallback_auction_open_close_only')
        supplier=datetime.fromisoformat(e['end_at'])
        if supplier.date().isoformat()!=day or supplier>datetime.fromisoformat(e['observed_at']):continue
        for point,clock in (('open','09:30'),('close','15:00')):
            if supplier.strftime('%H:%M')!=clock:continue
            q=dict(day=day,observed_at=e['observed_at'],source=e['source'],price_basis='unadjusted',
                upper=e.get('upper'),lower=e.get('lower'),prev_close=e.get('previous_close'),tick=e['tick'])
            q[point]=e['open'] if point=='open' else e['price']
            events.extend(price_points(day,cutoff,{e['symbol']:q},point))
    return dict(events=events,missing=missing,execution_mode='qualified_minute' if qualified else 'auction_open_close_only',qualification=qualification)


def local_events(symbol,start,end,family,as_of,*,daily_limits):
    """Use only the already qualified one-minute reader, without requalifying it."""
    from .data.sources.local_minutes import read_execution_window
    packet=read_execution_window(symbol,start,end,family,as_of=as_of)
    events=[]
    observed=packet.get('qualified_at',packet.get('first_observed_by_adapter_at'))
    for row in packet['frame'].to_dict('records'):
        day=row['timestamp'].date().isoformat();limits=daily_limits.get(day,{})
        event=dict(symbol=symbol,day=day,kind='minute',start_at=row['bar_start'].isoformat(),end_at=row['timestamp'].isoformat(),
            observed_at=observed,source=str(row.get('source_file') or row.get('source_path') or row.get('certificate_id')),
            price_basis='unadjusted',interval_minutes=1,can_match=bool(row['can_match']),
            match_exclusion=row.get('match_exclusion',''),volume_shares=float(row['volume_shares']),amount_yuan=float(row['amount_yuan']),
            **{k:float(row[k]) for k in ('open','high','low','close')},
            tick=.001 if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else .01)
        event.update(limits);events.append(event)
    return dict(events=events,coverage=packet['coverage'],status=packet['status'],
        actual_source_observation=observed,historical_first_publication_proven=False,
        use='isolated_historical_mechanics_rehearsal; not a historical model prediction')


def capture(symbols,quote_only=()):
    from .data.sources.live_market import fetch,poll_minutes
    # Existing source functions own archive writes. No extra polling loop,
    # retries, driver or independent quote store is created here.
    quoted=list(dict.fromkeys([*symbols,*quote_only]))
    quote=fetch(quoted,kinds=['quotes'],provider='sina')
    bands=fetch(quoted,kinds=['quotes'],provider='tencent')
    minutes=poll_minutes(symbols)
    return dict(quotes=quote,bands=bands,minutes=minutes)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--symbols',nargs='+',required=True)
    parser.add_argument('--quote-only',nargs='*',default=[])
    args=parser.parse_args();print(json.dumps(capture(args.symbols,args.quote_only),ensure_ascii=False))
