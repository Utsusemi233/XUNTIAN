"""Schema normalization for B transcriptions; source prose remains immutable."""
from copy import deepcopy
import json,math,re
from trader.screenplay_conditions import require_rule_objects
from model_real_checks import prose_scenarios

EXECUTION_FIELDS={'type','start','end','phase','limit_price','limit_price_ref','when','gates','unresolved_text','valid_from','valid_until','basis','valid_when','void_when'}


def objects(value,identity=None):
    if value is None:return []
    if isinstance(value,list):return [v if isinstance(v,dict) else {'text':str(v)} for v in value]
    if isinstance(value,dict):
        if identity and not any(k in value for k in ('id','symbol','text','field','conditions','members','action')):
            return [dict(v,**{identity:k}) if isinstance(v,dict) else {identity:k,'text':str(v)} for k,v in value.items()]
        return [value]
    return [dict(text=str(value))]


def clauses(value):
    rows=objects(value);require_rule_objects(rows)
    for row in rows:
        for field in ('members','any_of','conditions'):
            if field in row:row[field]=objects(row[field])
        for member in row.get('members',[])+row.get('any_of',[]):
            if 'conditions' in member:member['conditions']=objects(member['conditions'])
    return rows


def mutable_branches(body):
    rows=list(body['scenarios'])
    for h in body.get('holding_branches',[]):
        for label in ('expected','better','worse'):
            h[label]['id']=h['sleeve']+':'+h['symbol']+':'+label
            rows.append(h[label])
    return rows


def source_section(text,pattern):
    lines=text.splitlines()
    for i,line in enumerate(lines):
        if re.search(pattern,line):
            result=[line]
            for following in lines[i+1:]:
                if re.match(r'^\s*(?:#{1,6}\s|[一二三四五六七八九十]+[、.．])',following):break
                if len('\n'.join(result))>900:break
                result.append(following)
            return '\n'.join(result).strip()
    return ''


def reason_items(values):
    """Split explicit list markers, never invent a second argument."""
    if not isinstance(values,list):values=[values] if values else []
    rows=[]
    for value in values:
        value=str(value) if not isinstance(value,dict) else value.get('text') or json.dumps(value,ensure_ascii=False)
        rows.extend(part.strip() for part in re.split(r'(?=[①-⑳])|\n(?=\s*(?:\d+[.、)）]\s*|[-*]\s+))',value) if part.strip())
    return rows


def prose_reasons(text,label):
    lines=text.splitlines();section=[];inside=False
    for line in lines:
        plain=line.replace('**','').strip()
        if not inside:
            if re.match(r'^(?:#{1,6}\s*)?'+label+r'(?:[≥>＝=\d条理由至少\s]*)[:：]',plain):
                inside=True;section.append(re.split('[:：]',plain,maxsplit=1)[1])
            continue
        if re.match(r'^(?:#{1,6}\s|(?:看多|看空|立场)[^：:]*[:：])',plain):break
        section.append(line)
    return reason_items('\n'.join(section).strip())


def normalize_limit_range(execution,side,messages):
    ranges=execution.pop('limit_range',None)
    price=execution.get('limit_price')
    positive=lambda value:isinstance(value,(int,float)) and not isinstance(value,bool) and math.isfinite(value) and value>0
    if positive(price) or not isinstance(ranges,(list,tuple)) or not ranges or not all(positive(p) for p in ranges):return
    execution['limit_price']=min(ranges) if side in ('sell','reduce') else max(ranges)
    messages.append('原限价区间归整为单价：买单上沿、卖单下沿')


def normalize(body,text,*,bold=False,revision=False,warn=None):
    body=deepcopy(body);messages=[]
    if not isinstance(body,dict):raise ValueError('JSON顶层须为对象')
    for wrapper in ('plan','answer','result','revised_plan'):
        if isinstance(body.get(wrapper),dict) and 'scenarios' in body[wrapper]:body={**body,**body[wrapper]};break
    try:source=prose_scenarios(text)
    except ValueError:source=[]
    source_by_id={r['id']:r for r in source}
    if not body.get('scenarios'):
        for alias in ('market_scenarios','market_branches','剧本','updates'):
            if body.get(alias):body['scenarios']=body[alias];messages.append('scenarios从'+alias+'归整');break
    if not body.get('scenarios') and source:
        body['scenarios']=[dict(id=r['id'],probability=r['probability'],premise=r['source_text'],source_text=r['source_text'],recognition=[dict(text=r['source_text'])]) for r in source]
        messages.append('scenarios从原散文抽取')
    body['scenarios']=objects(body.get('scenarios'),'id')
    for i,branch in enumerate(body['scenarios']):
        branch.setdefault('id',source[i]['id'] if i<len(source) else f'S{i+1}')
        quoted=source_by_id.get(branch['id'],{})
        branch.setdefault('probability',quoted.get('probability'))
        if isinstance(branch.get('probability'),str):
            try:branch['probability']=float(branch['probability'].rstrip('%％'))
            except ValueError:pass
        branch['premise']=branch.get('premise') or branch.get('text') or quoted.get('source_text','')
        branch.setdefault('source_text',quoted.get('source_text',branch['premise']))
        candidates=branch.get('candidates')
        if isinstance(candidates,dict):candidates=list(candidates)
        if not isinstance(candidates,list):candidates=re.findall(r'(?:SH|SZ|BJ)\d{6}',str(candidates or branch['source_text']))
        branch['candidates']=[a.get('symbol') if isinstance(a,dict) else a for a in candidates]
    body['holding_branches']=objects(body.get('holding_branches'))
    branches=list(body['scenarios'])
    for holding in body['holding_branches']:
        for label in ('expected','better','worse'):
            part=holding.get(label) or {}
            if not isinstance(part,dict):part=dict(text=str(part),recognition=[dict(text=str(part))]);messages.append('持仓'+label+'字符串归整')
            holding[label]=part;branches.append(part)
    for branch in branches:
        for field in ('recognition','invalidations'):branch[field]=clauses(branch.get(field))
        branch['actions']=objects(branch.get('actions'))
        branch['manual_reference']=objects(branch.get('manual_reference'))
        branch['compiler_notes']=objects(branch.get('compiler_notes'))
        if revision:
            from trader import screenplay
            for field in ('recognition','invalidations'):
                valid=[]
                for clause in branch[field]:
                    members=list(screenplay.clause_members([clause]))
                    if clause.get('clock_only') or members and all(isinstance(m.get('symbol'),str) and all(p.get('field') and p.get('op') for p in m.get('conditions',[])) for m in members):valid.append(clause)
                    else:branch['manual_reference'].append(dict(transcribed_clause=clause,reason='原文未结构化，保留原认法'));messages.append('修订散文条件保留原文，沿用原认法')
                branch[field]=valid
        branch['actions']=[a for a in branch['actions'] if a.get('action') or a.get('symbol')]
        for action in branch['actions']:
            if action.get('action')=='hold':action['target_weight']=0.
            if action.get('action')=='sell' and action.get('target_weight') not in (None,0,0.):action['action']='reduce';messages.append('有剩余目标仓位的sell归整为reduce')
            validation=action.get('validation')
            if not isinstance(validation,dict):action['validation']=dict(basis=str(validation or action.get('reason') or ''))
            execution=action.get('execution')
            if not isinstance(execution,dict):execution=dict(text=str(execution)) if execution else {}
            action['execution']=execution
            if action.get('action')=='做T':
                for side in ('sell','buy'):
                    if isinstance(execution.get(side),dict):normalize_limit_range(execution[side],side,messages)
            else:normalize_limit_range(execution,action.get('action'),messages)
            for field in ('gates','when','valid_when','void_when'):
                # Plain prose cannot be treated as an executable predicate.
                rows=clauses(execution.get(field));valid=[]
                for row in rows:
                    if set(row)=={'text'}:branch['manual_reference'].append(row)
                    else:valid.append(row)
                execution[field]=valid
            executions=[execution] if action.get('action')!='做T' else [execution[s] for s in ('buy','sell') if isinstance(execution.get(s),dict)]
            for ex in executions:
                extra={k:ex.pop(k) for k in list(ex) if k not in EXECUTION_FIELDS}
                if extra:branch['compiler_notes'].append(dict(discarded_execution_fields=extra));messages.append('execution未实现字段丢弃并保留原件说明')
            weight=action.get('target_weight')
            if weight is not None:
                try:
                    number=float(str(weight).rstrip('%％'))/(100 if str(weight).endswith(('%','％')) else 1)
                    cap=(.4 if bold else .3) if action.get('action') in ('buy','add') else 1.
                    if not math.isfinite(number):raise ValueError('nonfinite weight')
                    clamped=max(0.,min(number,cap))
                    if clamped!=number:messages.append(f"{action.get('symbol')}仓位{number}截到{clamped}")
                    action['target_weight']=clamped
                except (ValueError,TypeError):action['target_weight']=None;messages.append('无效仓位交默认补齐')
            if action.get('action') in ('hold','sell'):action['target_weight']=0.
            if action.get('action')=='做T':
                allowed={'symbol','sleeve','action','sequence','quantity','execution','reason'}
                extra={k:action.pop(k) for k in list(action) if k not in allowed}
                execution_extra={k:execution.pop(k) for k in list(execution) if k not in ('buy','sell')}
                if extra or execution_extra:branch['compiler_notes'].append(dict(discarded_T_fields=extra,execution_annotations=execution_extra));messages.append('T未实现字段丢弃；两腿及T+1仍由订单层校验')
    for field in ('action_sources','conflict_explanations'):
        body[field]=[r for r in objects(body.get(field)) if 'text' not in r]
    zero_based=any(r.get('branch')==0 for r in body['action_sources'])
    sources=[]
    for row in body['action_sources']:
        branch=row.get('branch')
        if type(branch) is int:
            index=branch if zero_based else branch-1
            if not 0<=index<len(body['scenarios']):messages.append('越界分支引用保留警告，不阻断订单');continue
            row['branch']=body['scenarios'][index]['id']
        if 'branch' in row and 'index' in row:sources.append(row)
    body['action_sources']=sources
    if not revision:
        story=[]
        for row in objects(body.get('story')):
            story.append(dict(fact=row.get('fact') or row.get('text') or json.dumps(row,ensure_ascii=False),inference=row.get('inference','')))
        body['story']=story
        for field in ('bullish','bearish'):
            body[field]=reason_items(body.get(field))
            if len(body[field])<2:
                recovered=prose_reasons(text,'看多' if field=='bullish' else '看空')
                if len(recovered)>=2:body[field]=recovered;messages.append(field+'从原散文多空理由段恢复')
            if len(body[field])<2:messages.append(field+'原散文未抽出两条，保留缺项警告，不捏造理由')
        if not body.get('stance'):
            match=re.search(r'立场\s*[:：]\s*([^\n]+)',text)
            body['stance']=match.group(1).strip('* ') if match else source_section(text,r'立场')
            if body['stance']:messages.append('stance从原散文抽取')
            else:body['stance']='未明确立场（默认中性）';messages.append('原文立场未抽出，按既有中性默认，保留警告')
        unmatched=body.get('unmatched')
        if not isinstance(unmatched,dict):unmatched=dict(plan=str(unmatched or ''))
        unmatched['plan']=unmatched.get('plan') or source_section(text,r'对不上号|未匹配|未命中|三.*皆未|均不.*触发')
        unmatched['buy_when']=unmatched.get('buy_when') or source_section(text,r'对不上号|未匹配|未命中|三.*皆未|均不.*触发') or unmatched.get('plan')
        if not unmatched['plan'] or not unmatched['buy_when']:
            unmatched['plan']=unmatched['plan'] or '原文无独立未匹配计划；保持原持仓，不增加未匹配订单'
            unmatched['buy_when']=unmatched['buy_when'] or '仅执行原已编译市场分支；未匹配不新增单'
            messages.append('unmatched文本缺项记警告；未构造额外买卖')
        body['unmatched']=unmatched
        body['revision_reason']=body.get('revision_reason') or unmatched.get('revision_reason') or '原散文转写，代码补齐结构说明'
    if warn and messages:warn(messages)
    return body
