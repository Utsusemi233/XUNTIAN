"""Checks that reject explicit T+1 and feedback-sign errors before compilation."""
import re
from datetime import date


def t1_errors(text,state=None,trade_day=None):
    errors=[]
    for paragraph in text.splitlines():
        for match in re.finditer(r'(?:当日|当天|买入当日)[^。；\n]{0,35}?(?:卖出|卖掉|卖光|清仓|了结|减半|减仓|退出|离场|平仓|出清|出掉|止盈|止损|卖(?!点|法|方))',paragraph):
            quote=match.group();before=paragraph[max(0,match.start()-10):match.start()]
            after=paragraph[match.end():match.end()+14]
            if quote.endswith('卖') and re.match(r'不动|不进|不了',after):continue
            if re.search(r'(?:不存在|没有)\s*$',before):continue
            if re.search(r'(?:原)?(?:底|旧)仓(?:[（(]现无[）)])?(?:部分)?(?:本)?(?:可|能|可在|可于)?$',before):continue
            if state and state.get('lots') and re.search(r'(?:原)?底仓(?:部分)?(?:可|能|可在|可于)?$',before):continue
            if re.search(r'次日|翌日|下一交易日|第二天',quote):continue
            dated=re.search(r'(?:→|->|，|,)\s*((?:20\d{2}-)?\d{2}-\d{2})([^。；\n]*)$',quote)
            if dated and trade_day and not re.search(r'当日|当天',dated.group(2)):
                raw=dated.group(1);raw=raw if len(raw)==10 else trade_day[:5]+raw
                if date.fromisoformat(raw)>date.fromisoformat(trade_day):continue
            if re.search(r'(?:不得|禁止|不能|不允许|不要)(?:在)?(?:买入)?$',before):continue
            if re.search(r'错误|违规|不可行|应改|改为|改成|旧表述',after):continue
            if re.search(r'(?:不|勿|不得|禁止|不能|不可|不准|不允许|无需|不应|不许|不要|无法)\s*(?:在)?(?:买入)?(?:当日|当天)?(?:就|再)?(?:产生|执行|进行|做)?(?:任何)?(?:卖出|卖掉|卖光|清仓|了结|减半|减仓|退出|离场|平仓|出清|出掉|止盈|止损|卖)$',quote):continue
            if re.search(r'卖旧仓|减旧仓|退出旧仓|昨日旧仓',paragraph):continue
            if state and state.get('lots') and not re.search(r'新买|新仓|买入后|买入当日|当日买|买\s*[，,:：]?\s*(?:5|15|30)%|试错',paragraph):
                subjects=re.findall(r'(?:SH|SZ|BJ)\d{6}',paragraph[:match.start()])
                if not subjects or subjects[-1] in {lot.get('symbol') for lot in state['lots']}:continue
            errors.append('T+1：新买股票最早下一交易日才能卖，原文写了“'+quote+'”')
        if re.search(r'尾盘[^。；\n]{0,10}(?:卖出|减半|清仓)',paragraph) and re.search(r'当日不封板|新买|买入后',paragraph) and not re.search(r'次日|下一交易日|不卖|禁止',paragraph):
            errors.append('T+1：新买仓当日尾盘卖出的表述须改为下一交易日，原句：'+paragraph)
    return list(dict.fromkeys(errors))


FEEDBACK={
 'yesterday_limit_premium':('涨停溢价','接力','打板'),
 'first_board_next_premium':('首板','首板次日'),
 'strong_ma5_next_return':('强MA5','强 MA5','强趋势'),
 'tail_next_high_amplitude':('尾盘','尾盘买'),
 'floor_rebound_t1_price_return':('反核','地板反弹','地板反核'),
}


def feedback_errors(text,payload):
    values=payload.get('打法反馈',{}).get('values',{});errors=[]
    for paragraph in text.splitlines():
        # A historical net contribution is a separate input from yesterday's premium.
        if re.match(r'\s*[*#-]*\s*订单',paragraph):
            paragraph=re.sub(r'[｜|](?:买型|打法)\s*[=：:]\s*[^｜|\n]+(?=[｜|])','｜',paragraph)
        contribution=r'(?:research\s*fact\s*[：:]|历史研究结论)\s*打板[/／]接力净贡献为([正负])'
        for sign in re.findall(contribution,paragraph,flags=re.I):
            historical=payload.get('打法反馈',{}).get('research_fact') or {}
            fact=historical.get('fact','') if isinstance(historical,dict) else str(historical)
            original=re.search(r'打板[/／]接力净贡献\s*([+\-−]?\d+(?:\.\d+)?)',fact)
            if original is None or (float(original[1].replace('−','-'))>0)!=(sign=='正'):
                errors.append('打板/接力历史净贡献符号缺少输入依据')
        paragraph=re.sub(contribution,'',paragraph,flags=re.I)
        all_negative=bool(re.search(r'全亏|全部亏|全都亏|(?:所有|全部)[^。；\n]{0,20}(?:收益为负|收益负|负收益)',paragraph))
        all_positive=bool(re.search(r'全部赚钱|全都赚钱|所有[^。；\n]{0,12}(?:收益为正|正收益)',paragraph))
        if re.search(r'(?:并非|不是|不能说|不代表|不等于)[^。；\n]{0,8}(?:全亏|全部亏|全都亏|所有|全部赚钱)',paragraph):all_negative=False;all_positive=False
        if re.search(r'(?:全亏|全部赚钱)[^。；\n]{0,10}(?:错误|有误|应改|改为)',paragraph):all_negative=False;all_positive=False
        for field,aliases in FEEDBACK.items():
            value=values.get(field)
            statistical=bool(re.search(r'反馈|统计|均值|样本|溢价|次日收益|次日回报|价格收益|冲高幅度|高幅均值|首板次日|T[+＋]1',paragraph))
            for alias in aliases if statistical else ():
                for match in re.finditer(re.escape(alias)+r'[^。；\n%]{0,12}?([+\-−]?\d+(?:\.\d+)?)\s*%',paragraph):
                    prefix=match.group()[:match.group().rfind(match.group(1))]
                    if any(other!=field and any(label in prefix for label in labels) for other,labels in FEEDBACK.items()):continue
                    if re.search(r'成功率|胜率|晋级率|破板率|炸板率|家数|仓位',prefix):continue
                    if (re.search(r'全天\s*[≤≥<>]|各\s*$',prefix) or re.match(r'\s*或\s*空仓',paragraph[match.end():])) and not re.search(r'收益|回报|幅度|溢价|均值',prefix):continue
                    if re.match(r'\s*(?:总仓|仓位|权益|试错)',paragraph[match.end():]):continue
                    if '买' in prefix and not re.search(r'收益|回报|幅度|溢价|均值',prefix):continue
                    number=match.group(1);tail=paragraph[match.end():]
                    if field=='floor_rebound_t1_price_return':
                        success=values.get('floor_rebound_success_rate')
                        if re.match(r'\s*成功率',tail):
                            if success is not None and abs(float(number)/100-success)>.000101:errors.append('反馈反核成功率与输入不一致')
                            continue
                        paired=re.match(r'\s*且\s*T[+＋]1\s*([+\-−]?\d+(?:\.\d+)?)\s*%',tail)
                        if paired and success is not None and abs(float(number)/100-success)<=.000101:number=paired.group(1)
                    quoted=float(number.replace('−','-'))/100
                    if value is None:errors.append(f'反馈{field}输入未知，不能填写{number}%')
                    else:
                        decimals=len(number.split('.',1)[1]) if '.' in number else 0
                        tolerance=max(.000101,.5*10**(-decimals)/100+1e-12)
                        if quoted*value<0 or abs(quoted-value)>tolerance:errors.append(f'反馈数字不一致：{alias}原文{number}%，输入{value*100:.4f}%')
            if value is None:continue
            if '尾盘' in paragraph and re.search(r'除.*尾盘.*(?:外|之外)|只有[^。；\n]*尾盘',paragraph) and field=='tail_next_high_amplitude':continue
            named=any(alias in paragraph for alias in aliases)
            if all_negative and value>0 and (named or '所有打法' in paragraph or '所有次日收益' in paragraph or field=='yesterday_limit_premium' and '打板' in paragraph):errors.append(f'反馈结论正负号矛盾：{field}={value*100:.4f}%，不能概括为全亏/全负')
            if all_positive and value<0:errors.append(f'反馈结论正负号矛盾：{field}={value*100:.4f}%，不能概括为全部赚钱')
            for alias in aliases if statistical else ():
                if re.search(re.escape(alias)+r'[^，,。；\n]{0,7}(?:亏钱|亏损|为负|负收益)',paragraph) and value>0:errors.append(f'反馈结论正负号矛盾：{alias}输入为{value*100:.4f}%')
                if re.search(re.escape(alias)+r'[^，,。；\n]{0,7}(?:赚钱|盈利|为正|正收益)',paragraph) and value<0:errors.append(f'反馈结论正负号矛盾：{alias}输入为{value*100:.4f}%')
    return list(dict.fromkeys(errors))


def prose_errors(text,payload,state=None):
    return t1_errors(text,state,payload.get('交易日'))+feedback_errors(text,payload)
