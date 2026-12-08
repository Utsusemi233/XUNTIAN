"""Fixed first interpretation of all five entry types, 2021--2023 account."""
from collections import Counter
from contextlib import closing
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
import json
import sqlite3
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import TrainingAccount,Minutes,prepare,all_plans,parameter_grid,Parameters,TZ,BOOK,iso,EXCLUDED,TRAIN
from engine import volume_regime
from observation import atomic_json,clean

OUT=HERE/'daily_exam_v2/account-training-five-types-v1'
CHOICES=[
    '我选原p00和原仓位上限，因为先比较五类在同一资金约束下的结果。',
    '我选14:40起、主线仍分歧且报价不高于昨收的尾盘先手，因为形成法模板8给出14:40—14:50，8/6要求次晨修复兑现。',
    '我选跌停不少于涨停为冰点、次日跌停减少且涨停增加为修复，因为这直接表达负反馈转暖；冰点日已上涨的载体先入池。',
    '我选缩量、收在MA10下方且带下影线为中线好价，已知10日低点为结构锚，因为形成法强调缩量、下影线和底部筹码；本版固定使用。',
]


def plans_for_five(b,p,*,diagnosis=None,date_range=TRAIN,pair=0):
    plans,counts=all_plans(b,p,diagnosis=diagnosis,date_range=date_range,pair=pair);days=b['days'];D=b['data'];names={s:j for j,s in enumerate(b['symbols'])};dates={d:t for t,d in enumerate(days)}
    topics={name:k for k,name in enumerate(b['topics'])}
    rows=pd.read_csv(HERE/'daily_exam_v2/candidate-diagnosis-2021-2023.csv') if diagnosis is None else diagnosis
    rows=rows.loc[rows.pair.eq(pair)&rows.recognition_role.isin(['current_largest_mover','previous_day_leader'])&rows.current_member].copy()
    rows['share_rank']=[float(b['short_theme_share'][dates[d],topics[tag]]) for d,tag in zip(rows.day,rows.tag)]
    up=np.sum((D['upper']>0)&np.isfinite(D['close'])&(np.abs(D['close']-D['upper'])<=np.abs(D['factor'])*.0051),axis=1)
    down=np.sum((D['lower']>0)&np.isfinite(D['close'])&(np.abs(D['close']-D['lower'])<=np.abs(D['factor'])*.0051),axis=1)
    def make(r,card,eligible,context,start='09:15'):
        t=dates[r.day];j=names[r.symbol];d=t+1;k=topics[r.tag]
        state=r.mainline_state;regime=volume_regime(dict(turnover_ratio60=float(b['volume_ratio'][t])),p)
        pooling=state=='主升' and b['short_theme_share'][t,k]>b['short_theme_share'][t-1,k]
        basic=bool(r.financial_pass and r.symbol not in EXCLUDED and r.first_fail!='fixed_existing_exclusion' and r.listing_age_sessions<=2 and b['height'][t,j]<3)
        eligible=bool(eligible and basic and regime is not None and (regime!='地量' or pooling))
        return dict(plan_id=f'five-{card}-{t}-{r.symbol}',card_id=card,symbol=r.symbol,tag=r.tag,
            signal_day=r.day,entry_day=days[d],signal_index=t,entry_index=d,
            formed_at=iso(r.day,'15:00'),active_after=iso(days[d],start),valid_until=iso(days[d],'15:00'),
            entry_limit=round(float(D['close'][t,j]/D['factor'][t,j]),2),entry_at_observed_price=True,
            eligible_signal_close_plan=eligible,signal_mainline_state=state,financial_pass=bool(r.financial_pass),
            signal_label_usable=True,fixed_existing_exclusion=r.symbol in EXCLUDED,pooling=bool(pooling),
            signal_or_listing_height=int(b['height'][t,j]),signal_high_raw=float(D['high'][t,j]/D['factor'][t,j]),
            signal_close_raw=float(D['close'][t,j]/D['factor'][t,j]),signal_volume_regime=regime,
            prior_board_height=int(b['height'][t,j]),context=context,candidate_status='signal_eligible_waiting_event' if eligible else 'signal_ineligible',
            source_evidence='五买型v1固定项目解释；剧本形成法+信号日可见价量和短期题材池')
    previous=rows.loc[rows.recognition_role.eq('previous_day_leader')].sort_values(['day','symbol','share_rank','tag'],ascending=[True,True,False,True]).drop_duplicates(['day','symbol'])
    current=rows.loc[rows.recognition_role.eq('current_largest_mover')].sort_values(['day','symbol','share_rank','tag'],ascending=[True,True,False,True]).drop_duplicates(['day','symbol'])
    for r in previous.itertuples():
        t=dates[r.day]
        if t+1>=len(days) or not date_range[0]<=days[t+1]<=date_range[1]:continue
        plans.append(make(r,'ordinary_tail',r.mainline_state=='分歧',dict(established_mainline=True,
            next_morning_repair_basis='既有主线分歧，预期次晨修复，按原套利截止兑现'),start='14:40'))
    for r in current.itertuples():
        t=dates[r.day];j=names[r.symbol]
        if t<10 or t+1>=len(days) or not date_range[0]<=days[t+1]<=date_range[1]:continue
        ice=down[t-1]>=up[t-1] and down[t-1]>0
        repair=down[t]<down[t-1] and up[t]>up[t-1]
        statement=bool(D['close'][t-1,j]>D['close'][t-2,j] and D['amount'][t-1,j]>0)
        plans.append(make(r,'ice_repair_first_board',ice and repair and statement and b['height'][t,j]==0,
            dict(ice_point_at=iso(days[t-1],'15:00'),statement_at=iso(days[t-1],'15:00'),repair_at=iso(r.day,'15:00'),
                 node_basis='v1：跌停不少于涨停→跌停减少且涨停增加；载体在冰点日已收涨')))
        ma10=float(b['ma10'][t,j]);floor=float(np.nanmin(D['low'][t-9:t+1,j]/D['factor'][t-9:t+1,j]))
        good=bool(np.isfinite(ma10) and D['close'][t,j]<ma10 and D['amount'][t,j]<D['amount'][t-1,j]
                  and D['close'][t,j]>D['low'][t,j] and np.isfinite(floor) and floor>0)
        plans.append(make(r,'midline_good_price',good,
            dict(good_price_basis='v1：缩量、MA10下方、收盘高于最低价；按昨收以内的实际报价入场',
                 long_trend_basis='v1：信号日前已知10交易日低点作为本笔结构锚',
                 long_trend_condition=dict(field='price',op='lt',value=round(floor,2)))))
    plans.sort(key=lambda row:(row['entry_day'],str(row['symbol']),row['card_id'],row['tag']))
    counts.update(total_candidates=len(plans),by_card=dict(Counter(r['card_id'] for r in plans)),
                  eligible_by_card=dict(Counter(r['card_id'] for r in plans if r['eligible_signal_close_plan'])))
    return plans,counts


def write_results(out,b):
    summary=json.loads((out/'summary.json').read_text('utf8'));trades=json.loads((out/'trades.json').read_text('utf8'))
    orders={r['id']:r for r in json.loads((out/'orders.json').read_text('utf8'))}
    with closing(sqlite3.connect('file:'+(out/'training.sqlite').resolve().as_posix()+'?mode=ro',uri=True)) as db:
        state=json.loads(db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()[0])
    groups={'尾盘/低吸套利':{'ordinary_tail','floor_rebound_arbitrage'},'分歧低吸':{'divergence_dip'},
            '打板/接力':{'board_relay'},'冰点修复首板':{'ice_repair_first_board'},'中线好价格':{'midline_good_price'}}
    dividend=Counter()
    for event in json.loads((out/'corporate-actions.json').read_text('utf8')):
        captured=state['entitlements'].get(str(event['event_id']),[]);qty=sum(l['quantity'] for l in captured)
        for lot in captured:
            card=lot['origin']['training_setup']['card_id']
            if qty:dividend[card]+=event['cash_claim']*lot['quantity']/qty
    rows=[]
    for label,cards in groups.items():
        ts=[r for r in trades if orders[r['order_id']]['training_setup']['card_id'] in cards]
        lots=[l for l in state['lots'] if l['origin']['training_setup']['card_id'] in cards]
        buys=[r for r in ts if r['side']=='buy'];sells=[r for r in ts if r['side']=='sell']
        value=sum(l['quantity']*state['marks'][l['symbol']]['price'] for l in lots)
        net=-sum(r['notional']+r['fee'] for r in buys)+sum(r['notional']-r['fee'] for r in sells)+value+sum(dividend[c] for c in cards)
        rows.append(dict(buy_type=label,candidates=sum(summary['candidate_counts'].get(c,0) for c in cards),
            eligible=sum(summary['eligible_by_type'].get(c,0) for c in cards),triggers=sum(summary['triggers'].get(c,0) for c in cards),
            buy_fills=len(buys),sell_fills=len(sells),realized_net_pnl=sum(r.get('pnl') or 0 for r in sells),
            open_quantity=sum(l['quantity'] for l in lots),ending_market_value=value,fees=sum(r['fee'] for r in ts),net_contribution=net))
    pd.DataFrame(rows).to_csv(out/'五买型成绩.csv',index=False,encoding='utf-8-sig')
    summary['scope']='五买型修正版v1，2021—2023已见训练；固定项目解释'
    summary['buy_type_results']=rows;atomic_json(out/'summary.json',clean(summary))
    text=['# 五买型修正版v1：训练成绩','',
        f"2021—2023共{summary['sessions']}交易日，期末净值{summary['terminal_equity']:,.2f}元，净收益{summary['net_return']:.2%}，年化{summary['annualized_return']:.2%}，最大回撤{summary['max_drawdown']:.2%}。",'',
        '| 买型 | 合格预案 | 触发 | 买入 | 卖出 | 净贡献（元） | 费用（元） |','| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for r in rows:text.append(f"| {r['buy_type']} | {r['eligible']} | {r['triggers']} | {r['buy_fills']} | {r['sell_fills']} | {r['net_contribution']:,.2f} | {r['fees']:,.2f} |")
    text+=['',f"期末现金{summary['ending_cash']:,.2f}元，仍持有{len(summary['ending_positions'])}只股票；净值含未卖持仓。五类贡献属于同一个资金账户。",'',*CHOICES,'',
        '入场与卖出使用原真实规则消费者，按买入类型执行，T+1和后续价格穿越仍由账户约束。本版是固定项目解释下的训练成绩。',
        '', '逐笔、订单、持仓及五买型成绩.csv均在同目录。']
    (out/'训练成绩.md').write_text('\n'.join(text),encoding='utf8');return summary


def run():
    OUT.mkdir(parents=True,exist_ok=True)
    b=prepare(frozen_diagnosis=True)
    if (OUT/'summary.json').exists():return write_results(OUT,b)
    grid,_=parameter_grid(HERE/'grid.json');p=Parameters(**{k:v for k,v in grid[0].items() if k!='parameter_id'})
    plans,counts=plans_for_five(b,p);cutoff=datetime.now(TZ)
    atomic_json(OUT/'解释.json',dict(version='five-types-v1',parameters=asdict(p),choices=CHOICES,candidates=counts,formed_at=cutoff.isoformat()))
    print(json.dumps(dict(started=cutoff.isoformat(),candidates=counts['by_card'],eligible=counts['eligible_by_card']),ensure_ascii=False),flush=True)
    account=TrainingAccount(b,p,OUT,cutoff)
    try:account.run(plans,Minutes(b,cutoff))
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info())
    return write_results(OUT,b)


def attach_feedback(out=OUT):
    """Put the delivered prior-session feedback beside each account close."""
    out=Path(out)
    feedback=pd.read_csv(HERE/'style_feedback/评分逐日输入.csv')
    equity=pd.read_csv(out/'equity.csv')
    daily=equity.merge(feedback,left_on='day',right_on='trade_day',how='left')
    daily['daily_net_return']=daily.equity/daily.equity.shift(1).fillna(10_000_000.)-1
    daily.to_csv(out/'每日成绩与昨日反馈.csv',index=False,encoding='utf-8-sig')
    summary=json.loads((out/'summary.json').read_text('utf8'))
    summary.pop('incomplete_buy_types',None)
    summary.update(definition_version='five-types-v1',chosen_defaults=CHOICES,
                   daily_feedback_input=str(HERE/'style_feedback/评分逐日输入.csv'))
    atomic_json(out/'summary.json',summary)
    path=out/'训练成绩.md';text=path.read_text('utf8')
    line='每天的账户成绩已并入上一交易日九项打法反馈，见每日成绩与昨日反馈.csv。'
    if line not in text:path.write_text(text+'\n\n'+line+'\n',encoding='utf8')
    return dict(days=len(daily),path=str(out/'每日成绩与昨日反馈.csv'))


if __name__=='__main__':
    s=run();print(json.dumps({k:s[k] for k in ('terminal_equity','net_return','max_drawdown','buy_fills','sell_fills','buy_type_results')},ensure_ascii=False),flush=True)
