"""Supplement nine bold account; original worker is never stopped or patched in memory."""
from copy import deepcopy
from pathlib import Path
from datetime import datetime
from hashlib import sha256
import argparse,json,sys,time,math,re
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
from model_io import PRO_OUTPUT_LIMIT
from model_eight_exam import EightAccount,EightInput,ROOT as ORIGINAL,SIX_ROOT,COMPILE8,worker_state
from model_exam_minutes import named_bundle,ExamMinutes
from model_exam_support import compact,position_stage
from model_real_exam import compact_input_labels
from training_account import TZ
from observation import atomic_json
from trader import screenplay,conditions
from trader.plan_defaults import complete_plan,no_buy
from model_nine_comparison import cowardice,compare

ROOT=HERE/'daily_exam_v2/model-v31-real-supp9-bold'
PRO9='''你是巡天实名回放交易员，只用当时事实。按输入形成法用中文自由推演约2200字，不用JSON；讲谁买谁卖，分事实/推测，可证伪类比，多空各≥2条。2–3互斥市场剧本S1/S2/S3，概率和100，前提、真实可编译认法、失效、至少2笔自动单；持仓逐只三态，未匹配写何时买。每笔六项单独一行：代码｜五类买型｜限价或区间｜时段｜仓位｜卖法，另写支撑压力、空间赔率。缺项由代码默认补齐。数字逐股核对；晚未知外围留09:25 Flash。ETF代理：沪深300用510300、创业板用159915，点位按昨收换涨幅。
Owner补充九：立场明确选看空/谨慎/中性/偏多/强多，对应总仓上限20/30/50/80/100%，谨慎偏多按50%。新股试错10%，认法成立且当日已见浮盈加到20%，主线核心连续两日验证加30–40%，同主线≤70%，不杠杆。认法成立必须至少试错，不能临时观望；每支≥2笔自动单，仅本支明确不买或空仓信号例外。踏空和亏钱同样算错，读懦弱成本。模型可按板分类打换手回封板、领头/表率板，仅主升期；出货板不打，写明板类与主升依据。原输入机械对照的打板禁令不适用于你。T+1：原有可卖仓可当日卖，新买最早次交易日。实际撮合仍一分钱越价、封死/容量不足不成交；买点决定卖点，不设固定止损。做T限已有可卖仓，写两腿股数、顺序、各限价时段。'''

def stance_policy(stance):
    if '谨慎' in stance and '偏多' in stance:return dict(version='v31-supp9',stance='谨慎偏多',total=.5)
    for label,total in [('看空',.2),('强多',1.),('偏多',.8),('中性',.5),('谨慎',.3)]:
        if label in stance:return dict(version='v31-supp9',stance=label,total=total)
    return dict(version='v31-supp9',stance='中性（未明确立场默认）',total=.5)

class NineInput(EightInput):
    prompt=PRO9
    input_budget=14500
    def source_after_stop(self,s,state,nextday,review):
        import sqlite3
        from contextlib import closing
        from copy import copy
        from model_exam import BOOK
        from model_exam_support import compact
        # Keep the exact original input factory alive, without restarting its
        # failed account or duplicating the large historical source tables.
        if not hasattr(self,'stopped_input'):
            self.stopped_input=copy(self);self.stopped_input.__class__=EightInput
            self.stopped_input.root=ORIGINAL;self.stopped_input.latest=deepcopy(self.latest)
        with closing(sqlite3.connect((ORIGINAL/'training.sqlite').resolve().as_uri()+'?mode=ro',uri=True)) as db:
            row=db.execute("SELECT state FROM history WHERE id=? AND kind IN ('CLOSE','INIT') ORDER BY seq DESC LIMIT 1",(BOOK,)).fetchone()
        prior=json.loads(row[0]);last=prior['close_days'][-1] if prior['close_days'] else None
        prior_review=json.loads((ORIGINAL/'days'/f'{last}.json').read_text('utf8'))['review'] if last else {}
        producer=EightAccount.__new__(EightAccount);producer.out=ORIGINAL;producer.input=self.stopped_input;producer.s=prior;producer.b=self.b;producer.daily_warnings={}
        from model_market_minutes import MarketMinutes
        producer.market=MarketMinutes(self.b,SIX_ROOT/'market')
        producer.prepare_input(s,nextday,prior_review)
        return self.build(s,state,nextday,review)
    def build(self,s,state,nextday,review=None):
        source=ORIGINAL/'inputs'/f'{nextday}.json'
        # Same frozen market examination; waiting happens inside this worker.
        while not source.exists():
            status=ORIGINAL/'worker-status.json'
            if status.exists():
                worker=json.loads(status.read_text('utf8'))
                if worker['status'] in ('failed','complete','complete_with_errors','stopped_attention'):
                    # Same causal input factory remains available after the
                    # original account stops; use its last committed state.
                    return self.source_after_stop(s,state,nextday,review)
            time.sleep(15)
        frozen=json.loads(source.read_text('utf8'));p=deepcopy(frozen['payload']);key=deepcopy(frozen['key'])
        own,ownkey=super().build(s,state,nextday,review)
        held={l['symbol'] for l in state['lots']};base=set(key['assets'])
        self.fact_registry={**frozen['sources']['facts'],**{a:f for a,f in self.fact_registry.items() if a in held}}
        self.evidence=deepcopy(frozen['sources']);self.evidence['facts']=deepcopy(self.fact_registry)
        self.evidence['comparison_input']=dict(original=str(source),market_payload_sha256=sha256(compact(frozen['payload']).encode()).hexdigest(),scope='市场事实/基准候选/模板复用原版；账户持仓与复盘属于各自因果状态，另加懦弱成本')
        for field in ('持仓成本','昨日对账','做T可卖旧仓'):p[field]=deepcopy(own.get(field,{}))
        # Preserve the original market pool. Add only our actual extra holdings.
        extra=held-base
        if extra:
            for field in ('个股事实','压力支撑','个股属性','龙虎榜','竞价参考'):
                table=own.get(field,{})
                if field not in p:continue
                if isinstance(table.get('行'),list):p[field]['行'].extend(r[:3] if field=='龙虎榜' and len(p[field].get('列',[]))==3 else r for r in table['行'] if r[0] in extra)
                elif isinstance(table.get('行'),dict):p[field]['行'].update({a:r for a,r in table['行'].items() if a in extra})
            p['KPL涨停原因'].extend(r for r in own.get('KPL涨停原因',[]) if r[0] in extra)
            for a in extra:key['assets'][a]=a;key['scales'][a]=1.
            key['candidate_symbols']=list(dict.fromkeys(key['candidate_symbols']+sorted(extra)))
        costs=[float(r.get('cowardice',{}).get('opportunity_yuan',0)) for r in (getattr(self,'account_reviews',[]) or [])]
        if review and 'cowardice' in review and not costs:costs=[float(review['cowardice'].get('opportunity_yuan',0))]
        p['懦弱成本']=f"昨日{costs[-1] if costs else 0:.2f}元；近5日{sum(costs[-5:]):.2f}元（价格机会估计）"
        if len((self.prompt+compact(p)).encode('utf8'))>15000:p=compact_input_labels(p)
        from model_exam_repair import fit_input
        p,key=fit_input(p,key,state,self.prompt)
        return p,key

class NineAccount(EightAccount):
    input_type=NineInput;pro_system=PRO9;version='supp9-bold'
    compile_system=COMPILE8+'\n补充九优先：转写明确stance，看空/谨慎/中性/偏多/强多；新股10%，盈利20%，连续核心30–40%，每分支至少2笔原候选自动买单，缺项仍交默认补齐。打板原句保留板类和主升依据。'
    prose_repair_system=EightAccount.prose_repair_system.replace('至少1笔','至少2笔').replace('保留原分支概率与交易意图','保留原分支概率与交易意图；补充九10/20/30–40%台阶、按立场总仓及同线70%优先')

    def complete_orders(self,raw,quotes,nav,held):
        policy=stance_policy(str(raw.get('stance','')));self.current_risk=policy
        parts=[];summaries=[];new_sources=[]
        indexed={(r['branch'],r['index']):r for r in raw.get('action_sources',[])}
        for branch in raw['scenarios']:
            branch=deepcopy(branch)
            # One trial target per stock. Later entries and alternatives are
            # retained as notes; the observed-profit controller handles adds.
            actions=[];seen=set();sources=[]
            for index,action in enumerate(branch.get('actions',[])):
                symbol=action.get('symbol')
                if action.get('action') in ('buy','add') and symbol in seen:
                    branch.setdefault('compiler_notes',[]).append(dict(merged_same_stock_intent=action,reason='同股一个试错目标；浮盈加仓交已见事实控制器'));continue
                if action.get('action') in ('buy','add'):seen.add(symbol)
                if (branch['id'],index) in indexed:sources.append(dict(indexed[(branch['id'],index)],index=len(actions)))
                actions.append(action)
            branch['actions']=actions;new_sources.extend(sources)
            if '空仓信号' in branch.get('source_text','') and not re.search(r'不是空仓信号|非空仓信号',branch['source_text']):branch['source_text']+='\n动作：不买。'
            candidates=list(dict.fromkeys([a for a in branch.get('candidates',[]) if a in quotes]+list(quotes)))
            branch['candidates']=candidates[:25]
            if not no_buy(branch):
                # Conditional market branches have separate nominal budgets;
                # the shared runtime permits only one active market branch.
                buys={a.get('symbol') for a in branch.get('actions',[]) if a.get('action') in ('buy','add')}
                need=max(2,min(len(candidates),math.ceil(policy['total']/.1)))
                for symbol in candidates:
                    if len(buys)>=need:break
                    if symbol not in buys:branch.setdefault('actions',[]).append(dict(symbol=symbol,action='buy',reason='补充九认法成立必须试错；原输入候选'));buys.add(symbol)
                if len(buys)<2:raise ValueError('原版可交易输入不足两只，不能凭空造股票')
                for a in branch['actions']:
                    if a.get('action') in ('buy','add'):
                        a.setdefault('default_completion',{})
                        a['target_weight']=.1
            one=dict(raw,scenarios=[branch],action_sources=sources);result=complete_plan(one,quotes=quotes,equity=nav,total_cap=policy['total'],single_cap=.4,theme_cap=.7)
            for a in result['scenarios'][0]['actions']:
                if a.get('action') in ('buy','add'):
                    a['default_completion']['fields']['target_weight']='Owner补充九：认法成立先试错10%，浮盈与核心验证后自动加仓'
                    a['default_completion']['label']='默认补齐'
            parts.extend(result['scenarios']);summaries.append(result['default_completion'])
        out=deepcopy(raw);out['scenarios']=parts;out['risk_policy']=policy;out['action_sources']=new_sources
        orders=sum(r['orders'] for r in summaries)
        out['default_completion']=dict(policy='v31-supp8',orders=orders,automatic_orders=sum(r['automatic_orders'] for r in summaries),default_orders=orders,ratio=1. if orders else 0.,nominal_weight=sum(r['nominal_weight'] for r in summaries),total_cap=policy['total'],scope='互斥市场分支分别受立场上限约束；实际持仓用同一账户总上限')
        return out

    def compile_answer(self,raw,text,key,payload):
        out=super().compile_answer(raw,text,key,payload)
        for branch in screenplay.branches(out):
            rejected=[]
            for i,a in enumerate(branch.get('actions',[])):
                if a.get('entry_type')!='打板/接力' or a.get('action') not in ('buy','add'):continue
                passage=branch.get('source_text','')+' '+str(a.get('reason',''))
                theme=a.get('theme_id');rising=any(g['state']=='主升' and (g['theme']==theme or a['symbol'] in [g.get('core'),*g.get('front',[])]) for g in payload.get('题材',[]))
                reason=None
                if not rising or not re.search(r'换手回封|领头|表率',passage):reason='打板只允许已知主升题材的换手回封板或领头/表率板'
                if re.search(r'(?:本股|板类|属于|定为|判为)[^。\n]{0,12}出货板',passage):reason='出货板不得打板'
                if reason:
                    record=dict(branch=branch['id'],action=a,reason=reason,status='void');branch.setdefault('rejected_orders',[]).append(record);rejected.append(i)
                    with (self.out/'order-rejections.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(record)+'\n')
            if rejected:branch['actions']=[a for i,a in enumerate(branch['actions']) if i not in rejected]
        return out

    def plan(self,s,nextday,*,review=None):
        self.input.account_reviews=self.reviews
        result=super().plan(s,nextday,review=review)
        self.open();self.s['exam_risk_policy']=deepcopy(self.model_plan['risk_policy']);self.flush(self.plan_key['decision_at'],'BOLD_RISK_POLICY')
        return result

    def observe(self,t,at,native_rows):
        super().observe(t,at,native_rows);day=self.b['days'][t]
        for o in self.s['orders']:
            if o['status']!='pending' or o['action'] not in ('buy','add') or o.get('bold_priced'):continue
            branch=self.s.get('screenplay_branch_state',{}).get(o.get('screenplay_branch'),{})
            event=self.observed.get(o['symbol'])
            if not branch.get('matched') or branch.get('invalid') or not event or event['end_at']!=at or at[11:16]>='14:59':continue
            o['exam_planned_contract']={k:deepcopy(o[k]) for k in ('symbol','sleeve','action','entry_type','target_weight','execution')}
            price=round(event['price']+.01,2);upper=event.get('upper_limit')
            if upper:price=min(price,upper)
            o['execution'].update(type='limit',limit_price=price,start=at[11:16],end='14:59',when=[],gates=[],valid_when=[],basis='补充九认法成立即试错；已完成原生栏现价加一档，仍须后续栏真实越价')
            o['execution'].pop('limit_price_ref',None);o.update(bold_priced=True,decided_at=at)
            status,reason=conditions.validity(o,conditions.facts(event),state=self.s,at=datetime.fromisoformat(at))
            o['exam_validity_ready']=status=='valid'
            owned=sum(l['quantity'] for l in self.s['lots'] if l['symbol']==o['symbol'] and l['sleeve']==o['sleeve'])
            nav=self.ledger._view(self.s,day)['known_equity']
            if owned*event['price']>=o['target_weight']*nav-.002*nav:o.update(status='no_change',actual_quantity=0,reason='已有持仓达到试错目标，交浮盈阶段验证')
        groups={}
        for lot in self.s['lots']:groups.setdefault((lot['symbol'],lot['sleeve']),[]).append(lot)
        for (symbol,sleeve),lots in groups.items():
            event=self.observed.get(symbol)
            if not event or event['end_at']!=at or at[11:16]>='14:59':continue
            origin=lots[-1]['origin'];branch=next((b['id'] for b in self.model_plan['scenarios'] if symbol in b.get('candidates',[]) and self.s.get('screenplay_branch_state',{}).get(b['id'],{}).get('matched') and not self.s['screenplay_branch_state'][b['id']].get('invalid')),origin.get('screenplay_branch'))
            state=self.s.get('screenplay_branch_state',{}).get(branch,{})
            if not state.get('matched') or state.get('invalid'):continue
            if any(o['status']=='pending' and o['symbol']==symbol and o['action'] in ('buy','add','sell','reduce') for o in self.s['orders']):continue
            self.s['marks'].setdefault(symbol,{}).update(price=event['price'],market_at=at,known_at=at)
            target=.4 if self.s['exam_risk_policy']['total']==1. else .3
            o=deepcopy(origin);o.pop('exam_position_proof',None)
            o.update(action='add',target_weight=target,execute_day=day,decided_at=at,screenplay_branch=branch,validation=dict(basis='同分支认法成立，实际当日浮盈及连续主升核心验证',known_at=at))
            cap,reason=position_stage(self.s,o)
            qty=sum(l['quantity'] for l in lots);nav=self.ledger._view(self.s,day)['known_equity']
            if cap<=.1 or qty*event['price']>=cap*nav-.002*nav:continue
            o.update(id=f'{day}-bold-promote-{symbol}-{cap}',action='add',target_weight=cap,status='pending',budget_equity=nav,exam_validity_ready=True,exam_activation_tracked=True,bold_priced=True,screenplay_id=self.s['screenplay_plan']['id'],decision_id=self.s['screenplay_plan']['id'])
            if any(x['id']==o['id'] for x in self.s['orders']):continue
            o.pop('triggered_at',None);o.pop('filled_at',None);o.pop('actual_quantity',None)
            o['execution']=dict(type='limit',limit_price=min(round(event['price']+.01,2),event.get('upper_limit') or float('inf')),start=at[11:16],end='14:59',when=[],basis=reason)
            self.s['orders'].append(o)

    def _record_close(self,t):
        review=super()._record_close(t);day=self.b['days'][t];path=self.out/'days'/f'{day}.json';closed=json.loads(path.read_text('utf8'))
        plan=json.loads((self.out/'plans'/f'{day}.json').read_text('utf8'))
        cost=cowardice(plan,closed,self.b,t,self.equity[-2]['equity'] if len(self.equity)>1 else 1e7)
        review['cowardice']=cost;closed['cowardice']=cost;closed['review']=review;atomic_json(path,closed)
        self.reviews[-1]['cowardice']=cost
        return review

def run(root=ROOT,*,resume=False):
    from shutil import copyfile
    root=Path(root)
    for folder in ('source-news','inputs','checks','morning'):(root/folder).mkdir(parents=True,exist_ok=True)
    for name in ('mx-headlines.json','primary-headlines.json'):
        if not (root/'source-news'/name).exists():copyfile(ORIGINAL/'source-news'/name,root/'source-news'/name)
    b=named_bundle();cutoff=datetime.now(TZ);account=NineAccount(b,root,cutoff,resume=resume)
    worker_state(root,'running')
    if not (root/'progress.json').exists():atomic_json(root/'progress.json',dict(status='running',sessions=0,failed_sessions=0,warnings_count=0,trades=0,start='2026-01-05'))
    atomic_json(root/'run-config.json',dict(version='胆大版',policy='v31-supp9',repair_policy='owner-20261110-0720',period=account.period,original=str(ORIGINAL),thinking='enabled',max_completion_tokens=PRO_OUTPUT_LIMIT,timeout_seconds=300,pro_rewrites=0,json_attempts=3,prose_validation='warnings',failure_stop=dict(checkpoint_sessions=20,ratio_gt=.10,independent=True),pid=__import__('os').getpid(),matcher='same ModelAccount start_bar/end_bar; same native bars, fees, capacity and T+1',market_input='原版冻结市场输入；各自账户状态及懦弱成本分别记录'))
    try:
        result=account.run_exam(ExamMinutes(b,cutoff))
        result.update(scope='v31补充九胆大版，与原版同源市场输入及同一撮合',mechanical_comparison='胆大版10→20→30–40%，同主线70%，总仓按立场20/30/50/80/100%')
        status=result.get('status','complete');atomic_json(root/'summary.json',result);atomic_json(root/'progress.json',dict(status=status,result=result,sessions=len(account.equity),failed_sessions=sum(bool(r.get('session_error')) for r in account.reviews),warnings_count=sum(r.get('warnings_count',0) for r in account.reviews),trades=len(account.trades)));worker_state(root,status);return result
    except Exception as exc:
        worker_state(root,'failed',error_type=type(exc).__name__,message=str(exc));raise
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',type=Path,default=ROOT);p.add_argument('--resume-ended-account',action='store_true');a=p.parse_args()
    print(compact(run(a.out,resume=a.resume_ended_account)),flush=True)
