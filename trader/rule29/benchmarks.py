"""New-period ETF buy-and-hold controls from the existing raw daily bars."""
from pathlib import Path
import json

import numpy as np
import pandas as pd

from kpl_exam import OUT,WORK,CAPITAL,END,costs,performance,save_json


def hold(symbols,name,out=OUT,*,start='2024-01-01',end=END):
    root=WORK/'tournament/midline19'
    bars=pd.read_parquet(root/'etf_daily.parquet')
    bars=bars.loc[bars.day.le(end)].set_index(['day','symbol']).sort_index()
    days=sorted(bars.index.get_level_values('day').unique())
    days=[d for d in days if start<=d<=end]
    div=pd.read_csv(root/'etf_dividends.csv').drop_duplicates(['symbol','record_date','ex_date','payment_date','cash_dividend_cny_per_share'])
    div=div.loc[div.symbol.isin(symbols)]
    split=[r for r in json.loads((root/'etf_splits.json').read_text('utf-8-sig')) if r['symbol'] in symbols]
    shares=dict.fromkeys(symbols,0);targets={};last={};record={};receivables=[]
    cash=CAPITAL;fees=0.;income=0.;equity=[];trades=[]
    for day in days:
        for r in split:
            if r['effective_date']==day:
                ratio=float(r['new_shares_per_old_share']);shares[r['symbol']]*=ratio
                if r['symbol'] in targets:targets[r['symbol']]*=ratio
        for i,r in div.iterrows():
            if r.ex_date==day and record.get(i,0)>0:
                amount=record[i]*float(r.cash_dividend_cny_per_share)
                receivables.append(dict(amount=amount,pay=r.payment_date));income+=amount
        for r in list(receivables):
            if r['pay']<=day:cash+=r['amount'];receivables.remove(r)
        for s in symbols:
            if (day,s) not in bars.index:continue
            r=bars.loc[(day,s)]
            if not np.isfinite(r['close']) or r['close']<=0:continue
            last[s]=float(r['close']);price=float(r['open'])
            if s not in targets:targets[s]=int((CAPITAL/len(symbols)-5.)/(price*1.0013)/100)*100
            remaining=max(0.,targets[s]-shares[s])
            if not remaining:continue
            previous=bars.loc[(slice(None,day),s),:].reset_index()
            previous=previous.loc[previous.day.lt(day)].tail(5)
            cap=float(previous.amount.mean()*.02) if len(previous)==5 else 0.
            q=int(min(remaining,cap/price,max(0.,cash-5.)/(price*1.0013))/100)*100
            sealed=float(r['low'])>=float(r['upper'])-.00051 and float(r['high'])<=float(r['upper'])+.00051
            if q<100 or sealed or not float(r['low'])<=price-.001+1e-7:continue
            parts=costs(day,'buy',price,q,True);fee=sum(parts.values())
            if q*price+fee>cash:continue
            cash-=q*price+fee;fees+=fee;shares[s]+=q
            trades.append(dict(day=day,symbol=s,quantity=q,price=price,fee=fee,side='buy',instrument_kind='ETF'))
        for i,r in div.iterrows():
            if r.record_date==day:record[i]=shares[r.symbol]
        nav=cash+sum(r['amount'] for r in receivables)+sum(shares[s]*last.get(s,0.) for s in symbols)
        equity.append(dict(day=day,equity=nav,cash=cash,receivables=sum(r['amount'] for r in receivables)))
    result=performance([r['equity'] for r in equity],CAPITAL,days[0],days[-1])
    result.update(book=name,instrument_kind='ETF',symbols=symbols,fees=fees,dividends_gross=income,fills=len(trades),
        no_t_plus_zero_sells=True,scope='existing raw daily bars, initial buy and hold, no calendar rotation',
        industry_universe_complete=False if len(symbols)>1 else None)
    pd.DataFrame(equity).to_csv(Path(out)/(name+'-equity.csv'),index=False,encoding='utf-8-sig')
    pd.DataFrame(trades).to_csv(Path(out)/(name+'-trades.csv'),index=False,encoding='utf-8-sig')
    return result


def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    rows=[hold(['SH510300'],'hold-510300',out),
          hold(['SH515050','SH588000','SH588170','SH588200'],'local4-sector-board-etf-ew',out)]
    old=pd.read_csv(WORK/'trader/backtest/equity.csv.gz')
    if 'book' in old and 'equity' in old:
        g=old.loc[old.book.eq('trader-rule-v1')].sort_values('day')
        before=g.loc[g.day.lt('2024-01-01')];test=g.loc[g.day.between('2024-01-01',END)]
        if len(before) and len(test):
            m=performance(test.equity,float(before.equity.iloc[-1]),test.day.iloc[0],test.day.iloc[-1])
            rows.append(dict(book='old-rule-reference-not-rerun',instrument_kind='stock_and_ETF_legacy',**m,
                source='trader/backtest/equity.csv.gz',scope='normalized existing historical curve; old fee model retained, not recomputed'))
    save_json(out/'benchmarks.json',rows)
    pd.DataFrame(rows).to_csv(out/'benchmarks.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(rows,ensure_ascii=False))
    return rows


if __name__=='__main__':run()
