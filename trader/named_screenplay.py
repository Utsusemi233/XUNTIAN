"""Production named screenplay: author once in Chinese, then transcribe its orders."""
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from . import screenplay,screenplay_conditions
from .recognition import DICTIONARY
from . import stance_positions,plan_defaults
from .rule29.model_prose_guards import prose_errors
from .rule29.model_real_checks import check_conversion, fact_errors, probability_units, prose_scenarios

PRO = """按形成法先对账，中文推演约2000字。看多看空各两条、立场、时间节奏。标题独占一行如 S1（概率40%），2—3支合计100%。各支写前提、认法、失效，独立“候选：”行列3—5只front代码及买型卖法。订单须有代码、五买型、权益5—12%、时段、触发、固定限价、撤单、次日卖法。逐仓三态、未匹配应对。新买最早下一交易日卖。
每个买点写明买价、上方第一压力、下方第一支撑、空间=压力−买价（元及占买价%）、赔率=空间÷（买价−支撑）；空间<7%说明理由，缺依据标缺。卖法写明哪处压力不过就卖。
按词典，各支第一条认法尽量用09:25可判的核心股竞价高低开或成交额。开盘代理等首栏完成。认法、失效各至少一条写全HH:MM至HH:MM、代码、比较及阈值。组内至少N只列成员。全市场已见涨跌停数为下界。定性证据列人工参考，保留下单硬条件。"""
FLASH = """把交易员原文转写为JSON，只转写。顶层story:[{fact,inference}]一至五条、bullish、bearish、stance、scenarios、holding_branches、unmatched:{plan,buy_when}、revision_reason、action_sources。每个市场分支{id:S1/S2/S3,probability,premise,candidates:[原股票代码],recognition,invalidations,manual_reference:[原文],actions}。认法全部满足，失效任一句即撤，每条附quote原句；标量格式{at,until,symbol,conditions:[{field,op,value}],quote}。field用price/open/high/low/gap_pct等真实字段，gap_pct用小数。指数用SH000300/SZ399006。按共享匹配器说明转写组合及已发生的涨跌停数。不能量化的原句放manual_reference；若是下单必需条件未编译，保留认法但该动作只作人工参考。禁止降级硬约束后排单。候选不是订单。actions对象必须含symbol、sleeve(trial或原仓)、action、entry_type(原五买型)、target_weight小数、theme_id、reason、exit_plan、execution:{type:limit,start,end,limit_price,when:[{field,op,value}],basis}。action_sources逐单{branch,index:0起,quote:原文该单完整连续段落含代码、仓位、时段、限价、买型}。holding_branches逐仓{symbol,sleeve,expected,better,worse}，各含认法、动作；空仓给[]。禁止自行创造持仓、限价或概率；原文无法转写的动作保留原句作人工参考。"""

TODAY=r'(?:当[天日]|今[天日]|同日|买入日|买入当日|日内|T日|该日)'
SELL=r'(?:卖(?:出|掉|光)?(?!法|点|盘|压|方)|平仓|清仓|了结|兑现|离场|出清|砍仓|止盈|止损|退出|出局|减半|走人)'
NEW=r'(?:新(?:买(?:入)?|开|建|进|增|仓)|买入|建仓|开仓|加仓|低吸|打板|买进|试错|新单|买价)'
NEG=r'(?:不能|不可|不准|不应|不得|不许|禁止|无法|不允许|不做|不作|不考虑|不要|不予|不会|不)'
FUTURE=r'(?:次(?:一交易)?日|隔日|翌日|下一(?:个)?交易日|次交易日|第二天|明日|明天|T\+1)'
OLD=r'(?:旧仓|昨仓|昨日(?:持仓|底仓)|可卖(?:底仓|旧仓)|原有底仓)'


def dated_exit_text(text,day):
    if not day:return text
    session=datetime.fromisoformat(day).date()
    def relative(m):
        try:date=session.replace(year=int(m[1]) if m[1] else session.year,month=int(m[2]),day=int(m[3]))
        except ValueError:return m[0]
        return '次日' if date>session else '当日' if date==session else m[0]
    text=re.sub(r'(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日',relative,text)
    return re.sub(r'(?<![\d.])(?:(\d{4})[-/])?(\d{1,2})[-/](\d{1,2})(?![\d.%])'
                  r'(?=\s*(?:周|星期|可卖|起可卖|开盘|新买|买入|当日|最早|卖出|交收|[）)]))',relative,text)


def without_prohibitions(text):
    return re.sub(r'(?:严禁|禁止|禁|不得|不能|不可|不准|不允许|不许|不)(?:将|对|在)?'
                  r'(?:新买(?:入)?(?:的)?(?:股票|仓位|部分)?|新仓)?(?:在)?(?:当日|当天|日内|尾盘)?'
                  r'(?:就|再)?(?:卖出|卖掉|卖|了结|清仓|兑现|减半|减仓)', '遵守持仓交收时间',text)


def t1_errors(text, *, new_exit=False):
    errors=[]
    for paragraph in without_prohibitions(text).splitlines():
        sentences=re.split(r'[。；;！？]',paragraph)
        for i,line in enumerate(sentences):
            context='；'.join(sentences[max(0,i-1):i+1])
            for sell in re.finditer(SELL,line):
                before=line[:sell.start()]
                if re.search(NEG+r'(?:在)?(?:'+TODAY+r')?(?:[\u4e00-\u9fff]{0,3})?$',before):continue
                tail=line[sell.end():sell.end()+12]
                if sell.group()=='止损' and (re.match(r'(?:价|位|线|保留)',tail) or re.search(r'保留原?$',before)):continue
                if re.search(OLD+r'[^，,]{0,8}$',before) or re.match(r'(?:掉|出)?'+OLD,tail):continue
                # A following "尾盘" can belong to 次日, while an explicit 当日 resets the clock.
                clocks=list(re.finditer(FUTURE+'|'+TODAY,before))
                if clocks and re.fullmatch(FUTURE,clocks[-1].group()):continue
                timed=bool(clocks) or re.search(r'午后|尾盘|收盘前|当场|立即|随即|立刻|马上|买入后.{0,18}(?:就|即)',before)
                if not timed and not re.match(r'[^，,]{0,4}'+TODAY,tail):continue
                if new_exit or re.search(NEW,context) or re.search(r'失败.{0,6}(?:当日|当天)',line):
                    errors.append('T+1：'+line.strip()[:160]);break
    return errors


GROUP_SCHEMA = """组内至少N只用{at,until,count_at_least:N,members:[{symbol,conditions:[...]}],quote}；是否封板用at_limit_up/at_limit_down eq true。全市场已发生数的标的是$market，field为limit_up_count/limit_down_count。生产用沪深已完成分钟的已见数量为下界，缺失为未知，未证实不能写成0。"""


def production_payload(data,packet):
    payload=screenplay.model_input(data)
    if not packet:return payload
    payload['共享认法']=DICTIONARY
    payload.update(deepcopy(packet))
    levels=payload['压力支撑']['行']
    for symbol,rows in levels.items():
        if rows[0][0] is None:levels[symbol]=None
    # Keep all source receipts in the canonical daily input. The prompt uses
    # the rules and the ranked template applications directly.
    selection=payload['条件模板'];table=selection['templates']
    if isinstance(table,dict):
        cols=table['columns']
        keys=[k for k in ('template_id','name','position','evening_history','premise','recognition','action','invalidation','counterevidence') if k in cols]
        payload['条件模板']=dict(status=selection.get('status'),history_columns=selection.get('history_columns'),
                              columns=keys,rows=[[r[cols.index(k)] for k in keys] for r in table['rows']])
    return payload


def prepare_named_input(context,data,root):
    packet={};constants={}
    if context.get('information_cutoff') and '隔夜外围' in data:
        from .live_references import closing_inputs
        packet,constants=closing_inputs(context,data,root)
    view=deepcopy(data)
    liquidity={r['symbol']:r.get('amount5_mean_yuan') for r in context.get('universe',[])}
    for holding in view['持仓成本']['positions']:
        amount=liquidity.get(holding['symbol'])
        if amount is not None:holding['amount5_mean_yuan']=amount
    payload=production_payload(view,packet)
    audit=fit_author(author_prompt(data),payload)
    context['input_budget']=audit
    return view,payload,constants


def wire_bytes(system,payload):
    return len(system.encode('utf8'))+len(screenplay.compact(payload).encode('utf8'))


def fit_author(system,payload):
    size=wire_bytes(system,payload)
    return dict(limit=None,before=size,after=size,cuts=[])


def author_prompt(data):
    if '懦弱成本' not in data:return PRO
    from .entry_pricing import GUIDE
    prompt=PRO.replace('权益5—12%','每支至少两条完整试错单，各10%直接写在本分支内')+'\n'+stance_positions.GUIDE
    if data['今日事实'].get('execute_day','')>='2026-11-10':
        prompt=prompt.replace('；明确空仓除外','')
        prompt+='\n'+GUIDE+' 只写两个可交易分支，未匹配时的防守列文末。每支两只不同front，各一单。采用完整买型名（分歧低吸、主升趋势、尾盘买/低吸套利、打板/接力、中线好价格）。本次每支各用一个可实测的标量作认法和失效，各行明写时段、代码、字段、比较符、数值，不叠加定性门槛。每张单独占一行写买型、10%、时段、触发、原买点、限价、次日卖法。持仓逐只写原剧本前提；符合、超预期、不及各写一条分时价条件，保留原止损。仅浮盈且原前提继续成立才在检查点加至20%。'
    return prompt


def paid(*args,**kwargs):
    from .rule29.model_real_exam import paid as named_call
    return named_call(*args,production=True,**kwargs)


def receipt(record):
    return {k:record.get(k) for k in ('call_identity','model','thinking','input_bytes','timeout_seconds','reasoning_tokens','max_completion_tokens','usage','finished_at')}


def asserted_facts(text):
    # An explicitly retracted quote is not the author's asserted current value.
    text=re.sub(r'旧文(?:误引|错引|误写)\s*(?:MA\d+\s*=\s*[\d.]+[、，, ]*)+(?:无来源|有误|作废)', '',text,flags=re.I)
    return re.sub(r'(?:此前|先前|原先)(?:误引|错引|误写|误记)[^。；，\n]{1,30}(?:作废|有误|已撤回)', '',text)


def verify_clause(rule,passage):
    quote=rule.get('quote')
    if not isinstance(quote,str) or not quote or quote not in passage:
        raise ValueError('认法或失效缺本分支原句')
    # A copied subordinate clause may share the clock at the start of its sentence.
    if any(rule[k] not in quote for k in ('at','until')):
        sentences=[line.strip() for line in re.split(r'[。\n]',passage) if quote.rstrip('。') in line and all(rule[k] in line for k in ('at','until'))]
        if len(sentences)==1:quote=sentences[0];rule['quote']=quote
    cleaned=quote.replace('％','%').replace('−','-').replace('＋','+').replace('：',':')
    cleaned=re.sub(r'(?<=\d),(?=\d{3}(?:,|\D|$))','',cleaned)
    for key in ('at','until'):
        if rule[key] not in cleaned:raise ValueError('起止时刻必须明写在同一条认法原文：'+quote)
    indices={'SH000300':'沪深300','SZ399006':'创业板指'}
    figures=re.findall(r'(?<![0-9.])([+-]?\d+(?:\.\d+)?)\s*(%?)',cleaned)
    values=[float(n)/(100 if pct else 1) for n,pct in figures]
    for n,unit in re.findall(r'(\d[\d,]*(?:\.\d+)?)\s*(亿|万)(?:元)?',cleaned):
        values.append(float(n.replace(',',''))*(1e8 if unit=='亿' else 1e4))
    drawdowns=re.findall(r'(?:跌幅|下跌|回落|跌去|跌超|跌逾|跌破)[^，。；且或%]{0,12}?([0-9]+(?:\.[0-9]+)?)\s*%',cleaned)
    values.extend(-float(n)/100 for n in drawdowns)
    if 'members' in rule:
        minimum=rule.get('count_at_least')
        chinese={1:'一',2:'[二两]',3:'三',4:'四',5:'五'}
        if not isinstance(minimum,int) or not re.search(r'(?:至少|不少于|达到|≥)\s*(?:'+str(minimum)+'|'+chinese.get(minimum,str(minimum))+')',cleaned):
            raise ValueError('组内计数门槛与原句不符：'+quote)
    for member in rule.get('members',[rule]):
        sym=member['symbol']
        if sym==screenplay_conditions.MARKET:
            if not re.search('全市场|两市|全A',cleaned):raise ValueError('全市场计数缺统计范围')
        elif sym[2:] not in cleaned and not (sym in indices and indices[sym] in cleaned):
            raise ValueError('认法标的与原句不符：'+quote)
        for pred in member['conditions']:
            v=pred.get('value')
            if type(v) in (int,float) and not any(abs(float(v)-n)<1e-8 for n in values):
                raise ValueError('认法数值或百分数与原文不符：'+quote)



def transcribed_branches(raw):
    branches=raw['scenarios']
    detail=raw.get('branches',[])
    if detail and all(isinstance(row,str) for row in branches):
        declarations=[re.match(r'^\s*(S[123])\s*[（(](?:概率)?\s*(\d+(?:\.\d+)?)\s*%',row) for row in branches]
        if not all(declarations) or [m[1] for m in declarations]!=[row['id'] for row in detail]:
            raise ValueError('转写分支标题与明细不一致')
        for m,row in zip(declarations,detail):
            value=float(row['probability'])
            if not any(abs(v-float(m[2]))<1e-8 for v in (value,value*100)):raise ValueError('转写分支概率冲突')
        raw['scenarios']=detail
        return detail
    if detail and all('recognition' not in row for row in branches):
        index={b['id']:b for b in detail}
        if set(index)!={b['id'] for b in branches}:raise ValueError('转写分支编号冲突')
        for row in branches:
            extra=index[row['id']]
            if extra.get('probability',row['probability'])!=row['probability']:raise ValueError('转写分支概率冲突')
            row.update(extra)
    return branches


def canonical_clause(rule,passage):
    rule=deepcopy(rule)
    if 'any_of' in rule:
        return {'any_of':[canonical_clause(child,passage) for child in rule['any_of']]}
    predicates=rule.get('conditions',[])
    if len(predicates)==1 and predicates[0].get('field')=='count_at_least' and predicates[0].get('op')=='gte':
        group=predicates[0]
        rule={k:rule[k] for k in ('at','until','quote')}
        rule.update(count_at_least=group['value'],members=group['members'])
    for member in rule.get('members',[rule]):
        for pred in member['conditions']:
            if pred['field'] in ('change_pct','return_pct','pct_change') and re.search(r'昨收|当日涨幅|当日跌幅|涨跌幅',rule.get('quote','')):
                pred['field']='gap_pct'
    verify_clause(rule,passage)
    return rule


def quoted_action(action,quote,branch,text,registry,conflicts):
    from . import conditions
    ex=action['execution']
    if ex['type']!='limit' or any(ex[k] not in quote for k in ('start','end')):
        raise ValueError('转写限价单缺原起止时刻')
    entry_basis=re.split(r'(?:次日卖法|下一交易日(?:卖法|按)|卖法[：:])',ex.get('basis',''),maxsplit=1)[0]
    if re.search(r'始终|一直|未跌破|连续|全天不破',entry_basis) and not any(p.get('field')=='low' for p in ex.get('when',[])):
        raise ValueError('现价不能证明此前一直守住支撑')
    checked=deepcopy(action);checking=[]
    for pred in ex.get('when',[]):
        if pred['field'] in ('change_pct','pct_change','return_pct') and re.search('当日涨幅|涨跌幅|较昨收|全天涨幅',quote):
            pred['field']='gap_pct'
        conditions.predicate(pred)
        if pred['field']=='gap_pct':
            # The exam also verifies quotes, weights and conflicts. Normalize
            # percentage units here without admitting percentages as yuan prices.
            cleaned=quote.replace('−','-').replace('％','%')
            values=[float(x)/100 for x in re.findall(r'([+-]?\d+(?:\.\d+)?)\s*%',cleaned)]
            values.extend(-float(x)/100 for x in re.findall(r'跌幅\s*[≥><≤]?\s*(\d+(?:\.\d+)?)%',cleaned))
            if not any(abs(pred['value']-v)<1e-8 for v in values):raise ValueError('涨幅阈值缺同单位原文')
        else:checking.append(pred)
    checked['execution']['when']=checking
    check=dict(scenarios=[dict(id=branch,actions=[checked])],holding_branches=[],
               action_sources=[dict(branch=branch,index=0,quote=quote)],conflict_explanations=conflicts)
    errors,concerns=check_conversion(asserted_facts(text),check,registry)
    if errors or concerns:raise ValueError(str((errors+concerns)[:2]))


def validate_conversion(text,raw,context,data,registry,*,partial=False):
    raw=deepcopy(raw)
    from . import sell_by_entry
    new_exits=data['今日事实'].get('execute_day','')>=sell_by_entry.FIRST_SESSION
    if new_exits:
        errors=sell_by_entry.prose_errors(text,data['持仓成本']['positions'])
        if errors:raise ValueError(errors[0])
    bold='懦弱成本' in data
    source={s['id']:s for s in prose_scenarios(text)}
    branches=transcribed_branches(raw)
    probability_units(branches,text)
    if len(branches)!=len(source) or {s['id'] for s in branches}!=set(source):
        raise ValueError('转写丢失或重复分支')
    front={r['symbol']:r for g in data['前三题材'] for r in g['front']}
    allowed=set(registry)|set(data['持仓成本']['monitors'])|{r['symbol'] for r in data['持仓成本']['positions']}
    orders={(r['branch'],r['index']):r.get('quote','') for r in raw.get('action_sources',[])}
    for branch in branches:
        passage=source[branch['id']]['source_text'];branch['source_text']=passage
        notes=branch.setdefault('manual_reference',[])
        if not isinstance(notes,list):raise ValueError('仅人工参考项须列出原句')
        # The complete author passage remains available even if Flash paraphrased a note.
        notes[:]=[q for q in notes if isinstance(q,str) and q and q in passage]
        if new_exits:
            from .entry_pricing import only_veto
            notes[:]=[q for q in notes if not only_veto(q)]
        issues=[];candidate_codes=branch.get('candidates',[])
        held={r['symbol'] for r in data['持仓成本']['positions']}
        candidate_codes=[s for s in candidate_codes if s not in held or s in front or
                         not re.search(re.escape(s)+r'\s*[（(]持仓[）)]',passage)]
        valid_candidates=[s for s in candidate_codes if s in front and (s in passage or front[s]['name'] in passage)]
        if not 3<=len(set(valid_candidates))<=5 or len(valid_candidates)!=len(candidate_codes):
            issues.append('可核实名单不足3—5只或含输入外代码')
        branch['candidates']=list(dict.fromkeys(valid_candidates))
        blocked=any(re.search('必须|仅当|硬条件|失效|撤单',q) and not re.search('仅人工参考|仅供观察',q) for q in notes)
        for key in ('recognition','invalidations'):
            supported=[]
            rules=branch.get(key,[])
            if isinstance(rules,dict):rules=[rules]
            for r in screenplay_conditions.require_rule_objects(rules,key):
                try:
                    gate=canonical_clause(r,passage)
                    if new_exits and key=='invalidations' and only_veto(r.get('quote','')) and gate.get('symbol') in valid_candidates and all(
                            p.get('field')=='price' and p.get('op') in ('gt','gte') for p in gate.get('conditions',[])):
                        continue
                    screenplay._clauses([gate],allowed,required=True)
                    supported.append(gate)
                except (KeyError,TypeError,ValueError) as error:
                    issues.append(key+'：'+str(error))
                    if r.get('quote') in passage and r.get('quote'):notes.append(r['quote'])
                    blocked=True
            branch[key]=supported
            if not supported:issues.append(key+' 缺可执行条件');blocked=True
        actions=[]
        for i,action in enumerate(branch.get('actions',[])):
            quote=orders.get((branch['id'],i),'')
            try:
                if blocked:raise ValueError('分支硬条件尚未全部编译')
                if not quote or quote not in passage:raise ValueError('订单缺本分支原句')
                if action.get('action') in ('buy','add'):
                    if action['symbol'] not in valid_candidates:raise ValueError('买单超出本支已核候选')
                    if not bold and not .05<=action['target_weight']<=.12:raise ValueError('买单仓位超出5—12%')
                    if bold:
                        if context['day']>='2026-11-12':
                            from .environment_officer import TACTICS
                            matched=re.search(r'打法\s*[=:：]\s*('+'|'.join(TACTICS)+')',quote)
                            if matched:action['tactic']=matched[1]
                        stance_positions.board_contract(action,quote,branch.get('premise',''))
                        if action.get('board_class'):
                            phase=next((r['state'] for r in context.get('rule29',{}).get('mainline_facts',[])
                                        if r.get('name')==action.get('theme_id') and r.get('day')==context['day']),None)
                            action['board_phase_at_close']=phase
                            action['board_core_at_close']=any(r['symbol']==action['symbol'] for g in data['前三题材'] for r in g['core'])
                quoted_action(action,quote,branch['id'],text,registry,raw.get('conflict_explanations',[]))
                if new_exits:action['entry_source']=quote
                if bold and action.get('action') in ('buy','add'):stance_positions.trial(action)
                actions.append(action)
            except (ValueError,KeyError,TypeError) as error:
                issues.append('订单：'+str(error))
                if quote and quote in passage:notes.append(quote)
        branch['actions']=actions
        if not branch['recognition']:branch.update(uncompiled=True,uncompiled_reason='；'.join(issues))
        else:branch['uncompiled']=False
        if issues and not partial:raise ValueError(branch['id']+' '+str(issues[:3]))
        branch['compiler_notes']=issues
        branch['manual_reference']=list(dict.fromkeys(notes))
        if bold:
            if plan_defaults.no_buy(branch) or re.search(r'认法[：:][^\n]*(?:为空仓信号|确认空仓|仅空仓)',passage):
                branch['actions']=[a for a in actions if a.get('action') not in ('buy','add')]
            elif len({a['symbol'] for a in actions if a.get('action') in ('buy','add')})<2:
                if blocked:raise ValueError(branch['id']+' 须修复分支硬条件后排试错单')
                stance_positions.complete_trials(branch,text,data,registry,context['account']['known_equity'])
    for b in screenplay.branches(raw):
        for a in b['actions']:
            if a.get('action') in ('buy','add'):
                if new_exits:
                    sell_by_entry.compile_buy(a,a.get('entry_source') or a.get('reason',''))
                violations=t1_errors(dated_exit_text(a.get('exit_plan',''),data['今日事实'].get('execute_day')),new_exit=True)
                if violations:raise ValueError(violations[0])
            row=front.get(a['symbol'],{})
            if row.get('source_id'):a['source_refs']=[row['source_id']]
            a['deviation_reason']=a['reason']
    if new_exits:
        for h in raw.get('holding_branches',[]):
            p=next((p for p in data['持仓成本']['positions'] if (p['symbol'],p['sleeve'])==(h['symbol'],h['sleeve'])),{})
            sell_by_entry.holding_checks(h,p.get('entry_plans',[]))
    answer=screenplay.validate(raw,context,data,partial_conditions=True)
    if bold:
        from .execution_compiler import apply
        apply(answer,data,rule_day=data['今日事实']['execute_day'],check_sells=False)
        if data['今日事实'].get('execute_day','')>='2026-11-10':
            for branch in answer['scenarios']:
                trials={a['symbol'] for a in branch['actions'] if a['action']=='buy' and a['target_weight']==.10}
                if branch.get('uncompiled') or len(trials)<2:
                    raise ValueError(branch['id']+' 至少需要两只可执行的10%试错单')
        for holding in answer['holding_branches']:
            for path in ('better','expected','worse'):
                # Buys on existing inventory are sized at the live checkpoints.
                holding[path]['actions']=[a for a in holding[path]['actions'] if a.get('action') not in ('buy','add')]
    answer['narrative']=text
    return answer


def compile_report(answer,allowed,day):
    rows=[]
    for b in screenplay.branches(answer):
        # Audit the installed representation with the same validator and evaluator
        # the two accounts use, including the undetermined result on missing bars.
        for key in ('recognition','invalidations'):
            for rule in b.get(key,[]):
                screenplay._clauses([rule],allowed,required=True)
                until=max(c['until'] for c in screenplay_conditions.leaf_clauses([rule]))
                at=datetime.fromisoformat(day+'T'+until+':00+08:00')
                if screenplay._matches([rule],{},day,at) is True:raise ValueError('缺行情时认法不应命中')
        rows.append(dict(id=b['id'],holding='holding' in b,recognition=b['recognition'],
                         invalidations=b.get('invalidations',[]),manual_reference=b.get('manual_reference',[]),compiler_notes=b.get('compiler_notes',[]),
                         executable=bool(b['recognition']) and not b.get('uncompiled',False),orders=len(b['actions'])))
    markets=[r for r in rows if not r['holding']]
    count=sum(r['executable'] for r in markets)
    return dict(compiled=count,total=len(markets),rate=count/len(markets),branches=rows,
                limit_count_coverage='沪深已确认收完的股票分钟构成下界，未覆盖股票未知。')


def from_code_transcription(context,data,root,path):
    """Sign a code transcription through the ordinary author checks, compiler and matcher."""
    import json
    from hashlib import sha256
    from .run import dump
    correction=json.loads(Path(path).read_text('utf8'))
    source=Path(root)/'calls'/(correction['author_call']+'.json')
    saved=json.loads(source.read_text('utf8'))
    if saved.get('status')!='complete' or saved.get('model')!='mimo-v2.6-pro' or saved.get('thinking')!='enabled':
        raise ValueError('代码转写缺已完成的 Pro 思考推演回执')
    if sha256(saved['response'].encode('utf8')).hexdigest()!=correction['narrative_sha256']:
        raise ValueError('代码转写与推演原文摘要不一致')
    def read_stage(folder,identity,system,payload,**options):
        if options.get('prose'):
            if (identity,system,json.loads(screenplay.compact(payload)))!=(source.stem,saved['system'],saved['payload']):
                raise ValueError('代码转写所引推演与实际冻结输入不一致')
            return saved['response'],dict(saved,call_identity=source.stem)
        if payload.get('交易员原文')!=saved['response']:raise ValueError('转写未引当前交易员原文')
        return correction['transcription'],dict(model='本地代码转写',call_identity=Path(path).stem)
    repair=saved['payload'].get('待修复原因',True) if '-compile-repair-' in source.stem else None
    answer,usage=generate(context,data,root,invoke=read_stage,repair_compilation=repair)
    report=answer['compile_report']
    report.update(author_receipt=str(source.resolve()),transcription_receipt=str(Path(path).resolve()),
                  automatic_orders=sum(row['orders'] for row in report['branches'] if not row['holding']))
    dump(Path(root)/(context['day']+'-compile.json'),report)
    return answer,usage


def generate(context,data,root,*,invoke=paid,resume_author=False,repair_compilation=None):
    from .run import dump
    if context['day']>='2026-11-12' and '懦弱成本' in data and not any(g['front'] for g in data['前三题材']):
        raise ValueError('冻结输入无有来源的题材候选，须恢复当日复盘题材后再写剧本')
    data,payload,constants=prepare_named_input(context,data,root)
    registry={}
    for g in data['前三题材']:
        for r in g['core']+g['front']:
            s=r['symbol'];registry[s]=dict(registry.get(s,{}),**r)
    for s,r in registry.items():
        r.update({k:v for k,v in constants.get(s,{}).items() if k in screenplay.FIELDS})
    identity=context['day']+'-named'+context.get('author_run_suffix','');calls=[];errors=[]
    from . import environment_officer
    advisory=None
    base_system=author_prompt(data)
    from . import sell_by_entry
    new_exits=data['今日事实'].get('execute_day','')>=sell_by_entry.FIRST_SESSION
    if new_exits:base_system+='\n'+sell_by_entry.GUIDE
    if new_exits:
        base_system+=(' 每支标题、认法、失效、候选、每笔订单均单独一行，用纯文本。标题用 S1（概率40%）这样的格式；'
                      '认法/失效直接写“HH:MM至HH:MM 证券代码 price >= 数值”等，不用表格或多选字段；'
                      '订单用“订单1 SH代码｜买型=…｜10%｜时段…｜原买点=…｜支撑=…｜压力=…｜次日卖法=…”格式。'
                      '代码和均线对应输入的同一行。T+1单独写：新买最早下一交易日卖。打法=只选输入可选打法的原名。')
    if context['day']>='2026-11-12':
        from .order_review import FORMAT
        base_system+=' '+FORMAT
        base_system+=' 每笔买单在原句用“打法=名称”标明实际打法，便于次日对照环境官。'
        base_system+=' 按一页版和模板21至24明确写现象、推测、可证伪的验证。每笔买单写短线周期和自己的买入理由，持仓沿用原周期。对不上号及每次明确放弃，写明四步中哪一步、具体观察和卡点（找不到票、买不到、竞价已被顶、同板块已掉队、赔率不够）；不得预先为尚未发生的放弃找理由。'
    if context['day']>=environment_officer.FIRST_EVENING:
        base_system+=' 持仓按交易日可卖股数和收盘仓位分别写符合、超预期、不及预期的价位与动作；已到二级的股票不重复加至20%。'
        base_system+=' 临下单反查本支失效条件：写明核心代码、可见字段、阈值和有效时段。若必须核心仍封住，明写开板失效，后排涨停不能替代。'
        advisory=environment_officer.advise(root,context,data,invoke)
        calls.append(receipt(advisory))
        if advisory.get('opinion'):
            payload['环境官参考']=advisory['opinion']
            base_system+='\n'+environment_officer.GUIDANCE
        context['input_budget']=fit_author(base_system,payload)
    if repair_compilation:
        import json
        source=next((p for i in (1,0) if (p:=Path(root)/'calls'/f'{identity}-pro-{i}.json').is_file()),None)
        if source is None:raise ValueError('转写修复缺原推演回执')
        original=json.loads(source.read_text('utf8'))
        if original['status']!='complete':raise ValueError('原推演尚未完成')
        identity+='-compile-repair'
        payload['上一份推演']=original['response']
        if isinstance(repair_compilation,str):payload['待修复原因']=repair_compilation
        base_system+='\n修订上一份未能转写的推演。保留两支概率、选股、打法、仓位、原止损及下单前反查。'
        base_system+=' 各支只在认法和失效栏写全部硬条件。每条独立一行，重复时段、完整代码、字段、比较符和数值。开板用 broken_board eq true 与 price 条件同列。'
        base_system+=' 每笔订单从“订单1 SH代码”起，一行内含买型、10%、起止、price条件、原买点、压力支撑空间赔率及卖法。触发价上浮规则另写。'
        if new_exits:
            base_system+=' 实际换手回封买入的订单明确写买型=打板/接力，只有此买型可用次日10:30未封卖；主升趋势请用主升卖法。'
            base_system+=' 只写两个可交易分支，概率相加100%，防守写在对不上号。每支候选行列至少3只本次front（含明确仅观察的第3只），另列2笔可执行买单。'
            base_system+=' auction_gap_pct 写小数，如低开3%写 -0.03。每个硬条件只在匹配器支持时提出；需要回封请用 resealed。'
        base_system+=' 每只已有仓的三个状态各用单独一行，均写全时段、代码、字段和动作；条件互斥，一个状态只给一个动作。符合或超预期可持有，不及或破原止损时按市价卖旧仓。原止损全天有效。'
        context['input_budget']=fit_author(base_system,payload)
    attempts=range(2)
    if resume_author:
        import json
        saved=[]
        for i in attempts:
            path=Path(root)/'calls'/f'{identity}-pro-{i}.json'
            if not path.is_file():break
            item=json.loads(path.read_text('utf8'))
            if item.get('status')!='complete' or item.get('thinking')!='enabled' or item.get('payload')!=json.loads(screenplay.compact(payload)):
                raise ValueError('已保存推演与冻结输入或调用状态不一致')
            saved.append(item)
        if not saved:raise ValueError('未找到已完成的中文推演')
        calls.extend(receipt(item) for item in saved[:-1])
        attempts=[len(saved)-1]
    for attempt in attempts:
        system=base_system
        if errors:system+=' 请改写：'+'；'.join(errors)
        if resume_author:text,record=saved[-1]['response'],saved[-1]
        else:text,record=invoke(root,identity+f'-pro-{attempt}',system,payload,prose=True)
        calls.append(receipt(record))
        exit_text=without_prohibitions(dated_exit_text(text,data['今日事实'].get('execute_day')))
        errors=t1_errors(exit_text)+prose_errors(exit_text,data,context.get('account'))+fact_errors(asserted_facts(text),registry)
        if new_exits:errors+=sell_by_entry.prose_errors(text,data['持仓成本']['positions'])
        try:
            for section in prose_scenarios(text):
                if data['今日事实'].get('execute_day','')>='2026-11-10' and '懦弱成本' in data:
                    order_lines=re.findall(r'(?m)^\s*[*#【（(\- ]*(?:订单|单)\s*[一二三四五六七八九十0-9]+[】）):：\s*]*[^\n]*?(?:SH|SZ|BJ)\d{6}[^\n]*',section['source_text'])
                    if order_lines:
                        entries={re.search(r'(?:SH|SZ|BJ)\d{6}',line)[0] for line in order_lines}
                        available={r['symbol'] for g in data['前三题材'] for r in g['front']}
                        available-={r['symbol'] for r in data['持仓成本']['positions']}
                        if len(entries&available)<2 or entries-available:
                            errors.append(section['id']+' 两个买单必须选两只未持仓front：'+','.join(sorted(available)))
                for line in section['source_text'].splitlines():
                    if re.match(r'^[ *#-]*(?:本支)?候选[：:]',line):
                        entries=re.findall(r'((?:SH|SZ|BJ)\d+)((?:(?!(?:SH|SZ|BJ)\d).)*)',line)
                        held={r['symbol'] for r in data['持仓成本']['positions']}
                        codes=[s for s,note in entries if s in registry or not (
                            re.match(r'^\s*[（(](?:仅?观察|缺压力支撑)',note) or
                            s in held and re.match(r'^\s*[（(]持仓[）)]',note))]
                        if not 3<=len(set(codes))<=5 or any(s not in registry for s in codes):
                            errors.append(section['id']+' 候选行应为3—5只本次front原代码：'+line[:100])
                    for code in re.findall(r'(?:SH|SZ|BJ)\d{7,}',line):
                        errors.append('推演出现长度错误的证券代码：'+code)
        except ValueError as exc:errors.append(str(exc))
        errors=list(dict.fromkeys(errors))
        if not errors:break
    if errors:raise ValueError('推演重写后未通过：'+str(errors)[:400])
    signed_author=dict(call_identity=record.get('call_identity',identity+f'-pro-{attempt}'),
                       input_bytes=record.get('input_bytes',wire_bytes(system,payload)))
    diagnostics=[];transcriptions=[]
    allowed=set(registry)|set(data['持仓成本']['monitors'])|{r['symbol'] for r in data['持仓成本']['positions']}
    accepted=None
    for index in range(2):
        cp={'交易员原文':text}
        if diagnostics:cp['转写纠错']=diagnostics[-1][:280]
        system=FLASH+GROUP_SCHEMA+DICTIONARY+' 昨日常数可用value_field；竞价额用auction_amount_yuan（元）。scenarios直接放完整分支对象，不另写branches。持仓sleeve沿用输入账本值；expected/better/worse各给{recognition:[同市场格式],invalidations:[],actions:[]}。持有给空动作，卖清用sell、target_weight=0及收盘前有效的卖单。'
        if data['持仓成本']['positions']:
            system+=' 账本持仓：'+','.join(p['symbol']+' '+p['sleeve'] for p in data['持仓成本']['positions'])+'。'
        if '懦弱成本' in data:system+=' 每支转写至少两个不同原候选的完整买单。仓位据原句转写后按Owner定级。'
        if new_exits:system+=' '+sell_by_entry.GUIDE+' exit_plan保留原文支撑、压力与完整卖法，原静态报价封顶不得转成分支失效或人工硬条件。'
        if data['今日事实'].get('execute_day','')>='2026-11-10':
            system+=' 同一候选只转写一单。execution.limit_price 填推演明写的原买点数值；编译器会为该单附加超预期追入并在触发时定限价。'
        if repair_compilation:
            system+=' 逐单给顶层 action_sources。开板后跌破价位是同一核心的两项 conditions（broken_board eq true、price lt 数值），两者同时成立，直接编译。原文所列失效任一成立撤单。旧仓市价卖用execution.type=market，不把触发价写成卖出限价。'
        raw,record=invoke(root,identity+f'-flash-{attempt}-{index}',system,cp)
        calls.append(receipt(record));transcriptions.append(raw)
        try:
            accepted=validate_conversion(text,raw,context,data,registry)
            break
        except (ValueError,TypeError,KeyError,IndexError) as exc:diagnostics.append(str(exc))
    if accepted is None:
        # Preserve independently supported conditions after the one translation repair.
        # A section whose hard gates are missing cannot create orders.
        candidates=[]
        for raw in transcriptions:
            try:candidates.append(validate_conversion(text,raw,context,data,registry,partial=True))
            except (ValueError,TypeError,KeyError,IndexError) as exc:diagnostics.append(str(exc))
        if candidates:
            accepted=max(candidates,key=lambda a:(sum(bool(b['recognition']) for b in a['scenarios']),
                                                  -sum(len(b['compiler_notes']) for b in a['scenarios'])))
    if accepted is not None:
        accepted['author_call']=signed_author
        if advisory is not None:accepted['environment_officer']=advisory
        accepted['input_budget']=context.get('input_budget',{})
        accepted['constant_fields']=constants
        report=compile_report(accepted,allowed,data['今日事实']['execute_day'])
        dump(Path(root)/(context['day']+'-compile.json'),report)
        accepted['compile_report']=report
        return accepted,dict(stages=calls,reasoning_tokens=sum(r.get('reasoning_tokens') or 0 for r in calls),thinking='enabled')
    dump(Path(root)/(context['day']+'-compile.json'),dict(status='failed',errors=diagnostics,source_branches=prose_scenarios(text)))
    raise ValueError('条件单转写未通过：'+str(diagnostics[-1])[:450])

REVISION_PRO = """未命中分支时，按当前真实报价用中文复核市场分支。仅改所列序号的前提、未来认法和失效，仓位、候选及条件单沿用。写明修改序号、时段、标的、方向和数值。证据不足可维持原计划。新买最早下个交易日卖。不要JSON，约250字。"""


def revise_market(root,identity,payload,plan,point,*,invoke=paid):
    calls=[];errors=[]
    transcribe=screenplay.MARKET_REVISION_SYSTEM+GROUP_SCHEMA+' 只把原文转写，原文未改变认法时给空updates。每条认法和失效附quote原句。'
    event='模板23' in payload
    if event:transcribe+=' activated为真的分支只能按原文追加未来失效，updates元素只含index和invalidations。'
    for attempt in range(1 if event else 2):
        instruction=REVISION_PRO+(' 修正：'+errors[0][:70] if errors else '')
        if event:instruction+=' 此次为模板23首次开板。核对其他高位票的同刻变化，区分同步走弱、独立修复、证据不足。已启动分支保留原买入理由和认法，可以追加未来失效条件；其余分支可以修订。'
        request=deepcopy(payload)
        text,rec=invoke(root,identity+f'-pro-{attempt}',instruction,request,prose=True)
        calls.append(dict(receipt(rec),input_bytes=wire_bytes(instruction,request),cuts=[]))
        errors=t1_errors(text)
        if not errors:break
    if errors:raise ValueError(errors[0])
    cp=dict(交易员原文=text)
    for attempt in range(2):
        body,rec=invoke(root,identity+f'-flash-{attempt}',transcribe,cp)
        calls.append(receipt(rec))
        try:
            if not isinstance(body,dict) or not isinstance(body.get('updates'),list):
                raise ValueError('updates 须为分支对象数组')
            for update in body['updates']:
                fields=('invalidations',) if event and isinstance(update,dict) and set(update)=={'index','invalidations'} else ('recognition','invalidations')
                for field in fields:
                    rules=update.get(field) if isinstance(update,dict) else None
                    screenplay.screenplay_conditions.require_rule_objects(rules,field)
                    for rule in rules:
                        verify_clause(rule,text)
            answer=screenplay.market_revision_answer(body,payload,plan,point)
            answer['revision_narrative']=text
            return answer,dict(stages=calls,thinking='enabled')
        except (ValueError,TypeError,KeyError) as exc:cp['纠错']=str(exc)[:150]
    raise ValueError('盘中转写未通过：'+cp['纠错'])
