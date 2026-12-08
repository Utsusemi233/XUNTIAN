"""#29 appendix II: first daily-only rolling stock account examination.

New scheme, new outputs. No old holdout replay, model, network or live account.
KPL day-end tags are carried only after their dated first observation.
"""
from __future__ import annotations
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
import argparse
import ast
import bisect
import hashlib
import importlib.util
import json
import math
import pickle
import sys
import time

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
sys.path.insert(0,str(HERE))
from engine import Parameters,mainline_step,BUY_TYPES,crossed_limit
from rolling import parameter_grid

OUT=HERE/'daily_exam_v1'
END='2026-06-30'
CAPITAL=10_000_000.
STATE_CODE={'观察':0,'启动':1,'主升':2,'分歧':3,'退潮':4}
PAIRS=[(a,b) for a in (2,3) for b in (.2,.3)]


def save_json(path,body):
    def default(x):
        return x.item() if isinstance(x,np.generic) else str(x)
    Path(path).write_text(json.dumps(body,ensure_ascii=False,indent=2,default=default,allow_nan=False)+'\n',encoding='utf8')


def symbol(code):return code[-2:]+code[:6]


def tag_tokens(value):
    """The existing KPL interpretation: exact nonempty '、' separated labels."""
    return sorted(set(x.strip() for x in str(value or '').split('、') if x.strip()))


def tag_pool_metrics(returns,amounts,limit_up,total_amount,total_up,market_return):
    """Facts of the known tag subset, never a claim of full constituents."""
    return dict(share=float(amounts.sum()/total_amount) if total_amount>0 else np.nan,
        diffusion=float(np.mean(returns>0)),
        concentration=float(limit_up.sum()/total_up) if total_up else np.nan,
        relative=float(returns.mean()-market_return))


def recognized_members(indices,returns,amounts,symbols,first_times):
    """Same largest-mover/earliest-limit recognition used in the initial core."""
    best=max(indices,key=lambda j:(returns[j],amounts[j],symbols[j]))
    times=[first_times[j] for j in indices if j in first_times]
    earliest=min(times) if times else None
    return best,[j for j in indices if j==best or (earliest and first_times.get(j)==earliest)]


def tag_state_facts(day,previous_day,sector_id,metrics,old,leader_return=None,
                    leader_amount=None,old_leader_amount=None,leader_was_up=None,leader_is_up=None,
                    source_kind='dated_KPL_tags_not_full_constituents',strength_rising=None,pool_return=None):
    """Shared daily interpretation; observation producers do not invent another state path."""
    def rising(key):
        return None if old is None or not np.isfinite(old[key]) or not np.isfinite(metrics[key]) else bool(metrics[key]>old[key])
    lead_ok=leader_return is not None
    divergence=None if not lead_ok or previous_day is None else bool((leader_was_up and not leader_is_up) or
        (leader_return<0 and leader_amount>old_leader_amount))
    strength=metrics['relative'];diffusion=metrics['diffusion']
    return dict(day=day,previous_session_day=previous_day,sector_id=sector_id,source_kind=source_kind,
        strength_rising=strength_rising,share_rising=rising('share'),
        limit_concentration_rising=rising('concentration'),diffusion_rising=rising('diffusion'),
        relative_strength_rising=rising('relative'),leading_relative_strength=bool(strength>0),
        leader_divergence=divergence,sector_intact=None if old is None else bool(strength>=0 and diffusion>=old['diffusion']),
        diffusion_reversing=None if old is None else bool(diffusion<old['diffusion']),amount_share=metrics['share'],
        leader_structure_broken=None if not lead_ok or pool_return is None else bool(leader_return<0 and leader_return<pool_return))


def financial_panel(days,symbols):
    root=WORK/'private/research/market-patterns-20261105/research-ABCD/B/v2/financial_snapshots.csv.gz'
    f=pd.read_csv(root,usecols=['symbol','period','NOTICE_DATE','version_available_date','PARENTNETPROFIT'])
    f=f.dropna(subset=['NOTICE_DATE','version_available_date','PARENTNETPROFIT'])
    f['available']=f[['NOTICE_DATE','version_available_date']].max(axis=1)
    f=f.loc[f.available.le(days[-1])].sort_values('available')
    events=list(f[['symbol','period','available','PARENTNETPROFIT']].itertuples(index=False,name=None))
    cols={s:j for j,s in enumerate(symbols)}
    panel=np.full((len(days),len(symbols)),-1,np.int8)
    versions={};latest={};eligible=np.full(len(symbols),-1,np.int8);cursor=0
    for t,day in enumerate(days):
        changed=set()
        while cursor<len(events) and events[cursor][2]<day:
            s,period,available,profit=events[cursor];cursor+=1
            if s not in cols:continue
            versions[(s,period)]=float(profit);latest[s]=max(latest.get(s,period),period);changed.add(s)
        for s in changed:
            period=latest[s];prior=(pd.Timestamp(period)-pd.DateOffset(years=1)).strftime('%Y-%m-%d')
            value=versions[(s,period)];base=versions.get((s,prior))
            eligible[cols[s]]=-1 if base is None or base==0 else int(value>0 and (value-base)/abs(base)>=0)
        panel[t]=eligible
    return panel


def corporate_actions(days,symbols,out):
    f=pd.read_parquet(HERE/'output/stock-dividends-source.parquet')
    f=f.loc[f.div_proc.str.strip().eq('实施')&f.record_date.notna()&f.ex_date.notna()].copy()
    f['known']=f.imp_ann_date.fillna(f.ann_date)
    f=f.loc[f.known.notna()&f.known.le(f.record_date)&f.ex_date.between(days[0].replace('-',''),days[-1].replace('-',''))]
    # The event calculator already interprets absent cash/bonus as zero.
    # Canonicalize before version comparison too, so null-vs-zero duplicate
    # representations do not suppress an otherwise identical stock bonus.
    f['cash_div_tax']=pd.to_numeric(f.cash_div_tax,errors='coerce').fillna(0.)
    f['stk_div']=pd.to_numeric(f.stk_div,errors='coerce').fillna(0.)
    fields=['ts_code','record_date','ex_date','pay_date','div_listdate','cash_div_tax','stk_div']
    f=f[fields+['known']].drop_duplicates().sort_values('known')
    # Keep latest implemented disclosure available by record date, never a
    # later revision. Unresolved simultaneous amount versions remain excluded.
    keys=['ts_code','record_date','ex_date']
    f=f.loc[f.known.eq(f.groupby(keys).known.transform('max'))].drop_duplicates(fields)
    conflict=f.duplicated(keys,keep=False)
    f.loc[conflict].to_csv(out/'corporate-action-conflicts.csv',index=False,encoding='utf-8-sig')
    bad=set(symbol(x) for x in f.loc[conflict,'ts_code'])
    f=f.loc[~conflict]
    names={s:j for j,s in enumerate(symbols)};records=defaultdict(list);ex=defaultdict(list)
    events=[]
    def index(day):
        if pd.isna(day):return None
        s=str(day);s=s[:4]+'-'+s[4:6]+'-'+s[6:8]
        i=bisect.bisect_left(days,s)
        return i if i<len(days) else len(days)
    for r in f.to_dict('records'):
        s=symbol(r['ts_code'])
        if s not in names:continue
        rt,et=index(r['record_date']),index(r['ex_date'])
        if rt is None or et is None or et>=len(days):continue
        cash=0. if pd.isna(r['cash_div_tax']) else float(r['cash_div_tax'])
        bonus=0. if pd.isna(r['stk_div']) else float(r['stk_div'])
        pay=index(r['pay_date']);listing=index(r['div_listdate'])
        event=dict(id=len(events),j=names[s],record=rt,ex=et,pay=pay if pay is not None else et,
            listing=max(et,listing if listing is not None else et),cash=cash,bonus=bonus)
        events.append(event);records[rt].append(event);ex[et].append(event)
    return dict(records=dict(records),ex=dict(ex),events=events,ambiguous_symbols=bad)


def prepare(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    cache=out/'prepared.pkl'
    if cache.exists():
        with cache.open('rb') as stream:return pickle.load(stream)
    started=time.time()
    z=np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False)
    days=[str(x) for x in z['days'] if str(x)<=END];n=len(days);symbols=[str(x) for x in z['symbols']]
    data={k:z[k][:n].astype(np.float64) for k in ('open','high','low','close','upper','lower','factor','amount')}
    z.close();C=data['close'];factor=data['factor'];N=len(symbols)
    raw={k:np.round(data[k]/factor,2) for k in ('open','high','low','close','upper','lower')}
    mark=pd.DataFrame(raw['close']).where(lambda x:x>0).ffill().to_numpy()
    previous=np.vstack([np.full(N,np.nan),C[:-1]])
    returns=C/previous-1
    valid=np.isfinite(C)&(C>0)&np.isfinite(previous)&(previous>0)&np.isfinite(data['amount'])&(data['amount']>0)
    up=valid&(np.abs(C-data['upper'])<=np.abs(factor)*.0051)
    ma5=pd.DataFrame(C).rolling(5,min_periods=5).mean().to_numpy()
    ma10=pd.DataFrame(C).rolling(10,min_periods=10).mean().to_numpy()
    shsz=np.array([s.startswith(('SH','SZ')) for s in symbols])
    turnover=np.where(valid&shsz,data['amount'],0).sum(axis=1)
    med=pd.Series(turnover).shift(1).rolling(60,min_periods=60).median().to_numpy()
    volume_ratio=turnover/med
    capacity=pd.DataFrame(data['amount']).shift(1).rolling(5,min_periods=5).mean().to_numpy()*.02
    finance=financial_panel(days,symbols)
    tags=pd.read_parquet(WORK/'trader/data/sources/tushare_channel/packages/kpl_list/data.parquet')
    tags['day']=pd.to_datetime(tags.trade_date).dt.strftime('%Y-%m-%d')
    tags=tags.loc[tags.day.le(END)]
    tags['topics']=tags.theme.fillna('').map(tag_tokens)
    topics=sorted({y for xs in tags.topics for y in xs});topic_ids={s:i for i,s in enumerate(topics)}
    names={s:j for j,s in enumerate(symbols)};daily_tags={d:g for d,g in tags.groupby('day')}
    members=[set() for _ in topics];stock_topics=[set() for _ in symbols];membership_day=[None]*N
    state=np.zeros((4,n,len(topics)),np.int8);episodes=np.full((4,n,len(topics)),-1,np.int16)
    rel=np.full((n,len(topics)),np.nan,np.float32)
    candidates=[[[] for _ in days] for _ in PAIRS]
    history=[{} for _ in PAIRS];previous_metrics={};previous_leaders={};coverage=[]
    excluded={'SZ000333','SZ000921','SH600060','SH600336','SH600261'}
    params=[Parameters(startup_confirmation=a,retreat_share_drop=b,grid_source='29 appendix 22:25') for a,b in PAIRS]
    for t,day in enumerate(days):
        first_times={}
        if day in daily_tags:
            for r in daily_tags[day].itertuples():
                j=names.get(symbol(r.ts_code))
                if j is None:continue
                if r.topics:
                    new={topic_ids[x] for x in r.topics}
                    for k in stock_topics[j]-new:members[k].discard(j)
                    for k in new-stock_topics[j]:members[k].add(j)
                    stock_topics[j]=new;membership_day[j]=day
                if isinstance(r.lu_time,str) and len(r.lu_time)==8:first_times[j]=r.lu_time
        total_up=up[t].sum();total_amount=np.where(valid[t],data['amount'][t],0).sum()
        market_ret=float(np.mean(returns[t,valid[t]])) if valid[t].any() else 0.
        metrics={};leaders={};active=0
        if t:state[:,t]=state[:,t-1];episodes[:,t]=episodes[:,t-1]
        for k,group in enumerate(members):
            js=np.array(sorted(j for j in group if valid[t,j]),dtype=int)
            if not len(js):
                if k in previous_metrics:
                    state[:,t,k]=4
                    for pi in range(4):history[pi].pop(k,None)
                continue
            active+=1
            rr=returns[t,js];amount=data['amount'][t,js]
            m=tag_pool_metrics(rr,amount,up[t,js],total_amount,total_up,market_ret)
            share,diffusion,concentration,strength=(m[x] for x in ('share','diffusion','concentration','relative'))
            rel[t,k]=strength
            old=previous_metrics.get(k);old_leader=previous_leaders.get(k)
            lead_ok=old_leader is not None and old_leader in group and valid[t,old_leader]
            def rising(key):return None if old is None or not np.isfinite(old[key]) or not np.isfinite(m[key]) else bool(m[key]>old[key])
            f=tag_state_facts(day,days[t-1] if t else None,'kpl-tag:'+topics[k],m,old,
                leader_return=float(returns[t,old_leader]) if lead_ok else None,
                leader_amount=float(data['amount'][t,old_leader]) if lead_ok else None,
                old_leader_amount=float(data['amount'][t-1,old_leader]) if lead_ok and t else None,
                leader_was_up=bool(up[t-1,old_leader]) if lead_ok and t else None,
                leader_is_up=bool(up[t,old_leader]) if lead_ok else None,pool_return=float(rr.mean()))
            best,recognized=recognized_members(js,returns[t],data['amount'][t],symbols,first_times)
            leaders[k]=best;metrics[k]=m
            for pi,p in enumerate(params):
                result=mainline_step(f,history[pi].get(k),p);history[pi][k]=result
                code=STATE_CODE[result['state']];state[pi,t,k]=code
                if result['state_changed']:episodes[pi,t,k]=t
                if code not in (1,2,3):continue
                # Missing native strength is disclosed as a tag/daily proxy;
                # no native strength threshold is manufactured.
                if result['confirmation'] not in ('observed','observed_proxy'):continue
                for j in recognized:
                    if finance[t,j]!=1 or symbols[j] in excluded or any(topics[x] in ('家电','家用电器') for x in stock_topics[j]):continue
                    touch=(data['low'][t,j]<=ma5[t,j]<=C[t,j]) or (data['low'][t,j]<=ma10[t,j]<=C[t,j])
                    if returns[t,j]<0 and touch:kind=1
                    elif result['state_changed'] and code in (1,2):kind=2
                    else:continue
                    pooling=code==2 and rising('share') is True
                    candidates[pi][t].append((j,k,kind,bool(pooling),float(C[t,j]),float(data['high'][t,j]),
                        membership_day[j],strength,float(returns[t,j]-rr.mean()),float(data['amount'][t,j])))
        coverage.append(dict(day=day,kpl_rows=len(daily_tags[day]) if day in daily_tags else 0,
            known_tagged_stocks=sum(bool(x) for x in stock_topics),active_topics=active,
            native_strength_available=False))
        previous_metrics,previous_leaders=metrics,leaders
        if (t+1)%250==0:print(f'KPL facts {t+1}/{n}; topics={active}; seconds={time.time()-started:.1f}',flush=True)
    corporate=corporate_actions(days,symbols,out)
    result=dict(days=days,symbols=symbols,data=data,raw=raw,mark=mark,state=state,episodes=episodes,relative=rel,
        candidates=candidates,volume_ratio=volume_ratio,capacity=capacity,corporate=corporate,topics=topics)
    with cache.open('wb') as stream:pickle.dump(result,stream,protocol=pickle.HIGHEST_PROTOCOL)
    pd.DataFrame(coverage).to_csv(out/'source-coverage.csv',index=False,encoding='utf-8-sig')
    save_json(out/'input-summary.json',dict(kind='first_daily_KPL_tag_reconstruction',end=END,
        sessions=n,symbols=len(symbols),topic_tokens=len(topics),tag_rows=len(tags),tag_last_day=tags.day.max(),
        tag_policy='latest observed nonempty per-stock tag set, forward carry only; no current constituent backfill',
        native_strength='not available throughout history; daily proxy, no fixed strength threshold',
        dividend_source='local dividend.tar.gz SHA256 c512a38066a029e62b45ca60ebf29560abcbf352e25c4852c8022d874aafd018',
        corporate_events=len(corporate['events']),corporate_ambiguous_symbols=sorted(corporate['ambiguous_symbols']),
        source_clock='historical day-end reconstruction, actual local acquisition in 2026; not proof of vintage intraday access'))
    return result


def costs(day,side,price,qty,etf=False):
    value=price*qty
    commission=round(max(5.,value*.0003),2)
    stamp=0. if etf or side=='buy' else round(value*(.0005 if day>='2023-08-28' else .001),2)
    transfer=0. if etf else round(value*.00001,2)
    slippage=round(value*.001,2)
    return dict(commission=commission,stamp_tax=stamp,transfer_fee=transfer,slippage=slippage)


def performance(equity,initial,first,last):
    values=np.r_[initial,np.asarray(equity,float)]
    dd=float((1-values/np.maximum.accumulate(values)).max())
    years=max((pd.Timestamp(last)-pd.Timestamp(first)).days+1,1)/365.25
    total=float(values[-1]/initial-1);annual=float((values[-1]/initial)**(1/years)-1)
    return dict(initial=initial,terminal=float(values[-1]),total_return=total,annual_return=annual,
        maximum_drawdown=dd,return_drawdown=annual/dd if dd>0 else None)


def simulate(bundle,start,end,parameters_by_day,detail=False,audit=None):
    days=bundle['days'];symbols=bundle['symbols'];raw=bundle['raw'];D=bundle['data']
    a=bisect.bisect_left(days,start);b=bisect.bisect_right(days,end)
    cash=CAPITAL;positions={};receivables=[];entitlements={};trades=[];equity=[];rejections=[]
    policy=bundle.get('revision_policy')
    last_equity=CAPITAL;fee_sum=0.;dividend_sum=0.;factor_gaps=[];ca_conflicts=set();serial=0
    def value(t):
        return cash+sum(x['amount'] for x in receivables)+sum(
            sum(l['q'] for l in p['lots'])*float(bundle['mark'][t,j]) for j,p in positions.items())
    def quantity(p):return sum(l['q'] for l in p['lots'])
    def observe(kind,**row):
        if audit is not None:audit.setdefault(kind,[]).append(row)
    for t in range(a,b):
        day=days[t];selected=parameters_by_day(day);pi=PAIRS.index((selected.startup_confirmation,selected.retreat_share_drop))
        cash_start=cash;inventory_start={symbols[j]:quantity(p) for j,p in positions.items()}
        paid_cash=0.;bonus_today={};buy_cash=0.;sell_cash=0.
        # Corporate entitlements were captured at the actual record-date close.
        for e in bundle['corporate']['ex'].get(t,[]):
            held=entitlements.get(e['id'])
            if not held:continue
            q,origin=held
            amount=q*e['cash']
            if amount:
                receivables.append(dict(amount=amount,pay=e['pay']));dividend_sum+=amount
            bonus=math.floor(q*e['bonus']+1e-8)
            if bonus:
                j=e['j']
                if j not in positions:positions[j]=dict(origin,lots=[],basis=0.)
                positions[j]['lots'].append(dict(q=bonus,buy=t-1,available=e['listing']))
                bonus_today[symbols[j]]=bonus_today.get(symbols[j],0)+bonus
        for r in list(receivables):
            if r['pay']<=t:cash+=r['amount'];paid_cash+=r['amount'];receivables.remove(r)
        occupied=set(positions)
        # Decisions use the previous completed daily bar; execution uses only
        # today's daily crossing. No same-day entry can be sold.
        signal=t-1
        if signal>=0:
            for j,p in list(positions.items()):
                q=quantity(p)
                if q<=0:positions.pop(j,None);continue
                if symbols[j] in bundle['corporate']['ambiguous_symbols']:ca_conflicts.add(symbols[j])
                old_factor=D['factor'][signal,j];new_factor=D['factor'][t,j]
                if old_factor>0 and new_factor>0 and abs(new_factor/old_factor-1)>1e-5 and not any(e['j']==j for e in bundle['corporate']['ex'].get(t,[])):
                    factor_gaps.append((day,symbols[j]))
                state=int(bundle['state'][p['pair'],signal,p['theme']]);episode=int(bundle['episodes'][p['pair'],signal,p['theme']])
                fraction=0.;reason='hold'
                if p['kind']==2:
                    if state==4:fraction=1.;reason='mainline_retreat'
                    elif state==3 and episode not in p['reduced']:fraction=.5;reason='mainline_divergence'
                else:
                    c=D['close'][signal,j]
                    if c>=p['signal_high'] or c>p['entry_adj']:fraction=1.;reason='daily_reversal_or_positive_rebound'
                    elif signal-p['buy']>=p['reversal_sessions']:fraction=1.;reason='reversal_wait_deadline'
                if policy is not None:
                    fraction,reason,episode=policy.sell_decision(bundle,p,j,signal,fraction,reason,episode)
                if fraction==1:p['pending_full_reason']=reason
                if p.get('pending_full_reason'):fraction=1.;reason=p['pending_full_reason']
                desired=q if fraction==1 else math.floor(q*.5/100)*100 if fraction else 0
                if policy is not None and fraction==.5 and desired<100:desired=q;fraction=1.
                observe('sell_decisions',day=day,signal_day=days[signal],symbol=symbols[j],buy_day=days[p['buy']],
                    theme=bundle['topics'][p['theme']],parameter_id=p['parameter_id'],holding=q,
                    state=state,episode=episode,desired_quantity=desired,reason=reason)
                if not desired:continue
                sellable=sum(l['q'] for l in p['lots'] if l['buy']<t and l['available']<=t)
                order=dict(day=day,signal_day=days[signal],symbol=symbols[j],side='sell',buy_day=days[p['buy']],
                    theme=bundle['topics'][p['theme']],parameter_id=p['parameter_id'],quantity=desired,
                    holding=q,sellable=sellable,cash_before=cash,reason=reason)
                if desired>sellable:
                    observe('orders',**order,status='rejected',reject_reason='whole_order_t_plus_one')
                    if detail:rejections.append(dict(day=day,symbol=symbols[j],reason='whole_order_t_plus_one',quantity=desired,sellable=sellable))
                    continue
                price=round(float(D['close'][signal,j]/D['factor'][t,j]),2)
                if not np.isfinite(price) or price<=0:
                    observe('orders',**order,status='rejected',reject_reason='missing_price')
                    continue
                sealed=raw['high'][t,j]<=raw['lower'][t,j]+.005 and raw['low'][t,j]>=raw['lower'][t,j]-.005
                order.update(price=price,day_low=float(raw['low'][t,j]),day_high=float(raw['high'][t,j]))
                if not crossed_limit('sell',price,raw['low'][t,j],raw['high'][t,j],.01,sealed=sealed):
                    why='sealed_lower' if sealed else 'limit_outside_bar' if price<raw['low'][t,j] or price>raw['high'][t,j] else 'no_one_tick_cross'
                    observe('orders',**order,status='rejected',reject_reason=why)
                    continue
                parts=costs(day,'sell',price,desired);fee=sum(parts.values());notional=desired*price
                basis=p['basis']*desired/q;p['basis']-=basis;cash+=notional-fee;fee_sum+=fee
                sell_cash+=notional-fee
                observe('orders',**order,status='filled',reject_reason=None,fee=fee,cash_after=cash)
                remaining=desired
                for lot in p['lots']:
                    if lot['buy']>=t or lot['available']>t:continue
                    used=min(remaining,lot['q']);lot['q']-=used;remaining-=used
                    if used:observe('sell_lots',day=day,symbol=symbols[j],origin_buy_day=days[p['buy']],
                        lot_buy_day=days[lot['buy']],lot_available_day=days[lot['available']],quantity=used)
                    if remaining==0:break
                if remaining:raise AssertionError('T+1 inventory accounting failed')
                p['lots']=[l for l in p['lots'] if l['q']>0]
                if fraction==.5:p['reduced'].add(episode)
                if policy is not None:policy.after_sell(p,reason)
                if detail:trades.append(dict(day=day,signal_day=days[signal],symbol=symbols[j],side='sell',quantity=desired,
                    price=price,fee=fee,**parts,buy_day=days[p['buy']],sellable_before=sellable,
                    entry_type=BUY_TYPES[p['kind']],theme=bundle['topics'][p['theme']],parameter_id=p['parameter_id'],
                    reason=reason,pnl_ex_dividend=notional-fee-basis,execution_scope='daily_limit_cross_proxy'))
                if not p['lots']:positions.pop(j,None)
            rows=bundle['candidates'][pi][signal]
            if policy is not None:rows=policy.entry_rows(bundle,pi,signal,selected,rows)
            rows=sorted(rows,key=lambda r:(-r[7],-r[8],-r[9],symbols[r[0]],bundle['topics'][r[1]]))
            ratio=bundle['volume_ratio'][signal]
            for row in rows:
                j,k,kind,pooling,adj_limit,signal_high,membership_day,*_=row
                order=dict(day=day,signal_day=days[signal],symbol=symbols[j],side='buy',buy_day=day,
                    theme=bundle['topics'][k],cash_before=cash,reason='new_rule29_opportunity')
                if j in positions or j in occupied:
                    observe('orders',**order,status='skipped',reject_reason='already_held_or_held_at_open')
                    continue
                if not np.isfinite(ratio) or (ratio<selected.volume_low and not pooling):
                    observe('orders',**order,status='skipped',reject_reason='volume_gate')
                    continue
                # High-volume falling-market sizing lacks a quantified J rule;
                # this initial version does not add a new fixed reduction rate.
                price=round(float(adj_limit/D['factor'][t,j]),2)
                if not np.isfinite(price) or price<=0:
                    observe('orders',**order,status='rejected',reject_reason='missing_price')
                    continue
                sealed=raw['low'][t,j]>=raw['upper'][t,j]-.005 and raw['high'][t,j]<=raw['upper'][t,j]+.005
                order.update(price=price,day_low=float(raw['low'][t,j]),day_high=float(raw['high'][t,j]))
                if not crossed_limit('buy',price,raw['low'][t,j],raw['high'][t,j],.01,sealed=sealed):
                    why='sealed_upper' if sealed else 'limit_outside_bar' if price<raw['low'][t,j] or price>raw['high'][t,j] else 'no_one_tick_cross'
                    observe('orders',**order,status='rejected',reject_reason=why)
                    continue
                theme_value=sum(quantity(p)*float(raw['open'][t,jj] if np.isfinite(raw['open'][t,jj]) else bundle['mark'][signal,jj]) for jj,p in positions.items() if p['theme']==k)
                cap=min(last_equity*.12,max(0.,last_equity*.30-theme_value),bundle['capacity'][t,j],cash)
                if not np.isfinite(cap):
                    observe('orders',**order,status='skipped',reject_reason='capacity_missing')
                    continue
                q=math.floor(max(0.,cap-5.)/(price*1.00131)/100)*100
                minimum=200 if symbols[j].startswith('SH68') else 100
                if q<minimum:
                    observe('orders',**order,status='skipped',reject_reason='capacity_or_cash_below_minimum_lot',capacity=cap)
                    continue
                parts=costs(day,'buy',price,q);fee=sum(parts.values())
                while q>=minimum and q*price+fee>cash:
                    q-=100;parts=costs(day,'buy',price,q);fee=sum(parts.values())
                if q<minimum:
                    observe('orders',**order,status='skipped',reject_reason='cash_below_minimum_lot',capacity=cap)
                    continue
                cash-=q*price+fee;fee_sum+=fee;serial+=1
                buy_cash+=q*price+fee
                observe('orders',**order,status='filled',reject_reason=None,quantity=q,fee=fee,cash_after=cash)
                pid=bundle.get('parameter_ids',{}).get(repr(asdict(selected)))
                if pid is None:raise ValueError('Selected parameters not in frozen grid')
                positions[j]=dict(lots=[dict(q=q,buy=t,available=t+1)],basis=q*price+fee,buy=t,kind=kind,
                    theme=k,pair=pi,reduced=set(),reversal_sessions=selected.reversal_sessions,entry_adj=price*D['factor'][t,j],
                    signal_high=signal_high,parameter_id=pid)
                if policy is not None:policy.initialize_position(bundle,positions[j],j,signal,selected)
                if detail:trades.append(dict(day=day,signal_day=days[signal],symbol=symbols[j],side='buy',quantity=q,price=price,
                    fee=fee,**parts,buy_day=day,entry_type=BUY_TYPES[kind],theme=bundle['topics'][k],parameter_id=pid,
                    membership_day=membership_day,reason='new_rule29_opportunity',pnl_ex_dividend=None,execution_scope='daily_limit_cross_proxy'))
        if cash<-.01:raise AssertionError('Negative cash')
        for e in bundle['corporate']['records'].get(t,[]):
            p=positions.get(e['j'])
            if p:
                origin={k:v for k,v in p.items() if k not in ('lots','basis')};origin['reduced']=set(p['reduced'])
                entitlements[e['id']]=(quantity(p),origin)
        nav=value(t);exposure=sum(quantity(p)*float(bundle['mark'][t,j]) for j,p in positions.items())/nav if nav>0 else 0.
        if not np.isfinite(nav) or nav<=0:raise AssertionError('Invalid account NAV')
        equity.append(dict(day=day,equity=nav,cash=cash,receivables=sum(x['amount'] for x in receivables),
            stock_exposure=exposure,positions=len(positions)))
        inventory_end={symbols[j]:quantity(p) for j,p in positions.items()}
        observe('days',day=day,cash_start=cash_start,dividend_cash_paid=paid_cash,
            buy_cash_debit=buy_cash,sell_cash_credit=sell_cash,cash_end=cash,
            inventory_start=inventory_start,bonus_added=bonus_today,inventory_end=inventory_end,
            receivables=sum(x['amount'] for x in receivables),equity=nav)
        if audit is not None:
            for j,p in positions.items():
                observe('positions',day=day,symbol=symbols[j],buy_day=days[p['buy']],quantity=quantity(p),basis=p['basis'],
                    mark=float(bundle['mark'][t,j]),theme=bundle['topics'][p['theme']],parameter_id=p['parameter_id'],
                    lots=[dict(quantity=l['q'],buy_day=days[l['buy']],available_day=days[l['available']] if l['available']<len(days) else 'after_exam') for l in p['lots']])
        last_equity=nav
    stats=performance([r['equity'] for r in equity],CAPITAL,days[a],days[b-1])
    stats.update(fees=fee_sum,dividends_gross=dividend_sum,unexplained_factor_events=len(set(factor_gaps)),
        corporate_ambiguous_held_symbols=sorted(ca_conflicts),ending_positions=len(positions),sessions=b-a,
        mean_stock_exposure=float(np.mean([r['stock_exposure'] for r in equity])))
    if detail:
        invalid=[r for r in trades if r['side']=='sell' and (r['buy_day']>=r['day'] or r['quantity']>r['sellable_before'])]
        if invalid:raise AssertionError('Any T+0 fill invalidates the entire run')
        stats.update(fills=len(trades),buys=sum(r['side']=='buy' for r in trades),sells=sum(r['side']=='sell' for r in trades),t_plus_zero_fills=len(invalid))
        stats['open_positions']=[dict(symbol=symbols[j],buy_day=days[p['buy']],quantity=quantity(p),basis=p['basis'],
            entry_type=BUY_TYPES[p['kind']],theme=bundle['topics'][p['theme']],parameter_id=p['parameter_id']) for j,p in positions.items()]
    return stats,equity,trades,rejections,sorted(set(factor_gaps))


def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    bundle=prepare(out);grid,digest=parameter_grid()
    byid={r['parameter_id']:Parameters(**{k:v for k,v in r.items() if k!='parameter_id'}) for r in grid}
    bundle['parameter_ids']={repr(asdict(p)):key for key,p in byid.items()}
    save_json(out/'costs.json',dict(commission_rate=.0003,minimum_commission=5.,slippage_rate=.001,
        stamp_tax_sell_before_20230828=.001,stamp_tax_sell_after=.0005,transfer_fee_rate=.00001,
        basis='existing policy29 paper-broker assumption, not actual brokerage rates',
        before_20220701='same transfer-fee assumption extended for training only; native FeeModel does not implement that period',
        cash_dividend='gross cash credited on payment, receivable from ex-date; individual dividend income tax not simulated'))
    save_json(out/'exam-spec.json',dict(version='rule29-KPL-daily-first-v1',status='initial',test=['2024-01-01',END],
        training='preceding three calendar years, complete account NAV',objective='annual_return / maximum_drawdown',
        grid_combinations=32,grid_sha256=digest,arbitrage_clock='inactive: this first version generates trend and divergence-dip entries only',
        execution='signal at daily close, next-session adjusted reference limit; daily low/high crosses by one tick; sealed board excluded',
        scope='daily initial allowed by appendix II; no intraday time or all-day performance claim',
        position='stock12%, original theme30%, previous-five-day amount2%, cash otherwise; no stops or drawdown pause',
        parameter_for_existing_positions='entry plan retained across quarter boundaries',model_calls=0))
    fits=[];training=[]
    for quarter in pd.period_range('2024Q1','2026Q2',freq='Q'):
        test_start=quarter.start_time.strftime('%Y-%m-%d');train_start=(quarter.start_time-pd.DateOffset(years=3)).strftime('%Y-%m-%d')
        train_end=(quarter.start_time-pd.Timedelta(days=1)).strftime('%Y-%m-%d')
        path=out/f'training-{quarter}.csv'
        if path.exists():rows=pd.read_csv(path).to_dict('records')
        else:
            rows=[]
            for r in grid:
                p=byid[r['parameter_id']]
                stats,*_=simulate(bundle,train_start,train_end,lambda day,p=p:p)
                rows.append(dict(fold=str(quarter),parameter_id=r['parameter_id'],train_start=train_start,train_end=train_end,**stats))
            pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig')
        # Equal objective uses the prespecified p00..p31 ordering. Unused
        # intraday-deadline pairs are retained and have identical daily paths.
        def score(r):
            dd=r['maximum_drawdown'];annual=r['annual_return']
            return annual/dd if dd>0 else math.inf if annual>0 else 0. if annual==0 else -math.inf
        best=max(rows,key=lambda r:(score(r),-int(r['parameter_id'][1:])))
        fits.append(dict(fold=str(quarter),train_start=train_start,train_end=train_end,test_start=test_start,
            test_end=quarter.end_time.strftime('%Y-%m-%d'),selected_parameter_id=best['parameter_id'],
            training_return=best['total_return'],training_annual=best['annual_return'],training_drawdown=best['maximum_drawdown'],
            training_return_drawdown=score(best),parameters=asdict(byid[best['parameter_id']])))
        training.extend(rows)
        save_json(out/f'fit-{quarter}.json',fits[-1])
        print(f'fit {quarter}: {best["parameter_id"]}, annual={best["annual_return"]:.6%}, DD={best["maximum_drawdown"]:.6%}',flush=True)
    pd.DataFrame(training).to_csv(out/'training-all.csv',index=False,encoding='utf-8-sig')
    fit_by_quarter={r['fold']:byid[r['selected_parameter_id']] for r in fits}
    def selected(day):return fit_by_quarter[str(pd.Timestamp(day).to_period('Q'))]
    stats,equity,trades,rejections,gaps=simulate(bundle,'2024-01-01',END,selected,detail=True)
    e=pd.DataFrame(equity);tr=pd.DataFrame(trades)
    e.to_csv(out/'equity.csv',index=False,encoding='utf-8-sig');tr.to_parquet(out/'trades.parquet',index=False)
    tr.to_csv(out/'trades.csv',index=False,encoding='utf-8-sig');pd.DataFrame(rejections).to_csv(out/'rejections.csv',index=False,encoding='utf-8-sig')
    save_json(out/'factor-gaps.json',gaps);save_json(out/'fits.json',fits);save_json(out/'summary.json',stats)
    rows=[];prior=CAPITAL
    for fit in fits:
        part=e.loc[e.day.between(fit['test_start'],fit['test_end'])]
        m=performance(part.equity,prior,part.day.iloc[0],part.day.iloc[-1])
        tx=tr.loc[tr.day.between(fit['test_start'],fit['test_end'])] if len(tr) else tr
        rows.append(dict(fold=fit['fold'],parameter_id=fit['selected_parameter_id'],**m,fills=len(tx),
            fees=float(tx.fee.sum()) if len(tx) else 0.,instrument_kind='stock',version='initial_daily'))
        prior=float(part.equity.iloc[-1])
    pd.DataFrame(rows).to_csv(out/'quarter-scores.csv',index=False,encoding='utf-8-sig')
    policy=pd.read_parquet(WORK/'trader/env/policy/by_day.parquet')
    if len(tr):
        tr=tr.merge(policy.add_prefix('signal_'),left_on='signal_day',right_on='signal_day',how='left',validate='many_to_one')
        tr.to_parquet(out/'trades.parquet',index=False)
    save_json(out/'run.json',dict(status='completed_first_daily_exam',new_scheme=True,old_exams_rerun=False,
        model_calls=0,t_plus_zero_fills=stats['t_plus_zero_fills'],grid_sha256=digest,quarters=len(fits),
        instrument_kind='stock',minute_exam=False,summary=stats))
    print(json.dumps(dict(status='completed_first_daily_exam',**stats),ensure_ascii=False),flush=True)
    return stats


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['prepare','run'],nargs='?',default='run')
    args=parser.parse_args()
    prepare() if args.command=='prepare' else run()
