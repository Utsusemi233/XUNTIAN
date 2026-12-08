"""Read the exact public SSE endpoints used by its disclosure page."""
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen
import xml.etree.ElementTree as ET
import zipfile

TZ=timezone(timedelta(hours=8))
HERE=Path(__file__).resolve().parent
WORK=HERE.parents[3]


def calendar_days():
    provider=Path(json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf-8'))['provider'])
    return sorted(set((provider/'calendars/day.txt').read_text('utf-8-sig').splitlines())|
                set((provider/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()))


def capture_sse(board='main',end='2026-11-06',sessions=30):
    if board not in ('main','star'):raise ValueError('board must be main or star')
    days=[d for d in calendar_days() if d<=end][-sessions:]
    api='queryAllTradeOpenDate.do' if board=='main' else 'queryKCBTradeInfo.do'
    url='https://query.sse.com.cn/marketdata/tradedata/'+api
    prefix='sse-trade-public-' if board=='main' else 'sse-star-trade-public-'
    records=[];failed=0
    for day in days:
        p=HERE/'evidence'/(prefix+day.replace('-','')+'.json')
        receipt=p.with_suffix('.receipt.json')
        if receipt.exists():
            records.append(dict(day=day,status='existing_receipt_reused',path=str(p)));continue
        params=dict(tradeDate=day.replace('-',''),token='QUERY',flag='')
        meta=dict(url=url,params=params,requested_at=datetime.now(TZ).isoformat())
        try:
            with urlopen(Request(url+'?'+urlencode(params),headers={'User-Agent':'Mozilla/5.0',
                'Referer':'https://www.sse.com.cn/disclosure/diclosure/ycjyxx/'+board+'/'}),timeout=15) as response:
                body=response.read();meta['http_status']=response.status
            meta['received_at']=datetime.now(TZ).isoformat();p.with_suffix('.body').write_bytes(body)
            raw=json.loads(body);p.write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf-8')
            data=raw.get('pageHelp',{}).get('data') or []
            meta.update(rows=len(data),status='parsed',action_errors=raw.get('actionErrors'),field_errors=raw.get('fieldErrors'))
            failed=0
        except Exception as exc:
            meta.update(received_at=datetime.now(TZ).isoformat(),status='failed',error_type=type(exc).__name__,error=str(exc));failed+=1
        receipt.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
        records.append(dict(day=day,status=meta['status'],rows=meta.get('rows'),path=str(p)))
        print(board,day,meta['status'],meta.get('rows'),flush=True)
        if failed>=3:break
    return records


def capture_szse_range(start='2026-09-18',end='2026-11-06'):
    """Use the website's full XLSX export, checked against its JSON row count."""
    root=HERE/'evidence';tag='szse-public-'+start.replace('-','')+'-'+end.replace('-','')
    common=dict(CATALOGID='1842_xxpl_after',TABKEY='tab1',txtStart=start,txtEnd=end)
    for suffix,endpoint,show in [('-page1.json','/ShowReport/data','JSON'),('.xlsx','/ShowReport','XLSX')]:
        path=root/(tag+suffix);receipt=path.with_suffix('.receipt.json')
        if receipt.exists():continue
        url='https://www.szse.cn/api/report'+endpoint;params=dict(common,SHOWTYPE=show)
        meta=dict(url=url,params=params,requested_at=datetime.now(TZ).isoformat())
        try:
            with urlopen(Request(url+'?'+urlencode(params),headers={'User-Agent':'Mozilla/5.0',
                'Referer':'https://www.szse.cn/disclosure/deal/public/index.html'}),timeout=20) as response:
                body=response.read();meta['http_status']=response.status
            meta['received_at']=datetime.now(TZ).isoformat();path.write_bytes(body)
            if show=='XLSX':
                ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                with zipfile.ZipFile(path) as archive:
                    strings=[''.join(n.itertext()) for n in ET.fromstring(archive.read('xl/sharedStrings.xml')).findall('m:si',ns)] if 'xl/sharedStrings.xml' in archive.namelist() else []
                    rows=[]
                    for row in ET.fromstring(archive.read('xl/worksheets/sheet1.xml')).findall('m:sheetData/m:row',ns):
                        cells=[]
                        for cell in row.findall('m:c',ns):
                            value=cell.find('m:v',ns);value=value.text if value is not None else ''
                            if cell.get('t')=='s':value=strings[int(value)]
                            elif cell.get('t')=='inlineStr':value=''.join(cell.itertext())
                            cells.append(dict(cell=cell.get('r'),value=value))
                        rows.append(cells)
                path.with_suffix('.rows.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
            meta['status']='received'
        except Exception as exc:meta.update(status='failed',error_type=type(exc).__name__,error=str(exc))
        receipt.write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
    return dict(tag=tag,source=str(root/(tag+'.xlsx')))


if __name__=='__main__':
    for board in ('main','star'):capture_sse(board)
    capture_szse_range()
