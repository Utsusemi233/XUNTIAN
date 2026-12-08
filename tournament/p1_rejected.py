"""Draft and resolve explicit model rejections without changing the shared ledger.

The caller supplies the real issue timestamp and the expected completed model
IDs.  Only confirmed ``rejected_json`` entries linked to an already-visible
same-day stock/event question qualify.  The shared ledger and schedules are not
written by this module.
"""
from bisect import bisect_left
from datetime import datetime, timedelta, timezone
import json,math,re

TZ=timezone(timedelta(hours=8))
TEMPLATE='beats_hs300_3d'
FEE=.002
_SYMBOL=re.compile(r'^(?:SH|SZ|BJ)\d{6}$')


class CallsPending(RuntimeError):
    """At least one expected persona has no completed or partial call yet."""


def _time(value):
    try:dt=value if isinstance(value,datetime) else datetime.fromisoformat(str(value).replace('Z','+00:00'))
    except (TypeError,ValueError):return None
    if dt.tzinfo is None or dt.utcoffset() is None:return None
    return dt.astimezone(TZ)


def _number(value):
    try:x=float(value)
    except (TypeError,ValueError):return None
    return x if math.isfinite(x) and x>0 else None


def _frame(market,day):
    try:
        if hasattr(market,'ready') and not market.ready(day):return None
        return market.frame(day)
    except (KeyError,IndexError):return None


def rejected_questions(db,market,day,issued_at,expected_forecasters,source_mode='forward'):
    """Return one draft per explicitly rejected stock, after all calls finish.

    ``p1_model_calls`` must have day, forecaster_id, finished_at, status, and
    rejected_json columns.  A ``partial`` call's explicitly confirmed rejection
    remains usable. Terminal failed/invalid/late calls contribute no rejections.
    The original question must have been published no later than that model
    response. A missing or still-running forecaster raises CallsPending.
    """
    at=_time(issued_at)
    if at is None:raise ValueError('issued_at must be an offset-aware timestamp')
    i=bisect_left(market.calendar,day)
    if i>=len(market.calendar) or market.calendar[i]!=day:raise ValueError('signal day must be a trading day')
    if i+3>=len(market.calendar):raise ValueError('calendar lacks the three-day horizon')
    deadline=datetime.fromisoformat(market.calendar[i+1]+'T09:15:00+08:00')
    if (at.date().isoformat()<day or at>=deadline or
            (at.date().isoformat()==day and (at.hour,at.minute)<(15,0))):
        raise ValueError('issue time is outside the permitted window')
    expected=set(expected_forecasters)
    if not expected or any(not isinstance(v,str) or not v for v in expected):
        raise ValueError('expected_forecasters must identify the participating models')
    rows=db.execute('select forecaster_id,finished_at,status,rejected_json from p1_model_calls where day=?',(day,)).fetchall()
    ready={};decisions=[]
    for forecaster,finished,status,raw in rows:
        if forecaster not in expected:continue
        ended=_time(finished)
        if status not in ('complete','partial','failed','invalid','late') or ended is None or ended>at:continue
        if ended.date().isoformat()<day:raise ValueError('model response predates the signal day')
        ready[forecaster]=True
        if status not in ('complete','partial'):continue
        try:items=json.loads(raw)
        except (TypeError,ValueError):raise ValueError('invalid rejected_json') from None
        if not isinstance(items,list):raise ValueError('rejected_json must be an array')
        for item in items:
            if not isinstance(item,dict) or not isinstance(item.get('qid'),str) or not _SYMBOL.fullmatch(str(item.get('symbol',''))):
                raise ValueError('rejection must have an original qid and an A-share symbol')
            decisions.append((forecaster,ended,status,item['qid'],item['symbol']))
    missing=expected.difference(ready)
    if missing:raise CallsPending('model calls pending: '+', '.join(sorted(missing)))
    original={};grouped={}
    for forecaster,ended,status,qid,symbol in decisions:
        key=(qid,symbol)
        if key not in original:
            original[key]=db.execute('select day,subject,family,created_at from questions where mode=? and qid=?',
                                     (source_mode,qid)).fetchone()
        q=original[key]
        if q is None:continue
        qday,subject,family,published=q
        published=_time(published)
        if qday!=day or subject!=symbol or family not in ('stock','event') or published is None or published>ended:continue
        group=grouped.setdefault(symbol,{})
        group[(forecaster,qid)]={'forecaster_id':forecaster,'original_qid':qid,
                                 'finished_at':ended.isoformat(),'call_status':status}
    if not grouped:return []
    frame=_frame(market,day)
    if frame is None:raise ValueError('signal-day market data unavailable')
    drafts=[]
    for symbol in sorted(grouped):
        if symbol not in frame.index:continue
        row=frame.loc[symbol]
        if _number(row.get('close')) is None or _number(row.get('volume')) is None:continue
        decisions=sorted(grouped[symbol].values(),key=lambda r:(r['forecaster_id'],r['original_qid']))
        entry,end=market.calendar[i+1],market.calendar[i+3]
        rule={'metric':'rejected_beats_hs300','signal_day':day,'subject':symbol,'horizon':3,
              'entry_day':entry,'resolve_day':end,'benchmark':'SH000300','fee':FEE,
              '_rejected_question':True}
        drafts.append({'family':'rejected','template':TEMPLATE,'subject':symbol,
                       'text':f'{symbol}次一交易日开盘至第3个交易日收盘，扣0.2%后跑赢沪深300吗？',
                       'horizon':3,'rule':rule,
                       'features':{'explicit_rejections':decisions,'model_count':len({x['forecaster_id'] for x in decisions})}})
    return drafts


def resolve_rejected(market,day,rule):
    """Return 0/1, void for known untradeability, or pending for missing data.

    The stock pays the 0.2% round-trip fee; the CSI 300 is a price benchmark.
    A limit-up open is unbuyable. A close at the lower limit has no demonstrable
    close-price sell fill from daily bars and is conservatively void.
    """
    if rule.get('metric')!='rejected_beats_hs300' or rule.get('horizon')!=3:return 'void'
    signal=rule.get('signal_day');subject=rule.get('subject')
    if not isinstance(signal,str) or not _SYMBOL.fullmatch(str(subject or '')):return 'void'
    i=bisect_left(market.calendar,signal)
    if i>=len(market.calendar) or market.calendar[i]!=signal:return 'void'
    if i+3>=len(market.calendar):return 'pending'
    entry,end=market.calendar[i+1],market.calendar[i+3]
    if rule.get('entry_day')!=entry or rule.get('resolve_day')!=end:return 'void'
    if day<end:return 'pending'
    a,b=_frame(market,entry),_frame(market,end)
    if a is None or b is None or subject not in a.index or subject not in b.index:return 'pending'
    opening,exitrow=a.loc[subject],b.loc[subject]
    buy=_number(opening.get('open'));upper=_number(opening.get('upper'))
    sale=_number(exitrow.get('close'));lower=_number(exitrow.get('lower'))
    if any(x is None for x in (buy,upper,sale,lower)):return 'pending'
    for row in (opening,exitrow):
        try:volume=float(row.get('volume'))
        except (ValueError,TypeError):return 'pending'
        if not math.isfinite(volume):return 'pending'
        if volume<=0:return 'void'
    buy_factor=_number(opening.get('factor'));exit_factor=_number(exitrow.get('factor'))
    buy_tol=.0051*buy_factor if buy_factor is not None else max(1e-9,upper*1e-7)
    exit_tol=.0051*exit_factor if exit_factor is not None else max(1e-9,lower*1e-7)
    if buy>=upper-buy_tol or sale<=lower+exit_tol:return 'void'
    first=market.index_bar(entry,'SH000300');last=market.index_bar(end,'SH000300')
    io=_number((first or {}).get('open'));ic=_number((last or {}).get('close'))
    if io is None or ic is None:return 'pending'
    try:fee=float(rule.get('fee',FEE))
    except (ValueError,TypeError):return 'void'
    if not math.isfinite(fee) or fee<0:return 'void'
    return int(sale/buy-1-fee>ic/io-1)
