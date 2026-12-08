"""Describe the existing five-type account by prior-session feedback."""
from __future__ import annotations

from collections import defaultdict
from contextlib import closing
from pathlib import Path
import json
import sqlite3

import pandas as pd

HERE=Path(__file__).resolve().parent
ACCOUNT=HERE/'daily_exam_v2/account-training-five-types-v1'
FEEDBACK=HERE/'style_feedback'
TYPES=('尾盘买/低吸套利','分歧低吸','打板/接力','冰点修复首板','中线好价格')
STATES=(('反核','挣钱'),('反核','不挣钱'),('反核','反馈缺失'),
        ('低吸','挣钱'),('低吸','不挣钱'),('低吸','反馈缺失'))


def state(value):
    if pd.isna(value):return '反馈缺失'
    return '挣钱' if float(value)>0 else '不挣钱'


def within_type_section(out):
    """Compare both feedback states using the same pooled buy-type weights."""
    subset=out.loc[out['阶梯维度'].eq('低吸')&out['仓位状态'].eq('已平仓')]
    positive=subset.loc[subset['入场前反馈'].eq('挣钱')].set_index('买型')
    nonpositive=subset.loc[subset['入场前反馈'].eq('不挣钱')].set_index('买型')
    common=[k for k in TYPES if positive.at[k,'买入笔数']>0 and nonpositive.at[k,'买入笔数']>0]
    pooled=sum(positive.at[k,'买入笔数']+nonpositive.at[k,'买入笔数'] for k in common)
    a=positive.loc['全部买型'];b=nonpositive.loc['全部买型']
    lines=['','## 同买型比较：低吸正反馈与非正反馈','',
        f"正反馈组的平均单笔扣费收益为 {a['单笔平均收益_pct']:+.2f}%（{int(a['买入笔数'])} 笔），非正组为 {b['单笔平均收益_pct']:+.2f}%（{int(b['买入笔数'])} 笔），相差 {a['单笔平均收益_pct']-b['单笔平均收益_pct']:+.2f} 个百分点。",
        '', '| 原买型 | 正反馈组：笔数 / 平均收益 | 非正组：笔数 / 平均收益 | 差值（百分点） | 两组合并权重 |',
        '| --- | ---: | ---: | ---: | ---: |']
    fixed_positive=0.;fixed_nonpositive=0.
    for kind in common:
        x=positive.loc[kind];y=nonpositive.loc[kind];weight=(x['买入笔数']+y['买入笔数'])/pooled
        fixed_positive+=weight*x['单笔平均收益_pct'];fixed_nonpositive+=weight*y['单笔平均收益_pct']
        lines.append(f"| {kind} | {int(x['买入笔数'])} / {x['单笔平均收益_pct']:+.2f}% | {int(y['买入笔数'])} / {y['单笔平均收益_pct']:+.2f}% | {x['单笔平均收益_pct']-y['单笔平均收益_pct']:+.2f} | {weight:.2%} |")
    gap=fixed_positive-fixed_nonpositive;raw_gap=a['单笔平均收益_pct']-b['单笔平均收益_pct']
    lines+=['',f'以两组共 {int(pooled)} 笔平仓在各买型中的合并占比作为同一套固定权重，正、非正组标准化均值分别为 **{fixed_positive:+.2f}% 和 {fixed_nonpositive:+.2f}%**，相差 **{gap:+.2f} 个百分点**。原始差值中约 {raw_gap-gap:.2f} 个百分点随买型权重统一而消失。',
        '冰点修复首板两组均无成交；中线仅 2 笔对 1 笔、分歧低吸仅 15 笔对 6 笔。反馈缺失的 18 笔平仓和 2 笔未平仓未纳入本次比较。这是训练期描述，不能据此推断因果。']
    return lines


def build():
    trades=json.loads((ACCOUNT/'trades.json').read_text('utf8'))
    orders=json.loads((ACCOUNT/'orders.json').read_text('utf8'))
    actions=json.loads((ACCOUNT/'corporate-actions.json').read_text('utf8'))
    account_summary=json.loads((ACCOUNT/'summary.json').read_text('utf8'))
    cutoff=pd.Timestamp(account_summary['source_cutoff'])
    scoring=pd.read_csv(FEEDBACK/'评分逐日输入.csv',dtype={'trade_day':str,'feedback_day':str}).set_index('trade_day')
    daily=pd.read_parquet(FEEDBACK/'by_day.parquet').set_index('day')
    order_by_id={r['id']:r for r in orders}
    buys={r['order_id']:r for r in trades if r['side']=='buy'}
    sells=defaultdict(list)
    for r in trades:
        if r['side']=='sell':sells[r['origin_order_id']].append(r)
    uri='file:'+(ACCOUNT/'training.sqlite').resolve().as_posix()+'?mode=ro'
    with closing(sqlite3.connect(uri,uri=True)) as db:
        book_id=next(iter(buys.values()))['portfolio_id']
        book=json.loads(db.execute('SELECT state FROM books WHERE id=?',(book_id,)).fetchone()[0])
    open_lots={r['origin']['id']:r for r in book['lots']}
    dividends=defaultdict(float)
    for action in actions:
        captured=book['entitlements'][str(action['event_id'])]
        quantity=sum(r['quantity'] for r in captured)
        for r in captured:
            dividends[r['origin']['id']]+=float(action['cash_claim'])*r['quantity']/quantity
    records=[]
    for order_id,buy in buys.items():
        trading_day=buy['day'];known=scoring.loc[trading_day];feedback_day=known['feedback_day'];feedback=daily.loc[feedback_day]
        if not feedback_day<trading_day or pd.Timestamp(feedback['market_closed_at'])>pd.Timestamp(order_by_id[order_id]['decided_at']):
            raise ValueError('Feedback is not from a completed session before the entry decision')
        if pd.Timestamp(feedback['local_available_at'])>cutoff:
            raise ValueError('Feedback was acquired after the account source cutoff')
        for key in ('floor_rebound_t1_price_return','strong_ma5_next_return'):
            value=feedback.get(key);cohort=feedback.get(key+'__cohort_day')
            if pd.notna(value) and (pd.isna(cohort) or str(cohort)>=feedback_day):
                raise ValueError('Price feedback has not matured by the feedback session')
        if buy['entry_type'] not in TYPES:raise ValueError('Unrecognized original buy type')
        outcomes=sells.get(order_id,[]);lot=open_lots.get(order_id)
        if len(outcomes)>1 or (outcomes and lot) or (not outcomes and not lot):
            raise ValueError('Entry has a partial, repeated, or unlinked outcome; keep it separate')
        record=dict(order_id=order_id,symbol=buy['symbol'],day=trading_day,feedback_day=feedback_day,
            entry_type=buy['entry_type'],reaction_state=state(feedback.get('floor_rebound_t1_price_return')),
            dip_state=state(known.get('strong_ma5_next_return')),buy_fee=float(buy['fee']),
            cost=float(buy['notional'])+float(buy['fee']),dividend=dividends[order_id])
        if outcomes:
            sold=outcomes[0];record.update(position='已平仓',pnl=float(sold['pnl']),sell_fee=float(sold['fee']),
                result_return=float(sold['pnl'])/record['cost'],open_cost=None,open_value=None,open_mark=None)
        else:
            price=book['marks'][lot['symbol']]['price'];value=lot['quantity']*price
            record.update(position='未平仓',pnl=None,sell_fee=None,result_return=None,
                open_cost=float(lot['cost']),open_value=value,open_mark=value-float(lot['cost']))
        records.append(record)
    assert len(records)==account_summary['buy_fills'] and sum(r['position']=='已平仓' for r in records)==account_summary['sell_fills']
    table=pd.DataFrame(records);rows=[]
    for axis,label in STATES:
        metric='reaction_state' if axis=='反核' else 'dip_state'
        subgroup=table.loc[table[metric].eq(label)]
        for kind in ('全部买型',*TYPES):
            sample=subgroup if kind=='全部买型' else subgroup.loc[subgroup.entry_type.eq(kind)]
            for position in ('已平仓','未平仓'):
                q=sample.loc[sample.position.eq(position)]
                if position=='未平仓' and q.empty:continue
                returns=q.result_return.dropna()
                rows.append(dict(阶梯维度=axis,入场前反馈=label,买型=kind,仓位状态=position,买入笔数=len(q),
                    正收益笔数=int(q.pnl.gt(0).sum()) if position=='已平仓' else None,
                    正收益占比_pct=float(q.pnl.gt(0).mean()*100) if position=='已平仓' and len(q) else None,
                    扣费已实现盈亏_元=float(q.pnl.sum()) if position=='已平仓' and len(q) else None,
                    单笔平均收益_pct=float(returns.mean()*100) if len(returns) else None,
                    单笔收益中位数_pct=float(returns.median()*100) if len(returns) else None,
                    已平买卖费用_元=float((q.buy_fee+q.sell_fee).sum()) if position=='已平仓' and len(q) else None,
                    账内税前分红_元=float(q.dividend.sum()) if len(q) else None,
                    未平持仓成本_元=float(q.open_cost.sum()) if position=='未平仓' else None,
                    未平期末市值_元=float(q.open_value.sum()) if position=='未平仓' else None,
                    未平账面变动_元=float(q.open_mark.sum()) if position=='未平仓' else None,
                    未平证券='、'.join(q.symbol) if position=='未平仓' else None))
    out=pd.DataFrame(rows);csv_path=FEEDBACK/'反馈阶梯_五买型训练分组.csv'
    out.to_csv(csv_path,index=False,encoding='utf-8-sig',float_format='%.6f')
    lines=['# 五买型训练：入场前反馈与实际成交','',
        '2021—2023 原训练账共 254 笔买入；其中 252 笔已平仓、2 笔期末未平仓。反馈取买入前一交易日收盘且此前信号已成熟的原价格代理；反核和低吸两组分别统计，同一笔可同时属于两组。本表按次日实际入场分组，与原阶梯的后第 1—3 日信号口径不同。','',
        '| 入场前反馈 | 已平仓笔数 | 扣费已实现盈亏 | 单笔平均收益 | 正收益占比 | 未平仓笔数 | 未平账面变动 |',
        '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for axis,label in STATES:
        a=out.loc[out.阶梯维度.eq(axis)&out.入场前反馈.eq(label)&out.买型.eq('全部买型')]
        closed=a.loc[a.仓位状态.eq('已平仓')].iloc[0];opened=a.loc[a.仓位状态.eq('未平仓')]
        def fmt(v,spec):return '—' if pd.isna(v) else format(v,spec)
        lines.append(f"| {axis}{label} | {int(closed.买入笔数)} | {fmt(closed.扣费已实现盈亏_元,',.2f')} | {fmt(closed.单笔平均收益_pct,'.2f')}% | {fmt(closed.正收益占比_pct,'.2f')}% | {int(opened.买入笔数.sum())} | {fmt(opened.未平账面变动_元.sum(),',.2f') if len(opened) else '—'} |")
    lines+=['','明细按原买型、反馈状态和已平／未平仓分列，见同目录 `反馈阶梯_五买型训练分组.csv`。',
        '正、非正分别以原价格代理大于零、等于或小于零划分；缺失单列。已实现盈亏直接采用原卖出成交的 pnl，包含原买卖费用及滑点；收益率以原买入金额加费用为分母。账内税前分红已通过原账成本调整计入成交盈亏，明细只另列分红金额，不重复相加。未平仓只列原账期末成本、市值及账面变动，不当成卖出。',
        '来源为原 `daily_exam_v2/account-training-five-types-v1/` 成交和持仓，反馈日取同目录 `评分逐日输入.csv`，反核价格代理取 `by_day.parquet`。',
        '这是固定参数、同一账户的训练期描述；状态可能重叠，样本量不同，不能据此判定因果或重新选择参数。历史日线是后来取得的资料，结果按历史收盘和成熟日对齐，并非声称当时本机已存档。']
    lines.extend(within_type_section(out))
    (FEEDBACK/'反馈阶梯_五买型训练分组.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    return out


if __name__=='__main__':
    result=build();print('rows',len(result),'path',FEEDBACK/'反馈阶梯_五买型训练分组.csv')
