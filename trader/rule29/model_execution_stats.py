"""Derive execution counts from unchanged plans and native-bar order evidence."""
from datetime import datetime
from pathlib import Path
import json,re
from training_account import TZ
from trader import screenplay
from observation import atomic_json


def execution_summary(original,orders):
    window_failures={'event_started_before_order_or_trigger','unresolved_text_condition','outside_order_window','before_order_validity','after_order_validity','different_order_phase'}
    def activated(order):
        if order['status']=='filled':return True
        ex=order['execution']
        if ex.get('unresolved_text'):return False
        day=order.get('execute_day') or order.get('decided_at',order.get('triggered_at',''))[:10]
        deadline=datetime.fromisoformat(day+'T'+ex['end']).replace(tzinfo=TZ) if day else None
        if deadline and order.get('decided_at') and datetime.fromisoformat(order['decided_at'])>deadline:return False
        if order.get('exam_activation_tracked'):return bool(order.get('exam_activated_at'))
        if 'exam_wait_reasons' in order:
            # In older committed records these reasons are written only after
            # passing the native-bar window or by the window checker itself.
            return any(reason not in window_failures for reason in order['exam_wait_reasons'])
        return bool(order.get('triggered_at') and (not deadline or datetime.fromisoformat(order['triggered_at'])<=deadline))
    def contract(a):
        a=a.get('exam_planned_contract',a)
        ex=a.get('execution',{})
        ref=ex.get('limit_price_ref') or a.get('price_trigger',{}).get('reference')
        if not ref and a.get('chase_entry'):ref={'field':'trigger_price','premium':.01,'cap':'upper_limit'}
        price=('deferred',json.dumps(ref,sort_keys=True,ensure_ascii=False)) if ref else ex.get('limit_price')
        return tuple(a.get(k) for k in ('symbol','sleeve','action','entry_type','target_weight'))+(ex.get('start'),ex.get('end'),price)
    planned={};manual=set()
    for b in screenplay.branches(original):
        for a in b['actions']:
            if a['action'] in ('buy','add'):planned[(b['id'],contract(a))]=a
        for note in b.get('manual_reference',[]):
            if isinstance(note,dict) and note.get('transcribed_action',{}).get('action') in ('buy','add') and note.get('source_quote') and not re.search('只观察|不等于买',note['source_quote']):manual.add((b['id'],contract(note['transcribed_action'])))
    categories={'条件未到':0,'仅人工参考':len(manual),'封死':0,'容量不够':0};triggered=filled=0;details=[]
    for (branch,key),a in planned.items():
        matching=[o for o in orders if o.get('screenplay_branch')==branch and contract(o)==key]
        hit=any(activated(o) for o in matching)
        done=any(o['status']=='filled' for o in matching);triggered+=bool(hit);filled+=done;reason=None
        if not done:
            evidence=' '.join(str(o.get('exam_wait_reasons',[]))+' '+str(o.get('last_wait_reason',''))+' '+str(o.get('reject_reason','')) for o in matching)
            reason='容量不够' if re.search('capacity|volume|容量',evidence) else '封死' if re.search('locked|sealed|封死|一字',evidence) else '仅人工参考' if a.get('execution',{}).get('unresolved_text') or a.get('manual_reference') and not matching else '条件未到'
            categories[reason]+=1
        details.append(dict(branch=branch,symbol=a['symbol'],entry_type=a.get('entry_type'),start=a['execution']['start'],end=a['execution']['end'],limit_price=a['execution']['limit_price'],planned=True,triggered=bool(hit),filled=bool(done),unfilled_reason=reason))
    n=len(planned)+len(manual);assert sum(categories.values())+filled==n
    return dict(planned_buys=n,triggered_buys=int(triggered),filled_buys=int(filled),trigger_rate=triggered/n if n else 0,unfilled=categories,details=details,
        trigger_definition='在有效时段且硬条件齐备进入原生栏撮合；过期或仅人工参考不计。')


def refresh(root,through=None):
    """Rebuild derived daily fields; never change orders, trades or the ledger."""
    root=Path(root);results=[]
    for path in sorted((root/'days').glob('????-??-??.json')):
        if through and path.stem>through:continue
        plan_path=root/'plans'/path.name
        if not plan_path.exists():continue
        plan=json.loads(plan_path.read_text('utf8')).get('answer',{})
        if not plan.get('scenarios'):continue
        row=json.loads(path.read_text('utf8'))
        summary=execution_summary(plan,row['orders'])
        if row.get('execution_summary')!=summary:
            row['execution_summary']=summary;atomic_json(path,row)
        results.append((path.stem,summary))
    return results
