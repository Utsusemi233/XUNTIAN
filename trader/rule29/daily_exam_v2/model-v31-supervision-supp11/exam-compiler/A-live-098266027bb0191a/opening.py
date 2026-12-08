"""Small opening-price snapshot: positions, pending orders and two benchmarks."""
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sys

from tournament import TZ


def in_window(day,at):
    # The scheduled 09:25 observation and 09:30 fill share a short execution window.
    return day==at.date().isoformat() and (9,25)<=(at.hour,at.minute)<(9,35)


def capture(ledger,day,path):
    now=datetime.now(TZ)
    if ledger.mode=='paper' and not in_window(day,now):
        return dict(status='missed_or_outside_opening_window',day=day,quotes={})
    if day!=now.date().isoformat() or (now.hour,now.minute)<(9,25):
        return dict(status='outside_today_open_observation',day=day,quotes={})
    wanted={'SH510300'};orders=[]
    with ledger.write() as db:
        for raw, in db.execute('SELECT state FROM books'):
            state=json.loads(raw)
            if state.get('retired'):continue
            wanted.update(l['symbol'] for l in state['lots'])
            wanted.update(o['symbol'] for o in state['orders'] if o['status']=='pending' and o['execute_day']==day)
            from .screenplay import symbols as screenplay_symbols
            wanted.update(screenplay_symbols(state.get('screenplay_plan',{})))
            orders.extend(dict(o,portfolio_id=state['portfolio_id']) for o in state['orders'] if o['status']=='pending' and o['execute_day']==day)
    prior=json.loads(path.read_text('utf-8')) if path.exists() else {}
    auction_rows=prior.get('auction_0925',{}) if prior.get('day')==day else {}
    quotes=prior.get('quotes',{}) if prior.get('day')==day else {}
    missing=sorted(wanted-set(quotes))
    if missing:
        source=Path(__file__).resolve().parent.parent/'private/research/market-patterns-20261105/grid'
        if str(source) not in sys.path:sys.path.insert(0,str(source))
        from capture_terminal import fetch
        for start in range(0,len(missing),80):
            body=fetch(missing[start:start+80]);observed=datetime.now(TZ)
            if ledger.mode=='paper' and not in_window(day,observed):break
            for symbol,raw in re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"]*)";',body):
                symbol=symbol.upper();fields=raw.split('~')
                if symbol not in wanted or len(fields)<49 or fields[2]!=symbol[2:]:continue
                stamp=fields[30]
                if len(stamp)!=14 or stamp[:8]!=day.replace('-','') or stamp[8:]<'092500' or stamp>observed.strftime('%Y%m%d%H%M%S'):continue
                if symbol not in auction_rows:
                    from .auction_capture import tencent_row,native_result
                    row=tencent_row(symbol,fields,observed)
                    auction=native_result(row,day,'tencent',path,observed) if row else None
                    if auction:
                        auction['raw_quote']=raw
                        auction_rows[symbol]=auction
                values={}
                for key,index in [('open',5),('prev_close',4),('upper',47),('lower',48)]:
                    try:value=float(fields[index])
                    except ValueError:continue
                    if math.isfinite(value) and value>0:values[key]=value
                if 'open' not in values:continue
                quotes[symbol]=dict(day=day,symbol=symbol,**values,observed_at=observed.isoformat(),
                    source='https://qt.gtimg.cn/q='+symbol.lower(),price_basis='unadjusted',factor=1.,
                    tick=.001 if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else .01)
    checks=[]
    for order in orders:
        from .conditions import opening_compatible
        quote=quotes.get(order['symbol'],{});status='ready_at_actual_open'
        if not opening_compatible(order):status='conditional_runtime_at_actual_open' if day>='2026-11-09' else 'awaiting_conditional_engine_29_6'
        elif not quote:status='missing_open'
        elif order['action'] in ('buy','add'):
            if not quote.get('upper'):status='missing_upper_limit'
            elif quote['open']>=quote['upper']-.51*quote['tick']:status='opening_limit'
            elif order.get('gap_cap') is not None:
                if not quote.get('prev_close'):status='missing_gap_reference'
                elif quote['open']>quote['prev_close']*(1+order['gap_cap']):status='pattern_gap_cap'
        checks.append(dict(portfolio_id=order['portfolio_id'],order_id=order['id'],symbol=order['symbol'],status=status))
    result=dict(status='opening_snapshot',day=day,quotes=quotes,auction_0925=auction_rows,checks=checks,missing=sorted(wanted-set(quotes)))
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');temp.replace(path)
    return result
