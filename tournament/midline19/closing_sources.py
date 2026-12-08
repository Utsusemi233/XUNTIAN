"""Exact-session close confirmation. The two votes must come from different publishers."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations
import math
import os
import re
import json
from pathlib import Path

import requests

TZ=timezone(timedelta(hours=8))
TIMEOUT=(4,8)


def snapshot(symbol,day,tencent):
    code=symbol.lower()
    url=('https://qt.gtimg.cn/q=' if tencent else 'https://hq.sinajs.cn/list=')+code
    response=requests.get(url,headers={'Referer':'https://finance.sina.com.cn/'},timeout=TIMEOUT)
    response.raise_for_status()
    prefix='v_' if tencent else 'var hq_str_'
    m=re.fullmatch(re.escape(prefix+code)+r'="([^"]+)";',response.content.decode('gb18030').strip())
    if not m:raise ValueError('quote identity unavailable')
    f=m[1].split('~' if tencent else ',')
    if tencent:
        if f[2]!=symbol[2:]:raise ValueError('quote code mismatch')
        stamp=datetime.strptime(f[30],'%Y%m%d%H%M%S')
        o,h,l,c,volume,amount=f[5],f[33],f[34],f[3],float(f[36])*100,f[35].split('/')[2]
    else:
        stamp=datetime.fromisoformat(f[30]+'T'+f[31])
        o,h,l,c,volume,amount=f[1],f[4],f[5],f[3],f[8],f[9]
    now=datetime.now(TZ)
    if stamp.date().isoformat()!=day or stamp.hour<15 or stamp.replace(tzinfo=TZ)>now:
        raise ValueError('not a quote at or after this session close')
    return dict(symbol=symbol,day=day,open=float(o),high=float(h),low=float(l),close=float(c),
                volume=float(volume),amount=float(amount),source=url,supplier_time=stamp.replace(tzinfo=TZ).isoformat())


def east_snapshot(symbol,day):
    secid=('1.' if symbol[:2]=='SH' else '0.')+symbol[2:]
    url='https://push2.eastmoney.com/api/qt/stock/get'
    r=requests.get(url,params=dict(secid=secid,fltt=2,fields='f57,f43,f44,f45,f46,f47,f48,f124'),timeout=TIMEOUT)
    r.raise_for_status()
    q=r.json()['data']
    when=datetime.fromtimestamp(q['f124'],TZ)
    if q['f57']!=symbol[2:] or when.date().isoformat()!=day or when.hour<15 or when>datetime.now(TZ):
        raise ValueError('Eastmoney close identity or clock mismatch')
    return dict(symbol=symbol,day=day,open=float(q['f46']),high=float(q['f44']),low=float(q['f45']),
                close=float(q['f43']),volume=float(q['f47'])*100,amount=float(q['f48']),source=r.url,supplier_time=when.isoformat())


def tushare(symbol,day,fund):
    token=os.environ.get('TUSHARE_TOKEN')
    if not token:raise ValueError('Tushare credential unavailable')
    api='daily' if fund is None else 'fund_daily' if fund else 'index_daily'
    code=symbol[2:]+'.'+symbol[:2]
    date=day.replace('-','')
    fields='ts_code,trade_date,open,high,low,close,vol,amount'
    r=requests.post('https://api.tushare.pro',json=dict(api_name=api,token=token,params=dict(
        ts_code=code,trade_date=date),fields=fields),timeout=TIMEOUT,allow_redirects=False)
    r.raise_for_status()
    data=r.json()
    if data.get('code')!=0:raise ValueError('Tushare returned no usable data')
    table=data['data']
    rows=[dict(zip(table['fields'],row)) for row in table['items']]
    row=next((v for v in rows if v['ts_code']==code and v['trade_date']==date),None)
    if not row:raise ValueError('Tushare session missing')
    return dict(symbol=symbol,day=day,**{k:float(row[k]) for k in ('open','high','low','close')},
                volume=float(row['vol'])*100,amount=float(row['amount'])*1000,source='https://api.tushare.pro/'+api)


def confirmed(symbol,day,fund,primary):
    errors={};observed={}
    # The original source is Eastmoney; it can vote only once.
    def east():
        p=primary()
        return dict(next(r for r in p['rows'] if r['symbol']==symbol and r['day']==day),source=p['source'])
    for provider,read in [('eastmoney',east),('tencent',lambda:snapshot(symbol,day,True)),
                          ('eastmoney',lambda:east_snapshot(symbol,day)),
                          ('tushare',lambda:tushare(symbol,day,fund)),('sina',lambda:snapshot(symbol,day,False))]:
        if provider in observed:continue
        try:
            row=read()
            if not all(math.isfinite(row[k]) for k in ('open','high','low','close','amount','volume')) or not (
                0<row['low']<=min(row['open'],row['close'])<=max(row['open'],row['close'])<=row['high']):
                raise ValueError('invalid OHLC')
            row['observed_at']=datetime.now(TZ).isoformat()
            observed[provider]=row
        except (requests.RequestException,OSError,ValueError,KeyError,TypeError,IndexError,StopIteration) as exc:
            errors[provider]=type(exc).__name__
            continue
        def displayed(v):
            return Decimal(str(v)).quantize(Decimal('.001' if fund else '.01'),rounding=ROUND_HALF_UP)
        for a,b in combinations(observed,2):
            if displayed(observed[a]['close'])==displayed(observed[b]['close']):
                chosen=dict(observed[a],observed_at=observed[b]['observed_at'])
                return chosen,dict(symbol=symbol,day=day,close=chosen['close'],pair=[a,b],readings=observed,errors=errors)
    raise ValueError('未获两个一致收盘源 '+str({k:v['close'] for k,v in observed.items()})+' '+str(errors))


def qfq(symbol,day):
    code=symbol.lower()
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
    r=requests.get(url,params={'param':f'{code},day,{day},{day},1,qfq'},timeout=TIMEOUT)
    r.raise_for_status()
    rows=r.json()['data'][code]['qfqday']
    row=next((v for v in rows if v[0]==day),None)
    if not row:raise ValueError('no exact qfq session')
    o,c,h,l=map(float,row[1:5])
    if not 0<l<=min(o,c)<=max(o,c)<=h:raise ValueError('invalid adjusted OHLC')
    return dict(observed_at=datetime.now(TZ).isoformat(),source=r.url,rows=[dict(day=day,open=o,close=c,high=h,low=l)])


def mx_closes(symbols,day,out):
    """Read dated numeric cells, never the natural-language summary."""
    import importlib.util
    path=out/'sources'/f'mx-close-{day}.json'
    def extract(body):
        tables=body['data']['data']['searchDataResultDTO']['dataTableDTOList']
        values={}
        for table in tables:
            if '收盘价' not in table.get('nameMap',{}).values():continue
            raw=table['rawTable'];dates=raw['headName']
            if day not in dates:continue
            for label,column in raw.items():
                match=re.search(r'\((\d{6})\.(SH|SZ|CSI)\)',label)
                if not match:continue
                for s in symbols:
                    if match[1]==s[2:] and match[2] in (s[:2],'CSI'):
                        values[s]=float(column[dates.index(day)])
        return values
    if path.exists():
        values=extract(json.loads(path.read_text('utf8')))
        if set(symbols)<=values.keys():return values,path
    script=Path.home()/'.codex/skills/mx-data/mx_data.py'
    spec=importlib.util.spec_from_file_location('evening_mx_data',script)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    body=module.MXData().query(f'{day} '+ '、'.join(s[2:]+'.'+s[:2] for s in symbols)+' 各指数或ETF逐只当日未复权收盘价')
    values=extract(body)
    if values:
        from inputs import save
        save(path,body)
    return values,path
