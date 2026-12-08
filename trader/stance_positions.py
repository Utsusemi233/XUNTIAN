"""Owner v31 supplement nine for the forward model paper book."""
from copy import deepcopy
from datetime import datetime
from bisect import bisect_left
import re
import json
from pathlib import Path

POLICY='v31-supp9'
CHECKS=('10:30','13:30')
GUIDE='立场定总仓：谨慎30%、中性50%、偏多80%、强多100%，看空0–20%。每支至少两只各10%，认法成立即排单；明确空仓除外。10:30/13:30浮盈且分支有效加至20%，主线核心连续两个交易日验证加至30%，同线≤70%，无杠杆。踏空和亏钱同样算错。主升可做换手回封、领头或表率板，禁止出货板。'


def budget(stance):
    for words,weight in [(('谨慎偏多','中性','中立'),.5),(('强多','强烈看多'),1.),
                         (('偏多','看多'),.8),(('谨慎',),.3),(('看空','偏空','退潮'),.2)]:
        if any(v in stance for v in words):return weight
    raise ValueError('立场须明确填写看空、谨慎、中性、偏多或强多')


def setup(plan,data):
    cap=budget(plan['stance'])
    core={r['symbol'] for g in data['前三题材'] for r in g['core']}
    plan['position_policy']=dict(version=POLICY,total=cap,theme=.70,trial=.10,profitable=.20,
                                 confirmed_core=.30,core=sorted(core),checkpoints=list(CHECKS))
    from .execution_compiler import version
    plan['compiler_version']=version()
    if data.get('今日事实',{}).get('execute_day','')>='2026-11-10':
        from .entry_pricing import compile_plan
        compile_plan(plan,execute_day=data['今日事实']['execute_day'])
    return plan['position_policy']


def active(state):
    policy=(state.get('screenplay_plan') or {}).get('position_policy',{})
    return policy if policy.get('version')==POLICY and state.get('portfolio_id')=='trader-xuntian-v1' else {}


def valuation_marks(s,day):
    marks=dict(s['marks'])
    for symbol in {lot['symbol'] for lot in s['lots']}:
        q=s.get('screenplay_observations',{}).get(symbol,{})
        prior=marks.get(symbol,{})
        if (q.get('end_at','')[:10]==day and q['facts'].get('price') and
                q['end_at']>=prior.get('market_at','')):
            marks[symbol]=dict(prior,price=q['facts']['price'])
    return marks


def cost_window(report,journal,calendar,day):
    days=[d for d in calendar if '2026-11-09'<=d<=day][-5:]
    values={};benefits={}
    for d in days:
        path=Path(journal)/(d+'-screenplay-reconciliation.json')
        row=report if d==day else json.loads(path.read_text('utf8')) if path.exists() else {}
        values[d]=row.get('cowardice_cost')
        benefits[d]=row.get('prudence_benefit')
    known=[v for v in values.values() if v is not None]
    total=round(sum(known),2) if days and len(known)==len(days) else None
    def yuan(v):return f'{v:,.2f}元' if v is not None else '待核'
    line=f"{day}少赚{yuan(values.get(day))}，最近5个交易日累计{yuan(total)}（运行{len(days)}日，已核{len(known)}日）。"
    line+=f" 当日谨慎收益{yuan(benefits.get(day))}。"
    return dict(latest=values.get(day),five_day_total=total,days=values,prudence_by_day=benefits,line=line)


def missed_buys(correct,actual_orders,trial_orders,actual_trades,trial_trades,marks,day):
    """New A-share buys cannot be sold today; mark only the missing quantity."""
    def buys(orders,trades):
        eligible={o['id'] for o in orders if o.get('screenplay_branch') in correct and o.get('execute_day')==day}
        values={}
        for t in trades:
            if t.get('order_id') not in eligible or t['side']!='buy':continue
            key=t['order_id'] if day>='2026-11-12' else t['symbol']
            row=values.setdefault(key,[0.,0.,t['symbol']])
            row[0]+=t['quantity'];row[1]+=t['notional']+t['fee']
        return values
    actual=buys(actual_orders,actual_trades);expected=buys(trial_orders,trial_trades)
    costs={}
    complete=True
    for key,(qty,cost,symbol) in expected.items():
        delta=qty-actual.get(key,[0])[0]
        if delta<=0:continue
        mark=marks.get(symbol,{})
        if mark.get('day')!=day or mark.get('phase') not in ('close','closing_auction'):
            complete=False
            continue
        net=round(delta*(mark['price']-cost/qty),2)
        costs[key]=dict(symbol=symbol,missing_shares=delta,replay_unit_cost=cost/qty,closing_price=mark['price'],
                           net_missed_yuan=net,cowardice_cost=max(0,net),prudence_benefit=max(0,-net))
    return (round(sum(r['cowardice_cost'] for r in costs.values()),2) if complete else None),costs


def trial(action):
    action.update(target_weight=.10,position_level=1,position_basis='一级试错：所属分支认法成立，目标10%')


def complete_trials(branch,text,data,registry,equity):
    """Fill absent contracts on original candidates through B's shared defaults."""
    from . import plan_defaults
    existing={a['symbol'] for a in branch['actions'] if a.get('action') in ('buy','add')}
    if len(existing)>=2:return
    if branch.get('uncompiled') or not branch.get('recognition') or not branch.get('invalidations'):
        raise ValueError(branch['id']+' 认法或失效条件不完整')
    themes={r['symbol']:g['name'] for g in data['前三题材'] for r in g['front']}
    exclude=set()
    for line in text.splitlines():
        for symbol,description in re.findall(r'((?:SH|SZ|BJ)\d{6})((?:(?!(?:SH|SZ|BJ)\d{6}).)*)',line):
            if any(w in description for w in ('不下单','仅观察','仅人工观察','不买','只观察')):exclude.add(symbol)
    for symbol in branch['candidates']:
        if len(existing)>=2:break
        if symbol in existing or symbol in exclude or symbol not in registry:continue
        # A separately specified trigger must be transcribed, not replaced by
        # a simple default. Candidates without an authored order can use defaults.
        specific=[line for line in text.splitlines() if symbol in line and re.search('限价|固定买价|撤单|触发：',line)]
        if specific:continue
        source=next((line.strip() for line in branch['source_text'].splitlines() if symbol in line and '候选' in line),'')
        if not source:continue
        action=dict(symbol=symbol,action='buy',target_weight=.1,sleeve='trial',theme_id=themes[symbol],
                    source_refs=[registry[symbol]['source_id']],reason='所属分支认法成立，按候选试错',source_text=symbol)
        single=dict(branch,actions=[action],manual_reference=[])
        filled=plan_defaults.complete_plan(dict(scenarios=[single]),quotes=registry,equity=equity,
                                           total_cap=.10,single_cap=.10,theme_cap=.70)['scenarios'][0]['actions'][0]
        trial(filled);filled['defaulted_fields']=['补充八默认补齐']
        branch['actions'].append(filled);existing.add(symbol)
    if len(existing)<2:raise ValueError(branch['id']+' 须转写两只原候选，保留各单触发与失效条件')


def board_contract(action,quote,premise=''):
    if action.get('entry_type')!='打板/接力':return
    if ('主升' not in quote+premise or not any(v in quote for v in ('换手回封','领头','表率'))
            or '出货板' in re.sub(r'(?:非|排除|不做|不打|拒绝|剔除|禁止)出货板|出货板(?:不打|不做|除外|禁止)','',quote)):
        raise ValueError('打板须有主升及允许的板型，并排除出货板')
    action['board_class']='换手回封' if '换手回封' in quote else '领头/表率'
    action['board_source']=quote


def board_eligible(order,event,facts):
    if order.get('entry_type')!='打板/接力' or order['action'] not in ('buy','add'):return True
    if any(event.get(k) in (True,'出货板') or order.get(k) in (True,'出货板') for k in ('distribution_warning','distribution_label','board_class')):return False
    if (event.get('mainline_state') or order.get('board_phase_at_close')) not in ('主升',2):return False
    if order.get('board_class')=='换手回封':return facts.get('resealed') is True
    return (order.get('board_class')=='领头/表率' and facts.get('at_limit_up') is True and
            (order.get('board_core_at_close') or event.get('board_role') in ('领头','领头板','表率','表率板')))


def record_validations(s,branches,day,at):
    policy=active(s)
    if not policy:return
    verified=s.setdefault('core_validation_days',{})
    from . import screenplay_conditions
    obs=s['screenplay_observations']
    now=datetime.fromisoformat(at)
    for b in branches:
        if b.get('holding') and not b['id'].endswith((':better',':expected')):continue
        symbols=({b['holding'][1]} if b.get('holding') else
                 {a['symbol'] for a in b['actions'] if a.get('action') in ('buy','add')})
        for symbol in symbols.intersection(policy['core']):
            if day in verified.get(symbol,{}):continue
            for row in screenplay_conditions.leaf_clauses(b.get('recognition',[])):
                if row.get('clock_only') or screenplay_conditions.match([row],obs,day,now) is not True:continue
                member=next((m for m in row.get('members',[row]) if m.get('symbol')==symbol),None)
                if not member:continue
                single={k:v for k,v in row.items() if k not in ('count_at_least','members')}
                if screenplay_conditions.match([dict(single,**member)],obs,day,now) is True:
                    verified.setdefault(symbol,{})[day]=dict(branch=b['id'],at=at)
                    break


def checkpoint(ledger,s,visible):
    policy=active(s)
    if not policy or visible.strftime('%H:%M') not in CHECKS:return
    plan=s['screenplay_plan'];day=plan['day'];point=visible.strftime('%H:%M')
    if visible.date().isoformat()!=day:return
    groups={}
    for lot in s['lots']:
        groups.setdefault((lot['sleeve'],lot['symbol']),[]).append(lot)
    if not groups:return
    marks=valuation_marks(s,day)
    if any(symbol not in marks for _,symbol in groups):return
    nav=ledger._view(dict(s,marks=marks),day)['known_equity']
    held={symbol:sum(l['quantity'] for l in s['lots'] if l['symbol']==symbol)*marks[symbol]['price'] for _,symbol in groups}
    reserved={}
    for o in s['orders']:
        if o['status']=='pending' and o.get('execute_day')==day and o['action'] in ('buy','add'):
            reserved[o['symbol']]=max(reserved.get(o['symbol'],0.),o['target_weight']*nav-held.get(o['symbol'],0.))
    room=policy['total']*nav-sum(held.values())-sum(reserved.values())
    for (sleeve,symbol),lots in groups.items():
        obs=s.get('screenplay_observations',{}).get(symbol,{})
        if obs.get('end_at','')[:16]!=day+'T'+point:continue
        price=obs['facts'].get('price')
        if not price or sum(l['quantity']*price-l['cost'] for l in lots)<=0:continue
        from .screenplay import branches
        carried=any((p['sleeve'],p['symbol'])==(sleeve,symbol) for p in plan.get('holding_branches',[]))
        holding_paths=(':better',) if plan.get('position_policy',{}).get('entry_price_rule') else (':better',':expected')
        valid=[b for b in branches(plan) if (b.get('holding')==(sleeve,symbol) and b['id'].endswith(holding_paths) or
                not carried and not b.get('holding') and any(a.get('symbol')==symbol and a.get('action') in ('buy','add') for a in b['actions'])) and
               s['screenplay_branch_state'].get(b['id'],{}).get('activated') and
               not s['screenplay_branch_state'][b['id']].get('invalid') and
               s['screenplay_branch_state'][b['id']].get('validity_status')=='valid']
        if not valid:continue
        branch=valid[0]['id']
        old_level=max(l['origin'].get('position_level',1) for l in lots)
        dates=s.get('core_validation_days',{}).get(symbol,{})
        i=bisect_left(ledger.calendar,day)
        twice=i>0 and ledger.calendar[i-1] in dates and day in dates and symbol in policy['core']
        level=3 if old_level>=2 and twice else 2
        if level<=old_level:continue
        if any(o['status']=='pending' and o['symbol']==symbol and o['action'] in ('buy','add','sell','reduce') for o in s['orders']):continue
        identity=f"{plan['id']}:{symbol}:{point}:L{level}"
        if any(o['id']==identity for o in s['orders']):continue
        gain=sum(l['quantity']*price-l['cost'] for l in lots)
        evidence=f"{point} {branch}有效，实收价{price:g}，按含费成本浮盈{gain:.2f}元"
        if level==3:evidence+=f"，主线核心在{ledger.calendar[i-1]}及{day}均验证"
        origin=lots[-1]['origin']
        # Copy trading terms, never the filled order's quantity or timestamps.
        order={k:deepcopy(origin[k]) for k in ('entry_type','theme_id','source_refs','references','exit_plan','exit_levels','exit_conditions','exit_contract','board_class','board_source') if k in origin}
        cap=policy['profitable'] if level==2 else policy['confirmed_core']
        increase=min(room,max(0.,cap*nav-held[symbol]))
        if increase<=0:continue
        evidence+=f"，总仓上限{policy['total']:.0%}，扣除已排单后可用{max(room,0):,.2f}元"
        until='11:30' if point=='10:30' else '14:50'
        order.update(id=identity,decision_id=plan['id'],screenplay_id=plan['id'],screenplay_branch=branch,
                     execute_day=day,decided_at=visible.isoformat(),symbol=symbol,sleeve=sleeve,action='add',
                     target_weight=cap,status='pending',rules_version=POLICY,position_level=level,position_basis=evidence,
                     reason=f'第{level}级加至{cap:.0%}：'+evidence,budget_equity=ledger._view(s,day)['known_equity'],
                     order_type='limit',limit_price=price,execution=dict(type='limit',start=point,end=until,limit_price=price,
                     when=[],void_when=deepcopy(origin.get('execution',{}).get('void_when',[])),basis=evidence))
        if policy.get('entry_price_rule'):
            from .entry_pricing import REFERENCE,lock_price
            from .ledger import etf
            upper=obs['facts'].get('upper_limit')
            if not upper:continue
            order['execution']['limit_price_ref']=REFERENCE.copy()
            lock_price(order,price,upper,.001 if etf(symbol) else .01,visible,'盈利分级加仓',obs['source'])
        s['orders'].append(order)
        room-=increase
