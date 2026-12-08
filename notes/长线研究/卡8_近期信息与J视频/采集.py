from pathlib import Path
import runpy
import pandas as pd
import requests

OUT = Path(__file__).resolve().parent
ts = runpy.run_path(str(OUT.parent / '卡2_估值定投' / '研究.py'))['ts']
CODES = ['000001.SH','399001.SZ','399006.SZ','000688.SH','000300.SH','000852.SH','000922.CSI','H00922.CSI']
DATES = ['20261120','20261123','20261124','20261125','20261126']
span = dict(start_date=DATES[0], end_date=DATES[-1])

def save(frame, name):
    frame.to_csv(OUT / (name+'.csv'), index=False, encoding='utf-8-sig')
    print(name, len(frame), flush=True)

if __name__ == '__main__':
    for code in CODES:
        rows = ts('index_daily','',ts_code=code,**span)
        for query in (dict(start_date='20261101',end_date=DATES[-1]),dict(limit=8)):
            if set(DATES)<=set(rows.trade_date.astype(str)):
                break
            extra=ts('index_daily','',ts_code=code,**query)
            rows=pd.concat([rows,extra]).drop_duplicates(['trade_date','ts_code'])
        rows=rows[rows.trade_date.astype(str).isin(DATES)]
        assert len(rows)==len(DATES), code
        save(rows, 'index_daily_'+code)
    for api in ('daily_info','margin'):
        rows=ts(api,'',**span)
        if api=='margin' and DATES[-1] not in set(rows.trade_date.astype(str)):
            for exchange in ('SSE','SZSE'):
                extra=ts(api,'',trade_date=DATES[-1],exchange_id=exchange)
                if not extra.empty:rows=pd.concat([rows,extra],ignore_index=True)
        save(rows, api+'_all')
    save(ts('index_classify','',level='L1',src='SW2021'), 'index_classify_all')
    for api in ('limit_list_d','sw_daily'):
        pages = []
        for day in DATES:
            offset = 0
            while True:
                part = ts(api,'',trade_date=day,limit=2000,offset=offset)
                if api=='limit_list_d' and offset==0:
                    for direction in ('U','D'):
                        extra=ts(api,'',trade_date=day,limit_type=direction)
                        if not extra.empty:pages.append(extra)
                if not part.empty:pages.append(part)
                if len(part)<2000:
                    break
                offset += len(part)
        combined=pd.concat(pages,ignore_index=True)
        keys=['trade_date','ts_code']+(['limit'] if api=='limit_list_d' else [])
        save(combined.drop_duplicates(keys),api+'_all')
    checks=[]
    for code in CODES:
        if code=='H00922.CSI':
            response=requests.get('https://www.csindex.com.cn/csindex-home/perf/index-perf',
                params=dict(indexCode='H00922',startDate=DATES[0],endDate=DATES[-1]),timeout=20)
            response.raise_for_status()
            for row in response.json()['data']:
                assert row['indexCode']=='H00922'
                checks.append((row['tradeDate'],code,row['close'],'中证指数公司',response.url))
        else:
            num,market=code.split('.')
            symbol=('sz' if market=='SZ' else 'sh')+num
            response=requests.get('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',
                params={'param':f'{symbol},day,2026-11-20,2026-11-26,10,qfq'},timeout=20)
            response.raise_for_status()
            for row in response.json()['data'][symbol]['day']:
                checks.append((row[0].replace('-',''),code,float(row[2]),'腾讯行情',response.url))
    save(pd.DataFrame(checks,columns=['trade_date','ts_code','核对收盘','核对来源','URL']),'指数核对原数')
