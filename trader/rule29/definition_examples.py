"""Three bounded 2021 training consumer examples, no full exam or rule search.

Semantic premises are explicitly supplied research examples. Real archived
prices, actual proposals, ledger constraints and subsequent bars are used.
No example is selected by exit return or called a J historical judgment.
"""
from datetime import datetime
from pathlib import Path
import argparse
import json
import math
import sys

import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import TrainingAccount,Minutes,prepare,Parameters,parameter_grid,TZ
from observation import atomic_json,clean

OUT=HERE/'daily_exam_v2/entry-audit/buy-type-definitions-20261107'
BASE=HERE/'daily_exam_v2/entry-audit/account-training-p00-chain-source-update'


def example_plan(row,card,formed,limit,context):
    p=dict(row)
    for key in ('order_id','fill_at','trigger_at','first_cross_at','first_cross_bar_start','final_order_status','last_wait_reason','order_activated_at'):
        p.pop(key,None)
    p.update(plan_id='example-'+card+'-'+row['plan_id'],parent_plan_id=row['plan_id'],card_id=card,
        formed_at=formed,active_after=formed,valid_until=row['entry_day']+'T15:00:00+08:00',entry_limit=round(limit,2),
        context=context,eligible_signal_close_plan=True,candidate_status='bounded_conditional_example',
        source_evidence='Project-supplied semantic example; original J message IDs in context. Price/candidate from frozen 2021 training input; not an actual J historical plan.')
    p['signal_index']=int(p['signal_index']);p['entry_index']=int(p['entry_index'])
    return clean(p)


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/'examples.json').exists():return json.loads((OUT/'examples.json').read_text('utf8'))
    b=prepare(frozen_diagnosis=True);rows,_=parameter_grid(HERE/'grid.json')
    p=Parameters(**{k:v for k,v in rows[0].items() if k!='parameter_id'})
    f=pd.read_csv(BASE/'candidates.csv');f=f.sort_values(['entry_day','plan_id'])
    cutoff=datetime.now(TZ);reader=Minutes(b,cutoff)
    tail=f.loc[f.card_id.eq('divergence_dip')&f.eligible_signal_close_plan&f.signal_mainline_state.eq('分歧')&f.native_rows.gt(0)].iloc[0].to_dict()
    t=int(tail['entry_index']);j=b['symbols'].index(tail['symbol']);native,_=reader.read(tail['symbol'],t)
    mark=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.dt.strftime('%H:%M').eq('14:50')].iloc[0]
    tail_plan=example_plan(tail,'ordinary_tail',mark.timestamp.isoformat(),float(mark.close),
        dict(established_mainline=True,next_morning_repair_basis='J 928263807:7680752885959080545 + 1094025868:7680754595780365598; research scenario expectation, not a verified historical J label',
             price_basis='known completed14:50 quote; this example window is not a new universal time parameter'))
    first=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.dt.strftime('%H:%M').ge('09:31')].iloc[0]
    floor=round(float(b['data']['low'][t-1,j]/b['data']['factor'][t-1,j]),2)
    mid_plan=example_plan(tail,'midline_good_price',first.timestamp.isoformat(),float(first.close),
        dict(good_price_basis='J 146329994:7694610421485790226; project example current quote below known signal-close reference; not a validated cheapness classifier',
             long_trend_basis='Project example explicitly designates the known prior-session low as its structure reference; J did not prescribe this as a universal long-trend rule',
             long_trend_condition=dict(field='price',op='lt',value=floor)))
    board=None
    for r in f.loc[f.card_id.eq('board_relay')&f.eligible_signal_close_plan&f.native_rows.gt(0)].to_dict('records'):
        i=int(r['entry_index']);j0=b['symbols'].index(r['symbol'])
        if b['height'][i-1,j0]==0 and r.get('trigger_at') is not None and pd.notna(r.get('trigger_at')):
            board=r;break
    assert board is not None
    i=int(board['entry_index']);j0=b['symbols'].index(board['symbol']);native,_=reader.read(board['symbol'],i)
    valid=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.dt.strftime('%H:%M').ge('09:31')].sort_values('timestamp')
    previous=float(b['data']['close'][i-1,j0]/b['data']['factor'][i-1,j0])
    statement=valid.loc[valid.close.gt(previous)].iloc[0].timestamp
    later=valid.loc[valid.timestamp.gt(statement)]
    repair=later.iloc[0].timestamp
    ice_plan=example_plan(board,'ice_repair_first_board',repair.isoformat(),float(b['data']['upper'][i,j0]/b['data']['factor'][i,j0]),
        dict(ice_point_at=board['signal_day']+'T15:00:00+08:00',statement_at=statement.isoformat(),repair_at=repair.isoformat(),
             node_basis='J 928263807:7678208070176687463 / 7678208132005308621; ice/repair labels are research fixtures, not verified historical market nodes. Native early positive statement and first-board chronology are real.'))
    ice_plan['prior_board_height']=0
    results=[]
    for plan in (tail_plan,ice_plan,mid_plan):
        directory=OUT/plan['card_id'];directory.mkdir(exist_ok=True)
        atomic_json(directory/'plan.json',plan)
        if (directory/'summary.json').exists():
            stats=json.loads((directory/'summary.json').read_text('utf8'))
        else:
            account=TrainingAccount(b,p,directory,cutoff)
            try:
                stats=account.run([plan],Minutes(b,cutoff),validation_window=(plan['entry_day'],b['days'][int(plan['entry_index'])+3]))
            finally:
                if account.cm is not None:account.cm.__exit__(*sys.exc_info())
        trades=json.loads((directory/'trades.json').read_text('utf8'))
        orders=json.loads((directory/'orders.json').read_text('utf8'))
        result=dict(card_id=plan['card_id'],symbol=plan['symbol'],parent_plan_id=plan['parent_plan_id'],
            window=stats['validation_window'],buy_fills=stats['buy_fills'],sell_fills=stats['sell_fills'],
            fills=[{k:r.get(k) for k in ('day','recorded_at','side','price','quantity','pnl','bar_start','interval_minutes')} for r in trades],
            unfilled=[dict(day=o['execute_day'],side=o['action'],reason=o.get('last_wait_reason') or o['status']) for o in orders if o['status']!='filled'],
            T1_violations=stats['T1_violations'],price_or_clock_violations=stats['price_or_clock_violations'],
            ending_positions=stats['ending_positions'],consumer_calls=stats['consumer_calls'],
            interpretation='supplied research premise plus real training prices; does not establish J semantic qualification or strategy profitability')
        assert stats['T1_violations']==stats['price_or_clock_violations']==0
        results.append(result)
    result=dict(formed_at=datetime.now(TZ).isoformat(),source_cutoff=cutoff.isoformat(),parameters=rows[0],examples=results,
        selection='first prior-qualified divergence candidate, and first observed board candidate with zero prior board height; no exit-return selection',
        scope='three bounded consumer examples only; no complete account, rolling exam, parameter search or model call')
    atomic_json(OUT/'examples.json',clean(result))
    return result


def complete_price_examples():
    """Add the first entry-known complete-limit cases; keep the blocked ones."""
    target=OUT/'complete-price-examples.json'
    if target.exists():return json.loads(target.read_text('utf8'))
    b=prepare(frozen_diagnosis=True);grid,_=parameter_grid(HERE/'grid.json')
    p=Parameters(**{k:v for k,v in grid[0].items() if k!='parameter_id'})
    cutoff=datetime.now(TZ);reader=Minutes(b,cutoff)
    f=pd.read_csv(BASE/'candidates.csv').sort_values(['entry_day','plan_id'])
    candidates=f.loc[f.card_id.eq('divergence_dip')&f.eligible_signal_close_plan&f.signal_mainline_state.eq('分歧')&f.native_rows.gt(0)]
    selected=None
    for row in candidates.to_dict('records'):
        t=int(row['entry_index']);j=b['symbols'].index(row['symbol']);D=b['data']
        if not all(math.isfinite(float(D[k][t,j])) and D[k][t,j]>0 for k in ('upper','lower','factor')):continue
        native,_=reader.read(row['symbol'],t)
        first=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.dt.strftime('%H:%M').ge('09:31')].iloc[0]
        floor=round(float(D['low'][t-1,j]/D['factor'][t-1,j]),2)
        if not first.close>=floor:continue
        selected=row,native,first,floor;break
    assert selected is not None
    row,native,first,floor=selected;t=int(row['entry_index'])
    mark=native.loc[native.input_valid&native.volume_native.gt(0)&native.timestamp.dt.strftime('%H:%M').eq('14:50')].iloc[0]
    plans=[example_plan(row,'ordinary_tail',mark.timestamp.isoformat(),float(mark.close),
        dict(established_mainline=True,next_morning_repair_basis='J8/6 semantic applied as a supplied research scenario',price_basis='known14:50 quote, example window only')),
        example_plan(row,'midline_good_price',first.timestamp.isoformat(),float(first.close),
        dict(good_price_basis='supplied project price plan; not a J historical cheapness label',
             long_trend_basis='explicit project structure reference from prior known low; not a universal J rule',
             long_trend_condition=dict(field='price',op='lt',value=floor)))]
    results=[]
    for plan in plans:
        directory=OUT/(plan['card_id']+'-complete-limits');directory.mkdir(exist_ok=True)
        atomic_json(directory/'plan.json',plan)
        account=TrainingAccount(b,p,directory,cutoff)
        try:stats=account.run([plan],Minutes(b,cutoff),validation_window=(plan['entry_day'],b['days'][t+3]))
        finally:
            if account.cm is not None:account.cm.__exit__(*sys.exc_info())
        trades=json.loads((directory/'trades.json').read_text('utf8'))
        orders=json.loads((directory/'orders.json').read_text('utf8'))
        results.append(dict(card_id=plan['card_id'],symbol=plan['symbol'],parent_plan_id=plan['parent_plan_id'],window=stats['validation_window'],
            buy_fills=stats['buy_fills'],sell_fills=stats['sell_fills'],fills=trades,
            unfilled=[dict(day=o['execute_day'],side=o['action'],reason=o.get('last_wait_reason') or o['status']) for o in orders if o['status']!='filled'],
            ending_positions=stats['ending_positions'],T1_violations=stats['T1_violations'],price_or_clock_violations=stats['price_or_clock_violations'],consumer_calls=stats['consumer_calls']))
    result=dict(formed_at=datetime.now(TZ).isoformat(),source_cutoff=cutoff.isoformat(),examples=results,
        selection='first eligible divergence candidate with finite entry-known price bands and initial quote not below the explicit known structure reference; no exit-return selection',
        prior_blocked_examples_preserved=True,semantic_scope='supplied research premises, real2021 prices and actual ledger; not a semantic qualification or profit exam')
    atomic_json(target,clean(result));return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--complete-prices',action='store_true')
    r=complete_price_examples() if parser.parse_args().complete_prices else run()
    print(json.dumps(clean(r),ensure_ascii=False))
