"""Recompile the signed November 9 paper plan from the archived Pro response."""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parents[2]))
from trader import named_screenplay, plan_defaults, screenplay, run, stance_positions, policy29
from trader.ledger import packed

SIGNAL='2026-11-06'
DAY='2026-11-09'
HASH='987519f951dc134835455b0cbecf15b683b1db2f6dd2a282db30b79c9cfecc53'
ID='daily:'+SIGNAL+':v4'
METHOD='v31补充九，五笔试错单、跨分支共用'


def condition(field,op,value):
    return {'field':field,'op':op,'value_field' if isinstance(value,str) else 'value':value}


def clause(symbol,start,end,*terms,**options):
    return dict(symbol=symbol,at=start,until=end,conditions=[condition(*term) for term in terms],**options)


def compile_plan(context,old):
    plan=deepcopy(old)
    text=plan['narrative']
    if sha256(text.encode()).hexdigest()!=HASH:raise ValueError('推演版本不符')
    old_audit=plan['compile_report']
    reviews={row['id']:deepcopy(row) for row in old_audit['review_orders']}
    s1,s2,s3=plan['scenarios']
    native=deepcopy(s1['recognition'][0])
    proxy=clause('SH601595','09:31','09:32',('native_auction_received','eq',False),('opening_proxy_price','gte',35.76),mode='ever')
    held=clause('SH601595','09:31','10:00',('price','gte',35.76),duration_minutes=29)
    s1['recognition']=[dict(any_of=[native,proxy]),dict(any_of=[deepcopy(native),held])]
    s1.update(manual_reference=[],compiler_notes=['09:25 用原生竞价。缺昨竞价额时额比未知。只有未收到原生竞价，才可用首栏代理及截至10:00的连续承接。'])
    s2['recognition'][0]=clause('SH600207','09:31','09:32',('opening_proxy_price','gte',4.80),('opening_proxy_amount','gte',24000000),mode='ever')
    s2['compiler_notes']=['开盘代理取已完成首栏。若首栏标签09:31，待下一栏确认才可用；成交额按共同门槛2400万元处理。高价但成交额不足的歧义路径保留原文。']
    s3['recognition']=[
        clause('SH000300','09:31','10:00',('price','lt',4017.94),('observed_5m_drawdown','lt',-.012),mode='ever'),
        clause('SH600207','09:31','10:00',('observed_5m_low','lte',4.39),('price','gte',4.65),mode='ever')]
    s3.pop('uncompiled',None)
    s3.pop('uncompiled_reason',None)
    s3.update(manual_reference=[],compiler_notes=['指数从五分钟内已见高点跌逾1.2%，安彩从五分钟内已见低点收回。仅使用当时可见的完整栏。'])
    index_void=clause('SH000300','10:30','10:30',('price','lt',4017.94),('amount_progress_ratio','lt',.9),mode='ever')
    # The original names B in S1, C in S2's two-stock confirmation, and A in
    # S3's recovery. Each unique contract is used once, with its own buy window.
    mappings={
        'S1':('B','SH601595','主升趋势','AI应用','09:45','10:30','11:00',[
            clause('SH601595','09:45','10:30',('open','gt',35.76),('low','gte',35.76),
                   ('low','lt','open'),('price','gt','low'))]),
        'S2':('C','SH603381','分歧低吸','光伏','10:00','14:00','14:20',[
            clause('SH603381','10:00','14:00',('low','gte',19.57),('price','gt',20.20),('price','gt','low'))]),
        'S3':('A','SH600207','分歧低吸','光伏','09:31','10:00','10:30',[
            clause('SH600207','09:31','09:32',('opening_proxy_amount','gte',24000000),mode='ever'),
            clause('SH600207','09:45','10:00',('price','gte',4.88))])}
    refs={r['symbol']:r['source_id'] for r in context['universe'] if r.get('source_id')}
    for branch in sorted(plan['scenarios'],key=lambda s:-s['probability']):
        key,symbol,entry,theme,start,end,cancel,when=mappings[branch['id']]
        row=reviews[key]
        if row['source'] not in text or symbol not in branch['candidates']:raise ValueError('订单须源自推演及同支候选')
        original=Decimal(str(row.get('model_weight',row['weight'])))
        defaults=['分支归属','买型归类']
        exit_plan=row['source'].split('卖法：',1)[1]
        basis=row['source'].split('触发：',1)[1].split('；撤单',1)[0]
        action=dict(action='buy',sleeve='trial',symbol=symbol,entry_type=entry,theme_id=theme,target_weight=float(original),
                    source_refs=[refs[symbol]],reason=basis,deviation_reason='推演订单'+key+'，所属分支认法成立后执行。',
                    exit_plan=exit_plan,defaulted_fields=defaults,submission_window=[start,end],
                    execution=dict(type='limit',start=start,end=cancel,limit_price=row['price'],when=when,
                                   void_when=[deepcopy(index_void)],basis=basis))
        branch['actions']=[action]
        row.update(status='automatic',branch=branch['id'],model_weight=float(original))
    data=context['screenplay_input']
    quotes={s:dict(v) for s,v in plan['constant_fields'].items()}
    for r in context['universe']:quotes.setdefault(r['symbol'],{}).update(r)
    original_conditions=[s['recognition'] for s in plan['scenarios']]
    plan=plan_defaults.complete_plan(plan,quotes=quotes,equity=context['account']['known_equity'],
                                    total_cap=.12,single_cap=context['restrictions']['stock_max'],
                                    theme_cap=context['restrictions']['theme_max'])
    if original_conditions!=[s['recognition'] for s in plan['scenarios']]:raise ValueError('共享补齐改变原认法')
    for branch in plan['scenarios']:
        key,_,entry,_,start,end,cancel,_=mappings[branch['id']]
        a,=branch['actions']
        row=reviews[key]
        meta=a['default_completion']
        meta['fields'].update(branch='按分支核心认法对应原单'+key,entry_type='按推演买点动词归类')
        meta['label']='默认补齐'
        if 'target_weight_reduction' in meta['fields']:a['defaulted_fields'].append('按概率削仓')
        row.update(weight=a['target_weight'],defaulted_fields=a['defaulted_fields'],
                   note=f"默认补齐：归入{branch['id']}，买型归为{entry}。原仓位{row['model_weight']:.0%}，执行{a['target_weight']:.0%}。触发时段{start}–{end}，{cancel}撤单。")
    plan['default_completion'].update(default_orders=3,ratio=1.)
    plan['overlap_choice']=dict(branches=['S1','S2'],choose='S2')
    plan=screenplay.validate(plan,context,data,partial_conditions=True)
    allowed={r['symbol'] for r in context['universe']}|set(data['持仓成本']['monitors'])
    audit=named_screenplay.compile_report(plan,allowed,DAY)
    audit.update(source_sha256=HASH,source_file=old_audit['source_file'],flash_file=old_audit['flash_file'],
                 method='v31补充八第2条，冻结推演本地转写',complete_branches=2,
                 default_policy='默认补齐分支归属与标准买型，按分支概率从高至低分配12%。S1/S2交界按原稿取S2，上限6%。',
                 review_orders=list(reviews.values()),automatic_orders=sum(r['orders'] for r in audit['branches']))
    plan['author_story']=[line for line in text.splitlines() if line.startswith(('一、外围','二、昨日赚钱打法','三、题材与组员'))]
    if len(plan['author_story'])!=3 or audit['automatic_orders']!=3 or sum(Decimal(str(r['weight'])) for r in reviews.values())!=Decimal('.12'):raise ValueError('转写核对失败')
    plan['compile_report']=audit
    return plan


def compile_nine(context,old):
    plan=deepcopy(old)
    if sha256(plan['narrative'].encode()).hexdigest()!=HASH:raise ValueError('推演校验失败')
    data=context['screenplay_input']
    pol=stance_positions.setup(plan,data)
    if pol['total']!=.50:raise ValueError('11/9立场须为50%')
    s1,s2,s3=plan['scenarios']
    b,c,a=(s['actions'][0] for s in (s1,s2,s3))
    d=deepcopy(c)
    q=next(r for t in data['前三题材'] for r in t['front'] if r['symbol']=='SZ002578')
    e=dict(symbol=q['symbol'],source_refs=[q['source_id']],sleeve='trial',action='buy',
           entry_type='分歧低吸',theme_id='光伏',reason='S2光伏同梯队认法成立',deviation_reason='Owner补充九指定闽发铝业',
           exit_plan='新仓最早11/10卖。'+policy29.ENTRY_EXITS['分歧低吸'],submission_window=['10:00','11:00'],
           execution=dict(type='limit',start='10:00',end='11:00',limit_price=plan_defaults.cents(q['close']*.98),
                          when=[],void_when=deepcopy(c['execution']['void_when']),basis='S2两只光伏股确认；默认补齐，昨收5.01元下浮2%。'))
    for ticket,action in zip('ABCDE',(a,b,c,d,e)):
        stance_positions.trial(action)
        action.update(ticket_id=ticket,defaulted_fields=['Owner试错仓位']+(['分支增补'] if ticket in 'DE' else []))
        action.pop('default_completion',None)
    d['deviation_reason']='S1补光伏候选永臻股份，沿用推演订单C买卖条件'
    e['defaulted_fields']+=['限价','时段','卖法']
    # Six branch links resolve to five distinct contracts. C can be filled once.
    s1['actions']=[b,d];s2['actions']=[c,e];s3['actions']=[a,deepcopy(c)]
    if e['symbol'] not in s2['candidates']:s2['candidates'].append(e['symbol'])
    plan['stance']='谨慎偏多，Owner按中性配置50%，每支两笔各10%起。'
    plan['unmatched']['plan']=plan['unmatched']['plan'].replace('合计≤6%','按补充九两笔各10%试错')
    plan['unmatched']['buy_when']=plan['unmatched']['plan']
    plan=screenplay.validate(plan,context,data,partial_conditions=True)
    audit=deepcopy(old['compile_report'])
    allowed={r['symbol'] for r in context['universe']}|set(data['持仓成本']['monitors'])
    audit.update(named_screenplay.compile_report(plan,allowed,DAY))
    orders={x['ticket_id']:x for s in plan['scenarios'] for x in s['actions']}
    if len(orders)!=5 or any(x['target_weight']!=.1 for x in orders.values()) or any(len(s['actions'])!=2 for s in plan['scenarios']):raise ValueError('五单六处挂接未满足')
    audit.update(method=METHOD,automatic_orders=5,branch_links=6,nominal_weight=.50,default_policy=
                 '5笔各10%，名义50%。S1挂B/D，S2挂C/E，S3挂A/C，C只计一次。每支首次两笔合计20%。10:30和13:30核对浮盈及失效条件后可加至20%；核心连续两个交易日验证后加至30%，总仓≤50%。')
    for row in audit['review_orders']:
        row.update(weight=.10,note=f"原推演仓位{row['model_weight']:.0%}，补充九试错10%。")
    plan.update(compile_report=audit,default_completion=dict(policy=stance_positions.POLICY,orders=5,nominal_weight=.50,total_cap=.50))
    return plan


def main(install=False):
    import sqlite3
    from contextlib import closing
    path=run.HERE/'books.sqlite'
    query="SELECT input_json,response_json FROM trader_model_calls WHERE purpose='daily-v4' AND day=? AND status='complete'"
    with closing(sqlite3.connect(path)) as db:
        ctx,record=db.execute(query,(SIGNAL,)).fetchone()
    context=json.loads(ctx)
    old=json.loads(record)
    if old['compile_report'].get('method')==METHOD:plan=old
    else:
        prior=old if old['compile_report'].get('method')=='v31补充八第2条，冻结推演本地转写' else compile_plan(context,old)
        plan=compile_nine(context,prior)
    if install:
        ledger=run.ledger_for(path,False)
        with ledger.write() as db:
            state=ledger._get(db,run.MODEL_BOOK)
            present=state['screenplay_plan']
            if (present['id'],present['day'])!=(ID,DAY) or present['narrative']!=plan['narrative']:raise ValueError('有效预案已改变')
            if old!=plan:
                now=datetime.now(run.TZ)
                if now.date().isoformat()>=DAY or state.get('screenplay_events') or state.get('screenplay_branch_state'):raise ValueError('已经进入盘中')
                if db.execute(query,(SIGNAL,)).fetchone()[1]!=record:raise ValueError('预案已被并发更新')
                if present['scenarios']!=old['scenarios']:raise ValueError('账本与签发件不一致')
                versions=state['screenplay_versions']
                if not versions or versions[-1]['id']!=ID:raise ValueError('预案版本已变')
                updated=dict(present,**plan)
                updated['compiled_at']=updated['installed_at']=now.isoformat()
                versions.append(deepcopy(updated))
                state['screenplay_plan']=updated
                db.execute("UPDATE trader_model_calls SET response_json=? WHERE purpose='daily-v4' AND day=?",(packed(plan),SIGNAL))
                ledger._save(db,state,now,'SCREENPLAY_RETRANSCRIPTION')
        from trader.daily_plan import publish
        path=ROOT/f'{SIGNAL}-decision.json'
        result=json.loads(path.read_text('utf8'))
        if result['execute_day']!=DAY or result['status']!='decision_queued':raise ValueError('签发件不匹配')
        result['decision']=plan
        result['limits_at_decision'].update(stock=.40,theme=.70,total=plan['position_policy']['total'])
        publish(context,plan,result,run.HERE/'daily')
        run.dump(path,result)
        run.dump(ROOT/f'{SIGNAL}-compile.json',plan['compile_report'])
    print([(b['id'],a['symbol'],a['target_weight']) for b in plan['scenarios'] for a in b['actions']])
    return context,plan


if __name__=='__main__':
    main('--install' in sys.argv)
