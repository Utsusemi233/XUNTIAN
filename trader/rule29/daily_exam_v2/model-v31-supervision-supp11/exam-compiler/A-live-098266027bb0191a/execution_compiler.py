"""Live A/B execution compiler: one position, pricing and sell-rule source."""
from pathlib import Path
from hashlib import sha256
from copy import deepcopy
import json


def version():
    here=Path(__file__).resolve().parent
    names=('execution_compiler.py','named_screenplay.py','entry_pricing.py','stance_positions.py','sell_by_entry.py','conditions.py','screenplay.py','intraday.py')
    files={n:sha256((here/n).read_bytes()).hexdigest() for n in names if (here/n).exists()}
    return dict(id='A-live-'+sha256(json.dumps(files,sort_keys=True).encode()).hexdigest()[:16],components=files)


def apply(plan,data,*,original_control=False,rule_day=None,check_sells=True,strict=True):
    from . import named_screenplay,stance_positions,entry_pricing,screenplay,sell_by_entry
    economic_day=data['今日事实']['execute_day'];new_exits=(rule_day or economic_day)>=sell_by_entry.FIRST_SESSION
    for branch in screenplay.branches(plan):
        orders=[]
        for action in branch['actions']:
            if action.get('action') in ('buy','add'):
                if branch.get('holding'):continue
                quote=action.get('board_source') or str(action.get('reason',''))+' '+str(action.get('execution',{}).get('basis',''))
                try:
                    if check_sells:
                        if new_exits:sell_by_entry.compile_buy(action,quote)
                        errors=named_screenplay.t1_errors(named_screenplay.dated_exit_text(action.get('exit_plan',''),economic_day),new_exit=True)
                        if errors:raise ValueError(errors[0])
                    stance_positions.board_contract(action,quote,branch.get('premise','')+' '+branch.get('source_text',''))
                except ValueError as exc:
                    if strict:raise
                    plan.setdefault('execution_rejections',[]).append(dict(branch=branch['id'],action=deepcopy(action),reason=str(exc)));continue
                stance_positions.trial(action)
                if original_control:action['target_weight']=.05
            orders.append(action)
        branch['actions']=orders
    if new_exits and check_sells:
        for holding in plan.get('holding_branches',[]):
            position=next((p for p in data['持仓成本']['positions'] if (p['symbol'],p['sleeve'])==(holding['symbol'],holding['sleeve'])),{})
            try:sell_by_entry.holding_checks(holding,position.get('entry_plans',[]))
            except ValueError as exc:
                if strict:raise
                for path in ('expected','better','worse'):
                    part=holding[path];part['actions']=[a for a in part['actions'] if a.get('action') not in ('sell','reduce')]
                plan.setdefault('execution_rejections',[]).append(dict(symbol=holding['symbol'],reason=str(exc)))
    runtime_data=deepcopy(data)
    if rule_day:runtime_data['今日事实']['execute_day']=rule_day
    stance_positions.setup(plan,runtime_data)
    if original_control:plan['position_policy'].update(total=1.,theme=.60,trial=.05,profitable=.15,confirmed_core=.30,control_profile='原版5/15/30%')
    if (rule_day or economic_day)>='2026-11-10':entry_pricing.compile_plan(plan,execute_day=rule_day or economic_day)
    plan['compiler_version']=version()
    plan['compiler_rule_day']=rule_day or economic_day
    return plan
