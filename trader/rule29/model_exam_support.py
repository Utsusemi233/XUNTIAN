"""Isolated v31 replay support; no changes to the live A-line policy."""
from pathlib import Path
from datetime import datetime
from copy import deepcopy
import json
import random
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE)]
from trader import policy29
from trader.ledger import quantity_for,sell_quantity
from training_account import TrainingLedger


def compact(value):
    from model_replay_runtime import json_value
    return json.dumps(json_value(value),ensure_ascii=False,allow_nan=False,separators=(',',':'))


def position_stage(state,order):
    """Use already observed marks and recorded validations, never a proposed price."""
    target=order['target_weight']
    risk=state.get('exam_risk_policy',{});bold=risk.get('version')=='v31-supp9'
    trial=.10 if bold else .05;profitable=.20 if bold else .15
    if target<=trial+1e-10:return trial,'试错10%' if bold else '试错5%'
    at=order.get('triggered_at',order.get('decided_at'))
    saved=order.get('exam_position_proof')
    if saved and saved['known_at']<=at:
        return saved['cap'],saved['basis']
    lots=[l for l in state['lots'] if l['symbol']==order['symbol']]
    mark=state.get('marks',{}).get(order['symbol'],{})
    quantity=sum(l['quantity'] for l in lots);basis=sum(l['cost'] for l in lots)
    if not quantity or not mark.get('price') or quantity*mark['price']<=basis:return (trial,'尚无浮盈，先试错10%') if bold else (0.,'加仓缺已知持仓正反馈')
    if mark.get('market_at',mark.get('known_at',''))>at:return 0.,'加仓估值晚于决定'
    proof=order.get('validation',{})
    if not proof.get('basis') or proof.get('known_at','')>at:return 0.,'加仓缺按时验证依据'
    script=order.get('screenplay_branch')
    branch=state.get('screenplay_branch_state',{}).get(script,{})
    if not branch.get('matched') or branch.get('invalid'):return 0.,'加仓剧本尚未匹配'
    if bold and not mark.get('market_at',mark.get('known_at','')).startswith(order.get('execute_day',at[:10])):return trial,'未见当日价格，先试错10%'
    if target<=profitable+1e-10:return profitable,'剧本匹配且当日已见浮盈20%' if bold else '剧本匹配且持仓盈利15%'
    observations=state.get('exam_core_evidence',{}).get(order['symbol'],[])
    if len(observations)<2 or not all(r.get('core') and r.get('state')=='主升' and r['known_at']<=at for r in observations[-2:]):
        return (profitable,'先保留浮盈20%，等连续核心验证') if bold else (0.,'30%缺连续两次主升核心验证')
    sessions={r['day'] for r in state.get('exam_script_confirmations',{}).get(order['symbol'],[]) if r['known_at']<=at}
    if len(sessions)<2:return (profitable,'先保留浮盈20%，等两日认法验证') if bold else (0.,'30%缺两个交易日剧本验证')
    return (.40 if target>.30 else .30,'主升核心与剧本连续两日验证30–40%') if bold else (.30,'主升核心与剧本连续验证30%')


def staged_size(ledger,state,order,price,day):
    if (state.get('screenplay_plan') or {}).get('compiler_version'):
        from trader.intraday import _size
        return _size(ledger,state,order,price,day)
    lots=[l for l in state['lots'] if l['symbol']==order['symbol'] and l['sleeve']==order['sleeve']]
    quantity=sum(l['quantity'] for l in lots)
    if any(l['symbol'] not in state['marks'] for l in state['lots']):return 0,'缺持仓估值'
    valuation=dict(state,marks={**state['marks'],order['symbol']:dict(price=price)})
    nav=ledger._view(valuation,day)['known_equity']
    if order['action'] not in ('buy','add'):
        wanted=max(0.,quantity-order['target_weight']*nav/price)
        return sell_quantity(order['symbol'],wanted,quantity,quantity),None
    cap,reason=position_stage(state,order)
    if not cap:return 0,reason
    risk=state.get('exam_risk_policy',{});bold=risk.get('version')=='v31-supp9'
    if order['target_weight']>cap+1e-10 and not bold:return 0,'目标超过验证台阶'
    if cap>(.10 if bold else .05) and not order.get('exam_position_proof'):
        mark=state['marks'][order['symbol']]
        order['exam_position_proof']=dict(cap=cap,basis=reason,known_at=mark.get('market_at',mark['known_at']),
            observed_price=mark['price'],position_quantity=sum(l['quantity'] for l in lots),position_cost=sum(l['cost'] for l in lots))
    if policy29.is_etf(order['symbol']):return 0,'本次个股历史考试未申请ETF例外'
    asset_value=sum(l['quantity']*price for l in state['lots'] if l['symbol']==order['symbol'])
    theme=policy29.theme(order)
    theme_value=sum(l['quantity']*valuation['marks'][l['symbol']]['price'] for l in state['lots'] if policy29.theme(l['origin'])==theme)
    mean=state.get('permissions',{}).get('stock_liquidity',{}).get(order['symbol'],{}).get('amount5_mean_yuan')
    if mean is None:return 0,'缺前5日成交额'
    target=max(0.,min(order['target_weight'],cap)*order.get('budget_equity',nav)-quantity*price)
    invested=sum(l['quantity']*valuation['marks'][l['symbol']]['price'] for l in state['lots'])
    total_room=max(0.,risk['total']*nav-invested) if bold else state['cash']
    budget=max(0.,min(target,min(cap*nav,.02*mean)-asset_value,(.70 if bold else .60)*nav-theme_value,total_room,state['cash']-5)/(1+.00181))
    order['position_stage']=reason
    return quantity_for(order['symbol'],budget/price),None


class ModelLedger(TrainingLedger):
    def _limits(self,state,equity):
        if (state.get('screenplay_plan') or {}).get('compiler_version'):
            from trader.ledger import Ledger
            return Ledger._limits(self,state,equity)
        risk=state.get('exam_risk_policy',{});bold=risk.get('version')=='v31-supp9'
        return dict(core=1.,medium=1.,short=1.,trial=1.,total=risk['total'] if bold else 1.,short_single=1.,stock=.40 if bold else .30,theme=.70 if bold else .60)

    def _fill(self,db,state,order,side,qty,price,day,at,quote):
        locked=[]
        if side=='sell':
            for lot in state['lots']:
                if lot.get('available_day',lot['buy_day'])>day:
                    locked.append((lot,lot['buy_day']));lot['buy_day']=day
        try:return super()._fill(db,state,order,side,qty,price,day,at,quote)
        finally:
            for lot,buy_day in locked:lot['buy_day']=buy_day


def compact_probes(root):
    """Reuse the original fifty dates/targets, with a bounded observable projection."""
    root=Path(root)
    records=[json.loads(s) for s in (root/'model-inputs.jsonl').read_text('utf8').splitlines() if s]
    result=[]
    for row in records:
        target=next(r for r in row['input']['universe'] if r['symbol']==row['target'])
        fields=['offset','open','high','low','close','volume_to_mean']
        history=[[r.get(k) for k in fields] for r in target['history']]
        indices=[]
        for r in row['input']['universe']:
            if r.get('role')=='market_index':
                indices.append(dict(history=[[p['offset'],p['close']] for p in r.get('history',[])]))
        result.append(dict(probe_id=row['probe_id'],columns=fields,target_history=history,market_history=indices))
    if len(result)!=50:raise ValueError('Must reuse all fifty original development targets')
    return result
