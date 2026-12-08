"""Measured daily setups and holding facts for Astra's existing bridge.

No orders or account writes. Unspecified buy types remain absent.
"""
from dataclasses import asdict
import numpy as np

try:
    from .engine import Parameters,BUY_TYPES,holding_evidence,exit_contract,volume_regime,entry_candidates
except ImportError:
    from engine import Parameters,BUY_TYPES,holding_evidence,exit_contract,volume_regime,entry_candidates


def enrich(stocks,topics,market,frame,day,selection,volume,*,intraday_setups=None):
    p=Parameters(**selection['parameters']);pid=selection['parameter_id']
    pools={t['name']:t for t in topics}
    def key(t):
        native=t.get('native_strength_ranking')
        return (native is None,-native['strength'] if native else -t['observed_subset_metrics']['share'],t['name'])
    ranks={t['name']:i for i,t in enumerate(sorted(topics,key=key),1)}
    prior=[d for d in market.days if d<day][-9:];symbol_ids={s:i for i,s in enumerate(market.symbols)}
    means={}
    for s in frame.index:
        j=symbol_ids.get(s)
        if j is None:continue
        closes=[float(market.data['close'][market._dates[d],j]) for d in prior]+[float(frame.loc[s,'close'])]
        means[s]={n:float(np.mean(closes[-n:])) if len(closes)>=n and all(np.isfinite(x) and x>0 for x in closes[-n:]) else None for n in (5,10)}
    for stock in stocks:
        symbol=stock['symbol'];tag=stock['selected_tag'];pool=pools.get(tag);row=frame.loc[symbol]
        ma=means.get(symbol,{});m5=ma.get(5);m10=ma.get(10)
        leader=pool.get('state_inputs',{}).get('previous_leader_symbol') if pool else None
        lead_ma=means.get(leader,{}).get(10)
        selected=next((s for s in pool['state_scenarios'] if s['startup_confirmation']==p.startup_confirmation and s['retreat_share_drop']==p.retreat_share_drop),{}) if pool else {}
        share=pool['observed_subset_metrics']['share'] if pool else None;peak=selected.get('share_peak')
        evidence=dict(mainline_rank=ranks.get(tag),leader_above_ma10=None if leader is None or lead_ma is None else bool(frame.loc[leader,'close']>=lead_ma),
            stock_above_ma10=None if m10 is None else bool(row['close']>m10),
            share_retreat=None if share is None or peak is None or peak<=0 else bool(share<=peak*(1-p.retreat_share_drop)))
        stock.update(parameter_id=pid,sector_id='observed-tag:'+tag if tag else None,
            mainline_state=pool['state'] if pool else None,
            holding_facts=evidence,holding_evidence=holding_evidence(evidence,p),
            control_scope='mechanical_comparison_only; not a script-trader position restriction',
            prior_leader_entry_watch=bool(pool and symbol==leader),
            entry_recognition_basis='previous-session largest mover still in the current dated pool; partial strong-stock proxy',
            moving_average_raw={str(n):v/row.factor if v is not None else None for n,v in ((5,m5),(10,m10))},
            conditional_order=dict(valid_when=['主线未退潮','日线分歧回踩后收回已测条件仍有效','下一交易日限价被一跳穿过且位于成交栏范围内'],
                invalid_when=['新数据表明主线退潮','新KPL/THS记录替换标签或标签超过窗口','封死涨停或没有合格时点价格'],
                mainline_top_n=p.mainline_top_n,top_n_scope='holding evidence only; not a universal entry gate',high_open_cap_pct=None,
                high_open_cap_status='未给出该买型的数字上限，不新增参数；明确入场限价仍有效',
                execution_owner='Astra',entry_session='next_market_session',timing='caller verifies contemporaneous facts'))
        touch=(m5 is not None and row['low']<=m5<=row['close']) or (m10 is not None and row['low']<=m10<=row['close'])
        source_height=stock.get('membership_day_daily_board_height')
        setup=bool(pool and stock['signal_label_usable'] and symbol==leader and
            row['close']<row.prev_close and touch and source_height is not None and source_height<3)
        if not setup:continue
        missing=[]
        if pool['state'] not in ('启动','主升','分歧'):missing.append('active_measured_mainline')
        if stock['financial']['not_dragging'] is not True:missing.append('financial_not_dragging')
        if stock.get('fixed_existing_exclusion'):missing.append('fixed_existing_exclusion')
        regime=volume_regime(volume,p)
        if regime is None:missing.append('volume_reference')
        pooling=pool['state']=='主升' and pool['directional_inputs']['share_rising'] is True
        if regime=='地量' and not pooling:missing.append('low_volume_requires_pooling')
        stock.update(buy_type=BUY_TYPES[1],entry_type='分歧低吸',entry_limit=float(row['close']/row.factor),
            entry_evidence=f'{day} close: dated single tag {tag}; negative daily return, MA5/MA10 touch and reclaim; raw archive paths in packet sources',
            measured_setup=dict(kind='divergence_dip',ma_touch_reclaimed=True,source='J E04350 + appendix IV 1.1'),
            missing=missing,ready=not missing,eligible=not missing,watch_only=bool(missing),
            candidate_status='eligible' if not missing else 'watch',volume_regime=regime,
            exit_contract=exit_contract(BUY_TYPES[1],p),
            concentration=dict(stock_max=.12,mainline_max=.30,prior5_amount_max=.02))
    for stock in stocks:
        setup=(intraday_setups or {}).get(stock['symbol'])
        if setup is None:continue
        missing=[]
        if stock.get('signal_label_usable') is not True:missing.append('dated_signal_label')
        if stock.get('financial',{}).get('not_dragging') is not True:missing.append('financial_not_dragging')
        if stock.get('fixed_existing_exclusion'):missing.append('fixed_existing_exclusion')
        leader=dict(symbol=stock['symbol'],sector_id=stock['sector_id'],mainline_state=stock['mainline_state'],
            candidate_status='eligible' if not missing else 'watch',missing=missing)
        measured=entry_candidates([leader],volume,{stock['symbol']:setup},p)[0]
        stock.update(measured,parameter_id=pid,eligible=measured['ready'],watch_only=not measured['ready'],
            measured_setup=dict(kind=setup['card_id'],trigger_at=setup.get('trigger_at'),
                premise_basis=setup.get('premise_basis'),premise_source=setup.get('premise_source')))
    return stocks
