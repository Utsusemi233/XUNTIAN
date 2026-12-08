"""Native matched-entry feedback, with strictly lagged style-continuation tests.

This reuses the two completed mechanical accounts, not daily upper-limit or
next-high proxies. It cannot estimate the return of unobserved/untraded boards.
"""
from collections import Counter,defaultdict
from pathlib import Path
import argparse,json,math
from observation import atomic_json

HERE=Path(__file__).resolve().parent
STYLES=('打板/接力','尾盘买/低吸套利','分歧低吸','主升趋势')
PERIODS=('2021–2023训练期','2024年以后')
PHASES=('冰点','启动','主升','高潮','退潮','修复')


def finite(value):return isinstance(value,(float,int)) and math.isfinite(value)


def entry_problem(trade,upper):
    if not (trade.get('quantity',0)>0 and finite(trade.get('bar_low')) and finite(trade.get('bar_high'))):return '缺原生撮合量价证据'
    if trade.get('interval_minutes') not in (1,5):return '缺原生周期'
    if trade.get('entry_type')=='打板/接力' and (not finite(upper) or trade['bar_low']>=upper-.005):return '封死/缺开板价差证据'
    return None


def mark_feedback(trade,close,actions):
    """T+1 mark plus actual ex-date cash/bonus entitlements, entry fee included."""
    quantity=trade['quantity'];cash=0.
    for event in actions:
        cash+=quantity*event['cash'];quantity*=1+event['bonus']
    cost=trade['notional']+trade['fee']
    return (quantity*close+cash)/cost-1


def summarize(rows):
    values=[r['next_mark_net_return'] for r in rows];days=defaultdict(list)
    for r in rows:days[r['entry_day']].append(r['next_mark_net_return'])
    daily=[sum(v)/len(v) for v in days.values()]
    return dict(stock_fills=len(values),entry_days=len(days),mean_next_mark_return=sum(values)/len(values) if values else None,
        win_rate_fill=sum(v>0 for v in values)/len(values) if values else None,
        equal_day_mean=sum(daily)/len(daily) if daily else None,
        equal_day_positive_rate=sum(v>0 for v in daily)/len(daily) if daily else None)


def eta2(rows,field):
    # Use one mean per stock-entry day/style and the same common sample.
    byday=defaultdict(list)
    for r in rows:byday[(r['entry_day'],r[field])].append(r['next_mark_net_return'])
    values=[(label,sum(v)/len(v)) for (_,label),v in byday.items()]
    if len(values)<2:return None
    mean=sum(v for _,v in values)/len(values);total=sum((v-mean)**2 for _,v in values)
    groups=defaultdict(list)
    for label,value in values:groups[label].append(value)
    if len(groups)<2 or total<=0:return None
    return sum(len(v)*(sum(v)/len(v)-mean)**2 for v in groups.values())/total


def attach_feedback(rows,calendar):
    # At entry day D only outcomes matured by D-1 are visible. A D-1 entry's
    # D close is not "yesterday's profit" at D's opening.
    matured=defaultdict(list);index={d:i for i,d in enumerate(calendar)}
    for r in rows:matured[(r['source_account'],r['style'],r['outcome_day'])].append(r['next_mark_net_return'])
    for r in rows:
        t=index[r['entry_day']];prior=calendar[t-1] if t else None
        values=matured.get((r['source_account'],r['style'],prior),[]) if prior else []
        value=sum(values)/len(values) if values else None
        r.update(prior_feedback_day=prior,prior_style_feedback=value,
            prior_feedback_state='昨日赚钱' if value is not None and value>0 else '昨日未赚钱' if value is not None else '昨日无成熟样本')
    return rows


def run(out):
    import pandas as pd
    from model_exam_minutes import named_bundle
    b=named_bundle();D=b['data'];dates={d:t for t,d in enumerate(b['days'])};names={s:j for j,s in enumerate(b['symbols'])}
    phase=pd.read_csv(HERE/'style_feedback/market_phase/by_day.csv').set_index('day').phase_label.to_dict()
    accounts=[('训练机械账',HERE/'daily_exam_v2/account-training-five-types-v1'),('滚动考试机械账',HERE/'daily_exam_v2/board-classes-v2/rolling/account')]
    rows=[];real_rows=[];coverage=Counter();realized=[];sources=[]
    for name,root in accounts:
        trades=json.loads((root/'trades.json').read_text('utf8'));orders={o['id']:o for o in json.loads((root/'orders.json').read_text('utf8'))}
        sources.append(dict(name=name,path=str(root),buy_fills=sum(t['side']=='buy' for t in trades)))
        sold=defaultdict(list);by_origin=defaultdict(list)
        for trade in trades:
            if trade['side']=='sell':
                sold[trade['entry_type']].append(trade)
                if trade.get('origin_order_id'):by_origin[trade['origin_order_id']].append(trade)
        for style,items in sold.items():
            realized.append(dict(source_account=name,style=style,sell_fills=len(items),ledger_realized_pnl=sum(t['pnl'] for t in items),scope='原账卖出pnl原值，保留原成本口径；与次日估值列不可相加'))
        for trade in trades:
            if trade['side']!='buy':continue
            style=trade.get('entry_type');coverage['all_buys']+=1
            if style not in STYLES:coverage['排除非本轮短线买型']+=1;continue
            day=trade['day'];t=dates[day];j=names[trade['symbol']]
            problem=entry_problem(trade,float(D['upper'][t,j]/D['factor'][t,j]))
            if problem:coverage[problem]+=1;continue
            if t+1>=len(b['days']):coverage['次日尚未成熟']+=1;continue
            nextday=b['days'][t+1];close=float(D['close'][t+1,j]/D['factor'][t+1,j])
            if not finite(close) or close<=0:coverage['缺次日收盘']+=1;continue
            period=PERIODS[0] if '2021-01-01'<=day<=nextday<='2023-12-31' else PERIODS[1] if day>='2024-01-01' else None
            if not period:coverage['训练边界成熟越界']+=1;continue
            order=orders[trade['order_id']];signal=order.get('signal_day') or b['days'][t-1]
            if signal>=day:raise ValueError('Phase must be known before entry day')
            events=[a for a in b['corporate']['ex'].get(t+1,[]) if a['j']==j]
            rows.append(dict(source_account=name,period=period,style=style,symbol=trade['symbol'],order_id=trade['order_id'],
                entry_day=day,decision_at=order['decided_at'],phase_day=signal,phase=phase.get(signal,'未知'),entry_at=trade['recorded_at'],
                entry_price=trade['price'],quantity=trade['quantity'],entry_fee=trade['fee'],bar_low=trade['bar_low'],bar_high=trade['bar_high'],
                interval_minutes=trade['interval_minutes'],entry_source=trade['source'],outcome_day=nextday,next_raw_close=close,
                next_mark_net_return=mark_feedback(trade,close,events)))
            coverage['accepted']+=1
            exits=by_origin.get(trade['order_id'],[])
            if not exits or abs(sum(s['quantity'] for s in exits)-trade['quantity'])>1e-6:
                coverage['实际退出未全平或送转量需另核']+=1;continue
            if any(s['day']<=day or not finite(s.get('pnl')) or not finite(s.get('bar_low')) or s.get('interval_minutes') not in (1,5) for s in exits):
                coverage['实际退出缺原生或T1证据']+=1;continue
            exitday=max(s['day'] for s in exits)
            if period==PERIODS[0] and exitday>'2023-12-31':coverage['实际退出训练成熟越界']+=1;continue
            value=sum(s['pnl'] for s in exits)/(trade['notional']+trade['fee'])
            real_rows.append(dict(rows[-1],outcome_day=exitday,next_mark_net_return=value,actual_exit_day=exitday,actual_sell_fills=len(exits),actual_realized_net_pnl=sum(s['pnl'] for s in exits),T1_exit=exitday==nextday))
            coverage['actual_closed_entries']+=1
            coverage['actual_T1_exit_entries']+=exitday==nextday
    attach_feedback(rows,b['days']);cells=[];continuity=[];comparison=[]
    for period in PERIODS:
        for style in STYLES:
            group=[r for r in rows if r['period']==period and r['style']==style]
            for stage in PHASES:cells.append(dict(period=period,style=style,phase=stage,**summarize([r for r in group if r['phase']==stage])))
            for state in ('昨日赚钱','昨日未赚钱','昨日无成熟样本'):continuity.append(dict(period=period,style=style,prior_feedback_state=state,**summarize([r for r in group if r['prior_feedback_state']==state])))
            common=[r for r in group if r['phase'] in PHASES and r['prior_style_feedback'] is not None]
            phase_eta=eta2(common,'phase');feedback_eta=eta2(common,'prior_feedback_state')
            enough=len({r['entry_day'] for r in common})>=30 and all(len({r['entry_day'] for r in common if r['prior_feedback_state']==s})>=10 for s in ('昨日赚钱','昨日未赚钱'))
            comparison.append(dict(period=period,style=style,common_stock_fills=len(common),common_entry_days=len({r['entry_day'] for r in common}),phase_eta2=phase_eta,feedback_eta2=feedback_eta,
                conclusion='样本不足，不判两者优劣' if not enough or phase_eta is None or feedback_eta is None else '样本内延续性分组差异较大，须前向验证' if feedback_eta>phase_eta else '样本内阶段分组差异较大，须前向验证'))
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    for filename,data in [('可成交逐笔',rows),('情绪周期×可成交打法',cells),('昨日赚钱×今日反馈',continuity),('同样本区分度',comparison),('原账卖出盈亏',realized)]:pd.DataFrame(data).to_csv(out/(filename+'.csv'),index=False,encoding='utf-8-sig')
    attach_feedback(real_rows,b['days']);actual_cells=[];actual_continuity=[];t1_cells=[];actual_comparison=[]
    for period in PERIODS:
        for style in STYLES:
            group=[r for r in real_rows if r['period']==period and r['style']==style]
            for stage in PHASES:
                subset=[r for r in group if r['phase']==stage]
                actual_cells.append(dict(period=period,style=style,phase=stage,**summarize(subset)))
                t1_cells.append(dict(period=period,style=style,phase=stage,**summarize([r for r in subset if r['T1_exit']])))
            for state in ('昨日赚钱','昨日未赚钱','昨日无成熟样本'):actual_continuity.append(dict(period=period,style=style,prior_feedback_state=state,**summarize([r for r in group if r['prior_feedback_state']==state])))
            common=[r for r in group if r['phase'] in PHASES and r['prior_style_feedback'] is not None]
            n=len({r['entry_day'] for r in common});a=eta2(common,'phase');z=eta2(common,'prior_feedback_state')
            enough=n>=30 and all(len({r['entry_day'] for r in common if r['prior_feedback_state']==s})>=10 for s in ('昨日赚钱','昨日未赚钱'))
            actual_comparison.append(dict(period=period,style=style,common_entry_days=n,phase_eta2=a,feedback_eta2=z,conclusion='样本不足，不判两者优劣' if not enough or a is None or z is None else '样本内延续性分组差异较大，须前向验证' if z>a else '样本内阶段分组差异较大，须前向验证'))
    for filename,data in [('真实卖出收益×阶段',actual_cells),('真实卖出收益×延续性',actual_continuity),('实际次日卖出子集',t1_cells),('真实买卖配对逐笔',real_rows)]:
        frame=pd.DataFrame(data).rename(columns={'next_mark_net_return':'actual_realized_net_return','mean_next_mark_return':'mean_actual_realized_net_return'})
        frame.to_csv(out/(filename+'.csv'),index=False,encoding='utf-8-sig')
    pd.DataFrame(actual_comparison).to_csv(out/'真实买卖同样本区分度.csv',index=False,encoding='utf-8-sig')
    scope='只复用既有机械账真实分钟撮合成交，打板还要求成交分钟low低于涨停价；封死不算。每笔按实际买价、买费、次日收盘及除权权益计算T+1净估值反馈，未假定次日收盘能卖，不含假想卖费；它是持仓反馈，不是策略可兑现收益。另列原账实际卖出盈亏。非全市场抽样，原规则的选股/仓位和资金约束已影响入样；2024以后无打板成交不能填入其它账户或日线假成交。尾盘不用次日最高价。'
    temporal='阶段用决策前已收盘日；延续性只用入场前一交易日已经成熟的同打法T+1反馈，昨天买入今天收盘的反馈此刻未知。零是预设正负分界，2021–2023与2024以后的表分开，不调考试期阈值。区分度用共同样本逐日等权η²，属描述，六阶段比二分有自由度优势；不足30共同日或任一正负组不足10日，不据此开关打法。'
    result=dict(model_calls=0,coverage=dict(coverage),sources=sources,cells=cells,continuity=continuity,comparison=comparison,realized=realized,actual_closed_cells=actual_cells,actual_closed_continuity=actual_continuity,actual_closed_comparison=actual_comparison,actual_T1_cells=t1_cells,scope=scope,temporal=temporal,
        replacement='旧情绪周期×打法.csv仅为不可成交价格/机会代理，退出环境官选打法证据；当前表小样本不足的格保持缺样本')
    atomic_json(out/'结果.json',result)
    def number(v):return '缺样本' if v is None else f'{v:+.2%}'
    text=['# 可成交入场 × 情绪阶段与打法延续性','',scope,'',temporal,'',f"实际买入{coverage['all_buys']}笔，纳入{coverage['accepted']}笔；排除与缺项：{dict(coverage)}。",'', '|时期|打法|共同日|阶段η²|延续性η²|结论|','|---|---|---:|---:|---:|---|']
    for r in comparison:text.append(f"|{r['period']}|{r['style']}|{r['common_entry_days']}|{number(r['phase_eta2'])}|{number(r['feedback_eta2'])}|{r['conclusion']}|")
    text+=['',f"另有{coverage['actual_closed_entries']}笔按origin_order_id完整配对的真实买卖，其中{coverage['actual_T1_exit_entries']}笔确实次日卖出。真实卖出收益×阶段/延续性和实际次日卖出子集另表，收益取原账含费pnl÷原买入成本，不以估值反馈冒充退出；未全平、送转数量或退出来源待核的笔数不混入。",'','原账实际卖出盈亏：']+[f"- {r['source_account']}，{r['style']}：{r['sell_fills']}次卖出，pnl={r['ledger_realized_pnl']:,.2f}元。" for r in realized]
    text+=['','2024以后没有原生打板成交，是滚动规则未选该打法，不能由本表估计全市场打板收益；目前不足以证明延续性比阶段更优，也不支持按空格强制关闭打法。下一步扩大可成交事件样本时仍须先见认法、后取可成交分钟，不能以最终封板名单回选赢家。']
    (out/'说明.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    return dict(coverage=dict(coverage),comparison=comparison,model_calls=0)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=HERE/'daily_exam_v2/model-v31-supervision-supp11/可成交打法');args=parser.parse_args();print(json.dumps(run(args.out),ensure_ascii=False))
