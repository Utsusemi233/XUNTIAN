"""Check quoted stock facts and preserve the prose-to-order boundary."""
import re
from trader import screenplay

LABELS={'MA5':'ma5','MA10':'ma10','MA20':'ma20','MA60':'ma60','MA250':'ma250','20日高点':'high20','20日低点':'low20','60日高点':'high60','60日低点':'low60','年内高点':'high_ytd','年内低点':'low_ytd','5日均线':'ma5','五日均线':'ma5','10日均线':'ma10','十日均线':'ma10','昨收':'close','收盘价':'close','收盘':'close','现价':'price','连板高度':'height','高度':'height'}
FACT=re.compile(r'('+ '|'.join(re.escape(k) for k in sorted(LABELS,key=len,reverse=True))+r')[\s为是的=：:（(约]*([0-9]+(?:\.[0-9]+)?)',re.I)


def mentioned(text,symbol,facts):
    return symbol in text or symbol[2:] in text or facts.get('name',symbol) in text


def numbers(text):return [float(v) for v in re.findall(r'(?<![A-Za-z])[0-9]+(?:\.[0-9]+)?',text)]


def quoted_numbers(text,field):
    values=numbers(text)
    if field in ('gap_pct','return_from_entry'):values += [float(v)/100 for v in re.findall(r'([0-9]+(?:\.[0-9]+)?)\s*[%％]',text)]
    if field in ('amount_yuan','volume_shares'):
        unit='(?:元|人民币)' if field=='amount_yuan' else '股'
        for value,magnitude in re.findall(r'([0-9]+(?:\.[0-9]+)?)\s*(万亿|亿|万)?\s*'+unit,text):values.append(float(value)*{'':1,'万':1e4,'亿':1e8,'万亿':1e12}[magnitude])
    return values


def same(a,b):return type(a) in (int,float) and type(b) in (int,float) and abs(a-b)<=.00501


def prose_scenarios(text):
    aliases={'A':'S1','B':'S2','C':'S3','一':'S1','二':'S2','三':'S3','1':'S1','2':'S2','3':'S3'};heads=[];offset=0;summaries=[]
    for line in text.splitlines(keepends=True):
        clean=re.sub(r'^\s*(?:[-*+]\s+|#{1,6}\s+)','',line)
        clean=re.sub(r'^\s*(?:\*\*)?【\s*(?:[一二三四五六七八九十\d]+[、.．]\s*)?(?=S[123]\s*[（(])','',clean)
        clean=re.sub(r'^(\s*(?:\*\*)?)[—–-]+\s*(?=(?:\*\*)?(?:S[123]|剧本|场景))',r'\1',clean)
        heading=re.match(r'\s*(?:\*\*)?(S[123])(.*)',clean) or re.match(r'\s*(?:\*\*)?(?:剧本|场景)\s*([ABC一二三123])(.*)',clean)
        if heading:
            label,rest=heading.groups();label_id=aliases.get(label,label)
            pairs=re.findall(r'(S[123])\s*[（(]\s*(?:概率\s*)?(\d+(?:\.\d+)?)\s*%\s*[）)]',clean)
            if len(pairs)>=2 and len({k for k,_ in pairs})==len(pairs):
                summaries.append({k:float(v) for k,v in pairs})
                offset+=len(line);continue
            title=re.split(r'\*\*|前提|认法|候选|动作',rest,maxsplit=1)[0]
            percentage=re.search(r'概率[为：:]?\s*(\d+(?:\.\d+)?)(?![\d.]|\s*[-–~～至到])',title) or re.search(r'[（(]\s*(\d+(?:\.\d+)?)\s*%',title) or re.search(r'(\d+(?:\.\d+)?)\s*%\s*[：:｜|，,]',title)
            bare=re.findall(r'(\d+(?:\.\d+)?)\s*%',title)
            value=float(percentage.group(1)) if percentage else float(bare[0]) if len(bare)==1 else None
            heads.append((offset,label_id,label,value))
        offset+=len(line)
    footer=[]
    for line in text.splitlines():
        if '概率' not in line:continue
        pairs=re.findall(r'\b(S[123])\s*[:：=]?\s+(\d+(?:\.\d+)?)\s*%?',line)
        if 2<=len(pairs)<=3 and len({p[0] for p in pairs})==len(pairs) and abs(sum(float(p[1]) for p in pairs)-100)<1e-8:footer.append(dict((k,float(v)) for k,v in pairs))
    explicit=[h for h in heads if h[3] is not None]
    unique=[];seen={}
    for head in explicit:
        if head[1] in seen:
            if seen[head[1]]!=head[3]:raise ValueError('Repeated original scenario probabilities disagree')
            continue
        seen[head[1]]=head[3];unique.append(head)
    explicit=unique
    if 2<=len(explicit)<=3 and len({h[1] for h in explicit})==len(explicit) and abs(sum(h[3] for h in explicit)-100)<1e-8:heads=explicit
    if any(h[3] is None for h in heads) and len(footer)==1 and set(footer[0])=={h[1] for h in heads}:
        if any(value is not None and value!=footer[0][identity] for _,identity,_,value in heads):raise ValueError('Original heading and footer probabilities disagree')
        heads=[(at,identity,label,footer[0][identity]) for at,identity,label,_ in heads]
    if not 2<=len(heads)<=3 or len({h[1] for h in heads})!=len(heads) or any(h[3] is None for h in heads) or abs(sum(h[3] for h in heads)-100)>1e-8:raise ValueError('Original prose must declare2–3 unique scenarios summing100%')
    if any(row!={h[1]:h[3] for h in heads} for row in summaries):raise ValueError('Scenario overview and branch probabilities disagree')
    result=[]
    for i,(start,identity,label,value) in enumerate(heads):
        source=text[start:heads[i+1][0] if i+1<len(heads) else len(text)].strip()
        premise=re.search(r'前提[：:—-]\s*(.*?)(?:[。；\n]|价格认法|认法|失效)',source,re.S)
        result.append(dict(id=identity,source_label=label,probability=value,source_text=source,premise=premise.group(1).strip() if premise else source))
    return result


def probability_units(branches,text,*,source_authoritative=False):
    if not isinstance(branches,list) or not all(isinstance(b,dict) for b in branches):raise ValueError('scenarios must be an array of branch objects, not string keys')
    source=prose_scenarios(text);quoted={b['id']:b['probability'] for b in source};aliases={b['source_label']:b['id'] for b in source}
    aliases.update({prefix+b['source_label']:b['id'] for b in source for prefix in ('剧本','场景')})
    for b in branches:
        if isinstance(b.get('probability'),str) and re.fullmatch(r'\d+(?:\.\d+)?%?',b['probability']):b['probability']=float(b['probability'].rstrip('%'))
    total=sum(b['probability'] for b in branches);scale=100 if abs(total-1)<1e-8 else 1
    for b in branches:
        tagged=re.fullmatch(r'((?:SH|SZ|BJ)\d{6})[-:](S[123])',b['id'])
        if tagged and tagged.group(1) in text and tagged.group(2) in quoted:b['id']=tagged.group(2)
        b['id']=aliases.get(b['id'],b['id'])
        value=round(b['probability']*scale,6)
        if b['id'] not in quoted:raise ValueError('Converted probability differs from its original prose percentage')
        if abs(value-quoted[b['id']])>1e-8:
            if not source_authoritative:raise ValueError('Converted probability differs from its original prose percentage')
            b.setdefault('compiler_notes',[]).append(dict(probability_transcription_correction=dict(flash=value,prose=quoted[b['id']])))
            value=quoted[b['id']]
        b['probability']=value
    if abs(sum(b['probability'] for b in branches)-100)>1e-8:raise ValueError('Prose probabilities do not sum100')


def fact_errors(text,registry,claims=(),*,check_capacity=False):
    errors=[];entities={}
    for symbol,facts in registry.items():
        name=facts.get('name')
        if name:
            for match in re.finditer(re.escape(name)+r'\s*[（(]\s*((?:SH|SZ|BJ)\d{6})',text):
                if match.group(1)!=symbol:errors.append(f'{name}代码{match.group(1)}，输入应为{symbol}')
    if re.search(r'沪深300(?:指数)?近五收[^。\n]{0,100}\d(?:\.\d+)?元',text):errors.append('沪深300指数收盘单位应为点，不能写元')
    for symbol,facts in registry.items():
        for name in (symbol,symbol[2:],facts.get('name',symbol)):
            if name:entities[name]=symbol
    pattern=re.compile('|'.join(re.escape(n) for n in sorted(entities,key=len,reverse=True)))
    for sentence in re.split(r'[。；\n]',text):
        refs=list(pattern.finditer(sentence))
        pairs=[m for m in re.finditer(r'(?:(?:各自|分别)\s*)?(MA5|MA10)\s*[（(]([\d.、,，/\s]+)(?:元)?[）)]',sentence,re.I) if len(re.findall(r'\d+(?:\.\d+)?',m.group(2)))>1]
        for pair in pairs:
            values=[float(v) for v in re.findall(r'\d+(?:\.\d+)?',pair.group(2))];ordered=[]
            for ref in refs:
                if ref.end()>pair.start():break
                symbol=entities[ref.group()]
                if not ordered or ordered[-1]!=symbol:ordered.append(symbol)
            if len(values)>1 and len(ordered)>=len(values):
                for symbol,value in zip(ordered[-len(values):],values):
                    expected=registry[symbol].get(pair.group(1).lower())
                    if not same(value,expected):errors.append(f'{symbol}成对引用{pair.group(1)}={value}，输入为{expected}')
        for i,ref in enumerate(refs):
            symbol=entities[ref.group()];part=sentence[ref.end():refs[i+1].start() if i+1<len(refs) else len(sentence)]
            prefix=sentence[max(0,ref.start()-30):ref.start()]
            leading=re.search(r'(?<!\d)(\d+)(?:连)?板\s*$',prefix)
            if leading and not re.search(r'若|如果|明日|明天|尝试|计划|假设',prefix) and int(leading.group(1))!=registry[symbol].get('height'):
                errors.append(f'{symbol}前置引用{leading.group(1)}连板，输入高度{registry[symbol].get("height")}')
            for m in FACT.finditer(part):
                if any(p.start()<=ref.end()+m.start()<p.end() for p in pairs):continue
                field=LABELS.get(m.group(1).upper(),LABELS.get(m.group(1)))
                expected=registry[symbol].get(field,registry[symbol].get('close') if field=='price' else None)
                if expected is None or not same(float(m.group(2)),expected):errors.append(f'{symbol}引用{m.group(1)}={m.group(2)}，输入为{expected}')
            for m in re.finditer(r'(?<!回)收[在为于 ]*([0-9]+(?:\.[0-9]+)?)元',part):
                if not same(float(m.group(1)),registry[symbol].get('close')):errors.append(f'{symbol}引用收盘{m.group(1)}元，输入为{registry[symbol].get("close")}')
            for m in re.finditer(r'(?<!\d)(\d+)(?:连)?板',part):
                if re.search(r'[、，,]\s*$',part[:m.start()]) and re.match(r'[\u4e00-\u9fff]',part[m.end():]):continue
                if re.search(r'(?:梯队|前排)[^，,。；\n]{0,12}$',part[max(0,m.start()-24):m.start()]):continue
                if m.start()>24 or re.search(r'不追|不买|不打|计划|明天|明日|争取|尝试|出现|有无|做|冲|进|加速封',part[max(0,m.start()-24):m.start()]):continue
                if re.search(r'若|如果|假设|一旦',sentence[max(0,ref.end()+m.start()-40):ref.end()+m.start()]):continue
                if int(m.group(1))!=registry[symbol].get('height'):errors.append(f'{symbol}引用{m.group(1)}连板，输入高度{registry[symbol].get("height")}')
            digits=dict(zip('一二三四五六七八九两',(1,2,3,4,5,6,7,8,9,2)))
            for m in re.finditer(r'([一二三四五六七八九十两]{1,3})(?:连)?板',part):
                if re.search(r'[、，,]\s*$',part[:m.start()]) and re.match(r'[\u4e00-\u9fff]',part[m.end():]):continue
                if re.search(r'(?:梯队|前排)[^，,。；\n]{0,12}$',part[max(0,m.start()-24):m.start()]):continue
                if m.start()>24 or re.search(r'不追|不买|不打|计划|明天|明日|争取|尝试|出现|有无|做|冲|进|加速封',part[max(0,m.start()-24):m.start()]):continue
                if re.search(r'若|如果|假设|一旦',sentence[max(0,ref.end()+m.start()-40):ref.end()+m.start()]):continue
                raw=m.group(1)
                if '十' in raw:
                    a,b=raw.split('十',1);value=(digits.get(a,1) if a else 1)*10+digits.get(b,0)
                else:value=digits.get(raw)
                if value is not None and value!=registry[symbol].get('height'):errors.append(f'{symbol}引用{raw}板，输入高度{registry[symbol].get("height")}')
    if check_capacity:
        for paragraph in text.splitlines():
            refs=list(pattern.finditer(paragraph))
            for m in re.finditer(r'容量(?:占(?:本账户|账户|本账)?权益)?(?:上限)?[为仅是约：:\s]*([0-9]+(?:\.[0-9]+)?)\s*[%％]',paragraph):
                before=[ref for ref in refs if ref.end()<=m.start()]
                if not before:continue
                subject=before[0] if re.match(r'^\s*\d+[.)、]\s*',paragraph) else before[-1]
                symbol=entities[subject.group()];weight=registry[symbol].get('capacity_weight');expected=round(weight*100,2) if weight is not None else None
                if expected is None or abs(float(m.group(1))-expected)>.025:errors.append(f'{symbol}引用容量{m.group(1)}%，输入权益比例{weight}换算为{expected}%（1表示100%）')
    for claim in claims:
        symbol=claim.get('symbol');field=claim.get('field');quote=claim.get('quote','')
        value=claim.get('value');facts=registry.get(symbol,{})
        if field=='price' and 'price' not in facts:field='close'
        if field=='amount_yuan' and '亿元' in quote and type(value) in (int,float):field='amount';value/=1e8
        if not quote or quote not in text or symbol not in registry or field not in facts:
            errors.append('转写事实引用缺原文/输入字段');continue
        context=text[max(0,text.find(quote)-140):text.find(quote)+len(quote)]
        refs=list(pattern.finditer(context));subject=entities[refs[-1].group()] if refs else None
        if (not mentioned(quote,symbol,registry[symbol]) and subject!=symbol) or not same(value,facts[field]):errors.append(f'{symbol}.{field}转写引用与输入不一致')
    return list(dict.fromkeys(errors))


def manual_quote_present(reference,text):
    if reference in text:return True
    quotes=re.findall(r'["“]([^"”]+)["”]',reference)
    if quotes:return all(q in text for q in quotes)
    plain=re.sub(r'[（(][^（）()]*?(?:不支持|未支持|无对应字段|仅人工参考)[^（）()]*[）)]$','',reference).strip()
    return bool(plain) and plain in text


def normalize_percent(predicate,text):
    if predicate.get('field')!='gap_pct' or type(predicate.get('value')) not in (int,float):return
    quoted=[]
    for match in re.finditer(r'(?:gap_pct|涨幅)\s*([<>≥≤=在至到超+\-−0-9.%\s]{1,28})',text):
        quoted.extend(float(v.replace('−','-'))/100 for v in re.findall(r'([+\-−]?\d+(?:\.\d+)?)\s*%',match.group(1)))
    value=predicate['value']
    if not any(abs(value-v)<1e-10 for v in quoted) and any(abs(value-v*100)<1e-10 for v in quoted):predicate['value']=value/100


def compile_available_clauses(rows,registry,allowed,*,indices=(),market_ready=True,text='',themes=None):
    """Resolve exact input names; retain unsupported clauses as manual notes."""
    from copy import deepcopy
    from trader.screenplay_conditions import INDICES,MARKET,clause_members
    permitted={'price','open','high','low','previous_close','gap_pct','open_gap_pct','high_gap_pct','low_gap_pct','volume_shares','amount_yuan','at_limit_up','at_limit_down','limit_up_count','limit_down_count','ma5','ma10','upper_limit','lower_limit','touched_limit_up','theme_limit_up_count'}
    from trader.recognition import FIELDS
    permitted|=FIELDS
    aliases={}
    for symbol,facts in registry.items():
        for label in (symbol,symbol[2:],facts.get('name')):
            if label:aliases.setdefault(label,set()).add(symbol)
    compiled=[];manual=[]
    if isinstance(rows,dict):rows=[rows]
    elif not isinstance(rows,list):rows=[] if rows is None else [rows]
    for original in rows:
        clause=deepcopy(original)
        try:
            if not isinstance(clause,dict):raise ValueError('认法未提供字段对象')
            wrapped=clause.get('conditions',[])
            if len(wrapped)==1 and isinstance(wrapped[0],dict) and 'members' in wrapped[0] and 'count_at_least' in wrapped[0]:
                clause.update(wrapped[0]);clause.pop('conditions',None);clause.pop('symbol',None)
            for member in clause_members([clause]):
                symbol=member.get('symbol');matches=aliases.get(symbol,set())
                if len(matches)==1:symbol=member['symbol']=next(iter(matches))
                if symbol and symbol.startswith('$theme:') and themes is not None and symbol[7:] not in themes:raise ValueError('题材不在本次输入名单')
                if symbol in INDICES and symbol not in indices:raise ValueError('该日指数分钟未就绪')
                if symbol==MARKET and not market_ready:raise ValueError('该日市场计数未就绪')
                for predicate in member.get('conditions',[]):
                    predicate['field']={'ever_limit_up_today':'touched_limit_up','曾触板':'touched_limit_up','炸板':'broken_board','回封':'resealed'}.get(predicate.get('field'),predicate.get('field'))
                    normalize_percent(predicate,text)
            screenplay._clauses([clause],allowed,required=False)
            if any(p['field'] not in permitted for m in clause_members([clause]) for p in m['conditions']):raise ValueError('字段未支持')
        except (ValueError,KeyError,TypeError) as exc:
            manual.append(dict(transcribed_clause=original,reason=str(exc),status='仅人工参考'))
        else:compiled.append(clause)
    return compiled,manual


def t_action_errors(action,quote,text):
    from trader.t_orders import normalize
    try:normalize(action)
    except (ValueError,KeyError,TypeError) as error:return [str(error)]
    errors=[]
    sequence='先买后卖' if action['sequence']=='buy_sell' else '先卖后买'
    if not quote or quote not in text or '做T' not in quote or sequence not in quote:errors.append('做T须引用原文完整顺序')
    if not any(same(action['quantity'],float(n)) for n in re.findall(r'(\d+(?:\.\d+)?)\s*股',quote)):errors.append('做T股数未写在原动作段')
    for side,word in (('buy','买'),('sell','卖')):
        leg=action['execution'][side];basis=leg.get('basis','')
        if not basis or basis not in quote or word not in basis or not any(same(leg['limit_price'],n) for n in quoted_numbers(basis,'price')):errors.append('做T两腿限价须各自引用原文买/卖句')
        if any(str(leg[k]) not in basis for k in ('start','end')):errors.append('做T腿时段未写在对应原句')
        if leg.get('unresolved_text') or action.get('manual_reference'):errors.append('做T仍有人工硬条件')
    return errors

def global_weight_sources(text):
    result=[];prefix=True;global_section=False
    for line in text.splitlines():
        if re.match(r'^\s*#{1,2}\s',line):global_section=bool(re.search('仓位|持仓|执行总则|执行纪律|买点|统一计划',line))
        if re.match(r'^\s*(?:#{1,6}\s*)?(?:\*\*)?S[123](?!\d)',line):prefix=False;global_section=False
        if not (prefix or global_section):continue
        for quote in re.split('[。；]',line):
            for pattern in (r'(?:全部|所有|一律)[^。；\n]{0,16}?新买\s*(?:[，,]\s*)?(?:都|均|一律|每支|每只|单支|单股|单票)?\s*(\d+(?:\.\d+)?)\s*[%％]',r'新买\s*(?:入)?\s*(?:一律|全部|所有|均|每支|每只|单支|单股|单票)\s*(\d+(?:\.\d+)?)\s*[%％]'):
                match=re.search(pattern,quote)
                if match:
                    row=dict(value=float(match[1])/100,quote=quote.strip())
                    if row not in result:result.append(row)
    return result if len({r['value'] for r in result})==1 else []

def quote_scope_ok(quote,text,branch):
    if not quote or quote not in text:return False
    if branch not in ('S1','S2','S3'):return True
    only=set(re.findall(r'仅\s*(S[123])',quote))
    if only and branch not in only:return False
    events=[]
    try:
        events.extend((text.index(s['source_text']),s['id']) for s in prose_scenarios(text))
    except ValueError:pass
    offset=0
    for line in text.splitlines(keepends=True):
        if re.match(r'^\s*#{1,2}\s',line) and re.search('持仓|仓位|对不上号|全局|统一计划|执行总则|买点|订单明细|执行计划',line):events.append((offset,None))
        repeated=re.match(r'^\s*(?:#{1,6}\s*)?(?:\*\*)?(S[123])(?=[（(:：｜|·\s])',line)
        if repeated:events.append((offset,repeated[1]))
        group=re.match(r'^\s*(?:\*\*)?(S[123])[^\n]*仅\s*\1',line)
        if group:events.append((offset,group[1]))
        offset+=len(line)
    events.sort(key=lambda r:r[0]);position=text.find(quote)
    while position>=0:
        owner=None
        for at,label in events:
            if at>position:break
            owner=label
        if owner in (None,branch):return True
        position=text.find(quote,position+1)
    return False

def source_entry_type(quote,execution):
    from trader.order_transcription import contract_alternative
    fragment=contract_alternative(quote,execution)
    labels=re.findall(r'买型(?:[（(][^）)]*[）)])?[：:]\s*([^\n。；;｜／]+)',fragment)
    aliases={'低吸':'分歧低吸','打板':'打板/接力','接力':'打板/接力','尾盘低吸':'尾盘买/低吸套利','低吸套利':'尾盘买/低吸套利','尾盘买':'尾盘买/低吸套利'}
    if not labels:
        labels=re.findall(r'(尾盘低吸(?:套利)?|尾盘买/低吸套利|分歧低吸|主升趋势|打板/接力|中线好价格)\s*[：:（(｜]',fragment)
    result=set()
    for label in labels:
        label=label.strip('* `-')
        canonical=[name for name in screenplay.conditions.ENTRY_TYPES if name in label]
        if len(canonical)==1:result.add(canonical[0]);continue
        if canonical:continue
        for alias in sorted(aliases,key=len,reverse=True):
            if label.startswith(alias):result.add(aliases[alias]);break
    return next(iter(result)) if len(result)==1 else None


def prepare_transcription(body,text,registry,allowed,*,indices=(),market_ready=True,themes=None):
    """Normalize format only; incomplete orders remain explicit manual notes."""
    from copy import deepcopy
    body=deepcopy(body);refs=body.get('action_sources',[]);numbers0=[s.get('branch') for s in refs if type(s.get('branch')) is int]
    if 0 in numbers0 and all(0<=n<len(body.get('scenarios',[])) for n in numbers0):
        for source in refs:
            if type(source.get('branch')) is int:source['branch']=body['scenarios'][source['branch']]['id']
    sources={(s['branch'],s['index']):s.get('quote','') for s in refs};updated=[];global_weights=global_weight_sources(text)
    heads=list(re.finditer(r'(?m)^\s*(?:(?:#{1,6}\s*)?(?:\*\*)?(?:(?:订单|买点|计划单)\s*)?(?:\d+[.、）):：]|[①②③④⑤⑥⑦⑧⑨⑩])[^\n]*(?:SH|SZ|BJ)\d{6}[^\n]*|[-+]\s+\*\*(?:SH|SZ|BJ)\d{6}[^\n]*(?:低吸|买型|单价|限价|买入|卖出)[^\n]*)',text))
    passages=[]
    for i,head in enumerate(heads):
        end=heads[i+1].start() if i+1<len(heads) else len(text)
        tail=text[head.end():end]
        boundary=re.search(r'(?m)^\s*(?:#{1,6}\s|\*\*(?:不买|观察指引|仓位|对不上号|S[123][^\n]*仅))',tail)
        if boundary:end=head.end()+boundary.start()
        passages.append(text[head.start():end].strip())
    branches=[(b['id'],b) for b in body.get('scenarios',[])]
    branches += [(p['sleeve']+':'+p['symbol']+':'+label,p[label]) for p in body.get('holding_branches',[]) for label in ('expected','better','worse')]
    aliases={'打板':'打板/接力','接力':'打板/接力','打板接力':'打板/接力','低吸套利':'尾盘买/低吸套利','尾盘买':'尾盘买/低吸套利','尾盘低吸':'尾盘买/低吸套利','尾盘买·低吸套利':'尾盘买/低吸套利'}
    for identity,branch in branches:
        manual=branch.get('manual_reference',[]);manual=manual if isinstance(manual,list) else [manual]
        for field in ('recognition','invalidations'):
            branch[field],notes=compile_available_clauses(branch.get(field,[]),registry,allowed,indices=indices,market_ready=market_ready,text=text,themes=themes);manual.extend(notes)
        if isinstance(branch.get('candidates'),list):
            outside=[s for s in branch['candidates'] if isinstance(s,str) and re.fullmatch(r'(?:SH|SZ|BJ)\d{6}|\d{6}\.(?:SH|SZ|BJ)',s) and s not in allowed]
            for symbol in outside:manual.append(dict(observed_candidate=symbol,status='仅人工参考',reason='无本次可交易输入，不生成该证券委托'))
            branch['candidates']=[s for s in branch['candidates'] if s not in outside]
        actions=[];contracts=set()
        for i,action in enumerate(branch.get('actions',[])):
            quote=sources.get((identity,i),'');symbol=action.get('symbol');limit=action.get('execution',{}).get('limit_price')
            full=[p for p in passages if quote_scope_ok(p,text,identity) and mentioned(p.splitlines()[0],symbol,registry.get(symbol,{})) and
                  (type(limit) not in (int,float) or any(same(limit,v) for v in quoted_numbers(p,'price'))) and
                  all(clock in p for clock in (action.get('execution',{}).get('start'),action.get('execution',{}).get('end')) if isinstance(clock,str)) and
                  (action.get('action') not in ('buy','add') or any(same(action.get('target_weight'),float(v)/100) for v in re.findall(r'(\d+(?:\.\d+)?)\s*[%％]',p)) or action.get('action')=='buy' and any(same(action.get('target_weight'),w['value']) for w in global_weights))]
            if len(full)==1:quote=full[0]
            if symbol not in allowed:
                manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='该证券不在本次可交易输入，不能由代码申请ETF例外'));continue
            if action.get('action')=='做T':
                errors=t_action_errors(action,quote,text)
                if not mentioned(quote,symbol,registry.get(symbol,{})):errors.append('做T原句股票不对应')
                if errors:manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='；'.join(errors)));continue
                updated.append(dict(branch=identity,index=len(actions),quote=quote));actions.append(action);continue
            if action.get('action') in ('buy','add') and re.search(r'买型二选一|交易员锁定后仅执行一种|交易员于[^\n]*锁定',quote):
                manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='原交易员尚未选定买型、单价或时段，不由转写器代选'));continue
            if action.get('action')!='hold' and (type(limit) not in (int,float) or limit<=0):
                manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='该转写未提供有效限价，不代填价格'))
                continue
            ex=action.get('execution',{})
            for role in ('when','valid_when','void_when','gates'):
                if isinstance(ex.get(role),dict):ex[role]=[ex[role]]
                if not isinstance(ex.get(role,[]),list):raise ValueError('订单条件须为对象数组')
                unsupported=[p for p in ex.get(role,[]) if not isinstance(p,dict)]
                if unsupported:
                    ex[role]=[p for p in ex[role] if isinstance(p,dict)]
                    ex['unresolved_text']='转写仅有文字时段，尚未保留完整原单条件：'+str(unsupported)
                wrapped=[p for p in ex.get(role,[]) if isinstance(p,dict) and ('conditions' in p or 'members' in p or 'any_of' in p)]
                if not wrapped:continue
                compiled,notes=compile_available_clauses(wrapped,registry,allowed,indices=indices,market_ready=market_ready,text=text,themes=themes)
                ex[role]=[p for p in ex[role] if p not in wrapped]+compiled;manual.extend(notes)
                if notes:ex['unresolved_text']='原订单的时间/跨股硬条件未编译，保留人工确认'
            action['entry_type']=aliases.get(action.get('entry_type'),action.get('entry_type'))
            for field in ('when','valid_when','void_when'):
                for predicate in screenplay.conditions.iter_predicates(action.get('execution',{}).get(field,[])):normalize_percent(predicate,text)
            types=[entry for entry in screenplay.conditions.ENTRY_TYPES if entry in (action.get('entry_type') or '')]
            if len(types)==1:action['entry_type']=types[0]
            if not quote or quote not in text or not mentioned(quote,symbol,registry.get(symbol,{})):
                excerpts=[line.strip() for line in text.splitlines() if len(line.strip())>=12 and line.strip() in quote and mentioned(line,symbol,registry.get(symbol,{}))]
                if excerpts:quote=max(excerpts,key=len)
                else:
                    plans=[]
                    for line in text.splitlines():
                        if not re.match(r'^\s*(?:\*\*)?(?:订单|单)?\d+(?:\*\*)?[）):：.]',line):continue
                        subject=re.split(r'买|加仓|减仓|卖',line,maxsplit=1)[0]
                        prices=[float(v) for v in re.findall(r'限价\s*(?:[（(]计划价[）)]\s*)?(\d+(?:\.\d+)?)',line)]
                        weights=[float(v)/100 for v in re.findall(r'(\d+(?:\.\d+)?)\s*%',line)]
                        if mentioned(subject,symbol,registry.get(symbol,{})) and any(same(limit,v) for v in prices) and any(same(action.get('target_weight'),v) for v in weights):plans.append(line.strip())
                    if len(plans)==1:quote=plans[0]
            if action.get('action')!='hold' and (not quote or not quote_scope_ok(quote,text,identity)):
                manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='转写未能对应完整原动作段，不生成订单'))
                continue
            if quote and any(not manual_quote_present(q,text) for q in action.get('manual_reference',[])):
                manual.append(dict(original_transcription_note=action['manual_reference'],source_quote=quote,status='仅人工参考',reason='转写注释非逐字原文；以完整原动作段保留人工条件'))
                action['manual_reference']=[quote]
            if action.get('action') in ('buy','add'):
                entry=source_entry_type(quote,action.get('execution',{}))
                if entry:action['entry_type']=entry
                errors,_=check_conversion(text,dict(scenarios=[dict(id=identity,actions=[action])],action_sources=[dict(branch=identity,index=0,quote=quote)]),registry,allow_manual_reference=True)
                if any('未写在原动作段' in error or '仓位未按原动作段' in error or '买型未在原动作段' in error for error in errors):
                    manual.append(dict(transcribed_action=action,source_quote=quote,status='仅人工参考',reason='原动作段未明确该转写的执行价、仓位或买型，不代填订单'))
                    continue
            import json
            execution={k:v for k,v in action.get('execution',{}).items() if k!='basis'}
            contract=json.dumps([quote,*[action.get(k) for k in ('symbol','sleeve','action','entry_type','target_weight','theme_id')],execution,action.get('manual_reference')],ensure_ascii=False,sort_keys=True)
            if action.get('target_weight',1)<=.05 and contract in contracts:
                branch.setdefault('transcription_duplicates',[]).append(dict(source_index=i,reason='同一原文、价格仓位买型时段及全部执行条件重复'))
                continue
            contracts.add(contract)
            updated.append(dict(branch=identity,index=len(actions),quote=quote));actions.append(action)
            if action.get('action')=='buy' and any(same(action.get('target_weight'),w['value']) for w in global_weights):updated[-1]['weight_source']=next(w['quote'] for w in global_weights if same(action['target_weight'],w['value']))
        branch['actions']=actions;branch['manual_reference']=manual
    body['action_sources']=updated
    return body


def check_conversion(text,converted,registry,*,allow_manual_reference=False):
    """Executable numeric choices must occur in the original action passage."""
    errors=fact_errors(text,registry,converted.get('fact_claims',[]));sources=converted.get('action_sources',[]);weights=global_weight_sources(text)
    indexed={(r['branch'],r['index']):r.get('quote','') for r in sources}
    conflicts=[]
    for branch in screenplay.branches(converted):
        if branch.get('uncompiled'):
            if branch.get('actions') or not branch.get('uncompiled_reason'):errors.append('未编译分支必须写原因且没有执行动作')
            continue
        for i,action in enumerate(branch.get('actions',[])):
            if not isinstance(action,dict):errors.append('转写动作用对象，禁止猜列');continue
            if action.get('action')=='hold':continue
            symbol=action.get('symbol');quote=indexed.get((branch['id'],i),'')
            if symbol not in registry or not quote or not quote_scope_ok(quote,text,branch['id']) or not mentioned(quote,symbol,registry.get(symbol,{})):
                errors.append(f'{branch["id"]}/{i}订单缺对应推演原句');continue
            values=numbers(quote);ex=action.get('execution',{})
            if action.get('action')=='做T':
                errors.extend(t_action_errors(action,quote,text));continue
            numeric=[('price',ex.get('limit_price'))]+[(p.get('field','price'),p['value']) for p in ex.get('when',[]) if type(p.get('value')) in (int,float)]
            for field,value in numeric:
                if value is not None and not any(same(value,n) for n in quoted_numbers(quote,field)):errors.append(f'{symbol}订单数值{value}未写在原动作段')
            if action.get('action') in ('buy','add'):
                percentages=[float(v)/100 for v in re.findall(r'([0-9]+(?:\.[0-9]+)?)\s*[%％]',quote)]
                global_weight=action['action']=='buy' and any(same(action['target_weight'],w['value']) for w in weights)
                if not any(abs(v-action['target_weight'])<1e-8 for v in percentages) and not global_weight:errors.append(f'{symbol}仓位未按原动作段转写')
                entry=action.get('entry_type','')
                if entry not in screenplay.conditions.ENTRY_TYPES:
                    errors.append(f'{symbol}买型未在原动作段明确为支持的五类（转写值{entry}）');continue
                section=re.search(re.escape(branch['id'])+r'.*?(?=S[123][（(]|$)',text,re.S)
                section=section.group() if section else quote
                types=[x for x in ('分歧低吸','尾盘买/低吸套利','主升趋势','打板/接力','中线好价格') if x in section]
                assignment=any(mentioned(line,symbol,registry[symbol]) and re.search(r'属|买型为|买型是',line) and entry in line for line in re.split(r'[。；\n]',text))
                labels=(symbol,symbol[2:],registry[symbol].get('name',symbol))
                assignment=assignment or any(re.search(re.escape(label)+r'[^，,。；\n（）()]{0,20}[（(]'+re.escape(entry)+r'[）)，,；;\s]',text) for label in labels)
                assignment=assignment or any(re.search(re.escape(label)+r'[）)\s—–-]*'+re.escape(entry)+r'[）)，,；;\s]',text) for label in labels)
                assignment=assignment or source_entry_type(quote,ex)==entry
                alias_type=entry=='打板/接力' and re.search(r'打板|接力',quote) or entry=='尾盘买/低吸套利' and re.search(r'低吸套利|尾盘买|尾盘低吸',quote)
                if entry not in quote and not alias_type and types!=[entry] and not assignment:errors.append(f'{symbol}买型未在原动作段或原文明确归属中出现')
                if not allow_manual_reference and re.search(r'买一|承接连续|分时均价|均价线|板块仍有.*封住|涨停梯队|回封.*或|或.*回封',quote):errors.append(f'{symbol}原动作有未接通硬条件，不能只留下价格子集执行')
                if allow_manual_reference and any(not manual_quote_present(q,text) for q in action.get('manual_reference',[])):errors.append(f'{symbol}人工参考必须保留原文引句')
                condition_quote=re.split(r'卖法[：:]',quote,maxsplit=1)[0]
                if allow_manual_reference and re.search(r'买一|承接连续|分时均价|均价线|回封.*或|或.*回封',condition_quote) and not (action.get('manual_reference') or branch.get('manual_reference')):errors.append(f'{symbol}未支持原句须标仅人工参考，不得无说明丢弃')
                concerns=[s for s in re.split(r'[。；\n]',text) if mentioned(s,symbol,registry[symbol]) and re.search(r'尾段|出货|不接力|不追高|不追涨|禁止追',s) and not re.search(r'并非|不是|不能认定',s)]
                chasing=action.get('entry_type')=='打板/接力'
                if concerns and chasing:
                    explained=any(r.get('symbol')==symbol and r.get('concern_quote') in text and r.get('action_quote') in text and r.get('explanation_quote') in text and len(r.get('explanation_quote',''))>=12 and re.search('因为|依据|但|例外',r['explanation_quote']) for r in converted.get('conflict_explanations',[]))
                    if not explained:conflicts.append(dict(symbol=symbol,branch=branch['id'],index=i,reason='看空尾段/出货/不追与接力动作直接冲突，原文缺例外理由'))
    return errors,conflicts
