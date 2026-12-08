"""Appendix IV daily revision. One revised exam, explicitly previously seen.

Reuses the corrected account and immutable native input cache. Design diagnostics
are restricted to 2021-2023; the fixed nine test examples are annotation only.
"""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import argparse
import bisect
import json
import math
import pickle
import sys

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
from engine import Parameters,holding_evidence,exit_intent,BUY_TYPES
from kpl_exam import (HERE,WORK,END,CAPITAL,PAIRS,STATE_CODE,financial_panel,simulate,
    performance,save_json,tag_tokens)
from rolling import parameter_grid
from observation_states import reconstruct
from tag_sources import history_packet,TZ

OUT=HERE/'daily_exam_v2'
GRID=HERE/'grid_v2.json'


class RevisionPolicy:
    def __init__(self,stage=4):self.stage=stage

    def entry_rows(self,bundle,pi,signal,selected,rows,*,event=None):
        if event is not None:
            from setup_conditions import measure
            return [measure(plan,event) for plan in rows]
        if 'minute_training_plans' in bundle:return bundle['minute_training_plans'].get(signal,[])
        if self.stage>=3:rows=bundle['revision_candidates'][pi][signal]
        else:
            def height(row):
                t=bisect.bisect_left(bundle.get('days',[]),row[6])
                return max(bundle['height'][signal,row[0]],bundle['height'][t,row[0]] if t<len(bundle.get('days',[])) else 0)
            rows=[r for r in rows if r[2]!=2 and height(r)<3]
        # N is holding evidence, not a universal entry filter. The completed
        # diagnostic used the old erroneous gate, preserved in CodeGraph v7.
        return rows

    def initialize_position(self,bundle,p,j,signal,selected):
        p.update(mainline_top_n=selected.mainline_top_n,retreat_share_drop=selected.retreat_share_drop,
            share_peak=float(bundle['theme_share'][signal,p['theme']]),divergence_start=None,
            divergence_reduced=False,divergence_repaired=False)

    def sell_decision(self,bundle,p,j,signal,fraction,reason,episode,*,event=None):
        if event is not None:
            if p.get('exit_conditions'):
                from setup_conditions import exit_observation
                event=exit_observation(BUY_TYPES[p['kind']],p['exit_conditions'],event)
            position=dict(buy_type=BUY_TYPES[p['kind']],entry_day=bundle['days'][p['buy']],quantity=p['quantity'],sellable_quantity=p['sellable_quantity'])
            intent=exit_intent(position,event,p['selected_parameters'])
            p['last_exit_intent']=intent
            return intent['desired_fraction'],intent['reason'],episode
        if self.stage<2:return fraction,reason,episode
        # Appendix IV's three holding conditions apply to a trend-holding
        # position, not to every entry class's distinct exit contract.
        if p['kind']!=2:return fraction,reason,episode
        fraction,reason=0.,'hold'
        k=p['theme'];D=bundle['data'];close=float(D['close'][signal,j])
        share=float(bundle['theme_share'][signal,k]);p['share_peak']=max(p.get('share_peak',share),share)
        # Use the preceding day's recognizable leader, avoiding a new winner.
        leader=int(bundle['theme_leader'][max(0,signal-1),k])
        leader_ma=None if leader<0 or not np.isfinite(bundle['ma10'][signal,leader]) else bool(D['close'][signal,leader]>=bundle['ma10'][signal,leader])
        stock_ma=None if not np.isfinite(bundle['ma10'][signal,j]) else bool(close>bundle['ma10'][signal,j])
        p0=Parameters(startup_confirmation=2,retreat_share_drop=p['retreat_share_drop'],
            mainline_top_n=p['mainline_top_n'],grid_source='#29 appendix IV holding evidence')
        measured=holding_evidence(dict(mainline_rank=float(bundle['theme_rank'][signal,k]) or None,
            leader_above_ma10=leader_ma,stock_above_ma10=stock_ma,
            share_retreat=bool(share<=p['share_peak']*(1-p['retreat_share_drop'])) if p['share_peak']>0 else None),p0)
        state=measured['state']
        if state=='退潮':return 1.,'evidence_mainline_retreat',episode
        if state=='主升':
            p.update(divergence_start=None,divergence_reduced=False,divergence_repaired=False)
        elif state=='分歧':
            if p.get('divergence_start') is None:p['divergence_start']=signal
            repaired=bool(close>=bundle['ma5'][signal,j] or close>p['signal_high'])
            p['divergence_repaired']=p.get('divergence_repaired',False) or repaired
            if signal-p['divergence_start']>=3 and not p['divergence_repaired']:
                return 1.,'divergence_three_sessions_without_reversal',p['divergence_start']
            if fraction<1 and not p.get('divergence_reduced',False):
                return .5,'evidence_mainline_divergence_once',p['divergence_start']
        return fraction,reason,episode

    def after_sell(self,p,reason):
        if reason=='evidence_mainline_divergence_once':p['divergence_reduced']=True


def prepare(out=OUT,*,frozen_diagnosis=False):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    with (HERE/'daily_exam_v1/prepared.pkl').open('rb') as stream:b=pickle.load(stream)
    b['original_candidates']=b['candidates'];b['original_state']=b['state'];b['original_episodes']=b['episodes']
    cache=out/('revision-facts.pkl' if frozen_diagnosis else 'revision-facts-prior-leader.pkl')
    if cache.exists():
        with cache.open('rb') as stream:b.update(pickle.load(stream))
        return b
    if frozen_diagnosis:raise ValueError('Frozen diagnostic cache is missing; do not recreate it from corrected code')
    days=b['days'];symbols=b['symbols'];D=b['data'];C=D['close'];n,N=C.shape;K=len(b['topics'])
    previous=np.vstack([np.full(N,np.nan),C[:-1]])
    with np.errstate(divide='ignore',invalid='ignore'):returns=C/previous-1
    valid=np.isfinite(C)&(C>0)&np.isfinite(previous)&(previous>0)&np.isfinite(D['amount'])&(D['amount']>0)
    up=valid&(np.abs(C-D['upper'])<=np.abs(D['factor'])*.0051)
    height=np.zeros((n,N),np.int16);streak=np.zeros(N,np.int16)
    for t in range(n):
        streak=np.where(up[t],streak+1,0);height[t]=streak
    ma5=pd.DataFrame(C).rolling(5,min_periods=5).mean().to_numpy()
    ma10=pd.DataFrame(C).rolling(10,min_periods=10).mean().to_numpy()
    finance=financial_panel(days,symbols)
    packets,_=history_packet(WORK,datetime.now(TZ),END,tag_tokens)
    topic_ids={s:i for i,s in enumerate(b['topics'])};symbol_ids={s:i for i,s in enumerate(symbols)}
    rank=np.full((n,K),32767,np.int16);share=np.zeros((n,K),np.float32);leader=np.full((n,K),-1,np.int16)
    state=np.zeros((4,n,K),np.int8);episodes=np.full((4,n,K),-1,np.int16)
    candidates=[[[] for _ in days] for _ in PAIRS];coverage=[];entry_counts=Counter()
    excluded={'SZ000333','SZ000921','SH600060','SH600336','SH600261'}
    def collect(t,day,latest,facts,results,metrics,leaders,ret,limit,active):
        ordered=sorted(metrics,key=lambda tag:(-metrics[tag]['share'],tag))
        for pos,tag in enumerate(ordered,1):
            k=topic_ids[tag];rank[t,k]=pos;share[t,k]=metrics[tag]['share'];leader[t,k]=leaders[tag]
        if t:episodes[:,t]=episodes[:,t-1]
        for tag,f in facts.items():
            k=topic_ids[tag]
            for pi,result in enumerate(results[tag]):
                code=STATE_CODE[result['state']];state[pi,t,k]=code
                if result['state_changed']:episodes[pi,t,k]=t
                if code not in (1,2,3) or result['confirmation'] not in ('observed','observed_proxy'):continue
                # The pullback identity was known before today's decline.
                # Do not select today's largest mover and then demand it fall.
                for s in [f['previous_leader_symbol']] if f.get('previous_leader_symbol') else []:
                    j=symbol_ids[s];item=latest[s[2:]]
                    if finance[t,j]!=1 or s in excluded or any(x in ('家电','家用电器') for x in item['tags']):continue
                    touch=(D['low'][t,j]<=ma5[t,j]<=C[t,j]) or (D['low'][t,j]<=ma10[t,j]<=C[t,j])
                    listing=bisect.bisect_left(days,item['membership_day'])
                    if max(height[t,j],height[listing,j])>=3:
                        entry_counts['three_plus_board_requires_minute_board_trigger']+=1;continue
                    if not (ret[j]<0 and touch):continue
                    pooling=code==2 and f['share_rising'] is True
                    candidates[pi][t].append((j,k,1,bool(pooling),float(C[t,j]),float(D['high'][t,j]),
                        item['membership_day'],metrics[tag]['relative'],float(ret[j]-(metrics[tag]['relative']+ret[active].mean())),float(D['amount'][t,j])))
                    entry_counts['measured_divergence_dip']+=1
        coverage.append(dict(day=day,signal_label_stock_count=sum(x['signal_label_usable'] for x in latest.values()),
            retained_label_stock_count=len(latest),observed_single_label_pools=len(facts)))
        if (t+1)%250==0:print(f'revised facts {t+1}/{n}',flush=True)
    final=pd.DataFrame({k:D[k][-1] for k in ('open','high','low','close','upper','lower','factor','amount')},index=symbols)
    final['prev_close']=previous[-1]
    m=SimpleNamespace(symbols=symbols,_dates={d:t for t,d in enumerate(days)},data=D,_prev=previous)
    reconstruct(m,packets,days,final,{},[],on_day=collect)
    legacy_rank=np.full((n,K),32767,np.int16);legacy_share=np.zeros((n,K),np.float32)
    legacy_leader=np.full((n,K),-1,np.int16)
    def collect_legacy(t,day,latest,facts,results,metrics,leaders,ret,limit,active):
        for pos,tag in enumerate(sorted(metrics,key=lambda x:(-metrics[x]['share'],x)),1):
            k=topic_ids[tag];legacy_rank[t,k]=pos;legacy_share[t,k]=metrics[tag]['share'];legacy_leader[t,k]=leaders[tag]
    reconstruct(m,packets,days,final,{},[],on_day=collect_legacy,signal_window=None,expiry=None,strongest_only=False)
    revised=dict(height=height,ma5=ma5,ma10=ma10,theme_rank=rank,theme_share=share,theme_leader=leader,
        short_theme_rank=rank,short_theme_share=share,short_theme_leader=leader,
        legacy_theme_rank=legacy_rank,legacy_theme_share=legacy_share,legacy_theme_leader=legacy_leader,
        revision_state=state,revision_episodes=episodes,revision_candidates=candidates)
    with cache.open('wb') as stream:pickle.dump(revised,stream,protocol=pickle.HIGHEST_PROTOCOL)
    pd.DataFrame(coverage).to_csv(out/'source-coverage-prior-leader.csv',index=False,encoding='utf-8-sig')
    save_json(out/'preparation-prior-leader.json',dict(sessions=n,topics=K,entry_counts=dict(entry_counts),
        source='same native prices, financial versions, corporate actions and KPL archive as v1',
        entry_recognition='previous-session leader still in the dated pool; partial strong-stock proxy',
        label_policy='signal-day/prior2, expiry>5, exact strongest label; absent historical native strength uses amount share',
        active_entry='measured divergence dip only in daily exam; board chronology, ice-point, tail and good-price setups remain unmeasured',
        models=0))
    b.update(revised)
    return b


def configure(b,stage=4):
    b['revision_policy']=RevisionPolicy(stage) if stage else None
    b['state']=b['revision_state'] if stage>=3 else b['original_state']
    b['episodes']=b['revision_episodes'] if stage>=3 else b['original_episodes']
    b['candidates']=b['original_candidates']
    for field in ('theme_rank','theme_share','theme_leader'):
        b[field]=b[('short_' if stage>=3 else 'legacy_')+field]


def training_diagnostics(b,grid,out):
    path=out/'training-2021-2023-changes.csv'
    if path.exists():return
    # A declared grid-first reference, not a choice based on a test return.
    p=Parameters(**{k:v for k,v in grid[0].items() if k!='parameter_id'})
    rows=[]
    for stage in range(5):
        configure(b,stage)
        stats,*_=simulate(b,'2021-01-01','2023-12-31',lambda day:p,detail=True)
        rows.append(dict(stage=stage,parameter_id=grid[0]['parameter_id'],period='2021-2023 design diagnostic only',**stats))
        print(f'design diagnostic stage {stage}: {stats["fills"]} fills',flush=True)
    pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig')


def annotate_fixed_nine(b,out):
    path=out/'fixed-nine-relabel.csv'
    if path.exists():return
    fixed=pd.read_csv(HERE/'daily_exam_v1/attribution/case-selection.csv')
    days=b['days'];symbols={s:j for j,s in enumerate(b['symbols'])};rows=[]
    for r in fixed.itertuples():
        t=bisect.bisect_left(days,r.buy_day)-1;j=symbols[r.symbol];D=b['data'];c=D['close'][t,j]
        touch=bool((D['low'][t,j]<=b['ma5'][t,j]<=c) or (D['low'][t,j]<=b['ma10'][t,j]<=c))
        falling=bool(c<D['close'][t-1,j]);height=int(b['height'][t,j])
        possible='打板' if height>=3 else '分歧低吸' if falling and touch else None
        rows.append(dict(original_rank=r.rank,symbol=r.symbol,original_buy_day=r.buy_day,signal_day=days[t],
            original_buy_type=r.entry_type,signal_daily_continuous_height=height,
            divergence_dip=bool(falling and touch and height<3),possible_new_category=possible,
            valid_new_entry=False,
            reason='原触发仅状态切换，已删除；三板以上只可打板，缺有时序的打板触发' if height>=3 else
                '原触发仅状态切换；不能把涨停后的趋势追买重新命名为低吸、冰点首板或中线好价格',
            allowed_categories='分歧低吸|尾盘/低吸套利|打板|冰点后修复首板|中线好价格',
            boundary='原问题账固定九例，仅重标，不重选样、不用其收益调参；纠错账为269买入'))
    pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig')


def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    done=out/'run.json'
    if done.exists() and json.loads(done.read_text('utf8')).get('status')=='completed_revised_daily_exam':
        return dict(status='preserved_diagnostic_no_rerun',original_run=json.loads(done.read_text('utf8')),
            current_code_changed=True,current_evaluation='unperformed; old result is not a validation of corrected entries',
            old_implementation_snapshot='rule29-mixed-tags-appendix4-20261107-v7')
    grid,digest=parameter_grid(GRID);b=prepare(out)
    byid={r['parameter_id']:Parameters(**{k:v for k,v in r.items() if k!='parameter_id'}) for r in grid}
    b['parameter_ids']={repr(asdict(p)):key for key,p in byid.items()}
    save_json(out/'exam-spec.json',dict(version='appendix-IV-daily-revision',test_period_previously_seen=1,
        test=['2024-01-01',END],grid_sha256=digest,grid_combinations=len(grid),
        price_gate='shared corrected engine.crossed_limit, range plus one tick; sealed excluded',
        design_input='J quoted sources and 2021-2023 training diagnostics only; fixed nine are annotation, no tuning',
        individual_change_measurement='predeclared p00, training-only sequential stages; test final once',
        incomplete_entry_types=['tail/arbitrage intraday trigger','board time order','ice-point definition','midline good-price definition'],
        deadline_parameter='retained approved grid; not simulated with an invented intraday clock',
        floor_queue='minute sensitivity requires qualified timestamped bars; daily bar cannot establish minute close/volume',
        model_calls=0))
    annotate_fixed_nine(b,out)
    (out/'costs.json').write_bytes((HERE/'daily_exam_v1/costs.json').read_bytes())
    training_diagnostics(b,grid,out);configure(b,4)
    fits=[];training=[]
    for quarter in pd.period_range('2024Q1','2026Q2',freq='Q'):
        test_start=quarter.start_time.strftime('%Y-%m-%d');start=(quarter.start_time-pd.DateOffset(years=3)).strftime('%Y-%m-%d')
        end=(quarter.start_time-pd.Timedelta(days=1)).strftime('%Y-%m-%d');path=out/f'training-{quarter}.csv'
        if path.exists():rows=pd.read_csv(path).to_dict('records')
        else:
            rows=[]
            for r in grid:
                p=byid[r['parameter_id']];stats,*_=simulate(b,start,end,lambda day,p=p:p)
                rows.append(dict(fold=str(quarter),parameter_id=r['parameter_id'],train_start=start,train_end=end,**stats))
            pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig')
        def score(r):
            annual,dd=r['annual_return'],r['maximum_drawdown']
            return annual/dd if dd>0 else math.inf if annual>0 else 0. if annual==0 else -math.inf
        best=max(rows,key=lambda r:(score(r),-int(r['parameter_id'][1:])))
        fit=dict(fold=str(quarter),train_start=start,train_end=end,test_start=test_start,
            test_end=quarter.end_time.strftime('%Y-%m-%d'),selected_parameter_id=best['parameter_id'],
            training_return=best['total_return'],training_annual=best['annual_return'],training_drawdown=best['maximum_drawdown'],
            parameters=asdict(byid[best['parameter_id']]),grid_sha256=digest,test_period_previously_seen=1)
        fits.append(fit);training.extend(rows);save_json(out/f'fit-{quarter}.json',fit)
        print(f'revised fit {quarter}: {best["parameter_id"]}, annual={best["annual_return"]:.6%}',flush=True)
    save_json(out/'fits.json',fits);pd.DataFrame(training).to_csv(out/'training-all.csv',index=False,encoding='utf-8-sig')
    fit_by_quarter={f['fold']:byid[f['selected_parameter_id']] for f in fits}
    account=out/'completed-account.pkl'
    if account.exists():
        with account.open('rb') as stream:stats,equity,trades,rejections,gaps,audit=pickle.load(stream)
    else:
        audit={}
        stats,equity,trades,rejections,gaps=simulate(b,'2024-01-01',END,
            lambda day:fit_by_quarter[str(pd.Timestamp(day).to_period('Q'))],detail=True,audit=audit)
        with account.open('wb') as stream:pickle.dump((stats,equity,trades,rejections,gaps,audit),stream,protocol=pickle.HIGHEST_PROTOCOL)
    from correction import verify
    price_checks,checks=verify(b,stats,equity,trades,audit)
    price_checks.to_csv(out/'fill-price-check.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(equity).to_csv(out/'equity.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(trades).to_csv(out/'trades.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(trades).to_parquet(out/'trades.parquet',index=False)
    pd.DataFrame(rejections).to_csv(out/'rejections.csv',index=False,encoding='utf-8-sig')
    save_json(out/'verification.json',checks);save_json(out/'summary.json',stats);save_json(out/'factor-gaps.json',gaps)
    prior=CAPITAL;scores=[];e=pd.DataFrame(equity)
    for fit in fits:
        part=e.loc[e.day.between(fit['test_start'],fit['test_end'])]
        result=performance(part.equity,prior,part.day.iloc[0],part.day.iloc[-1]);prior=float(part.equity.iloc[-1])
        scores.append(dict(fold=fit['fold'],parameter_id=fit['selected_parameter_id'],**result,
            test_period_previously_seen=1,instrument_kind='stock'))
    pd.DataFrame(scores).to_csv(out/'quarter-scores.csv',index=False,encoding='utf-8-sig')
    result=dict(status='completed_revised_daily_exam',test_period_previously_seen=1,model_calls=0,
        summary=stats,checks=checks,latest_fit=str(out/'fit-2026Q2.json'),remaining='qualified minute execution and other unmeasured buy-type setups')
    save_json(done,result);print(json.dumps(result,ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--run',action='store_true');parser.add_argument('--prepare',action='store_true')
    args=parser.parse_args()
    if args.run:run()
    elif args.prepare:prepare()
    else:parser.error('Choose --prepare or --run')
