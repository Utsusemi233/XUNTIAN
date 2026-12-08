"""Add observed ETF share changes and exchange-only margin to an existing packet."""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import json
import pandas as pd

TZ=timezone(timedelta(hours=8))
RUN=Path('E:/XUNTIAN/workspace/trader/data/daily_snapshots/2026-11-07/market_background/20261107T013228329153+0800')
ETF=Path('E:/XUNTIAN/workspace/tournament/midline19/etf_daily.parquet')
CAL=Path('E:/XUNTIAN/workspace/private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day_future.txt')


def build(run=RUN):
    run=Path(run);packet=json.loads((run/'latest.json').read_text(encoding='utf8'))
    shares=run/'tushare';frames={};meta={}
    for day in ('20261104','20261105'):
        key='shares-'+day+'-SSE'
        frames[day]=pd.read_parquet(shares/(key+'.parquet'))
        meta[day]=json.loads((shares/(key+'.meta.json')).read_text(encoding='utf8'))
    days=CAL.read_text(encoding='utf-8-sig').splitlines();idx=days.index('2026-11-05')
    if days[idx-1]!='2026-11-04':raise ValueError('prior trading day mismatch')
    prices=pd.read_parquet(ETF)
    for item in packet['etf_flows']:
        symbol=item['symbol'];ts_code=symbol[2:]+'.'+symbol[:2]
        if symbol.startswith('SZ'):
            source=shares/('history-share-'+ts_code+'.parquet')
            source_meta=shares/('history-share-'+ts_code+'.meta.json')
            if not source.exists():
                item['latest_share_estimate']={'market_date':None,'value_cny':None,'status':'SZSE_provider_pacing','source':str(shares/'shares-20261105-SZSE.meta.json')}
                continue
            values=pd.read_parquet(source); a=values[values.trade_date.astype(str)=='20261104']; b=values[values.trade_date.astype(str)=='20261105']
            pr=prices[(prices.day=='2026-11-05')&(prices.symbol==symbol)]
            if len(a)!=1 or len(b)!=1 or len(pr)!=1:
                item['latest_share_estimate']={'market_date':'2026-11-05','value_cny':None,'status':'missing_or_ambiguous_source'}
                continue
            sm=json.loads(source_meta.read_text(encoding='utf8'))
            s0=Decimal(str(a.iloc[0].total_share));s1=Decimal(str(b.iloc[0].total_share));price=Decimal(str(pr.iloc[0].close))
            units=(s1-s0)*Decimal(10000)
            item['latest_share_estimate']=dict(market_date='2026-11-05',previous_session='2026-11-04',
                prior_shares=str(s0*Decimal(10000)),shares=str(s1*Decimal(10000)),change_shares=str(units),
                price_cny=str(price),value_cny=str(units*price),status='available',
                observed_at=max(sm['observed_at'],pr.iloc[0].observed_at),publication_at=None,
                share_sources=[str(source_meta)],price_source=str(ETF))
            continue
        a=frames['20261104'];b=frames['20261105'];a=a[a.ts_code==ts_code];b=b[b.ts_code==ts_code]
        if len(a)!=1 or len(b)!=1:
            item['latest_share_estimate']={'market_date':'2026-11-05','value_cny':None,'status':'missing_or_ambiguous_shares'};continue
        pr=prices[(prices.day=='2026-11-05')&(prices.symbol==symbol)]
        if len(pr)==1:
            price=Decimal(str(pr.iloc[0].close));price_at=pr.iloc[0].observed_at;price_source=str(ETF)
        elif symbol in ('SH510050','SH510500'):
            pp=run/'etf_prices'/'sources'/(symbol+'-since-listing-2026-11-05-session.json')
            v=json.loads(pp.read_text(encoding='utf8'));price=Decimal(str(v['rows'][0]['close']));price_at=v['observed_at'];price_source=str(pp)
        else:
            item['latest_share_estimate']={'market_date':'2026-11-05','value_cny':None,'status':'missing_close'};continue
        s0=Decimal(str(a.iloc[0].total_share));s1=Decimal(str(b.iloc[0].total_share))
        units=(s1-s0)*Decimal(10000);value=units*price
        item['latest_share_estimate']=dict(market_date='2026-11-05',previous_session='2026-11-04',
            prior_shares=str(s0*Decimal(10000)),shares=str(s1*Decimal(10000)),change_shares=str(units),
            price_cny=str(price),value_cny=str(value),status='available',
            observed_at=max(meta['20261104']['observed_at'],meta['20261105']['observed_at'],price_at),
            publication_at=None,share_sources=[str(shares/'shares-20261104-SSE.meta.json'),str(shares/'shares-20261105-SSE.meta.json')],price_source=price_source)
    mp=run/'margin_exchange'/'SSE.meta.json';mm=json.loads(mp.read_text(encoding='utf8'))
    if mm['status']=='ok':
        rows=json.loads((mp.parent/'SSE.json').read_text(encoding='utf8'));r=rows[0]
        if len(rows)!=1 or r['信用交易日期']!='20261105':raise ValueError('margin source day mismatch')
        packet['margin']['previous_sse_only']=dict(market_date='2026-11-05',financing_balance_yuan=r['融资余额'],
            securities_lending_balance_yuan=r['融券余量金额'],combined_balance_yuan=r['融资融券余额'],
            observed_at=mm['observed_at'],published_at=None,source=str(mp))
        packet['margin']['previous_szse_status']='exchange_connection_error'
    now=datetime.now(TZ);packet['created_at']=now.isoformat();packet['available_at']=(now+timedelta(seconds=10)).isoformat()
    packet['etf_estimate_formula']='(当日总份额-前一交易日总份额)×同日收盘价；源总份额万份先乘10000；当日11/6份额未取得'
    out=run/'latest-v3.json';out.write_text(json.dumps(packet,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(packet['available_at']):raise RuntimeError('availability bound exceeded')
    return {'path':str(out),'available_at':packet['available_at'],'bytes':out.stat().st_size,
            'etf_estimates':sum(e.get('latest_share_estimate',{}).get('status')=='available' for e in packet['etf_flows'])}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
