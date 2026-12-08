"""Daily Pro decision and the two-day, explicitly retrospective paper rehearsal."""
import argparse
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

# pandas probes the machine architecture on import. Windows' local version
# API stays available when the WMI inventory service is stalled during a poll.
if sys.platform=='win32':
    import platform
    platform._wmi=None

WORK=Path(__file__).resolve().parent.parent
if str(WORK) not in sys.path:sys.path.insert(0,str(WORK))
from trader import inputs,decisions,rules,policy29
from trader.ledger import open_or_connect,execution_permissions,PORTFOLIOS,INDUSTRY_BOOK
from trader.rule_trader import propose_actions,benchmark_actions
from tournament import DB,TZ,_calendar
from forward_ops import closing_window
import pandas as pd

HERE=Path(__file__).resolve().parent
MODEL_BOOK='trader-xuntian-v1'
RULE_BOOK='trader-rule-v1'
FIRST_SIGNAL='2026-11-06'  # #25-B: tonight's plan executes at the 11/9 opening.
FIRST_OPEN='2026-11-09'


def released(day,*,opening=False):
    """Owner's trader start is separate from the tournament P1 release gate."""
    return day >= (FIRST_OPEN if opening else FIRST_SIGNAL)


def decision_window(day,revision=None):
    if revision=='v4':
        return datetime.fromisoformat('2026-11-08T21:05:00+08:00'),datetime.fromisoformat('2026-11-09T09:00:00+08:00')
    if revision=='v3':
        return datetime.fromisoformat('2026-11-08T00:00:00+08:00'),datetime.fromisoformat('2026-11-09T09:00:00+08:00')
    if revision=='v2':
        # v31 took effect on Saturday. Sunday 21:05 remains the scheduled deadline.
        return datetime.fromisoformat('2026-11-07T14:20:00+08:00'),datetime.fromisoformat('2026-11-09T09:00:00+08:00')
    _,end=closing_window(day)
    if day>='2026-11-13':
        following=next((d for d in _calendar() if d>day),None)
        if following:end=datetime.fromisoformat(following+'T09:00:00+08:00')
    if day=='2026-11-10':return closing_window(day)
    return datetime.fromisoformat(day+'T21:00:00+08:00'),end


def dump(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')


def quotes_for(day,cutoff,*,historical_input=False):
    """Keep raw execution prices and their actual observation times."""
    quotes={};packet=None
    try:packet=inputs.observed_packet(day,cutoff)
    except ValueError:pass
    if packet:
        for symbol,row in packet['quotes'].items():
            quotes[symbol]={**row,'day':day,'observed_at':packet['observed_at'],
                'source':'closing_capture','price_basis':'unadjusted','factor':1.}
    location=WORK/'tournament/midline19'
    path=location/'etf_daily.parquet'
    if not path.exists():path=location/'bars.parquet'
    if path.exists():
        frame=pd.read_parquet(path);frame=frame.loc[frame.day.eq(day)]
        for _,row in frame.iterrows():
            at=inputs._instant(row.get('observed_at'))
            if at is None or at>datetime.now(TZ) or (at>cutoff and not historical_input):continue
            clean={k:(v.item() if hasattr(v,'item') else v) for k,v in row.items()
                if not k.endswith('_adj') and k!='adjusted_observed_at' and not pd.isna(v)}
            quotes[row['symbol']]={**clean,'source':str(path),'price_basis':'unadjusted','factor':1.}
    receipt=HERE/'journal'/f'{day}-evening-inputs.json'
    if receipt.exists() and day>='2026-11-12':
        market=json.loads(receipt.read_text('utf8')).get('steps',{}).get('market',{}).get('result',{})
        for symbol,proof in market.get('quote_sources',{}).items():
            if symbol in quotes or not proof.get('held_fallback') or len(set(proof['pair']))!=2:continue
            rows=proof['readings'];raw=rows[proof['pair'][0]]
            observed=max(inputs._instant(rows[p]['observed_at']) for p in proof['pair'])
            if observed>cutoff or observed>datetime.now(TZ) or raw['day']!=day:continue
            quotes[symbol]=dict(raw,observed_at=observed.isoformat(),source=str(receipt),providers=proof['pair'],
                                price_basis='unadjusted',factor=1.)
    path=HERE/'playbook'/f'quotes-indicators-{day}.csv'
    if path.exists():
        for row in pd.read_csv(path).to_dict('records'):
            at=inputs._instant(row.get('calculated_at'))
            if row['symbol'] not in quotes or at is None or at>cutoff:continue
            quotes[row['symbol']].update({k:row[k] for k in ('ma10','ma60') if pd.notna(row.get(k))})
    return quotes,packet


def cash_and_actions(cutoff):
    from p2_cash17 import CASH_PATH
    cash=pd.read_csv(CASH_PATH).to_dict('records') if CASH_PATH.exists() else []
    # New live producer files can extend the existing #17 cash series without rewriting it.
    path=HERE/'data/cash-511880.csv'
    if path.exists():cash=pd.read_csv(path).to_dict('records')
    cash=[{k:v for k,v in row.items() if v is not None and not pd.isna(v)} for row in cash]
    cash=[r for r in cash if 'cash_return' in r and 'cash_return_available_by_date' in r]
    source=WORK/'tournament/midline19';actions=[]
    for filename,kind in [('etf_dividends.csv','cash_dividend'),('etf_splits.json','split')]:
        path=source/filename
        if not path.exists():continue
        rows=pd.read_csv(path).to_dict('records') if path.suffix=='.csv' else json.loads(path.read_text('utf-8-sig'))
        for r in rows:
            known=r.get('known_at')
            if not known:
                meta=source/'sources'/f"{r['symbol']}-dividends.json"
                if meta.exists():known=json.loads(meta.read_text('utf-8-sig')).get('observed_at')
            if not known or inputs._instant(known)>cutoff:continue
            event=dict(symbol=r['symbol'],type=kind,known_at=known)
            if kind=='cash_dividend':
                event.update(record_date=r['record_date'],ex_date=r['ex_date'],payment_date=r['payment_date'],
                    cash_per_share=r['cash_dividend_cny_per_share'],event_id=f"{r['symbol']}:cash:{r['ex_date']}")
            else:event.update(effective_date=r['effective_date'],ratio=r['new_shares_per_old_share'],
                event_id=f"{r['symbol']}:split:{r['effective_date']}")
            actions.append(event)
    return cash,actions


def accounting_status(day,cutoff,account,cash,symbols):
    """Uncredited income and absent corporate-action coverage are not zero returns."""
    rates={r['date']:r for r in cash}
    def known(r):
        return inputs._instant(r.get('known_at',r['cash_return_available_by_date']+'T23:59:59.999999+08:00'))<=cutoff
    available=[r['date'] for r in cash if known(r)]
    missing=[];pending=[]
    for nav_day in account.get('cash_basis',{}):
        if nav_day in account.get('cash_posted',[]) or nav_day>day:continue
        r=rates.get(nav_day)
        if r is None:missing.append(nav_day)
        elif not known(r) or r['cash_return_available_by_date']>=day:pending.append(nav_day)
    source=WORK/'tournament/midline19/sources';checked={};unknown=[]
    for symbol in sorted(symbols):
        path=source/f'{symbol}-dividends.json'
        at=inputs._instant(json.loads(path.read_text('utf-8-sig')).get('observed_at')) if path.exists() else None
        if at is None or at>cutoff:unknown.append(symbol)
        else:checked[symbol]=at.date().isoformat()
    if policy29.active(account):
        return dict(idle_cash_return=0.,corporate_actions_source_days=checked,corporate_actions_unknown_symbols=unknown,
            interpretation='空闲现金不计货币ETF替代收益；分红覆盖仅截至所列来源日期。')
    return dict(cash_last_known_nav_date=max(available) if available else None,
        cash_nav_missing=sorted(missing),cash_nav_pending_publication_or_posting=sorted(pending),
        corporate_actions_source_days=checked,corporate_actions_unknown_symbols=unknown,
        interpretation='净值只含已入账收入；缺失或未公布收益未计入，不代表实际收益为零。分红覆盖仅截至所列来源日期。')


def ledger_for(path,rehearsal):
    extra={'account_directory':path.parent/'account-lock'} if rehearsal else {}
    return open_or_connect(path,_calendar(),mode='rehearsal' if rehearsal else 'paper',**extra)


def initialize(ledger,at):
    with closing(sqlite3.connect(ledger.path)) as db:existing={r[0] for r in db.execute('SELECT id FROM books')}
    for book in PORTFOLIOS:
        if book not in existing:ledger.init(book,at.isoformat())


def journal_execution(result,day,journal):
    state=result.get('portfolios',{}).get(MODEL_BOOK)
    if not state:return
    by_signal={}
    for order in state.get('orders',[]):
        if order.get('execute_day')!=day:continue
        signal=order['decision_id'].removeprefix('daily:')
        if ':' in signal:
            signal,revision=signal.split(':',1)
            signal=revision+'/'+signal
        if not (journal/f'{signal}-journal.md').exists():continue
        text=f"{order['symbol']}：{order['status']}"
        applied=order.get('applied_target_weight')
        if applied is not None and abs(applied-order['target_weight'])>1e-8:
            text+=f"，计划{order['target_weight']:.1%}，风控后{applied:.1%}"
        reason=order.get('risk_adjustment') or order.get('reason_pending')
        if reason:text+='，'+reason
        by_signal.setdefault(signal,[]).append(text)
    for signal,parts in by_signal.items():
        path=journal/f'{signal}-journal.md';marker=f'【{day} 开盘结果】'
        lines=[line for line in path.read_text('utf-8').splitlines() if not line.startswith(marker)]
        path.write_text('\n'.join(lines)+'\n'+marker+'；'.join(parts)+'。\n',encoding='utf-8')


def settle(ledger,day,at,journal):
    if day>at.date().isoformat():return dict(day=day,status='pending_future_open')
    quotes,packet=quotes_for(day,at)
    opening_path=journal/f'{day}-opening.json'
    opening_quotes=json.loads(opening_path.read_text('utf-8')).get('quotes',{}) if opening_path.exists() else {}
    cash,actions=cash_and_actions(at)
    if ledger.mode=='rehearsal':
        opening=ledger.settle_open(day,{**quotes,**opening_quotes},at.isoformat(),cash_returns=cash,corporate_actions=actions)
        journal_execution(opening,day,journal)
    else:
        # Only the live open entry can execute a paper opening. Even a saved
        # 09:25 snapshot does not prove that the 09:30 execution actually ran.
        pending=[]
        for book in PORTFOLIOS:
            pending.extend(dict(book=book,order_id=o['id'],symbol=o['symbol'],
                reason=o.get('reason_pending','opening_execution_missing'))
                for o in ledger.snapshot(book)['orders'] if o['execute_day']==day and o['status']=='pending')
        opening=dict(status='no_opening_replay_at_close',day=day,unexecuted_orders=pending,
            snapshot_present=opening_path.exists(),trades=[])
    closing=None
    if packet:
        if ledger.mode=='paper':
            from trader.intraday_feed import price_points
            events=price_points(day,at,quotes,'close')
            if events:ledger.settle_intraday(events,at.isoformat())
        closing=ledger.mark_close(day,quotes,at.isoformat(),cash_returns=cash,corporate_actions=actions)
        journal_execution(closing,day,journal)
    result=dict(day=day,open=opening,close=closing,missing=[] if packet else ['actual_closing_capture'])
    dump(journal/f'{day}-settlement.json',result)
    return result


def previous_plan(db,day,account,cutoff,*,rehearsal=False,revision=None):
    row=db.execute("SELECT day,response_json FROM trader_model_calls WHERE purpose IN ('daily','daily-v2','daily-v3','daily-v4') AND (day<? OR (day=? AND purpose='daily' AND ?='v2')) AND status='complete' ORDER BY day DESC,requested_at DESC LIMIT 1",(day,day,revision)).fetchone()
    if not row:return None
    source_day,raw=row;answer=json.loads(raw)
    if not rehearsal and inputs._instant(answer['made_at'])>cutoff:return None
    decision_id='daily:'+source_day+(':'+answer['revision'] if answer.get('revision') else '')
    queued=db.execute('SELECT body FROM decisions WHERE book=? AND id=?',(MODEL_BOOK,decision_id)).fetchone()
    previous={k:answer[k] for k in ('diary','yesterday_reflection','made_at','daily_plan','actions') if k in answer}
    previous['day']=source_day
    order_fields=('id','decision_id','symbol','sleeve','action','execute_day','status','target_weight',
        'applied_target_weight','actual_quantity','reason_pending','reason','risk_adjustment','mandatory',
        'execution','triggered_at','entry_type','exit_plan','exit_intent')
    orders=[{k:o[k] for k in order_fields if k in o} for o in account.get('orders',[])
        if o['decision_id']==decision_id or source_day<o['execute_day']<=day or
        (o.get('mandatory') and o['status']=='pending')]
    fills=[]
    for raw_trade, in db.execute('SELECT body FROM trades WHERE book=? AND day>? AND day<=? ORDER BY seq',
            (MODEL_BOOK,source_day,day)):
        trade=json.loads(raw_trade)
        if not rehearsal and inputs._instant(trade['recorded_at'])>cutoff:continue
        fills.append({k:trade[k] for k in ('day','recorded_at','symbol','sleeve','side','quantity','price','fee','pnl',
            'decision_id','order_id','reason','execution_at','execution_phase','market_event','deviation_realized_pnl') if k in trade})
    previous['execution']=dict(queued=bool(queued),
        execute_day=json.loads(queued[0])['execute_day'] if queued else None,orders=orders,trades=fills,
        holding_exit_assessments=[dict(symbol=l['symbol'],origin_order_id=l['origin']['id'],
            quantity=l['quantity'],assessment=l['last_exit_assessment']) for l in account.get('lots',[]) if l.get('last_exit_assessment')],
        scope='上一份预案之后至本次信号日的实际成交，含旧持仓强制退出；订单状态以当前账本为准。')
    return previous


def refresh_abnormal_inputs(context,archive_only=False):
    from trader import screenplay,evening
    args=['trader.data.sources.abnormal_moves.daily','--day',context['day'],'--symbols',*screenplay.abnormal_symbols(context)]
    if archive_only:args.append('--archive-only')
    try:return evening.step('-m',*args,python=evening.SOURCES,cwd=WORK)
    except Exception as exc:return dict(exit=1,result=dict(status='source_update_failed',error_type=type(exc).__name__))


def record_reconciliation(ledger,day,at,journal):
    from trader import screenplay
    report=screenplay.reconciliation(ledger,at,day=day)
    if day>='2026-11-12':
        from trader.environment_officer import reconcile
        report['environment_horizons']=reconcile(day,at,ledger.calendar,journal,report.get('order_review',[]))
    if day=='2026-11-12' and ledger.mode=='paper':
        from trader.sell_reconciliation import review_today
        sale=review_today(ledger.path,journal,at)
        if sale:
            report['sell_comparison']=dict(status=sale['status'],rows=sale['sales'],difference=sale['difference'],
                source=str(journal/(day+'-sell-review.json')))
            if sale.get('exposure_gap'):report['exposure_gap']=sale['exposure_gap']
    elif day>='2026-11-13' and ledger.mode=='paper' and report.get('plan_id'):
        from trader.sell_reconciliation import daily_comparison
        sale=daily_comparison(ledger,report,journal,at)
        if sale:
            report['sell_comparison']=dict(status=sale['status'],orders=sale['sales'],difference=sale['difference'],
                samples=sale['samples'],review_after=20,review_due=sale['review_due'],source=str(journal/(day+'-sell-review.json')))
    auction_path=journal/f'{day}-auction-0925.json'
    if not auction_path.is_file() and day>='2026-11-09' and report.get('plan_id') and ledger.mode=='paper':
        from trader.auction_capture import archive
        with closing(sqlite3.connect(ledger.path)) as db:
            state=json.loads(db.execute('SELECT state FROM books WHERE id=?',(MODEL_BOOK,)).fetchone()[0])
        archive(day,screenplay.symbols(state['screenplay_plan'])|{p['symbol'] for p in state['lots']},at,journal)
    if auction_path.is_file():
        auction=json.loads(auction_path.read_text('utf8'))
        report['auction_0925']=dict(rows={k:{f:r[f] for f in ('price','amount_yuan','provider','observed_at')} for k,r in auction['rows'].items()},
                                    status=auction['status'],missing=auction['missing'],source=str(auction_path))
    report['week']=screenplay.weekly(report,journal,day)
    if day>='2026-11-09':
        from trader.stance_positions import cost_window
        report['missed_profit']=cost_window(report,journal,ledger.calendar,day)
    evening_at=decision_window(day)[0]
    if report.get('plan_id') and day>='2026-11-09' and ledger.mode=='paper' and at>=evening_at:
        report['pro_review']=screenplay.evening_review(ledger,report,at,call=decisions.pro)
    dump(journal/f'{day}-screenplay-reconciliation.json',report)
    return report


def prepare(ledger,day,cutoff,question_db,journal,rehearsal,revision=None,source_refresh=False,archive_only=False):
    at=datetime.now(TZ)
    initialize(ledger,at)
    # A rehearsal retains the real processing clock. Its account contains only
    # the preceding simulated sessions, while the prompt still cuts prices at day.
    settle(ledger,day,at,journal)
    account=ledger.snapshot(MODEL_BOOK)
    if any(d>day for d in account['open_days']+account['close_days']):
        raise ValueError('账本已走到信号日之后；不能用后来的持仓倒填决定')
    from trader import screenplay
    report=None
    if screenplay.enabled(dict(day=day,revision=revision)):
        report=record_reconciliation(ledger,day,at,journal)
    quotes,_=quotes_for(day,cutoff,historical_input=rehearsal)
    context=inputs.build(day,cutoff,account,question_db=question_db,etf_quotes=quotes,decision_db=ledger.path)
    if day>='2026-11-09':
        context['restrictions'].update(stock_max=.40,theme_max=.70,trial_weight=.10,profitable_weight=.20,
                                       two_day_core_weight=.30,total_by_stance={'谨慎':.30,'中性':.50,'偏多':.80,'强多':1.})
    if revision:context['revision']=revision
    if source_refresh and not rehearsal and screenplay.enabled(context):
        context['abnormal_refresh']=refresh_abnormal_inputs(context,archive_only)
        # New publications must be available before this decision's reading cutoff.
        cutoff=datetime.now(TZ);context['information_cutoff']=cutoff.isoformat()
    permissions=execution_permissions(context,short_ready=context.get('short_ready',False))
    observed=datetime.now(TZ).isoformat()
    context['account']=ledger.update_permissions(MODEL_BOOK,observed,permissions)
    ledger.update_permissions(RULE_BOOK,observed,permissions)
    cash,_=cash_and_actions(cutoff)
    symbols=set(inputs.ETFS)|{p['symbol'] for p in account['positions']}|{
        c['symbol'] for c in context['candidates'] if c.get('eligible')}
    symbols.update(s for card in context['active_cards'] if card.get('status')=='参与' for s in card.get('symbols',[]))
    context['accounting_data']=accounting_status(day,cutoff,context['account'],cash,symbols)
    context['run_kind']='retrospective_rehearsal' if rehearsal else 'forward_paper'
    context['publication_task']='同一次决定输出巡天每日预案；不额外调用模型。'
    if rehearsal:context['interpretation']='只演练数据、决定和撮合链；实际生成时间保留，不作历史预测成绩。'
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute(decisions.SCHEMA)
        context['yesterday']=previous_plan(db,day,context['account'],cutoff,rehearsal=rehearsal,revision=revision)
        rule=rules.version(db,policy29.EFFECTIVE if revision else day,rehearsal=rehearsal)
    if report is not None:
        context['screenplay_reconciliation']=report
        context['screenplay_input']=screenplay.build_input(context,cutoff)
        if not context['questions']:
            context['screenplay_input']['今日事实']['题库']='缺：当日没有可引用的真实题号及概率'
        receipt=journal/f'{day}-evening-inputs.json'
        if receipt.exists():
            market=json.loads(receipt.read_text('utf8'))['steps'].get('market',{}).get('result',{})
            gaps=market.get('errors',{})
            sources=market.get('quote_sources',{})
            confirmed=WORK/'tournament/midline19/sources'/f'confirmed-close-{day}.json'
            if confirmed.exists():
                late=json.loads(confirmed.read_text('utf8'))
                for symbol,row in late.items():
                    if len(set(row['pair']))==2 and all(inputs._instant(r['observed_at'])<=cutoff for r in row['readings'].values()):
                        sources[symbol]=row
                gaps={s:v for s,v in gaps.items() if s not in sources}
            if sources:
                context['screenplay_input']['今日事实']['收盘交叉核验']={s:dict(close=v['close'],sources=v['pair'])
                    for s,v in sources.items()}
            if gaps:
                context['screenplay_input']['今日事实']['行情缺项']={key:'缺：'+reason for key,reason in gaps.items()}
    dump(journal/f'{day}-support.json',dict(day=day,**{k:context[k] for k in
        ('environment_cell','environment_report','candidates','active_cards','short_ready','missing','rule29','abnormal_refresh') if k in context}))
    dump(journal/f'{day}-input.json',dict(**context,rules=rule))
    return context,rule


def queue_comparators(ledger,context,rule,at):
    if context.get('revision') in ('v3','v4'):return  # Only the model trader is being reissued.
    day=context['day'];decision_id='daily:'+day+(':'+context['revision'] if context.get('revision') else '')
    permissions=execution_permissions(context,short_ready=context.get('short_ready',False))
    with closing(sqlite3.connect(ledger.path)) as db:
        queued={r[0] for r in db.execute('SELECT book FROM decisions WHERE id=?',(decision_id,))}
    if RULE_BOOK not in queued:
        rule_context={**context,'account':ledger.snapshot(RULE_BOOK,at)}
        rule_actions=propose_actions(rule_context,short_ready=context.get('short_ready',False))
        ledger.queue_decision(RULE_BOOK,decision_id,at,rule_actions,rule['version'],signal_day=day,
            diary='固定模式排序与共同风控。',permissions=permissions)
    controls=PORTFOLIOS[2:]
    if policy29.active(context):
        ledger.retire_benchmark('benchmark-515080',at,'#29重写版：取消红利对照，行业等权另建独立账本')
        controls=('benchmark-510300',INDUSTRY_BOOK)
        with closing(sqlite3.connect(ledger.path)) as db:
            exists=db.execute('SELECT 1 FROM books WHERE id=?',(INDUSTRY_BOOK,)).fetchone()
        if not exists:ledger.init(INDUSTRY_BOOK,at)
    for book in controls:
        if policy29.active(context):ledger.update_permissions(book,at,permissions)
        actions=benchmark_actions(book) if book!=INDUSTRY_BOOK else context.get('industry_benchmark_actions',[])
        if not actions:continue
        if book not in queued and not ledger.trades(book):
            ledger.queue_decision(book,decision_id,at,actions,'buy-hold-29-v1' if policy29.active(context) else 'buy-hold-v1',
                signal_day=day,permissions=permissions if policy29.active(context) else None)


def finish(ledger,context,answer,rule,journal):
    day=context['day'];at=answer['made_at'];decision_id='daily:'+day+(':'+context['revision'] if context.get('revision') else '')
    if ledger.mode=='paper' and inputs._instant(at)>=decision_window(day,context.get('revision'))[1]:
        result=dict(status='missed_decision_window',day=day,decision=answer)
        dump(journal/f'{day}-decision.json',result);return result
    permissions=execution_permissions(context,short_ready=context.get('short_ready',False))
    model=ledger.queue_decision(MODEL_BOOK,decision_id,at,answer['actions'],rule['version'],
        signal_day=day,diary='\n'.join(answer['diary']),input_ref=str(journal/f'{day}-input.json'),permissions=permissions)
    if answer.get('screenplay'):
        from trader import screenplay
        with ledger.write() as db:
            state=ledger._get(db,MODEL_BOOK)
            screenplay.install_state(state,answer,model['execute_day'],at,decision_id,
                screenplay.validation_context(context,context['screenplay_input']))
            state['screenplay_input']=context['screenplay_input']
            ledger._save(db,state,at,'SCREENPLAY_PLAN')
    queue_comparators(ledger,context,rule,at)
    result=dict(status='decision_queued',day=day,mode=ledger.mode,decision=answer,
        execute_day=model['execute_day'],limits_at_decision=context['account']['risk_limits'],
        next_open='pending_actual_open',missing=context['missing'])
    if answer.get('input_budget'):result['input_budget']=answer['input_budget']
    dump(journal/f'{day}-decision.json',result)
    lines=[f'# {day} 交易日记','',*answer['diary'],'',answer['yesterday_reflection'],'',
        f"下一开盘：{model['execute_day']}，等待真实开盘价。",
        '当前风险上限：'+json.dumps(context['account']['risk_limits'],ensure_ascii=False)+'。',
        '开盘后的实际裁剪与成交见当日 settlement.json；数值退出在收盘触发、次开执行。']
    if ledger.mode=='rehearsal':lines.insert(2,'临时库事后链路彩排，不计入正式前向成绩。\n')
    (journal/f'{day}-journal.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    from trader.daily_plan import publish
    destination=journal.parent/'daily' if ledger.mode=='rehearsal' else HERE/'daily'
    result['daily_plan']=publish(context,answer,result,destination,rehearsal=ledger.mode=='rehearsal')
    if answer.get('compile_report'):
        audit=answer['compile_report']
        result['compilation']=dict(compiled=audit['compiled'],total=audit['total'],
            path=str(journal/f'{day}-compile.json'))

    return result


def latest_published(path,at):
    with closing(inputs.read_db(path)) as db:
        rows=db.execute("SELECT day,published_at FROM daily_runs WHERE mode='forward' AND issued>0 ORDER BY day DESC").fetchall()
    return next((d for d,a in rows if d<=at.date().isoformat() and inputs._instant(a)<=at),None)


def capture_session(at):
    minute=at.hour*60+at.minute
    if 555<=minute<=690:return 'morning'
    if 780<=minute<=900:return 'afternoon'
    return None


def watch_intraday():
    """One scheduled worker, one current minute at a time; Pro runs separately."""
    import time
    from concurrent.futures import ThreadPoolExecutor
    from trader import screenplay
    at=datetime.now(TZ)
    if at.date().isoformat()<'2026-11-09' or at.date().isoformat() not in _calendar():return dict(status='not_live_intraday_day')
    window=capture_session(at)
    if window is None:return dict(status='outside_current_intraday_session')
    execution_from=at;seen=None
    previous_tick=HERE/'journal'/f'{at.date()}-intraday-watch.json'
    if previous_tick.exists():
        previous=json.loads(previous_tick.read_text('utf8'))
        qualification=previous.get('result',{}).get('source_status',{}).get('minute_qualification') or {}
        if qualification.get('status')=='sina_end_label_received_at_or_after':
            execution_from=datetime.fromisoformat(previous['at']).replace(second=0,microsecond=0)
            seen=execution_from.strftime('%Y-%m-%dT%H:%M')
    futures={};executor=ThreadPoolExecutor(max_workers=3);ticks=0
    try:
        while capture_session(datetime.now(TZ))==window:
            current=datetime.now(TZ);key=current.strftime('%Y-%m-%dT%H:%M')
            for point,future in list(futures.items()):
                if future.done():
                    try:revision_result=future.result()
                    except Exception as error:revision_result=dict(status='failed',error=str(error))
                    dump(HERE/'journal'/f'{current.date()}-screenplay-revision-{point.replace(":", "")}.json',revision_result)
                    del futures[point]
            if key!=seen:
                seen=key
                try:
                    result=main(['intraday','--skip-revision'],execution_from=execution_from);ticks+=1
                    event=result.get('bellwether_event')
                    if event and 'bellwether' not in futures:
                        ledger=ledger_for(HERE/'books.sqlite',False)
                        futures['bellwether']=executor.submit(screenplay.revise,ledger,current.date().isoformat(),
                            datetime.now(TZ),call=decisions.pro,event=event)
                    if current.strftime('%H:%M') in screenplay.CHECKPOINTS:
                        # Use the actual post-capture clock. A missed checkpoint
                        # is never replayed later under an invented timestamp.
                        checkpoint=datetime.now(TZ)
                        if checkpoint.strftime('%H:%M')==current.strftime('%H:%M'):
                            ledger=ledger_for(HERE/'books.sqlite',False)
                            futures[current.strftime('%H:%M')]=executor.submit(screenplay.revise,ledger,current.date().isoformat(),checkpoint,call=decisions.pro)
                        else:result['screenplay_revision']=dict(status='missed_checkpoint_after_source_capture')
                    dump(HERE/'journal'/f'{current.date()}-intraday-watch.json',dict(at=current.isoformat(),result=result))
                except Exception as error:
                    dump(HERE/'journal'/f'{current.date()}-intraday-watch.json',dict(at=current.isoformat(),error=str(error)))
            time.sleep(.5)
    finally:
        executor.shutdown(wait=True)
        for point,future in futures.items():
            try:revision_result=future.result()
            except Exception as error:revision_result=dict(status='failed',error=str(error))
            dump(HERE/'journal'/f'{at.date()}-screenplay-revision-{point.replace(":", "")}.json',revision_result)
    return dict(status='current_intraday_session_finished',ticks=ticks)


def main(argv=None,*,execution_from=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('daily','prepare','open','settle','status','intraday'))
    parser.add_argument('--rehearsal',action='store_true')
    parser.add_argument('--retry-failed',action='store_true',help='Resume a failed daily decision from its original frozen input and stage receipts')
    parser.add_argument('--code-transcription',type=Path,help='Validated conditional orders referencing the saved Pro author receipt')
    parser.add_argument('--day');parser.add_argument('--cutoff')
    parser.add_argument('--revision',choices=('v2','v3','v4'),help='11/9预案：v2原版，v3思考版，v4中文推演及条件单')
    parser.add_argument('--events',type=Path,help='仅临时账彩排：已保存的真实或明确标示的合成行情事件')
    parser.add_argument('--no-fetch',action='store_true',help='盘中只读既有归档，不再次采集')
    parser.add_argument('--public-archives-only',action='store_true',help='新决定只用既有公开资料，不发起资料网络请求')
    parser.add_argument('--watch',action='store_true',help='唯一盘中任务：当前交易时段每分钟运行，不补历史')
    parser.add_argument('--skip-revision',action='store_true',help=argparse.SUPPRESS)
    parser.add_argument('--books',type=Path);parser.add_argument('--question-db',type=Path,default=DB)
    args=parser.parse_args(argv);at=datetime.now(TZ)
    books=args.books or (HERE/'rehearsal/books.sqlite' if args.rehearsal else HERE/'books.sqlite')
    if args.rehearsal and books.resolve()==(HERE/'books.sqlite').resolve():raise ValueError('彩排不能使用正式books.sqlite')
    journal=books.parent/'journal' if args.rehearsal else HERE/'journal'
    if args.revision:journal=journal/args.revision
    if args.action=='status':
        ledger=ledger_for(books,args.rehearsal)
        with closing(sqlite3.connect(books)) as db:ids=[r[0] for r in db.execute('SELECT id FROM books')]
        return dict(mode=ledger.mode,portfolios={b:ledger.snapshot(b) for b in ids},
            deviations=ledger.deviation_results(MODEL_BOOK))
    day=args.day or (at.date().isoformat() if args.action in ('open','settle','intraday') else latest_published(args.question_db,at))
    if not day:return dict(status='core_not_published')
    if args.revision and day!='2026-11-06':raise ValueError('v2只用于11/6收盘数据重编11/9预案')
    if day not in _calendar():return dict(status='not_trading_day',day=day)
    if args.action in ('open','settle','intraday') and not args.rehearsal and not released(day,opening=True):
        return dict(status='before_trader_opening_start',day=day)
    if args.action=='intraday':
        if args.watch:
            if args.rehearsal or args.cutoff or args.day:raise ValueError('watch只处理真实当日，不接受历史日期')
            return watch_intraday()
        from trader import intraday,intraday_feed
        if args.events and not args.rehearsal:raise ValueError('外部行情文件只能用于隔离彩排')
        if not args.rehearsal and not intraday.enabled(day):return dict(status='intraday_not_enabled_29_6',day=day)
        if not books.exists():return dict(status='trader_not_initialized',day=day)
        ledger=ledger_for(books,args.rehearsal);source={};watch=None;event_review=None
        if args.rehearsal:
            if not args.events:raise ValueError('盘中彩排须显式给出--events，不自行构造历史报价')
            source=json.loads(args.events.read_text('utf8'))
            if isinstance(source,dict):events=source['events']
            else:events,source=source,{}
        else:
            if day!=at.date().isoformat() or capture_session(at) is None:return dict(status='outside_current_intraday_session',day=day)
            with closing(sqlite3.connect(books)) as db:
                states=[json.loads(r[0]) for r in db.execute('SELECT state FROM books')]
            symbols=sorted({a for s in states if not s.get('retired') for a in
                [l['symbol'] for l in s['lots']]+[o['symbol'] for o in s['orders'] if o['status']=='pending' and o['execute_day']==day]})
            from trader.screenplay import symbols as screenplay_symbols
            symbols=sorted(set(symbols)|{a for s in states for a in screenplay_symbols(s.get('screenplay_plan',{}))})
            if not symbols:
                # Keep the market reference observable while the trader holds cash.
                symbols=['SH510300']
            extra=[]
            from trader import bellwether
            if day>=bellwether.FIRST_SESSION:
                try:
                    watch=bellwether.watchlist(day,ledger.calendar,at,journal)
                    watch_symbols=set(watch['heights'])|set(watch['unknown_height'])
                    extra=['--quote-only',*sorted(watch_symbols)]
                except (OSError,KeyError,ValueError) as exc:source['bellwether_missing']=str(exc)
            if not args.no_fetch:
                try:
                    process=subprocess.run(['E:/Xuntian-Compute/data-sources-20261106/Scripts/python.exe','-B','-X','utf8',
                        '-m','trader.intraday_feed','--symbols',*symbols,*extra],cwd=WORK,capture_output=True,text=True,encoding='utf8',timeout=90,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    if process.returncode:source['capture_error']=process.stderr[-800:]
                    else:source['capture']=json.loads(process.stdout)
                except subprocess.TimeoutExpired:source['capture_error']='live capture timed out; existing archive only'
            observed=datetime.now(TZ)
            if watch:
                from trader.data.sources.live_market import read
                limits=intraday_feed._bands(read(day,'quotes',observed,provider='tencent'),day,observed)
                quotes=intraday_feed.quote_events(read(day,'quotes',observed,provider='sina'),day,watch_symbols,limits)
                event_review=bellwether.live(watch,quotes,observed,journal)
            auction_path=journal/f'{day}-auction-0925.json'
            auction_events=[]
            if observed.strftime('%H:%M')>='09:25' and (observed.strftime('%H:%M')<='09:31' or not auction_path.exists()):
                from trader.auction_capture import archive
                auction=archive(day,symbols,observed,journal)
                if observed.strftime('%H:%M')<'09:30':auction_events=list(auction['rows'].values())
                source['auction_0925']=dict(status=auction['status'],received=len(auction['rows']),missing=auction['missing'])
            received=intraday_feed.archived_live_events(day,observed,symbols,execution_from=execution_from)
            events=auction_events+received['events'];source['missing']=received['missing'];source['execution_mode']=received['execution_mode']
            source['minute_qualification']=received.get('qualification')

        execution_cutoff=args.cutoff if args.rehearsal and args.cutoff else datetime.now(TZ).isoformat()
        result=ledger.settle_intraday(events,execution_cutoff,replay=args.rehearsal)
        if not args.rehearsal and not args.skip_revision:
            from trader.screenplay import revise
            result['screenplay_revision']=revise(ledger,day,datetime.now(TZ),call=decisions.pro)
            if event_review:result['bellwether_revision']=revise(ledger,day,datetime.now(TZ),call=decisions.pro,event=event_review)
        result['source_status']={k:v for k,v in source.items() if k not in ('events','frame')}
        dump(journal/f'{day}-intraday.json',result)
        journal_execution(result,day,journal)
        return dict(status=result['status'],day=day,trades=len(result['trades']),checks=result['checks'],
            source_status=result['source_status'],screenplay_revision=result.get('screenplay_revision'),bellwether_event=event_review)
    if args.action=='open':
        if not books.exists():return dict(status='trader_not_initialized',day=day)
        from trader.opening import capture,in_window
        ledger=ledger_for(books,args.rehearsal)
        observation=capture(ledger,day,journal/f'{day}-opening.json')
        if observation['status']!='opening_snapshot':return observation
        observed=datetime.now(TZ)
        if ledger.mode=='paper' and day==observed.date().isoformat() and observed.strftime('%H:%M')<'09:30' and observation.get('auction_0925'):
            ledger.settle_intraday(list(observation['auction_0925'].values()),observed.isoformat(),portfolio_id=MODEL_BOOK)
        if ledger.mode=='paper' and not in_window(day,datetime.now(TZ)):
            return dict(status='missed_opening_window_after_capture',day=day)
        cash,actions=cash_and_actions(datetime.now(TZ))
        result=ledger.settle_open(day,observation['quotes'],datetime.now(TZ).isoformat(),cash_returns=cash,corporate_actions=actions)
        journal_execution(result,day,journal)
        dump(journal/f'{day}-opening-result.json',result)
        return dict(status=result['status'],day=day,observed_symbols=len(observation['quotes']),
            missing=observation['missing'],trades=len(result.get('trades',[])))
    if args.action=='settle':
        ledger=ledger_for(books,args.rehearsal)
        result=settle(ledger,day,at,journal)
        if day<=at.date().isoformat() and (day<at.date().isoformat() or at.hour>=15) and day>=FIRST_OPEN:
            result['reconciliation']=record_reconciliation(ledger,day,at,journal)
        return result
    if not args.rehearsal:
        if args.cutoff or args.question_db.resolve()!=Path(DB).resolve():raise ValueError('正式决定只读当前正式题库和真实时钟')
        if not released(day):return dict(status='before_trader_start',day=day)
        start,end=decision_window(day,args.revision)
        if at<start:return dict(status='before_decision_window',day=day)
        if at>=end:
            result=dict(status='missed_decision_window',day=day)
            dump(journal/f'{day}-missed.json',result);return result
    cutoff=inputs._instant(args.cutoff) if args.cutoff else at
    if args.rehearsal and not args.cutoff:raise ValueError('彩排明确给出历史输入截止时点 --cutoff')
    if cutoff>at or (args.rehearsal and cutoff.date().isoformat()!=day):
        raise ValueError('彩排输入截止时点必须属于信号日；所有输入截止时点不能在未来')
    ledger=ledger_for(books,args.rehearsal)
    with closing(sqlite3.connect(books)) as db:
        db.execute(decisions.SCHEMA)
        previous=db.execute('SELECT status,input_json,response_json,error FROM trader_model_calls WHERE purpose=? AND day=?',('daily'+('-'+args.revision if args.revision else ''),day)).fetchone()
        if args.revision in ('v2','v3') and db.execute("SELECT 1 FROM trader_model_calls WHERE purpose='daily-v4' AND day=? AND status='complete'",(day,)).fetchone():
            return dict(status='superseded_by_named_plan',day=day)
        if args.revision=='v2' and db.execute("SELECT 1 FROM trader_model_calls WHERE purpose='daily-v3' AND day=? AND status='complete'",(day,)).fetchone():
            return dict(status='superseded_by_thinking_revision',day=day)
    retry_failed=bool(previous and args.action=='daily' and args.retry_failed and previous[0]=='failed')
    if previous and args.action=='daily' and not retry_failed:
        if previous[0]!='complete':return dict(status=previous[0],day=day,error=previous[3],reused=True)
        context=json.loads(previous[1]);rule=context.pop('rules')
        return dict(**finish(ledger,context,json.loads(previous[2]),rule,journal),reused=True)
    previous_frozen_input=None
    if retry_failed:
        context=json.loads(previous[1]);rule=context.pop('rules')
        if day>='2026-11-12' and not any(g.get('front') for g in context.get('screenplay_input',{}).get('前三题材',[])):
            packet=HERE/'rule29'/'output'/(day+'.json')
            if packet.exists() and json.loads(packet.read_text('utf8')).get('limit_review_groups'):
                previous_frozen_input=previous[1]
                context,rule=prepare(ledger,day,cutoff,args.question_db,journal,args.rehearsal,revision=args.revision,
                    source_refresh=True,archive_only=args.public_archives_only)
                if not any(g.get('front') for g in context['screenplay_input']['前三题材']):
                    raise ValueError('重采后仍无有来源的题材候选')
                context['author_run_suffix']='-restored-topics'
                dump(journal/f'{day}-input.json',dict(context,rules=rule))
        elif day>='2026-11-12':
            suffix=context.get('author_run_suffix','')
            advisory=journal/f'{day}-environment.json'
            author=journal/'calls'/f'{day}-named{suffix}-pro-0.json'
            if advisory.is_file() and author.is_file():
                latest=json.loads(advisory.read_text('utf8'))
                seen=json.loads(author.read_text('utf8')).get('payload',{}).get('环境官参考')
                if latest.get('status')=='complete' and latest['opinion']!=seen:
                    previous_frozen_input=previous[1]
                    context.update(author_run_suffix=suffix+'-advised',environment_run_suffix=context.get('environment_run_suffix',suffix))
                    context['information_cutoff']=at.isoformat()
                    context['screenplay_input']['今日事实']['cutoff']=at.isoformat()
                    dump(journal/f'{day}-input.json',dict(context,rules=rule))
    elif args.revision=='v3':
        with closing(sqlite3.connect(books)) as db:
            source=db.execute("SELECT input_json FROM trader_model_calls WHERE day=? AND purpose='daily-v2' AND status='complete'",(day,)).fetchone()
        if not source:raise ValueError('缺原版冻结输入')
        context=json.loads(source[0]);rule=context.pop('rules')
        context.pop('finalization_request_path',None)
        context['revision']='v3'
        dump(journal/f'{day}-input.json',dict(context,rules=rule))
    else:
        context,rule=prepare(ledger,day,cutoff,args.question_db,journal,args.rehearsal,revision=args.revision,
            source_refresh=args.action=='daily' and not previous and not args.rehearsal,archive_only=args.public_archives_only)
    if args.action=='prepare':return dict(status='prepared_without_model_call',day=day,
        questions=len(context['questions']),candidates=len(context['candidates']),cards=len(context['active_cards']),
        environment=context['environment_cell'],missing=context['missing'],input=str(journal/f'{day}-input.json'))
    if not args.rehearsal and datetime.now(TZ)>=end:
        return dict(status='missed_decision_window_after_sources',day=day)
    # Control portfolios keep running even if the single paid model call fails.
    queue_comparators(ledger,context,rule,datetime.now(TZ).isoformat())
    with closing(sqlite3.connect(books)) as db:result=decisions.decide(db,context,rule,journal=journal,retry_failed=retry_failed,
                                                                     code_transcription=args.code_transcription,previous_frozen_input=previous_frozen_input)
    if result['status']!='complete':
        dump(journal/f'{day}-decision.json',result);return result
    return finish(ledger,context,result['response'],rule,journal)


if __name__=='__main__':
    try:
        result=main()
        # The complete decision and state live in the requested journal, not in terminal logs.
        print(json.dumps({k:v for k,v in result.items() if k not in ('decision','portfolios')},ensure_ascii=False))
        sys.exit(1 if result.get('status') in ('failed','started') else 0)
    except Exception as error:
        print(json.dumps(dict(status='error',error=str(error)),ensure_ascii=False));sys.exit(1)
