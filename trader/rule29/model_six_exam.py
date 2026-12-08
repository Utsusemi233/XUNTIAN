"""Appendix six: re-transcription gate, 09:25 macro check, continuous full replay."""
from copy import deepcopy
from datetime import datetime,timedelta
from pathlib import Path
import argparse,json,re,sys
import pandas as pd
from functools import lru_cache
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
from model_real_exam import RealAccount,paid,OUT as OLD,compact_input_labels
from model_real_input import RealInput
from model_real_checks import prepare_transcription,check_conversion
from model_exam_input import restore_and_validate
from model_exam_minutes import named_bundle,ExamMinutes,OUT as STOCK_ROOT
from model_market_minutes import MarketMinutes
from model_six_sources import ROOT,PROXIES,DAILY
from observation import atomic_json
from training_account import TZ,iso
from model_exam_support import compact
from trader import screenplay
from model_real_checks import probability_units
from model_execution_stats import execution_summary

PRO='''你是巡天实名回放模拟交易员，只用给定时点事实，不借后来记忆。按形成法一页版自由中文推演，不输出JSON或表格：先昨日对账、谁买谁卖（事实/推测分开），外围→指数量能/银行科技→打法反馈→题材催化与核心，可证伪类比，看多看空各至少2条、立场，2—3个互斥市场剧本（概率100%，前提、认法、动作、失效），每支3—5候选，观察不等于买。各持仓符合/超/不及预期三态。有不确定数据写未知。
买点决定卖点，不设固定亏损线/回撤暂停；出货类不打。单股试错5%；剧本匹配且已有持仓盈利可到15%；主线主升核心跨两日连续验证才30%，写验证依据。同线60%/总100%/无杠杆，2%前五日日均成交额容量，T+1。旧底仓可卖，新买/新增部分最早下个交易日卖。买型仅分歧低吸、尾盘买/低吸套利、主升趋势、打板/接力、中线好价格。具体订单写代码、买型、单一限价、5/15/30%总仓位、时段、可比较认法、撤单条件、卖法；后续原生栏穿过限价一分钱才成交，封死不成交。不凑买单。
价格/昨日MA5/MA10/高度逐股对照输入，计划价明说计划；反馈成功率不是收益，收益正负与结论一致。看空却接力须写具体例外理由。每支≥1真实可执行认法，不能用恒真条件。指数只用ETF代理涨幅（沪深300=510300、创业板=159915），注明ETF代理；点位按昨指数收盘换涨幅。可用：股票价/开高低/昨收/涨幅/量额，价格比昨日MA5/MA10或开盘/昨收，盘中触及涨停，同题材给定名单当前涨停数，至少N只。源缺的全市计数不能作为执行硬条件。今晚未知美股前提留给次日09:25 Flash核对，不能提前认定。控制约2200汉字，持仓三态给具体认法，持有可不下单。'''

COMPILER='''只把原中文推演转成JSON，不新增判断、候选订单或价格。观察不等于买。顶层story:[{fact,inference}],bullish:[至少2条],bearish:[至少2条],stance,scenarios,holding_branches,unmatched:{plan,buy_when},revision_reason,fact_claims:[],action_sources:[],conflict_explanations:[]。
scenarios各{id:S1/S2/S3,probability:原百分数,premise,source_text:原段,candidates:[原3—5代码],recognition:[],invalidations:[],actions:[],manual_reference:[]}。认法数组AND，失效数组OR；AND跨股/OR跨股用组：{at:"09:30",until:"15:00",count_at_least:N,members:[{symbol,conditions:[谓词]}]}。单股{at,until,symbol,conditions:[谓词]}。谓词{field,op,value:数值}或{field,op,value_field:另一字段}（二选一）。op gte/lte/gt/lt/eq。
可用field：price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan/ma5/ma10/upper_limit/lower_limit/at_limit_up/at_limit_down/touched_limit_up。MA是昨日常数，价格比开盘/昨收/MA用value_field；盘中曾触涨停=touched_limit_up eq true，当前封板=at_limit_up eq true。涨幅为小数，5%=.05。指数SH000300/SZ399006为ETF代理，点位可原数给price由代码按昨指数收盘转换gap_pct；或直接gap_pct。全市$market只limit_up_count/limit_down_count，依就绪名单。题材当前涨停数用symbol="$theme:真实题材名",field=theme_limit_up_count，名单限定输入；或用名单成员at_limit_up的至少N只。以上均可编译，不要再标人工！盘口/无数值量能/资金身份等确实无源条件才manual_reference保留原句。
actions对象{symbol,sleeve:原仓或trial,action:buy/add/reduce/sell/hold,entry_type:原五型,target_weight:原总仓小数,theme_id,reason,exit_plan,validation:{basis},execution:{type:limit,start,end,limit_price:原明确单价,when:[仅该股谓词],basis},manual_reference:[]}。跨股条件放branch认法，不错误当成订单股的price。原文没限价的观察股不要造订单。持仓holding_branches:[{symbol,sleeve,expected:{recognition:[],actions:[]},better:{recognition:[],actions:[]},worse:{recognition:[],actions:[]}}]，必须覆盖实际持仓三态。
fact_claims固定[]；原稿事实已由前置代码核输入，本步不重复抄事实副本。每个非hold动作action_sources:{branch:场景ID或sleeve:symbol:expected/better/worse,index:0起,quote:原完整动作段}。看空与动作例外只摘原文conflict_explanations:{symbol,concern_quote,action_quote,explanation_quote}。晚未知外围前提留09:25 Flash核对，不算手工盘中条件；数字/概率照抄。'''

@lru_cache(maxsize=1)
def index_bars():return pd.read_parquet(WORK/'tournament/midline19/bars.parquet')

def context(payload):
    day=payload['交易日'];prior=payload['事实截止收盘'];bars=index_bars()
    refs={s:float(g[g.day<=prior].sort_values('day').iloc[-1].close) for s,g in bars[bars.symbol.isin(PROXIES)].groupby('symbol')}
    averages={s:{'ma5':float(g[g.day<=prior].sort_values('day').tail(5).close.mean()),'ma10':float(g[g.day<=prior].sort_values('day').tail(10).close.mean())} for s,g in bars[bars.symbol.isin(PROXIES)].groupby('symbol')}
    return dict(index_previous=refs,index_ma=averages,proxy=PROXIES,themes={g['theme']:sorted(set([g.get('core'),*g.get('front',[])])-{None}) for g in payload['题材']},label='ETF代理')

def transform(raw,text,registry,key,payload,*,prepare=True):
    ctx=context(payload);raw=deepcopy(raw)
    levels={}
    reference=payload.get('压力支撑',{})
    for symbol,rows in reference.get('行',{}).items():
        levels[symbol]={field:value[0] if isinstance(value,list) else value for field,value in zip(reference['level列'],rows[0][1:])}
    for b in screenplay.branches(raw):
        collections=[b.get(field,[]) for field in ('recognition','invalidations')]
        for action in b.get('actions',[]):
            execution=action.get('execution',{});collections.extend([[p for p in execution.get(field,[]) if isinstance(p,dict) and ('conditions' in p or 'members' in p or 'any_of' in p)] for field in ('gates','when','valid_when','void_when')])
        for clauses in collections:
            clauses=[clauses] if isinstance(clauses,dict) else clauses
            for c in clauses if isinstance(clauses,list) else []:
                if not isinstance(c,dict):continue
                for m in screenplay.clause_members([c]):
                    etf_alias={v:k for k,v in PROXIES.items()}
                    etf_alias.update({v[2:]:k for k,v in PROXIES.items()})
                    m['symbol']=etf_alias.get(m.get('symbol'),m.get('symbol'))
                    if m.get('symbol') in PROXIES:
                        for p in m.get('conditions',[]):
                            ref=p.get('value_field')
                            if p['field'] in ('price','open','high','low') and ref in {'ma5','ma10','previous_close'}|set(levels.get(m['symbol'],{})):
                                p.pop('value_field');p['value']=ctx['index_previous'][m['symbol']] if ref=='previous_close' else ctx['index_ma'][m['symbol']][ref] if ref in ('ma5','ma10') else levels[m['symbol']][ref]
                            if p['field'] in ('price','open','high','low') and isinstance(p.get('value'),(int,float)):
                                p.update(field='gap_pct' if p['field']=='price' else p['field']+'_gap_pct',value=p['value']/ctx['index_previous'][m['symbol']]-1)
                        m['proxy_note']='ETF代理 '+PROXIES[m['symbol']]
    # proxy_note is provenance on clause members, not an order field.
    return prepare_transcription(raw,text,registry,set(key['assets']),indices=PROXIES,market_ready=payload.get('执行字段就绪',{}).get('市场计数',False),themes=set(ctx['themes'])) if prepare else raw

def manual_ratio(answer):
    compiled=0;manual=[]
    for b in screenplay.branches(answer):
        compiled+=len(b.get('recognition',[]))+len(b.get('invalidations',[]))
        for a in b.get('actions',[]):compiled+=len(a.get('execution',{}).get('when',[]))+len(a.get('execution',{}).get('gates',[]))
        notes=list(b.get('manual_reference',[]))
        for a in b.get('actions',[]):notes.extend(a.get('manual_reference',[]))
        for item in notes:
            if isinstance(item,dict):
                if item.get('transcribed_clause') is not None:manual.append(b['id']+':'+compact(item['transcribed_clause']))
                elif item.get('transcribed_action') and re.search(r'买|加仓',item.get('source_quote','')):manual.append(b['id']+':'+compact(item))
            elif re.search(r'价|涨|跌|量|额|封|承接|VWAP|均线|MA\d',item) and not re.search(r'只观察|不等于买|未给.*限价|无.*限价',item):manual.append(b['id']+':'+item)
    manual=list(dict.fromkeys(manual));return dict(compiled=compiled,manual=len(manual),ratio=len(manual)/max(1,compiled+len(manual)),manual_conditions=manual)

def approved_skeleton(raw,approved):
    """Recompile gates while preserving already reviewed decisions and citations."""
    raw=deepcopy(raw)
    for field in ('story','bullish','bearish','stance','unmatched','revision_reason','fact_claims','action_sources','conflict_explanations'):
        if field in approved:raw[field]=deepcopy(approved[field])
    approved_branches={b['id']:b for b in screenplay.branches(approved)}
    branches=[(b['id'],b) for b in raw['scenarios']]
    branches += [(p['sleeve']+':'+p['symbol']+':'+label,p[label]) for p in raw.get('holding_branches',[]) for label in ('expected','better','worse')]
    keep={'symbol','sleeve','action','entry_type','target_weight','theme_id','reason','exit_plan','validation','execution','manual_reference'}
    for identity,b in branches:
        fixed=approved_branches[identity];fresh={a.get('symbol'):a for a in b.get('actions',[])};actions=[]
        if 'probability' in fixed:b['probability']=fixed['probability']
        if 'premise' in fixed:b['premise']=fixed['premise']
        for old in fixed['actions']:
            a={k:deepcopy(v) for k,v in old.items() if k in keep};new=fresh.get(a['symbol'])
            if new:
                a['manual_reference']=new.get('manual_reference',[])
            actions.append(a)
        b['actions']=actions
        if 'candidates' in fixed:b['candidates']=fixed['candidates']
    return raw

class SixInput(RealInput):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs);self.news_days=set()
    def build(self,s,state,nextday,review=None):
        day=self.b['days'][s]
        if day not in self.news_days and not (self.root/'inputs'/(nextday+'.json')).exists():
            from trader.data.kpl.content_features import collect,ROOT as snapshots
            matches=[]
            for path in snapshots.glob('*/kpl_features/*/manifest.json'):
                for entry in json.loads(path.read_text('utf8')).get('entries',[]):
                    if entry.get('kind')=='historical_live_stream' and entry.get('request_params',{}).get('Date')==day:
                        matches.append((path,entry))
            if not matches:
                result=collect(['historical_live_stream'],'','',focus_date=day)
                path=Path(result['path'])/'manifest.json'
                matches=[(path,e) for e in json.loads(path.read_text('utf8'))['entries']]
            known={(r['published_at'],r['title']) for r in self.news}
            for path,entry in matches:
                if entry.get('status')!='nonempty':continue
                raw=path.parent/entry['response_file']
                for row in json.loads(raw.read_text('utf8')).get('List',[]):
                    published=datetime.fromtimestamp(int(row['Time']),TZ)
                    if published.date().isoformat()!=day:raise ValueError('Historical news clock differs from requested date')
                    title=re.split('[。；\n]',row['Comment'])[0];key=(published.isoformat(),title)
                    if key in known:continue
                    self.news.append(dict(title=title,published_at=key[0],source='KPL盘面快讯',raw=str(raw)));known.add(key)
            self.news_days.add(day)
        return super().build(s,state,nextday,review)




class SixAccount(RealAccount):
    input_type=SixInput
    pro_system=PRO;compile_system=COMPILER;version='supp6'
    def __init__(self,b,root,cutoff,*,resume=False):
        super().__init__(b,root,cutoff,resume=resume);self.market=MarketMinutes(b,ROOT/'market');self.daily=pd.read_parquet(DAILY)
    def configure_payload(self,payload,key,s,day):
        self.market.load(s+1);payload['执行字段就绪']['指数']=list(self.market.indices)
        payload['执行字段就绪']['说明']='指数为ETF代理；缺全市计数时用同题材名单计数。'
        self.session_context=context(payload);self.session_payload=payload
        payload['执行代理']=self.session_context
        return payload
    def compile_context(self,payload,key):return dict(上下文=context(payload))
    def revision_input(self,system,payload):return system,payload
    def compile_answer(self,raw,text,key,payload):
        raw=deepcopy(raw);probability_units(raw['scenarios'],text)
        return transform(raw,text,self.input.fact_registry,key,payload)
    def market_events(self,t,at):
        events=self.market.events(t,at)
        # Global counts collected for the pilot remain usable; later missing != zero.
        old=STOCK_ROOT/'counts'/(self.b['days'][t]+'.parquet')
        if not any(e['symbol']=='$market' for e in events) and old.exists():
            f=pd.read_parquet(old);r=f[f.timestamp.eq(pd.Timestamp(at))]
            if len(r):events.append(dict(symbol='$market',day=self.b['days'][t],kind='minute',end_at=at,observed_at=self.cutoff.isoformat(),source='completed_full_market_bars',**{k:int(r.iloc[0][k]) for k in ('limit_up_count','limit_down_count','limit_count_missing')}))
        for e in events:
            if e['symbol'] in PROXIES:e['source']='ETF代理 '+PROXIES[e['symbol']]
        for theme,members in self.session_context['themes'].items():
            seen=[self.observed[s].get('at_limit_up') for s in members if s in self.observed]
            events.append(dict(symbol='$theme:'+theme,day=self.b['days'][t],kind='minute',end_at=at,observed_at=self.cutoff.isoformat(),source='同题材输入名单当前涨停数',theme_limit_up_count=sum(x is True for x in seen),limit_count_missing=len(members)-sum(x is not None for x in seen)))
        return events
    def revision(self,t,at):
        point=at[11:16]
        if point in self.revision_points:return
        self.revision_points.add(point);states=self.s.get('screenplay_branch_state',{})
        if any(states.get(b['id'],{}).get('matched') and not states[b['id']].get('invalid') for b in self.model_plan['scenarios']):return
        obs=self.s.get('screenplay_observations',{})
        payload=dict(at=at,original=[{k:b[k] for k in ('id','probability','premise')} for b in self.model_plan['scenarios']],
            quote_columns=['代码','价','开','昨收','昨MA5','昨MA10','涨停价','当前涨停','曾触板'],
            quotes=[[s,*[r.get(k) for k in ('price','open','previous_close','ma5','ma10','upper_limit','at_limit_up','touched_limit_up')]] for s,r in list(self.observed.items())[:12]],
            context=self.session_context,completed_aux={s:dict(end_at=o['end_at'],facts=o['facts'],source=o['source']) for s,o in obs.items() if s in PROXIES or s.startswith('$theme:') or s=='$market'})
        system='只据当前已完成报价重评原2—3剧本：编号不变、概率和100%，各写前提、此刻起可比较认法和失效。股票昨MA常数/开盘昨收/触板/同题材名单计数、ETF代理涨幅可用。缺源未知；其它人工。候选、仓位、限价、时段、持仓动作全部沿原，不新增动作。自由中文约350字，不要JSON，不从12股推全市场。'
        system,payload=self.revision_input(system,payload)
        identity=self.b['days'][t]+'-'+point.replace(':','')+'-supp6'
        text,record=paid(self.out,identity+'-prose',system,payload,prose=True);self._register_call(identity+'-prose',record)
        system=self.compile_system+' 本轮仅转scenarios的编号/概率/前提/认法/失效/人工项与revision_reason，不生成动作或持仓。“四标的”等代词只对应同一推演输入的报价行，不能从题材名单猜其它证券。已见事实数值不是新的触发阈值；失效段若仅说明当前前提已不成立，保留说明，不得反号或将前提比较误写成失效。只编原明确条件，未知原文人工。'
        supplied=dict(原文=text,同一推演输入=payload,上下文=self.session_context);errors=[]
        for attempt in range(3 if getattr(self,'warnings_only',False) else 2):
            cid=identity+'-convert-context'+('-pro-final' if attempt==2 else '-repair' if attempt else '')
            request=dict(supplied,转写纠错=errors) if errors else supplied
            try:
                raw,record=paid(self.out,cid,system,request,**(dict(model_id='mimo-v2.6-pro') if attempt==2 else {}));self._register_call(cid,record)
                if getattr(self,'warnings_only',False):
                    raw=self.normalize_conversion(raw,text,revision=True);self.revision_probabilities(raw,text)
                else:probability_units(raw['scenarios'],text,source_authoritative=getattr(self,'unattended',False))
                raw=transform(raw,text,self.input.fact_registry,self.plan_key,self.session_payload)
                if {b['id'] for b in raw['scenarios']}!={b['id'] for b in self.model_plan['scenarios']}:raise ValueError('Intraday JSON identities changed')
                break
            except (ValueError,KeyError,TypeError,AttributeError,IndexError,__import__('model_io').ModelOutputError) as exc:errors=[str(exc)]
        else:
            from model_exam_repair import JSONConversionFailure
            raise JSONConversionFailure('盘中Flash两次及Pro一次均失败：'+repr(errors))
        patches={b['id']:b for b in raw['scenarios']};plan=deepcopy(self.model_plan)
        if set(patches)!={b['id'] for b in plan['scenarios']}:raise ValueError('Intraday identities changed')
        for b in plan['scenarios']:
            p=patches[b['id']]
            b.update(probability=p['probability'],premise=p['premise'],invalidations=p.get('invalidations',[]),manual_reference=p.get('manual_reference',[]))
            b.setdefault('compiler_notes',[]).extend(deepcopy(p.get('compiler_notes',[])))
            if p.get('recognition'):b['recognition']=p['recognition']
        screenplay.install_state(self.s,plan,self.b['days'][t],at,identity,{});self.model_plan=plan;self.observe(t,at,[])
    def before_session(self,t):
        at=iso(self.b['days'][t],'09:25');states={}
        for name,f in self.input.background['overseas'].items():
            # Conservative completed-session clock: US previous calendar day, Korea previous day.
            ceiling=(datetime.fromisoformat(at).date()-timedelta(days=1)).isoformat()
            g=f[f.day<=ceiling].sort_values('day').tail(2)
            states[name]=dict(day=str(g.iloc[-1].day),close=float(g.iloc[-1].close),change_pct=float(g.iloc[-1].close/g.iloc[-2].close-1)*100) if len(g)==2 else None
        system='09:25核对隔夜外围前提，仅按已完成收盘数据调整原市场剧本概率，不调用交易员、不新增动作。输出JSON {scenarios:[{id,probability:百分数}],checks:[{id,known:true/false,basis}],reason}。原编号全保留，总100。没有新增或没有足够证据则保留原概率，明确未知；不能从指数收盘猜资金身份。'
        payload=dict(at=at,completed_foreign_sessions=states,original=[{k:b[k] for k in ('id','probability','premise')} for b in self.model_plan['scenarios']])
        errors=[]
        for attempt in range(3 if getattr(self,'warnings_only',False) else 1):
            identity=self.b['days'][t]+'-0925-flash-supp6'+('-pro-final' if attempt==2 else '-repair' if attempt else '')
            try:
                raw,record=paid(self.out,identity,system,dict(payload,转写纠错=errors) if errors else payload,**(dict(model_id='mimo-v2.6-pro') if attempt==2 else {}));self._register_call(identity,record)
                if getattr(self,'warnings_only',False):raw=self.normalize_conversion(raw,'',revision=True)
                probabilities={b['id']:float(b['probability']) for b in raw['scenarios']}
                if set(probabilities)!={b['id'] for b in self.model_plan['scenarios']} or any(v<0 for v in probabilities.values()) or abs(sum(probabilities.values())-100)>1e-8:raise ValueError('09:25 probabilities invalid')
                break
            except (ValueError,KeyError,TypeError,AttributeError,IndexError,__import__('model_io').ModelOutputError) as exc:errors=[str(exc)]
        else:
            from model_exam_repair import JSONConversionFailure
            raise JSONConversionFailure('09:25 JSON转换两次失败：'+repr(errors))
        plan=deepcopy(self.model_plan)
        for b in plan['scenarios']:b['probability']=probabilities[b['id']]
        screenplay.install_state(self.s,plan,self.b['days'][t],at,self.b['days'][t]+'-0925',{});self.model_plan=plan
        atomic_json(self.out/'morning'/f'{self.b["days"][t]}.json',dict(input=payload,response=raw,model=record['model'],thinking=record['thinking']))
    def _record_close(self,t):
        review=super()._record_close(t);day=self.b['days'][t];path=self.out/'days'/(day+'.json');closed=json.loads(path.read_text('utf8'))
        original=json.loads((self.out/'plans'/(day+'.json')).read_text('utf8'))['answer']
        closed['execution_summary']=execution_summary(original,closed['orders']);atomic_json(path,closed);return review
    def checkpoint_performance(self):
        stats=[json.loads((self.out/'days'/(r['day']+'.json')).read_text('utf8'))['execution_summary'] for r in self.equity]
        n=sum(s['planned_buys'] for s in stats);hit=sum(s['triggered_buys'] for s in stats)
        f=self.daily[self.daily.symbol=='SH510300'];first=self.equity[0]['day'];last=self.equity[-1]['day'];base=float(f[f.day==first].iloc[0].prev_close);end=float(f[f.day==last].iloc[0].close)
        peak=base;dd=0.
        for value in f[f.day.ge(first)&f.day.le(last)].sort_values('day').close:peak=max(peak,float(value));dd=max(dd,1-float(value)/peak)
        return dict(trigger_rate=hit/n if n else 0,planned_buys=n,triggered_buys=hit,benchmark_510300=end/base-1,benchmark_max_drawdown=dd,benchmark_scope='510300同期未复权收盘价格收益，不含分红与交易费用；笔数/失败/警告不适用于基准')

def selfcheck():
    root=ROOT/'selfcheck';(root/'plans').mkdir(parents=True,exist_ok=True);results=[]
    for path in sorted((OLD/'plans').glob('2026-01-*.json')):
        old=json.loads(path.read_text('utf8'));day=old['execute_day'];frozen=json.loads((OLD/'inputs'/(day+'.json')).read_text('utf8'));payload=frozen['payload'];payload['执行字段就绪']['指数']=list(PROXIES)
        text=Path(old['narrative_path']).read_text('utf8');key=frozen['key'];positions=payload['持仓成本']['positions'];positions=[dict(zip(positions['columns'],r)) for r in positions['rows']] if isinstance(positions,dict) else positions
        state=dict(lots=[dict(symbol=p['symbol'],sleeve=p['sleeve'],origin=dict(entry_type=p.get('entry_type'),exit_plan=p.get('exit_plan'))) for p in positions])
        errors=[]
        for attempt in range(2):
            cp=dict(原文=text,上下文=context(payload),实际持仓=[{k:p[k] for k in ('symbol','sleeve')} for p in positions])
            if errors:cp['纠正']=errors
            cid=day+'-convert-supp6-'+str(attempt);system=COMPILER
            existing=root/'calls'/(cid+'.json')
            if existing.exists():
                prior=json.loads(existing.read_text('utf8'))
                if prior['payload'].get('原文')!=text or prior['payload'].get('上下文')!=cp['上下文']:raise ValueError('Selfcheck source changed')
                cp=prior['payload'];system=prior['system']
                if prior['status']=='failed' and prior.get('error_type')=='URLError':
                    # Preserve the terminal transport failure; never overwrite its record.
                    cid+='-network-retry-1'
                    cp=dict(cp,纠正=errors+['所有recognition/invalidations（包括持仓三态）必须使用带at/until/symbol/conditions的完整条件对象，不能把field谓词直接放入认法数组。跨股谓词各自写完整symbol。按原文保留AND/OR和观察时段，不能造恒真条件。'])
            raw,record=paid(root,cid,system,cp)
            raw=approved_skeleton(raw,old['answer'])
            answer=transform(raw,text,frozen['sources']['facts'],key,payload)
            errors,conflicts=check_conversion(text,answer,frozen['sources']['facts'],allow_manual_reference=True)
            if conflicts:raise ValueError('Previously approved prose conflict: '+str(conflicts))
            if errors:continue
            try:answer=restore_and_validate(answer,key,state,key['decision_at'],candidate_types=False,allow_uncompiled=True,story_limit=None,partial_conditions=True)
            except (ValueError,KeyError,TypeError) as exc:errors=[str(exc)];continue
            ratio=manual_ratio(answer)
            atomic_json(root/'plans'/(day+'.json'),dict(answer=answer,source_narrative=old['narrative_path'],source_input=str(OLD/'inputs'/(day+'.json')),**ratio));results.append(dict(day=day,**ratio));break
        else:raise ValueError('Five-day transcription gate failed '+day+': '+str(errors))
        print(compact(dict(selfcheck=day,**ratio)),flush=True)
    n=sum(r['compiled']+r['manual'] for r in results);ratio=sum(r['manual'] for r in results)/n
    assert len(results)==5 and ratio<.2
    atomic_json(ROOT/'selfcheck.json',dict(passed=True,days=results,manual_ratio=ratio,denominator='可执行条件条目+去重后人工条件条目；纯观察候选/转写引用注释不算执行条件'))

def run(resume=False):
    if not json.loads((ROOT/'selfcheck.json').read_text('utf8'))['passed']:raise ValueError('Selfcheck required')
    from shutil import copyfile
    (ROOT/'source-news').mkdir(exist_ok=True)
    for name in ('mx-headlines.json','primary-headlines.json'):
        if not (ROOT/'source-news'/name).exists():copyfile(OLD/'source-news'/name,ROOT/'source-news'/name)
    (ROOT/'inputs').mkdir(exist_ok=True);(ROOT/'checks').mkdir(exist_ok=True);(ROOT/'morning').mkdir(exist_ok=True)
    b=named_bundle();a=SixAccount(b,ROOT,datetime.now(TZ),resume=resume)
    try:return a.run_exam(ExamMinutes(b,datetime.now(TZ)),until=None)
    finally:
        if a.cm is not None:a.cm.__exit__(*sys.exc_info());a.cm=None

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--selfcheck',action='store_true');p.add_argument('--prepare-and-run',action='store_true');p.add_argument('--resume-ended-account',action='store_true');args=p.parse_args()
    if args.prepare_and_run:selfcheck();print(compact(run(args.resume_ended_account)));raise SystemExit(0)
    if args.selfcheck:selfcheck()
    else:print(compact(run(args.resume_ended_account)))
