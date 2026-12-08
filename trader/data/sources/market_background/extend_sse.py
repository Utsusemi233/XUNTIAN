"""Append observed SSE ETF share changes to the retained historical dataset."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import pandas as pd
from .history import OUT,ROOT,CAL,BASE
from .enrich import RUN
TZ=timezone(timedelta(hours=8));CODES={'510300','510050','510500','588000','588200','588170'}


def build():
    folder=RUN/'sse_etf_shares'; progress=json.loads((folder/'batch-manifest.json').read_text(encoding='utf8'))
    days=['20260716']+[e['day'] for e in progress['entries'] if e['status']=='ok']
    rows=[]
    for day in days:
        meta=json.loads((folder/(day+'.meta.json')).read_text(encoding='utf8'))
        values=json.loads((folder/(day+'.json')).read_text(encoding='utf8'))
        if meta['status']!='ok' or {str(v['基金代码']) for v in values}!=CODES:raise ValueError('incomplete SSE source')
        for v in values:
            if v['统计日期'][:10]!=day[:4]+'-'+day[4:6]+'-'+day[6:]:raise ValueError('share date mismatch')
            rows.append({'ts_code':v['基金代码']+'.SH','trade_date':day,'fd_share':float(v['基金份额'])/10000,
                         'share_observed_at':meta['observed_at'],'share_source':str(folder/(day+'.meta.json'))})
    for day in ('20261104','20261105'):
        meta_path=RUN/'tushare'/('shares-'+day+'-SSE.meta.json');meta=json.loads(meta_path.read_text(encoding='utf8'))
        frame=pd.read_parquet(meta_path.with_name(meta_path.name.replace('.meta.json','.parquet')))
        for code in CODES:
            d=frame[frame.ts_code==code+'.SH']
            if len(d)!=1:raise ValueError('reseller share missing or ambiguous')
            rows.append({'ts_code':code+'.SH','trade_date':day,'fd_share':float(d.iloc[0].total_share),
                         'share_observed_at':meta['observed_at'],'share_source':str(meta_path)})
    new=pd.DataFrame(rows)
    if new.duplicated(['ts_code','trade_date']).any():raise ValueError('duplicate shares')
    old=pd.read_parquet(OUT/'etf_flows-v3.parquet');original=pd.read_parquet(ROOT/'fund_share.parquet')
    original=original[original.ts_code.isin([c+'.SH' for c in CODES])][['ts_code','trade_date','fd_share']].copy()
    original['share_observed_at']=json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))['observed_at']
    original['share_source']=str(ROOT/'manifest.json')
    both=pd.concat([original,new[['ts_code','trade_date','fd_share','share_observed_at','share_source']]],ignore_index=True)
    if both.duplicated(['ts_code','trade_date']).any():raise ValueError('archive/new overlap')
    days_cal=[d.replace('-','') for d in CAL.read_text(encoding='utf-8-sig').splitlines()];prior={days_cal[i]:days_cal[i-1] for i in range(1,len(days_cal))}
    new['previous_trade_date']=new.trade_date.map(prior)
    prev=both.rename(columns={'trade_date':'previous_trade_date','fd_share':'previous_fd_share',
                              'share_observed_at':'previous_share_observed_at','share_source':'previous_share_source'})
    new=new.merge(prev,on=['ts_code','previous_trade_date'],how='left',validate='many_to_one')
    prices=pd.read_parquet(BASE/'tournament/midline19/etf_daily.parquet');prices=prices[prices.symbol.isin(['SH510300','SH588000','SH588200','SH588170'])].copy()
    prices['ts_code']=prices.symbol.str[2:]+'.SH';prices['trade_date']=prices.day.str.replace('-','',regex=False)
    price=prices[['ts_code','trade_date','close','observed_at']].rename(columns={'observed_at':'price_observed_at'}).copy()
    price['price_source']=str(BASE/'tournament/midline19/etf_daily.parquet')
    more=[]
    for sym in ('SH510050','SH510500'):
        for src in (RUN/'etf_price_history'/'sources'/(sym+'-since-listing-2026-11-04-session.json'),RUN/'etf_prices'/'sources'/(sym+'-since-listing-2026-11-05-session.json')):
            x=json.loads(src.read_text(encoding='utf8'))
            for r in x['rows']:more.append({'ts_code':sym[2:]+'.SH','trade_date':r['day'].replace('-',''),'close':r['close'],'price_observed_at':x['observed_at'],'price_source':str(src)})
    price=pd.concat([price,pd.DataFrame(more)],ignore_index=True)
    if price.duplicated(['ts_code','trade_date']).any():raise ValueError('ambiguous prices')
    new=new.merge(price,on=['ts_code','trade_date'],how='left',validate='many_to_one')
    good=new.fd_share.notna()&new.previous_fd_share.notna()&new.close.notna()&new.close.gt(0)
    new['share_change_units']=(new.fd_share-new.previous_fd_share)*10000
    new['estimated_net_subscriptions_cny']=((new.fd_share-new.previous_fd_share)*10000*new.close).where(good)
    new['status']='available';new.loc[new.previous_fd_share.isna(),'status']='missing_previous_session_shares';new.loc[new.close.isna()|new.close.le(0),'status']='missing_valid_close'
    data=pd.concat([old,new],ignore_index=True).sort_values(['trade_date','ts_code'])
    if data.duplicated(['ts_code','trade_date']).any():raise ValueError('overlapping flow records')
    output=OUT/'etf_flows-v6.parquet';data.to_parquet(output,index=False)
    m=json.loads((OUT/'manifest-v5.json').read_text(encoding='utf8'));now=datetime.now(TZ)
    m.update(generated_at=now.isoformat(),available_at=(now+timedelta(seconds=10)).isoformat(),previous_manifest=str(OUT/'manifest-v5.json'),
             etf_flow_path=str(output),etf_flow_rows=len(data),available_estimate_rows=int(data.estimated_net_subscriptions_cny.notna().sum()),
             status_counts=data.status.value_counts().to_dict(),last_day=str(data.trade_date.max()),
             sse_share_batch=str(folder/'batch-manifest.json'),sse_share_batch_status=progress['status'],sse_appended_rows=len(new),
             coverage_warning='六只沪市ETF按已成功来源扩展；缺失前交易日份额或价格时留空。159915延伸至11/5。份额变化可受拆分等影响，仅为资金代理。')
    dest=OUT/'manifest-v6.json';dest.write_text(json.dumps(m,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(m['available_at']):raise RuntimeError('availability bound exceeded')
    return {'manifest':str(dest),'available_at':m['available_at'],'appended_rows':len(new),'available_new':int(good.sum()),'status_counts':new.status.value_counts().to_dict()}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
