"""Marketable paper buys authorised after the 11/9 session."""
from copy import deepcopy
from decimal import Decimal, ROUND_FLOOR
import re

from . import conditions

REFERENCE={'field':'trigger_price','premium':.01,'cap':'upper_limit'}
GUIDE='写明原买点。认法成立且现价越过原买点时走“超预期追入”，按试错10%买入。买单限价取触发时现价上浮1%，最高为当日涨停价，按报价档向下取整。'


def static_veto(text):
    return bool(re.search(r'(?:超(?:过|出)?(?:原|静态)?(?:报价)?(?:限价|封顶|上限)|(?:报价|现价|price)\s*(?:[>＞]|高于|超过)\s*[\d.]+元?)\s*(?:则|即|就)?\s*(?:撤(?:单)?|不追|取消)',text or ''))


def only_veto(text):
    return static_veto(text) and not re.search(r'且|同时|跌破|失守|主线|退潮|支撑|封死|未成交|时段|到期',text)


def compile_plan(plan,*,symbols=None,execute_day=''):
    plan['position_policy']['entry_price_rule']=GUIDE
    for branch in plan['scenarios']:
        for order in branch['actions']:
            if order['action'] not in ('buy','add'):continue
            if symbols is not None and order['symbol'] not in symbols:continue
            ex=order['execution']
            if execute_day>='2026-11-13':
                text=' '.join(str(x or '') for x in (order.get('entry_source'),order.get('reason'),ex.get('basis')))
                point=re.search(r'原买点\s*[=:：为]?\s*(\d+(?:\.\d+)?)',text)
                if point:order['original_buy_point']=float(point[1])
                caps={float(n) for n in re.findall(r'(?:原?限价|原?封顶(?:价)?|追价上限)\s*[=:：为]?\s*(\d+(?:\.\d+)?)',text)}
                caps.update(float(n) for n in re.findall(r'(?:现价|报价|price)\s*(?:>|＞|超过|高于)\s*(\d+(?:\.\d+)?)\s*(?:元)?\s*(?:即|就|则)?(?:撤|不追)',text))
                if '封顶' in text and conditions.numeric(ex.get('limit_price')):caps.add(ex['limit_price'])
                if ex.get('limit_price_ref')==REFERENCE:
                    caps.update(order.get('owner_chase_caps',[]))
                order['owner_chase_caps']=sorted(caps)
            if ex.get('limit_price_ref')==REFERENCE:continue
            order.setdefault('original_buy_point',ex.get('limit_price'))
            if ex.get('limit_price_ref'):order['original_buy_point_ref']=deepcopy(ex['limit_price_ref'])
            order['chase_entry']='超预期追入'
            order.pop('limit_price',None)
            ex.update(type='limit',limit_price=None,limit_price_ref=REFERENCE.copy())


def chase_conditions(order,rows,role,price):
    """Only the model's own-stock price ceiling yields to a confirmed breakout."""
    caps=order.get('owner_chase_caps')
    point=order.get('original_buy_point')
    locked=order.get('price_trigger',{}).get('reason')=='超预期追入'
    if not caps or not (locked or conditions.numeric(price) and conditions.numeric(point) and price>point):return rows
    def ceiling(p):
        return (p.get('field')=='price' and p.get('value') in caps and
                p.get('op') in (('gt','gte') if role=='void_when' else ('lt','lte')))
    def clean(clause):
        if 'any_of' in clause:
            children=[r for child in clause['any_of'] if (r:=clean(child)) is not None]
            return dict(any_of=children) if children else None
        if 'conditions' not in clause:return None if ceiling(clause) else clause
        if clause.get('symbol')!=order['symbol']:return clause
        preds=clause['conditions']
        if not any(ceiling(p) for p in preds):return clause
        if role=='void_when' and not all(ceiling(p) for p in preds):return clause
        remaining=[p for p in preds if not ceiling(p)]
        return dict(clause,conditions=remaining) if remaining else None
    return [r for clause in rows if (r:=clean(clause)) is not None]


def lock_price(order,price,upper,tick,visible,reason,source):
    if not all(conditions.numeric(v) and v>0 for v in (price,upper,tick)):return
    tick_size=Decimal(str(tick))
    limit=min(Decimal(str(price))*Decimal('1.01'),Decimal(str(upper)))
    limit=float((limit/tick_size).to_integral_value(rounding=ROUND_FLOOR)*tick_size)
    order['execution']['limit_price']=limit
    order.update(limit_price=limit,triggered_at=visible.isoformat(),price_trigger=dict(
        price=price,upper=upper,limit=limit,reason=reason,source=source,at=visible.isoformat()))


def trigger(state,items,visible):
    by_symbol={e['symbol']:e for e in items if e.get('kind') in ('minute','auction_result','price_point')}
    for o in state['orders']:
        if (o.get('status')!='pending' or o.get('triggered_at') or
                o.get('execution',{}).get('limit_price_ref')!=REFERENCE):continue
        e=by_symbol.get(o['symbol'])
        if not e or e['day']!=o['execute_day'] or e['end_at'][:16]!=visible.isoformat()[:16]:continue
        ex=o['execution'];window=o.get('submission_window',[ex['start'],ex['end']])
        if not window[0]<=visible.strftime('%H:%M')<=window[1]:continue
        branch=state['screenplay_branch_state'].get(o['screenplay_branch'],{})
        if branch.get('validity_status')!='valid' or branch.get('invalid') or not branch.get('activated'):continue
        facts=state['screenplay_observations'][o['symbol']]['facts']
        price=facts.get('price');upper=facts.get('upper_limit')
        if not price or not upper or conditions.gates(o,state,visible) is not True:continue
        if conditions.validity(o,facts,state=state,at=visible)[0]!='valid':continue
        if o.get('entry_type')=='打板/接力':
            from .stance_positions import board_eligible
            if not board_eligible(o,e,facts):continue
            o['board_confirmed_at']=visible.isoformat()
        point=o.get('original_buy_point')
        if point is None and o.get('original_buy_point_ref'):
            ref=o['original_buy_point_ref'];history=state['screenplay_observations'][o['symbol']]['history']
            point=next((r['facts'].get('price') for r in history if r['end_at'][:16]==e['day']+'T'+ref['at']),None)
            if point is None:continue
        chase=point is not None and price>point
        normal=conditions.matched(ex.get('when',[]),facts,state=state,day=e['day'],at=visible)
        if chase or normal is True:
            lock_price(o,price,upper,e.get('tick',.01),visible,'超预期追入' if chase else '原买点触发',e['source'])
