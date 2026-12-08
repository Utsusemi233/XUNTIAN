"""Measure three dated plans; no new market thresholds or candidate scan.

The plan author supplies the semantic premise and its dated price/structure
reference. This adapter measures chronology, current price and invalidation.
It does not claim to recognize every historical ice point or cheap stock.
"""
from copy import deepcopy
from datetime import datetime,timezone,timedelta
import math

try:
    from .engine import BUY_TYPES
except ImportError:
    from engine import BUY_TYPES

CARDS = {'ordinary_tail':BUY_TYPES[0], 'ice_repair_first_board':BUY_TYPES[5],
         'midline_good_price':BUY_TYPES[4]}


def timestamp(value):
    if not value:return None
    value=datetime.fromisoformat(str(value))
    return value.astimezone(timezone(timedelta(hours=8))) if value.utcoffset() is not None else None


def number(value):
    return float(value) if isinstance(value,(float,int)) and math.isfinite(value) else None


def measure(plan,event):
    """Return an existing intraday_setups row, preserving explicit missing facts."""
    card=plan['card_id'];missing=[];at=timestamp(event['timestamp'])
    if event.get('symbol')!=plan['symbol']:missing.append('observation_symbol_matches_plan')
    formed=timestamp(plan.get('formed_at'));start=timestamp(plan.get('active_after'));end=timestamp(plan.get('valid_until'))
    if at is None:raise ValueError('Completed observation requires an aware timestamp')
    if formed is None or formed>at:missing.append('plan_known_before_observation')
    if start is None or end is None or not start<=at<=end:missing.append('dated_entry_window')
    if not plan.get('source_evidence'):missing.append('entry_evidence')
    price=number(event.get('price'));limit=number(plan.get('entry_limit'))
    if price is None or limit is None or limit<=0:missing.append('dated_entry_price')
    elif price>limit:missing.append('current_price_above_dated_entry_limit')
    if plan.get('entry_at_observed_price') and price is not None and limit is not None and price<=limit:
        limit=round(price,2)
    state=event.get('mainline_state',plan.get('signal_mainline_state'))
    context=plan.get('context',{});exits=deepcopy(plan.get('exit_conditions',{}))
    result=dict(card_id=card,symbol=plan['symbol'],buy_type=CARDS[card],entry_limit=limit,
        source_evidence=plan.get('source_evidence'),pooling=plan.get('pooling',False),
        premise_source='dated project plan; J semantic source separately cited',
        premise_basis=deepcopy(context),missing=missing)
    if card=='ordinary_tail':
        premise=context.get('tail_premise','divergence_repair')
        if premise=='divergence_repair':
            if context.get('established_mainline') is not True:missing.append('established_mainline_basis')
            if state!='分歧':missing.append('tail_divergence_still_valid')
            if not context.get('next_morning_repair_basis'):missing.append('next_morning_repair_expectation')
        elif premise=='rotation_followthrough':
            source_at=timestamp(context.get('rotation_source_at'))
            if not source_at or not formed or source_at>formed:missing.append('known_rotation_source')
            if not context.get('source_direction') or not context.get('target_direction') or context.get('source_direction')==context.get('target_direction'):
                missing.append('distinct_dated_rotation_target')
            if not context.get('rotation_basis'):missing.append('rotation_expectation_basis')
            if state=='退潮':missing.append('rotation_target_retreat')
        else:missing.append('defined_tail_premise')
        # Zero is the existing cost/price comparison baseline, not a new return
        # target. The account still supplies its actual net breakeven limit.
        exits.setdefault('morning_rise',dict(field='return_from_entry',op='gt',value=0))
    elif card=='ice_repair_first_board':
        nodes=[timestamp(context.get(k)) for k in ('ice_point_at','statement_at','repair_at')]
        ordered=bool(all(nodes) and nodes[0]<=nodes[1]<nodes[2]<=at and formed and nodes[2]<=formed)
        if not context.get('node_basis'):missing.append('dated_ice_and_repair_semantics')
        if not ordered:missing.append('ice_statement_before_repair')
        first=event.get('prior_board_height')==0
        upper=number(event.get('upper'));board=bool(price is not None and upper is not None and abs(price-upper)<=.0051)
        if not first:missing.append('prior_session_not_a_board')
        if not board:missing.append('completed_native_first_board')
        result.update(prior_ice_point_observed=ordered,repair_first_board_observed=first and board,
            ice_point_at=context.get('ice_point_at'),statement_at=context.get('statement_at'),repair_at=context.get('repair_at'),
            board_trigger_observed=board)
    elif card=='midline_good_price':
        for field in ('good_price_basis','long_trend_basis'):
            if not context.get(field):missing.append('dated_'+field)
        condition=context.get('long_trend_condition')
        if not isinstance(condition,dict) or condition.get('field')!='price' or condition.get('op') not in ('lt','lte') or number(condition.get('value')) is None:
            missing.append('dated_long_trend_condition')
        else:
            breached=price is not None and (price<condition['value'] if condition['op']=='lt' else price<=condition['value'])
            if breached:missing.append('long_trend_already_destroyed')
            exits['long_trend_destroyed']=deepcopy(condition)
        exits['long_trend_basis']=context.get('long_trend_basis')
        result.update(good_price_basis=context.get('good_price_basis'),long_trend_basis=context.get('long_trend_basis'),
                      long_trend_condition=deepcopy(condition))
    result.update(trigger_met=not missing,trigger_at=event['timestamp'] if not missing else None,
                  exit_conditions=exits,missing=sorted(set(missing)))
    if start and end:
        result['execution']=dict(type='limit',start=start.strftime('%H:%M:%S'),end=end.strftime('%H:%M:%S'),
            limit_price=limit,when=[],valid_from=start.isoformat(),valid_until=end.isoformat(),basis=plan.get('source_evidence'))
    return result


def exit_observation(kind,details,event):
    """Bind the preserved plan predicate to a completed observed price."""
    out=dict(event)
    if kind!=BUY_TYPES[4]:return out
    from trader import conditions
    condition=details.get('long_trend_destroyed')
    if condition and out.get('long_trend_destroyed') is None and event.get('price',event.get('close')) is not None:
        out['long_trend_destroyed']=conditions.compare(condition,dict(price=event.get('price',event.get('close'))))
    out.setdefault('long_trend_basis',details.get('long_trend_basis'))
    if out.get('exit_limit') is None and number(event.get('price',event.get('close'))) is not None:
        out['exit_limit']=round(event.get('price',event.get('close')),2)
    return out
