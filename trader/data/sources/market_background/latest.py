"""Build and read a compact, availability-timed close-background snapshot."""
from __future__ import annotations
import argparse
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import pandas as pd

TZ=timezone(timedelta(hours=8))
BASE=Path('E:/XUNTIAN/workspace')
ETF=BASE/'tournament/midline19/etf_daily.parquet'
BARS=BASE/'tournament/midline19/bars.parquet'
ENV=BASE/'tournament/env_features.parquet'
TICKERS=('SH510300','SH510050','SH510500','SH588000','SH588200','SH588170','SZ159915')


def build(run):
    run=Path(run);manifest=json.loads((run/'manifest.json').read_text(encoding='utf8'))
    sources={e['kind']:e for e in manifest['entries']}
    overseas_raw=json.loads((run/'overseas.json').read_text(encoding='utf8'))
    tables=overseas_raw['data']['data']['searchDataResultDTO']['dataTableDTOList']
    overseas=[]
    for t in tables:
        day=t['entityName'][:10]; raw=t['rawTable']
        for name,change,close in zip(raw['headName'],raw['326865'],raw['325898']):
            overseas.append(dict(instrument=name,market_date=day,close_points=float(close),change_pct=float(change),
                                 market_state='closed',published_at=None,
                                 observed_at=sources['overseas']['observed_at'],source=str(run/'overseas.json')))
    bars=pd.read_parquet(BARS); parts=[]
    for code,name in (('SZ399986','中证银行'),('SH000993','中证全指信息技术')):
        row=bars[(bars.day=='2026-11-06')&(bars.symbol==code)].iloc[0]
        parts.append(dict(symbol=code,name=name,market_date=row.day,close_points=float(row.close),
                          change_pct=(float(row.close)/float(row.prev_close)-1)*100,
                          published_at=None,observed_at=row.observed_at,source=str(BARS)))
    etfs=pd.read_parquet(ETF); funds=[]
    for code in TICKERS:
        rows=etfs[(etfs.day=='2026-11-06')&(etfs.symbol==code)]
        item=dict(symbol=code,market_date='2026-11-06',close_cny=None,price_observed_at=None,
                  shares=None,shares_unit='份',shares_change=None,estimated_net_subscriptions_cny=None,
                  share_publication_at=None,share_observed_at=None,share_status='provider_throttled',price_source=str(ETF))
        if not rows.empty:
            item.update(close_cny=float(rows.iloc[0].close),price_observed_at=rows.iloc[0].observed_at)
        else:item['price_status']='not_in_existing_etf_archive'
        funds.append(item)
    env=pd.read_parquet(ENV);e=env[env.date=='2026-11-06'].iloc[0]
    now=datetime.now(TZ);available=now+timedelta(seconds=10)
    result=dict(schema='market-background-v1',market_day='2026-11-06',created_at=now.isoformat(),
        available_at=available.isoformat(),overseas=overseas,bank_vs_technology=parts,etf_flows=funds,
        etf_estimate_formula='(当日份额-前一交易日份额)×当日收盘价，人民币；数据缺失时为空',
        etf_attribution='ETF净申赎估算仅为资金代理，不能识别国家队或任何具体买方',
        margin={'market_date':'2026-11-06','balance_yuan':None,'published_at':None,'observed_at':None,
                'status':'provider_throttled','source':str(run/'margin.json')},
        turnover={'market_date':'2026-11-06','active_sh_sz_equities_amount_yuan':float(e.turnover_yuan),
                  'definition':'现有沪深活跃股票样本成交额合计，未证明等于交易所全市场口径',
                  'source':str(ENV),'published_at':None,'observed_at':e.source_observed_at},
        kpl_strength={'timing':'后置，不是实时','intraday_use':False},
        provenance={'query_manifest':str(run/'manifest.json'),'provider':'东方财富妙想与项目本地归档'},
        historical_clock='所有值的实际取得时点保留；不得用于早于取得时的真实决定')
    target=run/'latest.json'; target.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    if datetime.now(TZ)>=available:raise RuntimeError('publication exceeded conservative availability bound')
    return {'path':str(target),'available_at':available.isoformat(),'bytes':target.stat().st_size}


def read(path,as_of):
    cutoff=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:raise ValueError('as_of requires timezone')
    packet=json.loads(Path(path).read_text(encoding='utf8'))
    return packet if datetime.fromisoformat(packet['available_at'])<=cutoff else None


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--run',required=True);a=p.parse_args()
    print(json.dumps(build(a.run),ensure_ascii=False))
