"""Pure #29 definitions. No I/O, model, account, or implicit signal thresholds.

Facts are measured by an adapter or a dated trade plan. None means unknown,
not false. The caller owns fills and acknowledgements of partial exits.
"""
from __future__ import annotations

from dataclasses import dataclass
from copy import deepcopy
from datetime import datetime
import math

VERSION = 'rule29-proposal-20261106-v1'
STATES = ('观察', '启动', '主升', '分歧', '退潮')
BUY_TYPES = ('尾盘买 / 低吸套利', '分歧低吸（主线强股）', '主升趋势持有',
             '打板 / 接力', '中线好价格','冰点后修复首板')


@dataclass(frozen=True)
class Parameters:
    # Startup/retreat have no implicit selected value. Supply a frozen choice
    # from the rewritten instruction's 22:25 appendix, not test-period returns.
    startup_confirmation: int | None = None
    retreat_share_drop: float | None = None
    grid_source: str | None = None
    reversal_sessions: int = 3
    arbitrage_deadline: str = '10:30'
    volume_low: float = .8
    volume_high: float = 1.3
    mainline_top_n: int | None = None

    def __post_init__(self):
        if self.startup_confirmation is not None and self.startup_confirmation < 1:
            raise ValueError('startup_confirmation must be positive')
        if self.retreat_share_drop is not None and not 0 < self.retreat_share_drop < 1:
            raise ValueError('retreat_share_drop must be a fraction')
        if (self.startup_confirmation is not None or self.retreat_share_drop is not None) and not self.grid_source:
            raise ValueError('Explicit parameter-table source required')
        if self.startup_confirmation is not None and self.startup_confirmation not in (2, 3):
            raise ValueError('Outside #29 appendix grid')
        if self.retreat_share_drop is not None and self.retreat_share_drop not in (.2, .3):
            raise ValueError('Outside #29 appendix grid')
        if self.reversal_sessions not in (2, 3) or self.arbitrage_deadline not in ('10:00', '10:30'):
            raise ValueError('Outside #29 appendix grid')
        if (self.volume_low, self.volume_high) not in ((.8, 1.3), (.85, 1.2)):
            raise ValueError('Outside #29 appendix grid')
        if self.mainline_top_n is not None and self.mainline_top_n not in (3,5):
            raise ValueError('Outside #29 appendix IV top-N grid')


def volume_regime(reference, parameters):
    """Reuse the preceding-60-session median; only the approved bands vary."""
    ratio = number(reference.get('turnover_ratio60'))
    return None if ratio is None else '地量' if ratio < parameters.volume_low else '放量' if ratio > parameters.volume_high else '常态'


def number(value):
    return float(value) if value is not None and math.isfinite(float(value)) else None


def all_known_true(values):
    return False if any(x is False for x in values) else None if any(x is None for x in values) else True


def mainline_step(facts, previous=None, parameters=None):
    """Apply explicit state events to one sector on one contiguous session.

    facts: day, sector_id, five directional votes, leading_relative_strength,
    leader_divergence, sector_intact, diffusion_reversing, share_retreat,
    leader_structure_broken (with its basis supplied by the dated plan).
    share_retreat may instead be measured from share_peak
    and amount_share using the explicitly supplied retreat grid value.
    Missing observations preserve the previous state and mark it unconfirmed.
    Each previous state must refer to the preceding market session; the caller
    supplies previous_session_day, preventing weekend/calendar assumptions.
    """
    p = parameters or Parameters()
    if previous and previous['sector_id'] != facts['sector_id']:
        raise ValueError('Previous state belongs to another sector')
    contiguous = bool(previous and previous['day'] == facts.get('previous_session_day'))
    prior = previous['state'] if contiguous else '观察'
    keys = ('strength_rising', 'share_rising', 'limit_concentration_rising',
            'diffusion_rising', 'relative_strength_rising')
    votes = {k: facts.get(k) for k in keys}
    # "多数指标" is a strict majority, not a fitted score. An absent KPL
    # strength observation remains absent rather than receiving a fake zero.
    majority = sum(x is True for x in votes.values()) > len(keys) / 2
    impossible = sum(x is False for x in votes.values()) >= math.ceil(len(keys) / 2)
    strengthening = True if majority else False if impossible else None
    streak = (previous.get('strengthening_streak', 0) if contiguous else 0) + 1 if strengthening is True else 0
    retreat = facts.get('share_retreat')
    share, peak = number(facts.get('amount_share')), number(facts.get('share_peak'))
    if peak is None and contiguous:
        peak = number(previous.get('share_peak'))
    if share is not None:
        peak = max(share, peak) if peak is not None and prior in ('启动', '主升', '分歧') else share
    if retreat is None and p.retreat_share_drop is not None and share is not None and peak is not None and peak > 0:
        retreat = share <= peak * (1 - p.retreat_share_drop)
    retreat_event = all_known_true([facts.get('diffusion_reversing'), retreat, facts.get('leader_structure_broken')])
    divergence = all_known_true([facts.get('leader_divergence'), facts.get('sector_intact')])
    mainrise = all_known_true([facts.get('leading_relative_strength'), facts.get('share_rising')])
    state, reason, missing = prior, 'no_confirmed_transition', []
    if retreat_event is True:
        state, reason = '退潮', 'diffusion_share_and_leader_retreat'
    elif divergence is True and prior in ('启动', '主升', '分歧'):
        state, reason = '分歧', 'leader_diverges_sector_intact'
    elif prior in ('启动', '主升', '分歧') and mainrise is True and divergence is False:
        state, reason = '主升', 'relative_strength_leads_share_rises'
    elif prior in ('观察', '退潮') and strengthening is True:
        if p.startup_confirmation is None:
            missing.append('startup_confirmation_grid')
        elif streak >= p.startup_confirmation:
            state, reason = '启动', 'majority_strengthens_for_confirmed_sessions'
    if retreat_event is None:
        missing.extend(k for k, v in {'diffusion_reversing': facts.get('diffusion_reversing'),
            'share_retreat_or_grid': retreat, 'leader_structure_broken': facts.get('leader_structure_broken')}.items() if v is None)
    missing.extend(k for k, v in votes.items() if v is None)
    missing.extend(k for k in ('leader_divergence', 'sector_intact', 'leading_relative_strength') if facts.get(k) is None)
    missing = sorted(set(missing))
    proxy_only = missing == ['strength_rising'] and facts.get('source_kind') in (
        'dated_CSRC_proxy_not_KPL_theme','dated_KPL_tags_not_full_constituents',
        'dated_mixed_KPL_THS_tags_not_full_constituents')
    return dict(version=VERSION, day=facts['day'], sector_id=facts['sector_id'], state=state,
                previous_state=prior, state_changed=state != prior, transition=reason,
                strengthening_streak=streak, directional_votes=votes,
                confirmation='observed_proxy' if proxy_only else 'incomplete' if missing else 'observed', missing=missing,
                source_kind=facts.get('source_kind'), source=facts.get('source'),
                available_at=facts.get('available_at'), parameter_source=p.grid_source, share_peak=peak)


def rank_leaders(stocks, mainline):
    """Return the complete ranked stock pool; no invented top-N or weights.

    Required measured fields: symbol, relative_strength, amount,
    first_limit_time (HH:MM:SS or None), day_return, financial_not_dragging
    (a separately evidenced boolean), financial_basis, membership_day.
    Recognition is earliest first limit or largest mover within this pool.
    Rank is relative strength, recognition, amount, symbol. Missing financial
    interpretation produces a watch candidate, not a passed earnings screen.
    """
    rows = [dict(x) for x in stocks if x.get('instrument_kind', 'stock') == 'stock']
    times = [x['first_limit_time'] for x in rows if x.get('first_limit_time')]
    returns = [number(x.get('day_return')) for x in rows]
    returns = [x for x in returns if x is not None]
    earliest, largest = min(times) if times else None, max(returns) if returns else None
    for x in rows:
        recognition = bool((earliest and x.get('first_limit_time') == earliest) or
                           (largest is not None and number(x.get('day_return')) == largest))
        missing = [k for k in ('relative_strength', 'amount') if number(x.get(k)) is None]
        if x.get('financial_not_dragging') is None:
            missing.append('financial_not_dragging')
        if not x.get('membership_day'):
            missing.append('dated_membership')
        if mainline['confirmation'] not in ('observed', 'observed_proxy'):
            missing.append('confirmed_mainline')
        x.update(sector_id=mainline['sector_id'], mainline_state=mainline['state'], recognizable=recognition,
                 candidate_status='eligible' if not missing and x.get('financial_not_dragging') is True and recognition and
                    mainline['state'] in ('启动', '主升', '分歧') else 'watch', missing=missing)
    rows.sort(key=lambda x: (-(number(x.get('relative_strength')) or 0), not x['recognizable'],
                             -(number(x.get('amount')) or 0), x['symbol']))
    for i, x in enumerate(rows, 1):
        x['leader_rank'] = i
    return rows


def financial_gate(parent_profit, parent_profit_yoy):
    """Operational v1 meaning of '业绩不拖后腿': profitable, not declining.

    Zero is the sign/previous-year comparison baseline, not a searched
    earnings-growth cutoff. Disclosure/version cutoff is the adapter's job.
    """
    profit, yoy = number(parent_profit), number(parent_profit_yoy)
    return None if profit is None or yoy is None else profit > 0 and yoy >= 0


def holding_evidence(facts,parameters):
    """Appendix IV: persistent mainrise requires all three measured conditions."""
    rank=number(facts.get('mainline_rank'))
    votes=dict(mainline_top_n=None if rank is None or parameters.mainline_top_n is None else rank<=parameters.mainline_top_n,
        leader_above_ma10=facts.get('leader_above_ma10'),stock_above_ma10=facts.get('stock_above_ma10'))
    failed=sum(v is False for v in votes.values())
    retreat=facts.get('share_retreat') is True
    state='退潮' if retreat or failed>=2 else '分歧' if failed==1 else '主升' if all(v is True for v in votes.values()) else None
    return dict(state=state,votes=votes,failed_conditions=failed,share_retreat=facts.get('share_retreat'),
        missing=[k for k,v in votes.items() if v is None],source='指令 #29 附表四 1.2',
        scope='mechanical_control_only; script trader holds by nightly scenario under appendix V')


def entry_candidates(leaders, volume_reference, setups=None, parameters=None):
    """Attach buy-type exit contracts to dated, measured setups.

    setups maps symbol to explicit plan facts: buy_type, trigger_met,
    entry_limit, source_evidence, pooling (抱团), countertrend_statement.
    A missing setup creates a watch entry. Relative volume is reused from
    the existing reference, not independently reclassified here.
    """
    out = []
    for leader in leaders:
        setup = (setups or {}).get(leader['symbol'], {})
        buy_type = setup.get('buy_type')
        if buy_type is not None and buy_type not in BUY_TYPES:
            raise ValueError('Unknown buy_type')
        missing = list(leader.get('missing', []))+list(setup.get('missing',[]))
        if buy_type is None:
            missing.append('dated_buy_type_setup')
        if buy_type == BUY_TYPES[2] and leader['mainline_state'] not in ('启动', '主升'):
            missing.append('trend_entry_requires_startup_or_mainrise')
        if buy_type==BUY_TYPES[2]:missing.append('mainrise_is_holding_state_not_new_entry')
        if buy_type==BUY_TYPES[3]:
            if leader['mainline_state'] not in ('启动','主升'):missing.append('board_requires_startup_or_mainrise')
            if setup.get('board_trigger_observed') is not True:missing.append('timestamped_board_trigger')
        if buy_type==BUY_TYPES[5]:
            if setup.get('prior_ice_point_observed') is not True:missing.append('dated_prior_ice_point')
            if setup.get('repair_first_board_observed') is not True:missing.append('dated_repair_first_board')
            try:
                ice,statement,repair,trigger=(datetime.fromisoformat(setup[k]) for k in ('ice_point_at','statement_at','repair_at','trigger_at'))
                ordered=all(t.utcoffset() is not None for t in (ice,statement,repair,trigger)) and ice<=statement<repair<=trigger
            except (KeyError,TypeError,ValueError):ordered=False
            if not ordered:missing.append('ice_statement_before_repair')
        if buy_type==BUY_TYPES[4] and not setup.get('good_price_basis'):
            missing.append('dated_good_price_basis')
        if buy_type==BUY_TYPES[4] and not setup.get('long_trend_basis'):
            missing.append('dated_long_trend_basis')
        exits=deepcopy(setup.get('exit_conditions',{}))
        if buy_type==BUY_TYPES[4]:
            condition=setup.get('long_trend_condition')
            if not isinstance(condition,dict) or condition.get('field')!='price' or condition.get('op') not in ('lt','lte') or number(condition.get('value')) is None:
                missing.append('dated_long_trend_condition')
            else:exits.update(long_trend_destroyed=deepcopy(condition),long_trend_basis=setup.get('long_trend_basis'))
        if setup.get('trigger_met') is not True:
            missing.append('measured_entry_trigger')
        if not setup.get('source_evidence'):
            missing.append('entry_evidence')
        if number(setup.get('entry_limit')) is None:
            missing.append('entry_limit')
        regime = volume_regime(volume_reference, parameters) if parameters else volume_reference.get('volume_regime')
        if regime is None:
            missing.append('volume_reference')
        if regime == '地量' and setup.get('pooling') is not True:
            missing.append('low_volume_requires_pooling')
        if regime=='地量' and buy_type==BUY_TYPES[3]:
            missing.append('board_requires_non_low_volume')
        out.append(dict(leader, buy_type=buy_type, entry_limit=setup.get('entry_limit'),
            execution=deepcopy(setup.get('execution')),exit_conditions=exits,
            entry_evidence=setup.get('source_evidence'), volume_regime=regime,
            observation_role='countertrend_watch' if regime == '地量' and setup.get('countertrend_statement') else None,
            ready=leader['candidate_status'] == 'eligible' and not missing,
            missing=sorted(set(missing)), exit_contract=exit_contract(buy_type, parameters) if buy_type else None,
            concentration=dict(stock_max=.12, mainline_max=.30, prior5_amount_max=.02)))
    return out


def exit_contract(buy_type, parameters=None):
    p = parameters or Parameters()
    contracts = {
        BUY_TYPES[0]: dict(default='next_session_morning_rise_or_planned_auction_limit',
            deadline='next_session_' + p.arbitrage_deadline, fallback='planned_breakeven_limit', requires=['morning_rise', 'breakeven_limit']),
        BUY_TYPES[1]: dict(default='reversal_or_rise', deadline_sessions_after_entry=p.reversal_sessions,
            fallback='exit_if_no_reversal', requires=['reversal', 'rise']),
        BUY_TYPES[2]: dict(default='hold_mainrise', divergence_fraction=.5,
            retreat_fraction=1., requires=['mainline_state', 'divergence_episode']),
        BUY_TYPES[3]: dict(default='hold_promotion_sell_break', fallback='weak_next_auction_sell_open',
            requires=['promoted', 'broken_board', 'auction_expectation_met']),
        BUY_TYPES[4]: dict(default='hold_trend_after_mainrise', fallback='long_trend_destroyed',
            requires=['long_trend_destroyed', 'long_trend_basis']),
        BUY_TYPES[5]: dict(default='hold_promotion_sell_break',fallback='weak_next_auction_sell_open',
            requires=['promoted','broken_board','auction_expectation_met'],
            interpretation='repair first board uses the existing board/promotion sell contract'),
    }
    if buy_type not in contracts:
        raise ValueError('Unknown buy_type')
    return dict(buy_type=buy_type, **contracts[buy_type], t_plus_one='all_instruments',
                costs='actual_commission_and_stamp_tax_plus_0.1_percent_slippage',
                execution='caller_uses_conservative_fill_engine')


def exit_intent(position, event, parameters=None):
    """Return a sell proposal or explicit wait; never fill or mutate inventory.

    position requires buy_type, entry_day, quantity, sellable_quantity,
    board_lot (default 100). event requires day, timezone-aware timestamp,
    holding_session (entry=0, following session=1), and measured facts named
    by exit_contract. A three-session reversal deadline is three completed
    trading sessions after entry; this clock convention is explicit.
    requested_quantity, when provided, is checked as a whole order. The
    caller must persist consumed divergence episodes only after a fill.
    """
    kind = position['buy_type']
    p = parameters or Parameters()
    exit_contract(kind, p)
    stamp = datetime.fromisoformat(event['timestamp'])
    if stamp.tzinfo is None or stamp.date().isoformat() != event['day']:
        raise ValueError('Event needs an aware timestamp matching day')
    # Use the Chinese market clock even if the adapter supplied UTC.
    from datetime import timezone, timedelta
    clock = stamp.astimezone(timezone(timedelta(hours=8))).strftime('%H:%M:%S')
    fraction, reason, missing = 0., 'hold', []
    limit = event.get('exit_limit')
    session = event['holding_session']
    if kind == BUY_TYPES[0] and session >= 1:
        if event.get('morning_rise') is True and clock <= '11:30:00':
            fraction, reason = 1., 'next_morning_rise'
        elif session == 1 and event.get('planned_auction_sale') is True:
            gap = number(event.get('auction_limit_gap'))
            if gap is not None and abs(gap) <= .01 and '09:15:00' <= clock <= '09:25:00':
                fraction, reason = 1., 'planned_auction_within_one_percent'
            else:
                missing.append('auction_limit_within_one_percent')
        elif clock >= p.arbitrage_deadline + ':00' or session > 1:
            fraction, reason, limit = 1., 'morning_deadline_breakeven_attempt', event.get('breakeven_limit')
        else:
            missing.append('morning_rise')
    elif kind == BUY_TYPES[1]:
        if event.get('reversal') is True or event.get('rise') is True:
            fraction, reason = 1., 'reversal_or_rise'
        elif session >= p.reversal_sessions and event.get('session_complete') is True:
            fraction, reason = 1., 'reversal_wait_deadline'
        elif event.get('reversal') is None:
            missing.append('reversal')
    elif kind == BUY_TYPES[2]:
        state = event.get('mainline_state')
        if p.mainline_top_n is not None:
            evidence=holding_evidence(event.get('holding_facts',{}),p)
            state=evidence['state']
            missing.extend(evidence['missing'])
        if state == '退潮':
            fraction, reason = 1., 'mainline_retreat'
        elif state == '分歧':
            episode = event.get('divergence_episode')
            if (p.mainline_top_n is not None and event.get('divergence_sessions',0)>=3
                    and event.get('divergence_reversal_observed') is False and event.get('session_complete') is True):
                fraction,reason=1.,'divergence_three_sessions_without_reversal'
            elif episode is None:
                missing.append('divergence_episode')
            elif episode not in position.get('reduced_divergence_episodes', []):
                fraction, reason = .5, 'mainline_divergence_once'
        elif state is None:
            missing.append('mainline_state')
    elif kind in (BUY_TYPES[3],BUY_TYPES[5]):
        if event.get('broken_board') is True:
            fraction, reason = 1., 'broken_board'
        elif session == 1 and event.get('auction_expectation_met') is False and clock >= '09:30:00':
            fraction, reason = 1., 'next_auction_below_dated_expectation'
        elif event.get('promoted') is not True:
            missing.append('promotion_or_break_event')
    elif kind == BUY_TYPES[4]:
        if event.get('long_trend_destroyed') is True and event.get('long_trend_basis'):
            fraction, reason = 1., 'long_trend_destroyed'
        elif event.get('long_trend_destroyed') is None or not event.get('long_trend_basis'):
            missing.append('dated_long_trend_definition')
    if limit is None and reason in ('next_morning_rise','long_trend_destroyed'):
        # Use this completed observation as the proposal's explicit limit;
        # the execution consumer still enforces chronology and crossing.
        # A breakeven exit never substitutes the current quote for actual cost.
        observed=number(event.get('price',event.get('close',event.get('last_price'))))
        if observed is not None and observed>0:limit=observed
    quantity = int(position['quantity'])
    lot = int(position.get('board_lot', 100))
    requested = event.get('requested_quantity', quantity if fraction == 1 else int(quantity * fraction / lot) * lot)
    requested = int(requested) if fraction else 0
    if fraction==.5 and p.mainline_top_n is not None and requested<lot:
        requested=quantity;fraction=1.
    status = 'sell_proposal' if requested > 0 else 'wait'
    # This is also enforced by the account. No silently clipped sell proposal.
    if requested and (event['day'] <= position['entry_day'] or requested > int(position['sellable_quantity'])):
        status, reason = 'void_t_plus_one', 'whole_order_exceeds_prior_session_inventory'
    elif requested and number(limit) is None:
        status = 'awaiting_execution_price'
        missing.append('explicit_execution_limit')
    return dict(version=VERSION, status=status, reason=reason, buy_type=kind,
        day=event['day'], timestamp=event['timestamp'], desired_fraction=fraction,
        requested_quantity=requested, limit=limit, missing=sorted(set(missing)),
        divergence_episode=event.get('divergence_episode'), fill=False)


def crossed_limit(side, limit, minute_low, minute_high, tick, sealed=False):
    """#29 one-tick crossing; caller validates raw-price units and session."""
    if sealed:
        return False
    values = [number(x) for x in (limit, minute_low, minute_high, tick)]
    if any(x is None for x in values) or values[3] <= 0:
        return False
    price, low, high, step = values
    if side == 'buy':
        return low <= price - step + step * 1e-7 and high >= price - step * 1e-7
    if side == 'sell':
        return high >= price + step - step * 1e-7 and low <= price + step * 1e-7
    raise ValueError('side must be buy or sell')


def floor_queue_sensitivity(side,limit,lower,minute_close,volume):
    """Appendix III sensitivity only; caller supplies a qualified post-plan minute.

    This never replaces crossed_limit or grants timing/data qualification.
    """
    values=[number(x) for x in (limit,lower,minute_close,volume)]
    if side!='buy' or any(x is None for x in values):return False
    price,floor,close,amount=values
    return price>0 and floor>0 and amount>0 and abs(price-floor)<=1e-7 and abs(close-floor)<=1e-7
