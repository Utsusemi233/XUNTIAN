"""Conservative all-day matcher. Paper activation remains off until #29-6 rehearsal."""
from bisect import bisect_left, bisect_right
from datetime import datetime, time
import copy

from . import conditions, policy29
from .rule29 import crossed_limit, exit_intent, Parameters

PAPER_ENABLED=True
PAPER_NOT_BEFORE='2026-11-09'  # Appendix IV supersedes the original 11/16 gate.


def enabled(day):return PAPER_ENABLED and day>=PAPER_NOT_BEFORE


def phase(at):
    t=at.time().replace(tzinfo=None,microsecond=0)
    if time(9,15)<=t<time(9,25):return 'opening_auction_ordering'
    if t==time(9,25):return 'opening_auction'
    if time(9,30)<=t<time(11,30) or time(13)<=t<time(14,57):return 'continuous'
    if time(14,57)<=t<time(15):return 'closing_auction_ordering'
    if t==time(15):return 'closing_auction'
    return 'closed'


def event_status(event,cutoff,*,replay=False,for_observation=False,allow_research_five_minutes=False):
    from .ledger import instant,now
    required=('symbol','day','end_at','observed_at','source','kind')
    if any(not event.get(k) for k in required):return 'missing_event_source_or_clock'
    end=instant(event['end_at']);observed=instant(event['observed_at'])
    if observed>(now() if replay else cutoff) or end>cutoff:return 'event_not_yet_visible'
    if end.date().isoformat()!=event['day']:return 'event_date_mismatch'
    if not replay and event['day']!=cutoff.date().isoformat():return 'not_current_live_day'
    if not event.get('can_match',False):return event.get('match_exclusion') or 'source_not_qualified_for_execution'
    if event.get('price_basis')!='unadjusted':return 'unverified_price_basis'
    if event['kind']=='minute':
        start=instant(event['start_at'])
        if start>=end or start.date()!=end.date():return 'invalid_bar_window'
        interval=5 if replay and allow_research_five_minutes and event.get('interval_minutes')==5 else 1
        if event.get('interval_minutes')!=interval:return 'requires_actual_one_minute_bar'
        if (end-start).total_seconds()!=60*interval:return 'not_a_one_minute_window'
        if phase(start)!='continuous':return 'minute_crosses_auction_or_break'
        t=end.time().replace(tzinfo=None)
        if not (time(9,30)<t<=time(11,30) or time(13)<t<=time(14,57)):
            return 'minute_crosses_auction_or_break'
        if not all(conditions.numeric(event.get(k)) and event[k]>0 for k in ('open','high','low','close','volume_shares')):
            return 'missing_raw_ohlcv'
        if event['low']>min(event['open'],event['close']) or event['high']<max(event['open'],event['close']):return 'invalid_ohlc'
    elif event['kind']=='auction_result':
        if phase(end) not in ('opening_auction','closing_auction') or event.get('auction_price_verified') is not True:
            return 'unverified_auction_result'
        if not conditions.numeric(event.get('volume_shares')) or event['volume_shares']<=0:return 'missing_auction_matched_volume'
    elif event['kind']=='price_point':
        expected={'open':time(9,30),'close':time(15)}.get(event.get('point'))
        if expected is None or end.time().replace(tzinfo=None)!=expected:return 'not_actual_open_or_close_point'
        if not conditions.numeric(event.get('price')) or event['price']<=0:return 'missing_actual_point_price'
        if not replay and (cutoff-end).total_seconds()>60:return 'price_point_execution_window_missed'
    elif event['kind']=='quote':
        if phase(end)!='continuous':return 'quote_outside_continuous_session'
        # A supplier update can be observed late. It remains an observation,
        # not a new market quote under a later local clock.
        if observed>end and (observed-end).total_seconds()>60:return 'stale_live_quote'
    else:return 'unknown_market_event'
    if not for_observation and any(not conditions.numeric(event.get(k)) or event[k]<=0 for k in ('upper','lower')):
        return 'missing_actual_daily_price_limits'
    return None


def order_window(order,event):
    from .ledger import instant
    ex=order['execution'];end=instant(event['end_at'])
    start=instant(event.get('start_at',event['end_at']))
    ready=max(instant(order.get(k) or order['decided_at']) for k in ('triggered_at','board_confirmed_at'))
    if start<ready:return 'event_started_before_order_or_trigger'
    if ex.get('unresolved_text'):return 'unresolved_text_condition'
    if start.time().replace(tzinfo=None)<conditions.clock(ex['start']) or end.time().replace(tzinfo=None)>conditions.clock(ex['end']):
        return 'outside_order_window'
    if ex.get('valid_from') and start<instant(ex['valid_from']):return 'before_order_validity'
    if ex.get('valid_until') and end>instant(ex['valid_until']):return 'after_order_validity'
    actual_phase='continuous' if event['kind']=='minute' or event.get('point')=='open' else phase(end)
    if ex.get('phase','any') not in ('any',actual_phase):return 'different_order_phase'
    return None


def match_price(order,event,*,replay=False):
    from .ledger import instant,etf
    reason=order_window(order,event)
    if reason:return None,reason
    if not replay and event['kind']=='minute' and event.get('observed_at'):
        deadline=instant(event['day']+'T'+order['execution']['end']+':00+08:00')
        if instant(event['observed_at'])>deadline:return None,'receipt_after_order_window'
    ex=order['execution'];end=instant(event['end_at'])
    ready=instant(order.get('triggered_at',order['decided_at']))
    if order.get('screenplay_id') and event['kind'] in ('price_point','auction_result') and ready>=end:return None,'screenplay_confirmed_wait_next_price_event'
    side='buy' if order['action'] in ('buy','add') else 'sell'
    tick=event.get('tick',.001 if etf(order['symbol']) else .01)
    upper,lower=event['upper'],event['lower']
    if event['kind']=='minute':
        low,high=event['low'],event['high']
        sealed=(low>=upper-tick*.1) if side=='buy' else (high<=lower+tick*.1)
    elif event['kind']=='quote':
        price=event.get('ask_price1' if side=='buy' else 'bid_price1')
        if not conditions.numeric(price) or price<=0:return None,'missing_executable_book_side'
        low=high=price
        sealed=price>=upper-tick*.1 if side=='buy' else price<=lower+tick*.1
    else:
        price=event.get('price')
        if not conditions.numeric(price) or price<=0:return None,'missing_verified_auction_price'
        low=high=price
        sealed=price>=upper-tick*.1 if side=='buy' else price<=lower+tick*.1
    if sealed:return None,'sealed_upper_limit' if side=='buy' else 'sealed_lower_limit'
    limit=ex.get('limit_price')
    if limit is not None:
        if not lower<=limit<=upper:return None,'limit_outside_daily_band'
        if order.get('price_trigger') and side=='buy':
            if event['kind']=='quote':
                return (float(price),None) if price<=limit else (None,'ask_above_trigger_limit')
            if event['kind']=='minute' and event['open']<=limit and event['open']<upper-tick*.1:
                return float(event['open']),None
        if event['kind']=='quote':return None,'limit_order_waits_for_verified_minute_crossing'
        if event['kind'] in ('price_point','auction_result'):
            if event['kind']=='auction_result' and ready>=end:return None,'order_not_before_auction_match'
            crossed=price<=limit-tick if side=='buy' else price>=limit+tick
            return (float(price),None) if crossed else (None,'one_tick_not_crossed')
        if not crossed_limit(side,limit,low,high,tick):return None,'one_tick_not_crossed'
        return float(limit),None
    if event['kind']=='minute':
        # No intraminute path is invented: a standing market instruction pays
        # the adverse observed extreme, with the explicit slippage cost added.
        return float(high if side=='buy' else low),None
    return float(low),None


def _size(ledger,s,order,price,day):
    from .ledger import quantity_for,sell_quantity,etf
    from .stance_positions import active as stance_policy,valuation_marks
    lots=[l for l in s['lots'] if (l['sleeve'],l['symbol'])==(order['sleeve'],order['symbol']) and
        (not order.get('origin_order_id') or l['origin']['id']==order['origin_order_id'])]
    quantity=sum(l['quantity'] for l in lots)
    policy=stance_policy(s)
    marks=valuation_marks(s,day) if policy else s['marks']
    if any(l['symbol'] not in marks for l in s['lots']):return 0,'missing_held_valuation'
    valuation=dict(s,marks={**marks,order['symbol']:dict(price=price)})
    view=ledger._view(valuation,day);nav=view['known_equity']
    if order['action'] not in ('buy','add'):
        wanted=order.get('requested_quantity')
        if wanted is None:wanted=max(0.,quantity-order['target_weight']*nav/price)
        if wanted>quantity:return wanted,None
        return sell_quantity(order['symbol'],wanted,quantity,quantity),None
    asset=order['symbol'];theme=policy29.theme(order)
    asset_value=sum(l['quantity']*price for l in s['lots'] if l['symbol']==asset)
    theme_value=sum(l['quantity']*valuation['marks'][l['symbol']]['price'] for l in s['lots'] if policy29.theme(l['origin'])==theme)
    target=max(0.,order['target_weight']*order.get('budget_equity',nav)-quantity*price)
    if etf(asset):asset_room=nav-asset_value
    else:
        mean=s.get('permissions',{}).get('stock_liquidity',{}).get(asset,{}).get('amount5_mean_yuan')
        if mean is None:return 0,'missing_prior5_amount'
        asset_room=min((.40 if policy else .12)*nav,.02*mean)-asset_value
    theme_room=(nav if s['portfolio_id'].startswith('benchmark-') else policy.get('theme',.30)*nav)-theme_value
    if policy:
        total_value=nav-s['cash']
        asset_room=min(asset_room,policy['total']*nav-total_value,
                       order['target_weight']*nav-asset_value)
    # The reserve includes commission, tax/transfer and slippage; _fill checks
    # the actual amount again. Existing holdings are never forcibly sold here.
    budget=max(0.,min(target,asset_room,theme_room,s['cash']-5)/(1+.00181))
    return quantity_for(asset,budget/price),None


def _exit_orders(ledger,s,event,visible):
    from .ledger import instant,stamp,etf
    day=event['day'];asset=event['symbol'];created=[]
    if s.get('screenplay_plan') and s['portfolio_id']=='trader-xuntian-v1':return created
    groups={}
    for lot in s['lots']:
        if lot['symbol']==asset:groups.setdefault((lot['sleeve'],lot['origin']['id']),[]).append(lot)
    for (sleeve,parent),lots in groups.items():
        origin=lots[0].get('exit_origin',lots[0]['origin'])
        kind=conditions.ENTRY_TYPES.get(origin.get('entry_type'))
        if not kind:continue
        if any(o['status']=='pending' and o.get('origin_order_id')==parent for o in s['orders']):continue
        qty=sum(l['quantity'] for l in lots);entry=sum(l['cost'] for l in lots)/qty
        parameters=Parameters(**origin.get('exit_conditions',{}).get('parameters',{}))
        observed=conditions.facts(event,entry)
        details=origin.get('exit_conditions',{})
        facts=dict(event,day=day,timestamp=stamp(visible),holding_session=
            bisect_right(ledger.calendar,day)-bisect_right(ledger.calendar,lots[0]['buy_day']),
            session_complete=event.get('point')=='close' or event['kind']=='auction_result' and phase(instant(event['end_at']))=='closing_auction')
        for key in conditions.EXIT_FACTS:
            if key in details:facts[key]=conditions.compare(details[key],observed)
        for key in ('mainline_state','divergence_episode','promoted','broken_board'):
            if key in event:facts[key]=event[key]
        for key in ('breakeven_limit','exit_limit','long_trend_basis'):
            if key in details:facts[key]=details[key]
        if details.get('auction_limit') and phase(instant(event['end_at'])) in ('opening_auction_ordering','opening_auction'):
            facts.update(planned_auction_sale=True,auction_limit_gap=details['auction_limit']/entry-1,exit_limit=details['auction_limit'])
        position=dict(buy_type=kind,entry_day=lots[0]['buy_day'],quantity=qty,
            sellable_quantity=sum(l['quantity'] for l in lots if l['buy_day']<day),board_lot=100,
            reduced_divergence_episodes=lots[0].get('reduced_divergence_episodes',[]))
        intent=exit_intent(position,facts,parameters)
        for l in lots:l['last_exit_assessment']=intent
        if intent['status'] not in ('sell_proposal','void_t_plus_one'):continue
        identity='exit:'+parent+':'+intent['reason']+':'+str(intent.get('divergence_episode') or day)
        if any(o['id']==identity for o in s['orders']):continue
        o=copy.deepcopy(origin)
        o.update(id=identity,origin_order_id=parent,action='sell' if intent['desired_fraction']==1 else 'reduce',
            requested_quantity=intent['requested_quantity'],target_weight=0.,execute_day=day,decided_at=stamp(visible),
            reason=intent['reason'],status='pending',mandatory=True,exit_intent=intent,
            execution=dict(type='limit',start='09:15',end='15:00',phase='any',limit_price=intent['limit'],when=[],
                basis=str(origin.get('execution',{}).get('basis') or origin.get('reason',''))+'；原买型退出：'+intent['reason']))
        if intent['reason']=='planned_auction_within_one_percent':
            o['execution'].update(end='09:25',phase='opening_auction')
        o.pop('triggered_at',None);o.pop('condition',None)
        if intent['status']=='void_t_plus_one':o.update(status='void',reason='T1_sellable_quantity_exceeded',actual_quantity=0.,sellable_quantity=position['sellable_quantity'])
        s['orders'].append(o);created.append(o)
    return created


def match_book(ledger,db,s,events,cutoff,*,replay=False):
    from .ledger import instant,stamp
    trades=[];checks=[]
    # Polls return the member bars together. Evaluate an at-least-N clause
    # only after all closed bars of that label in the poll are visible.
    closed_batches={}
    for event in events:
        if event.get('match_exclusion')=='completed_bar_observation_only':
            closed_batches.setdefault(event['end_at'],[]).append(event)
    auction=[e for e in events if e.get('match_exclusion')=='auction_observation_only'
             and e['day'] in ledger.calendar and e['day']==cutoff.date().isoformat()
             and instant(e['end_at'])<=instant(e['observed_at'])<=cutoff and cutoff.strftime('%H:%M')<'09:30'
             and event_status(dict(e,can_match=True),cutoff,for_observation=True) is None]
    if auction:
        from .screenplay import observe
        existing={(e['symbol'],e['end_at']) for e in s.get('screenplay_events',[]) if e.get('kind')=='auction_result'}
        if any((e['symbol'],e['end_at']) not in existing for e in auction):
            observe(ledger,s,auction[-1],cutoff,batch=auction)
    for event in sorted(events,key=lambda e:(e.get('end_at',''),e.get('symbol',''))):
        if event.get('match_exclusion')=='auction_observation_only':continue
        if event.get('kind')=='clock':
            at=instant(event['end_at'])
            if at<=cutoff and event['day']==at.date().isoformat() and event['day'] in ledger.calendar and phase(at)!='closed' and (replay or event['day']==cutoff.date().isoformat()):
                _expire(s,event['day'],at)
                _exit_orders(ledger,s,event,at)
            continue
        if event.get('match_exclusion')=='completed_bar_observation_only':
            batch=closed_batches.pop(event['end_at'],[])
            known=[item for item in batch if item.get('kind')=='minute' and item['day'] in ledger.calendar
                   and item['day']==cutoff.date().isoformat() and
                   instant(item['end_at'])<=instant(item['confirmed_by'])<=instant(item['observed_at'])<=cutoff]
            if known:
                from .screenplay import observe
                visible=max(instant(item['observed_at']) for item in known)
                observe(ledger,s,known[-1],visible,batch=known)
                # These completed observations can confirm a named condition.
                # No price from this observation-only batch enters match_price.
                by_symbol={item['symbol']:item for item in known}
                for order in s['orders']:
                    if (order.get('execution',{}).get('limit_price_ref') or {}).get('field')=='trigger_price':continue
                    window=order.get('submission_window')
                    board=bool((s.get('screenplay_plan') or {}).get('position_policy') and order.get('entry_type')=='打板/接力' and order['action'] in ('buy','add'))
                    if board and not window:window=[order['execution']['start'],order['execution']['end']]
                    item=by_symbol.get(order['symbol'])
                    if (not window or order['status']!='pending' or not item
                            or order.get('execute_day')!=item['day'] or not order.get('screenplay_id')):continue
                    facts=s['screenplay_observations'][item['symbol']]['facts']
                    if board and any(item.get(k) in (True,'出货板') for k in ('distribution_warning','distribution_label','board_class')):
                        order.update(status='void',reason='distribution_board');continue
                    status,reason=conditions.validity(order,facts,state=s,at=visible)
                    if status=='void':
                        order.update(status='void',reason=reason,voided_at=stamp(visible),actual_quantity=0.)
                        continue
                    branch_state=s['screenplay_branch_state'][order['screenplay_branch']]
                    if (status!='valid' or branch_state.get('validity_status')!='valid' or order.get('triggered_at')
                            or not window[0]<=visible.strftime('%H:%M')<=window[1] or order_window(order,item)):continue
                    if board and order.get('position_level',1)==1 and not order.get('board_confirmed_at'):
                        from .stance_positions import board_eligible
                        if not board_eligible(order,item,facts):continue
                        order['board_confirmed_at']=stamp(visible)
                    if (conditions.gates(order,s,visible) is True and
                            conditions.matched(order['execution']['when'],facts,state=s,day=item['day'],at=visible) is True):
                        order.update(triggered_at=stamp(visible),reason_pending='condition_confirmed_wait_qualified_price')
            continue
        if event.get('entry_book_verified') and any(o.get('price_trigger') and o['status']=='pending' and
                o['symbol']==event['symbol'] and o['execute_day']==event['day'] for o in s['orders']):
            event=dict(event,can_match=True,entry_book_only=True)
        reason=event_status(event,cutoff,replay=replay)
        if reason:
            if reason in ('fallback_auction_open_close_only','missing_actual_daily_price_limits') and event['kind'] in ('quote','price_point') and event_status(dict(event,can_match=True),cutoff,replay=replay,for_observation=True) is None:
                from .screenplay import observe
                observe(ledger,s,event,max(instant(event['end_at']),instant(event['observed_at'])))
            for order in s['orders']:
                if order['status']=='pending' and order['symbol']==event.get('symbol') and order['execute_day']==event.get('day'):
                    if not (reason=='fallback_auction_open_close_only' and event['kind']=='quote' and order.get('last_qualified_native_at')):
                        order['reason_pending']=reason
            checks.append(dict(symbol=event.get('symbol'),end_at=event.get('end_at'),status=reason));continue
        day=event['day'];end=instant(event['end_at']);visible=end if replay else max(end,instant(event['observed_at']))
        _expire(s,day,end)
        if day not in ledger.calendar:checks.append(dict(symbol=event['symbol'],status='not_exchange_session'));continue
        if any(instant(m.get('market_at',m['known_at']))>end for m in s['marks'].values()):
            checks.append(dict(symbol=event['symbol'],status='event_precedes_account_market_state'));continue
        price=event.get('close',event.get('price',event.get('last_price')))
        if not conditions.numeric(price) or price<=0:continue
        ledger._corporate(db,s,day,'open',visible)
        from .screenplay import observe
        if not (event.get('qualification_ref')=='sina_1m_end_received_at_or_after'
                and s.get('screenplay_observations',{}).get(event['symbol'],{}).get('end_at')==event['end_at']):
            observe(ledger,s,event,visible)
        plan=s.get('screenplay_plan') or {}
        if plan.get('day')==day:
            constant=plan.get('constant_fields',{}).get(event['symbol'],{})
            known=s.get('screenplay_observations',{}).get(event['symbol'],{}).get('facts',{})
            auction_facts={k:v for k,v in known.items() if k.startswith('auction_') and v is not None}
            event={**constant,**auction_facts,**event}
        pending=[o for o in s['orders'] if o['status']=='pending' and o['symbol']==event['symbol'] and o['execute_day']==day and
            (not event.get('entry_book_only') or o.get('price_trigger')) and
            (not event.get('conditional_only') or not conditions.opening_compatible(o))]
        old_mark=s['marks'].get(event['symbol'],{})
        used_quantity=old_mark.get('execution_used_quantity',0.) if (
            old_mark.get('market_at')==stamp(end) and old_mark.get('market_event')==event['kind']) else 0.
        for o in sorted(pending,key=lambda row:(row['action'] in ('buy','add'),row['decided_at'],row['id'])):
            from .screenplay import check_pending_order
            if not check_pending_order(s,o,visible):continue
            if o.get('screenplay_id') and s.get('screenplay_branch_state',{}).get(o['screenplay_branch'],{}).get('validity_status')=='unknown':
                o['reason_pending']='screenplay_invalidation_data_missing';continue
            if o['action']=='hold':o.update(status='no_change',actual_quantity=0.);continue
            if 'execution' not in o:o.update(conditions.normalize(o))
            ex=o['execution']
            if event['kind']=='minute':
                o['last_qualified_native_at']=event['end_at'];o['last_qualified_native_observed_at']=event['observed_at']
            if not conditions.resolve_limit(o,event,visible,state=s):
                o['reason_pending']='deferred_limit_quote_missing';continue
            reason=order_window(o,event)
            if reason:o['reason_pending']=reason;continue
            lots=[l for l in s['lots'] if (l['symbol'],l['sleeve'])==(o['symbol'],o['sleeve']) and
                (not o.get('origin_order_id') or l['origin']['id']==o['origin_order_id'])]
            quantity=sum(l['quantity'] for l in lots)
            entry=sum(l['cost'] for l in lots)/quantity if quantity else None
            if conditions.gates(o,s,visible) is not True:o['reason_pending']='order_time_or_cross_symbol_gate_not_met';continue
            validity,reason=conditions.validity(o,conditions.facts(event,entry),state=s,at=visible)
            if validity=='void':
                o.update(status='void',reason=reason,voided_at=stamp(visible),actual_quantity=0.);continue
            if validity=='wait':o['reason_pending']=reason;continue
            if plan.get('position_policy') and o.get('entry_type')=='打板/接力' and o['action'] in ('buy','add'):
                from .stance_positions import board_eligible
                if any(event.get(k) in (True,'出货板') for k in ('distribution_warning','distribution_label','board_class')):
                    o.update(status='void',reason='distribution_board');continue
                if event.get('mainline_state') not in (None,'主升',2):
                    o['reason_pending']='mainline_no_longer_rising';continue
                if o.get('position_level',1)==1 and not o.get('board_confirmed_at'):
                    facts=s.get('screenplay_observations',{}).get(o['symbol'],{}).get('facts',{})
                    if board_eligible(o,event,facts):o['board_confirmed_at']=stamp(visible)
                    o['reason_pending']='board_confirmed_wait_next_price' if o.get('board_confirmed_at') else 'board_class_or_phase_not_confirmed'
                    continue
            if ex.get('when') and not o.get('triggered_at'):
                window=o.get('submission_window')
                if window and not window[0]<=visible.strftime('%H:%M')<=window[1]:
                    o['reason_pending']='outside_submission_window';continue
                reason=order_window(o,event)
                if reason:o['reason_pending']=reason;continue
                lots=[l for l in s['lots'] if (l['symbol'],l['sleeve'])==(o['symbol'],o['sleeve']) and
                    (not o.get('origin_order_id') or l['origin']['id']==o['origin_order_id'])]
                quantity=sum(l['quantity'] for l in lots)
                entry=sum(l['cost'] for l in lots)/quantity if quantity else None
                met=conditions.matched(ex['when'],conditions.facts(event,entry),state=s,day=day,at=visible)
                if met is not True:o['reason_pending']='condition_data_missing' if met is None else 'condition_not_met';continue
                o['triggered_at']=stamp(visible)
                if event['kind']=='price_point':o['reason_pending']='condition_confirmed_wait_next_price_point';continue
            fill_price,reason=match_price(o,event,replay=replay)
            if reason:o['reason_pending']=reason;continue
            qty,reason=_size(ledger,s,o,fill_price,day)
            if reason:o['reason_pending']=reason;continue
            if qty<=0:o.update(status='no_budget_or_lot',actual_quantity=0.);continue
            side='buy' if o['action'] in ('buy','add') else 'sell'
            capacity=(qty+used_quantity if event['kind']=='price_point' else event.get('ask_quantity1' if side=='buy' else 'bid_quantity1') if event['kind']=='quote' else event.get('volume_shares'))
            if side=='sell':
                sellable=sum(l['quantity'] for l in s['lots'] if l['symbol']==o['symbol'] and l['sleeve']==o['sleeve'] and
                    l['buy_day']<day and (not o.get('origin_order_id') or l['origin']['id']==o['origin_order_id']))
                if qty>sellable:
                    ledger._fill(db,s,o,side,qty,fill_price,day,cutoff,dict(source=event['source'],observed_at=event['observed_at']))
                    continue
            if not conditions.numeric(capacity) or capacity-used_quantity<qty:o['reason_pending']='insufficient_observed_execution_quantity';continue
            quote=dict(source=event['source'],observed_at=event['observed_at'])
            trade=ledger._fill(db,s,o,side,qty,fill_price,day,cutoff,quote)
            if trade is None:continue
            trade.update(execution_at=stamp(end if replay else visible),price_event_at=stamp(end),execution_phase=phase(end) if event['kind']!='minute' else 'continuous',
                market_event=event['kind'],replay=bool(replay),execution=copy.deepcopy(ex))
            # _fill owns accounting and the inserted row; enrich that same row.
            from .ledger import packed
            db.execute('UPDATE trades SET body=? WHERE seq=last_insert_rowid()',(packed(trade),))
            trades.append(trade);o.update(status='filled',actual_quantity=qty,filled_at=stamp(end));o.pop('reason_pending',None)
            used_quantity+=qty
            s['marks'][event['symbol']]=dict(price=fill_price,known_at=event['observed_at'],market_at=stamp(end),day=day,phase=phase(end),source=event['source'])
            episode=o.get('exit_intent',{}).get('divergence_episode')
            if episode:
                for lot in s['lots']:
                    if lot['origin']['id']==o.get('origin_order_id'):
                        lot.setdefault('reduced_divergence_episodes',[]).append(episode)
        s['marks'][event['symbol']]=dict(price=price,known_at=event['observed_at'],market_at=stamp(end),day=day,phase=phase(end),source=event['source'],
            market_event=event['kind'],execution_used_quantity=used_quantity)
        _exit_orders(ledger,s,event,visible)
        view=ledger._view(s,day);s['peak_equity']=max(s['peak_equity'],view['known_equity'])
    market_symbols={e.get('symbol') for e in events if e.get('kind')!='clock'}
    for order in s['orders']:
        if order['status']=='pending' and order['execute_day']==cutoff.date().isoformat() and order['symbol'] not in market_symbols:
            order['reason_pending']='missing_intraday_market_data'
    return trades,checks


def _expire(s,day,at):
    for order in s['orders']:
        ex=order.get('execution',{})
        if order['status']=='pending' and order['execute_day']==day and (
            ex.get('valid_until') and at>datetime.fromisoformat(ex['valid_until']) or
            ex.get('end') and at.time().replace(tzinfo=None)>conditions.clock(ex['end'])):
            order.update(status='expired',prior_wait_reason=order.get('reason_pending'),reason_pending='order_window_ended')
