"""Appendix seven shared inputs; first batch gates the continuous named replay."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import argparse,json,sys,re
import pandas as pd
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
from model_six_exam import SixInput,SixAccount,COMPILER as SIX_COMPILER,PROXIES,ROOT as SIX_ROOT,context,transform
from model_real_checks import probability_units,prose_scenarios
from model_exam_minutes import named_bundle,ExamMinutes
from model_market_minutes import MarketMinutes
from observation import atomic_json
from training_account import TZ
from model_exam_support import compact
from trader.recognition import DICTIONARY
from trader.market_references import bundle_frame,profile,compact_profiles,time_context,reference_curves
from trader.data.sources.local_minutes.index_archive import daily as index_daily
from trader.data.sources.abnormal_moves.adapter import benchmark_for

ROOT=HERE/'daily_exam_v2/model-v31-real-supp7'
PRO='''你是巡天实名回放交易员，只用当时事实。按形成法中文自由推演约2200字，不用JSON；事实/推测分开，给可证伪类比与立场。S1/S2/S3中2—3互斥剧本、概率和100，每支3—5候选且≥1真可编译认法，观察不等于买。认法优先词典、首条尽量竞价，开盘代理等首栏完成才可知；未知外围留09:25 Flash。写时间节奏影响。
每个买点写限价/时段/撤单/买型卖法/第一支撑压力/上涨空间%/赔率；空间<7%或未知写原因。事实逐股核数，计划价注明；看空仍接力写例外。新买5%，已匹配且旧持仓盈利才15%，主线核心跨两日连续验证才30%，加仓写依据；同线60%/总100%/无杠杆；五日均额2%容量；T+1（旧仓可卖、新增次日起）。买型：分歧低吸、尾盘买/低吸套利、主升趋势、打板/接力、中线好价格；出货不打。买点决定卖点，不设固定止损/回撤暂停。后续原生栏越限价一分钱、封死不成交。指数点位按昨指数收盘换涨幅，用510300/159915的涨幅作ETF代理并标明。'''
FORMATION='1讲今日谁买谁卖及为何，汪汪队/机构/量化/游资/融资/抱团/散户/外资的身份分清事实推测。2外围美股费半韩股与明日开盘前提。3指数生死线、量能撑几个题材、护盘到哪。4昨日反核/低吸/打板/追高/首板/尾盘的次日结果，优于情绪标签。5题材强度催化位置资金属性与历史对标，核心和最强股是否还活。6看多看空各≥2条，环境与理由齐才出手。7最多3剧本排概率，各写前提、几点看什么认出、动作、仓位、失效。8持仓逐只写符合/超/不及预期三态。9对不上号如何做，空仓也写出现什么就买。'
COMPILER='''只照原稿转JSON，无新增交易判断。顶层story:[{fact,inference}],bullish/bearish各≥2,stance,scenarios,holding_branches,unmatched:{plan,buy_when},revision_reason,fact_claims:[],action_sources:[],conflict_explanations:[]。
scenarios各{id:S1/S2/S3,probability:原百分数,premise,candidates:[3—5代码],recognition:[],invalidations:[],actions:[],manual_reference:[不可编译原句]}，概率和100。认法数组AND，失效OR；原文任一/或用{any_of:[完整clause,完整clause]}，保留各时段，检查结尾明确逻辑。clause:{at:HH:MM,until:HH:MM,symbol,conditions:[{field,op,value}或{field,op,value_field}],mode:current/ever,duration_minutes:可选整数}；至少N只:{at,until,count_at_least:N,members:[{symbol,conditions}]}。op gte/lte/gt/lt/eq；OR不能误转AND。
动作{symbol,sleeve:trial或原仓,action:buy/add/reduce/sell/hold,entry_type:原五买型,target_weight:权益小数,theme_id,reason,exit_plan,validation:{basis},execution:{type:limit,start,end,limit_price:原单价,when:[],basis},manual_reference:[]}。同股A/B勿混。限价不是额外触发；观察或无单价不造订单；仅S2的单不借S3。holding_branches:[{symbol,sleeve,expected,better,worse}]仅实际持仓，三态各含recognition/actions。action_sources逐非hold单{branch:场景ID或sleeve:symbol:三态,index:0起,quote:完整连续原订单段}。conflict_explanations只摘{symbol,concern_quote,action_quote,explanation_quote}；对不上号用unmatched，不造S4。
字段用输入词典及价量price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan；昨日MA用ma5/ma10/ma20/ma60/ma250。指数ETF观察ID SH000300/SZ399006，点位由代码换涨幅。$market仅就绪的limit_up_count/limit_down_count；$theme:题材名用theme_limit_up_count。涨幅小数，布尔true/false；未知非0，晚未知外围留09:25。
'''+DICTIONARY

class SevenInput(SixInput):
    prompt=PRO
    input_budget=14200
    def additional_context(self,day,decision_at,symbols,state,nextday):return None
    def additional_fields(self,context,symbols):return {}
    def prepare_candidate_payload(self,payload,symbols):return payload
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.indices=index_daily();self.minutes=ExamMinutes(self.b,self.background['cutoff'] if 'cutoff' in self.background else datetime.now(TZ));self.references={};self.constants={}
    def build(self,s,state,nextday,review=None):
        original,key=super().build(s,state,nextday,review);held={l['symbol'] for l in state['lots']}
        priority=list(sorted(held))
        for g in original['题材']:
            if g.get('core'):priority.append(g['core'])
        groups=original['题材']
        for rank in range(max((len(g.get('front',[])) for g in groups),default=0)):
            for g in groups:
                if rank<len(g.get('front',[])):priority.append(g['front'][rank])
        priority.extend(original['个股事实']['成交额前30']);priority=list(dict.fromkeys(a for a in priority if a in key['assets']))
        if len(held)>25:raise ValueError('Holdings exceed25; cannot omit owned inventory')
        self.references={};self.constants={};day=self.b['days'][s]
        for a in priority[:25]:
            b=benchmark_for(a);benchmark=self.indices[self.indices.symbol.eq(b)] if b else None
            self.references[a]=profile(bundle_frame(self.b,s,a),day,symbol=a,name=self.fact_registry[a]['name'],benchmark=benchmark)
            frame,_=self.minutes.read(a,s);prior,_=self.minutes.read(a,s-1);curve,auction=reference_curves(frame,prior)
            self.constants[a]=dict(self.references[a]['constants'],previous_amount_curve=curve,previous_auction=auction,
                yesterday_limit_up=bool(abs(float(self.b['data']['close'][s,self.names[a]])-float(self.b['data']['upper'][s,self.names[a]]))<.005*self.b['data']['factor'][s,self.names[a]]))
        for a in PROXIES:
            self.references[a]=profile(self.indices[self.indices.symbol.eq(a)],day,symbol=a)
            path=SIX_ROOT/'market/indices'/day/(a+'.parquet')
            curve,auction=reference_curves(pd.read_parquet(path) if path.exists() else pd.DataFrame())
            self.constants[a]=dict(previous_amount_curve=curve,previous_auction=auction)
        extra=self.additional_context(day,original['决定时刻'],priority[:25],state,nextday)
        minimum=max(len(held),getattr(self,'minimum_candidates',3))
        for n in range(min(25,len(priority)),minimum-1,-1):
            selected=set(priority[:n]);p=deepcopy(original);k=deepcopy(key)
            p['个股事实']['行']=[r for r in p['个股事实']['行'] if r[0] in selected]
            p['个股事实']['成交额前30观察']=[[r[0],r[6]] for r in original['个股事实']['行'] if r[0] in original['个股事实']['成交额前30']]
            p['个股事实'].pop('成交额前30',None)
            p['KPL涨停原因']=[r for r in p['KPL涨停原因'] if r[0] in selected]
            for row in p['KPL涨停原因']:row[-1]=str(row[-1])[:28]
            for g in p['题材']:
                g['front']=[a for a in g['front'] if a in selected]
                if g.get('core') not in selected:g['core']=None
            p['压力支撑']=compact_profiles({a:r for a,r in self.references.items() if a in selected or a in PROXIES})
            p['竞价参考']=dict(口径='昨日原生09:25或首根完整栏开盘代理；今晨等实际时点可见，不提前填值',
                列=['代码','完成时刻','价','成交额元','昨日比值','标签'],行=[[a,self.constants[a]['previous_auction'].get('clock'),self.constants[a]['previous_auction'].get('price'),self.constants[a]['previous_auction'].get('amount_yuan'),round(self.constants[a]['previous_auction']['previous_ratio'],4) if self.constants[a]['previous_auction'].get('previous_ratio') is not None else None,self.constants[a]['previous_auction'].get('label','缺')] for a in priority[:n]])
            p['时间节奏']=time_context(nextday,self.b['execution_calendar'],p['决定时刻']);p['认法词典']=DICTIONARY
            p['形成法一页版']=FORMATION
            positions=p['持仓成本'].get('positions',[])
            if isinstance(positions,list) and len(positions)>1:
                columns=list(dict.fromkeys(k for row in positions for k in row));p['持仓成本']['positions']=dict(columns=columns,rows=[[r.get(k) for k in columns] for r in positions])
            p.pop('执行可观察范围',None)
            p['资料范围']='经济时点截断；事后取得历史源，不含J当日或后来原话。'
            p['新闻标题']=p['新闻标题'][:3]
            k['assets']={a:a for a in selected};k['scales']={a:1. for a in selected};k['candidate_symbols']=[a for a in (priority[:n] if getattr(self,'automatic_trim',False) else key['candidate_symbols']) if a in selected]
            p=self.prepare_candidate_payload(p,selected);p.update(self.additional_fields(extra,selected))
            if getattr(self,'automatic_trim',False):
                from model_exam_repair import fit_input
                p,k=fit_input(p,k,state,self.prompt,self.input_budget)
                selected=set(k['assets'])
                if len((self.prompt+compact(p)).encode('utf8'))<=self.input_budget:break
            if len((self.prompt+compact(p)).encode('utf8'))>self.input_budget and hasattr(self,'compact_payload'):p=self.compact_payload(p)
            packed_size=len((self.prompt+compact(p)).encode('utf8'))
            if packed_size<=self.input_budget or n==minimum and packed_size<=15000:break
        else:
            if not getattr(self,'automatic_trim',False):raise ValueError(f'All required fields plus holdings exceed input budget: {len((self.prompt+compact(p)).encode("utf8"))}>{self.input_budget} bytes, candidates={minimum}')
        self.constants={a:self.constants[a] for a in selected|set(PROXIES)};self.fact_registry={a:dict(self.fact_registry[a],**self.references[a]['constants']) for a in selected}
        self.evidence.update(facts=self.fact_registry,reference_source=str(Path('D:/ADownload/baidu/价格指数')),auction_source=self.minutes.audit[-n:],reference_method='trader.market_references.profile')
        return p,k

class SevenAccount(SixAccount):
    input_type=SevenInput;version='supp7';pro_system=PRO;compile_system=COMPILER
    prose_repair_system='''只修原稿列出的事实、T+1及执行合同错误，输出完整中文预案，不复述错误或改写过程。保留分析、立场、原剧本编号概率和有效买卖意图。每个市场剧本明确3—5候选（代码+名，观察可不下单），不另造第四分支。原有限价区间请由交易员在原区间内选定一个单价；同一笔只能一个买型、单价、时段，不让Flash或代码代选。核对“事实截止收盘”和“交易日”：输入的次日理论涨跌停就是本预案执行日价，不是再下一天；声称打板限价却取了昨收须按原意修正买型/限价，不冒称昨收为涨停。每买点保留支撑、压力、空间与赔率及不足7%理由；不凑新订单。持仓三态、认法、失效、撤单、T+1、5/15/30%原约束保留。'''
    def contract_errors(self,text,payload):
        errors=[]
        for line in text.splitlines():
            if re.search(r'(?:限价|突破|低吸)[：:\s]*\d+(?:\.\d+)?\s*[-–~～至到]\s*\d+(?:\.\d+)?',line):
                errors.append('执行限价必须由原交易员选定一个单价，不能转写器代选区间端点：'+line[:100])
        return errors
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.market=MarketMinutes(self.b,SIX_ROOT/'market')
    def configure_payload(self,payload,key,s,day):
        payload=super().configure_payload(payload,key,s,day)
        payload.pop('执行代理',None);payload['执行字段就绪']['竞价']='原生竞价或开盘代理，实际可见时刻才匹配'
        return payload
    def compile_answer(self,raw,text,key,payload):
        raw=deepcopy(raw);probability_units(raw['scenarios'],text);raw['fact_claims']=[]
        held={l['symbol'] for l in self.s['lots']};future=[];actual=[]
        for holding in raw.get('holding_branches',[]):
            if isinstance(holding,dict) and holding.get('symbol') in held:actual.append(holding)
            else:future.append(holding)
        raw['holding_branches']=actual
        if future:raw['future_holding_reference']=dict(status='候选若成交后的文字预案，当前未持有不生成持仓订单',rows=future)
        answer=transform(raw,text,self.input.fact_registry,key,payload)
        answer['constant_fields']=deepcopy(self.input.constants)
        return answer
    def compilation_payload(self,cp,text):
        if len((self.compile_system+compact(cp)).encode('utf8'))<=15000:return cp
        # Flash copies execution, while the full Pro analysis remains immutable.
        start=text.index(prose_scenarios(text)[0]['source_text']);lines=text[:start].splitlines();selected=[]
        for i,line in enumerate(lines):
            if re.search('看多|看空|立场',line):
                selected.append(line)
                for following in lines[i+1:]:
                    if not following.strip() or following.lstrip().startswith('#'):break
                    selected.append(following)
        cp=deepcopy(cp);cp['交易员原文']='【分析摘录；市场/持仓/订单执行段完整保留】\n'+'\n'.join(dict.fromkeys(selected))+'\n'+text[start:]
        cp['原文范围']='完整Pro原文另存；此请求仅去重裁剪非执行分析，执行段及数字不裁剪，不能新增判断'
        if len((self.compile_system+compact(cp)).encode('utf8'))>15000:
            # The original four-reason analysis remains in the prose artifact.
            # Flash needs two quoted reasons on each side, not repeated context
            # used only by the code's later ETF conversion.
            brief=[re.split('③',line,maxsplit=1)[0] if re.search('看多|看空',line) and '①' in line and '②' in line else line for line in dict.fromkeys(selected)]
            cp['交易员原文']='【多空摘录；执行段完整】\n'+'\n'.join(brief)+'\n'+text[start:]
            cp.pop('原文范围',None)  # The excerpt marker already carries this scope.
            ctx=cp.get('上下文',{})
            cp['上下文']={k:ctx[k] for k in ('themes',) if k in ctx}
        if len((self.compile_system+compact(cp)).encode('utf8'))>15000:raise ValueError('Full execution transcription still exceeds15KB')
        return cp
    def finish_transcription(self,raw,text,key,payload,cid):
        from hashlib import sha256
        from trader.order_transcription import SYSTEM,apply_orders,contract_alternative
        from model_real_exam import paid
        from trader import screenplay
        refs={(r['branch'],r['index']):r['quote'] for r in raw.get('action_sources',[])}
        result=deepcopy(raw);contracts=[];actions={}
        for branch in screenplay.branches(result):
            for index,action in enumerate(branch.get('actions',[])):
                if action.get('action') in ('hold','做T'):continue
                identity=branch['id']+':'+str(index);source=refs[(branch['id'],index)]
                execution={k:action['execution'][k] for k in ('type','start','end','limit_price')}
                contract=dict(id=identity,source=source,symbol=action['symbol'],action=action['action'],entry_type=action.get('entry_type'),target_weight=action['target_weight'],execution=execution)
                selected=contract_alternative(source,execution)
                if selected!=source:contract['selected_alternative']=selected
                contracts.append(contract);actions[identity]=action
        # Bounded batches preserve complete order passages; no execution text is
        # shortened merely to fit a larger all-day transcription request.
        batches=[];batch=[]
        for contract in contracts:
            if batch and len((SYSTEM+compact(dict(orders=batch+[contract]))).encode('utf8'))>14000:batches.append(batch);batch=[]
            batch.append(contract)
        if batch:batches.append(batch)
        for batch in batches:
            request=dict(orders=batch);identity=payload['交易日']+'-order-conditions-'+sha256((SYSTEM+compact(request)).encode('utf8')).hexdigest()[:16]
            errors=[]
            for attempt in range(2):
                supplied=dict(request,转写纠错=errors) if errors else request
                call_id=identity if not attempt else identity+'-repair'
                response,record=paid(self.out,call_id,SYSTEM,supplied);self._register_call(call_id,record)
                try:replacements=apply_orders(batch,response);break
                except (ValueError,KeyError,TypeError) as exc:errors=[str(exc)]
            else:raise ValueError('逐单执行条件转写失败：'+repr(errors))
            for identity,(execution,manual) in replacements.items():
                actions[identity]['execution']=execution;actions[identity]['manual_reference']=manual
        result=transform(result,text,self.input.fact_registry,key,payload)
        result['constant_fields']=deepcopy(self.input.constants)
        return result
    def revision_input(self,system,payload):
        system='只按此刻已完成事实重评原2—3剧本，S1/S2/S3标题分行、编号不变、概率和100，各写前提/此刻起认法/失效，约350字中文非JSON。候选/仓位/限价/时段/持仓动作全沿原，不新增动作。缺项未知，不从个股推全市。'+DICTIONARY
        observations=self.s.get('screenplay_observations',{})
        held=[l['symbol'] for l in self.s['lots']]
        symbols=list(dict.fromkeys(held+self.plan_key['candidate_symbols']))
        fields=['price','previous_close','ma20','support','resistance','auction_gap_pct','amount_progress_ratio','at_limit_up','resealed']
        auxiliary={s:{k:o['facts'].get(k) for k in ('gap_pct','theme_limit_up_count','limit_count_missing')} for s,o in observations.items() if s in PROXIES or s.startswith('$theme:')}
        p=dict(at=payload['at'],原剧本摘要=[dict(id=b['id'],probability=b['probability'],premise_prefix=(b['premise'] if isinstance(b['premise'],str) else compact(b['premise']))[:30]) for b in payload['original']],列=['代码',*fields],已完成辅助=auxiliary)
        for n in range(min(len(symbols),6),-1,-1):
            p['报价']=[[s,*[observations[s]['facts'].get(k) for k in fields]] for s in symbols[:n] if s in observations]
            if len((system+compact(p)).encode('utf8'))<=3000:break
        else:raise ValueError('Intraday input exceeds3KB')
        return system,p

def run(resume=False):
    if not json.loads((SIX_ROOT/'selfcheck.json').read_text('utf8'))['passed']:raise ValueError('Appendix-six gate missing')
    if not json.loads((ROOT/'first-batch-selfcheck.json').read_text('utf8'))['passed']:raise ValueError('Appendix-seven first batch not checked')
    from shutil import copyfile
    (ROOT/'source-news').mkdir(parents=True,exist_ok=True)
    for name in ('mx-headlines.json','primary-headlines.json'):
        if not (ROOT/'source-news'/name).exists():copyfile(SIX_ROOT/'source-news'/name,ROOT/'source-news'/name)
    for name in ('inputs','checks','morning'):(ROOT/name).mkdir(exist_ok=True)
    b=named_bundle();account=SevenAccount(b,ROOT,datetime.now(TZ),resume=resume)
    try:return account.run_exam(ExamMinutes(b,datetime.now(TZ)),until=None)
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None

def selfcheck():
    import sqlite3
    from model_six_exam import OLD
    (ROOT/'selfcheck-inputs').mkdir(parents=True,exist_ok=True)
    b=named_bundle();reader=SevenInput(b,datetime.now(TZ),ROOT)
    with sqlite3.connect((OLD/'training.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        states=[json.loads(row[0]) for row in db.execute("SELECT state FROM history WHERE kind IN ('INIT','CLOSE') ORDER BY seq")]
    results=[]
    for day in ('2026-01-05','2026-01-06','2026-01-07','2026-01-08','2026-01-09'):
        t=b['days'].index(day);state=next(s for s in reversed(states) if (s['close_days'][-1] if s['close_days'] else '0000')<day)
        old=json.loads((OLD/'inputs'/(day+'.json')).read_text('utf8'))
        payload,key=reader.build(t-1,state,day,old['payload'].get('昨日对账',{}))
        payload['执行字段就绪']=dict(股票分钟=True,指数=list(PROXIES),市场计数=False,说明='ETF代理；原生竞价或开盘代理按可见时点')
        size=len((PRO+compact(payload)).encode('utf8'));assert size<=15000 and len(key['assets'])<=25
        assert set(payload['压力支撑']['行'])==set(key['assets'])|set(PROXIES)
        assert all(a in payload for a in ('认法词典','压力支撑','竞价参考','时间节奏'))
        atomic_json(ROOT/'selfcheck-inputs'/(day+'.json'),dict(payload=payload,key=key,sources=reader.evidence))
        row=dict(day=day,candidates=len(key['assets']),input_bytes=size,holdings=len({l['symbol'] for l in state['lots']}));results.append(row);print(compact(row),flush=True)
    atomic_json(ROOT/'first-batch-selfcheck.json',dict(passed=True,days=results,shared_modules=['trader.recognition','trader.market_references'],source=str(WORK/'trader/data/sources/local_minutes/index-daily-owner-20261108.json')))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--resume-ended-account',action='store_true');p.add_argument('--selfcheck',action='store_true');a=p.parse_args()
    if a.selfcheck:selfcheck()
    else:print(compact(run(a.resume_ended_account)))
