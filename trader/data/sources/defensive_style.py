"""Semiannual high-yield, low-PE cohort. Its return is an environment input."""
from datetime import datetime
from pathlib import Path
import sys

import pandas as pd

from .market_background.daily import _calendar, TZ
from .tushare_channel.adapter import Channel, dump

TRADER = Path(__file__).resolve().parents[2]


def calculate(snapshot, prices0, prices1, benchmark):
    equity = snapshot[snapshot.index.str.endswith(('.SH','.SZ','.BJ'))]
    equity = equity[(equity.dv_ttm > 0) & (equity.pe_ttm > 0)]
    members = equity[(equity.dv_ttm >= equity.dv_ttm.quantile(.75)) &
                     (equity.pe_ttm <= equity.pe_ttm.quantile(.25))].index
    change = (prices1.reindex(members)/prices0.reindex(members)-1).dropna()
    if not len(change):
        raise ValueError('候选组无可核收益')
    return dict(cohort_size=len(members), priced=len(change), relative_20d=float(change.mean()-benchmark),
                outperforming_fraction=float((change>benchmark).mean()), benchmark_20d=benchmark)


def collect(day):
    calendar = _calendar()
    start = calendar[calendar.index(day)-20]
    boundary = max(f'{year}-{month}-01' for year in (int(day[:4])-1,int(day[:4]))
                   for month in ('05','11') if f'{year}-{month}-01' <= day)
    rebalance = max(d for d in calendar if d < boundary)
    channel = Channel()
    root = TRADER/'data/history/defensive_style'
    def daily(api,date,fields):
        frame,meta=channel.paged(api,date,folder=root/api/date,trade_date=date.replace('-',''),
                                 fields='trade_date,'+fields,reuse_empty=False)
        if meta['status']!='ok' or frame.ts_code.duplicated().any():
            raise ValueError(api+' 缺少完整日截面 '+date)
        return frame.set_index('ts_code')
    def prices(date):
        close=daily('daily',date,'ts_code,close').close
        factor=daily('adj_factor',date,'ts_code,adj_factor').adj_factor
        return (close.where(close>0)*factor.where(factor>0)).dropna()
    index,meta=channel.fetch('index_daily',day,folder=root/'index',ts_code='000300.SH',
                            start_date=start.replace('-',''),end_date=day.replace('-',''),fields='trade_date,close',reuse_empty=False)
    if meta['status']!='ok':raise ValueError('缺沪深300收盘价')
    closes=index.set_index('trade_date').close
    benchmark=float(closes[day.replace('-','')]/closes[start.replace('-','')]-1)
    row=calculate(daily('daily_basic',rebalance,'ts_code,dv_ttm,pe_ttm'),prices(start),prices(day),benchmark)
    row.update(day=day,observed_at=datetime.now(TZ).isoformat(),cohort_as_of=rebalance,start=start,
               basis='沪深北正PE正股息率股票，股息率最高25%且PE最低25%；当前名单等权20日复权收益减沪深300，扩散度为跑赢指数比例')
    dump(TRADER/'journal'/(day+'-defensive-style.json'),row)


if __name__=='__main__':
    collect(sys.argv[1])
