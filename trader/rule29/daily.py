"""Build causal daily state facts from the already acquired stock bundle.

CSRC membership is dated. KPL themes are kept separate until a real dated
crosswalk/constituent set exists. This module does not execute or price fills.
"""
from itertools import product
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1]
sys.path.insert(0, str(HERE))
from engine import Parameters, mainline_step


def observed_sectors(frame):
    f=frame.copy()
    f=f.loc[f.index.str.startswith(('SH60','SH68','SZ00','SZ30','BJ')) & f['close'].gt(0) & f.prev_close.gt(0) & f.amount.gt(0)]
    f['ret']=f['close']/f.prev_close-1
    f['up']=f['ret'].gt(0)
    f['limit_up']=(f['close']-f.upper).abs().le(f.factor.abs()*.0051)
    totals=(f.amount.sum(),f.limit_up.sum(),f.ret.mean())
    f=f.loc[f.industry.notna() & f.industry.ne('')]
    g=f.groupby('industry').agg(amount=('amount','sum'),members=('close','size'),
        diffusion=('up','mean'),limit_ups=('limit_up','sum'),sector_return=('ret','mean'))
    g['amount_share']=g.amount/totals[0]
    g['limit_concentration']=g.limit_ups/totals[1] if totals[1] else np.nan
    g['relative_strength']=g.sector_return-totals[2]
    # Previous-session largest mover identifies the leader before today's
    # outcome; future winners cannot replace it when testing divergence.
    leaders=f.sort_values(['ret','amount'],ascending=False).groupby('industry',sort=False).head(1)
    return f,g,dict(zip(leaders.industry,leaders.index))


def state_history(market, through_day, output=HERE/'output/daily-facts-allstocks.parquet'):
    params=[Parameters(startup_confirmation=a,retreat_share_drop=b,
        grid_source='指令 #29（重写版）附表 2026-11-06 22:25') for a,b in product((2,3),(.2,.3))]
    states=[{} for _ in params]
    days=[d for d in market.days if d<=through_day]
    if through_day not in days and market.ready(through_day):days.append(through_day)
    previous=None; previous_stocks=None; previous_leaders={}; previous_day=None
    path=Path(output)
    old_f=pd.read_parquet(path) if path.exists() else pd.DataFrame()
    state_path=path.with_name('daily-states-allstocks.parquet')
    old_s=pd.read_parquet(state_path) if state_path.exists() else pd.DataFrame()
    if len(old_f) and len(old_s):
        if old_f.day.max()>through_day:
            return old_f.loc[old_f.day.le(through_day)].copy(),old_s.loc[old_s.day.le(through_day)].copy()
        previous_day=old_f.day.max()
        prior_frame=market._historical_frame(previous_day) if previous_day in market._dates else market.frame(previous_day)
        previous_stocks,previous,previous_leaders=observed_sectors(prior_frame)
        for j,p in enumerate(params):
            prior=old_s.loc[old_s.day.eq(previous_day)&old_s.startup_confirmation.eq(p.startup_confirmation)&old_s.retreat_share_drop.eq(p.retreat_share_drop)]
            states[j]={r['sector_id']:r for r in prior.to_dict('records')}
        days=[d for d in days if d>previous_day]
    facts_out=[];state_out=[]
    for n,day in enumerate(days):
        if day in market._dates:
            frame=market._historical_frame(day)
        else:
            frame=market.frame(day)
        stocks,sectors,leaders=observed_sectors(frame)
        contiguous=previous_day is not None and market.calendar[market.calendar.index(day)-1]==previous_day
        if not contiguous:states=[{} for _ in params];previous=None;previous_leaders={}
        for sector,row in sectors.iterrows():
            old=previous.loc[sector] if previous is not None and sector in previous.index else None
            prior_leader=previous_leaders.get(sector)
            same_leader=prior_leader in stocks.index and stocks.loc[prior_leader,'industry']==sector
            lead=stocks.loc[prior_leader] if same_leader else None
            before=previous_stocks.loc[prior_leader] if same_leader and previous_stocks is not None else None
            def change(key):
                return bool(row[key]>old[key]) if old is not None and pd.notna(row[key]) and pd.notna(old[key]) else None
            divergence=None if lead is None else bool((bool(before['limit_up']) and not bool(lead['limit_up'])) or
                (lead['ret']<0 and lead['amount']>before['amount']))
            intact=None if old is None else bool(row['relative_strength']>=0 and row['diffusion']>=old['diffusion'])
            structure=None if lead is None else bool(lead['ret']<0 and lead['ret']<row['sector_return'])
            facts=dict(day=day,previous_session_day=previous_day,sector_id='csrc:'+sector,
                source_kind='dated_CSRC_proxy_not_KPL_theme',source='Market._historical_frame / Market.frame',
                strength_rising=None,share_rising=change('amount_share'),limit_concentration_rising=change('limit_concentration'),
                diffusion_rising=change('diffusion'),relative_strength_rising=change('relative_strength'),
                leading_relative_strength=bool(row['relative_strength']>0),leader_divergence=divergence,
                sector_intact=intact,diffusion_reversing=None if old is None else bool(row['diffusion']<old['diffusion']),
                amount_share=float(row['amount_share']),leader_structure_broken=structure)
            facts_out.append(dict(facts,**{k:float(v) for k,v in row.items()},prior_leader=prior_leader))
            for j,p in enumerate(params):
                result=mainline_step(facts,states[j].get(facts['sector_id']),p)
                states[j][facts['sector_id']]=result
                state_out.append({k:v for k,v in result.items() if k not in ('directional_votes','missing') } |
                    dict(startup_confirmation=p.startup_confirmation,retreat_share_drop=p.retreat_share_drop,
                         missing=';'.join(result['missing'])))
        previous=sectors
        previous_stocks,previous_leaders,previous_day=stocks,leaders,day
        if (n+1)%400==0:print(f'daily facts: {n+1}/{len(days)} closed sessions',flush=True)
    f=pd.concat([old_f,pd.DataFrame(facts_out)],ignore_index=True)
    s=pd.concat([old_s,pd.DataFrame(state_out)],ignore_index=True)
    path.parent.mkdir(parents=True,exist_ok=True)
    f.to_parquet(path,index=False)
    s.to_parquet(state_path,index=False)
    s.loc[s.day.eq(through_day)].to_csv(path.with_name('state-scenarios.csv'),index=False,encoding='utf-8-sig')
    return f,s


if __name__=='__main__':
    sys.path.insert(0,str(WORK/'tournament'))
    from market import Market
    f,s=state_history(Market(mode='forward'),'2026-11-06')
    print(dict(facts=len(f),state_scenarios=len(s),last_day=s.day.max()),flush=True)
