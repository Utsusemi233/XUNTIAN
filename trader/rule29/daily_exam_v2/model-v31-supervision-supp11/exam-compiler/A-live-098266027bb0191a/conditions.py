"""Executable dated order conditions shared by plans and the intraday matcher."""
from datetime import datetime, time
import copy
import math

from .rule29 import BUY_TYPES, Parameters, exit_contract
from .recognition import FIELDS as RECOGNITION_FIELDS,PRICE_FIELDS as REFERENCE_PRICES

ENTRY_TYPES=dict(zip(('尾盘买/低吸套利','分歧低吸','主升趋势','打板/接力','中线好价格'),BUY_TYPES))
FIELDS={'price','open','high','low','previous_close','gap_pct','return_from_entry',
        'open_gap_pct','high_gap_pct','low_gap_pct',
        'volume_shares','amount_yuan','mainline_state','promoted','broken_board',
        'mainline_strength_rank','mainline_turnover_rank','at_limit_up','at_limit_down',
        'limit_up_count','limit_down_count','ma5','ma10','upper_limit','lower_limit','touched_limit_up','theme_limit_up_count'}
OPS={'gte','lte','gt','lt','eq'}
FIELDS|=RECOGNITION_FIELDS
EXIT_FACTS={'morning_rise','reversal','rise','long_trend_destroyed','auction_expectation_met'}


def numeric(value):
    return type(value) in (int,float) and math.isfinite(value)


def clock(value):
    if not isinstance(value,str):raise ValueError('订单时段须为 HH:MM 或 HH:MM:SS')
    parsed=time.fromisoformat(value)
    if parsed.tzinfo is not None:raise ValueError('订单时段使用市场本地钟，不附时区')
    return parsed


def predicate(value):
    if not isinstance(value,dict) or set(value)-{'field','op','value','value_field'}:
        raise ValueError('条件须包含 field/op/value')
    if value.get('field') not in FIELDS or value.get('op') not in OPS:
        raise ValueError('未知条件字段或比较符')
    target=value.get('value')
    if 'value_field' in value:
        if 'value' in value or value['value_field'] not in {'price','open','high','low','previous_close','ma5','ma10','upper_limit','lower_limit'}|REFERENCE_PRICES:raise ValueError('字段比较须提供唯一有效value_field')
        return copy.deepcopy(value)
    if value['op']!='eq' and not numeric(target):raise ValueError('大小比较须使用有限数值')
    if value['op']=='eq' and not (numeric(target) or type(target) in (str,bool)):
        raise ValueError('相等比较须使用明确值')
    return copy.deepcopy(value)


def iter_predicates(rows):
    for row in rows:
        if isinstance(row,dict) and 'any_of' in row:
            yield from iter_predicates(row['any_of']);continue
        if isinstance(row,dict) and ('conditions' in row or 'members' in row):
            for member in row.get('members',[row]):yield from member.get('conditions',[])
        else:yield row

def normalize_conditions(rows):
    if not isinstance(rows,list):raise ValueError('条件须为数组')
    result=[]
    for row in rows:
        if isinstance(row,dict) and ('conditions' in row or 'members' in row or 'any_of' in row):
            from .screenplay_conditions import validate,clause_members
            allowed={m['symbol'] for m in clause_members([row])}
            validate([row],allowed,FIELDS,required=True);result.append(copy.deepcopy(row))
        else:result.append(predicate(row))
    return result

def normalize(action):
    """Text remains visible; unsupported text never silently becomes a fill."""
    row=copy.deepcopy(action)
    supplied=row.get('execution')
    if supplied is None:
        window=row.get('execution_window','open')
        if window in ('open','09:30'):start,end='09:30','09:35'
        elif window in ('any','all_day','continuous'):start,end='09:15','15:00'
        elif window=='opening_auction':start,end='09:15','09:25'
        elif window=='closing_auction':start,end='14:57','15:00'
        elif isinstance(window,str) and len(window) in (5,8):
            clock(window);start,end=window,'15:00'
        else:start,end='09:15','15:00'
        supplied=dict(type=row.get('order_type','limit' if row.get('limit_price') is not None else 'conditional' if row.get('condition') else 'market'),start=start,end=end,
            limit_price=row.get('limit_price'),when=[])
        if window in ('continuous','opening_auction','closing_auction'):supplied['phase']=window
        if row.get('condition'):supplied['unresolved_text']=row['condition']
        if window not in ('open','09:30','any','all_day','continuous','opening_auction','closing_auction') and not (isinstance(window,str) and len(window) in (5,8)):
            supplied['unresolved_text']=str(window)+(('；'+str(row['condition'])) if row.get('condition') else '')
    if not isinstance(supplied,dict):raise ValueError('execution须为对象')
    if set(supplied)-{'type','start','end','phase','limit_price','limit_price_ref','when','gates','unresolved_text','valid_from','valid_until','basis','valid_when','void_when'}:
        raise ValueError('execution含未实现字段')
    execution=copy.deepcopy(supplied)
    kind=execution.get('type','market')
    if kind not in ('market','limit','conditional'):raise ValueError('未知可执行订单类型')
    execution['type']=kind
    execution.setdefault('start','09:15');execution.setdefault('end','15:00')
    start,end=clock(execution['start']),clock(execution['end'])
    if not time(9,15)<=start<=end<=time(15):raise ValueError('订单时段须在09:15至15:00内')
    phase=execution.setdefault('phase','any')
    if phase not in ('any','continuous','opening_auction','closing_auction'):raise ValueError('未知交易阶段')
    limit=execution.get('limit_price')
    if limit is not None and (not numeric(limit) or limit<=0):raise ValueError('限价须为正数')
    reference=execution.get('limit_price_ref')
    from .entry_pricing import REFERENCE
    if reference is not None and reference not in ({'field':'price','at':'14:45'},REFERENCE):raise ValueError('不支持的限价引用')
    if kind=='limit' and limit is None and reference is None:raise ValueError('限价单缺限价')
    when=execution.setdefault('when',[])
    if not isinstance(when,list):raise ValueError('when须为条件数组，全部成立才触发')
    execution['when']=normalize_conditions(when)
    if execution.get('gates'):
        from .screenplay_conditions import validate,clause_members
        allowed={m['symbol'] for m in clause_members(execution['gates'])}
        validate(execution['gates'],allowed,FIELDS,required=True)
    for key in ('valid_when','void_when'):
        if key in execution:
            if not isinstance(execution[key],list):raise ValueError(key+'须为条件数组')
            execution[key]=normalize_conditions(execution[key])
    basis=execution.get('basis') or row.get('entry_evidence') or row.get('condition')
    if not basis and (row.get('source_refs') or row.get('references')):basis=row.get('reason')
    if basis:execution['basis']=str(basis)
    if row.get('condition') and not when:
        execution.setdefault('unresolved_text',row['condition'])
    if kind=='conditional' and not when and not execution.get('unresolved_text'):
        raise ValueError('条件单缺少可解释条件')
    for key in ('valid_from','valid_until'):
        if execution.get(key):
            at=datetime.fromisoformat(execution[key])
            if at.tzinfo is None:raise ValueError('有效期须含时区')
    if execution.get('valid_from') and execution.get('valid_until') and datetime.fromisoformat(execution['valid_from'])>datetime.fromisoformat(execution['valid_until']):
        raise ValueError('订单有效期倒置')
    exits=copy.deepcopy(row.get('exit_conditions') or {})
    if not isinstance(exits,dict) or set(exits)-EXIT_FACTS-{'breakeven_limit','auction_limit','exit_limit','long_trend_basis','parameters'}:
        raise ValueError('未知退出条件；自由文字不得代替条件字段')
    for key in EXIT_FACTS:
        if key in exits:exits[key]=predicate(exits[key])
    for key in ('breakeven_limit','auction_limit','exit_limit'):
        if key in exits and (not numeric(exits[key]) or exits[key]<=0):raise ValueError('退出限价须为正数')
    if 'parameters' in exits:
        Parameters(**exits['parameters'])
    row['execution']=execution;row['exit_conditions']=exits
    row['order_type']=execution['type']
    if execution.get('limit_price') is not None:row['limit_price']=execution['limit_price']
    if row.get('entry_type') in ENTRY_TYPES:
        row['exit_contract']=exit_contract(ENTRY_TYPES[row['entry_type']],Parameters(**exits.get('parameters',{})))
    return row


def opening_compatible(order):
    ex=order.get('execution')
    if not ex:return order.get('execution_window','open') in ('open','09:30') and order.get('order_type','market')=='market' and not order.get('condition') and order.get('limit_price') is None
    if ex.get('valid_from') or ex.get('valid_until'):
        if not order.get('execute_day'):return False
        at=datetime.fromisoformat(order['execute_day']+'T09:30:00+08:00')
        if ex.get('valid_from') and at<datetime.fromisoformat(ex['valid_from']):return False
        if ex.get('valid_until') and at>datetime.fromisoformat(ex['valid_until']):return False
    return (ex['type']=='market' and not ex.get('when') and not ex.get('valid_when') and not ex.get('void_when') and not ex.get('unresolved_text') and ex.get('limit_price') is None and
            ex.get('phase','any') in ('any','continuous') and clock(ex['start'])<=time(9,30)<=clock(ex['end']))


def compare(condition,facts):
    actual=facts.get(condition['field'])
    if actual is None:return None
    target=facts.get(condition['value_field']) if 'value_field' in condition else condition['value'];op=condition['op']
    if target is None:return None
    if 'value_field' in condition and not numeric(target):return None
    missing=facts.get('limit_count_missing',0) if condition['field'] in ('limit_up_count','limit_down_count','theme_limit_up_count') else 0
    if (missing is None or missing) and numeric(actual) and numeric(target):
        lower,upper=actual,float('inf') if missing is None else actual+missing
        if op=='gte':return True if lower>=target else False if upper<target else None
        if op=='gt':return True if lower>target else False if upper<=target else None
        if op=='lte':return True if upper<=target else False if lower>target else None
        if op=='lt':return True if upper<target else False if lower>=target else None
        if op=='eq':return False if target<lower or target>upper else None
    if op=='eq':return actual==target
    if not numeric(actual):return None
    return {'gte':lambda:actual>=target,'lte':lambda:actual<=target,
            'gt':lambda:actual>target,'lt':lambda:actual<target}[op]()


def facts(event,entry_price=None):
    result={k:event[k] for k in FIELDS if k in event}
    if 'limit_count_missing' in event:result['limit_count_missing']=event['limit_count_missing']
    result['price']=event.get('price',event.get('close',event.get('last_price')))
    previous=event.get('previous_close',event.get('prev_close'))
    result['previous_close']=previous
    if numeric(previous) and previous>0 and numeric(result['price']):
        result['gap_pct']=result['price']/previous-1
    if numeric(previous) and previous>0:
        for field in ('open','high','low'):
            if numeric(result.get(field)):result[field+'_gap_pct']=result[field]/previous-1
    if entry_price and numeric(result['price']):result['return_from_entry']=result['price']/entry_price-1
    return result


def outcomes(rows,event_facts,*,state=None,day=None,at=None,invalidation=False):
    result=[]
    for row in rows:
        if isinstance(row,dict) and ('conditions' in row or 'members' in row or 'any_of' in row):
            if state is None or day is None or at is None:result.append(None);continue
            from .screenplay_conditions import match
            result.append(match([row],state.get('screenplay_observations',{}),day,at,any_clause=invalidation))
        else:result.append(compare(row,event_facts))
    return result

def matched(conditions,event_facts,*,state=None,day=None,at=None):
    values=outcomes(conditions,event_facts,state=state,day=day,at=at)
    return False if False in values else None if None in values else True


def validity(order,event_facts,*,state=None,at=None):
    """Recheck the original plan at every price event, including after trigger."""
    ex=order['execution']
    conditional=ex['type']!='market' or ex.get('when') or ex.get('valid_when') or ex.get('void_when')
    if conditional and not ex.get('basis'):return 'wait','missing_condition_basis'
    from .entry_pricing import chase_conditions
    void=outcomes(chase_conditions(order,ex.get('void_when',[]),'void_when',event_facts.get('price')),event_facts,state=state,day=order.get('execute_day'),at=at,invalidation=True)
    if True in void:return 'void','planned_invalidation_met'
    valid=matched(chase_conditions(order,ex.get('valid_when',[]),'valid_when',event_facts.get('price')),event_facts,state=state,day=order.get('execute_day'),at=at)
    if valid is None or None in void:return 'wait','validity_data_missing'
    if not valid:return 'wait','planned_validity_not_met'
    return 'valid',None

def gates(order,state,at):
    from .screenplay_conditions import match
    clauses=order.get('execution',{}).get('gates',[])
    if clauses and order.get('owner_chase_caps'):
        from .entry_pricing import chase_conditions
        price=state.get('screenplay_observations',{}).get(order['symbol'],{}).get('facts',{}).get('price')
        clauses=chase_conditions(order,clauses,'gates',price)
    return match(clauses,state.get('screenplay_observations',{}),order['execute_day'],at) if clauses else True


def resolve_limit(order,event,at,*,state=None):
    """Resolve a deferred 14:45 limit using already observed prices only."""
    ex=order['execution']
    if numeric(ex.get('limit_price')) and ex['limit_price']>0:return True
    ref=ex.get('limit_price_ref')
    if not ref:return True
    if ref.get('field')=='trigger_price':return False
    day=order['execute_day'];target=day+'T'+ref['at']
    if at.isoformat()[:16]<target:return False
    observation=(state or {}).get('screenplay_observations',{}).get(order['symbol'],{})
    candidates=[r for r in observation.get('history',[]) if r['end_at'][:16]==target and datetime.fromisoformat(r['end_at'])<=at]
    stamp=event.get('end_at','')
    if stamp[:16]==target and datetime.fromisoformat(stamp)<=at:candidates.append(dict(end_at=stamp,facts=facts(event)))
    if not candidates:return False
    row=min(candidates,key=lambda r:r['end_at']);price=row.get('facts',{}).get('price')
    if not numeric(price) or price<=0:return False
    ex['limit_price']=float(price)
    order['default_price_resolution']=dict(rule='14:45现价',observed_at=row['end_at'],resolved_at=at.isoformat(),price=float(price))
    return True
