"""Accounting-only review with the ten already frozen parameter choices.

Correct duplicate corporate-action representations; never reselect parameters
using test outcomes. Export the actual trader's remaining positions and grades.
"""
from dataclasses import asdict
from pathlib import Path
import json
import pickle

import numpy as np
import pandas as pd

from engine import Parameters
from rolling import parameter_grid
from kpl_exam import OUT,WORK,CAPITAL,END,PAIRS,corporate_actions,simulate,save_json,performance


def run():
    out=OUT/'accounting-review';out.mkdir(parents=True,exist_ok=True)
    with (OUT/'prepared.pkl').open('rb') as stream:b=pickle.load(stream)
    b['corporate']=corporate_actions(b['days'],b['symbols'],out)
    grid,digest=parameter_grid();byid={r['parameter_id']:Parameters(**{k:v for k,v in r.items() if k!='parameter_id'}) for r in grid}
    b['parameter_ids']={repr(asdict(p)):k for k,p in byid.items()}
    fits=json.loads((OUT/'fits.json').read_text('utf8'))
    chosen={r['fold']:Parameters(**r['parameters']) for r in fits}
    select=lambda day:chosen[str(pd.Timestamp(day).to_period('Q'))]
    stats,equity,trades,rejections,gaps=simulate(b,'2024-01-01',END,select,True)
    e=pd.DataFrame(equity);tr=pd.DataFrame(trades);old=pd.read_csv(OUT/'equity.csv')
    merged=e[['day','equity']].merge(old[['day','equity']],on='day',suffixes=('_review','_first'),validate='one_to_one')
    change=float((merged.equity_review-merged.equity_first).abs().max())
    e.to_csv(out/'equity.csv',index=False,encoding='utf-8-sig')
    save_json(out/'summary.json',stats);save_json(out/'fits-unchanged.json',fits)
    save_json(out/'review.json',dict(kind='accounting_review_not_parameter_search',grid_sha256=digest,
        selected_parameters_changed=False,training_grid_rerun=False,test_maximum_nav_change_cny=change,
        correction='coalesce null/zero cash and stock-bonus representations before duplicate-version comparison',
        original_trade_check='SZ300125 held March-May2025, not record date2025-12-26; SZ301117 held July2024, not record date2026-05-26',
        remaining_factor_diagnostics=gaps,model_calls=0))
    # Descriptive environment labels reuse prior-three-year fits already made
    # by rolling25, with this scheme's KPL mainline axis replacing CSRC's.
    labels=pd.read_parquet(WORK/'trader/rolling25/labels.parquet')
    labels=labels[['fold','day','emotion','above_ma60']].rename(columns={'day':'signal_day'})
    tr['fold']=pd.to_datetime(tr.day).dt.to_period('Q').astype(str)
    tr=tr.merge(labels,on=['fold','signal_day'],how='left',validate='many_to_one')
    dayids={d:i for i,d in enumerate(b['days'])}
    main=[]
    for r in tr.itertuples():
        p=chosen[r.fold];pi=PAIRS.index((p.startup_confirmation,p.retreat_share_drop))
        states=b['state'][pi,dayids[r.signal_day]]
        main.append(bool(np.isin(states,[1,2,3]).any()))
    tr['kpl_mainline']=main
    tr['env_cell']=tr.emotion+'|'+np.where(tr.above_ma60,'线上','线下')+'|'+np.where(tr.kpl_mainline,'有主线','无主线')
    regime=pd.read_parquet(WORK/'trader/env/policy/by_day.parquet').add_prefix('signal_')
    tr=tr.merge(regime,on='signal_day',how='left',validate='many_to_one')
    if tr.env_cell.isna().any() or tr.signal_regime_id.isna().any():raise ValueError('Missing descriptive clock-aligned labels')
    tr.to_parquet(out/'trades.parquet',index=False);tr.to_csv(out/'trades.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(rejections).to_csv(out/'rejections.csv',index=False,encoding='utf-8-sig')
    rows=[];prior=CAPITAL
    for fit in fits:
        g=e.loc[e.day.between(fit['test_start'],fit['test_end'])]
        tx=tr.loc[tr.fold.eq(fit['fold'])]
        m=performance(g.equity,prior,g.day.iloc[0],g.day.iloc[-1])
        rows.append(dict(fold=fit['fold'],parameter_id=fit['selected_parameter_id'],**m,
            buys=int(tx.side.eq('buy').sum()),sells=int(tx.side.eq('sell').sum()),fees=float(tx.fee.sum()),
            instrument_kind='stock',version='initial_daily_accounting_review',
            regime_ids=';'.join(tx.signal_regime_id.drop_duplicates())))
        prior=float(g.equity.iloc[-1])
    pd.DataFrame(rows).to_csv(out/'quarter-scores.csv',index=False,encoding='utf-8-sig')
    open_keys={(x['symbol'],x['buy_day']) for x in stats['open_positions']}
    rounds=[]
    for (s,buy),g in tr.groupby(['symbol','buy_day']):
        bought=g.loc[g.side.eq('buy')];sold=g.loc[g.side.eq('sell')]
        if bought.empty:continue
        cost=float((bought.quantity*bought.price+bought.fee).sum())
        net=float(sold.pnl_ex_dividend.sum())
        closed=(s,buy) not in open_keys
        rounds.append(dict(symbol=s,buy_day=buy,last_fill_day=g.day.max(),entry_type=bought.entry_type.iloc[0],
            env_cell=bought.env_cell.iloc[0],regime_id=bought.signal_regime_id.iloc[0],closed=closed,
            entry_cost=cost,realized_pnl_ex_dividend=net,net_return_ex_dividend=net/cost if closed else None))
    rt=pd.DataFrame(rounds);rt.to_csv(out/'round-trips.csv',index=False,encoding='utf-8-sig')
    cells=[]
    for (kind,cell),g in rt.groupby(['entry_type','env_cell']):
        v=g.loc[g.closed,'net_return_ex_dividend'].dropna().to_numpy();trim=np.sort(v)[:max(0,len(v)-int(np.ceil(len(v)*.05)))]
        cells.append(dict(entry_type=kind,env_cell=cell,closed_trades=len(v),pending=int((~g.closed).sum()),
            mean_net_ex_dividend=float(v.mean()) if len(v) else None,win_rate=float(np.mean(v>0)) if len(v) else None,
            trimmed_mean_ex_dividend=float(trim.mean()) if len(trim) else None,
            account_dividends='included in account NAV, not attributed to individual round trips',
            qualification='initial_daily_only_not_intraday_qualified'))
    pd.DataFrame(cells).to_csv(out/'pattern-environment.csv',index=False,encoding='utf-8-sig')
    regime_rows=[]
    for (kind,regime),g in rt.groupby(['entry_type','regime_id']):
        v=g.loc[g.closed,'net_return_ex_dividend'].dropna()
        regime_rows.append(dict(entry_type=kind,signal_regime_id=regime,closed=len(v),
            mean_net_ex_dividend=float(v.mean()) if len(v) else None))
    pd.DataFrame(regime_rows).to_csv(out/'pattern-regime.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(status='accounting_review_complete',max_nav_change=change,annual=stats['annual_return'],
        max_drawdown=stats['maximum_drawdown'],t_plus_zero=stats['t_plus_zero_fills'],round_trips=len(rt),closed=int(rt.closed.sum())),ensure_ascii=False))


if __name__=='__main__':run()
