"""Owner's 11/12 ruling, effective with plans for the 11/13 session."""
import re
from itertools import product

FIRST_SESSION='2026-11-13'
GUIDE=('每笔按实际买型写次日卖法。仅打板/接力或实际换手回封单可在次日10:30检查未封板而卖。'
       '主升趋势、半路和低吸单逐笔写“支撑=数值或MA5/MA10，压力=数值”，支撑不破继续持有；'
       '真实触及压力后退回压力下方、跌破支撑、主线退潮或原剧本前提失效才卖。'
       '原前提失效写可观测的代码、时段、字段和阈值。持仓压力受阻用同一条 session_high>=压力 且 price<压力，'
       '持仓不及预期的卖出认法逐条列出破支撑、触压回落、主线退潮或原前提失效，各条之间是或，保护覆盖全日；'
       '不能把 price<压力 单独转成卖出条件。认法成立且越过原买点，按触发价上浮1%向下取档、最高涨停执行；'
       '原报价封顶或不追条款在追入路径失效，日期、时段、主线失效和涨停可成交性仍须核对。')
TREND=r'主升(?:趋势|突破|半路)?|半路|低吸'
BOARD=r'打板|接力|换手回封'
NUMBER=r'\d+(?:\.\d+)?'
NO_BREAK=re.compile(r'(?:未(?:能)?|不(?:能)?|没(?:有)?)(?:能)?(?:封(?:住|死|板)?|涨停|(?:站|冲|突)?破|过|站上|突破|达到|触及|到达)[^，。；｜\n]{0,17}?[，, ]*(?:即|就|则|便|时|要|直接|全部|才|仍|必须|全数|市价|清掉)*(?:清仓|卖出|卖|减仓|离场|退出|走人|走)')


def trend(kind):
    return bool(re.search(TREND,kind or ''))


def unsafe_exit(text):
    for part in re.split(r'[。；｜\n]',text):
        m=NO_BREAK.search(part)
        if not m:continue
        if re.search(r'(?:到达|触及|触达|碰到|触到|到了|试压|上探|触压|试冲)[^；。]{0,32}$',part[:m.start()]) and not re.search(r'(?:未|没|不)(?:到达|触及|到)',part[:m.start()]):continue
        return True
    return False


def prose_errors(text,positions):
    errors=[];kind=None
    held={p['symbol']:p.get('entry_plans',[]) for p in positions}
    for line in text.splitlines():
        order=re.match(r'^[\s*#【（(\-]*(?:订单|单)\s*[一二三四五六七八九十0-9]+',line)
        if order:
            buy=re.search(TREND+'|'+BOARD,line)
            kind=buy[0] if buy else None
            if trend(kind):
                exit_part=re.search(r'(?:次日(?:卖法)?|下一交易日|卖法|退出条件)\s*[：:]?(.*)',line)
                if exit_part:
                    try:compile_buy(dict(entry_type=kind,exit_plan=exit_part[1]),line)
                    except ValueError as exc:errors.append(str(exc)+'：'+line[:55])
        elif any(s in line for s in held):
            sym=next(s for s in held if s in line)
            kind=next((e.get('entry_type') for e in held[sym] if e.get('entry_type')),None)
            if trend(kind) and re.search(r'(?:不及|符合|超预期).*?(?:卖出|市价卖|清仓)',line):
                for e in held[sym]:
                    r=(e.get('exit_levels') or levels((e.get('basis') or '')+' '+(e.get('exit_plan') or ''))).get('resistance')
                    if isinstance(r,(float,int)) and re.search(r'price\s*(?:<=?|≤|＜)\s*'+re.escape(f'{r:g}')+r'(?![.\d])',line) and not re.search(
                            r'(?:session_high|high)\s*(?:>=?|≥|＞)\s*'+re.escape(f'{r:g}')+r'(?![.\d])',line):
                        errors.append('持仓在压力下方不等于触压受阻：'+line[:75])
        elif not line.strip() or re.match(r'^\s*(?:S\d|认法|失效|候选)',line):kind=None
        if kind and trend(kind) and unsafe_exit(line):errors.append('主升/低吸卖法须先触压受阻或破支撑/前提失效：'+line[:100])
    return errors


def levels(text):
    def read(label):
        value=re.search(label+r'(?:位)?\s*[=：:为]?\s*[（(]?\s*(MA(?:10|5)|'+NUMBER+r')',text,re.I)
        if value:return value[1].lower() if value[1].upper().startswith('MA') else float(value[1])
    return dict(support=read('支撑'),resistance=read('压力'))


def compile_buy(action,source):
    kind=action.get('entry_type','')
    exit_text=action.get('exit_plan','')
    if not trend(kind):
        if not re.search(BOARD,kind) and re.search(r'封板|涨停|封住',exit_text) and unsafe_exit(exit_text):
            raise ValueError('只有打板、接力或换手回封单可按次日未封板退出')
        return
    if unsafe_exit(exit_text) or unsafe_exit(source):raise ValueError('主升/低吸单不得以未到压力位或未封板为由卖出，须重写')
    values=levels(exit_text)
    quoted=levels(source)
    for k in values:
        if values[k] is None:values[k]=quoted[k]
    if not values['support'] or not isinstance(values['resistance'],float):
        raise ValueError('主升/低吸单必须写明支撑价或MA5/MA10，以及压力价')
    pair=re.search(r'session_high\s*(?:>=|≥)\s*('+NUMBER+r')\s*(?:且|并且|&&|and)\s*price\s*(?:<|＜)\s*('+NUMBER+r')',exit_text,re.I)
    literal=pair and float(pair[1])==float(pair[2])==values['resistance']
    rejected=re.search(r'触|到达|到了|受阻|试压|冲压|冲高|上探|遇阻',exit_text) and re.search(
            r'受阻|遇阻|未能|过不去|未过|不过|回落|退回|站不稳|未站稳|失败',exit_text)
    if not (literal or rejected) or not re.search(r'支撑|跌破|失守|破位',exit_text):
        raise ValueError('卖法须说明支撑不破持有以及实际触压受阻才卖')
    if not re.search(r'退潮|前提.{0,5}(?:失效|破坏|不成立)|剧本.{0,5}失效',exit_text):
        raise ValueError('主升/低吸单须写明主线退潮或原剧本前提失效的退出')
    action['exit_levels']=values


def holding_checks(holding,entry_plans):
    """Check the actual sell predicate, including each alternative of an OR."""
    origins=[p for p in entry_plans if trend(p.get('entry_type'))]
    values=[p.get('exit_levels') or levels((p.get('basis') or '')+' '+(p.get('exit_plan') or '')) for p in origins]
    resistance={v['resistance'] for v in values if v['resistance']}
    support={v['support'] for v in values if v['support']}
    def alternatives(clause):
        if 'any_of' not in clause:return [clause]
        return [leaf for child in clause['any_of'] for leaf in alternatives(child)]
    def signature(clause):
        return {k:v for k,v in clause.items() if k not in ('at','until','quote')}
    original_breaks=[signature(c) for p in origins for c in p.get('invalidations',[]) for c in alternatives(c)]
    support_exits=set();pressure_exits=set();premise_exit=False
    for key in ('expected','better','worse'):
        branch=holding[key]
        if not any(a.get('action') in ('sell','reduce') for a in branch['actions']):continue
        if origins and any(unsafe_exit(a.get('reason','')) for a in branch['actions']):raise ValueError('持仓卖法误把未触压当卖点')
        for path in product(*(alternatives(c) for c in branch['recognition'])):
            touched=set();below=set();broken=set();valid=False
            for c in path:
                if c.get('clock_only'):continue
                quote=c.get('quote','')
                if signature(c) in original_breaks:valid=True;premise_exit=True
                members=c.get('members',[c])
                if re.search(r'退潮|前提失效|剧本失效',quote) and all(m.get('symbol')!=holding['symbol'] for m in members):
                    valid=True;premise_exit=True
                if c.get('count_at_least',len(members))!=len(members):continue
                for m in members:
                    if m['symbol']!=holding['symbol']:continue
                    for p in m['conditions']:
                        f=p['field'];op=p['op'];v=p.get('value_field',p.get('value'))
                        if f=='at_limit_up' and op=='eq' and v is False:
                            if not entry_plans or any(not re.search(BOARD,p.get('entry_type') or '') for p in entry_plans):
                                raise ValueError('次日未封板退出仅适用于实际打板、接力或换手回封持仓')
                            if c['at']<'10:30':
                                raise ValueError('打板单的10:30未封板检查不得提前')
                        if op=='lt' and f in ('price','low') and v in (support or {'ma5','ma10','support'}):
                            valid=True
                            broken.add(v)
                        if op in ('gt','gte') and (f=='session_high' or f=='high' and c.get('mode')=='ever'):touched.add(v)
                        if f=='price' and op=='lt' and c.get('mode')!='ever':below.add(v)
            rejected=touched & below & (resistance or {'resistance'})
            if all(c.get('at','09:15')<='09:31' and c.get('until','15:00')>='14:57' for c in path):
                if not broken:pressure_exits.update(rejected)
                if not rejected:support_exits.update(broken)
            if origins and not (valid or rejected):
                raise ValueError('持仓卖单缺触压回落证据、原支撑破位或可观测前提失效')
    if origins and (not support_exits or not pressure_exits):
        raise ValueError('主升/低吸持仓须保留全日可执行的破支撑和触压回落两条卖法')
    if original_breaks and not premise_exit:raise ValueError('持仓卖法缺可执行的主线退潮或原前提失效条件')
