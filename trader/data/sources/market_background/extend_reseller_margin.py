"""Append SZSE/BSE margin history and update the same compact layout."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
import pandas as pd
from .history import OUT,CAL
from .enrich import RUN
TZ=timezone(timedelta(hours=8))


def build():
    source=RUN/'tushare/history-margin-20260715-20261105.parquet'
    meta=RUN/'tushare/history-margin-20260715-20261105.meta.json'
    m=json.loads(meta.read_text(encoding='utf8'));frame=pd.read_parquet(source)
    if m['status']!='ok' or frame.duplicated(['trade_date','exchange_id']).any():raise ValueError('margin source incomplete')
    calendar=[x.replace('-','') for x in CAL.read_text(encoding='utf-8-sig').splitlines()]
    days={x for x in calendar if '20260715'<=x<='20261105'}
    for code in ('SSE','SZSE','BSE'):
        if set(frame.loc[frame.exchange_id==code,'trade_date'].astype(str))!=days:raise ValueError('missing margin date')
    if ((frame.rzye+frame.rqye-frame.rzrqye).abs()>1).any():raise ValueError('margin accounting mismatch')
    old_manifest=json.loads((OUT/'manifest-v6.json').read_text(encoding='utf8'))
    old=pd.read_parquet(old_manifest['margin_path']);sse=frame[frame.exchange_id=='SSE']
    check=sse.merge(old[old.exchange_id=='SSE'],on=['trade_date','exchange_id'],suffixes=('_new','_old'))
    if len(check)!=len(days) or any((check[c+'_new']!=check[c+'_old']).any() for c in ('rzye','rqye','rzrqye')):
        raise ValueError('SSE reseller and exchange mismatch')
    new=frame[frame.exchange_id.isin(['SZSE','BSE'])].copy();new['observed_at']=m['observed_at'];new['source']='tushare_reseller_live';new['published_at']=None
    joined=pd.concat([old,new],ignore_index=True).sort_values(['trade_date','exchange_id'])
    if joined.duplicated(['trade_date','exchange_id']).any():raise ValueError('duplicate margin date')
    out=OUT/'margin-v7.parquet';joined.to_parquet(out,index=False)
    now=datetime.now(TZ);h=dict(old_manifest,generated_at=now.isoformat(),available_at=(now+timedelta(seconds=10)).isoformat(),
        previous_manifest=str(OUT/'manifest-v6.json'),margin_path=str(out),
        margin_live_source=str(meta),margin_szse_bse_added=len(new),margin_sse_exact_match_days=len(check),
        margin_scope='SSE、SZSE、BSE按各源各自记录；三所均延伸至11/5，历史冲突仍分列。')
    hp=OUT/'manifest-v7.json';hp.write_text(json.dumps(h,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(h['available_at']):raise RuntimeError('history availability bound exceeded')
    selected=frame[frame.trade_date=='20261105'].set_index('exchange_id');s=selected.loc['SSE'];z=selected.loc['SZSE']
    d=json.loads((RUN/'latest-v4.json').read_text(encoding='utf8'))
    d['margin']['latest_both']={'market_date':'2026-11-05','sse_financing_yuan':int(s.rzye),
        'szse_financing_yuan':int(z.rzye),'both_financing_yuan':int(s.rzye+z.rzye),
        'sse_combined_yuan':int(s.rzrqye),'szse_combined_yuan':int(z.rzrqye),
        'both_combined_yuan':int(s.rzrqye+z.rzrqye),'published_at':None,'observed_at':m['observed_at'],
        'source':str(meta),'scope':'上交所与深交所；北交所未计入'}
    now=datetime.now(TZ);d['created_at']=now.isoformat();d['available_at']=(now+timedelta(seconds=10)).isoformat()
    dp=RUN/'latest-v5.json';dp.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(d['available_at']):raise RuntimeError('detail availability bound exceeded')
    c=json.loads((RUN/'compact-v4.json').read_text(encoding='utf8'))
    c['margin']['szse']='11/5深交所融资融券余额'+str(int(z.rzrqye))+'元；沪深合计'+str(int(s.rzrqye+z.rzrqye))+'元'
    c['details_path']=str(dp);now=datetime.now(TZ);c['available_at']=(now+timedelta(seconds=10)).isoformat()
    cp=RUN/'compact-v5.json';cp.write_text(json.dumps(c,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(c['available_at']):raise RuntimeError('compact availability bound exceeded')
    return {'history_manifest':str(hp),'history_available_at':h['available_at'],'compact':str(cp),
            'compact_available_at':c['available_at'],'bytes':cp.stat().st_size,'margin_added':len(new),
            'sse_comparisons':len(check),'both_financing_yuan':int(s.rzye+z.rzye),'both_combined_yuan':int(s.rzrqye+z.rzrqye)}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
