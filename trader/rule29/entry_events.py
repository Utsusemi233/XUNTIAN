"""Completed-native-bar events and subsequent fixed-limit scoring observations.

No portfolio, model, new parameter or interpretation of synthetic OHLC paths.
"""
from datetime import datetime
import pandas as pd

try:
    from .engine import BUY_TYPES,crossed_limit,exit_contract,exit_intent
except ImportError:
    from engine import BUY_TYPES,crossed_limit,exit_contract,exit_intent

KINDS={'divergence_dip':BUY_TYPES[1],'floor_rebound_arbitrage':BUY_TYPES[0],
       'ordinary_tail':BUY_TYPES[0],'board_relay':BUY_TYPES[3],'ice_repair_first_board':BUY_TYPES[5],'midline_good_price':BUY_TYPES[4]}


def board_events(native,upper,context):
    """Classify at a completed quote; a reseal requires three ordered closes."""
    sealed=False;opened=False;traded_below=False;first_seal=None;opened_at=None
    for r in native.itertuples():
        traded_below=traded_below or r.low<=upper-.01+1e-7
        on_board=abs(r.close-upper)<=.0051
        if not on_board:
            if sealed and not opened and r.close<=upper-.01+1e-7:opened=True;opened_at=r.timestamp.isoformat()
            continue
        shape='换手回封' if opened else ('换手首封' if traded_below else '封板至当前')
        if first_seal is None:first_seal=r.timestamp.isoformat()
        yield dict(trigger_at=r.timestamp.isoformat(),board_shape=shape,
            board_class=f'{context}|{shape}',first_seal_at=first_seal,observed_open_at=opened_at,
            board_class_known_at=r.timestamp.isoformat(),board_role='unknown',
            distribution_warning='unknown',washing_intent='unknown',
            board_j_tags=(['换手板','可见回封'] if opened else ['换手板'] if traded_below else ['一字至观察时点']))
        sealed=True


def trigger(plan,native,scoring,upper,lower):
    """Observe the first defined event, then score only later complete bars."""
    result=dict(card_id=plan['card_id'],symbol=plan['symbol'],signal_day=plan['signal_day'],entry_day=plan['entry_day'],
        buy_type=KINDS[plan['card_id']],trigger_at=None,reference_raw=None,first_cross_at=None,
        status='no_observed_trigger',certified_fill=False,synthetic_frame_used_for_event=False)
    if plan['card_id']=='board_relay' and (
        plan.get('distribution_warning') is True
        or plan.get('distribution_warning')=='出货板'
        or plan.get('distribution_label')=='出货板'
    ):
        result['status']='excluded_known_distribution_board'
        return result
    if native.empty or scoring.empty:
        result['status']='missing_comparable_source_window';return result
    start=pd.Timestamp(plan['active_after']);n=native.loc[native.input_valid&native.volume_native.gt(0)&native.bar_start.ge(start)].sort_values('timestamp')
    s=scoring.loc[scoring.can_match&scoring.volume_native.gt(0)].sort_values('timestamp')
    known=None;limit=None;floor_seen=False
    if plan['card_id']=='divergence_dip':
        known=start;limit=plan['fixed_limit_raw']
    elif plan['card_id']=='board_relay' and plan.get('board_trigger_mode'):
        for event in board_events(n,upper,plan['board_context_class']):
            mode=plan['board_trigger_mode']
            if mode=='reseal' and event['board_shape']!='换手回封':continue
            if mode=='selected' and event['board_class'] not in plan['allowed_board_classes']:continue
            if mode not in ('first','reseal','selected'):raise ValueError(mode)
            result.update(event);known=pd.Timestamp(event['trigger_at']);limit=round(upper,2);break
    else:
        for r in n.itertuples():
            if plan['card_id'] in ('ordinary_tail','ice_repair_first_board','midline_good_price'):
                from setup_conditions import measure
                setup=measure(plan,dict(symbol=plan['symbol'],timestamp=r.timestamp.isoformat(),price=float(r.close),upper=upper,
                    prior_board_height=plan.get('prior_board_height'),mainline_state=plan.get('signal_mainline_state')))
                result['conditional_setup']=setup
                if setup['trigger_met']:
                    known=r.timestamp;limit=setup['entry_limit'];break
            elif plan['card_id']=='board_relay':
                if abs(r.close-upper)<=.0051:
                    known=r.timestamp;limit=round(upper,2);break
            elif plan['card_id']=='floor_rebound_arbitrage':
                if abs(r.close-lower)<=.0051:floor_seen=True
                elif floor_seen and r.close>lower+.0051:
                    known=r.timestamp;limit=round(r.close,2);break
    if known is None:return result
    result.update(trigger_at=known.isoformat(),reference_raw=limit,status='trigger_observed_no_later_cross')
    returns=n.loc[n.timestamp.gt(known)&(n['close']-lower).abs().le(.0051)] if plan['card_id']=='floor_rebound_arbitrage' else n.iloc[:0]
    for r in s.loc[s.bar_start.ge(known)].itertuples():
        # Cancellation only follows information actually known at bar start.
        if len(returns) and returns.timestamp.le(r.bar_start).any():
            result['status']='unfilled_order_cancelled_after_observed_floor_return';return result
        if len(returns) and (returns.timestamp.gt(r.bar_start)&returns.timestamp.lt(r.timestamp)).any():
            result['status']='cancellation_inside_coarser_bar_unresolved';return result
        sealed=abs(r.low-upper)<=.0051 and abs(r.high-upper)<=.0051
        if crossed_limit('buy',limit,r.low,r.high,.01,sealed=sealed):
            result.update(first_cross_at=r.timestamp.isoformat(),first_cross_bar_start=r.bar_start.isoformat(),
                scoring_interval_minutes=int(r.interval_minutes),status='later_fixed_limit_cross_observed',
                return_to_floor_observed_after_cross=bool(len(returns) and returns.timestamp.le(r.timestamp).any()))
            return result
    return result


def sell_mapping(entry,parameters):
    return dict(exit_contract(entry['buy_type'],parameters),
        entry_clock=entry.get('first_cross_at'),first_sell_session='strictly after entry session',
        morning_rise='requires a completed source observation, not the later maximum high',
        auction_branch='unknown without genuine auction data and dated auction expectation',
        breakeven_branch='account supplies its cost-based limit; a price mark is not net breakeven',
        execution='subsequent full scoring bars; no mark is an execution certificate')


def contract_t_plus_one_check(entry,parameters):
    """A unit-inventory contract check, not an attributed portfolio trade."""
    if not entry.get('first_cross_at'):return None
    day=entry['entry_day'];stamp=entry['first_cross_at'];kind=entry['buy_type']
    position=dict(buy_type=kind,entry_day=day,quantity=100,sellable_quantity=0)
    event=dict(day=day,timestamp=stamp,holding_session=0,exit_limit=entry['reference_raw'],
        morning_rise=True,reversal=True,broken_board=True,requested_quantity=100)
    if kind==BUY_TYPES[0]:
        # Test the attempted sell as an existing exit event, not a fake morning.
        event.update(holding_session=1,timestamp=day+'T10:00:00+08:00')
    result=exit_intent(position,event,parameters)
    return dict(scope='unit-100 inventory contract only; no account or trade attributed',
        same_day_sell_status=result['status'],expected='void_t_plus_one',sellable_quantity=0,
        probe='deliberate exit request; session counter may be inconsistent, entry date and sellable inventory must still block same-day sale')
