"""Two-leg paper T plans consume old sellable inventory and real subsequent bars."""
from copy import deepcopy
from datetime import datetime,time
import json
from . import conditions,policy29

def normalize(action):
    from .ledger import quantity_for,symbol,SLEEVES
    a=deepcopy(action)
    if a.get('action')!='做T' or a.get('sequence') not in ('sell_buy','buy_sell'):raise ValueError('做T须指定sell_buy/buy_sell')
    a['symbol']=symbol(a['symbol'])
    if a.get('sleeve') not in SLEEVES or not a.get('reason'):raise ValueError('做T须指定已有账本及原交易理由')
    quantity=a.get('quantity')
    if not conditions.numeric(quantity) or quantity<=0 or quantity_for(a['symbol'],quantity)!=quantity:raise ValueError('做T数量须符合原生买入手数')
    for side in ('sell','buy'):
        leg=conditions.normalize(dict(symbol=a['symbol'],sleeve=a['sleeve'],action=side,target_weight=0,reason=a['reason'],execution=a['execution'][side]))
        if leg['execution'].get('type')!='limit' or not conditions.numeric(leg['execution'].get('limit_price')) or leg['execution']['limit_price']<=0:raise ValueError('做T两腿各须明确单一限价和时段')
        a['execution'][side]=leg['execution']
    return a

def sellable(state,symbol,sleeve,day):
    return sum(l['quantity'] for l in state['lots'] if l['symbol']==symbol and l['sleeve']==sleeve and l['buy_day']<day and l.get('available_day',l['buy_day'])<=day)

def install(state,identity,decided_at,day,action):
    plans=state.setdefault('t_plans',{})
    if identity in plans:
        if any(plans[identity][k]!=v for k,v in dict(day=day,decided_at=decided_at,request=action).items()):raise ValueError('T identity reused with different causal input')
        return plans[identity]
    normalize(action)
    symbol=action['symbol'];sleeve=action['sleeve'];quantity=action.get('quantity')
    reserved=sum(p['quantity'] for p in plans.values() if p['day']==day and p['request']['symbol']==symbol and p['request']['sleeve']==sleeve and p['status'] in ('pending','first_filled') and (not p['fills'] or p['fills'][0]['side']=='buy'))
    if quantity>sellable(state,symbol,sleeve,day)-reserved:raise ValueError('做T只可使用未被占用的已有可卖仓，不能卖当日新仓')
    if symbol in state.get('permissions',{}).get('restrictions',{}).get('excluded_stocks',[]):raise ValueError('Owner停止股票不可做T回买')
    parent=dict(id=identity,day=day,decided_at=decided_at,request=deepcopy(action),quantity=float(quantity),status='pending',fills=[])
    origins=[l['origin'] for l in state['lots'] if l['symbol']==symbol and l['sleeve']==sleeve]
    parent['origin']=deepcopy(origins[0]);parent['original_quantity']=sum(l['quantity'] for l in state['lots'] if l['symbol']==symbol and l['sleeve']==sleeve)
    plans[identity]=parent;return parent

def queue(ledger,book,identity,decided_at,day,action):
    from .ledger import instant,now
    at=instant(decided_at)
    if at>now() or day not in ledger.calendar or at.date().isoformat()>day:raise ValueError('Invalid T session/decision clock')
    with ledger.write() as db:
        state=ledger._get(db,book)
        if at<instant(state['known_at']):raise ValueError('T decision predates account state')
        parent=install(state,identity,decided_at,day,action);ledger._save(db,state,at,'T_PLAN')
        return deepcopy(parent)

def expire(state,at):
    day=at.date().isoformat()
    for parent in state.get('t_plans',{}).values():
        if parent['status'] in ('pending','first_filled') and (parent['day']<day or parent['day']==day and at.time().replace(tzinfo=None)>=time(15)):
            parent['status']='partial_expired' if parent['fills'] else 'expired'
            parent['closed_at']=at.isoformat()

def _buy_room(ledger,state,parent,price,day):
    if any(l['symbol'] not in state['marks'] for l in state['lots']):return 'missing_held_valuation'
    a=parent['request'];symbol=a['symbol'];valuation=dict(state,marks={**state['marks'],symbol:dict(price=price)})
    nav=ledger._view(valuation,day)['known_equity'];quantity=parent['quantity'];current=sum(l['quantity'] for l in state['lots'] if l['symbol']==symbol)
    limits=ledger._limits(state,nav);mean=state.get('permissions',{}).get('stock_liquidity',{}).get(symbol,{}).get('amount5_mean_yuan')
    if mean is None:return 'missing_prior5_amount'
    position=(current+quantity)*price
    if position>.02*mean+1e-8:return 'stock_capacity'
    cap=min(limits.get('stock',.12),max(parent['original_quantity']*price/nav,parent['origin'].get('target_weight',0)))
    if position>cap*nav+1e-8:return 'stock_position_cap'
    theme=policy29.theme(parent['origin']);theme_value=sum(l['quantity']*valuation['marks'][l['symbol']]['price'] for l in state['lots'] if policy29.theme(l['origin'])==theme)
    if theme_value+quantity*price>limits.get('theme',.3)*nav+1e-8:return 'theme_position_cap'
    total=sum(l['quantity']*valuation['marks'][l['symbol']]['price'] for l in state['lots'])
    if total+quantity*price>limits.get('total',1)*nav+1e-8:return 'total_position_cap'
    if quantity*price*1.00181+5>state['cash']:return 'cash_after_actual_costs'
    return None

def process(ledger,db,state,events,cutoff,*,replay=False):
    from .intraday import event_status,match_price
    trades=[];checks=[];used={}
    for event in sorted(events,key=lambda e:(e.get('end_at',''),e.get('symbol',''))):
        if event.get('kind')=='clock':continue
        reason=event_status(event,cutoff,replay=replay,allow_research_five_minutes=True)
        if reason:continue
        day=event['day'];end=datetime.fromisoformat(event['end_at']);key=(event['symbol'],event['end_at'])
        mark=state['marks'].get(event['symbol'],{})
        used.setdefault(key,mark.get('execution_used_quantity',0) if mark.get('market_at')==event['end_at'] else 0)
        for parent in state.get('t_plans',{}).values():
            if parent['day']!=day or parent['request']['symbol']!=event['symbol'] or parent['status'] not in ('pending','first_filled') or parent.get('last_event')==event['end_at']:continue
            parent['last_event']=event['end_at'];a=parent['request'];index=len(parent['fills']);side=a['sequence'].split('_')[index]
            if index==0 and parent['quantity']>sellable(state,a['symbol'],a['sleeve'],day):
                parent.update(status='cancelled',reason='old_sellable_inventory_changed');continue
            order=deepcopy(parent['origin']);order.update(id=parent['id']+':'+str(index),decision_id=parent['id'],symbol=a['symbol'],sleeve=a['sleeve'],
                action=side,target_weight=0 if side=='sell' else parent['origin'].get('target_weight',.05),execute_day=day,decided_at=parent['decided_at'],
                rules_version='v31-supp7-T',reason=a['reason'],references=parent['origin'].get('references',[]),execution=deepcopy(a['execution'][side]))
            if index:order['triggered_at']=parent['fills'][-1]['filled_at']
            if parent.get('condition_trigger'):order['triggered_at']=parent['condition_trigger']
            if parent.get('screenplay_id') and day>='2026-11-11':
                from .screenplay import check_pending_order
                order.update(screenplay_id=parent['screenplay_id'],screenplay_branch=parent['screenplay_branch'])
                visible=end if replay else max(end,datetime.fromisoformat(event['observed_at']))
                passed=check_pending_order(state,order,visible)
                parent['invalidation_check']=order['invalidation_check']
                if not passed:
                    if order.get('status')=='void':
                        parent.update(status='partial_cancelled' if index else 'cancelled',reason=order['reason'])
                    else:parent['wait_reason']=order['reason_pending']
                    continue
            if conditions.gates(order,state,end) is not True:parent['wait_reason']='order_time_or_cross_symbol_gate_not_met';continue
            ready,why=conditions.validity(order,conditions.facts(event),state=state,at=end)
            if ready!='valid':parent['wait_reason']=why;continue
            if order['execution'].get('when') and not parent.get('condition_trigger'):
                if conditions.matched(order['execution']['when'],conditions.facts(event),state=state,day=day,at=end) is not True:parent['wait_reason']='condition_not_met';continue
                parent['condition_trigger']=event['end_at'];continue
            price,reason=match_price(order,event,replay=replay)
            if reason:parent['wait_reason']=reason;continue
            quantity=parent['quantity'];capacity=event.get('volume_shares')
            if not conditions.numeric(capacity) or capacity-used[key]<quantity:parent['wait_reason']='insufficient_observed_execution_quantity';continue
            if side=='buy':
                reason=_buy_room(ledger,state,parent,price,day)
                if reason:parent['wait_reason']=reason;continue
            if side=='sell' and quantity>sellable(state,a['symbol'],a['sleeve'],day):parent['wait_reason']='T1_old_inventory_unavailable';continue
            trade=ledger._fill(db,state,order,side,quantity,price,day,end,dict(source=event['source'],observed_at=event['observed_at']))
            if trade is None:parent['wait_reason']=order.get('reason_pending');continue
            used[key]+=quantity;trade.update(t_plan=parent['id'],t_leg=index+1)
            from .ledger import packed
            db.execute('UPDATE trades SET body=? WHERE seq=last_insert_rowid()',(packed(trade),))
            order.update(status='filled',actual_quantity=quantity,filled_at=event['end_at']);state['orders'].append(order)
            parent['fills'].append(dict(order_id=order['id'],side=side,quantity=quantity,price=price,filled_at=event['end_at']))
            parent['status']='completed' if len(parent['fills'])==2 else 'first_filled';parent.pop('condition_trigger',None);trades.append(trade)
            state['marks'][a['symbol']]=dict(price=event.get('close',event.get('price',price)),known_at=event['observed_at'],market_at=event['end_at'],day=day,phase='continuous',source=event['source'],execution_used_quantity=used[key])
            checks.append(dict(t_plan=parent['id'],status=parent['status'],leg=index+1))
    expire(state,cutoff);return trades,checks
