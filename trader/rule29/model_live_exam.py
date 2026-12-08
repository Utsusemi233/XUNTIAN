"""Current A compiler in B, with independent, versioned replay books."""
from pathlib import Path
from copy import deepcopy
from datetime import datetime,timedelta
import json,sys
from model_environment_exam import ControlledAccount,COMMON_PRO,run as environment_run
from model_seven_next_exam import NextAccount
from model_exam_support import compact
from observation import atomic_json
from trader import execution_compiler,named_screenplay,sell_by_entry,policy29,entry_pricing,stance_positions,screenplay,conditions,intraday


class LiveAccount(ControlledAccount):
    def __init__(self,b,root,cutoff,*,resume=False):
        settings=json.loads((Path(root)/'live-config.json').read_text('utf8'))
        self.live_settings=settings;self.release=execution_compiler.version()
        if self.release['id']!=settings['compiler_version']['id']:raise RuntimeError('Worker did not load its locked examination compiler')
        self.original_control=settings.get('role')=='original'
        data=dict(今日事实=dict(execute_day=settings['rule_day']))
        if not self.original_control:data['懦弱成本']='只用各自已结算账'
        self.pro_system=named_screenplay.author_prompt(data)+'\n'+sell_by_entry.GUIDE+'\n'+COMMON_PRO[COMMON_PRO.rfind('\n若输入有环境官'):]
        if self.original_control:self.pro_system+='\n原版风险对照：新仓5%、盈利15%、主线核心30%，同线60%、总仓100%；执行定价及卖法仍用同一版。'
        super().__init__(b,root,cutoff,resume=resume)
        config=Path(root)/'run-config.json';r=json.loads(config.read_text('utf8')) if config.exists() else {}
        atomic_json(config,dict(r,input_policy='v31-supp10-unbounded',compiler_version=self.release,role=settings['role'],rule_day=settings['rule_day'],pro_system_sha256=__import__('hashlib').sha256(self.pro_system.encode()).hexdigest()))
        progress=Path(root)/'progress.json';p=json.loads(progress.read_text('utf8')) if progress.exists() else {}
        p.update(compiler_version=self.release['id'],exam_compiler_hash=self.release['id'],exam_snapshot_sha256=settings.get('exam_release',{}).get('snapshot_sha256'),compiler_components=self.release['components'],rule_day=settings['rule_day'],role=settings['role'],repeat=settings['repeat'])
        atomic_json(progress,p)

    def finalize_execution(self,answer,key,payload):
        themes=[dict(name=g['theme'],core=[dict(symbol=g['core'])] if g.get('core') else [],front=[dict(symbol=s) for s in g.get('front',[])]) for g in payload.get('题材',[])]
        positions=[]
        for symbol,sleeve in {(l['symbol'],l['sleeve']) for l in self.s['lots']}:
            origins=[dict(l['origin'],basis=l['origin'].get('reason','')) for l in self.s['lots'] if (l['symbol'],l['sleeve'])==(symbol,sleeve)]
            positions.append(dict(symbol=symbol,sleeve=sleeve,entry_plans=origins))
        data=dict(今日事实=dict(execute_day=key['next_day']),前三题材=themes,持仓成本=dict(positions=positions))
        for branch in answer['scenarios']:
            for field in ('premise','source_text'):
                if not isinstance(branch.get(field,''),str):branch[field]=compact(branch[field])
        answer=execution_compiler.apply(answer,data,rule_day=self.live_settings['rule_day'],original_control=self.original_control,strict=False)
        answer['compiler_version']=self.release
        # Shared branch enumeration returns holding views; update owned paths.
        for holding in answer.get('holding_branches',[]):
            for path in ('expected','better','worse'):holding[path]['actions']=[a for a in holding[path]['actions'] if a.get('action') not in ('buy','add')]
        for action in [a for branch in answer['scenarios'] for a in branch['actions']]:
            if action.get('board_class'):
                action['board_phase_at_close']=next((g['state'] for g in payload.get('题材',[]) if g['theme']==action.get('theme_id')),None)
                action['board_core_at_close']=any(g.get('core')==action['symbol'] for g in payload.get('题材',[]))
        if answer.get('execution_rejections'):self.add_warnings(self.active_day,[r['reason'] for r in answer['execution_rejections']],'A_live_sell_checks')
        self.s['policy_version']=policy29.VERSION
        return answer

    def observe(self,t,at,native_rows):
        # B's old +one-tick repricer/add controller is deliberately bypassed.
        # NextAccount -> shared screenplay -> A entry_pricing/stance_positions.
        return NextAccount.observe(self,t,at,native_rows)

    def _record_close(self,t):
        review=super()._record_close(t);path=self.out/'progress.json';p=json.loads(path.read_text('utf8'))
        p.update(compiler_version=self.release['id'],exam_compiler_hash=self.release['id'],exam_snapshot_sha256=self.live_settings.get('exam_release',{}).get('snapshot_sha256'),compiler_components=self.release['components'],rule_day=self.live_settings['rule_day'])
        atomic_json(path,p)
        day=self.out/'days'/f'{self.b["days"][t]}.json';r=json.loads(day.read_text('utf8'));r['compiler_version']=self.release;atomic_json(day,r)
        return review


def run(root,until=None,resume=False):
    return environment_run(root,until,resume,account_type=LiveAccount)
