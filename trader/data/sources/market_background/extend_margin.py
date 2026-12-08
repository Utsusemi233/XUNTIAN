"""Append observed SSE margin rows to the conflict-filtered local archive."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import pandas as pd
from .history import OUT,ROOT,CAL
from .enrich import RUN
TZ=timezone(timedelta(hours=8))


def build():
    folder=RUN/'margin_exchange';m=json.loads((folder/'SSE-history.meta.json').read_text(encoding='utf8'));single=json.loads((folder/'SSE.meta.json').read_text(encoding='utf8'))
    if m['status']!='ok' or single['status']!='ok':raise ValueError('SSE source unavailable')
    frame=pd.read_parquet(folder/'SSE-history.parquet');tail=pd.read_json(folder/'SSE.json',dtype={'信用交易日期':str})
    tail['信用交易日期']=tail['信用交易日期'].astype(str);frame['信用交易日期']=frame['信用交易日期'].astype(str)
    frames=pd.concat([frame,tail],ignore_index=True)
    if frames['信用交易日期'].duplicated().any():raise ValueError('duplicate SSE date')
    dates=set(frames['信用交易日期']);cal=[x.replace('-','') for x in CAL.read_text(encoding='utf-8-sig').splitlines()]
    expected={x for x in cal if '20260715'<=x<='20261105'}
    if dates!=expected:raise ValueError('SSE source missing requested trading day')
    new=frames.rename(columns={'信用交易日期':'trade_date','融资余额':'rzye','融券余量金额':'rqye',
                               '融资融券余额':'rzrqye','融资买入额':'rzmre','融券余量':'rqyl','融券卖出量':'rqmcl'})
    new['exchange_id']='SSE';new['observed_at']=m['observed_at'];new.loc[new.trade_date=='20261105','observed_at']=single['observed_at']
    new['source']='SSE_margin_exchange';new['published_at']=None
    if ((new.rzye+new.rqye-new.rzrqye).abs()>1).any():raise ValueError('SSE balance identity mismatch')
    old=pd.read_parquet(ROOT/'margin.parquet');old['observed_at']=json.loads((ROOT/'manifest.json').read_text(encoding='utf8'))['observed_at'];old['source']='tushare_reseller_archive';old['published_at']=None
    combined=pd.concat([old,new],ignore_index=True).sort_values(['trade_date','exchange_id'])
    if combined.duplicated(['trade_date','exchange_id']).any():raise ValueError('overlapping SSE source')
    path=OUT/'margin-v4.parquet';combined.to_parquet(path,index=False)
    manifest=json.loads((OUT/'manifest-v3.json').read_text(encoding='utf8'));now=datetime.now(TZ)
    manifest.update(generated_at=now.isoformat(),available_at=(now+timedelta(seconds=10)).isoformat(),
                    previous_manifest=str(OUT/'manifest-v3.json'),margin_path=str(path),
                    sse_margin_additional_rows=len(new),sse_margin_first='20260715',sse_margin_last='20261105',
                    sse_history_meta=str(folder/'SSE-history.meta.json'),sse_last_day_meta=str(folder/'SSE.meta.json'),
                    margin_scope='SSE延伸至11/5，SZSE仍至7/14；不拼成同日沪深总额。')
    out=OUT/'manifest-v4.json';out.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(manifest['available_at']):raise RuntimeError('availability bound exceeded')
    return {'manifest':str(out),'available_at':manifest['available_at'],'sse_appended_rows':len(new),'expected_days':len(expected)}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
