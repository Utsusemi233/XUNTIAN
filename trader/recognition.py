"""Shared, causal recognition vocabulary and completed-bar history for A/B."""
from copy import deepcopy
from datetime import datetime,timedelta
import math

DICTIONARY='''认法词典（优先写标准词+数值+时段；时点均为行情实际可见时点）：翻红=price>previous_close，翻绿=price<previous_close；高/低开=auction_gap_pct>=或<=阈值，竞价额比=auction_amount_ratio；无原生竞价则开盘代理，不能在09:25提前认出。断板=昨日收涨停且现未涨停（日终才确认收盘断板）；炸板=今日曾触涨停且现未涨停；回封=已观察炸板后又涨停。封住N分钟=at_limit_up连续N分钟；持续N分钟使用duration_minutes:N，要求连续已完成原生栏整栏满足，缺栏/仅零散快照为未知。窗口内曾满足=mode:ever配at/until；普通认法为当前满足。量能进度=累计成交额/昨日同一完成时刻累计成交额(amount_progress_ratio)，同频口径；放量>=1.5、缩量<=0.7，另设阈值须明写。突破前高=price>high20/high60/high_ytd（指定哪一个）；回踩不破=low>=指定box_low或支撑且price回升（明确比较）；走弱/企稳/放量回封不写阈值则仅人工参考。昨日MA及支撑压力/缺口/箱体为盘中常数。涨幅均小数；不能把先跌后收复写成同一时刻price同时低于和高于两个价。仅部分不支持的条件逐条留人工，其余继续编译。'''

FIELDS={'ma20','ma60','ma250','high20','low20','high60','low60','high_ytd','low_ytd',
        'box_high','box_low','support','resistance','amount_progress_ratio','auction_price',
        'auction_amount_yuan','auction_amount_ratio','auction_gap_pct','yesterday_limit_up',
        'broken_board','resealed','limit_up_minutes','native_auction_received',
        'observed_5m_drawdown','observed_5m_low','opening_proxy_price','opening_proxy_amount','session_high'}
PRICE_FIELDS={'ma20','ma60','ma250','high20','low20','high60','low60','high_ytd','low_ytd','box_high','box_low','support','resistance','auction_price'}

def observe(previous,item,constants=None):
    """No future bars; preserve history across intraday plan revisions."""
    from . import conditions
    constants=constants or {};facts=conditions.facts(dict(constants,**item));old=(previous or {}).get('facts',{})
    if item['day']>='2026-11-13':
        bounds=item.get('session_price_bounds') or {}
        peaks=[item.get('bar_high'),facts.get('price')]
        if (previous or {}).get('end_at','')[:10]==item['day']:peaks.append(old.get('session_high'))
        if bounds.get('day')==item['day'] and bounds.get('source') and bounds.get('known_at','~')<=item['observed_at']:
            peaks.append(bounds.get('high'))
        facts['session_high']=max((p for p in peaks if conditions.numeric(p)),default=None)
    for field,source in (('upper_limit','upper'),('lower_limit','lower')):
        if facts.get(field) is None and item.get(source) is not None:facts[field]=item[source]
    if facts.get('at_limit_up') is None and facts.get('upper_limit') and facts.get('price'):
        facts['at_limit_up']=facts['price']>=facts['upper_limit']-.005
    if facts.get('at_limit_down') is None and facts.get('lower_limit') and facts.get('price'):
        facts['at_limit_down']=facts['price']<=facts['lower_limit']+.005
    if facts.get('touched_limit_up') is None and facts.get('upper_limit'):
        if old.get('touched_limit_up') is True or facts.get('at_limit_up') is True or item.get('bar_high',float('-inf'))>=facts['upper_limit']-.005:facts['touched_limit_up']=True
    clock=item['end_at'][11:16];curve=constants.get('previous_amount_curve',{})
    reference=curve.get(clock)
    if item.get('amount_is_cumulative') and reference and facts.get('amount_yuan') is not None:
        facts['amount_progress_ratio']=facts['amount_yuan']/reference
    auction_fields=('auction_price','auction_amount_yuan','auction_amount_ratio','auction_gap_pct')
    if old.get('auction_price') is not None:
        facts.update({k:old.get(k) for k in auction_fields})
    elif item.get('kind') in ('auction','auction_result','open') or item.get('point')=='open' or item.get('bar_amount_yuan') is not None:
        price=item.get('price') if item.get('kind') in ('auction','auction_result','price_point') else item.get('open')
        amount=item.get('bar_amount_yuan',item.get('amount_yuan'));prior=constants.get('previous_auction',{})
        comparable=prior.get('clock')==clock and prior.get('interval_minutes')==item.get('interval_minutes')
        facts.update(auction_price=price,auction_amount_yuan=amount,
            auction_amount_ratio=amount/prior['amount_yuan'] if comparable and amount is not None and prior.get('amount_yuan') else None,
            auction_gap_pct=price/facts['previous_close']-1 if price is not None and facts.get('previous_close') else None)
    touched=facts.get('touched_limit_up')
    if touched is not None and facts.get('at_limit_up') is not None:
        facts['broken_board']=bool(touched and not facts['at_limit_up'])
        facts['resealed']=bool(facts['at_limit_up'] and ((previous or {}).get('had_broken') or old.get('broken_board')))
    history=deepcopy((previous or {}).get('history',[]));stamp=item['end_at']
    if history and history[-1]['end_at']>stamp:
        if item.get('qualification_ref'):
            # Delayed, receipt-confirmed execution bars must not roll a newer
            # recognition snapshot backward. Their native execution clock stays
            # intact; only the old observation is ignored here.
            retained=deepcopy(previous)
            if item.get('session_price_bounds'):retained['session_price_bounds']=deepcopy(item['session_price_bounds'])
            return retained
        raise ValueError('Recognition observations moved backward')
    if item.get('kind')=='minute' and item.get('start_at','')[11:16]=='09:30':
        facts.setdefault('opening_proxy_price',item.get('open'))
        facts.setdefault('opening_proxy_amount',item.get('bar_amount_yuan',item.get('amount_yuan')))
    if item.get('kind')=='auction_result' and clock=='09:25':
        facts['native_auction_received']=True
    elif 'native_auction_received' in old:
        facts['native_auction_received']=old['native_auction_received']
    elif item.get('kind')=='minute' and clock>='09:31':
        facts['native_auction_received']=False
    # Only wholly contained, completed bars. A high/low and a distinct
    # closing price in the same bar establish their temporal order as well.
    if item.get('kind')=='minute' and item.get('start_at') and facts.get('price'):
        end=datetime.fromisoformat(stamp)
        floor=(end-timedelta(minutes=5)).isoformat()
        lows=[];highs=[]
        def include(start,low,high):
            if start and floor<=start<stamp and conditions.numeric(low) and conditions.numeric(high):
                lows.append(low)
                highs.append(high)
        include(item['start_at'],item.get('bar_low'),item.get('bar_high'))
        for earlier in reversed(history):
            if earlier['end_at']<=floor:break
            if earlier['end_at']<stamp:
                include(earlier.get('start_at'),earlier.get('bar_low'),earlier.get('bar_high'))
        if lows and max(highs)>0:
            facts['observed_5m_low']=min(lows)
            facts['observed_5m_drawdown']=round(facts['price']/max(highs)-1,12)
    row=dict(end_at=stamp,start_at=item.get('start_at'),facts=facts,
             bar_low=item.get('bar_low'),bar_high=item.get('bar_high'))
    if history and history[-1]['end_at']==stamp:history[-1]=row
    else:history.append(row)
    if facts.get('at_limit_up') and item.get('bar_low') is not None and item.get('upper_limit') is not None and item['bar_low']>=item['upper_limit']-.005:
        contiguous=(previous or {}).get('end_at')==item.get('start_at')
        minutes=(datetime.fromisoformat(stamp)-datetime.fromisoformat(item['start_at'])).total_seconds()/60 if item.get('start_at') else 0
        facts['limit_up_minutes']=((old.get('limit_up_minutes') or 0) if contiguous else 0)+minutes
    else:facts['limit_up_minutes']=0 if item.get('bar_low') is not None else None
    return dict(end_at=stamp,observed_at=item['observed_at'],source=item['source'],facts=facts,
                session_price_bounds=deepcopy(item.get('session_price_bounds',(previous or {}).get('session_price_bounds'))),
                had_broken=bool((previous or {}).get('had_broken') or facts.get('broken_board')),history=history)

def _whole_bar(predicate,row):
    """A sampled close does not prove that a price held for the whole interval."""
    from . import conditions
    p=deepcopy(predicate);facts=dict(row['facts']);field=p['field'];op=p['op']
    if field=='at_limit_up':
        if row.get('bar_low') is None or facts.get('upper_limit') is None:return None
        actual=row['bar_low']>=facts['upper_limit']-.005
        return actual==p.get('value') if op=='eq' and p.get('value') is True else None
    if field in ('price','gap_pct'):
        if row.get('bar_low') is None or row.get('bar_high') is None:return None
        value=row['bar_low'] if op in ('gte','gt') else row['bar_high']
        if op=='eq' and row['bar_low']!=row['bar_high']:return False
        if field=='gap_pct':
            prior=facts.get('previous_close')
            if not prior or not math.isfinite(prior):return None
            value=value/prior-1
        facts[field]=value
    return conditions.compare(p,facts)

def match_member(member,observation,start,stop,visible,clause):
    from . import conditions
    history=(observation or {}).get('history') or ([observation] if observation else [])
    rows=[r for r in history if start<=datetime.fromisoformat(r['end_at'])<=stop]
    duration=clause.get('duration_minutes',0)
    if duration:
        covered=0.;end=stop
        for row in reversed(rows):
            finish=datetime.fromisoformat(row['end_at']);begin=datetime.fromisoformat(row['start_at']) if row.get('start_at') else None
            if begin is None or finish!=end:return None
            values=[_whole_bar(p,row) for p in member['conditions']]
            if False in values:return False
            if None in values:return None
            begin=max(begin,start);covered+=(finish-begin).total_seconds()/60
            if covered>=duration:return True
            end=begin
        return None
    if clause.get('mode')=='ever':
        bounds=(observation or {}).get('session_price_bounds') or {}
        known=datetime.fromisoformat(bounds['known_at']) if bounds.get('known_at') else None
        if (bounds.get('source') and bounds.get('day')==start.date().isoformat() and known is not None and stop<=known<=visible
                and start.strftime('%H:%M')>='09:30'):
            for p in member['conditions']:
                value=p.get('value');low=bounds.get('low');high=bounds.get('high')
                if p['field']!='price' or not all(conditions.numeric(v) for v in (value,low,high)):continue
                impossible={'lt':low>=value,'lte':low>value,'gt':high<=value,'gte':high<value,'eq':not low<=value<=high}.get(p['op'],False)
                if impossible:return False  # Bounds can disprove, never invent a historical hit.
        values=[conditions.matched(member['conditions'],r['facts']) for r in rows]
        return True if True in values else None if not values or None in values or visible<stop else False
    stamp=datetime.fromisoformat(observation['end_at']) if observation else None
    return None if stamp is None or not start<=stamp<=stop else conditions.matched(member['conditions'],observation['facts'])
