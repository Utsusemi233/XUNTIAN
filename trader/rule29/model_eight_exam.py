"""Owner supplement eight: unattended continuous account, shared default orders."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import argparse,json,sys,traceback
if sys.platform=='win32':
    import platform
    platform._wmi=None  # Use Python's native fallback; local WMI is hung.
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
from model_io import PRO_OUTPUT_LIMIT
from model_seven_next_exam import NextAccount,T_COMPILER
from model_seven_next_input import NextInput
from model_seven_exam import PRO,COMPILER
from model_six_exam import transform,PROXIES,ROOT as SIX_ROOT
from model_real_checks import probability_units,prose_scenarios,compile_available_clauses,check_conversion,quoted_numbers,same,quote_scope_ok,global_weight_sources
from model_exam_minutes import named_bundle,ExamMinutes
from model_exam_support import compact
from training_account import TZ,iso
from observation import atomic_json
from trader import screenplay
from trader.plan_defaults import complete_plan,POLICY

ROOT=HERE/'daily_exam_v2/model-v31-real-supp8'
def worker_state(root,status,**fields):
    atomic_json(Path(root)/'worker-status.json',dict(status=status,pid=__import__('os').getpid(),guard_run_id=__import__('os').environ.get('XUNTIAN_REPLAY_RUN_ID'),updated_at=datetime.now(TZ).isoformat(),**fields))


def reduce_target(action,quote,state,facts,nav):
    import math,re
    symbol=action.get('symbol');quantity=sum(l['quantity'] for l in state['lots'] if l['symbol']==symbol and l['sleeve']==action.get('sleeve'))
    text=str(action.get('reason',''))+' '+quote
    target=re.search(r'(?:减仓至|减至|剩余仓位)[：:\s]*(\d+(?:\.\d+)?)\s*%',text)
    if target:return max(0.,min(1.,float(target[1])/100))
    amount=action.get('quantity',action.get('reduce_quantity'))
    matched=re.search(r'(?:减(?:仓|持)?|卖出)\s*(\d+(?:\.\d+)?)\s*股',text)
    if matched:amount=float(matched[1])
    if not isinstance(amount,(int,float)):
        fraction=re.search(r'(?:减仓|兑现|卖出|减|卖)[^，。；\n]{0,6}?(1/[234]|半)',text)
        if fraction:amount=quantity*(.5 if fraction[1]=='半' else 1/int(fraction[1][-1]))
    price=facts.get(symbol,{}).get('close')
    if quantity and isinstance(amount,(int,float)) and math.isfinite(amount) and 0<amount<=quantity and isinstance(price,(int,float)) and math.isfinite(price) and price>0:
        return max(0.,min(1.,(quantity-amount)*price/nav))
    return None
PRO8=PRO.replace('每支3—5候选且≥1真可编译认法','每支1—5候选且≥1可编译认法')+'\nOwner补充八优先：每个市场分支至少一笔自动买单，只有本支明确不买才例外。每笔买单独占一行，六项：代码｜买型｜限价（可区间）｜时段｜仓位｜卖法。不要因缺参数改成人工。缺省由代码按Owner规则补齐并标记；保持原意，卖出新仓最早次交易日。'
COMPILE8=COMPILER.replace('候选:[3—5代码]','候选:[1—5代码]').replace('candidates:[3—5代码]','candidates:[1—5代码]').replace('观察或无单价不造订单','缺六项用null保留订单，交代码默认补齐').replace('仅S2的单不借S3','仅S2的单不借S3')+'\n补充八优先：有买意图即保留action，缺代码/买型/单价/时段/仓位/卖法填null，不能整单转manual_reference。区间写execution.limit_range:[下限,上限]。每支source_text逐字抄该分支动作及不买声明，缺参数由代码补齐。仅不可表达的定性认法保留manual_reference。不要新增when门槛。'+T_COMPILER

class EightInput(NextInput):
    prompt=PRO8
    input_budget=14500
    automatic_trim=True
    minimum_candidates=2
    def compact_payload(self,payload):
        from model_real_exam import compact_input_labels
        return compact_input_labels(payload)

class EightAccount(NextAccount):
    input_type=EightInput;pro_system=PRO8;compile_system=COMPILE8
    version='supp8';unattended=True;warnings_only=True
    prose_repair_system='只修列出错误，输出完整中文原预案，保留原分支概率与交易意图。合法T+1：原有可卖仓可当日卖，新买最早下一交易日。每笔买单一行写代码、五类买型、限价（允许区间）、时段、仓位、卖法；缺项允许代码默认补齐，不因此转人工。各市场分支至少1笔买单，原文明确不买的分支除外。'

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.period=('2026-01-05',self.period[1]);self.daily_warnings={}

    def add_warnings(self,day,messages,stage):
        if not hasattr(self,'daily_warnings'):self.daily_warnings={}
        rows=self.daily_warnings.setdefault(day,[])
        for message in messages:
            row=dict(stage=stage,message=str(message))
            if row not in rows:rows.append(row)
        if rows:atomic_json(self.out/'checks'/f'{day}-warnings.json',dict(day=day,warnings=rows,count=len(rows)))

    def revision_probabilities(self,raw,text):
        try:probability_units(raw['scenarios'],text,source_authoritative=True)
        except ValueError as exc:self.add_warnings(self.active_day,[str(exc)],'probability_text')
        values=[float(b['probability']) for b in raw['scenarios']]
        if min(values)<0 or sum(values)<=0:raise ValueError('Invalid JSON probabilities')
        if abs(sum(values)-100)>1e-8:
            self.add_warnings(self.active_day,['JSON概率归一至100%'],'probability_units')
            for b,v in zip(raw['scenarios'],values):b['probability']=v/sum(values)*100

    def normalize_conversion(self,raw,text,*,revision=False):
        from model_conversion_shape import normalize
        return normalize(raw,text,bold=self.version=='supp9-bold',revision=revision,warn=lambda messages:self.add_warnings(self.active_day,messages,'shape_normalization'))

    def run_session(self,t,day,reader,review):
        self.active_day=day
        return super().run_session(t,day,reader,review)

    def contract_errors(self,text,payload):
        try:prose_scenarios(text);return []
        except ValueError as exc:return [str(exc)]
    def compilation_payload(self,cp,text):
        try:return super().compilation_payload(cp,text)
        except ValueError:
            # Full execution prose is the source of truth; Flash has a larger
            # context than the trader's 15KB fact packet.
            self.add_warnings(self.active_day,['Flash保留完整执行原文；省略非执行上下文'],'conversion_input')
            return {k:v for k,v in cp.items() if k!='上下文'}
    def finish_transcription(self,raw,text,key,payload,cid):return raw
    def configure_payload(self,payload,key,s,day):
        payload=super().configure_payload(payload,key,s,day)
        payload['执行字段就绪'].update(说明='ETF代理；缺全市计数只用题材计数',竞价='原生/开盘代理，见后匹配')
        return payload
    def complete_orders(self,raw,quotes,nav,held):
        return complete_plan(raw,quotes=quotes,equity=nav,total_cap=1.,single_cap=.05,cap_by_symbol={a:.30 for a in held})

    def compile_answer(self,raw,text,key,payload):
        from model_conversion_shape import mutable_branches
        self.active_day=key.get('next_day',payload.get('交易日',getattr(self,'active_day','unknown')))
        raw=self.normalize_conversion(raw,text);self.revision_probabilities(raw,text);raw['fact_claims']=[]
        refs=raw.get('action_sources',[])
        if any(r.get('branch')==0 for r in refs):
            for r in refs:
                if type(r.get('branch')) is int:r['branch']=raw['scenarios'][r['branch']]['id']
        try:sources={b['id']:b['source_text'] for b in prose_scenarios(text)}
        except ValueError as exc:
            self.add_warnings(self.active_day,[str(exc)],'scenario_text');sources={}
        held={l['symbol'] for l in self.s['lots']}
        raw['holding_branches']=[p for p in raw.get('holding_branches') or [] if p.get('symbol') in held]
        for holding in raw['holding_branches']:
            sleeves={l['sleeve'] for l in self.s['lots'] if l['symbol']==holding['symbol']}
            if len(sleeves)==1:holding['sleeve']=next(iter(sleeves))
        covered={(h['symbol'],h.get('sleeve')) for h in raw['holding_branches']}
        for symbol,sleeve in {(l['symbol'],l['sleeve']) for l in self.s['lots']}-covered:
            raw['holding_branches'].append(dict(symbol=symbol,sleeve=sleeve,**{label:dict(recognition=[],invalidations=[],actions=[],uncompiled=True,uncompiled_reason='转写漏持仓三态，原仓保留，不凭空新增买卖') for label in ('expected','better','worse')}))
            self.add_warnings(self.active_day,[symbol+'持仓三态漏转，保留旧仓且不新增订单'],'shape_normalization')
        for branch in mutable_branches(raw):
            for field in ('actions','recognition','invalidations','manual_reference'):branch[field]=branch.get(field) or []
            for action in branch['actions']:
                action['execution']=action.get('execution') or {}
                for field in ('gates','when','valid_when','void_when'):action['execution'][field]=action['execution'].get(field) or []
            for field in ('recognition','invalidations'):
                rows=[]
                for clause in branch[field]:
                    members=list(screenplay.clause_members([clause]))
                    if clause.get('clock_only') or members and all(isinstance(m.get('symbol'),str) and all(p.get('field') and p.get('op') for p in m.get('conditions',[])) for m in members):rows.append(clause)
                    else:branch['manual_reference'].append(dict(transcribed_clause=clause,reason='原文尚非结构化条件',status='仅人工参考'))
                branch[field]=rows
        raw=transform(raw,text,self.input.fact_registry,key,payload,prepare=False)
        allowed=set(key['assets']);themes=set(g['theme'] for g in payload.get('题材',[]))
        refs={(r['branch'],r['index']):r for r in raw.get('action_sources',[])};updated_refs=[]
        for branch in mutable_branches(raw):
            if branch['id'] in sources:branch['source_text']=sources[branch['id']]
            actions=[]
            for old_index,action in enumerate(branch.get('actions',[])):
                symbol=action.get('symbol')
                if action.get('action')=='做T':
                    from trader.t_orders import normalize,install
                    try:install(deepcopy(self.s),'validate-T',key['decision_at'],key['next_day'],normalize(action))
                    except (ValueError,KeyError,TypeError) as exc:
                        rejected=dict(branch=branch['id'],action=action,reason=str(exc),status='void')
                        branch.setdefault('rejected_orders',[]).append(rejected)
                        with (self.out/'order-rejections.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(rejected)+'\n')
                        continue
                if symbol and symbol not in allowed:
                    branch.setdefault('compiler_notes',[]).append(dict(outside_causal_pool=action));continue
                if (branch['id'],old_index) in refs:updated_refs.append(dict(refs[(branch['id'],old_index)],index=len(actions)))
                actions.append(action)
            branch['actions']=actions
            for field in ('recognition','invalidations'):
                compiled,manual=compile_available_clauses(branch.get(field,[]),self.input.fact_registry,allowed,indices=PROXIES,market_ready=payload['执行字段就绪']['市场计数'],text=text,themes=themes)
                branch[field]=compiled;branch.setdefault('manual_reference',[]).extend(manual)
        raw['action_sources']=updated_refs
        quotes={a:dict(self.input.fact_registry[a]) for a in key['candidate_symbols'] if a in self.input.fact_registry}
        # Midline defaults can only use a support supplied in yesterday's input.
        table=payload.get('压力支撑',{})
        for a,q in quotes.items():
            levels=table.get('行',{}).get(a,[])
            if levels:
                values=dict(zip(table.get('level列',[]),levels[0][1:]))
                for field in ('support','support20','low20','box_low'):
                    value=values.get(field)
                    if isinstance(value,list):value=value[0]
                    if isinstance(value,(int,float)) and value>0:q['support']=value;break
            q.setdefault('source_id',a)
        nav=float(self.s.get('last_close_equity',1e7))
        # Model trials retain the 5% single-stock cap; A passes its own 12% cap.
        answer=self.complete_orders(raw,quotes,nav,held)
        answer['constant_fields']=deepcopy(self.input.constants)
        order_sources={(r['branch'],r['index']):r.get('quote','') for r in answer.get('action_sources',[])}
        # The market default compiler does not visit holding-state buy/add
        # actions. Complete those same six fields without adding candidates.
        for branch in mutable_branches(answer):
            if any(branch is b for b in answer['scenarios']) or not any(a.get('action') in ('buy','add') for a in branch['actions']):continue
            for action in branch['actions']:
                if action.get('action') in ('buy','add') and not action.get('target_weight'):action['target_weight']=.1 if self.version=='supp9-bold' else .05
            temporary=dict(branch,id=branch['id'],probability=100,candidates=[a['symbol'] for a in branch['actions'] if a.get('symbol') in quotes])
            if temporary['candidates']:
                completed=complete_plan(dict(scenarios=[temporary]),quotes=quotes,equity=nav,total_cap=answer.get('risk_policy',{}).get('total',1.),single_cap=.1 if self.version=='supp9-bold' else .05,cap_by_symbol={s:.4 if self.version=='supp9-bold' else .3 for s in held})
                branch['actions']=completed['scenarios'][0]['actions']
        for branch in mutable_branches(answer):
            if not any(branch is b for b in answer['scenarios']) and not branch['recognition']:
                branch['manual_reference'].extend(dict(transcribed_action=a,reason='持仓原文条件未结构化') for a in branch['actions'])
                branch['actions']=[];branch.update(uncompiled=True,uncompiled_reason='持仓条件原句保留人工参考，未生成无条件买卖')
            unique=[]
            for action in branch['actions']:
                if action.get('action') not in ('buy','add','做T','hold'):
                    ex=action['execution'];ex['type']='limit'
                    if not ex.get('limit_price'):
                        ex['limit_price']=self.input.fact_registry.get(action.get('symbol'),{}).get('close')
                        action['default_completion']=dict(fields=dict(limit_price='默认补齐：输入昨收元'))
                        self.add_warnings(self.active_day,[str(action.get('symbol'))+'卖单缺限价，以输入昨收默认补齐'],'order_shape')
                    ex['start']=ex.get('start') or '09:30';ex['end']=ex.get('end') or '14:50'
                repeated=any((a.get('symbol'),a.get('sleeve'))==(action.get('symbol'),action.get('sleeve')) for a in unique)
                if repeated:
                    branch['compiler_notes'].append(dict(duplicate_alternative=action,reason='相同分支同股保留首笔；不让重复替代单作废整日'))
                    self.add_warnings(self.active_day,[str(action.get('symbol'))+'同分支重复替代单保留为说明'],'order_shape');continue
                unique.append(action)
            branch['actions']=unique
            if not branch['recognition'] and branch.get('default_no_buy'):
                branch['recognition']=[dict(at='09:30',until='14:50',clock_only=True)]
            kept=[]
            for action_index,action in enumerate(branch['actions']):
                existing={l['sleeve'] for l in self.s['lots'] if l['symbol']==action.get('symbol')}
                if len(existing)==1:action['sleeve']=next(iter(existing))
                action.pop('source_text',None)
                if action.get('action')=='做T':kept.append(action);continue
                cap=(.4 if self.version=='supp9-bold' else .3) if action.get('action') in ('buy','add') else 1.
                value=action.get('target_weight')
                if value is None and action.get('action')=='reduce':
                    value=reduce_target(action,order_sources.get((branch['id'],action_index),''),self.s,self.input.fact_registry,nav)
                    self.add_warnings(self.active_day,[str(action.get('symbol'))+('原文减仓数量/比例换算目标仓位' if value is not None else '减仓缺数量或比例，单笔作废保留原文，不让整日失败')],'order_shape')
                if not isinstance(value,(int,float)) or not __import__('math').isfinite(value):
                    branch.setdefault('rejected_orders',[]).append(dict(action=deepcopy(action),reason='缺可核验的目标仓位',status='void'));continue
                if isinstance(value,(int,float)) and __import__('math').isfinite(value):
                    clamped=min(cap,max(0.,value))
                    if clamped!=value:self.add_warnings(self.active_day,[f'{action.get("symbol")}仓位{value}截到{clamped}'],'order_shape')
                    action['target_weight']=clamped
                allowed={'symbol','sleeve','action','entry_type','target_weight','theme_id','reason','exit_plan','validation','execution','manual_reference','default_completion','deviation_reason','source_refs'}
                extra={k:action.pop(k) for k in list(action) if k not in allowed}
                if extra:branch.setdefault('compiler_notes',[]).append(dict(discarded_action_fields=extra));self.add_warnings(self.active_day,['动作未实现字段保留编译说明'],'order_shape')
                kept.append(action)
            branch['actions']=kept
        return answer

    def conversion_checks(self,text,raw):
        # Defaults are authorized code decisions, not numbers quoted by Pro.
        # Existing prices must still be traceable to the correct original order.
        indexed={(r['branch'],r['index']):r.get('quote','') for r in raw.get('action_sources',[])}
        errors=[]
        global_weights=global_weight_sources(text)
        for branch in screenplay.branches(raw):
            for i,a in enumerate(branch.get('actions',[])):
                if a.get('action') not in ('buy','add','sell','reduce'):continue
                fields=a.get('default_completion',{}).get('fields',{})
                quote=indexed.get((branch['id'],i),'')
                price=a.get('execution',{}).get('limit_price')
                if price and 'limit_price' not in fields:
                    if not quote or quote not in text or not quote_scope_ok(quote,text,branch['id']) or not any(same(price,n) for n in quoted_numbers(quote,'price')):
                        errors.append(f"{branch['id']}/{i}非默认限价没有对应原句")
                if a.get('action') in ('buy','add') and not any(k.startswith('target_weight') for k in fields):
                    import re
                    weights=[float(n)/100 for n in re.findall(r'(\d+(?:\.\d+)?)\s*[%％]',quote)]
                    weights.extend(w['value'] for w in global_weights)
                    if not any(same(a['target_weight'],w) for w in weights):errors.append(f"{branch['id']}/{i}非默认仓位没有对应原句")
        # Keep the existing contradiction checker, disregarding only its old
        # no-default source/5%-stage errors (the checks above replace those).
        try:_,conflicts=check_conversion(text,raw,self.input.fact_registry,allow_manual_reference=True)
        except ValueError as exc:errors.append(str(exc));conflicts=[]
        return errors,conflicts

    def day_open(self,t):
        self.opened_session=t
        return super().day_open(t)

    def skip_session(self,t,day,exc):
        error=dict(day=day,status='skipped_error',error_type=type(exc).__name__,message=str(exc),traceback=traceback.format_exc(),at=datetime.now(TZ).isoformat(),scope='保留已成交及原持仓，撤销未成交当日单；错误不作为模型主动空仓')
        with (self.out/'errors.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(error)+'\n')
        atomic_json(self.out/'checks'/f'{day}-session-error.json',error)
        if self.cm is None:self.open()
        self.current_t=t
        path=self.out/'plans'/f'{day}.json'
        if not path.exists():
            assets=sorted({l['symbol'] for l in self.s['lots']})
            self.plan_key=dict(candidate_symbols=assets,assets={a:a for a in assets},scales={a:1 for a in assets},themes={},source_mode='skipped_error')
            self.model_plan=dict(scenarios=[dict(id='ERROR',probability=100,premise='技术错误，跳过当天',actions=[],recognition=[],invalidations=[],uncompiled=True,uncompiled_reason=str(exc))])
            atomic_json(path,dict(execute_day=day,key=self.plan_key,answer=self.model_plan,error=error))
            self.s['screenplay_branch_state']={};self.s['screenplay_log']=[];self.s['screenplay_versions']=[];self.observed={}
        self.s['exam_session_error']=error
        if getattr(self,'opened_session',None)!=t:
            self.flush(iso(day,'09:14'),'SESSION_ERROR')
            self.day_open(t)
        for order in self.s['orders']:
            if order['status']=='pending':order.update(status='expired',expiry_reason='session_error',last_wait_reason='session_error')
        # Reservations have no ledger fills until their native bar ends.
        self.attempts.clear()
        if day in self.s['close_days']:
            self.reviews[:]=[r for r in self.reviews if r['day']!=day]
            self.flush(iso(day,'15:00'),'CLOSE');return self.last_day_review
        return self.close_day(t)

    def void_order(self,order,at,reason):
        order.update(status='void',reason=reason,last_wait_reason=reason)
        self.attempts.pop(order['id'],None)
        self.transitions.append(dict(order_id=order['id'],at=at,status='void',reason=reason))
        with (self.out/'order-rejections.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(dict(day=at[:10],order_id=order['id'],symbol=order['symbol'],reason=reason))+'\n')

    def start_bar(self,t,side,symbol,bar):
        from training_account import available,finite,reserved_state
        from model_exam_support import staged_size
        day=self.b['days'][t];at=bar['bar_start'].isoformat();j=self.names[symbol];d=self.b['data'];factor=d['factor'][t,j]
        upper=float(d['upper'][t,j]/factor);lower=float(d['lower'][t,j]/factor)
        for order in self.s['orders']:
            if order['status']!='pending' or order['execute_day']!=day or order['symbol']!=symbol:continue
            price=order.get('execution',{}).get('limit_price')
            if price and finite(upper) and finite(lower) and (price>round(upper,2)+.005 or price<round(lower,2)-.005):
                self.void_order(order,at,'limit_outside_daily_band');continue
            if side=='sell' and order['action'] in ('sell','reduce'):
                lots=[l for l in self.s['lots'] if l['symbol']==symbol and l['sleeve']==order['sleeve']]
                sellable=available(lots,day)
                quantity,_=staged_size(self.ledger,reserved_state(self.s,self.attempts),order,price,day) if price else (0,None)
                if lots and (sellable<=0 or quantity>sellable+1e-8):self.void_order(order,at,'T1_or_bonus_not_sellable')
        return super().start_bar(t,side,symbol,bar)

    def _record_close(self,t):
        review=super()._record_close(t);day=self.b['days'][t]
        error=self.s.pop('exam_session_error',None)
        warnings=getattr(self,'daily_warnings',{}).get(day,[])
        review['warnings']=warnings;review['warnings_count']=len(warnings)
        frozen=self.out/'inputs'/f'{day}.json'
        review['input_trims']=json.loads(frozen.read_text('utf8'))['payload'].get('输入裁剪',[]) if frozen.exists() else []
        if error and error['day']==day:review['session_error']=dict(error_type=error['error_type'],message=error['message'])
        path=self.out/'days'/f'{day}.json';row=json.loads(path.read_text('utf8'));row['review']=review
        if error:row['session_error']=error
        atomic_json(path,row)
        if self.reviews and self.reviews[-1]['day']==day:self.reviews[-1].update(review)
        failed=sum(bool(r.get('session_error')) for r in self.reviews)
        atomic_json(self.out/'progress.json',dict(status='running_with_errors' if failed else 'running',through=day,sessions=len(self.equity),successful_sessions=len(self.equity)-failed,failed_sessions=failed,warnings_count=sum(r.get('warnings_count',0) for r in self.reviews),day_warnings_count=len(warnings),equity=self.equity[-1]['equity'],trades=len(self.trades),last_error=error,updated_at=datetime.now(TZ).isoformat()))
        return review

    def checkpoint_performance(self):
        result=super().checkpoint_performance();orders=defaults=filled=failures=0
        for row in self.equity:
            day=row['day'];p=json.loads((self.out/'plans'/f'{day}.json').read_text('utf8'))
            meta=p['answer'].get('default_completion',{});orders+=meta.get('orders',0);defaults+=meta.get('default_orders',0)
            closed=json.loads((self.out/'days'/f'{day}.json').read_text('utf8'));failures+=bool(closed.get('session_error'))
            filled+=closed.get('execution_summary',{}).get('filled_buys',0)
        return dict(result,default_completion_ratio=defaults/orders if orders else 0,default_orders=defaults,default_order_denominator=orders,filled_buys=filled,failed_days=failures,warnings_count=sum(r.get('warnings_count',0) for r in self.reviews))

def run(root=ROOT,*,resume=False,until=None):
    from shutil import copyfile
    root=Path(root)
    for name in ('source-news','inputs','checks','morning'):(root/name).mkdir(parents=True,exist_ok=True)
    for name in ('mx-headlines.json','primary-headlines.json'):
        if not (root/'source-news'/name).exists():copyfile(SIX_ROOT/'source-news'/name,root/'source-news'/name)
    b=named_bundle();cutoff=datetime.now(TZ);account=EightAccount(b,root,cutoff,resume=resume)
    worker_state(root,'running')
    if not (root/'progress.json').exists():atomic_json(root/'progress.json',dict(status='running',sessions=0,failed_sessions=0,warnings_count=0,trades=0,start='2026-01-05'))
    atomic_json(root/'run-config.json',dict(policy=POLICY,repair_policy='owner-20261110-0720',period=account.period,thinking='enabled',max_completion_tokens=PRO_OUTPUT_LIMIT,timeout_seconds=300,pro_rewrites=0,json_attempts=3,prose_validation='warnings',failure_stop=dict(checkpoint_sessions=20,ratio_gt=.10,independent=True),inputs='同源市场；优先裁历史对标/做T/龙虎榜，再减候选，逐日记裁剪',operator_review='仅每20交易日汇总',pid=__import__('os').getpid()))
    try:
        result=account.run_exam(ExamMinutes(b,cutoff),until=until)
        status=result.get('status','complete') if not until else 'bounded_segment_complete'
        atomic_json(root/'progress.json',dict(status=status,result=result,sessions=len(account.equity),failed_sessions=sum(bool(r.get('session_error')) for r in account.reviews),warnings_count=sum(r.get('warnings_count',0) for r in account.reviews),trades=len(account.trades)));worker_state(root,status);return result
    except Exception as exc:
        worker_state(root,'failed',error_type=type(exc).__name__,message=str(exc));raise
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=ROOT);parser.add_argument('--resume-ended-account',action='store_true');parser.add_argument('--until');args=parser.parse_args()
    print(compact(run(args.out,resume=args.resume_ended_account,until=args.until)),flush=True)
