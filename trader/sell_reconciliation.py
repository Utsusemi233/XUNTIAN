"""Closing comparison for the two 11/12 paper exits. Writes only review evidence."""
from contextlib import closing
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from . import intraday
from .ledger import Ledger,SCHEMA
from .rule29.observation import atomic_json

DAY='2026-11-12'
BOOK='trader-xuntian-v1'


def exposure(state,report):
    plan=state.get('screenplay_plan') or {}
    target=plan.get('position_policy',{}).get('total')
    if target is None or plan.get('day')!=report['day']:return None
    marks=report.get('closing_marks',{})
    lots=state['lots'];nav=report.get('ending_equity')
    if lots and (not nav or any(l['symbol'] not in marks for l in lots)):return dict(status='缺收盘估值')
    actual=sum(l['quantity']*marks[l['symbol']]['price'] for l in lots)/nav if lots else 0.
    gap=round((target-actual)*100,6)
    if abs(gap)<=30:return None
    reasons=[]
    for row in report.get('order_review',[]):
        if row.get('side')=='sell' and row.get('quantity'):
            o=next((o for o in state['orders'] if o['id']==row['order_id']),{})
            reasons.append(f"{row['symbol']} 卖 {row['quantity']:g} 股（{o.get('reason','缺卖出理由')}）")
        elif row.get('side')=='buy' and not row.get('quantity'):
            o=next((o for o in state['orders'] if o['id']==row['order_id']),{})
            reason=o.get('prior_wait_reason') or o.get('reason_pending') or o.get('reason') or row['status']
            trigger=o.get('price_trigger') or {}
            why=(f"已按{trigger['price']:g}触发，锁价{trigger['limit']:g}，" if trigger else '')
            trail={item['reason'] for item in row.get('wait_history',[])}
            labels=[name for code,name in (('one_tick_not_crossed','未穿限价'),('sealed_upper_limit','涨停封死'),
                ('insufficient_observed_execution_quantity','可成交量不足')) if code in trail]
            detail='、'.join(labels) or reason
            reasons.append(f"{row['symbol']} {why}{detail}，状态 {row['status']}")
        elif row.get('side')=='sell':
            o=next((o for o in state['orders'] if o['id']==row['order_id']),{})
            reasons.append(f"{row['symbol']} 卖单未成交：{o.get('prior_wait_reason') or o.get('reason_pending') or row['status']}")
        elif row.get('side')=='buy':
            reasons.append(f"{row['symbol']} 实买 {row['quantity']:g} 股（{row.get('buy_reason') or '缺买入依据'}）")
    if not reasons:reasons.append('市场分支匹配：'+('、'.join(report.get('matched',[])) or '无')+'；当日未记录调仓成交')
    return dict(stance=plan.get('stance'),target=target,actual=actual,gap_points=gap,reasons=reasons,
                line=f"立场目标 {target:.0%}，收盘实际 {actual:.2%}，相差 {abs(gap):.2f} 个百分点。"+'；'.join(reasons))


def close_packet(journal,at):
    """A separate read-only-to-the-trader capture; no market-clock backdating."""
    from .data.sources.live_market.adapter import fetch
    root=Path(journal)/'sell-review-quotes'
    names={'SH600609','SH603893','SZ399006'}
    def rows():
        result={}
        for path in sorted((root/DAY/'live_market').glob('*/manifest.json')):
            for entry in json.loads(path.read_text('utf8'))['entries']:
                if not entry.get('data_file') or entry['provider']!='sina':continue
                for q in json.loads((path.parent/entry['data_file']).read_text('utf8')):
                    if not DAY+'T15:00'<=q['supplier_time']<=q['received_at'] or q['supplier_time'][:10]!=DAY:continue
                    if q['last_price']>0 and q['low']>0 and q['high']>=q['last_price']>=q['low']:
                        result[q['symbol'].upper()]=dict(close=q['last_price'],low=q['low'],high=q['high'],
                            supplier_time=q['supplier_time'],received_at=q['received_at'],source=str(path))
        return result
    result=rows()
    if names-result.keys() and at.date().isoformat()==DAY and at.strftime('%H:%M')>='15:00':
        fetch(sorted(names-result.keys()),kinds=['quotes'],provider='sina',archive_root=root)
        result=rows()
    return result


def buy_evidence(path,day):
    changes={};last={}
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        for at,orders in db.execute("SELECT at,json_extract(state,'$.orders') FROM history WHERE id=? AND at BETWEEN ? AND ? ORDER BY at,seq",
                                     (BOOK,day+'T09:25',day+'T10:31')):
            for o in json.loads(orders):
                if o.get('execute_day')!=day or o.get('action')!='buy':continue
                reason=o.get('reason_pending');key=o['id']
                if reason!=last.get(key):
                    changes.setdefault(key,[]).append(dict(at=at,reason=reason))
                    last[key]=reason
    return changes


def compare(ledger,state,trades,quotes,at):
    from .data.sources.live_market.native_minutes import polls
    from .sell_by_entry import levels
    stocks={t['symbol'] for t in trades};baseline=deepcopy(state['screenplay_start'])
    rows={};bounds={};intents={};seen={};replayed={}
    for t in trades:
        sym=t['symbol'];ids={l['order_id'] for l in t['sold_lots']}
        lots=[l for l in baseline['lots'] if l['origin']['id'] in ids]
        original=next(l['origin'] for l in lots if l['origin'].get('screenplay_context'))
        band=levels(original['reason'])
        premise=original['screenplay_context']['invalidations']
        if not band['support'] or not band['resistance']:raise ValueError('原回执缺支撑压力：'+sym)
        bounds[sym]=band
        rows[sym]=dict(order_id=t['order_id'],symbol=sym,quantity=t['quantity'],entry_type=original['entry_type'],
            levels=band,premise_invalidations=premise,entry_order_ids=sorted(ids),
            cost_basis=round(t['notional']-t['fee']-t['pnl'],2),
            original=dict(price=t['price'],at=t['recorded_at'],quantity=t['quantity'],fee=t['fee'],
                          pnl=round(t['pnl'],2),source=t['source']),close_quote=quotes.get(sym))
    monitors={c['symbol'] for r in rows.values() for c in r['premise_invalidations']}
    observations={}
    from .recognition import observe
    from .screenplay_conditions import match
    with closing(sqlite3.connect(':memory:')) as sandbox:
        sandbox.executescript(SCHEMA)
        for visible,batch,_ in polls(DAY,at,stocks|monitors):
            for event in batch:
                sym=event['symbol']
                if sym not in stocks|monitors or event.get('match_exclusion')!='completed_bar_observation_only':continue
                observations[sym]=observe(observations.get(sym),event)
                if sym in stocks:
                    seen[sym]=max(seen.get(sym,0),event['bar_high'])
                    b=event.get('session_price_bounds') or {}
                    if b.get('known_at','~')<=visible.isoformat():seen[sym]=max(seen[sym],b.get('high') or 0)
            for sym,r in rows.items():
                for event in batch:
                    if event['symbol']!=sym or not event.get('can_match') or sym in replayed:continue
                    if sym in intents:
                        o=intents[sym]
                        if intraday.event_status(event,visible) is not None:continue
                        price,reason=intraday.match_price(o,event)
                        if reason or event.get('volume_shares',0)<r['quantity']:continue
                        fill=ledger._fill(sandbox,baseline,o,'sell',r['quantity'],price,DAY,visible,event)
                        if fill:replayed[sym]=dict(price=price,quantity=fill['quantity'],fee=fill['fee'],at=visible.isoformat(),
                                                  pnl=round(fill['pnl'],2),source=event['source'],signal=o['reason'])
                if sym in intents:continue
                q=observations.get(sym)
                if not q or q['observed_at']!=visible.isoformat():continue
                price=q['facts'].get('price');band=bounds[sym]
                reason=None
                if price<band['support']:reason='跌破原支撑'
                elif seen[sym]>=band['resistance'] and price<band['resistance']:reason='已触原压力后回落'
                elif match(r['premise_invalidations'],observations,DAY,visible,any_clause=True) is True:reason='原剧本失效'
                elif q['facts'].get('mainline_state')=='退潮':reason='主线退潮'
                if reason:
                    template=next(o for o in state['orders'] if o['id']==r['order_id'])
                    intents[sym]=dict(deepcopy(template),id='review:'+r['order_id'],reason=reason,status='pending',
                        decided_at=visible.isoformat(),triggered_at=visible.isoformat())
                    r['signal']=dict(at=visible.isoformat(),reason=reason,price=price,source=q['source'])
    for sym,r in rows.items():
        close=quotes.get(sym)
        if sym in replayed:r['corrected']=dict(action='卖出',**replayed[sym])
        elif close:
            r['corrected']=dict(action='持有至收盘' if sym not in intents else '有卖出信号未成交，持仓按收盘估值',
                price=close['close'],quantity=r['quantity'],fee=0,pnl=round(r['quantity']*close['close']-r['cost_basis'],2),
                source=close['source'])
        else:r['corrected']=dict(action='缺收盘价',pnl=None)
        r['difference']=round(r['corrected']['pnl']-r['original']['pnl'],2) if r['corrected']['pnl'] is not None else None
    return list(rows.values())


def review_today(ledger_path,journal,at):
    path=Path(journal)/(DAY+'-sell-review.json')
    if path.is_file():
        saved=json.loads(path.read_text('utf8'))
        if saved.get('status')=='complete':return saved
    if at.date().isoformat()<DAY or at.date().isoformat()==DAY and at.strftime('%H:%M')<'15:00':return None
    quotes=close_packet(journal,at)
    ledger_path=Path(ledger_path).resolve()
    with closing(sqlite3.connect(ledger_path.as_uri()+'?mode=ro',uri=True)) as db:
        record=db.execute('SELECT state FROM history WHERE id=? AND at BETWEEN ? AND ? ORDER BY at DESC,seq DESC LIMIT 1',
            (BOOK,DAY+'T09:15',min(at.isoformat(),DAY+'T20:59:59+08:00'))).fetchone()
        state=json.loads(record[0])
        trades=[t for (raw,) in db.execute('SELECT body FROM trades WHERE book=? AND day=?',(BOOK,DAY))
                if (t:=json.loads(raw))['side']=='sell' and t['symbol'] in ('SH600609','SH603893')]
        calendar=json.loads(db.execute("SELECT value FROM config WHERE key='calendar'").fetchone()[0])
    if len(trades)!=2:raise ValueError('两笔原卖出回执尚未齐备')
    with TemporaryDirectory() as tmp:
        folder=Path(tmp);lock=folder/'lock';lock.mkdir()
        replay=Ledger(folder/'books.sqlite',calendar,mode='rehearsal',account_directory=lock)
        rows=compare(replay,state,trades,quotes,at)
    index=quotes.get('SZ399006')
    index_clear=bool(index and all(c['symbol']=='SZ399006' and all(p['field']=='price' and p['op']=='lt' and index['low']>=p['value']
        for p in c['conditions']) for r in rows for c in r['premise_invalidations']))
    complete=index_clear and all(r['difference'] is not None and (r.get('signal') or
        r['close_quote']['high']<r['levels']['resistance'] and r['close_quote']['low']>=r['levels']['support']) for r in rows)
    evidence=buy_evidence(ledger_path,DAY)
    buys=[dict(order_id=o['id'],symbol=o['symbol'],trigger=o.get('price_trigger'),status=o['status'],
               wait_history=evidence.get(o['id'],[])) for o in state['orders'] if o.get('execute_day')==DAY and o['action']=='buy']
    report=dict(day=DAY,status='complete' if complete else 'partial',compared_at=at.isoformat(),
        basis='以原买单的未复权支撑、压力和事前失效条件复核。完成栏确认跌破支撑或触压后回落，后续可成交栏才卖。主线退潮只认当时有来源的信号，盘后题材标签不回填。持有按收盘市值，无假设卖出费用。',
        index_close_evidence=index,index_above_original_invalidation=index_clear,sales=rows,buys=buys,
        difference=round(sum(r['difference'] for r in rows),2) if complete else None)
    report['exposure_gap']=exposure(state,dict(day=DAY,matched=[r['branch'] for r in state['screenplay_log']],
        ending_equity=state.get('known_equity'),closing_marks={s:dict(price=q['close']) for s,q in quotes.items()},
        order_review=[dict(order_id=t['order_id'],symbol=t['symbol'],side='sell',quantity=t['quantity']) for t in trades]+
            [dict(b,side='buy',quantity=0) for b in buys]))
    atomic_json(path,report)
    return report


def daily_comparison(ledger,report,journal,at):
    """Pair the same overnight paper inventory; retain the live new-rule executions."""
    from .sell_by_entry import trend,levels
    from .data.sources.live_market.native_minutes import polls
    day=report['day'];journal=Path(journal)
    if at.isoformat()<day+'T15:00':return None
    with closing(sqlite3.connect(Path(ledger.path).resolve().as_uri()+'?mode=ro',uri=True)) as source:
        raw=source.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()
        state=json.loads(raw[0]) if raw else {}
        if (state.get('screenplay_plan') or {}).get('day')!=day:
            raw=source.execute("SELECT state FROM history WHERE id=? AND at>=? AND at<=? AND json_extract(state,'$.screenplay_plan.day')=? ORDER BY at DESC,seq DESC LIMIT 1",
                (BOOK,day+'T09:15',at.isoformat(),day)).fetchone()
            if not raw:return None
            state=json.loads(raw[0])
    opening=deepcopy(state.get('screenplay_start') or {})
    pairs={}
    for lot in opening.get('lots',[]):
        origin=lot['origin']
        if lot['buy_day']>=day or not trend(origin.get('entry_type')):continue
        key=origin['id']
        row=pairs.setdefault(key,dict(order_id=key,symbol=lot['symbol'],sleeve=lot['sleeve'],
            support=(origin.get('exit_levels') or levels((origin.get('reason') or '')+' '+(origin.get('exit_plan') or ''))).get('support'),
            quantity=0,cost=0.,old_signal=None,old_fill=None))
        row['quantity']+=lot['quantity'];row['cost']+=lot['cost']
    actual={r['order_id']:r for r in report.get('positions_by_order',[])}
    symbols={r['symbol'] for r in pairs.values()}
    constants=(state.get('screenplay_plan') or {}).get('constant_fields',{})
    seen={s:set() for s in symbols};closes={};pending={}
    with closing(sqlite3.connect(':memory:')) as isolated:
        isolated.executescript(SCHEMA)
        for visible,events,_ in polls(day,at,symbols) if symbols else ():
            for event in events:
                s=event['symbol']
                if s not in symbols:continue
                observation=event.get('match_exclusion')=='completed_bar_observation_only'
                if not observation and (not event.get('can_match') or intraday.event_status(event,visible)):continue
                clock=event['end_at'][11:16];capacity=event.get('volume_shares') or 0
                if observation and clock=='15:00':closes[s]=event['close']
                if observation and event.get('upper_limit'):seen[s].add(clock)
                for key,r in pairs.items():
                    if r['symbol']!=s or r['old_fill']:continue
                    support=r['support']
                    if isinstance(support,str):support=constants.get(s,{}).get(support)
                    if observation and key not in pending:
                        below=event.get('upper_limit') and event['close']<event['upper_limit']-event.get('tick',.01)/2
                        if not ('09:31'<=visible.strftime('%H:%M')<='10:30' and below or support and event['close']<support):continue
                        why='10:30以前未封板' if below and visible.strftime('%H:%M')<='10:30' else '跌破原支撑'
                        r['old_signal']=dict(at=visible.isoformat(),reason=why,source=event['source'])
                        pending[key]=dict(id='旧卖法:'+key,decision_id='逐单对账',rules_version='11/12原卖法',
                            references=[],symbol=s,sleeve=r['sleeve'],action='sell',reason=why,origin_order_id=key,
                            decided_at=visible.isoformat(),execution=dict(type='market',start='09:31',end='15:00'))
                    elif not observation and key in pending and capacity>=r['quantity']:
                        price,why=intraday.match_price(pending[key],event)
                        if why:continue
                        fill=ledger._fill(isolated,opening,pending[key],'sell',r['quantity'],price,day,visible,event)
                        if fill:
                            r['old_fill']={k:fill[k] for k in ('price','quantity','notional','fee','source','recorded_at')}
                            capacity-=fill['quantity']
    for key,r in pairs.items():
        position=actual.get(key,{})
        close=position.get('closing_price') or closes.get(r['symbol'])
        qty=r['quantity'];fill=r['old_fill'];remaining=position.get('remaining_quantity')
        r['close']=close;r['new_position']=position
        paired_qty=remaining is not None and abs(qty-remaining-position['sold_quantity'])<1e-7
        # A missing minute cannot establish an untriggered hold. Keep it out of the sample.
        full_session=len(seen[r['symbol']])>=240
        old_net=fill['notional']-fill['fee'] if fill else qty*close if close and full_session else None
        new_net=position['sale_proceeds']+remaining*(close or 0) if paired_qty and (close or not remaining) else None
        r['original_pnl']=round(old_net-r['cost'],2) if old_net is not None else None
        r['corrected_pnl']=round(new_net-r['cost'],2) if new_net is not None else None
        r['difference']=round(new_net-old_net,2) if old_net is not None and new_net is not None else None
        r['sample']=r['difference'] is not None and bool(fill or position.get('sold_quantity'))
    keys=set()
    for p in sorted(journal.glob('*-sell-review.json')):
        if not DAY<=p.name[:10]<day:continue
        old=json.loads(p.read_text('utf8'))
        keys.update(r['order_id'] for r in old['sales'] if r.get('sample',p.name[:10]==DAY and old['status']=='complete'))
    keys.update(k for k,r in pairs.items() if r['sample'])
    ready=all(r['difference'] is not None for r in pairs.values())
    packet=dict(day=day,status='complete' if ready else 'partial',sales=list(pairs.values()),
        difference=round(sum(r['difference'] for r in pairs.values()),2) if ready else None,
        samples=len(keys),review_after=20,review_due=len(keys)>=20,
        basis='相同隔夜主升或低吸仓逐买单比较。旧法沿11/12口径，09:31–10:30未封或盘中破原支撑后，以后续可成交栏卖；新法取正式成交及余仓收盘净值。每日差额为新减旧，同一订单只计一次。')
    atomic_json(journal/(day+'-sell-review.json'),packet)
    return packet
