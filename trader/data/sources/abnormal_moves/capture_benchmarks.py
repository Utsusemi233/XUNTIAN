"""Capture only the four class indices required by current exchange rules."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import sys

TZ=timezone(timedelta(hours=8))
HERE=Path(__file__).resolve().parent
BENCHMARKS={'SH000002':'上证A股指数','SH000688':'上证科创板50成份指数',
            'SZ399107':'深证A股指数','SZ399102':'创业板综合指数'}
SDK='E:/XUNTIAN/workspace/private/notebook_working/D_证券比赛/J神认知链研究库/05_新版JSkill研究/2026-09-12_历史全市场研究版/data/sdk-deps'


def capture(start='2026-09-01',end='2026-11-06',*,symbols=None):
    folder=HERE/'evidence'/'benchmarks'
    folder.mkdir(parents=True,exist_ok=True)
    targets={s:folder/(s+'-'+start+'-'+end+'.json') for s in (BENCHMARKS if symbols is None else symbols)}
    missing=[s for s,p in targets.items() if not p.exists()]
    if not missing:return {'status':'existing_receipts_reused','paths':[str(p) for p in targets.values()]}
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(20)
    login=bs.login()
    if login.error_code!='0':raise RuntimeError(login.error_msg)
    try:
        for symbol in missing:
            row=dict(symbol=symbol,name=BENCHMARKS[symbol],start=start,end=end,
                     requested_at=datetime.now(TZ).isoformat(),frequency='d',adjustflag='3')
            code=symbol[:2].lower()+'.'+symbol[2:]
            query=bs.query_history_k_data_plus(code,'date,code,open,high,low,close',
                start_date=start,end_date=end,frequency='d',adjustflag='3')
            rows=[]
            while query.error_code=='0' and query.next():rows.append(query.get_row_data())
            row.update(fields=query.fields,rows=rows,error_code=query.error_code,error_msg=query.error_msg,
                       received_at=datetime.now(TZ).isoformat())
            targets[symbol].write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf-8')
            print(symbol,len(rows),query.error_code,flush=True)
    finally:bs.logout()
    return {'status':'capture_returned','paths':[str(p) for p in targets.values()]}


def capture_star_fallback(start='2026-09-01',end='2026-11-06'):
    """One missing-index request; preserve the original successful empty receipt."""
    from ..live_market.adapter import _stdlib_request
    target=HERE/'evidence'/'benchmarks'/('SH000688-em-'+start+'-'+end+'.json')
    if target.exists():return json.loads(target.read_text('utf-8'))
    url='https://push2his.eastmoney.com/api/qt/stock/kline/get'
    params=dict(secid='1.000688',fields1='f1,f2,f3,f4,f5',fields2='f51,f52,f53,f54,f55,f56,f57,f58',
                klt='101',fqt='0',beg=start.replace('-',''),end=end.replace('-',''))
    rec=dict(symbol='SH000688',name=BENCHMARKS['SH000688'],provider='EastMoney',url=url,params=params,
             requested_at=datetime.now(TZ).isoformat(),fields=['date','open','close','high','low','volume','amount'],rows=[])
    try:
        response=_stdlib_request('GET',url,params=params,timeout=15)
        rec.update(received_at=datetime.now(TZ).isoformat(),http_status=response.status_code)
        body=target.with_suffix('.body');body.write_bytes(response.content)
        rec['raw_body_file']=str(body)
        response.raise_for_status();data=response.json()
        rec['rows']=[x.split(',')[:7] for x in (data.get('data') or {}).get('klines',[])]
        rec['error_code']='0'
    except Exception as exc:
        rec.update(received_at=datetime.now(TZ).isoformat(),error_code='request_failed',error_type=type(exc).__name__,error=str(exc))
    target.write_text(json.dumps(rec,ensure_ascii=False,indent=2),encoding='utf-8')
    return rec


if __name__=='__main__':print(json.dumps(capture(),ensure_ascii=False))
