"""Current KPL observation compatibility entry point; legacy CSRC function retained."""
from datetime import datetime
from bisect import bisect_right
from pathlib import Path
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
sys.path.insert(0,str(HERE))
from engine import BUY_TYPES, Parameters, financial_gate, rank_leaders, entry_candidates
from rolling import parameter_grid
from snapshot import module, clean


def prepare_csrc_reference(day='2026-11-06'):
    states=pd.read_parquet(HERE/'output/daily-states-allstocks.parquet')
    states=states.loc[states.day.eq(day)]
    base=json.loads((HERE/'output'/f'{day}.json').read_text('utf8'))
    volume=base['volume_reference']
    sys.path.insert(0,str(WORK/'tournament'))
    from market import Market
    market=Market(mode='forward',as_of=datetime.fromisoformat(base['as_of']))
    frame=market.frame(day).reindex(market.symbols)
    days=[d for d in market.days if d<day]
    def prices(n):
        values=[market.data['close'][market._dates[d]] for d in days[-(n-1):]]
        values.append(frame['close'].to_numpy())
        return pd.Series(np.mean(np.vstack(values),axis=0),index=market.symbols)
    ma5,ma10=prices(5),prices(10)
    prior_amount=np.mean(np.vstack([market.data['amount'][market._dates[d]] for d in days[-5:]]),axis=0)
    capacity=pd.Series(prior_amount*.02,index=market.symbols)
    sys.path.insert(0,str(WORK/'tournament/midline19'))
    feature=module('rule29_proposal_finance',WORK/'tournament/midline19/features.py')
    profits=feature.parent_profit_asof(day).set_index('symbol')
    frame['ret']=frame['close']/frame.prev_close-1
    grid,digest=parameter_grid()
    results=[]
    for case in grid:
        p=Parameters(**{k:v for k,v in case.items() if k!='parameter_id'})
        selected=states.loc[states.startup_confirmation.eq(p.startup_confirmation)&states.retreat_share_drop.eq(p.retreat_share_drop)]
        for _,state_row in selected.iterrows():
            if state_row['state'] not in ('启动','主升','分歧'):continue
            state=state_row.to_dict()
            members=frame.loc[frame.industry.eq(state['sector_id'].removeprefix('csrc:'))&frame['close'].gt(0)&frame.prev_close.gt(0)&frame.amount.gt(0)]
            sector_return=members.ret.mean()
            stocks=[];setups={}
            for symbol,r in members.iterrows():
                profit=profits.loc[symbol].to_dict() if symbol in profits.index else {}
                earnings=financial_gate(profit.get('PARENTNETPROFIT'),profit.get('parent_netprofit_yoy_pct'))
                stocks.append(dict(symbol=symbol,instrument_kind='stock',relative_strength=float(r['ret']-sector_return),
                    amount=float(r['amount']),day_return=float(r['ret']),first_limit_time=None,
                    financial_not_dragging=earnings,financial_basis='latest_disclosed_parent_profit_positive_and_yoy_nonnegative',
                    financial_available_date=profit.get('available_date'),membership_day=market._industry_days[bisect_right(market._industry_days,day)-1],
                    prior5_amount_capacity_cny=float(capacity[symbol])))
                touch=bool((r['low']<=ma5[symbol]<=r['close']) or (r['low']<=ma10[symbol]<=r['close']))
                if touch and r['ret']<0:
                    kind=BUY_TYPES[1];evidence='J E04350 MA5/MA10 adjustment + #29 mainline divergence dip; operational daily condition'
                elif state['state_changed'] and state['state'] in ('启动','主升'):
                    kind=BUY_TYPES[2];evidence='#29 state transition opportunity; J mainrise holding'
                else:continue
                facts=state.get('transition')
                # Low-volume pooling means strength persists while amount
                # share rises in an established active mainline. No new
                # volume/return cutoff is introduced.
                pooling=bool(state['state']=='主升' and state['transition']=='relative_strength_leads_share_rises')
                setups[symbol]=dict(buy_type=kind,trigger_met=True,entry_limit=float(r['close']/r['factor']),
                    source_evidence=evidence,pooling=pooling)
            candidates=entry_candidates(rank_leaders(stocks,state),volume,setups,p)
            for c in candidates:
                if c['recognizable'] and c['buy_type']:
                    c.update(parameter_id=case['parameter_id'],day=day,parameter_selected=False,
                        execution_role='conditional_daily_proposal_requires_minute_exam',
                        entry_execution='next session or later, exact proposed raw limit, one-tick crossing required')
                    results.append(c)
    payload=dict(day=day,kind='new_rule29_daily_proposals_all_approved_parameters',
        grid_sha256=digest,parameter_combinations=32,selected_parameter=None,
        proposals=results,model_calls=0,account_writes=False,return_exam_passed=False,
        financial_screen='profitable and nondeclining is a v1 operational comparison, not a quoted J numeric threshold',
        source_clock='historical state reconstruction using dated CSRC membership; current closing packet and existing reference')
    (HERE/'output/proposals.json').write_text(json.dumps(clean(payload),ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    pd.DataFrame([{k:v for k,v in x.items() if not isinstance(v,(dict,list))} for x in results]).to_csv(HERE/'output/proposals.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(proposals=len(results),symbols=len(set(x['symbol'] for x in results)),
                         ready_daily=sum(x['ready'] for x in results),selected_parameter=None),ensure_ascii=False))
    return payload


def prepare(day,as_of=None):
    """Compatibility entry point; one deduplicated dated KPL observation pack."""
    if __package__:
        from .observation import build
    else:
        from observation import build
    return build(day,as_of)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--day',required=True)
    parser.add_argument('--as-of')
    args=parser.parse_args()
    prepare(args.day,args.as_of)
