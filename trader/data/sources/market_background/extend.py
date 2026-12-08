"""Append the independently acquired 159915 share history without rewriting v2."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import pandas as pd
from .history import OUT,ROOT,CAL,BASE
from .enrich import RUN

TZ=timezone(timedelta(hours=8))


def build():
    source=RUN/'tushare'/'history-share-159915.SZ.parquet'
    source_meta=source.with_suffix('.meta.json')
    meta=json.loads(source_meta.read_text(encoding='utf8'));new=pd.read_parquet(source)
    if meta['status']!='ok' or new.duplicated(['ts_code','trade_date']).any():raise ValueError('share source incomplete or ambiguous')
    old=pd.read_parquet(OUT/'etf_flows.parquet');shares=pd.read_parquet(ROOT/'fund_share.parquet')
    new=new[new.ts_code=='159915.SZ'].copy();new['fd_share']=new.total_share;new['trade_date']=new.trade_date.astype(str)
    days=[x.replace('-','') for x in CAL.read_text(encoding='utf-8-sig').splitlines()];prior={days[i]:days[i-1] for i in range(1,len(days))}
    new['previous_trade_date']=new.trade_date.map(prior)
    both=pd.concat([shares.loc[shares.ts_code=='159915.SZ',['ts_code','trade_date','fd_share']],new[['ts_code','trade_date','fd_share']]],ignore_index=True)
    if both.duplicated(['ts_code','trade_date']).any():raise ValueError('share archive overlaps new source')
    prev=both.rename(columns={'trade_date':'previous_trade_date','fd_share':'previous_fd_share'})
    new=new.merge(prev,on=['ts_code','previous_trade_date'],how='left',validate='many_to_one')
    prices=pd.read_parquet(BASE/'tournament/midline19/etf_daily.parquet');prices=prices[prices.symbol=='SZ159915'].copy()
    prices['trade_date']=prices.day.str.replace('-','',regex=False)
    prices=prices[['trade_date','close','observed_at']].rename(columns={'observed_at':'price_observed_at'})
    new=new.merge(prices,on='trade_date',how='left',validate='many_to_one')
    good=new.fd_share.notna()&new.previous_fd_share.notna()&new.close.notna()&new.close.gt(0)
    new['share_change_units']=(new.fd_share-new.previous_fd_share)*10000
    new['estimated_net_subscriptions_cny']=((new.fd_share-new.previous_fd_share)*10000*new.close).where(good)
    new['status']='available';new.loc[new.previous_fd_share.isna(),'status']='missing_previous_session_shares';new.loc[new.close.isna()|new.close.le(0),'status']='missing_valid_close'
    new['share_observed_at']=meta['observed_at'];new['share_source']=str(source_meta)
    data=pd.concat([old,new],ignore_index=True).sort_values(['trade_date','ts_code'])
    out=OUT/'etf_flows-v3.parquet';data.to_parquet(out,index=False)
    m=json.loads((OUT/'manifest-v2.json').read_text(encoding='utf8'));now=datetime.now(TZ)
    m.update(generated_at=now.isoformat(),available_at=(now+timedelta(seconds=10)).isoformat(),
             previous_manifest=str(OUT/'manifest-v2.json'),etf_flow_path=str(out),
             etf_flow_rows=len(data),available_estimate_rows=int(data.estimated_net_subscriptions_cny.notna().sum()),
             status_counts=data.status.value_counts().to_dict(),first_day=str(data.trade_date.min()),last_day=str(data.trade_date.max()),
             appended_source=str(source_meta),appended_rows=len(new),appended_last_date=str(new.trade_date.max()),
             coverage_warning='7只指定ETF历史，6只沪市ETF至7/15；159915延伸至11/5；空值不跨日填充；冲突单独保留。')
    path=OUT/'manifest-v3.json';path.write_text(json.dumps(m,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(m['available_at']):raise RuntimeError('availability bound exceeded')
    return {'path':str(path),'available_at':m['available_at'],'appended_rows':len(new),'available_new':int(good.sum()),'rows':len(data)}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
