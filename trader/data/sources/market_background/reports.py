"""Add dated public reports without changing the compact field layout."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import json
from .enrich import RUN
TZ=timezone(timedelta(hours=8))


def build():
    d=json.loads((RUN/'latest-v3.json').read_text(encoding='utf8'))
    t=json.loads((RUN/'public_reports/turnover.meta.json').read_text(encoding='utf8'))
    f=json.loads((RUN/'public_reports/financing.meta.json').read_text(encoding='utf8'))
    if t['status']!='ok' or f['status']!='ok':raise ValueError('public report unavailable')
    old=d['turnover'];d['turnover_stock_sample']=old
    d['turnover']={'market_date':'2026-11-06','amount_yuan':1657800000000,
        'shanghai_yuan':772600000000,'shenzhen_yuan':885200000000,'precision':'100000000 CNY',
        'definition':'澎湃新闻报道的沪深两市成交额，按亿元取整',
        'published_at':t['published_at'],'observed_at':t['observed_at'],
        'source':t['url'],'local_source':str(RUN/'public_reports/turnover.html')}
    d['margin']['reported_financing_20261105']={'market_date':'2026-11-05','shanghai_financing_yuan':1180798000000,
        'shenzhen_financing_yuan':1090179000000,'both_financing_yuan':2270977000000,'precision':'1000000 CNY',
        'definition':'沪深融资余额，不包括融券余额','published_at':f['published_at'],
        'observed_at':f['observed_at'],'source':f['url'],'local_source':str(RUN/'public_reports/financing.html')}
    now=datetime.now(TZ);d['created_at']=now.isoformat();d['available_at']=(now+timedelta(seconds=10)).isoformat()
    out=RUN/'latest-v4.json';out.write_text(json.dumps(d,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(d['available_at']):raise RuntimeError('availability bound exceeded')
    c=json.loads((RUN/'compact-v3.json').read_text(encoding='utf8'))
    c['turnover'].update(amount_yuan=d['turnover']['amount_yuan'],scope='沪深两市，澎湃新闻报道，亿元精度',observed_at=t['observed_at'])
    c['margin']['szse']='11/5融资余额10901.79亿元；两市融资余额22709.77亿元（香港新闻网），融券余额未齐'
    c['published_at']='公开报道发布时间见详情，其余首次发布时间未取得'
    c['details_path']=str(out);now=datetime.now(TZ);c['available_at']=(now+timedelta(seconds=10)).isoformat()
    cp=RUN/'compact-v4.json';cp.write_text(json.dumps(c,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf8')
    if datetime.now(TZ)>=datetime.fromisoformat(c['available_at']):raise RuntimeError('availability bound exceeded')
    return {'compact':str(cp),'available_at':c['available_at'],'bytes':cp.stat().st_size}


if __name__=='__main__':print(json.dumps(build(),ensure_ascii=False))
