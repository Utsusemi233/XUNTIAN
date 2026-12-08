"""Owner v31 supplement 8: shared A/B order completion and nominal allocation.

complete_plan(raw, quotes=registry, equity=nav, total_cap=.12) returns a copy.
quotes uses known previous_close/close, support, upper_limit and optional name.
The 14:45 price is a deferred reference, resolved only by an actual day quote.
Original story/text is untouched; annotations live in default_completion and
compiler_notes. Missing quote data raises; it is never a fabricated price.
"""
from copy import deepcopy
from decimal import Decimal,ROUND_HALF_UP
import re,math
from .conditions import ENTRY_TYPES

POLICY='v31-supp8'
BUY={'buy','add'}
TYPES=list(ENTRY_TYPES)

def positive(x):return type(x) in (int,float) and math.isfinite(x) and x>0
def cents(x):return float(Decimal(str(x)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))

def infer_type(text):
    for name in TYPES:
        if name in text:return name
    for word,name in (('尾盘','尾盘买/低吸套利'),('低吸套利','尾盘买/低吸套利'),('中线','中线好价格'),('主升','主升趋势'),('打板','打板/接力'),('接力','打板/接力')):
        if word in text:return name
    return '分歧低吸'

def no_buy(branch):
    source=branch.get('source_text','') or branch.get('premise','')
    # The last scenario's prose can include the global instructions for no match.
    source=re.split(r'(?m)^\s*[*#【-]*\s*(?:未匹配卡点|对不上号|防守（未匹配时)',source,maxsplit=1)[0]
    declaration=re.search(r'动作[：:=]\s*(.*?)(?=失效[：:]|\n|$)',source.replace('**',''))
    if declaration:
        value=declaration[1]
        if re.search(r'不买|不下单|撤(?:回|销)?全部买单|保持空仓|全程空仓|仓位\s*0[%％]',value) and not re.search(r'但|除外|例外|仅当|尾盘低吸|尾盘买|若.*(?:买|低吸)',value):return True
    for line in source.splitlines():
        line=line.replace('**','').replace('`','')
        if not re.match(r'^[ *#-]*(?:动作|本支|本分支|本剧本|立场)[：:]',line):continue
        if re.search(r'不买|不下单|只观察|仅观察|保持空仓|全程空仓',line) and not re.search(r'但|除外|例外|仅当|尾盘低吸|尾盘买|若.*(?:买|低吸)',line):return True
    return bool(re.fullmatch(r'\s*(?:不买|不下单|只观察|仅观察|保持空仓|全程空仓)[。！!\s]*',source))

def _window(branch):
    from .screenplay_conditions import leaf_clauses
    rows=[c for c in leaf_clauses(branch.get('recognition',[])) if isinstance(c,dict) and re.fullmatch(r'\d{2}:\d{2}',str(c.get('at',''))) and re.fullmatch(r'\d{2}:\d{2}',str(c.get('until','')))]
    return (min(c['at'] for c in rows),max(c['until'] for c in rows)) if rows else ('09:30','14:50')

def complete_plan(plan,*,quotes,equity,total_cap=1.,single_cap=.05,theme_cap=.60,cap_by_symbol=None):
    """Complete all six fields, guarantee branch primaries, then trim by probability.

    Reserve one native lot per non-abstaining branch before assigning remaining
    weight in probability order. This satisfies both branch coverage and caps.
    An impossible lot/cap/data combination raises for the unattended day log.
    """
    if not positive(equity) or not 0<total_cap<=1:raise ValueError('默认补齐需要真实净值与0—100%总上限')
    from .ledger import normal_limit_rule,native_symbol
    from .screenplay_conditions import validate as validate_clauses
    from .conditions import FIELDS
    out=deepcopy(plan);rows=[];notes=[];cap_by_symbol=cap_by_symbol or {}
    sources={(r.get('branch'),r.get('index')):r.get('quote','') for r in out.get('action_sources',[]) if isinstance(r,dict)}
    allowed=set(quotes)
    for bi,branch in enumerate(out.get('scenarios',[])):
        branch.pop('uncompiled',None);branch.pop('uncompiled_reason',None)
        branch.pop('default_completion',None)
        actions=[]
        for action in branch.get('actions',[]):
            if isinstance(action,dict):actions.append(deepcopy(action))
        recovered=[]
        remaining=[]
        for note in branch.get('manual_reference',[]):
            if isinstance(note,dict) and isinstance(note.get('transcribed_action'),dict):
                action=note['transcribed_action']
                if action.get('action') in BUY and action not in actions:recovered.append(deepcopy(action))
                branch.setdefault('compiler_notes',[]).append(dict(previous_manual=note));continue
            remaining.append(note)
        branch['manual_reference']=remaining
        actions.extend(recovered)
        abstain=no_buy(branch)
        if abstain:actions=[a for a in actions if a.get('action') not in BUY]
        candidates=[s for s in branch.get('candidates',[]) if s in allowed]
        if not candidates:
            candidates=[s for s in re.findall(r'(?:SH|SZ|BJ)\d{6}',branch.get('source_text','')) if s in allowed]
        if not candidates:candidates=list(quotes)
        branch['candidates']=list(dict.fromkeys(candidates))[:25]
        if not abstain and not any(a.get('action') in BUY for a in actions):
            if not candidates:raise ValueError(str(branch.get('id'))+' 无原候选代码，不能凭空造股票')
            actions.append(dict(symbol=candidates[0],action='buy',reason='Owner补充八默认自动单',_created_default=True))
        start,end=_window(branch);completed=[]
        for ai,action in enumerate(actions):
            if action.get('action') not in BUY:
                completed.append(action);continue
            action.pop('default_completion',None);filled={}
            if action.pop('_created_default',False):filled['order']='原候选第一只；所属分支未明确不买'
            symbol=action.get('symbol')
            if symbol not in quotes:
                symbol=next((s for s in candidates if s in quotes),None)
                if not symbol:raise ValueError('缺股票代码且分支无可核验候选')
                action['symbol']=symbol;filled['symbol']='所属分支首个原候选'
            q=quotes[symbol];source=action.get('source_text') or sources.get((branch.get('id'),ai),'')
            fragment=str(action.get('reason',''))+' '+source
            kind=action.get('entry_type')
            if kind not in ENTRY_TYPES:
                kind=infer_type(fragment);action['entry_type']=kind;filled['entry_type']='按原文动词归类；无法归类为分歧低吸'
            action['sleeve']=action.get('sleeve') or 'trial';action['theme_id']=action.get('theme_id') or q.get('theme_id') or '默认题材'
            action['reason']=action.get('reason') or 'Owner补充八默认补齐'
            if q.get('source_id'):action.setdefault('source_refs',[q['source_id']])
            action.setdefault('deviation_reason',action['reason'])
            ex=deepcopy(action.get('execution') or {});ex['type']='limit'
            source_window=re.search(r'(?:时段|窗口|时间)[^\n]{0,12}?(\d{2}:\d{2})\s*[-–—~～至到→]+\s*(\d{2}:\d{2})',source)
            window=source_window.groups() if source_window else (start,end)
            for key,value in zip(('start','end'),window):
                if not re.fullmatch(r'\d{2}:\d{2}',str(ex.get(key,''))):ex[key]=value;filled[key]='所属认法窗口；无窗口09:30–14:50'
            price=ex.get('limit_price',action.get('limit_price'))
            if not positive(price) and not isinstance(price,(list,tuple)):
                original=re.search(r'(?:限价|单价|买价)[：:\s]*(?:\*\*)?(\d+(?:\.\d+)?)(?:\s*[-–—~～至到]+\s*(\d+(?:\.\d+)?))?',source)
                chosen=re.search(r'选定\s*(?:\*\*)?(\d+(?:\.\d+)?)',source)
                if chosen:price=float(chosen[1]);filled['limit_price']='原文已选定单价'
                elif original:price=float(original[2] or original[1]);filled['limit_price']='原文单价或区间上沿'
            if isinstance(price,(list,tuple)) and price and all(positive(p) for p in price):price=max(price);filled['limit_price']='原区间上沿'
            if not positive(price):
                ranges=ex.get('limit_range',action.get('limit_range'))
                if isinstance(ranges,(list,tuple)) and ranges and all(positive(p) for p in ranges):price=max(ranges);filled['limit_price']='原区间上沿'
            if not positive(price):
                if kind=='尾盘买/低吸套利':
                    ex['limit_price_ref']=dict(field='price',at='14:45');price=None
                    ex['start']=max(ex['start'],'14:45');ex['end']=max(ex['end'],ex['start'])
                    filled['limit_price']='14:45真实可见现价，届时自动定限价'
                elif kind=='中线好价格' and positive(q.get('support')):price=q['support'];filled['limit_price']='输入支撑位'
                else:
                    previous=q.get('previous_close',q.get('close'))
                    if not positive(previous):raise ValueError(symbol+' 缺昨收，不能伪造默认限价')
                    price=cents(previous*.98);filled['limit_price']='昨收−2%（缺专用价时沿用低吸默认）'
            ex.pop('limit_range',None);ex['limit_price']=price
            for key in ('when','valid_when','void_when','gates'):
                if not isinstance(ex.get(key,[]),list):ex[key]=[];filled[key]='缺可执行条件，按默认限价及窗口'
                supported_conditions=[]
                for clause in ex.get(key,[]):
                    try:
                        from .conditions import normalize_conditions
                        supported_conditions.extend(normalize_conditions([clause]))
                    except (ValueError,KeyError,TypeError):
                        branch.setdefault('compiler_notes',[]).append(dict(original_order_condition=clause))
                        filled[key]='未编译原句移到编译说明，按默认限价及窗口'
                if key in ex:ex[key]=supported_conditions
            ex.setdefault('when',[]);ex['basis']=ex.get('basis') or 'Owner v31补充八默认补齐'
            original=ex.pop('unresolved_text',None)
            if original:branch.setdefault('compiler_notes',[]).append(original);filled['execution']='原未编译说明移到编译说明，默认单按已编译条件执行'
            action['execution']=ex
            original=action.pop('manual_reference',None)
            if original:branch.setdefault('compiler_notes',[]).extend(original if isinstance(original,list) else [original]);filled['reference']='原说明移到编译说明，不因缺参数停单'
            if not positive(action.get('target_weight')):
                given=re.search(r'(?:仓位|试错|总仓)[：:\s]*(\d+(?:\.\d+)?)\s*%',source)
                action['target_weight']=float(given[1])/100 if given else .05;filled['target_weight']='原文仓位' if given else '5%'
            if not action.get('exit_plan') or not str(action['exit_plan']).strip():
                given=re.search(r'卖法[：:]\s*([^\n]+)',source)
                action['exit_plan']=given[1] if given else '新买最早下一交易日卖，按原买型退出规则及次日持仓预案执行';filled['exit_plan']='原文卖法' if given else 'T+1及原买型退出规则'
            action['validation']=action.get('validation') or dict(basis='Owner补充八默认试错单')
            action['default_completion']=dict(policy=POLICY,label='默认补齐' if filled else '原单',fields=filled)
            # A deferred price must reserve enough for one lot before it is known.
            reserve_price=price or q.get('upper_limit') or q.get('previous_close',q.get('close'))
            if not positive(reserve_price):raise ValueError(symbol+' 缺一手预算参考价')
            minimum=normal_limit_rule(native_symbol(symbol)).minimum
            floor=(minimum*reserve_price*1.005+5)/equity
            rows.append(dict(branch=branch,action=action,probability=float(branch.get('probability',0)),rank=(bi,ai),desired=float(action['target_weight']),floor=floor,weight=0.))
            completed.append(action)
        branch['actions']=completed;branch['default_no_buy']=abstain
        supported=[]
        for clause in branch.get('recognition',[]):
            try:validate_clauses([clause],allowed,FIELDS,required=True);supported.append(clause)
            except (ValueError,KeyError,TypeError):pass
        if not supported and not abstain:
            supported=[dict(at=start,until=end,clock_only=True)]
            branch.setdefault('compiler_notes',[]).append('默认补齐：原认法未能编译，按默认单时段排单；原文保留')
        branch['recognition']=supported
    used=0.;stocks={};themes={}
    def room(row):
        a=row['action'];s=a['symbol'];theme=a['theme_id']
        return max(0.,min(total_cap-used,float(cap_by_symbol.get(s,single_cap))-stocks.get(s,0),theme_cap-themes.get(theme,0)))
    def grant(row,value):
        nonlocal used
        a=row['action'];row['weight']+=value;used+=value
        stocks[a['symbol']]=stocks.get(a['symbol'],0)+value;themes[a['theme_id']]=themes.get(a['theme_id'],0)+value
    primaries={}
    for row in sorted(rows,key=lambda r:(-r['probability'],r['rank'])):
        key=row['rank'][0]
        if key in primaries:continue
        if room(row)+1e-12>=row['floor']:
            grant(row,row['floor']);primaries[key]=row
    for bi,branch in enumerate(out.get('scenarios',[])):
        if not branch.get('default_no_buy') and bi not in primaries:raise ValueError(str(branch.get('id'))+' 在总/单股上限内无法保留一手自动单')
    for row in sorted(rows,key=lambda r:(-r['probability'],r['rank'])):
        grant(row,min(max(0.,row['desired']-row['weight']),room(row)))
    default_count=0;order_count=0
    for row in rows:
        a=row['action'];weight=row['weight'];meta=a['default_completion']
        if abs(weight-row['desired'])>1e-10:meta['fields']['target_weight_reduction']=dict(from_weight=row['desired'],to_weight=weight,reason='分支概率优先，保留各支一手；总/单股/同题材上限')
        a['target_weight']=round(weight,12)
        if meta['fields']:meta['label']='默认补齐';default_count+=1
        if weight<=0:
            a['action']='hold';a['reason']='名义预算已按分支概率分配，超出部分削为0';continue
        order_count+=1
    out['default_completion']=dict(policy=POLICY,orders=len(rows),automatic_orders=order_count,default_orders=default_count,ratio=default_count/max(1,len(rows)),nominal_weight=round(used,12),total_cap=total_cap)
    out.setdefault('compiler_notes',[]).append('Owner v31补充八：默认补齐及削减见各单default_completion；原推演不改')
    return out
