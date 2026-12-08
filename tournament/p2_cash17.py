"""#17 cash NAV income, recognized only after its conservative publication date.

One choice only: actual cash_return on the NAV date's cash left after opening
orders. Post-close asset-sale proceeds and non-cash claims are excluded. The
income is credited on the first trading open strictly after available_by_date.
Until that open it is absent from decision NAV; no use of future NAV in DD.
Actual NAV returns already contain holiday income: never multiply by gap days.
"""
from pathlib import Path
import json

import numpy as np
import pandas as pd

from p2_replay import OUT,StockQuotes,etf_book,stock_book,state_signals,statistics

ROOT=OUT/'diagnostics17'
CASH_PATH=ROOT/'inputs/cash-511880.csv'


def auction_zero(source,quotes,calendar):
    """New auction comparator only; never replace the original zero-interest 14."""
    old=pd.read_csv(OUT/'equity.csv.gz')
    caps=old.loc[old.book.eq('A_risk')].set_index('day').cap.to_dict()
    book,ledger,orders=stock_book(source,quotes,caps,'B_auction_risk',calendar,
        template=source.template.unique()[0],probability='best_single',decision='auction')
    book.to_csv(ROOT/'auction-zero-equity.csv.gz',index=False)
    ledger.to_csv(ROOT/'auction-zero-trades.csv.gz',index=False)
    orders.to_csv(ROOT/'auction-zero-orders.csv.gz',index=False)
    scores=statistics(book);scores.to_csv(ROOT/'auction-zero-summary.csv',index=False)
    return book,scores


class CashIncome:
    def __init__(self,rates):
        self.rates=rates.set_index('date').to_dict('index')
        self.basis={};self.posted=set();self.events=[]

    def opening(self,day):
        amount=0.
        for date,basis in self.basis.items():
            if date in self.posted:continue
            r=self.rates[date]
            if r['cash_return_available_by_date']>=day:continue
            income=basis*float(r['cash_return'])
            amount+=income;self.posted.add(date)
            self.events.append(dict(nav_date=date,available_by_date=r['cash_return_available_by_date'],
                posted_day=day,cash_basis=basis,actual_cash_return=float(r['cash_return']),income=income))
        return amount

    def closing(self,day,cash_after_open):
        if day not in self.rates:raise ValueError('Missing actual cash NAV return '+day)
        self.basis[day]=max(0.,float(cash_after_open))

    def unposted(self):
        return sum(b*float(self.rates[d]['cash_return']) for d,b in self.basis.items() if d not in self.posted)


def run(auction=None):
    from tournament import _calendar
    from market import HANDOFF
    ROOT.mkdir(parents=True,exist_ok=True)
    calendar=_calendar();rates=pd.read_csv(CASH_PATH)
    probabilities=pd.read_csv(OUT/'probabilities.csv.gz')
    extra=pd.read_csv(OUT/'extension-probabilities.csv.gz')
    signal,_=state_signals(probabilities)
    for r in extra.loc[extra.template.eq('hs300_entry_adverse_gt3_5d')].itertuples():
        signal.setdefault(r.day,{})['risk']=1-getattr(r,'aggregate')
    prices=pd.read_csv(OUT/'inputs/ETF510300-unadjusted.csv').set_index('date')
    dividends=pd.read_csv(OUT/'inputs/ETF510300-dividends.csv')
    daily=[];trades=[];orders=[];postings=[];pending=[];a_books={}
    def keep(name,book,ledger,model,order=None):
        daily.append(book);trades.append(ledger)
        if order is not None:orders.append(order)
        postings.extend(dict(book=name,**e) for e in model.events)
        pending.append(dict(book=name,terminal_unposted_cash_income=model.unposted()))
    reuse=auction is not None and (ROOT/'cash-equity.csv.gz').exists()
    if reuse:
        prior=pd.read_csv(ROOT/'cash-equity.csv.gz')
        daily.append(prior.loc[prior.book.ne('B_auction_risk')])
        for field,target in [('cash-trades.csv.gz',trades),('cash-orders.csv.gz',orders)]:
            frame=pd.read_csv(ROOT/field);target.append(frame.loc[frame.book.ne('B_auction_risk')])
        frame=pd.read_csv(ROOT/'cash-income-postings.csv.gz')
        postings.extend(frame.loc[frame.book.ne('B_auction_risk')].to_dict('records'))
        frame=pd.read_csv(ROOT/'cash-terminal-unposted.csv')
        pending.extend(frame.loc[frame.book.ne('B_auction_risk')].to_dict('records'))
        a_books['risk']=prior.loc[prior.book.eq('A_risk')]
    else:
        for name in ('baseline','positive','all_state','risk','full','cash'):
            model=CashIncome(rates)
            book,ledger=etf_book(prices,signal,dividends,name,calendar,benchmark=name in ('full','cash'),cash_model=model)
            a_books[name]=book;keep('A_'+name,book,ledger,model)
    quotes=StockQuotes(HANDOFF/'daily_ohlc.npz')
    for family,source,template,probability in ([] if reuse else [('promote',probabilities,'promote','best_single'),
                                              ('net2',extra,'net_return_positive_2d','aggregate')]):
        for cap in ('baseline','positive','all_state','risk'):
            name='B_'+family+'_'+cap;model=CashIncome(rates)
            book,ledger,order=stock_book(source,quotes,a_books[cap].set_index('day').cap.to_dict(),name,
                calendar,template=template,probability=probability,cash_model=model)
            keep(name,book,ledger,model,order)
    if auction is not None:
        source=pd.read_csv(auction)
        from scoreboard import _instant
        for r in source.itertuples():
            created=_instant(r.created_at);deadline=_instant(r.forecast_deadline)
            if (created is None or deadline is None or created.date().isoformat()!=r.decision_day
                or created<_instant(r.decision_day+'T09:25:00+08:00') or not created<deadline):
                raise ValueError('Invalid actual 09:25 decision clock')
        name='B_auction_risk';model=CashIncome(rates)
        templates=source.template.unique()
        if len(templates)!=1:raise ValueError('Auction probabilities must contain exactly one new template')
        book,ledger,order=stock_book(source,quotes,a_books['risk'].set_index('day').cap.to_dict(),name,
            calendar,template=templates[0],probability='best_single',cash_model=model,decision='auction')
        keep(name,book,ledger,model,order)
        auction_zero(source,quotes,calendar)
    equity=pd.concat(daily,ignore_index=True);ledger=pd.concat(trades,ignore_index=True)
    equity.to_csv(ROOT/'cash-equity.csv.gz',index=False);ledger.to_csv(ROOT/'cash-trades.csv.gz',index=False)
    pd.concat(orders,ignore_index=True).to_csv(ROOT/'cash-orders.csv.gz',index=False)
    pd.DataFrame(postings).to_csv(ROOT/'cash-income-postings.csv.gz',index=False)
    pd.DataFrame(pending).to_csv(ROOT/'cash-terminal-unposted.csv',index=False)
    summary=statistics(equity);summary.to_csv(ROOT/'cash-paper-summary.csv',index=False)
    original=pd.read_csv(OUT/'paper-summary.csv')
    if auction is not None:original=pd.concat([original,pd.read_csv(ROOT/'auction-zero-summary.csv')],ignore_index=True)
    compare=original.loc[original.period.eq('full')].merge(summary.loc[summary.period.eq('full')],
        on='book',how='outer',suffixes=('_zero_interest','_cash_interest'))
    cash=summary.loc[summary.book.eq('A_cash')&summary.period.eq('full')].iloc[0]
    compare['annualized_minus_cash']=compare.annualized_cash_interest-cash.annualized
    zero_equity=pd.read_csv(OUT/'equity.csv.gz')
    if auction is not None:zero_equity=pd.concat([zero_equity,pd.read_csv(ROOT/'auction-zero-equity.csv.gz')],ignore_index=True)
    cap_changes=[]
    for name,g in equity.groupby('book'):
        old=zero_equity.loc[zero_equity.book.eq(name),['day','cap']]
        matched=g[['day','cap']].merge(old,on='day',suffixes=('_cash','_zero'))
        cap_changes.append(dict(book=name,cap_changed_days=int((matched.cap_cash-matched.cap_zero).abs().gt(1e-12).sum()) if len(matched) else np.nan))
    compare=compare.merge(pd.DataFrame(cap_changes),on='book',how='left')
    compare.to_csv(ROOT/'cash-vs-original.csv',index=False)
    render(compare,summary,cash,auction is not None)
    print(compare[['book','annualized_zero_interest','annualized_cash_interest','annualized_minus_cash',
                   'max_drawdown_cash_interest']].to_json(orient='records'),flush=True)
    print(json.dumps(dict(books=summary.book.nunique(),postings=len(postings),
        total_posted_income=float(sum(e['income'] for e in postings)),auction=auction is not None)),flush=True)


def render(compare,summary,cash,auction_ready):
    pct=lambda x:'—' if pd.isna(x) else f'{x:.2%}'
    lines=['# #17-3 现金按511880可得净值收入结算','',
        (f"13本原非现金账计息后仍全部跑输现金基准（年化{cash.annualized:.2%}）。" if
         compare.loc[~compare.book.isin(['A_cash','B_auction_risk']),'annualized_minus_cash'].le(0).all() else
         f"现金基准年化{cash.annualized:.2%}；结果逐项与该基准并排。")+
        '仓位档、选股、持有期、费率不改，利息改变已知净值后DD按原函数自然变化。','',
        '|账本|原0息年化|计息年化|计息最大回撤|计息Sharpe|计息年化换手|年化减现金基准|',
        '|---|---:|---:|---:|---:|---:|---:|']
    for r in compare.itertuples():
        sharpe='—' if pd.isna(r.sharpe_cash_interest) else f'{r.sharpe_cash_interest:.3f}'
        lines.append('|'+ '|'.join([r.book,pct(r.annualized_zero_interest),pct(r.annualized_cash_interest),
            pct(r.max_drawdown_cash_interest),sharpe,f'{r.turnover_annual_cash_interest:.2f}',pct(r.annualized_minus_cash)])+'|')
    lines += ['',
        '固定口径：使用实际cash_return事后基金回报，基数为该净值日开盘订单完成后剩余现金；'
        '当日收盘卖出款及未到账ETF红利应收不进入该日基数。最迟公布日之后首个交易日开盘才结算这笔收入，'
        '此前不进可用于DD的净值；到账现金可供该次开盘订单使用。按该真实对应期收益只计一次，不把cash_rate_known_at_open当每日利率反复乘。',
        '周五/节前NAV已反映休息日收入，非交易日不另加息。期末尚未可得收入单列cash-terminal-unposted.csv，'
        '不提前放入净值或订单资金。511880收益本身已含分红，不再重复加分红；非现金应收不计息，且从未按全NAV计息。',
        '这是净值现金代理，未模拟511880场内溢折价、交易费及申赎限制。原始序列2021年与官方年报差约−0.0225个百分点，原因未明；'
        '其余核对年份接近，不声称逐年完全一致。来源与可得时点假定见inputs/cash-511880-source.md。',
        '原零利息成果保留于上级目录；年度/全期完整表为cash-paper-summary.csv，逐日净值、真实计息基数和到账时间另附。',
        '计息会改变已知净值、DD与原函数触发的仓位，从而改变交易数量与后续盈亏；现金收益不是对旧净值曲线作机械加法。各账cap变化天数见cash-vs-original.csv。',
        '现成逐日账对照：A_risk有464天cap改变，平均15.227%→25.674%；B_net2_risk平均实际暴露7.271%→12.179%，'
        'B_promote_risk为4.958%→8.285%。这是原DD规则随计息净值变化的结果，不是利息本身为负，未为解释再次跑模拟。',
        'B_auction已按事先固定A_risk同一上限加入；新时点先剔除9:25已知不可买候选，再按因果best-single p取前5。' if auction_ready else
        'B_auction等新题概率接口完成后加入，事先固定A_risk同一上限，不依据结果择优。']
    (ROOT/'现金计息.md').write_text('\n'.join(lines)+'\n','utf8')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--auction-probabilities',type=Path)
    args=parser.parse_args();run(args.auction_probabilities)
