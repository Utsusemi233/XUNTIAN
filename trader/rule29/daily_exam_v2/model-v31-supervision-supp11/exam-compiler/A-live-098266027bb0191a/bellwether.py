"""Template 23 on the live quote book. A close freezes candidates, never the winner."""
from datetime import datetime
import json
from pathlib import Path

from .rule29.observation import atomic_json

FIRST_SESSION = '2026-11-12'


def watchlist(day, calendar, at, journal):
    path = Path(journal) / (day+'-bellwether-watch.json')
    if path.is_file():
        saved=json.loads(path.read_text('utf8'))
        if 'unknown_height' in saved:return saved
    from market import Market,_limits
    previous = max(d for d in calendar if d < day)
    market = Market('forward', as_of=at)
    frame = market.frame(previous)
    heights = {s:int(h) for s,h in frame.board_height.items() if h>=1}
    unknown=sorted(frame.index[_limits(frame) & (frame.board_height<1)])
    row = dict(day=day, previous=previous, as_of=at.isoformat(), heights=heights,unknown_height=unknown,
               source=str(market._obs[previous][0]) if previous in market._obs else str(market.daily_path))
    atomic_json(path,row)
    return row


def observe(watch, state, quotes, at):
    """Two dated book ticks establish a seal and a subsequent opening."""
    day=watch['day']; heights=watch['heights']
    if state.get('event') or day!=at.date().isoformat():return
    latest=state.setdefault('latest',{})
    prior=dict(latest)
    for q in sorted(quotes,key=lambda r:r['end_at']):
        symbol=q['symbol']; stamp=q['end_at']
        if (symbol not in heights and symbol not in watch.get('unknown_height',[])) or q.get('kind')!='quote' or stamp[:10]!=day:continue
        if not (q.get('auction_price_verified') or '09:30'<=stamp[11:16]<='11:30' or '13:00'<=stamp[11:16]<'14:57'):continue
        observed=q['observed_at']; limit=q.get('upper'); price=q.get('price')
        if not (stamp<=observed<=at.isoformat() and (q.get('limits_observed_at') or '')<=at.isoformat()):continue
        if stamp<=latest.get(symbol,{}).get('stamp','') or not limit or not price:continue
        if q.get('can_match') is False or q.get('bid_quantity1') is None or q.get('ask_quantity1') is None:continue
        sealed=abs(price-limit)<.005 and abs((q.get('bid_price1') or 0)-limit)<.005 and q['bid_quantity1']>0 and q['ask_quantity1']==0
        if stamp[11:16]<'09:30' and not sealed:continue
        opened=price<limit-.005 or q['ask_quantity1']>0
        latest[symbol]=dict(stamp=stamp,price=price,sealed=sealed,opened=opened,source=q['source'],received=observed,
                            high=q.get('high'),upper=limit)
        if sealed and symbol in heights:state['height']=max(state.get('height',0),heights[symbol]+1)
    for symbol,row in sorted(latest.items(),key=lambda pair:(pair[1]['stamp'],pair[0])):
        old=prior.get(symbol,{})
        if not (symbol in heights and old.get('sealed') and row['opened'] and row['stamp']>old['stamp']
                and heights[symbol]+1==state.get('height')):continue
        first=state.setdefault('first_open',{})
        if symbol in first:continue
        first[symbol]=row['stamp']
        if (at-datetime.fromisoformat(row['stamp'])).total_seconds()>90:continue
        def same_poll(s):
            other=latest.get(s)
            return other and abs((datetime.fromisoformat(row['stamp'])-datetime.fromisoformat(other['stamp'])).total_seconds())<=60
        uncertain=[s for s,h in heights.items() if h>heights[symbol] and (not same_poll(s)
                   or not latest[s].get('high') or latest[s]['high']>=latest[s]['upper']-.005)]
        uncertain.extend(s for s in watch.get('unknown_height',[]) if not same_poll(s) or not latest[s].get('high')
                         or latest[s]['high']>=latest[s]['upper']-.005)
        if uncertain:
            state.setdefault('unverified_openings',[]).append(dict(symbol=symbol,opened=row['stamp'],
                reason='高位候选盘口不齐或曾触板，最高板身份未能确认',competitors=uncertain))
            continue
        peers={}
        for s,h in heights.items():
            if s==symbol or h<max(1,heights[symbol]-1):continue
            prev=prior.get(s); now=latest.get(s)
            if not prev or not same_poll(s) or now['stamp']<=prev['stamp'] or abs((
                    datetime.fromisoformat(prev['stamp'])-datetime.fromisoformat(old['stamp'])).total_seconds())>60:
                peers[s]=dict(status='缺同时点行情');continue
            delta=round(now['price']-prev['price'],4)
            peers[s]=dict(status='走弱' if delta<0 else '回升' if delta>0 else '持平',change=delta,
                          price=now['price'],stamp=now['stamp'],source=now['source'])
        state['event']=dict(symbol=symbol,height=heights[symbol]+1,prior_close_source=watch.get('source'),sealed=old,opened=row,
                            observed_at=at.isoformat(),peers=peers)
        return


def live(watch,events,at,journal):
    path=Path(journal)/(watch['day']+'-bellwether.json')
    state=json.loads(path.read_text('utf8')) if path.exists() else {}
    if not state.get('event'):
        observe(watch,state,events,at)
        atomic_json(path,state)
    event=state.get('event')
    if event and (at-datetime.fromisoformat(event['observed_at'])).total_seconds()<90:return event
