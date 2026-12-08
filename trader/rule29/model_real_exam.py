"""Appendix-five named, prose-first five-session execution review; no full-run switch."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import argparse,json,re,sys
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
from model_exam import ModelAccount,BOOK,MAX_OUTPUT
from model_exam_input import restore_and_validate
from model_exam_support import compact
from model_real_input import RealInput,OUT as ORIGINAL_OUT
from model_real_checks import fact_errors,check_conversion,probability_units,prose_scenarios,compile_available_clauses,prepare_transcription
from model_prose_guards import prose_errors
from model_exam_minutes import ExamMinutes,named_bundle
from model_market_minutes import MarketMinutes
from board_rolling import inputs,minutes
from observation import atomic_json
from training_account import TZ,iso
from trader import screenplay

OUT=HERE/'daily_exam_v2/model-v31-real-supp5'
REPAIR_SYSTEM='你是原交易员，仅按原始数值、持仓和校验原因，重写完整中文预案。保留原分析、剧本编号概率、候选、买型、价格、仓位、时段及其它有效决定，不新增行动或借后来信息。只修错误数字/代码、T+1、反馈符号及直接矛盾；新买最早下一交易日卖，旧仓可当日卖。每支保留至少1条原可编译认法，其余人工参考；概率和100。不要复述错句或修改过程，不要JSON。'

PRO_SYSTEM='''你是巡天模拟股票交易员，做实名历史回放。只用所给时点已知事实，不能借后来记忆补走势。先充分推演，再用中文自由写成可供人读的交易剧本，不要JSON、不填数组或表格。
按形成法：今天谁在买卖、为何，区分事实和推测；外围→指数/量能/银行与科技→昨日打法反馈→真实题材与催化/核心，做可证伪的历史类比；看多和看空各至少两条，再下立场；写S1/S2/S3中2—3个剧本，概率合计100%，各写前提、几点看什么认法、动作、仓位、失效。每个剧情提3—5个候选，观察不等于买，不凑买单。持仓每只按符合预期、超预期、不及预期写行动；没有匹配时写出现什么就会买。有昨日客观账先对账，不把认法命中等同故事正确。
买点决定卖点，不设固定亏损线、止损底线或回撤暂停。试错单股5%；剧本匹配且已有持仓盈利才可15%；主线主升核心连续验证才可30%，加仓写验证级别与依据；同线60%、总100%、T+1、无杠杆，单股2%前五日日均成交额容量。出货类不打，封死成交不了，后续原生栏穿过限价一分钱才成交。已知缺项不能编成资金身份。
引用收盘/均线/高度时必须带股票名称和代码，逐项对照输入，不能把别股均线安过来。新设计的触发价明确说计划价，别冒称已有均线。动作若与自己的看空理由矛盾，必须解释为何仍做及什么证据推翻担忧，否则放弃该动作。写候选自己的买型和卖法；真要下单时，用自然语言说清股票、买/加/减/卖、5/15/30%总仓位、观察起止时间、触发比较和限价、撤销条件，不能只有“企稳再说”。买型用分歧低吸、尾盘买/低吸套利、主升趋势、打板/接力、中线好价格之一。没有可量化条件就明确只观察。目标是推演质量，正式答案控制约2000—2800汉字，别重复抄整张数据表。新买的股票最早下一交易日才能卖，走坏也只能次日起卖；当日可撤未成交买单。反馈的溢价/收益正负号与结论逐项一致，涨跌停数/晋级率不是收益。持仓三态各写可比较的成本/MA等输入价格认法；持有可不下单，加减卖需限价与时段。改写只输出完整新预案，不复述错句或修改过程。每支至少一条认法写明可用的股票价量/指数价及涨幅/至少N只/已发生涨跌停数和数值，不要求所有分析都能执行，其它说明仅人工参考。计划单每笔写一个限价，不写区间限价。'''

COMPILE='''只转写Pro完整中文原文，不作交易判断，不添价格、概率或买卖。可用字段名单约束本日源：未就绪的指数/市场原句也只人工参考。只用下列已支持字段，转不了的原句写manual_reference（仅人工参考），不能因此令整个分支失效。每支至少1条可编译认法；没有就报告缺项，不造price>0等恒真条件。
JSON顶层:{story:[{fact,inference}],bullish:[原理由至少2],bearish:[原理由至少2],stance:原立场,scenarios:[],holding_branches:[],unmatched:{plan:原文,buy_when:原文或明确只观察},revision_reason:原文, fact_claims:[],action_sources:[],conflict_explanations:[]}。
scenarios保留原S1/S2/S3编号、概率（百分数合计100）:{id,probability,premise,source_text:完整原段,candidates:原3—5个代码,uncompiled:false,manual_reference:[未编译原句],recognition:[],invalidations:[],actions:[]}。
认法/失效语法：单标的{at:"HH:MM",until:"HH:MM",symbol,conditions:[{field,op,value}]}；至少N只{at,until,count_at_least:整数,members:[{symbol,conditions:[{field,op,value}]}]}。组内证券不能重复；认法数组全中，失效任一中。股票字段仅price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan/at_limit_up/at_limit_down；涨幅小数，是否在涨跌停价用eq true。指数仅SH000300和SZ399006的price/gap_pct；市场symbol="$market"只可用limit_up_count/limit_down_count，指已完成栏中已发生的涨跌停。op为gte/lte/gt/lt/eq。OR可用count_at_least:1，不偷换AND；字段互比、盘口、VWAP、无阈值量能、资金身份、回封时序等写仅人工参考。可编译部分照常执行，失效全为人工参考时允许空数组，不编指数0点。
actions为对象{symbol,sleeve:"trial"或原仓sleeve,action:"buy/add/reduce/sell/hold",entry_type:原五买型,target_weight:原总仓小数,theme_id:原题材,reason:原理由,exit_plan:原卖法,manual_reference:[原未编译条件],validation:{basis:原验证},execution:{type:"limit",start:"HH:MM",end:"HH:MM",limit_price:原单一限价,when:[{field,op,value}],basis:原文}}。只能转原明确买卖，不把观察候选变买单，计划价非均线。新仓5%，加仓仍须原15/30%验证；卖出target_weight=0。只引用属于该剧本的计划单；所有剧本没匹配时的独立计划不编成S4。
holding_branches逐实际持仓{symbol,sleeve,expected:{recognition,actions},better:{recognition,actions},worse:{recognition,actions}}，没有则空；持仓三态逐原文保留，不能猜退出阈值。
fact_claims只摘明确已有个股事实{symbol,field:"close/ma5/ma10/height",value,quote:含股票名的原句}，不能把计划价列作事实。action_sources每个可执行非hold动作给{branch:场景ID或sleeve:symbol:expected/better/worse,index:0起,quote:完整原动作段含股票和仓位/价格/买型归属}。conflict_explanations只摘原文{symbol,concern_quote,action_quote,explanation_quote}，不能替Pro解释矛盾。'''


def compact_input_labels(payload):
    result=deepcopy(payload)
    if '执行可观察范围' in result:result['执行可观察范围']='股票price/open/high/low/previous_close/gap_pct/amount_yuan/volume_shares/at_limit_up/at_limit_down；指数SH000300/SZ399006仅price/gap_pct；至少N只；$market仅limit_up_count/limit_down_count。源缺未知，其余条件人工参考。'
    scope='实名回放；历史值按经济时点截断；事后方法模板仅含通则，无J同期/后续原话、个股案例、考试成绩。'
    if len(result.get('资料范围','').encode('utf8'))>len(scope.encode('utf8')):result['资料范围']=scope
    if result.get('昨日对账',{}).get('fear_scope'):
        result['昨日对账']['fear_scope']='未成交买单至收盘的正向价格机会（含缺源/封板/容量），非可兑现收益。'
    for container,field in ((result,'候选模板'),(result.get('昨日对账',{}),'planned_market_branches')):
        rows=container.get(field)
        if isinstance(rows,list) and rows and all(isinstance(row,dict) and list(row)==list(rows[0]) for row in rows):
            columns=list(rows[0]);table=dict(columns=columns,rows=[[row[column] for column in columns] for row in rows])
            if len(compact(table).encode('utf8'))<len(compact(rows).encode('utf8')):container[field]=table
    seats=result.get('龙虎榜')
    if isinstance(seats,dict) and not seats.get('席位名替换表'):
        encoded=deepcopy(seats);mapping={'@1':'证券股份有限公司','@2':'证券有限责任公司','@3':'证券营业部','@4':'证券有限公司'}
        names=[seat for row in encoded.get('行',[]) if len(row)>3 for seat in row[3]]
        if not any(token in seat[0] for seat in names for token in mapping):
            for seat in names:
                for token,full in mapping.items():seat[0]=seat[0].replace(full,token)
            encoded['席位名替换表']=mapping
            if len(compact(encoded).encode('utf8'))<len(compact(seats).encode('utf8')):result['龙虎榜']=encoded
    return result


def cached_repair_payload(prior,system,supplied):
    if prior.get('status')=='started':raise RuntimeError('Inspect original unresolved repair before changing its request')
    old=prior.get('payload',{})
    economic=lambda p:{k:v for k,v in p.items() if k!='必须修复'}
    if prior.get('status')=='complete' and prior.get('system')==system and economic(old)==economic(supplied) and set(supplied.get('必须修复',[]))<=set(old.get('必须修复',[])):
        return old
    return supplied

def prior_call(root,identity):
    from model_replay_runtime import call_path
    root=Path(root);path=call_path(root,identity)
    if path.exists():return path
    legacy=root/'calls'/(identity+'.json')
    if len(legacy.name)<=255 and legacy.exists():return legacy
    config=root/'reuse-source.json'
    if config.exists():
        source=call_path(Path(json.loads(config.read_text('utf8'))['root']),identity)
        if source.exists():return source
        legacy=source.parent/(identity+'.json')
        if len(legacy.name)<=255 and legacy.exists():return legacy
    return path


def preserved_repair(root,identity,system,supplied):
    previous=prior_call(root,identity)
    if previous.exists():
        prior=json.loads(previous.read_text('utf8'))
        supplied=cached_repair_payload(prior,system,supplied)
        if prior.get('system')!=system or prior.get('payload')!=supplied:
            identity+='-execution-repair'
            selected=prior_call(root,identity)
            if selected.exists():supplied=cached_repair_payload(json.loads(selected.read_text('utf8')),system,supplied)
    return identity,supplied


def paid(root,identity,system,payload,*,prose=False,model_id=None,production=False,_parent=None):
    from model_io import call,ModelOutputError
    from model_replay_runtime import json_value,transient,transport_retry,api_slot,call_path
    payload=json_value(payload)
    path=call_path(root,identity);path.parent.mkdir(exist_ok=True,parents=True)
    model=model_id or ('mimo-v2.6-pro' if prose else 'mimo-v2.6-flash')
    # The trader always thinks. Flash only copies the completed narrative;
    # retain the exact settings of completed legacy transcription records.
    thinking='enabled' if model=='mimo-v2.6-pro' or '-convert-v4-' in identity else 'disabled'
    size=len((system+compact(payload)).encode('utf8'))
    config=Path(root)/'run-config.json'
    unlimited=config.exists() and json.loads(config.read_text('utf8')).get('input_policy')=='v31-supp10-unbounded'
    if size>15000 and prose and not unlimited and not (production and model=='mimo-v2.6-pro'):raise ValueError(f'Input exceeds15KB: {identity}, {size}')
    source=prior_call(root,identity)
    if not path.exists() and source.exists():
        prior=json.loads(source.read_text('utf8'))
        if all(prior.get(k)==v for k,v in dict(system=system,payload=payload,model=model,thinking=thinking).items()):
            atomic_json(path,dict(prior,logical_identity=identity,reused_from=str(source.resolve()),original_call_path=prior.get('original_call_path',str(source.resolve()))))
            if prose and prior.get('status')=='complete':
                folder=Path(root)/'narratives';folder.mkdir(exist_ok=True)
                (folder/(path.stem+'.md')).write_text(prior['response'],'utf8')
    if path.exists():
        r=json.loads(path.read_text('utf8'))
        if production and r.get('status')=='failed' and r.get('error_type')=='InsufficientBalanceError':
            # One new HTTP attempt per scheduled recovery; retain the rejected request.
            archive=path.with_name(f"{path.stem}-402-{datetime.now(TZ):%Y%m%dT%H%M%S%f}.json")
            if any(r.get(k)!=v for k,v in dict(system=system,payload=payload,model=model,thinking=thinking).items()):
                raise ValueError('Original causal input differs: '+identity)
            path.rename(archive)
    if path.exists():
        r=json.loads(path.read_text('utf8'))
        if any(r.get(k)!=v for k,v in dict(system=system,payload=payload,model=model,thinking=thinking).items()):raise ValueError('Original causal input differs: '+identity)
        if r.get('status')=='started' and r.get('worker_pid'):
            from model_replay_supervisor import alive
            if not alive(r['worker_pid'],r.get('started_at')):
                folder=Path(root)/'checks';folder.mkdir(exist_ok=True)
                archive=folder/(path.stem+'-unresolved-original.json')
                if not archive.exists():atomic_json(archive,r)
                r.update(status='interrupted',error_type='WorkerRepairRestart',interrupted_at=datetime.now(TZ).isoformat(),reason='记录所属进程确认退出；原调用用量未知，独立身份接续')
                atomic_json(path,r)
        if r['status']=='failed' and (r.get('retryable') or r.get('error_type') in ('TimeoutError','URLError','ConnectionResetError','IncompleteRead','RemoteDisconnected')):
            # A confirmed transport failure has no accepted answer. Keep its
            # unknown usage and retry the identical request once, separately.
            return paid(root,transport_retry(identity,r),system,payload,prose=prose,model_id=model_id,production=production,_parent=dict(r,path=str(path.resolve())))
        if r['status']=='interrupted' and r.get('error_type')=='WorkerRepairRestart':
            return paid(root,identity+'-worker-repair-retry-1',system,payload,prose=prose,model_id=model_id,production=production,_parent=dict(r,path=str(path.resolve())))
        if r['status']!='complete':raise RuntimeError('Inspect original unresolved call: '+str(path))
        return r['response'],dict(r,call_identity=identity)
    r=dict(status='started',system=system,payload=payload,model=model,thinking=thinking,input_bytes=size,max_completion_tokens=MAX_OUTPUT if model=='mimo-v2.6-pro' else 32768,timeout_seconds=300,reasoning_tokens=None,started_at=datetime.now(TZ).isoformat())
    r.update(logical_identity=identity,original_call_path=(_parent or {}).get('original_call_path',(_parent or {}).get('path',str(path.resolve()))),retry_of=(_parent or {}).get('path'))
    r['guard_run_id']=__import__('os').environ.get('XUNTIAN_REPLAY_RUN_ID')
    r['worker_pid']=__import__('os').getpid()
    atomic_json(path,r)
    try:
        with api_slot() as slot:
            r.update(request_sent_at=datetime.now(TZ).isoformat(),api_slot=slot);atomic_json(path,r)
            answer,usage=call(system,compact(payload),max_tokens=r['max_completion_tokens'],model_id=model,thinking=thinking,timeout=300,json_output=not prose,identity=f'{Path(root).name}/{identity}')
        r.update(status='complete',response=answer,usage=usage,reasoning_tokens=usage.get('completion_tokens_details',{}).get('reasoning_tokens'),finished_at=datetime.now(TZ).isoformat())
    except Exception as exc:
        r.update(status='failed',error_type=type(exc).__name__,retryable=transient(exc),message=str(exc),finished_at=datetime.now(TZ).isoformat())
        if isinstance(exc,ModelOutputError):r.update(details=exc.details,partial_text=exc.partial_text,reasoning_tokens=exc.details.get('usage',{}).get('completion_tokens_details',{}).get('reasoning_tokens'))
        elif getattr(exc,'first_runaway',None):r['details']=dict(first_runaway=exc.first_runaway)
        atomic_json(path,r)
        if transient(exc):return paid(root,transport_retry(identity,r),system,payload,prose=prose,model_id=model_id,production=production,_parent=dict(r,path=str(path.resolve())))
        raise
    atomic_json(path,r)
    if prose:
        folder=Path(root)/'narratives';folder.mkdir(exist_ok=True)
        (folder/(path.stem+'.md')).write_text(answer,'utf8')
    return answer,dict(r,call_identity=identity)


class RealAccount(ModelAccount):
    input_type=RealInput
    prose_repair_system=REPAIR_SYSTEM
    def contract_errors(self,text,payload):return []
    pro_system=PRO_SYSTEM
    compile_system=COMPILE
    version='supp5'
    def configure_payload(self,payload,key,s,day):return payload
    def compile_context(self,payload,key):return {}
    def compilation_payload(self,cp,text):return cp
    def finish_transcription(self,raw,text,key,payload,cid):return raw
    def finalize_execution(self,answer,key,payload):return answer
    def conversion_checks(self,text,raw):
        return check_conversion(text,raw,self.input.fact_registry,allow_manual_reference=True)
    def compile_answer(self,raw,text,key,payload):
        ready=payload['执行字段就绪']
        return prepare_transcription(raw,text,self.input.fact_registry,set(key['assets']),indices=ready['指数'],market_ready=ready['市场计数'])

    def __init__(self,b,root,cutoff,*,resume=False):
        super().__init__(b,root,cutoff,start='2026-01-02',end='2026-11-06',resume=resume,input_factory=lambda b,c:self.input_type(b,c,root))
        self.market=MarketMinutes(b)

    def market_events(self,t,at):return self.market.events(t,at)

    def market_points(self,t):return self.market.points(t)

    def prepare_input(self,s,nextday,review=None,*,freeze=True):
        payload,key=self.input.build(s,self.s,nextday,review);at=key['decision_at']
        from model_exam_minutes import OUT as MARKET_ROOT
        payload['执行字段就绪']=dict(股票分钟=True,指数=[a for a in ('SH000300','SZ399006') if (MARKET_ROOT/'indices'/nextday/(a+'.parquet')).exists()],市场计数=(MARKET_ROOT/'counts'/(nextday+'.parquet')).exists(),说明='指数名单为空时指数条件仅人工参考；每支至少1条来自已就绪字段的认法，不造替代阈值')
        payload=self.configure_payload(payload,key,s,nextday)
        if getattr(self,'warnings_only',False):
            from model_exam_repair import fit_input
            frozen=self.out/'inputs'/f'{nextday}.json'
            if freeze and frozen.exists():
                saved=json.loads(frozen.read_text('utf8'));payload=saved['payload'];key=saved['key'];self.input.evidence=saved['sources'];self.input.fact_registry=saved['sources']['facts']
            payload,key=fit_input(payload,key,self.s,self.pro_system)
            self.input.evidence['input_trims']=payload.get('输入裁剪',[])
            if freeze:atomic_json(self.out/'inputs'/f'{nextday}.json',dict(payload=payload,key=key,sources=self.input.evidence))
            return payload,key
        # Keep every holding and numeric fact. Only optional prose summaries
        # are shortened when the continuous account reaches the 15KB cap.
        for limit in (40,28,20):
            if len((self.pro_system+compact(payload)).encode('utf8'))<=15000:break
            for row in payload.get('KPL涨停原因',[]):row[-1]=str(row[-1])[:limit]
            for row in payload.get('新闻标题',[]):row[-1]=str(row[-1])[:max(40,limit)]
        if len((self.pro_system+compact(payload)).encode('utf8'))>15000:
            positions=payload['持仓成本'].get('positions',[])
            if isinstance(positions,list) and positions:
                columns=list(positions[0]);payload['持仓成本']['positions']=dict(columns=columns,rows=[[p.get(c) for c in columns] for p in positions])
        frozen=self.out/'inputs'/f'{nextday}.json'
        if freeze and frozen.exists():
            saved=json.loads(frozen.read_text('utf8'));payload=saved['payload'];key=saved['key'];at=key['decision_at'];self.input.evidence=saved['sources'];self.input.fact_registry=saved['sources']['facts']
        if len((self.pro_system+compact(payload)).encode('utf8'))>15000:
            if freeze and list((self.out/'calls').glob(nextday+'-*.json')):raise ValueError('Already-submitted input cannot be repacked: '+nextday)
            from shutil import copyfile
            backup=frozen.with_name(nextday+'-unsubmitted-before-pack.json')
            if freeze and not backup.exists():atomic_json(backup,dict(payload=payload,key=key,sources=self.input.evidence))
            payload=compact_input_labels(payload)
            if len((self.pro_system+compact(payload)).encode('utf8'))>15000:
                budget=getattr(self.input,'input_budget',15000)
                if budget>13000:
                    self.input.input_budget=budget-600
                    try:return self.prepare_input(s,nextday,review,freeze=freeze)
                    finally:self.input.input_budget=budget
                raise ValueError('Input still exceeds15KB after packing and reducing candidates: '+nextday)
        if freeze:atomic_json(frozen,dict(payload=payload,key=key,sources=self.input.evidence))
        return payload,key

    def plan(self,s,nextday,*,review=None):
        payload,key=self.prepare_input(s,nextday,review);at=key['decision_at'];errors=[];accepted=None
        for attempt in range(1 if getattr(self,'warnings_only',False) else 2):
            supplied=deepcopy(dict(payload,改写原因=errors)) if errors else payload
            if errors:
                for limit in (40,28,20):
                    if len((self.pro_system+compact(supplied)).encode('utf8'))<=15000:break
                    for row in supplied.get('KPL涨停原因',[]):row[-1]=str(row[-1])[:limit]
                    for row in supplied.get('新闻标题',[]):row[-1]=str(row[-1])[:max(40,limit)]
                if len((self.pro_system+compact(supplied)).encode('utf8'))>15000:supplied=compact_input_labels(supplied)
            identity=f'{nextday}-narrative-{self.version}-{attempt}'
            system=self.pro_system
            if errors:
                supplied=dict(原稿=text,必须修复=[e for e in errors if not e.startswith('只修上述错误')],交易日=payload['交易日'],原始个股事实=payload['个股事实'],持仓成本=payload['持仓成本'],打法反馈=payload['打法反馈'],执行字段就绪=payload['执行字段就绪'])
                system=self.prose_repair_system
                identity,supplied=preserved_repair(self.out,identity,system,supplied)
            text,record=paid(self.out,identity,system,supplied,prose=True);self._register_call(identity,record)
            errors=fact_errors(text,self.input.fact_registry,check_capacity=True)+prose_errors(text,payload,self.s)+self.contract_errors(text,payload)
            if getattr(self,'warnings_only',False):
                self.add_warnings(nextday,errors,'narrative');errors=[]
            if errors:
                atomic_json(self.out/'checks'/f'{identity}.json',dict(fact_errors=errors))
                errors.append('只修上述错误。新买股票最早下一交易日卖；反馈收益的正负号按输入逐项读，不把冲高机会当实际收益。各剧本保留至少1条支持字段的可编译认法，其余写仅人工参考。')
                continue
            conversion_errors=[];conflicts=[]
            for conversion in range(3 if getattr(self,'warnings_only',False) else 2):
                cid=f'{nextday}-convert-{self.version}-{attempt}-{conversion}'
                cp=dict(交易员原文=text,可用字段=payload.get('执行字段就绪'),实际持仓=[dict(symbol=a,sleeve=sleeve) for a,sleeve in sorted({(l['symbol'],l['sleeve']) for l in self.s['lots']})])
                cp.update(self.compile_context(payload,key))
                cp=self.compilation_payload(cp,text)
                if conversion_errors:cp['转写纠错']=conversion_errors
                previous=prior_call(self.out,cid)
                if previous.exists():
                    prior=json.loads(previous.read_text('utf8'))['payload']
                    if all(prior.get(k)==cp.get(k) for k in ('交易员原文','可用字段','实际持仓')):cp=prior
                ready=payload['执行字段就绪']
                try:
                    kwargs=dict(model_id='mimo-v2.6-pro') if conversion==2 else {}
                    raw,converted_record=paid(self.out,cid,self.compile_system,cp,**kwargs);self._register_call(cid,converted_record)
                    raw=self.compile_answer(raw,text,key,payload)
                    conversion_errors,conflicts=self.conversion_checks(text,raw)
                    if getattr(self,'warnings_only',False):
                        self.add_warnings(nextday,conversion_errors+[str(c) for c in conflicts],'transcription');conversion_errors=[];conflicts=[]
                    if conflicts:break
                    if conversion_errors:continue
                    raw=self.finish_transcription(raw,text,key,payload,cid)
                    answer=restore_and_validate(raw,key,self.s,at,candidate_types=False,allow_uncompiled=True,story_limit=None,partial_conditions=True,require_reasons=not getattr(self,'warnings_only',False))
                    if any(not b.get('recognition') for b in answer['scenarios']):raise ValueError('每个剧本至少1条真实可编译认法；不可编译文本仅人工参考，不可伪造恒真条件')
                    for b in answer['scenarios']:
                        for clause in b['recognition']+b.get('invalidations',[]):
                            for member in screenplay.clause_members([clause]):
                                symbol=member['symbol']
                                if symbol in ('SH000300','SZ399006') and symbol not in payload['执行字段就绪']['指数']:raise ValueError('该日指数分钟源未就绪，指数原句仅人工参考；保留股票/组/市场可编译部分')
                                if symbol=='$market' and not payload['执行字段就绪']['市场计数']:raise ValueError('该日市场计数未就绪，原句仅人工参考')
                                if any(p['field'] in ('price','high','low','open') and p['op'] in ('gte','gt') and 'value' in p and p['value']<=0 for p in member['conditions']):raise ValueError('不得用恒真正价格条件提高编译率')
                    answer=self.finalize_execution(answer,key,payload)
                    accepted=(text,identity,record,raw,answer);break
                except (ValueError,KeyError,TypeError,AttributeError,IndexError,__import__('model_io').ModelOutputError) as exc:conversion_errors=[str(exc)]
            atomic_json(self.out/'checks'/f'{identity}.json',dict(fact_errors=errors,conversion_errors=conversion_errors,conflicts=conflicts))
            if accepted:break
            if getattr(self,'warnings_only',False):
                from model_exam_repair import JSONConversionFailure
                raise JSONConversionFailure('Flash两次及Pro一次转换均失败：'+repr(conversion_errors))
            if conflicts:errors=[r['symbol']+':'+r['reason'] for r in conflicts];continue
            if any('每个剧本至少' in reason or 'Each scenario needs3' in reason for reason in conversion_errors):errors=conversion_errors;continue
            raise ValueError('Conversion must preserve prose; inspect original: '+repr(conversion_errors))
        if not accepted:raise ValueError('Prose did not pass the one-rewrite fact/contradiction check: '+repr(errors))
        text,identity,record,raw,answer=accepted
        self.flush(at)
        saved=self.ledger.queue_decision(BOOK,nextday+'-named-plan',at,[],'model-v31-appendix5',diary=text,
            permissions=self.permissions(s+1,[dict(symbol=a) for a in key['candidate_symbols']]),signal_day=self.b['days'][s],execute_day=nextday,
            input_ref=dict(mode='named_retrospective',input_bytes=record['input_bytes'],model=record['model'],narrative=str(self.out/'narratives'/f'{identity}.md')))
        self.open();self.s['last_decision']=saved;self.ledger._set_permissions(self.s,saved['permissions'])
        screenplay.install_state(self.s,answer,nextday,at,nextday+'-named-plan',{})
        self.model_plan=answer;self.plan_key=key;self.revision_points=set();self.observed={};self._core_evidence(s,key);self.s['exam_input_key']=key
        atomic_json(self.out/'plans'/f'{nextday}.json',dict(signal_day=self.b['days'][s],execute_day=nextday,mode=key['source_mode'],payload=payload,answer=answer,key=key,narrative_path=str(self.out/'narratives'/f'{identity}.md')))
        self.plan_history.append(dict(day=nextday,mode=key['source_mode'],plan=answer));self.flush(at,'MODEL_PLAN')

    def revision(self,t,at):
        point=at[11:16]
        if point in self.revision_points:return
        self.revision_points.add(point);states=self.s.get('screenplay_branch_state',{})
        if any(states.get(b['id'],{}).get('matched') and not states.get(b['id'],{}).get('invalid') for b in self.model_plan['scenarios']):return
        rows=[];registry=deepcopy(self.input.fact_registry)
        for a,r in self.observed.items():
            if a not in registry:continue
            registry[a].update({k:round(float(r[k]),2) for k in ('price','open','high','low','previous_close')})
            rows.append([a,registry[a]['name'],*[registry[a][k] for k in ('price','open','high','low')]])
        payload=dict(时刻=point,列=['代码','名称','现价','开盘','截至高','截至低'],行情=rows[:12],原剧本=[dict(id=b['id'],前提=b['premise']) for b in self.model_plan['scenarios']])
        night=json.loads((self.out/'inputs'/f"{self.b['days'][t]}.json").read_text('utf8'))['payload']
        groups=night.get('题材',[]);core=list(dict.fromkeys(a for g in groups for a in [g.get('core'),*g.get('front',[])] if a in self.names))[:8]
        payload.update(原生分钟覆盖=[len(rows),len(self.plan_key['assets'])],技术未编译=[b['id'] for b in self.model_plan['scenarios'] if b.get('uncompiled')],
            题材背景=[[g['theme'],g['state'],g.get('core')] for g in groups],
            已知开盘_列=['代码','名称','今日开盘元','昨日收盘元'],
            已知开盘_09点30=[[a,self.input.fact_registry.get(a,{}).get('name',a),round(float(self.b['data']['open'][t,self.names[a]]/self.b['data']['factor'][t,self.names[a]]),2),self.input.fact_registry.get(a,{}).get('close')] for a in core])
        market_obs=self.s.get('screenplay_observations',{})
        payload['指数与市场已见']={a:market_obs[a] for a in ('SH000300','SZ399006','$market') if a in market_obs}
        system='当前认法尚无完整证据，缺行情不等于市场没走原剧本。只据可见信息自由重评，09:30开盘表不是此刻价；不能以单股推全市场。按原编号写2—3个市场剧本概率、前提、此刻起至少1条可编译的股票/指数价量、至少N只或已发生涨跌停数认法与失效，缺信息明确未知；其它条件仅人工参考。原候选、仓位、限价、持仓动作沿用，不新增动作。写代码、比较数值、起止时刻，概率和100。不得借后来行情，不要JSON，约350字。'
        if len((system+compact(payload)).encode('utf8'))>3000:payload['行情']=rows[:8]
        if len((system+compact(payload)).encode('utf8'))>3000:raise ValueError('Intraday prose input exceeds3KB')
        identity=self.b['days'][t]+'-'+point.replace(':','')+'-v3'
        previous=prior_call(self.out,identity+'-prose')
        if previous.exists():
            prior=json.loads(previous.read_text('utf8'))['payload'];left=deepcopy(payload);right=deepcopy(prior)
            for item in (left,right):
                for observation in item.get('指数与市场已见',{}).values():observation.pop('observed_at',None)
            if left==right:payload=prior  # Reuse the original retrieval clock, never change economic facts/bar ends.
        text,r=paid(self.out,identity+'-prose',system,payload,prose=True);self._register_call(identity+'-prose',r)
        errors=fact_errors(text,registry)
        if errors:raise ValueError('Intraday prose facts differ: '+repr(errors))
        if not self.s['lots'] and all(b.get('uncompiled') and not b['actions'] for b in self.model_plan['scenarios']):
            (self.out/'revisions').mkdir(exist_ok=True)
            try:source=prose_scenarios(text)
            except ValueError as exc:
                atomic_json(self.out/'revisions'/f'{identity}.json',dict(conversion='uncompiled_prose_retained',source_text=text,annotation_error=str(exc),execution='原计划仍技术未编译，不自动下单，场景结构待抽查；不杜撰概率'))
                self.s.setdefault('exam_uncompiled_review_notes',[]).append(dict(at=at,annotation_error=str(exc)))
                return
            revised=deepcopy(self.model_plan);prior={b['id']:b for b in revised['scenarios']};branches=[]
            for row in source:
                b=deepcopy(prior.get(row['id'],{}))
                b.update(id=row['id'],probability=row['probability'],premise=row['premise'],source_text=row['source_text'],source_label=row['source_label'],recognition=[],invalidations=[],actions=[],uncompiled=True)
                b.setdefault('uncompiled_reason','原文重评尚未完整编译，不生成执行条件')
                branches.append(b)
            revised['scenarios']=branches;revised['revision_reason']=text
            atomic_json(self.out/'revisions'/f'{identity}.json',dict(conversion='code_preserves_uncompiled_prose',scenarios=source,reason='原所有分支技术未编译且无持仓；仅更新完整原文与原概率，不猜条件或恢复订单'))
            screenplay.install_state(self.s,revised,self.b['days'][t],at,identity,{})
            self.model_plan=revised
            return
        system='只转原文为JSON：{scenarios:[{id,probability,premise,recognition:[],invalidations:[],manual_reference:[未编译原句]}],revision_reason:原理由}。编号概率原数值照抄。单认法{at:"HH:MM",until:"HH:MM",symbol,conditions:[{field,op,value}]}；至少N只{at,until,count_at_least:N,members:[{symbol,conditions}]}。股票仅price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan/at_limit_up/at_limit_down；指数SH000300/SZ399006仅price/gap_pct；$market仅limit_up_count/limit_down_count。op为gte/lte/gt/lt/eq。其它条件仅人工参考，不据此令全支失效。不新增动作，不杜撰恒真阈值。'
        raw,r=paid(self.out,identity+'-convert',system,dict(原文=text));self._register_call(identity+'-convert',r)
        probability_units(raw['scenarios'],text)
        revised=deepcopy(self.model_plan);patches={b['id']:b for b in raw['scenarios']}
        if set(patches)!={b['id'] for b in revised['scenarios']}:raise ValueError('Revision changed original identities')
        for b in revised['scenarios']:
            patch=patches[b['id']]
            manual=patch.get('manual_reference',[])
            manual=manual if isinstance(manual,list) else [manual]
            for field in ('recognition','invalidations'):
                for clause in patch.get(field,[]):
                    if clause.get('at')=='当前时刻':clause['at']=point
                patch[field],unsupported=compile_available_clauses(patch.get(field,[]),registry,set(self.plan_key['assets']),indices=self.market.indices,market_ready=len(self.market.frame)>0,text=text)
                manual.extend(unsupported)
            source=next(row['source_text'] for row in prose_scenarios(text) if row['id']==b['id'])
            failure=re.search(r'失效[：:](.*)',source)
            if failure and '且' in failure.group(1) and len(patch['invalidations'])>1:
                manual.append(dict(source_quote=failure.group(),status='仅人工参考',reason='转写拆开的失效不能把且改成或'))
                patch['invalidations']=[]
            b.update({k:patch[k] for k in ('probability','premise')})
            if patch.get('recognition'):b['recognition']=patch['recognition']
            b['invalidations']=patch.get('invalidations',[])
            b['manual_reference']=manual
        if abs(sum(b['probability'] for b in revised['scenarios'])-100)>1e-8:raise ValueError('Revision probability sum differs')
        revised['revision_reason']=raw['revision_reason'];screenplay.install_state(self.s,revised,self.b['days'][t],at,identity,{})
        self.model_plan=revised
        self.observe(t,at,[])  # Match a newly installed revision against the completed quotes already visible now.


def five_day_audit(account,reader,paths,result):
    from model_exam_usage import write
    from model_prose_guards import t1_errors,feedback_errors
    from model_exam_minutes import OUT as MARKET_ROOT
    rows=[]
    for narrative in paths:
        path=Path(narrative);day=path.name[:10];plan=json.loads((account.out/'plans'/(day+'.json')).read_text('utf8'))
        frozen=json.loads((account.out/'inputs'/(day+'.json')).read_text('utf8'));text=path.read_text('utf8')
        call=json.loads((account.out/'calls'/(path.stem+'.json')).read_text('utf8'))
        if text!=call['response']:raise ValueError('Narrative differs from original paid response: '+day)
        branches=plan['answer']['scenarios'];closed=json.loads((account.out/'days'/(day+'.json')).read_text('utf8'))
        sources={r['symbol']:r for r in closed['sources']}
        positions=frozen['payload']['持仓成本'].get('positions',[])
        lots=[dict(zip(positions['columns'],row)) for row in positions['rows']] if isinstance(positions,dict) else positions
        rows.append(dict(day=day,narrative=narrative,branches=len(branches),
            compiled=sum(bool(b.get('recognition')) and not b.get('uncompiled') for b in branches),
            every_branch_has_recognition=all(b.get('recognition') for b in branches),
            manual_reference={b['id']:b.get('manual_reference',[]) for b in branches},
            minute_requested=len(sources),minute_readable=sum(r['readable'] for r in sources.values()),
            t1_errors=t1_errors(text,dict(lots=lots)),feedback_errors=feedback_errors(text,frozen['payload']),
            checks=json.loads((account.out/'checks'/(path.stem+'.json')).read_text('utf8')),
            reasoning_tokens=call.get('reasoning_tokens'),input_bytes=call['input_bytes']))
    total=sum(r['branches'] for r in rows);compiled=sum(r['compiled'] for r in rows)
    needed=sum(r['minute_requested'] for r in rows);readable=sum(r['minute_readable'] for r in rows)
    peak=1e7;drawdown=0.
    for row in account.equity:peak=max(peak,row['equity']);drawdown=max(drawdown,1-row['equity']/peak)
    performance=dict(net_return=account.equity[-1]['equity']/1e7-1,max_drawdown=drawdown,trades=len(account.trades))
    cost=write(account.out,account.equity[-1]['day'],5,performance=performance)
    return dict(status='awaiting_owner_claude_review',full_run_authorized=False,
        main_period=['2026-01-02','2026-11-06'],actual_days=[r['day'] for r in account.equity],narratives=paths,
        progress=result,audit=rows,branch_compile_rate=compiled/total,minute_coverage=readable/needed,
        compiled_branches=compiled,total_branches=total,performance=performance,cost=cost,
        annual_minute_coverage=json.loads((MARKET_ROOT/'coverage.json').read_text('utf8')),
        index_source_gap='January SH000300/SZ399006 native minutes unavailable; these clauses remain manual reference, never fabricated quotes')


def run(root=OUT,resume=False):
    root=Path(root)
    from shutil import copyfile
    (root/'source-news').mkdir(parents=True,exist_ok=True)
    for name in ('mx-headlines.json','primary-headlines.json'):
        if not (root/'source-news'/name).exists():copyfile(ORIGINAL_OUT/'source-news'/name,root/'source-news'/name)
    for name in ('inputs','checks'):(root/name).mkdir(parents=True,exist_ok=True)
    b=named_bundle();cutoff=datetime.now(TZ);account=RealAccount(b,root,cutoff,resume=resume)
    reader=ExamMinutes(b,cutoff)
    try:
        result=account.run_exam(reader,until='2026-01-09')
        paths=[json.loads(p.read_text('utf8'))['narrative_path'] for p in sorted((root/'plans').glob('2026-01-*.json'))]
        if result['sessions']!=5 or len(paths)!=5:raise ValueError('Five-session review is incomplete')
        atomic_json(root/'五日待抽查.json',five_day_audit(account,reader,paths,result))
        return dict(result,narratives=paths,status='awaiting_owner_claude_review')
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resume-ended-account',action='store_true');p.add_argument('--out',type=Path,default=OUT);args=p.parse_args()
    print(compact(run(args.out,args.resume_ended_account)))
