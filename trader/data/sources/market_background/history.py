"""Join already acquired ETF share history to a verified local price archive."""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from hashlib import sha256
import io,json,tarfile
from pathlib import Path
import pandas as pd

TZ=timezone(timedelta(hours=8));BASE=Path('E:/XUNTIAN/workspace')
ROOT=BASE/'trader/data/sources/tushare_channel/packages/background-discovery-20261107'
ARCH=Path('D:/ADownload/baidu/tushare_15000_history_by_api_packages_20260627/fund_daily/fund_daily.tar.gz')
OUT=BASE/'trader/data/sources/market_background/history'
CAL=BASE/'private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day_future.txt'
CODES=('510300.SH','510050.SH','510500.SH','588000.SH','588200.SH','588170.SH','159915.SZ')


def build():
    OUT.mkdir(parents=True,exist_ok=True)
    digest=sha256()
    with ARCH.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):digest.update(block)
    expected=Path(str(ARCH)+'.sha256').read_text(encoding='utf8').split()[0]
    if digest.hexdigest()!=expected:raise ValueError('archive SHA mismatch')
    parts=[];shards=0
    with tarfile.open(ARCH,'r:gz') as t:
        for m in t:
            if not (m.isfile() and m.name.endswith('.parquet') and 'trade_date=' in m.name):continue
            day=m.name.rsplit('trade_date=',1)[-1][:8]
            if not ('20200101'<=day<='20260715'):continue
            frame=pd.read_parquet(io.BytesIO(t.extractfile(m).read()))
            frame=frame[frame.ts_code.isin(CODES)].copy()
            if len(frame):
                frame['_archive_member']=m.name;parts.append(frame);shards+=1
    raw=pd.concat(parts,ignore_index=True)
    business=[c for c in raw.columns if not c.startswith('_')]
    data=raw.drop_duplicates(subset=business).copy();dupes=len(raw)-len(data)
    mask=data.duplicated(['ts_code','trade_date'],keep=False);conflicts=data[mask].copy();data=data[~mask].copy()
    data['trade_date']=data.trade_date.astype(str);data.sort_values(['ts_code','trade_date'],inplace=True)
    prices=OUT/'etf_prices.parquet';data.to_parquet(prices,index=False);conflicts.to_parquet(OUT/'etf_price_conflicts.parquet',index=False)
    shares=pd.read_parquet(ROOT/'fund_share.parquet').copy();shares['trade_date']=shares.trade_date.astype(str)
    days=[d.replace('-','') for d in CAL.read_text(encoding='utf-8-sig').splitlines()]
    previous={days[i]:days[i-1] for i in range(1,len(days))}
    shares['previous_trade_date']=shares.trade_date.map(previous)
    old=shares[['ts_code','trade_date','fd_share']].rename(columns={'trade_date':'previous_trade_date','fd_share':'previous_fd_share'})
    flow=shares.merge(old,on=['ts_code','previous_trade_date'],how='left',validate='many_to_one')
    close=data[['ts_code','trade_date','close','_downloaded_at']].rename(columns={'_downloaded_at':'price_vendor_downloaded_at'})
    flow=flow.merge(close,on=['ts_code','trade_date'],how='left',validate='many_to_one')
    good=flow.fd_share.notna()&flow.previous_fd_share.notna()&flow.close.notna()&flow.close.gt(0)
    flow['share_change_units']=(flow.fd_share-flow.previous_fd_share)*10000
    flow['estimated_net_subscriptions_cny']=((flow.fd_share-flow.previous_fd_share)*10000*flow.close).where(good)
    flow['status']='available';flow.loc[flow.previous_fd_share.isna(),'status']='missing_previous_session_shares';flow.loc[flow.close.isna()|flow.close.le(0),'status']='missing_valid_close'
    flow.sort_values(['trade_date','ts_code'],inplace=True);flow_path=OUT/'etf_flows.parquet';flow.to_parquet(flow_path,index=False)
    bars=pd.read_parquet(BASE/'tournament/midline19/bars.parquet');banks=bars[bars.symbol.isin(['SZ399986','SH000993'])].copy()
    banks['return_pct']=(banks.close/banks.prev_close-1)*100
    banks[['day','symbol','close','prev_close','return_pct','observed_at']].to_parquet(OUT/'bank_tech.parquet',index=False)
    env=pd.read_parquet(BASE/'tournament/env_features.parquet')
    env[['date','turnover_yuan','valid_stock_count','data_source','source_observed_at']].to_parquet(OUT/'stock_turnover.parquet',index=False)
    now=datetime.now(TZ);available=now+timedelta(seconds=10)
    discovery=json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))
    report={'generated_at':now.isoformat(),'available_at':available.isoformat(),
      'fund_daily_archive':str(ARCH),'archive_sha256':expected,'archive_sha256_verified':True,
      'fund_daily_selected_shards':shards,'price_rows':len(data),'identical_duplicates':dupes,'conflict_rows':len(conflicts),
      'prices_path':str(prices),'price_conflicts_path':str(OUT/'etf_price_conflicts.parquet'),
      'share_source':str(ROOT/'fund_share.parquet'),'share_discovery_manifest':str(ROOT/'manifest.json'),
      'share_discovered_at':discovery['observed_at'],'etf_flow_path':str(flow_path),
      'etf_flow_rows':len(flow),'available_estimate_rows':int(good.sum()),'status_counts':flow.status.value_counts().to_dict(),
      'first_day':flow.trade_date.min(),'last_day':flow.trade_date.max(),
      'bank_tech_path':str(OUT/'bank_tech.parquet'),'stock_turnover_path':str(OUT/'stock_turnover.parquet'),
      'margin_path':str(ROOT/'margin.parquet'),'margin_conflict_path':str(ROOT/'margin-conflicts.parquet'),
      'calendar':str(CAL),'calendar_sha256':sha256(CAL.read_bytes()).hexdigest(),
      'formula':'(当日份额万份-上交易日份额万份)*10000*当日未复权收盘价；份额变化是净申赎代理，不能识别资金身份。',
      'availability':'原包是后取得的历史，_downloaded_at为供应商声称时钟，未逐项核实首次发布时间；不能作为过去时点真实可用证据。',
      'coverage_warning':'仅7只指定ETF；缺失上一交易日份额或价格时估算为空，不跨缺口填充；冲突行情独立保留。'}
    manifest=OUT/'manifest.json';manifest.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ)>=available:raise RuntimeError('history publication bound exceeded')
    return {k:report[k] for k in ('price_rows','identical_duplicates','conflict_rows','etf_flow_rows','available_estimate_rows','status_counts','first_day','last_day','available_at')}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False),flush=True)
