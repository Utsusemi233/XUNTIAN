"""Close attribution follows the paper order ID, including FIFO legs of a sale."""
from collections import defaultdict
import re

STEPS={'判断出节点':1,'找不到票':2,'同板块已掉队':2,'买不到':3,'竞价已被顶':3,'赔率不够':4}
LABELS=('判断出节点','找到合适的票','买得到','第二天有人接')
FORMAT='明确放弃的候选逐笔另起一行写“放弃单 S1 SH代码｜卡点｜具体可见依据”；卡点用找不到票、同板块已掉队、买不到、竞价已被顶、赔率不够。对不上号若是节点未成立，独立写“未匹配卡点｜判断出节点｜具体未成立的认法”。'


def short_cycle(action):
    if action.get('holding_cycle','短线')!='短线':
        raise ValueError('纸面仓位只允许短线周期')
    change=r'(?:转为|改为|转作|转做|改做|转按|转成|转)中(?:长)?线'
    text='。'.join(str(action.get(key,'')) for key in ('reason','exit_plan'))
    text=re.sub(r'(?:不准|不得|不许|禁止|不能|不)'+change,'',text)
    if re.search(change,text):raise ValueError('不得将原短线仓转为中线')
    if action.get('action') in ('buy','add'):
        reason=action.get('reason') or action.get('execution',{}).get('basis')
        if not isinstance(reason,str) or not reason.strip():raise ValueError('新开仓缺买入理由')
        action.update(holding_cycle='短线',buy_reason=reason)


def obstacle(reason,evidence):
    step=STEPS[reason]
    return dict(step=step,stage=LABELS[step-1],reason=reason,evidence=evidence)


def positions_at_close(state,trades,marks,day):
    start=state.get('screenplay_start') or {}
    groups={}
    def group(lot):
        origin=lot['origin']
        return groups.setdefault(origin['id'],dict(order_id=origin['id'],symbol=lot['symbol'],buy_day=lot['buy_day'],
            holding_cycle='短线',buy_reason=origin.get('buy_reason') or origin.get('reason'),opening_quantity=0,
            remaining_quantity=0,sold_quantity=0,sale_proceeds=0.,remaining_cost=0.))
    for lot in start.get('lots',[]):
        group(lot)['opening_quantity']+=lot['quantity']
    for lot in state['lots']:
        row=group(lot);row['remaining_quantity']+=lot['quantity'];row['remaining_cost']+=lot['cost']
    for trade in trades:
        for leg in trade.get('sold_lots',[]):
            row=groups.get(leg['order_id'])
            if row is None:continue
            qty=leg['quantity'];row['sold_quantity']+=qty
            row['sale_proceeds']+=qty*(trade['price']-trade['fee']/trade['quantity'])
    for row in groups.values():
        symbol=row['symbol'];mark=marks.get(symbol,{})
        start_mark=start.get('marks',{}).get(symbol,{})
        held=row['remaining_quantity'];opening=row['opening_quantity']
        row['closing_price']=mark.get('price') if mark.get('day')==day and mark.get('phase') in ('close','closing_auction') else None
        row['day_pnl']=None
        if held and row['closing_price'] is None:continue
        end=held*(row['closing_price'] or 0)
        if row['buy_day']==day:row['day_pnl']=round(end-row['remaining_cost'],2)
        elif opening==held+row['sold_quantity'] and start_mark.get('price') and start_mark.get('phase') in ('close','closing_auction'):
            row['day_pnl']=round(end+row['sale_proceeds']-opening*start_mark['price'],2)
    return list(groups.values())


def attribute(state,report,trades,marks):
    day=report['day'];plan=state['screenplay_plan']
    ledger_orders={o['id']:o for o in state['orders'] if o.get('execute_day')==day}
    fills=defaultdict(list)
    for trade in trades:fills[trade['order_id']].append(trade)
    rows=[];unexplained=[]
    def skipped(row,why):
        row['obstacle']=why
        if why:return
        row['classification']='懦弱成本'
        if row.get('cowardice_cost') is None:unexplained.append(row['order_id'])
    costs=report.get('missed_buys',{})
    for key in dict.fromkeys([*ledger_orders,*fills,*costs]):
        order=ledger_orders.get(key,{})
        if order.get('action')=='hold' and key not in fills:continue
        legs=fills[key];first=legs[0] if legs else {}
        symbol=first.get('symbol') or order.get('symbol') or costs.get(key,{}).get('symbol')
        side=first.get('side') or ('buy' if order.get('action') in ('buy','add') or key in costs else 'sell')
        qty=sum(t['quantity'] for t in legs)
        row=dict(order_id=key,symbol=symbol,side=side,branch=order.get('screenplay_branch'),
            entry_type=order.get('entry_type') or first.get('entry_type'),tactic=order.get('tactic'),holding_cycle='短线',
            buy_reason=first.get('buy_reason') or order.get('buy_reason') or (order.get('reason') if side=='buy' else None),
            decided_at=order.get('decided_at'),status=order.get('status','filled' if legs else 'replay_only'),
            quantity=qty,fills=[{k:t[k] for k in ('recorded_at','quantity','price','fee','source','sold_lots') if k in t} for t in legs],
            pnl=None)
        row.update(costs.get(key,{}))
        if legs and side=='sell':row['pnl']=round(sum(t['pnl'] for t in legs),2)
        mark=marks.get(symbol,{})
        if legs and side=='buy' and mark.get('day')==day and mark.get('phase') in ('close','closing_auction'):
            row['pnl']=round(qty*mark['price']-sum(t['notional']+t['fee'] for t in legs),2)
        if not qty and side=='buy':
            reasons=[order.get(k) for k in ('prior_wait_reason','reason_pending','reason')]
            why=None
            for reason in reasons:
                if reason in ('sealed_upper_limit','one_tick_not_crossed','ask_above_trigger_limit','insufficient_observed_execution_quantity','cash_after_actual_costs'):
                    why=obstacle('买不到',reason);break
                if reason=='screenplay_invalidated' and order.get('voided_at'):
                    why=obstacle('判断出节点',dict(at=order['voided_at'],invalidations=order.get('screenplay_context',{}).get('invalidations')));break
            skipped(row,why)
        rows.append(row)
    narrative=plan.get('narrative','')
    for i,(branch,symbol,tail) in enumerate(re.findall(
            r'(?m)^[ \t*-]*放弃单\s+(S\d+)\s+((?:SH|SZ|BJ)\d{6})([^\n]*)',narrative)):
        if branch not in report['matched']:continue
        parts=[v.strip() for v in re.split('[｜|]',tail)]
        reason,evidence=(parts[1:]+['',''])[:2]
        row=dict(order_id=f"{plan['id']}:{branch}:skip:{i}",branch=branch,symbol=symbol,status='放弃',quantity=0)
        skipped(row,obstacle(reason.strip(),evidence.strip()) if reason.strip() in STEPS and evidence.strip() else None)
        rows.append(row)
    if not state['lots'] and not any(r['side']=='buy' for r in rows if 'side' in r):
        row=dict(order_id=plan['id']+':cash',status='空仓',quantity=0)
        assessments=[report['recognition_assessment'].get(b['id']) for b in plan['scenarios']]
        note=re.search(r'未匹配卡点\s*[｜|]\s*判断出节点\s*[｜|]([^\n]+)',narrative)
        why=obstacle('判断出节点',note[1].strip()) if note and all(v in ('not_matched','invalid_before_match') for v in assessments) else None
        skipped(row,why);rows.append(row)
    report['order_review']=rows
    report['positions_by_order']=positions_at_close(state,trades,marks,day)
    report['unpriced_cowardice_orders']=unexplained
    if unexplained:
        report.update(priced_cowardice_cost=round(sum(r['cowardice_cost'] for r in costs.values()),2),cowardice_cost=None,
                      cowardice_status=f'{len(unexplained)}笔缺四步依据与可成交重放价，计入懦弱成本待估')
