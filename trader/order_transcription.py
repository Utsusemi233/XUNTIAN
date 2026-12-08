"""Copy an order's explicit gates without changing the trader's contract.

The callback is supplied by the caller, so named replay and live adapters can
use the same schema without this module opening a model connection.
"""
from copy import deepcopy
import re
from . import conditions
from .recognition import DICTIONARY

SYSTEM='''你只转写已锁定订单的执行条件，不作交易决定。逐订单输出JSON {orders:[{id,conditions:[{role:"when/valid_when/void_when",clause:完整认法对象,quote:原段逐字连续引句}],manual_reference:[无法量化的硬条件原句]}]}，每个输入id恰好一次。同股A/B只转与本单价/买型/时段对应的一种（有selected_alternative则按提示）及父段共用硬条件，不混另一方案。source保留完整父段，不能遗漏互斥等共用约束；未接通的成交互斥硬条件也须留manual_reference，不可丢弃。
锁定的证券/方向/限价/仓位/买型/时段均不改。限价只是撮合价，不能自动增添price<=限价或price>=限价触发；原稿明确要先站上/跌破才挂单时才转when。when各项AND，命中后锁存，不持续重验；valid_when各项AND，存续中持续成立；void_when各项OR，命中撤单。各clause.conditions内部AND，OR用count_at_least组。跨股条件放该订单，不扩展成整分支。原文所有硬触发/撤单完整转写；卖法中新买次日才可执行的卖出，不当作今日买单撤销条件。
clause:{at:"HH:MM",until:"HH:MM",symbol,conditions:[{field,op,value}或{field,op,value_field}],mode:"current/ever",duration_minutes:可选整数}；跨股至少N只:{at,until,count_at_least:N,members:[{symbol,conditions}]}；同股或不同时段的OR用{any_of:[完整clause,完整clause]}，禁止拆成两个AND when。op gte/lte/gt/lt/eq。字段仅price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan/ma5/ma10/ma20/ma60/ma250/high20/low20/high60/low60/high_ytd/low_ytd/box_high/box_low/support/resistance/upper_limit/lower_limit/auction_gap_pct/auction_amount_ratio/amount_progress_ratio/at_limit_up/at_limit_down/touched_limit_up/broken_board/resealed，指数ETF用SH000300/SZ399006。布尔value用true/false，不用1/0。原“今日未曾涨停”“at_limit_up mode:ever=false”用touched_limit_up eq false（截至已见栏未触板），不是曾经有一刻没涨停。
无另定时段按锁定订单起止；仅某时点竞价条件用竞价时点至原文要求时点、mode:ever，开盘代理没有09:25值则未知，不提前认定。今早已发生的撤单阈值用ever以免随后反弹恢复失效订单；全日未满足不等于曾满足。翻红用price>previous_close；高开用auction_gap_pct小数；竞价额比auction_amount_ratio。炸板撤单用broken_board eq true，不是从开盘未封板就撤。已由订单end覆盖的“XX:XX未成交撤”是正常到期，不是manual_reference。原稿未要求先站上等的普通限价单when=[]。不补无阈值的企稳、回升比较；不能编译的硬条件保留manual_reference，该单等待人工，其它单照常。quote仅该条件原话，不把整段限价数字充当触发出处。不能借别的剧本、改变AND/OR、把盘中常数当未来值。'''+DICTIONARY


def contract_alternative(source,execution):
    """Point to an exact alternative without deleting its parent's constraints."""
    lines=[line for line in source.splitlines() if re.search(r'(?:限价|单价)[：:]?\s*(?:\*\*)?\d',line)]
    if len(lines)<2:return source
    exact=[]
    for line in lines:
        prices=re.findall(r'(?:限价|单价)[：:]?\s*(?:\*\*)?(\d+(?:\.\d+)?)',line)
        clocks=re.findall(r'\d{2}:\d{2}',line)
        if len(prices)==1 and abs(float(prices[0])-execution['limit_price'])<1e-7 and all(execution[k] in clocks for k in ('start','end')):exact.append(line)
    return exact[0] if len(exact)==1 else source


def order_source(source,execution):
    """Legacy focused source, retaining any shared parent constraint."""
    if re.search('互斥|合计仓位|共用|另一|均撤|都撤|一律.*撤',source):return source
    return contract_alternative(source,execution)


def apply_orders(contracts,response):
    """Validate references and return condition-only replacements by caller ID."""
    rows=response.get('orders') if isinstance(response,dict) else None
    expected={c['id']:c for c in contracts}
    if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):raise ValueError('逐单转写 orders 须为对象列表')
    if len(rows)!=len(expected) or {r.get('id') for r in rows}!=set(expected):raise ValueError('逐单转写漏单/重单或改变订单ID')
    result={}
    for row in rows:
        original=expected[row['id']];quote=original['source'];ex=deepcopy(original['execution'])
        for role in ('when','valid_when','void_when','gates'):ex.pop(role,None)
        ex.pop('unresolved_text',None)
        for item in row.get('conditions',[]):
            role=item.get('role');excerpt=item.get('quote');clause=item.get('clause')
            if role not in ('when','valid_when','void_when') or not isinstance(excerpt,str) or not excerpt or excerpt not in quote:raise ValueError('条件须引用本单原话和已实现角色')
            if not isinstance(clause,dict):raise ValueError('订单条件须为完整认法对象')
            if 'any_of' in clause and not re.search('或|任一',excerpt):raise ValueError('OR须有原文或/任一依据')
            for predicate in conditions.iter_predicates([clause]):
                value=predicate.get('value');field=predicate.get('field','')
                if type(value) in (int,float):
                    numbers=[float(v) for v in re.findall(r'(?<![A-Za-z])[+-]?\d+(?:\.\d+)?',excerpt)]
                    if field.endswith('_pct'):numbers += [float(v)/100 for v in re.findall(r'([+-]?\d+(?:\.\d+)?)\s*[%％]',excerpt)]
                    if field=='amount_yuan':
                        numbers += [float(v)*{'万':1e4,'亿':1e8}[unit] for v,unit in re.findall(r'(\d+(?:\.\d+)?)\s*(万|亿)',excerpt)]
                    # Implicit zero is permitted only for a sign explicitly named.
                    if value==0 and re.search('翻红|翻绿|平开',excerpt):numbers.append(0.)
                    if not any(abs(value-v)<1e-7 for v in numbers):raise ValueError(f'逐单条件数字无原话出处：{field}={value}')
                if field=='price' and 'value' in predicate and predicate['value']==ex.get('limit_price') and re.search('限价',excerpt) and not re.search('站上|跌破|突破|回踩|现价|价格|price|≥|≤|>=|<=|高于|低于',excerpt):raise ValueError('不能把限价自动变成触发条件')
            conditions.normalize_conditions([clause])
            ex.setdefault(role,[]).append(deepcopy(clause))
        notes=row.get('manual_reference',[])
        if not isinstance(notes,list):raise ValueError('人工硬条件须为列表')
        manual=[]
        for note in notes:
            # A buy-type label is metadata, not an extra unpriced gate. Flash
            # sometimes adds its own "no quantified threshold" explanation.
            prefix=note.split('：',1)[0].strip('* `') if isinstance(note,str) else ''
            label=r'(?:主升趋势(?:回踩)?低吸|分歧低吸|尾盘(?:买|低吸)(?:套利)?|低吸套利|中线好价格|打板(?:/接力|接力)?|接力|低吸)(?:[（(](?:不追一字|不打板|限价|排板)[）)])?'
            if prefix and prefix in quote and re.fullmatch(label,prefix):continue
            # Unquoted model gloss can never remove a hard condition. Retain
            # the whole original order as unresolved rather than guessing it.
            original=note if isinstance(note,str) and note and note in quote else quote
            if original not in manual:manual.append(original)
        if manual:ex['unresolved_text']='；'.join(manual)
        ex['basis']=quote
        result[row['id']]=(ex,manual)
    return result
