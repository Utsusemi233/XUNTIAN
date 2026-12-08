"""Independent #15-3 fixed historical paper books. Never imports a daily runner.

ETF trades use actual unadjusted 510300 quotes and separately recorded dividend
entitlements. Stocks use the frozen market bundle's common adjusted scale as
continuous units. No order-book, round-lot or market-impact claims are made.
"""
import argparse
from bisect import bisect_left
from collections import defaultdict
from pathlib import Path
import json
import math

import numpy as np
import pandas as pd

from p2_aggregate import OUT,START,END,STATES

FEE=.001  # 0.2% complete round trip, charged on actual buy and sell notionals.
TRIAL=.10
BANDS=(0.,.3,.6,1.)


def band(p):
    return 0. if not np.isfinite(p) or p<.45 else .3 if p<.55 else .6 if p<=.65 else 1.


def risk_cap(p,drawdown,losses):
    value=band(p)
    if losses>=4:value=BANDS[max(0,BANDS.index(value)-1)]
    if drawdown>.15:value=min(value,TRIAL)
    elif drawdown>.08:value*=.5
    return value


def state_signals(probabilities):
    states=probabilities.loc[probabilities.template.isin(STATES)]
    result={};audit=[]
    for day,g in states.groupby('day'):
        if g.template.nunique()!=len(STATES):continue
        positive=g.loc[g.positive]
        # A prediction of many limit-downs is risk-off. Only this explicitly
        # directed template is complemented; source probabilities/skills stay intact.
        baseline_p=g.baseline.where(g.template.ne('limit_down_over_30'),1-g.baseline)
        aggregate_p=g['aggregate'].where(g.template.ne('limit_down_over_30'),1-g['aggregate'])
        p0=float(baseline_p.mean())
        result[day]=dict(baseline=p0,positive=float(aggregate_p.loc[positive.index].mean()) if len(positive) else p0,
                         all_state=float(aggregate_p.mean()))
        audit.append(dict(day=day,positive_templates='|'.join(sorted(positive.template)),
                          n_positive=len(positive),**result[day]))
    return result,pd.DataFrame(audit)


def etf_book(prices,signals,dividends,name,calendar,benchmark=False,cash_model=None,cap_multipliers=None):
    cash=1.;shares=cost=receivable=0.;peak=previous=1.;streak=0
    entitlements={};claims={};daily=[];trades=[]
    events=dividends.to_dict('records')
    days=[d for d in calendar if START<=d<=END]
    def sell(qty,price,day,reason):
        nonlocal cash,shares,cost,streak
        if qty<=1e-14:return 0.
        amount=qty*price;allocated=cost*qty/shares
        proceeds=amount*(1-FEE);pnl=proceeds-allocated
        cash+=proceeds;shares-=qty;cost-=allocated
        streak=streak+1 if pnl<0 else 0
        trades.append(dict(book='A_'+name,day=day,side='sell',symbol='510300',quantity=qty,
                           price=price,notional=amount,fee=amount*FEE,pnl=pnl,reason=reason))
        return amount
    for di,day in enumerate(days):
        row=prices.loc[day];opening=float(row.open_cny);close=float(row.close_cny)
        if not (opening>0 and close>0):raise ValueError('Missing actual ETF execution quote '+day)
        turnover=0.;dividend_cash=0.;streak_before=streak
        cash_interest=cash_model.opening(day) if cash_model is not None else 0.
        cash+=cash_interest
        # The entitlement was fixed at record-date close; ex-date creates a claim.
        for i,e in enumerate(events):
            if e['ex_date']==day:
                claim=entitlements.get(i,0.)*float(e['cash_dividend_cny_per_share'])
                claims[i]=claim;receivable+=claim;cost-=claim
        pos=bisect_left(calendar,day);signal_day=calendar[pos-1] if pos else None
        p=signals.get(signal_day,{}).get(name,np.nan)
        dd=1-previous/peak
        cap=(1. if name=='full' else 0.) if benchmark else risk_cap(p,dd,streak)
        if cap_multipliers is not None and not benchmark:
            cap*=float(cap_multipliers.get(signal_day,1.))
        nav_open=cash+shares*opening+receivable
        desired=cap*nav_open;value=shares*opening
        if value>desired+1e-12:
            sell_value=min(value,(value-desired)/(1-cap*FEE))
            turnover+=sell(sell_value/opening,opening,day,'open_rebalance')
        elif value<desired-1e-12 and di<len(days)-1:
            buy=min((desired-value)/(1+cap*FEE),cash/(1+FEE))
            if buy>1e-14:
                qty=buy/opening;cash-=buy*(1+FEE);shares+=qty;cost+=buy*(1+FEE);turnover+=buy
                trades.append(dict(book='A_'+name,day=day,side='buy',symbol='510300',quantity=qty,
                    price=opening,notional=buy,fee=buy*FEE,pnl=np.nan,reason='next_open'))
        # Cash income uses cash remaining after opening orders, not closing sale
        # proceeds or non-cash dividend claims. With no cash model, legacy math is unchanged.
        eligible_cash=cash
        if cash_model is not None:cash_model.closing(day,eligible_cash)
        # No final-day new buy; all final liquidation is T+1 eligible.
        if di==len(days)-1:turnover+=sell(shares,close,day,'terminal_close_T1')
        for i,e in enumerate(events):
            if e['record_date']==day:entitlements[i]=shares
            if e['payment_date']<=day and i in claims:
                paid=claims.pop(i);receivable-=paid;cash+=paid;dividend_cash+=paid
        nav=cash+shares*close+receivable
        daily.append(dict(book='A_'+name,day=day,nav=nav,daily_return=nav/previous-1,
            cap=cap,p=p,drawdown_before=dd,loss_streak_before=streak_before,cash=cash,receivable=receivable,
            exposure=shares*close/nav,turnover=turnover/(2*previous),dividend_cash=dividend_cash,
            stale_marks=0,cap_overhang=0))
        if cash_model is not None:daily[-1].update(cash_interest=cash_interest,cash_interest_basis=eligible_cash)
        previous=nav;peak=max(peak,nav)
    return pd.DataFrame(daily),pd.DataFrame(trades)


class StockQuotes:
    def __init__(self,path):
        with np.load(path,allow_pickle=False) as z:
            self.data={k:z[k] for k in ('open','close','volume','upper','factor')}
            self.days={str(v):i for i,v in enumerate(z['days'])}
            self.symbols={str(v):i for i,v in enumerate(z['symbols'])}

    def quote(self,day,symbol,kind):
        i=self.days.get(day);j=self.symbols.get(symbol)
        if i is None or j is None:return None
        price=float(self.data[kind][i,j]);volume=float(self.data['volume'][i,j])
        return price if math.isfinite(price) and price>0 and volume>0 else None

    def opening_price(self,day,symbol):
        """Opening-auction observation: deliberately independent of day HLCV."""
        i=self.days.get(day);j=self.symbols.get(symbol)
        if i is None or j is None:return None
        price=float(self.data['open'][i,j])
        return price if math.isfinite(price) and price>0 else None

    def auction_status(self,day,symbol):
        opening=self.opening_price(day,symbol)
        if opening is None:return 'missing_auction_open'
        i=self.days[day];j=self.symbols[symbol]
        upper=float(self.data['upper'][i,j]);factor=float(self.data['factor'][i,j])
        if not math.isfinite(upper) or upper<=0 or not math.isfinite(factor):return 'missing_auction_limit'
        return 'filled' if opening<upper-abs(factor)*.0051 else 'opening_limit_void'

    def buyable(self,day,symbol):
        return self.buy_status(day,symbol)=='filled'

    def buy_status(self,day,symbol):
        opening=self.quote(day,symbol,'open')
        if opening is None:return 'entry_nontrading_or_missing'
        i=self.days[day];j=self.symbols[symbol]
        upper=float(self.data['upper'][i,j]);factor=float(self.data['factor'][i,j])
        if not math.isfinite(upper) or upper<=0:return 'missing_entry_limit'
        return 'filled' if opening<upper-abs(factor)*.0051 else 'opening_limit_void'


def stock_book(probabilities,quotes,caps,name,calendar,template='promote',probability='best_single',cash_model=None,
               decision='night'):
    source=probabilities.loc[probabilities.template.eq(template)].copy()
    choice_day='decision_day' if decision=='auction' else 'day'
    choices={day:g.sort_values([probability,'subject'],ascending=[False,True]) for day,g in source.groupby(choice_day)}
    opening_quote=(lambda d,s:quotes.opening_price(d,s)) if decision=='auction' else (lambda d,s:quotes.quote(d,s,'open'))
    opening_status=quotes.auction_status if decision=='auction' else quotes.buy_status
    cash=previous=1.;lots=[];daily=[];trades=[];orders=[]
    days=[d for d in calendar if START<=d<=END]
    def execute_sell(lot,qty,price,day,reason):
        nonlocal cash
        amount=qty*price;basis=lot['cost']*qty/lot['quantity'];pnl=amount*(1-FEE)-basis
        cash+=amount*(1-FEE);lot['cost']-=basis;lot['quantity']-=qty
        assert day>lot['entry_day'],'T+0 sale is forbidden'
        trades.append(dict(book=name,day=day,side='sell',symbol=lot['symbol'],quantity=qty,price=price,
            notional=amount,fee=amount*FEE,pnl=pnl,reason=reason,signal_day=lot['signal_day'],
            entry_day=lot['entry_day'],planned_exit=lot['exit_day']))
        if decision=='auction':trades[-1]['decision_at']=lot['decision_at']
        return amount
    for day in days:
        cap=float(caps.get(day,0.));turnover=0.;stale=0
        cash_interest=cash_model.opening(day) if cash_model is not None else 0.
        cash+=cash_interest
        pos=bisect_left(calendar,day);signal_day=calendar[pos-1] if pos else None
        for lot in lots:
            price=opening_quote(day,lot['symbol'])
            if price is not None:lot['mark']=price
        value=sum(l['quantity']*l['mark'] for l in lots);nav_open=cash+value
        excess=max(0.,(value-cap*nav_open)/(1-cap*FEE))
        if excess>1e-12 and value>0:
            sellable=sum(l['quantity']*l['mark'] for l in lots if opening_quote(day,l['symbol']) is not None)
            fraction=min(1.,excess/sellable) if sellable else 0.
            for lot in lots:
                price=opening_quote(day,lot['symbol'])
                if price is not None:turnover+=execute_sell(lot,lot['quantity']*fraction,price,day,'A_cap_T1_open_cut')
        lots=[l for l in lots if l['quantity']>1e-12]
        value=sum(l['quantity']*l['mark'] for l in lots);nav_open=cash+value
        budget=max(0.,min(cash/(1+FEE),(cap*nav_open-value)/(1+cap*FEE)))
        selected=choices.get(day if decision=='auction' else signal_day)
        if selected is not None:
            if decision=='auction':
                # At 09:25 the opening quote and its upper-limit status are known.
                selected=selected.loc[selected.subject.map(lambda s:opening_status(day,s)=='filled')]
            selected=selected.head(5)
        # Expiry is known from the calendar; do not open an unfinishable last-window lot.
        can_finish=pos+1<len(calendar) and calendar[pos+1]<=END
        if selected is not None and len(selected) and can_finish:
            each=min(budget/len(selected),.1*(nav_open-FEE*budget))
            for r in selected.itertuples():
                status='no_budget' if each<=1e-14 else opening_status(day,r.subject)
                orders.append(dict(book=name,signal_day=signal_day,entry_day=day,exit_day=calendar[pos+1],
                    symbol=r.subject,p=float(getattr(r,probability)),status=status))
                if decision=='auction':orders[-1]['decision_at']=r.created_at
                if status!='filled':continue
                price=opening_quote(day,r.subject);qty=each/price
                cash-=each*(1+FEE);turnover+=each
                lots.append(dict(symbol=r.subject,quantity=qty,cost=each*(1+FEE),mark=price,
                    signal_day=signal_day,entry_day=day,exit_day=calendar[pos+1]))
                if decision=='auction':lots[-1]['decision_at']=r.created_at
                trades.append(dict(book=name,day=day,side='buy',symbol=r.subject,quantity=qty,price=price,
                    notional=each,fee=each*FEE,pnl=np.nan,reason='next_open_top5',signal_day=signal_day,
                    entry_day=day,planned_exit=calendar[pos+1]))
                if decision=='auction':trades[-1]['decision_at']=r.created_at
        eligible_cash=cash
        if cash_model is not None:cash_model.closing(day,eligible_cash)
        value_open=sum(l['quantity']*l['mark'] for l in lots);post_nav=cash+value_open
        overhang=max(0.,value_open/post_nav-cap)
        for lot in lots:
            price=quotes.quote(day,lot['symbol'],'close')
            if price is not None:lot['mark']=price
            else:stale+=1
            if lot['exit_day']<=day and price is not None:
                turnover+=execute_sell(lot,lot['quantity'],price,day,'second_close' if lot['exit_day']==day else 'delayed_missing_quote')
        lots=[l for l in lots if l['quantity']>1e-12]
        value=sum(l['quantity']*l['mark'] for l in lots);nav=cash+value
        daily.append(dict(book=name,day=day,nav=nav,daily_return=nav/previous-1,cap=cap,
            cash=cash,exposure=value/nav,turnover=turnover/(2*previous),stale_marks=stale,
            cap_overhang=overhang,open_lots=len(lots)))
        if cash_model is not None:daily[-1].update(cash_interest=cash_interest,cash_interest_basis=eligible_cash)
        previous=nav
    return pd.DataFrame(daily),pd.DataFrame(trades),pd.DataFrame(orders)


def statistics(daily):
    output=[]
    for book,g in daily.groupby('book'):
        for period,h in [('full',g),*[(str(y),f) for y,f in g.groupby(g.day.str[:4])]]:
            returns=h.daily_return.to_numpy(float);n=len(h)
            start=float(h.iloc[0].nav/(1+h.iloc[0].daily_return));end=float(h.iloc[-1].nav)
            curve=np.r_[start,h.nav.to_numpy(float)]
            dd=float((1-curve/np.maximum.accumulate(curve)).max())
            std=float(np.std(returns,ddof=1)) if n>1 else 0.
            output.append(dict(book=book,period=period,days=n,total_return=end/start-1,
                annualized=(end/start)**(252/n)-1,max_drawdown=dd,
                sharpe=float(np.mean(returns)/std*np.sqrt(252)) if std>1e-12 else None,
                turnover_annual=float(h.turnover.sum()*252/n),final_nav=end))
    return pd.DataFrame(output)


def render_results(stats,daily,ledger,orders,extended=False):
    percent=lambda x:f'{x:.2%}'
    lines=['# P2历史纸面账 · 2021-01至2026-10','',
        '目前固定版本未把概率技能转化为扣费后的正收益。' if (stats.loc[stats.period.eq('full')&~stats.book.isin(['A_cash','A_full']),'total_return']<=0).all()
        else '部分固定版本取得扣费后正收益；逐项与现金、满仓对照，不能由此宣称前向已可接钱。','',
        '|账本|区间|交易日|区间收益|年化收益|最大回撤|Sharpe|年化换手|',
        '|---|---|---:|---:|---:|---:|---:|---:|']
    aggregation=json.loads((OUT/'aggregation.json').read_text('utf8'))
    corr=next(r for r in aggregation['correlations'] if r['scope']=='full')
    delta=next(r for r in aggregation['differences'] if r['scope']=='full' and r['right']=='ml_lgbm')
    best=next(r for r in aggregation['differences'] if r['scope']=='full' and r['right']=='best_single')
    lines[3:3]=[f"晋级同题N={corr['n']:,}，ml-lgbm/rule-promote的Pearson相关={corr['pearson']:.4f}。"
        f"正技能logit聚合相对lgbm的技能差={delta['delta']:+.5f}，95%区间[{delta['ci95'][0]:+.5f},{delta['ci95'][1]:+.5f}]；"
        f"相对因果最好单个差={best['delta']:+.5f}，区间[{best['ci95'][0]:+.5f},{best['ci95'][1]:+.5f}]。"
        '因此本账晋级排名用每日依此前40日成绩选择的最好单个；全期结果没有回填每日模型身份或模板。','']
    for r in stats.itertuples():
        lines.append(f'|{r.book}|{r.period}|{r.days}|{percent(r.total_return)}|{percent(r.annualized)}|{percent(r.max_drawdown)}|'
                     f'{r.sharpe:.3f}'+'|' +f'{r.turnover_annual:.2f}|' if pd.notna(r.sharpe) else
                     f'|{r.book}|{r.period}|{r.days}|{percent(r.total_return)}|{percent(r.annualized)}|{percent(r.max_drawdown)}|—|{r.turnover_annual:.2f}|')
    lines += ['',
        'A_baseline：原八状态baseline概率等权；A_positive：只用当日出题前40交易日技能分为正的模板，模板内按正技能logit聚合，再等权；无正技能模板退回八状态baseline。A_all_state：八模板聚合概率等权。A_full/A_cash为满仓ETF和现金。'
        '三版均先将limit_down_over_30映射为1−p（跌停多为坏状态），只纠正这一项方向；不改题库概率/skill，其余模板不另猜方向。此前未翻转的表已由本次实现纠正覆盖，不是两次独立验收。'
        '权重、模板资格与最好单个均逐日只用严格早于created_at的已结算标签。',
        'B_promote按因果最好单个的晋级p排名，非全期挑定某一模型。原聚合全期未胜过lgbm/因果最好单个；见aggregation.json及成对差值CSV。首板和连板同池取前5，等权且每笔≤10%；上限包含旧批次与新批次。涨停开盘void，留现金，不补第6名。',
        '聚合仅给当时近40个交易日技能分>0的预测者权重，logit输入沿P0边界截在[0.02,0.98]；没有正技能预测者用同题baseline。',
        '执行顺序：昨日收盘已知p、净值、已平仓亏损→次日开盘订单。B次日开盘入场、第2交易日收盘退出；A降仓时，次日开盘先减已T+1可卖的旧仓，其余到期收盘卖。一日题不进成交账。',
        '仓位档：p<0.45为0；[0.45,0.55)为30%；[0.55,0.65]为60%；>0.65为100%。前收盘回撤>8%减半，>15%上限为10%试错仓；连续4笔已实现亏损降一档，直至下一次非亏损平仓重置。试错10%固定，未按结果挑数。',
        'ETF用510300不复权名义开/收盘价；登记日收盘持仓定权益，除息日记应收并计入净值，发放日收盘转现金、下一开盘才可再投入。前复权序列未用于交易或重复加红利。股票沿冻结同尺度复权行情记连续份额收益账，未模拟100股整数手、盘口排队或冲击。',
        'ETF减仓的pnl含已确认红利权益（相应降低该仓成本基数），仅用于已平仓连亏计数；净值始终按现金+应收+持仓市值计算，发放只在应收与现金间划转，不再计一次利润。',
        '成本为买卖实际成交额各0.1%；无杠杆。全期结束前不新开无法T+1退出的仓位；ETF最后一日不新买，收盘清已有可卖份额。年化按252交易日，Sharpe无风险率0，最大回撤按收盘净值；换手为每日(买额+卖额)/(2×前净值)，再年化。',
        f"缺价/停牌按最后可得价估值，不能假造减仓成交；累计{int(daily.stale_marks.sum())}个持仓日需旧价标记，"
        f"{int(ledger.reason.eq('delayed_missing_quote').sum())}笔到期退出顺延，{int((daily.cap_overhang>1e-9).sum())}个账本日因不可卖旧仓被动超过开盘上限。"
        '这些缺口保留在逐日账和实际成交日，未用未来缺价筛掉入场标的。',
        '风险第四版A_risk取1−聚合P(hs300_entry_adverse_gt3_5d)，再走同一仓位档、DD和连亏规则。B_net2按net_return_positive_2d聚合p取前5，在四版A上限下并排。三版原A与原晋级账逐日结果保留，未用1日价路概率交易。' if extended else
        '风险第四版A和可成交2日p版B等待#16-B输入，当前三版与晋级账已成；不改变现有参数。',
        '完整年度/全期表：paper-summary.csv；逐日净值：equity.csv.gz；成交：trades.csv.gz；前5及未成交原因：orders.csv.gz；当日正技能模板：state-selection.csv.gz。',
        '独立入口：p2_aggregate.py → p2_replay.py；追加#16时，p2_aggregate.py --extension-db risk_return/history.sqlite → p2_replay.py --extension-probabilities p2_replay/extension-probabilities.csv.gz。数据库均以mode=ro读取；扩展追加新账，保留原8个账本（含两个对照）的逐日结果。']
    (OUT/'结果.md').write_text('\n\n'.join(lines[:3])+'\n\n'+'\n'.join(lines[3:])+'\n','utf8')
    full=stats.loc[stats.period.eq('full')].copy()
    full.to_json(OUT/'paper-summary.json',orient='records',force_ascii=False,indent=2)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--extension-probabilities',type=Path)
    args=parser.parse_args()
    from tournament import _calendar
    from market import HANDOFF
    calendar=_calendar()
    probabilities=pd.read_csv(OUT/'probabilities.csv.gz',float_precision='round_trip')
    signal,audit=state_signals(probabilities)
    prices=pd.read_csv(OUT/'inputs/ETF510300-unadjusted.csv').set_index('date')
    dividends=pd.read_csv(OUT/'inputs/ETF510300-dividends.csv')
    required=[d for d in calendar if START<=d<=END]
    if set(required)-set(prices.index):raise ValueError('ETF input has missing actual exchange sessions')
    extension=args.extension_probabilities
    names=['baseline','positive','all_state','full','cash']
    books=[];trades=[];orders=[];a_books={}
    if extension:
        existing=pd.read_csv(OUT/'equity.csv.gz')
        old_trades=pd.read_csv(OUT/'trades.csv.gz');old_orders=pd.read_csv(OUT/'orders.csv.gz')
        base_names=['A_'+n for n in names]+['B_promote_'+n for n in ('baseline','positive','all_state')]
        books.append(existing.loc[existing.book.isin(base_names)])
        trades.append(old_trades.loc[old_trades.book.isin(base_names)])
        orders.append(old_orders.loc[old_orders.book.isin(base_names)])
        for name in ('baseline','positive','all_state'):
            a_books[name]=existing.loc[existing.book.eq('A_'+name)]
        extra=pd.read_csv(extension)
        risk=extra.loc[extra.template.eq('hs300_entry_adverse_gt3_5d')]
        for r in risk.itertuples():signal.setdefault(r.day,{})['risk']=1-getattr(r,'aggregate')
        daily,ledger=etf_book(prices,signal,dividends,'risk',calendar)
        books.append(daily);trades.append(ledger);a_books['risk']=daily
    else:
        for name in names:
            daily,ledger=etf_book(prices,signal,dividends,name,calendar,benchmark=name in ('full','cash'))
            books.append(daily);trades.append(ledger);a_books[name]=daily
    quotes=StockQuotes(HANDOFF/'daily_ohlc.npz')
    for name in (('risk',) if extension else ('baseline','positive','all_state')):
        caps=a_books[name].set_index('day').cap.to_dict()
        daily,ledger,order=stock_book(probabilities,quotes,caps,'B_promote_'+name,calendar)
        books.append(daily);trades.append(ledger);orders.append(order)
    if extension:
        for name in ('baseline','positive','all_state','risk'):
            caps=a_books[name].set_index('day').cap.to_dict()
            daily,ledger,order=stock_book(extra,quotes,caps,'B_net2_'+name,calendar,
                template='net_return_positive_2d',probability='aggregate')
            books.append(daily);trades.append(ledger);orders.append(order)
    daily=pd.concat(books,ignore_index=True);ledger=pd.concat(trades,ignore_index=True)
    daily.to_csv(OUT/'equity.csv.gz',index=False);ledger.to_csv(OUT/'trades.csv.gz',index=False)
    pd.concat(orders,ignore_index=True).to_csv(OUT/'orders.csv.gz',index=False)
    audit.to_csv(OUT/'state-selection.csv.gz',index=False)
    stats=statistics(daily);stats.to_csv(OUT/'paper-summary.csv',index=False)
    render_results(stats,daily,ledger,pd.concat(orders,ignore_index=True),extended=bool(extension))
    print(stats.loc[stats.period.eq('full')].to_json(orient='records',force_ascii=False),flush=True)
    print(json.dumps(dict(trades=len(ledger),stale_marks=int(daily.stale_marks.sum()),
        cap_overhang_days=int((daily.cap_overhang>1e-9).sum())),ensure_ascii=False),flush=True)


if __name__=='__main__':main()
