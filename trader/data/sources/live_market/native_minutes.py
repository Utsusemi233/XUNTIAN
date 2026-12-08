"""Causal Sina one-minute input shared by the current poll and paper reconciliation."""
from datetime import datetime, timedelta
from functools import lru_cache
import json
import math

from .adapter import ROOT


@lru_cache(maxsize=8192)
def _archived(path):
    return json.loads(path.read_text('utf8'))


def _session_minute(end):
    minute=end.hour*60+end.minute
    if 570<minute<=690:return minute-570
    if 780<minute<=900:return 120+minute-780
    return None


def native_row(row,day,visible,source):
    end=datetime.fromisoformat(row['supplier_time'])
    received=datetime.fromisoformat(row['received_at'])
    if (end.date().isoformat()!=day or received.date()!=end.date() or received>visible
            or row.get('interval_minutes')!=1 or end.second or end.microsecond or not _session_minute(end)):
        return None
    symbol=row['symbol'].upper()
    common=dict(symbol=symbol,day=day,supplier_time=row['supplier_time'],received_at=row['received_at'],
                observed_at=visible.isoformat(),source=str(source),price_basis='unadjusted')
    close=row.get('close')
    if not isinstance(close,(int,float)) or not math.isfinite(close) or close<=0:return None
    if received<end:
        return dict(common,kind='snapshot',price=close,end_at=received.isoformat(),can_match=False)
    if any(not isinstance(row.get(k),(float,int)) or not math.isfinite(row[k]) or row[k]<=0
           for k in ('open','high','low')):return None
    if not row['low']<=min(row['open'],close)<=max(row['open'],close)<=row['high']:return None
    volume=row.get('volume')
    traded=isinstance(volume,(float,int)) and math.isfinite(volume) and volume>0
    stock=symbol.startswith(('SH60','SH68','SZ00','SZ30','SH51','SH56','SH58','SZ15','SZ16'))
    event=dict(common,kind='minute',start_at=(end-timedelta(minutes=1)).isoformat(),end_at=end.isoformat(),
               interval_minutes=1,confirmed_by=row['received_at'],qualification_ref='sina_1m_end_received_at_or_after',
               traded_bar=traded,can_match=traded and stock and end.strftime('%H:%M')<='14:57',volume_native=volume,
               tick=.001 if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else .01,
               bar_high=row['high'],bar_low=row['low'],**{k:row[k] for k in ('open','high','low','close')})
    if stock and traded:event['volume_shares']=volume
    try:amount=float(row['amount_raw'])
    except (TypeError,KeyError,ValueError):amount=None
    if amount is not None and math.isfinite(amount) and amount>=0:event['bar_amount_yuan']=amount
    return event


def polls(day,cutoff,symbols,*,since=None,root=ROOT,include_book=False):
    """Yield once per original capture, after the last receipt of that capture."""
    from trader.intraday_feed import _bands,observed_limit_counts,quote_events
    wanted=set(symbols);seen=set();amounts={};quotes={};limits={};book=None
    for path in sorted((root/day/'live_market').glob('*/manifest.json')):
        meta=_archived(path)
        if datetime.fromisoformat(meta['captured_at'])>cutoff:continue
        entries=meta['entries']
        if not entries:continue
        visible=max(datetime.fromisoformat(e['available_at']) for e in entries)
        if visible>cutoff:continue
        deliver=since is None or visible>=since
        events=[];snapshots={};minute_poll=False
        for entry in entries:
            if not entry.get('data_file'):continue
            data=path.parent/entry['data_file']
            if entry['kind']=='quotes':
                packet=dict(source_path=str(path),metadata=entry,available_at=entry['available_at'])
                if entry['provider']=='tencent':limits.update(_bands(packet,day,visible))
                if entry['provider']=='sina':
                    if include_book:book=dict(packet,rows=_archived(data))
                    for r in _archived(data):
                        if r['supplier_time'][:10]==day and r['supplier_time']<=entry['available_at']:
                            quotes[r['symbol'].upper()]=dict(r,source=str(path))
                continue
            if (entry['kind']!='minutes' or entry['provider']!='sina' or entry.get('adjustment')!='unadjusted'
                    or entry.get('interval_minutes')!=1 or entry.get('requested_native_limit')!=3):continue
            minute_poll=True
            for row in _archived(data):
                symbol=row['symbol'].upper()
                if symbol not in wanted:continue
                event=native_row(row,day,visible,path)
                if not event:continue
                if event['kind']=='snapshot':
                    snapshots[symbol]=event
                    continue
                key=(symbol,event['end_at'])
                if key in seen:continue
                seen.add(key)
                end=datetime.fromisoformat(event['end_at'])
                totals=amounts.setdefault(symbol,{})
                number=_session_minute(end)
                if 'bar_amount_yuan' in event:totals[number]=event['bar_amount_yuan']
                if not deliver:continue
                if all(i in totals for i in range(1,number+1)):
                    event.update(amount_is_cumulative=True,amount_yuan=sum(totals[i] for i in range(1,number+1)))
                ref=quotes.get(symbol,{})
                if ref.get('previous_close') and ref['received_at']<=visible.isoformat():
                    event.update(previous_close=ref['previous_close'],session_price_bounds=dict(
                        day=day,low=ref['low'],high=ref['high'],known_at=ref['received_at'],source=ref['source']))
                bands=limits.get(symbol)
                if bands and bands['limits_observed_at']<=visible.isoformat():
                    event.update(bands,upper_limit=bands['upper'],lower_limit=bands['lower'],
                                 at_limit_up=event['close']>=bands['upper']-event['tick']/2,
                                 at_limit_down=event['close']<=bands['lower']+event['tick']/2)
                events.append(dict(event,can_match=False,match_exclusion='completed_bar_observation_only'))
                if event['can_match'] and bands and bands['limits_observed_at']<=visible.isoformat():
                    events.append(event)
        if deliver and minute_poll:
            events.extend(observed_limit_counts(events))
            if include_book and book:
                events.extend(dict(e,can_match=False,match_exclusion='fallback_auction_open_close_only')
                              for e in quote_events(book,day,wanted,limits))
            yield visible,events,snapshots
