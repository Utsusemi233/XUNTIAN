"""Isolated rule-supply mechanics; incomplete observations never become zero."""
from __future__ import annotations
from bisect import bisect_left
from datetime import datetime, timezone, timedelta
import math

TZ=timezone(timedelta(hours=8))
WINDOW=250

def _instant(value):
    try:
        dt=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))
    except (TypeError,ValueError):return None
    return (dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ))

def _number(value):
    try:x=float(value)
    except (ValueError,TypeError):return None
    return x if math.isfinite(x) else None

def daily_supply(row,as_of):
    """Read a labelled observed subtotal, or the original complete-input contract."""
    if not row:return None
    observed=_instant(row.get('available_at')); cutoff=_instant(as_of)
    if observed is None or cutoff is None or observed>cutoff:return None
    if row.get('scope_kind') in ('observed_plan_index','csrc_industry_proxy'):
        return _number(row.get('observed_net_supply'))
    if row.get('numerator_complete') is not True or row.get('denominator_complete') is not True:return None
    amounts=[_number(row.get(k)) for k in ('sell_upper_yuan','buyback_lower_yuan','increase_lower_yuan','free_float_yuan')]
    if any(v is None for v in amounts) or any(v<0 for v in amounts[:3]) or amounts[3]<=0:return None
    return (amounts[0]-amounts[1]-amounts[2])/amounts[3]

def supply_band(calendar,day,rows,as_of):
    """Past 250 consecutive sessions including day; <= tie percentile, fixed bands."""
    i=bisect_left(calendar,day)
    if i>=len(calendar) or calendar[i]!=day:return None,'not_trading_day'
    row=rows.get(day)
    if row and row.get('scope_kind') in ('observed_plan_index','csrc_industry_proxy'):
        if daily_supply(row,as_of) is None:return None,'observed_supply_unavailable'
        band=row.get('supply_band')
        if band not in ('low','middle','high'):return None,'insufficient_250_session_window'
        return band,float(row['percentile'])
    if i+1<WINDOW:return None,'insufficient_250_sessions'
    values=[daily_supply(rows.get(date),as_of) for date in calendar[i+1-WINDOW:i+1]]
    if any(v is None for v in values):return None,'incomplete_supply_or_free_float'
    current=values[-1]
    percentile=100*sum(x<=current for x in values)/WINDOW
    return ('low' if percentile<20 else 'high' if percentile>80 else 'middle'),percentile

def historical_frequency(observations,family,template,scope,band,created_at):
    """Only labels resolved strictly before prediction and in the same fixed cell."""
    cutoff=_instant(created_at)
    if cutoff is None or band is None:return None,0
    usable=[]
    for row in observations:
        resolved=_instant(row.get('resolved_at'))
        if (row.get('family'),row.get('template'),row.get('scope'),row.get('band'))!=(family,template,scope,band):continue
        if resolved is None or resolved>=cutoff or row.get('outcome') not in (0,1):continue
        usable.append(int(row['outcome']))
    if not usable:return None,0
    return min(.98,max(.02,sum(usable)/len(usable))),len(usable)
