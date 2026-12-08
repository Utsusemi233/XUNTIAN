"""v31 supplement ten: two new bold books, identical frozen market and engine.

Existing supp8/supp9 workers are not stopped or modified by this experiment.
"""
from pathlib import Path
from copy import copy,deepcopy
from datetime import datetime
import argparse,hashlib,json,sys,time
if sys.platform=='win32':
    import platform
    platform._wmi=None
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE),str(WORK/'j-brain')]
import pandas as pd
from model_eight_exam import EightAccount,EightInput,worker_state,SIX_ROOT
from model_nine_exam import NineAccount,PRO9
from model_real_exam import paid
from model_exam_minutes import named_bundle,ExamMinutes
from model_conversion_shape import mutable_branches
from model_exam_support import compact
from training_account import TZ
from observation import atomic_json,clean

ROOT=HERE/'daily_exam_v2/model-v31-environment-supp10'

def shared_root(root):
    path=Path(root)/'shared-source.json'
    return Path(json.loads(path.read_text('utf8'))['root']) if path.exists() else Path(root).parent/'shared'
COMMON_PRO=PRO9+'\n若输入有环境官，逐剧本写它的打法前提，不同意须给理由。环境官只选打法，不得给空仓结论；仓位仍按既定立场映射。未提供环境官时独立推演。同一冻结市场候选池；额外旧仓仅供持仓处置，不充当新候选。'
OFFICER='你是环境官，开思考，只用给定经济时点事实。只输出JSON四项：phase:{label,reason}、alignment:{label,reason}、playbooks:[开放打法非空清单]、turn:[具体指标/价位的转向条件]。phase.label逐字用计算器标签；开放打法用五种原买型或做T、领头板、换手回封板。理由区分情绪与指数/赚钱效应，不猜资金身份。不荐股、不改仓位、不输出空仓或清仓。总输出≤1KB，中文约160字，转向条件有指标数值。'
PLAYS={'冰点':['分歧低吸'],'启动':['分歧低吸','主升趋势'],'主升':['打板/接力','分歧低吸','主升趋势'],'高潮':['分歧低吸','尾盘买/低吸套利'],'退潮':['分歧低吸'],'修复':['分歧低吸','尾盘买/低吸套利']}
EXECUTION_FIELDS={'type','start','end','phase','limit_price','limit_price_ref','when','gates','unresolved_text','valid_from','valid_until','basis','valid_when','void_when','limit_range'}
def digest(value):return hashlib.sha256(compact(value).encode('utf8')).hexdigest()


def officer(shared,day,payload,phase,*,wait_for_producer=False):
    root=shared/'environment';path=root/f'{day}.json'
    while wait_for_producer and not path.exists():
        status=shared.parent/'hidden/worker-status.json';status=json.loads(status.read_text('utf8')) if status.exists() else {}
        if status.get('status') in ('failed','stopped_attention','complete','complete_with_errors'):break
        time.sleep(2)
    if path.exists():return json.loads(path.read_text('utf8'))
    (root/'calls').mkdir(parents=True,exist_ok=True);atomic_json(root/'run-config.json',dict(input_policy='v31-supp10-unbounded'))
    excluded={'持仓成本','昨日对账','做T可卖旧仓','认法词典','形成法一页版','候选模板','历史对标'}
    facts={k:v for k,v in payload.items() if k not in excluded}
    facts['情绪周期']={k:phase[k] for k in ('day','phase_label','max_consecutive','first_board','ge2_count','ge3_count','ge5_count','promo_pool','promo_rate','seal_rate','ladder_completeness')}
    raw,record=paid(root,day+'-environment-pro',OFFICER,clean(facts),model_id='mimo-v2.6-pro')
    if not isinstance(raw,dict):raise ValueError('环境官单次输出不是对象，原件保留')
    stage=raw.get('phase') or {};stage=stage if isinstance(stage,dict) else dict(reason=str(stage))
    align=raw.get('alignment') or {};align=align if isinstance(align,dict) else dict(label=str(align))
    plays=[p for p in raw.get('playbooks',[]) if p in ('分歧低吸','尾盘买/低吸套利','主升趋势','打板/接力','中线好价格','做T','领头板','换手回封板')]
    notes=[]
    if not plays:plays=PLAYS[phase['phase_label']];notes.append('按已知阶段默认补开放打法，不给空仓结论')
    turn=raw.get('turn',[]);turn=turn if isinstance(turn,list) else [turn]
    body=dict(phase=dict(label=phase['phase_label'],reason=str(stage.get('reason',''))[:65]),alignment={k:str(align.get(k,''))[:70] for k in ('label','reason')},playbooks=plays,turn=turn)
    import re
    guarded=re.sub(r'(?:不得|不要|不能|不应|不宜|禁止|勿|不)(?:选择|建议|保持|给出)?(?:空仓|清仓)','',compact(body))
    if '空仓' in guarded or '清仓' in guarded:raise ValueError('环境官越权给出仓位结论')
    while len(compact(body).encode('utf8'))>1024 and len(body['turn'])>1:body['turn'].pop();notes.append('1KB保留原转向条件首项')
    if len(compact(body).encode('utf8'))>1024:body['phase']['reason']=body['phase']['reason'][:30];body['alignment']['reason']=body['alignment']['reason'][:30]
    if len(compact(body).encode('utf8'))>1024:raise ValueError('环境官仍超过1KB，未截断价位条件')
    result=dict(day=day,body=body,output_bytes=len(compact(body).encode('utf8')),notes=notes,phase_day=phase['day'],source_market_sha256=digest(payload),call=record.get('call_identity'))
    atomic_json(path,result);return result


class RichInput(EightInput):
    prompt=COMMON_PRO;input_budget=2**30;automatic_trim=True


class ControlledInput(RichInput):
    def build(self,s,state,nextday,review=None):
        shared=shared_root(self.root);path=shared/'inputs'/f'{nextday}.json';visible=self.root.name=='visible'
        while visible and not path.exists():
            status=self.root.parent/'hidden/worker-status.json';status=json.loads(status.read_text('utf8')) if status.exists() else {}
            if status.get('status') in ('failed','stopped_attention','complete','complete_with_errors'):break
            time.sleep(2)
        if not path.exists():
            if not hasattr(self,'common_factory'):
                self.common_factory=copy(self);self.common_factory.__class__=RichInput;self.common_factory.root=shared/'source';self.common_factory.latest=deepcopy(self.latest)
            empty=deepcopy(state);empty.update(cash=1e7,lots=[],marks={},claims={},orders=[])
            common,key=self.common_factory.build(s,empty,nextday,{})
            atomic_json(path,dict(payload=common,key=key,facts=self.common_factory.fact_registry,constants=self.common_factory.constants,sources=self.common_factory.evidence,market_sha256=digest(common)))
        frozen=json.loads(path.read_text('utf8'));payload=deepcopy(frozen['payload']);key=deepcopy(frozen['key'])
        own,_=super().build(s,state,nextday,review);extra={l['symbol'] for l in state['lots']}-set(key['assets']);ownfacts=self.fact_registry;ownconstants=self.constants
        for field in ('持仓成本','昨日对账','做T可卖旧仓'):payload[field]=deepcopy(own.get(field,{}))
        for field in ('个股事实','压力支撑','个股属性','龙虎榜','竞价参考'):
            table=own.get(field,{});target=payload.get(field,{})
            if isinstance(table.get('行'),dict):target['行'].update({a:r for a,r in table['行'].items() if a in extra})
            elif isinstance(table.get('行'),list):target['行'].extend(r for r in table['行'] if r[0] in extra)
        payload['KPL涨停原因'].extend(r for r in own.get('KPL涨停原因',[]) if r[0] in extra)
        for a in extra:key['assets'][a]=a;key['scales'][a]=1.
        self.fact_registry={**frozen['facts'],**{a:r for a,r in ownfacts.items() if a in extra}}
        self.constants={**frozen['constants'],**{a:r for a,r in ownconstants.items() if a in extra}}
        self.evidence=deepcopy(frozen['sources']);self.evidence['facts']=deepcopy(self.fact_registry)
        self.evidence['controlled_market']=dict(path=str(path),sha256=frozen['market_sha256'],candidate_pool=key['candidate_symbols'],inventory_only=sorted(extra))
        costs=[float(r.get('cowardice',{}).get('opportunity_yuan',0)) for r in getattr(self,'account_reviews',[])]
        payload['懦弱成本']=f'昨日{costs[-1] if costs else 0:.2f}元；近5日{sum(costs[-5:]):.2f}元（价格机会估计）'
        phase_source=shared/'phase_by_day.parquet'
        if not phase_source.exists():phase_source=HERE/'style_feedback/market_phase/by_day.parquet'
        phases=pd.read_parquet(phase_source);phase=phases.loc[phases.day.eq(key['day'])].iloc[0].to_dict()
        if pd.isna(phase['phase_label']) or key['day']<'2024-01-01':raise ValueError('环境对照只用训练冻结后的已收盘阶段')
        env=officer(shared,nextday,frozen['payload'],phase,wait_for_producer=visible)
        if visible:payload['环境官']=env['body']
        self.evidence.update(officer_visible=visible,officer_output_ref=str(shared/'environment'/f'{nextday}.json'))
        return payload,key


class ControlledAccount(NineAccount):
    input_type=ControlledInput;pro_system=COMMON_PRO
    def prepare_input(self,s,nextday,review=None,*,freeze=True):
        payload,key=self.input.build(s,self.s,nextday,review);payload['执行字段就绪']=dict(股票分钟=True,指数=[],市场计数=False)
        payload=self.configure_payload(payload,key,s,nextday);path=self.out/'inputs'/f'{nextday}.json'
        if path.exists():
            saved=json.loads(path.read_text('utf8'));payload=saved['payload'];key=saved['key'];self.input.evidence=saved['sources'];self.input.fact_registry=saved['sources']['facts']
        if freeze:atomic_json(path,dict(payload=payload,key=key,sources=self.input.evidence,input_bytes=len((self.pro_system+compact(payload)).encode('utf8'))))
        return payload,key
    def revision_input(self,system,payload):return system,payload
    def compile_answer(self,raw,text,key,payload):
        raw=self.normalize_conversion(raw,text)
        for branch in mutable_branches(raw):
            if branch in raw['scenarios']:
                branch['candidates']=[a for a in branch['candidates'] if a in key['candidate_symbols']]
                branch['actions']=[a for a in branch['actions'] if a.get('symbol') in key['candidate_symbols'] or a.get('action') not in ('buy','add')]
            for action in branch['actions']:
                extra={k:v for k,v in action['execution'].items() if k not in EXECUTION_FIELDS}
                if extra:branch['manual_reference'].append(dict(execution_annotations=extra));self.add_warnings(self.active_day,[str(extra)],'execution_annotations')
                action['execution']={k:v for k,v in action['execution'].items() if k in EXECUTION_FIELDS}
        compiled_key=deepcopy(key);compiled_key['candidate_symbols']=list(dict.fromkeys(key['candidate_symbols']+[l['symbol'] for l in self.s['lots']]))
        return super().compile_answer(raw,text,compiled_key,payload)


def run(root,until=None,resume=False,*,account_type=ControlledAccount):
    from shutil import copyfile
    root=Path(root);shared=shared_root(root)
    for target in (root,shared/'source'):
        for folder in ('source-news','inputs','checks','morning'):(target/folder).mkdir(parents=True,exist_ok=True)
        for name in ('mx-headlines.json','primary-headlines.json'):
            if not (target/'source-news'/name).exists():copyfile(SIX_ROOT/'source-news'/name,target/'source-news'/name)
    (shared/'inputs').mkdir(parents=True,exist_ok=True)
    for source,target in [('by_day.parquet','phase_by_day.parquet'),('thresholds-2021-2023.json','phase_thresholds.json')]:
        if not (shared/target).exists():copyfile(HERE/'style_feedback/market_phase'/source,shared/target)
    atomic_json(root/'run-config.json',dict(protocol='v31-supp10-environment',input_policy='v31-supp10-unbounded',arm=root.name,period=['2026-01-05','2026-11-06'],trader_system_sha256=digest(COMMON_PRO),phase_calibration=str(shared/'phase_thresholds.json'),difference='仅visible多环境官；各自账户沿因果路径',candidate_rule='同一冻结25股市场池，额外持仓仅供库存处置'))
    bundle=named_bundle();cutoff=datetime.now(TZ);account=account_type(bundle,root,cutoff,resume=resume);worker_state(root,'running')
    try:
        result=account.run_exam(ExamMinutes(bundle,cutoff),until=until);atomic_json(root/'summary.json',result);worker_state(root,result.get('status','complete'));return result
    except Exception as exc:worker_state(root,'failed',error_type=type(exc).__name__,message=str(exc));raise
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);parser.add_argument('--until');parser.add_argument('--resume-ended-account',action='store_true');args=parser.parse_args();resume=args.resume_ended_account
    while True:
        try:print(compact(run(args.out,args.until,resume)),flush=True);break
        except RuntimeError as exc:
            if not str(exc).startswith('BaoStock login failed:'):raise
            worker_state(args.out,'waiting_source',reason=str(exc),retry_seconds=300)
            with (args.out/'source-errors.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(dict(at=datetime.now(TZ).isoformat(),error=str(exc),action='等待数据源，保留最后CLOSE与既有调用，不冒充失败交易日'))+'\n')
            time.sleep(300);resume=True
