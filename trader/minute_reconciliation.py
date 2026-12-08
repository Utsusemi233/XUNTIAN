"""11/9 incident replay from the real opening state and original receipt clocks."""
from collections import Counter
from contextlib import closing
from datetime import datetime
import json
import sqlite3

from . import intraday,screenplay
from .data.sources.live_market.native_minutes import polls
from .ledger import SCHEMA
from .stance_positions import missed_buys


def _late_cross(ledger,state,cutoff,marks):
    from .data.sources.live_market.adapter import ROOT
    from .intraday import _size
    from .rule29 import crossed_limit
    day='2026-11-09'
    order=next((o for o in _orders(state,day) if o.get('ticket_id')=='C'),None)
    if not order or not order.get('triggered_at'):return None
    limit=order['execution']['limit_price']
    for path in sorted((ROOT/day/'live_market').glob('*/manifest.json')):
        if path.parent.name[:15]<'20261109T142000':continue
        for entry in json.loads(path.read_text('utf8'))['entries']:
            if (entry.get('kind')!='minutes' or entry.get('provider')!='sina' or entry.get('interval_minutes')!=1
                    or entry.get('requested_native_limit',0)<=3 or entry.get('status')!='ok_sample'
                    or 'sh603381' not in entry['symbols'] or datetime.fromisoformat(entry['available_at'])>cutoff):continue
            for row in json.loads((path.parent/entry['data_file']).read_text('utf8')):
                label=row['supplier_time']
                if not (order['triggered_at']<label<=day+'T14:20:00+08:00' and crossed_limit('buy',limit,row['low'],row['high'],.01)):continue
                with closing(sqlite3.connect(ledger.path.as_uri()+'?mode=ro',uri=True)) as src:
                    before=src.execute('SELECT state FROM history WHERE id=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1',
                                       (state['portfolio_id'],label)).fetchone()
                prior=json.loads(before[0]);standing=next((o for o in _orders(prior,day) if o['id']==order['id']),None)
                if not standing or standing['status']!='pending':continue
                qty,reason=_size(ledger,prior,standing,limit,day)
                if reason or qty<=0 or row['volume']<qty:continue
                with closing(sqlite3.connect(':memory:')) as scratch:
                    scratch.executescript(SCHEMA)
                    priced=ledger._fill(scratch,prior,standing,'buy',qty,limit,day,datetime.fromisoformat(row['received_at']),
                                        dict(source=str(path),observed_at=row['received_at']))
                if not priced:continue
                cost,details=missed_buys({'S2'},[],[standing],[],[priced],marks,day)
                return dict(ticket='C',symbol=order['symbol'],bar_end=label,bar_low=row['low'],bar_high=row['high'],
                            late_received_at=row['received_at'],source=str(path),price=limit,quantity=qty,fee=priced['fee'],
                            conditional_missed_profit=cost,close_attribution=details,
                            interpretation='若驻留限价单当时收到了该栏，按原撮合器可成交。迟到回执仅供归因。')
    return None


def _orders(state,day):
    return [o for o in state['orders'] if o.get('screenplay_id') and o['execute_day']==day]


def _order_summary(order):
    keys=('ticket_id','symbol','screenplay_branch','decided_at','triggered_at','status','price_trigger','original_buy_point',
          'filled_at','actual_quantity','prior_wait_reason','reason_pending','reason')
    return dict({k:order[k] for k in keys if k in order},limit_price=order['execution'].get('limit_price'),
                window=[order['execution']['start'],order['execution']['end']])


def reconcile(ledger,actual,report,marks,cutoff):
    from copy import deepcopy
    day=report['day']
    if cutoff>=datetime.fromisoformat(day+'T15:00:00+08:00'):
        from .data.sources.live_market import read
        for provider in ('sina','tencent'):
            packet=read(day,'quotes',cutoff,provider=provider)
            for row in (packet or {}).get('rows',[]):
                clock=row['supplier_time'];symbol=row['symbol'].upper()
                if (symbol not in ('SH601595','SH603381') or clock[:10]!=day or clock[11:16]<'15:00'
                        or not row.get('last_price') or datetime.fromisoformat(clock)>cutoff):continue
                marks[symbol]=dict(day=day,price=row['last_price'],phase='close',known_at=row['received_at'],
                                   market_at=clock,source=packet['source_path'])
    original=_replay(ledger,actual,report,marks,cutoff)
    if not original.get('minute_replay'):return original
    chase=_replay(ledger,actual,deepcopy(report),marks,cutoff,chase=True)
    original['original_limit_cost']=original['cowardice_cost']
    original['chase_replay']=chase['minute_replay']
    booked=next((t for t in original['minute_replay']['actual_trades']
                 if t.get('booking_type')=='owner_approved_replay' and t['symbol']=='SH603381'),None)
    if booked:
        from pathlib import Path
        from hashlib import sha256
        evidence=Path(booked['replay_file']).read_bytes()
        if sha256(evidence).hexdigest()!=booked['replay_sha256']:raise ValueError('补录依据的重放文件与正式回执摘要不一致')
        original['late_receipt_original_limit']=json.loads(evidence)['late_receipt_original_limit']
        original['owner_booking']=booked
        if original['late_receipt_original_limit']:
            original['late_receipt_original_limit']['interpretation']='14:09 的20.20元原价机会与已补录的S2首笔互斥，未补录。'
    else:
        original['late_receipt_original_limit']=_late_cross(ledger,actual,cutoff,marks)
    original['cost_scope']='按两只指定证券的一级试错与实际成交比较，收盘含费估值。原限价与追入为互斥方案。'
    with closing(sqlite3.connect(ledger.path.as_uri()+'?mode=ro',uri=True)) as src:
        receipt=src.execute('SELECT at,state FROM history WHERE id=? AND at LIKE ? AND at<=? ORDER BY seq DESC LIMIT 1',
                            (actual['portfolio_id'],day+'T14:40:%',cutoff.isoformat())).fetchone()
    if receipt:
        snap=json.loads(receipt[1])
        original['checkpoint_1440']=dict(account_at=receipt[0],completed_minute_marks={
            sym:m['price'] for sym,m in snap['marks'].items() if m.get('market_event')=='minute'
            and m.get('market_at','')[:16]==day+'T14:40'},orders=[_order_summary(o) for o in _orders(snap,day)])
    original['chase_per_symbol']={}
    for symbol,branch in [('SH601595','S1'),('SH603381','S2')]:
        activated=branch in chase['four_items']['scenario']
        fills=[t for t in chase['minute_replay']['trades'] if t['symbol']==symbol]
        original['chase_per_symbol'][symbol]=dict(branch=branch,activated=activated,fills=fills,
            level1_missed_yuan=(chase['missed_buys'].get(symbol) or {}).get('net_missed_yuan',
                0. if not fills or booked and booked['symbol']==symbol else None))
        mark=marks.get(symbol,{})
        if mark.get('day')==day and mark.get('phase') in ('close','closing_auction'):
            original['chase_per_symbol'][symbol].update(close_mark=mark,all_levels_net_yuan=round(sum(
                t['quantity']*mark['price']-t['notional']-t['fee'] for t in fills if t['side']=='buy'),2))
    for key in ('cowardice_cost','cowardice_status','missed_buys'):
        original[key]=chase[key]
    review=[]
    for symbol,item in original['chase_per_symbol'].items():
        if booked and booked['symbol']==symbol:
            review.append(f"{symbol} {booked['booking_note']}，{booked['execution_at'][11:19]} 以{booked['price']:.2f}元买入{booked['quantity']:,.0f}股，归属S2一级试错。")
        elif not item['activated']:
            review.append(f"{symbol} 所属{item['branch']}未认出，一级试错0股。")
        elif item['fills']:
            trade=item['fills'][0];pnl=item['level1_missed_yuan']
            mark='等待收盘价' if pnl is None else f'收盘含费盈亏{pnl:+,.2f}元'
            review.append(f"{symbol} 超预期追入首笔 {trade['execution_at'][11:19]} 按{trade['price']:.2f}元买{trade['quantity']:,.0f}股，{mark}。")
    late=original['late_receipt_original_limit']
    if booked and late:
        review.append(late['interpretation'])
    elif late:
        review.append(f"原C单在{late['bar_end'][11:16]}栏穿过{late['price']:.2f}元，回执到达于{late['late_received_at'][11:19]}，正式成交0股。")
    original['order_design_review']=''.join(review)
    return original


def _replay(ledger,actual,report,marks,cutoff,*,chase=False):
    day=report['day'];book=actual['portfolio_id']
    start=day+'T09:31:00+08:00'
    uri=ledger.path.as_uri()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as src:
        opening=src.execute('SELECT at,state FROM history WHERE id=? AND at>=? AND at<? ORDER BY at DESC,seq DESC LIMIT 1',
                            (book,day+'T09:30:00+08:00',start)).fetchone()
        if not opening:
            report.update(cowardice_status='missing_original_opening_state',cowardice_cost=None)
            return report
        baseline=json.loads(opening[1])
        actions=src.execute('SELECT id,body FROM actions').fetchall()
        actual_fills=[json.loads(r[0]) for r in src.execute('SELECT body FROM trades WHERE book=? AND day=?',(book,day))]
    plan=baseline['screenplay_plan'];wanted=screenplay.symbols(plan)
    if chase:
        from .entry_pricing import compile_plan
        compile_plan(plan,symbols={'SH601595','SH603381'})
    trials=[];counts=Counter();price_checks={};first={};latest=None
    auction=next((e for e in baseline['screenplay_events'] if e['kind']=='auction_result'
                  and e['symbol']=='SH601595'),None)
    with closing(sqlite3.connect(':memory:')) as scratch:
        scratch.executescript(SCHEMA)
        scratch.executemany('INSERT INTO actions VALUES(?,?)',actions)
        for visible,events,_ in polls(day,cutoff,wanted,since=datetime.fromisoformat(start),include_book=chase):
            latest=visible.isoformat()
            for e in events:
                if e['symbol']=='$market' or e.get('match_exclusion')!='completed_bar_observation_only':continue
                counts[e['symbol']]+=1
                if e['end_at'][11:16] in ('09:31','09:32'):
                    first.setdefault(e['symbol'],[]).append({k:e[k] for k in
                        ('end_at','open','close','low','high','bar_amount_yuan','received_at','observed_at','source') if k in e})
            clocks=[dict(symbol=o['symbol'],day=day,kind='clock',end_at=latest)
                    for o in _orders(baseline,day) if o['status']=='pending']
            fills,_=intraday.match_book(ledger,scratch,baseline,events+clocks,visible)
            trials.extend(fills)
            for order in _orders(baseline,day):
                stats=price_checks.setdefault(order['id'],dict(eligible_bars=0,sealed_upper_bars=0,min_low=None))
                for e in events:
                    if (e['kind']!='minute' or not e.get('can_match') or e['symbol']!=order['symbol'] or not order.get('triggered_at')
                            or e['start_at']<order['triggered_at'] or e['end_at'][11:16]>order['execution']['end']
                            or order.get('filled_at') and e['end_at']>order['filled_at']):continue
                    if e['observed_at']>day+'T'+order['execution']['end']+':00+08:00':continue
                    stats['eligible_bars']+=1
                    stats['sealed_upper_bars']+=int(e['low']>=e['upper']-e['tick']*.1)
                    if stats['min_low'] is None or e['low']<stats['min_low']:
                        stats.update(min_low=e['low'],min_low_bar=e['end_at'],source=e['source'])
    matched=[r['branch'] for r in baseline['screenplay_log'] if 'observations' in r]
    correct={b for b in matched if not baseline['screenplay_branch_state'][b].get('invalid')}
    trial_orders=_orders(baseline,day)
    if chase:trial_orders=[o for o in trial_orders if o['symbol'] in ('SH601595','SH603381') and o.get('position_level',1)==1]
    cost,cost_rows=missed_buys(correct,_orders(actual,day),trial_orders,actual_fills,trials,marks,day)
    log=[]
    for row in baseline['screenplay_log']:
        if 'observations' not in row:continue
        obs={sym:dict(end_at=o['end_at'],price=o['facts'].get('price'),source=o['source'])
             for sym,o in row['observations'].items() if sym!='$market'}
        log.append(dict(branch=row['branch'],visible_at=row['at'],observations=obs))
    replay_orders=[dict(_order_summary(o),price_checks=price_checks[o['id']]) for o in _orders(baseline,day)]
    actual_orders=[_order_summary(o) for o in _orders(actual,day)]
    report.update(cowardice_cost=cost,missed_buys=cost_rows,counterfactual_trades=len(trials),
                  cowardice_status='causal_native_minute_fills_vs_actual' if cost is not None else 'missing_close_or_execution_data')
    report['minute_replay']=dict(as_of=cutoff.isoformat(),last_poll=latest,opening_state_at=opening[0],
        plan=plan['id'],plan_installed_at=plan['installed_at'],completed_bars=dict(counts),first_bars=first,
        recognition=log,branch_states=baseline['screenplay_branch_state'],orders=replay_orders,trades=trials,
        actual_orders=actual_orders,actual_trades=actual_fills,
        revision_1000='Flash 将 recognition 和 invalidations 返回为字符串，原修订未生效。已修为要求 Flash 重新转写。',
        revision_1330='screenplay.revise 检查已有匹配且未失效的分支，跳过修订。排单由 screenplay.observe 在首次匹配时完成。')
    if auction:
        report['minute_replay']['S1_auction']=dict(symbol=auction['symbol'],price=auction['price'],
            previous_close=auction['previous_close'],gap_pct=round(auction['price']/auction['previous_close']-1,8),
            required_gap_pct=.01,opening_proxy_allowed=False,source=auction['source'])
    report['four_items']=dict(scenario=matched,recognized=set(report['matched'])==set(matched),
        actually_queued=len(actual_orders),actually_filled=len(actual_fills),pnl_yuan=report['pnl'])
    return report
