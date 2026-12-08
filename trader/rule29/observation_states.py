"""Four unselected state scenarios from the existing daily tag interpretation.

This reconstructs close observations, without entries, portfolios or returns.
"""
import numpy as np

try:
    from .engine import Parameters,mainline_step
    from .kpl_exam import tag_pool_metrics,recognized_members,tag_state_facts
    from .tag_sources import SOURCE_KIND
except ImportError:
    from engine import Parameters,mainline_step
    from kpl_exam import tag_pool_metrics,recognized_members,tag_state_facts
    from tag_sources import SOURCE_KIND

PAIRS=[(a,b) for a in (2,3) for b in (.2,.3)]


def reconstruct(market,packets,days,frame,curves,boards,*,on_day=None,signal_window=2,expiry=5,strongest_only=True):
    symbols=list(dict.fromkeys([*market.symbols,*frame.index]));index={s:i for i,s in enumerate(symbols)}
    code_index={s[2:]:i for s,i in index.items()};n=len(symbols)
    parameters=[Parameters(startup_confirmation=a,retreat_share_drop=b,grid_source='#29 appendix 2026-11-06 22:25; scenario only') for a,b in PAIRS]
    members={};latest={};last_seen={};histories=[{} for _ in PAIRS];previous_metrics={};previous_leaders={}
    old_amount=old_up=None;previous_day=None;latest_facts={};latest_results={};latest_metrics={}
    names={str(b['code']):b['name'] for b in boards};strength={}
    for code,c in curves.items():
        if code not in names:continue
        # Only actual same-series adjacent points are compared, never ranking values.
        strength[names[code]]={p['day']:p['value'] for p in c['last5']}
    native_rank={b['name']:float(b['strength']) for b in boards if b.get('strength') is not None}
    for session,day in enumerate(days):
        if day not in packets:
            members={};latest={};last_seen={};histories=[{} for _ in PAIRS];previous_metrics={};previous_leaders={}
            old_amount=old_up=None;previous_day=None
            continue
        for code,item in packets[day]['rows'].items():
            if not item['tags']:continue
            latest[code]=dict(item);last_seen[code]=session
        for code in list(latest):
            if expiry is not None and session-last_seen[code]>expiry:
                del latest[code];del last_seen[code]
        if day==days[-1] or day not in market._dates:
            f=frame if day==days[-1] else market.frame(day)
            f=f.reindex(symbols)
            close=f['close'].to_numpy();prev=f['prev_close'].to_numpy();amount=f['amount'].to_numpy()
            upper=f['upper'].to_numpy();factor=f['factor'].to_numpy()
        else:
            t=market._dates[day]
            def values(key):
                a=market.data[key][t]
                return np.pad(a,(0,n-len(a)),constant_values=np.nan)
            close=values('close');prev=np.pad(market._prev[t],(0,n-len(market.symbols)),constant_values=np.nan)
            amount=values('amount');upper=values('upper');factor=values('factor')
        with np.errstate(divide='ignore',invalid='ignore'):returns=close/prev-1
        valid=np.isfinite(close)&(close>0)&np.isfinite(prev)&(prev>0)&np.isfinite(amount)&(amount>0)
        up=valid&(np.abs(close-upper)<=np.abs(factor)*.0051)
        total_amount=np.where(valid,amount,0).sum();total_up=up.sum()
        market_return=float(returns[valid].mean()) if valid.any() else 0.
        # Signal pools use only today's listing or the preceding two sessions.
        # The separate >5-session expiry also invalidates retained holding labels.
        members={}
        for code,item in latest.items():
            j=code_index.get(code)
            if j is None or (signal_window is not None and session-last_seen[code]>signal_window):continue
            for tag in item['tags']:members.setdefault(tag,set()).add(j)
        shares={tag:float(np.where(valid[list(group)],amount[list(group)],0).sum()/total_amount)
            if total_amount>0 else 0. for tag,group in members.items()}
        def rank_key(tag):
            value=native_rank.get(tag) if day==days[-1] else None
            return (value is None,-value if value is not None else -shares.get(tag,0.),tag)
        selected_members={}
        for code,item in latest.items():
            age=session-last_seen[code];item['listing_age_sessions']=age
            item['signal_label_usable']=signal_window is None or age<=signal_window
            item['label_expires_after_sessions']=expiry
            item['selected_tag']=min(item['tags'],key=rank_key) if item['signal_label_usable'] else None
            if item['selected_tag'] is not None and code in code_index:
                selected_members.setdefault(item['selected_tag'],set()).add(code_index[code])
        if strongest_only:members=selected_members
        metrics={};leaders={};facts={};results={}
        for tag,group in members.items():
            js=np.array(sorted(j for j in group if valid[j]),dtype=int)
            if not len(js):
                for history in histories:history.pop(tag,None)
                continue
            m=tag_pool_metrics(returns[js],amount[js],up[js],total_amount,total_up,market_return)
            old=previous_metrics.get(tag);leader=previous_leaders.get(tag)
            lead_ok=leader is not None and leader in group and valid[leader]
            points=strength.get(tag,{})
            strength_rising=bool(points[day]>points[previous_day]) if day in points and previous_day in points else None
            inputs=tag_state_facts(day,previous_day,'observed-tag:'+tag,m,old,
                leader_return=float(returns[leader]) if lead_ok else None,
                leader_amount=float(amount[leader]) if lead_ok else None,
                old_leader_amount=float(old_amount[leader]) if lead_ok else None,
                leader_was_up=bool(old_up[leader]) if lead_ok else None,
                leader_is_up=bool(up[leader]) if lead_ok else None,
                source_kind=SOURCE_KIND,strength_rising=strength_rising,pool_return=float(returns[js].mean()))
            best,recognized=recognized_members(js,returns,amount,symbols,{})
            leaders[tag]=best;metrics[tag]=m
            facts[tag]=dict(inputs,member_symbols=[symbols[j] for j in js],
                recognized_symbols=[symbols[j] for j in recognized],observed_subset_metrics=m,
                previous_leader_symbol=symbols[leader] if lead_ok else None,
                member_providers=sorted({latest[symbols[j][2:]]['provider'] for j in js}),
                native_strength_vote_basis='exact label/name match, adjacent native curve points; ranking snapshot kept separate')
            results[tag]=[]
            for p,history in zip(parameters,histories):
                result=mainline_step(inputs,history.get(tag),p);history[tag]=result
                results[tag].append(dict(startup_confirmation=p.startup_confirmation,retreat_share_drop=p.retreat_share_drop,**result))
        if on_day:on_day(session,day,latest,facts,results,metrics,leaders,returns,up,valid)
        previous_metrics=metrics;previous_leaders=leaders;old_amount=amount;old_up=up;previous_day=day
        latest_facts=facts;latest_results=results;latest_metrics=metrics
    return latest,latest_facts,latest_results,latest_metrics
