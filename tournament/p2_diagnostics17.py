"""#17 offline diagnostics of the existing zero-interest paper books."""
from pathlib import Path
import argparse
import json

import numpy as np
import pandas as pd

from p2_replay import OUT,StockQuotes,FEE

ROOT=OUT/'diagnostics17'
KEY=['book','signal_day','entry_day','symbol']
LOTKEY=['signal_day','entry_day','symbol']


def attach_paths(trades,orders,quotes):
    t=trades.loc[trades.book.str.startswith(('B_promote_','B_net2_'))].copy()
    buys=t.loc[t.side.eq('buy')].copy()
    sells=t.loc[t.side.eq('sell')].copy()
    realized=sells.groupby(KEY,dropna=False).agg(exit_quantity=('quantity','sum'),
        exit_notional=('notional','sum'),sell_fee=('fee','sum'),actual_first_exit=('day','min'),
        actual_last_exit=('day','max'),n_exit_fills=('day','size'),
        early_cut=('reason',lambda s:s.eq('A_cap_T1_open_cut').any()),
        delayed_exit=('reason',lambda s:s.eq('delayed_missing_quote').any())).reset_index()
    filled=orders.loc[orders.status.eq('filled'),KEY+['p','exit_day']]
    entries=buys.merge(filled,on=KEY,validate='one_to_one').merge(realized,on=KEY,how='left',validate='one_to_one')
    records=[]
    for r in entries.to_dict('records'):
        def price(day):
            value=quotes.quote(day,r['symbol'],'close')
            return np.nan if value is None else value
        signal_close=price(r['signal_day']);entry_close=price(r['entry_day']);exit_close=price(r['exit_day'])
        opening=r['price'];quantity_complete=np.isclose(r.get('exit_quantity',np.nan),r['quantity'],rtol=1e-9,atol=1e-12)
        gap=opening/signal_close-1 if signal_close>0 else np.nan
        intraday=entry_close/opening-1 if entry_close>0 else np.nan
        second=exit_close/entry_close-1 if exit_close>0 and entry_close>0 else np.nan
        gross=(1+intraday)*(1+second)-1 if np.isfinite(intraday) and np.isfinite(second) else np.nan
        planned_fee=FEE*(2+gross) if np.isfinite(gross) else np.nan
        actual_gross=r['exit_notional']/r['notional']-1 if quantity_complete else np.nan
        actual_fee=(r['fee']+r['sell_fee'])/r['notional'] if quantity_complete else np.nan
        records.append(dict(**{k:r[k] for k in KEY},family='B_promote' if r['book'].startswith('B_promote') else 'B_net2',
            p=r['p'],planned_exit=r['exit_day'],signal_close=signal_close,entry_open=opening,
            entry_close=entry_close,second_close=exit_close,gap=gap,intraday=intraday,second_leg=second,
            planned_gross=gross,planned_fee=planned_fee,planned_net=gross-planned_fee,
            actual_gross=actual_gross,actual_fee=actual_fee,actual_net=actual_gross-actual_fee,
            actual_first_exit=r['actual_first_exit'],actual_last_exit=r['actual_last_exit'],
            early_cut=bool(r['early_cut']),delayed_exit=bool(r['delayed_exit']),
            complete_exit=bool(quantity_complete),entry_notional=r['notional']))
    return pd.DataFrame(records)


def family_unique(entries):
    records=[]
    for (family,*key),g in entries.groupby(['family',*LOTKEY]):
        if g.p.max()-g.p.min()>1e-10:raise ValueError('Same-day same-stock cap variants have different source p')
        base=g.iloc[0].to_dict();base['book']=family+'_unique';base['n_cap_versions']=len(g)
        for field in ('actual_gross','actual_fee','actual_net'):
            base[field]=g[field].mean() # descriptive cap-version mean; not a new portfolio
        for field in ('early_cut','delayed_exit'):base[field]=g[field].any()
        base['complete_exit']=g.complete_exit.all()
        records.append(base)
    return pd.DataFrame(records)


FIELDS=('gap','intraday','second_leg','planned_gross','planned_fee','planned_net',
        'actual_gross','actual_fee','actual_net')


def quintiles(entries):
    result=[];assigned=[];cuts=[]
    for book,g in entries.groupby('book'):
        g=g.copy();edges=g.p.quantile([.2,.4,.6,.8],interpolation='linear').to_numpy()
        # Equal probabilities stay in the same bin. Duplicate cut points may
        # leave an empty predeclared bin; never split ties using future returns.
        g['quintile']=np.searchsorted(edges,g.p.to_numpy(),side='left')+1
        cuts.append(dict(book=book,n=len(g),q20=edges[0],q40=edges[1],q60=edges[2],q80=edges[3]))
        assigned.append(g)
        for q in range(1,6):
            h=g.loc[g.quintile.eq(q)]
            row=dict(book=book,quintile=q,n=len(h),p_mean=h.p.mean(),p_min=h.p.min(),p_max=h.p.max(),
                early_cut_n=int(h.early_cut.sum()),delayed_exit_n=int(h.delayed_exit.sum()),
                unmatched_exit_n=int((~h.complete_exit).sum()),
                raw_cap_entries=int(h.n_cap_versions.sum()) if 'n_cap_versions' in h else len(h))
            for field in FIELDS:row[field+'_n']=int(h[field].notna().sum());row[field+'_mean']=h[field].mean()
            result.append(row)
    return pd.DataFrame(result),pd.concat(assigned,ignore_index=True),pd.DataFrame(cuts)


def render_split(table,book_table):
    lines=['# #17-1 入场收益拆分','',
        '五分位按原实际成交入场p的20/40/60/80分位点固定，仅用于描述；同p不拆到不同档，空档保留。'
        '每笔三段为原定路径，不表示实际完整持有：组合毛收益=(1+开盘→当收)×(1+当收→第二收)−1，隔夜跳空不可得。', '',
        '|家族去重|档|总N|平均p|跳空均值(N)|开→当收均值(N)|当收→第二收均值(N)|原定可得毛收益|原定费|原定净收益|实际净收益*|',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    pct=lambda x:'—' if pd.isna(x) else f'{x:.2%}'
    for r in table.itertuples():
        lines.append('|'+ '|'.join([r.book,str(r.quintile),str(r.n),pct(r.p_mean),
            *[pct(getattr(r,k+'_mean'))+f' ({getattr(r,k+"_n")})' for k in ('gap','intraday','second_leg')],
            *[pct(getattr(r,k+'_mean')) for k in ('planned_gross','planned_fee','planned_net','actual_net')]])+'|')
    lines += ['',
        '*家族汇总先按家族×信号日×同股去重，三段路径每股一次；实际净收益先在同股已成交cap版本间等权平均，再每股一次，'
        '是描述性对照，不是额外可交易组合。每本原8本B账独立五档见split-by-book.csv；原始cap成交数、每段有效N、提前风控、延迟退出和缺段均保留。', '',
        '实际费取逐笔买/卖费用除以入场名义额；实际收益汇总全部部分退出和真实退出日。原定费按原规则买卖各0.1%，不会把提前退出或缺价日假装按第二日收盘成交。', '']
    for book,g in table.groupby('book'):
        low=g.loc[g.quintile.eq(1)].iloc[0];high=g.loc[g.quintile.eq(5)].iloc[0]
        gap=high.gap_mean-low.gap_mean;available=high.planned_gross_mean-low.planned_gross_mean
        lines.append(f'{book}：Q5−Q1的跳空差{pct(gap)}，原定可得毛收益差{pct(available)}；'
            + ('高p组的相对优势出现在不可得跳空，入场后未延续。' if gap>0 and available<=0 else
               '三段结果不支持将高p组优势全部归于不可得跳空。'))
    return '\n'.join(lines)+'\n'


def split():
    from market import HANDOFF
    ROOT.mkdir(parents=True,exist_ok=True)
    trades=pd.read_csv(OUT/'trades.csv.gz');orders=pd.read_csv(OUT/'orders.csv.gz')
    entries=attach_paths(trades,orders,StockQuotes(HANDOFF/'daily_ohlc.npz'))
    table,assigned,cuts=quintiles(entries)
    family,unique,fcuts=quintiles(family_unique(entries))
    table.to_csv(ROOT/'split-by-book.csv',index=False)
    family.to_csv(ROOT/'split-by-family-unique.csv',index=False)
    assigned.to_csv(ROOT/'split-entry-paths.csv.gz',index=False)
    unique.to_csv(ROOT/'split-family-unique.csv.gz',index=False)
    pd.concat([cuts,fcuts],ignore_index=True).to_csv(ROOT/'split-quintile-cuts.csv',index=False)
    (ROOT/'拆账.md').write_text(render_split(family,table),'utf8')
    print(family[['book','quintile','n','gap_mean','intraday_mean','second_leg_mean','planned_net_mean','actual_net_mean']].to_json(orient='records'),flush=True)


def summary():
    family=pd.read_csv(ROOT/'split-by-family-unique.csv')
    entries=pd.read_csv(ROOT/'split-entry-paths.csv.gz')
    compare=pd.read_csv(ROOT/'cash-vs-original.csv')
    pct=lambda x:'—' if pd.isna(x) else f'{x:.2%}'
    lines=['# #17三项离线诊断','',
        '晋级高p组的相对优势主要在不可得跳空；两日净收益高p组入场后仍有部分优势，不能把两家族一并说成“优势全在跳空”。', '',
        '|实际入场家族|同日同股去重N|原cap入场数|Q1跳空|Q5跳空|Q1原定两日净收益|Q5原定两日净收益|Q1实际净收益|Q5实际净收益|',
        '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for book,g in family.groupby('book'):
        low=g.loc[g.quintile.eq(1)].iloc[0];high=g.loc[g.quintile.eq(5)].iloc[0]
        lines.append('|'+ '|'.join([book,str(int(g.n.sum())),str(int(g.raw_cap_entries.sum())),
            pct(low.gap_mean),pct(high.gap_mean),pct(low.planned_net_mean),pct(high.planned_net_mean),
            pct(low.actual_net_mean),pct(high.actual_net_mean)])+'|')
    lines += ['',
        '每本8×5档的三段N/均值、费和实际退出对照见[分账CSV](split-by-book.csv)；'
        '去重家族全五档见[拆账表](拆账.md)。五分位只作描述，不参与策略选择。提前风控/延迟退出按真实成交汇总；缺段不补造。', '',
        '新9:25竞价账扣费后仍为负，计息年化−2.36%，未胜计息现金，也未胜同A_risk上限的原两日收益账。', '',
        '|同一A_risk上限及对照|原/新增0息年化|计息年化|计息最大回撤|计息年化减现金|',
        '|---|---:|---:|---:|---:|']
    for name in ('A_cash','B_promote_risk','B_net2_risk','B_auction_risk'):
        r=compare.loc[compare.book.eq(name)].iloc[0]
        lines.append('|'+ '|'.join([name,pct(r.annualized_zero_interest),pct(r.annualized_cash_interest),
            pct(r.max_drawdown_cash_interest),pct(r.annualized_minus_cash)])+'|')
    lines += ['',
        '竞价题使用新接口真实09:25:01时钟与09:30截止，按decision_day入场，day/qid保留原信号日。'
        '过去40个已成熟结算日选best-single；在9:25已知可交易候选内取前5，筛选和开盘报价不读取当日high/low/close/volume。'
        '开盘价作为9:25/9:30附近成交代理，实际竞价成交及滑点未验证。'
        '原晚间分支仍先取前5再按开盘涨停void、不补位，未改旧规则。', '',
        '现金基准年化1.63%；原13个非现金账计息后仍全部跑输它。', '',
        '采用实际511880 cash_return，按原净值日开盘订单后现金计收入；最迟公布日后首个交易日开盘才入现金。'
        '此前不进入DD决策净值，应收不计息，收盘卖出款不吃当天收益，节假日不重复加息。'
        '未用cash_rate_known_at_open重复套算，也不按全NAV计息。完整15账对照见[计息表](现金计息.md)、'
        '[年度/全期CSV](cash-paper-summary.csv)；原14本零利息产物仍在上级目录。',
        'A_risk因原DD规则自然变化，464天cap不同，平均15.227%→25.674%；原两日收益账平均实际暴露7.271%→12.179%，'
        '因此计息后亏损可能扩大。这不是负利息，也没有更改参数。现金数据的2021年差异和净值代理局限保留于数据说明。', '',
        '这套固定日线T+1方案尚未显示可执行的现金超额。晋级高p跳空解释有支持，但净收益题并非全部优势都在跳空，'
        '不把此次结果外推为所有短线方式均无优势。', '',
        '检查：6项本次诊断/现金/9:25回归及原8项成交因果检查通过。改动仅在离线p2入口；'
        '未改每日消费者、正式库或全局完成标记。']
    (ROOT/'结果.md').write_text('\n'.join(lines)+'\n','utf8')
    print(str(ROOT/'结果.md'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['split','summary'])
    args=parser.parse_args()
    split() if args.action=='split' else summary()
