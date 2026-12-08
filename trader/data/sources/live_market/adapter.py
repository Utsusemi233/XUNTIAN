"""Small public quote/minute captures for opening checks; no orders or model calls."""
from __future__ import annotations

import argparse
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TZ = timezone(timedelta(hours=8))
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / 'daily_snapshots'
SINA_MINUTE_SOURCE = 'https://github.com/akfamily/akshare/blob/main/akshare/stock/quote/stock_zh_a_sina.py'
SINA_QUOTE_MAPPING = 'workspace/private/runtime/PaperTradingLab/src/paperlab/source_contracts.py:sina_book'
TENCENT_QUOTE_MAPPING = 'workspace/tools/tencent_daily_bands.py:parse_daily_bands; Tencent adaptHS'


def _write(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def _symbol(value,*,quote=False):
    value=value.strip().lower()
    exchanges='(?:sh|sz|bj)' if quote else '(?:sh|sz)'
    if re.fullmatch(r'\d{6}\.'+exchanges,value):value=value[-2:]+value[:6]
    if not re.fullmatch(exchanges+r'\d{6}',value):raise ValueError('Unsupported symbol for requested data kind')
    return value


def _quote_rows(body,provider,symbols,received):
    text=body.decode('gb18030')
    pattern=r'var hq_str_((?:sh|sz|bj)\d{6})="([^"\r\n]*)";' if provider=='sina' else r'v_((?:sh|sz|bj)\d{6})="([^"\r\n]*)";'
    frames=dict(re.findall(pattern,text));rows=[]
    for symbol in symbols:
        fields=frames.get(symbol,'').split(',' if provider=='sina' else '~')
        if provider=='sina':
            if len(fields)<33:continue
            supplier=datetime.strptime(fields[30]+' '+fields[31],'%Y-%m-%d %H:%M:%S').replace(tzinfo=TZ)
            row=dict(symbol=symbol,name=fields[0],last_price=float(fields[3]),previous_close=float(fields[2]),
                     open=float(fields[1]),high=float(fields[4]),low=float(fields[5]),
                     bid_price1=float(fields[6]),ask_price1=float(fields[7]),
                     volume_raw=fields[8],amount_raw=fields[9],trade_state_raw=fields[32])
        else:
            if len(fields)<49 or fields[2]!=symbol[2:]:continue
            supplier=datetime.strptime(fields[30],'%Y%m%d%H%M%S').replace(tzinfo=TZ)
            row=dict(symbol=symbol,name=fields[1],last_price=float(fields[3]),previous_close=float(fields[4]),
                     open=float(fields[5]),volume_raw=fields[6])
        row.update(supplier_time=supplier.isoformat(),received_at=received.isoformat(),
                   source_age_seconds=(received-supplier).total_seconds(),
                   post_close_observation=received.timetz().replace(tzinfo=None)>=time(15),
                   value_kind='l1_quote_snapshot',auction_price_verified=False)
        rows.append(row)
    return rows


def _minute_rows(frame,symbol,received,interval):
    rows=[]
    for item in frame if isinstance(frame,list) else frame.to_dict(orient='records'):
        stamp=datetime.fromisoformat(str(item['day'])).replace(tzinfo=TZ)
        rows.append(dict(symbol=symbol,supplier_time=stamp.isoformat(),
                         **{k:float(item[k]) for k in ('open','high','low','close','volume')},
                         amount_raw=item.get('amount'),interval_minutes=interval,
                         received_at=received.isoformat()))
    return rows


def _stdlib_request(method,url,**kwargs):
    """Normal verified HTTPS, using the same stdlib transport as the existing feed."""
    import requests
    if method.upper()!='GET':raise ValueError('Only public GET feeds are supported')
    if kwargs.get('params'):url+=('?' if '?' not in url else '&')+urlencode(kwargs['params'])
    headers={'Referer':'https://finance.sina.com.cn/','User-Agent':'Mozilla/5.0'}
    headers.update(kwargs.get('headers') or {})
    timeout=kwargs.get('timeout',15)
    if isinstance(timeout,tuple):timeout=max(timeout)
    try:
        response=urlopen(Request(url,headers=headers),timeout=timeout)
    except HTTPError as error:response=error
    with response:
        body=response.read();status=response.status;info=response.headers
    result=requests.Response();result._content=body;result.status_code=status;result.url=url
    result.headers.update(dict(info));result.encoding=info.get_content_charset() or 'utf8'
    return result


def fetch(symbols, kinds=('quotes','minutes'), provider='sina', interval=1,transport='urllib',minute_limit=1970,*,archive_root=None):
    """Archive one explicit quote batch and/or recent native minute OHLCV per symbol."""
    symbols=list(dict.fromkeys(_symbol(s,quote=set(kinds)=={'quotes'}) for s in symbols))
    if not symbols:raise ValueError('At least one explicit symbol required')
    if not kinds:raise ValueError('At least one source kind required')
    if provider not in ('sina','tencent'):raise ValueError('Unknown quote provider')
    if set(kinds)-{'quotes','minutes'}:raise ValueError('Unknown source kind')
    if 'minutes' in kinds and provider!='sina':raise ValueError('Tencent minute price points are not OHLCV bars')
    if interval not in (1,5,15,30,60):raise ValueError('Unsupported native minute interval')
    if not isinstance(minute_limit,int) or not 1<=minute_limit<=1970:raise ValueError('minute_limit must be 1..1970')
    if transport not in ('urllib','requests'):raise ValueError('Unknown HTTPS transport')
    now=datetime.now(TZ);folder=(archive_root or ROOT)/now.date().isoformat()/'live_market'/now.strftime('%Y%m%dT%H%M%S%f%z')
    folder.mkdir(parents=True,exist_ok=False)
    manifest=dict(captured_at=now.isoformat(),symbols=symbols,entries=[])

    def http_record(entry,method,url,call,**kwargs):
        response=call(method,url,**kwargs)
        at=datetime.now(TZ);name=f'http-{sum(len(e["http"]) for e in manifest["entries"]):03d}.body'
        (folder/name).write_bytes(response.content)
        entry['http'].append(dict(url=url,method=method,params=kwargs.get('params'),status=response.status_code,
                                  received_at=at.isoformat(),file=name,sha256=sha256(response.content).hexdigest()))
        return response

    jobs=[('quotes',symbols)] if 'quotes' in kinds else []
    if 'minutes' in kinds:jobs += [('minutes',[symbol]) for symbol in symbols]
    for kind,selected in jobs:
        entry=dict(kind=kind,provider=provider,transport=transport,symbols=selected,requested_at=datetime.now(TZ).isoformat(),http=[])
        if kind=='minutes':entry['interval_minutes']=interval
        manifest['entries'].append(entry)
        try:
            if kind=='quotes':
                import requests
                url=('https://hq.sinajs.cn/list=' if provider=='sina' else 'https://qt.gtimg.cn/q=')+','.join(selected)
                call=_stdlib_request if transport=='urllib' else requests.request
                response=http_record(entry,'GET',url,call,
                                     headers={'Referer':'https://finance.sina.com.cn/' if provider=='sina' else 'https://finance.qq.com/'},timeout=(5,15))
                response.raise_for_status();received=datetime.now(TZ)
                rows=_quote_rows(response.content,provider,selected,received)
                entry['mapping_source']=SINA_QUOTE_MAPPING if provider=='sina' else TENCENT_QUOTE_MAPPING
                entry['price_semantics']='native last-price field; no auction indicative/matched-price assertion'
                entry['clock_semantics']='supplier quote/update clock, not verified execution time'
                entry['missing_symbols']=[s for s in selected if s not in {r['symbol'] for r in rows}]
            elif interval==1:
                import requests
                url='https://quotes.sina.cn/cn/api/jsonp_v2.php/=/CN_MarketDataService.getKLineData'
                response=http_record(entry,'GET',url,_stdlib_request if transport=='urllib' else requests.request,
                                     params=dict(symbol=selected[0],scale='1',ma='no',datalen=str(minute_limit)),timeout=(3,5))
                response.raise_for_status()
                received=datetime.fromisoformat(entry['http'][-1]['received_at'])
                wrapped=response.content.decode('utf8').split('=(',1)[1].rsplit(')',1)[0]
                frame=json.loads(wrapped)
                native_name=f'native-{len(manifest["entries"]):03d}.json'
                _write(folder/native_name,frame)
                rows=_minute_rows(frame,selected[0],received,interval)
                times=[r['supplier_time'] for r in rows]
                entry.update(native_file=native_name,mapping_source=SINA_MINUTE_SOURCE,adjustment='unadjusted',
                             interval_minutes=1,requested_native_limit=minute_limit,earliest=min(times,default=None),
                             latest=max(times,default=None),label_semantics='end',volume_unit='native_source_raw',
                             amount_unit='native_source_raw',package='sina_native_jsonp')
                if times:
                    last=datetime.fromisoformat(max(times))
                    entry.update(received_after_last_bar_day_close=received>=last.replace(hour=15,minute=0,second=0),
                                 last_label_is_1500=last.timetz().replace(tzinfo=None)==time(15))
            else:
                import akshare as ak
                from akshare.utils import http
                original=http.request

                def record(method,url,**kwargs):
                    if kwargs.get('timeout') is None:kwargs['timeout']=(5,15)
                    if 'CN_MarketDataService.getKLineData' in url:
                        kwargs['params']=dict(kwargs.get('params') or {},datalen=str(minute_limit))
                    return http_record(entry,method,url,_stdlib_request if transport=='urllib' else original,**kwargs)

                try:
                    http.request=record
                    frame=ak.stock_zh_a_minute(symbol=selected[0],period=str(interval),adjust='')
                finally:http.request=original
                received=datetime.now(TZ)
                native_name=f'native-{len(manifest["entries"]):03d}.json'
                (folder/native_name).write_text(frame.to_json(orient='records',force_ascii=False),encoding='utf8')
                entry.update(native_file=native_name,package='akshare',package_version=ak.__version__,
                             mapping_source=SINA_MINUTE_SOURCE,adjustment='unadjusted',
                             volume_unit='native_source_raw',amount_unit='native_source_raw',
                             close_semantics='native interval close, not a live quote or a substituted daily bar',
                             label_semantics='supplier minute label; start/end convention not independently verified')
                rows=_minute_rows(frame,selected[0],received,interval)
                times=[r['supplier_time'] for r in rows]
                entry.update(interval_minutes=interval,earliest=min(times) if times else None,
                             latest=max(times) if times else None,requested_native_limit=minute_limit)
                if times:
                    last=datetime.fromisoformat(max(times))
                    entry['received_after_last_bar_day_close']=received>=last.replace(hour=15,minute=0,second=0)
                    entry['last_label_is_1500']=last.timetz().replace(tzinfo=None)==time(15)
            filename=f'{kind}-{len(manifest["entries"]):03d}.json';_write(folder/filename,rows)
            status='ok_sample' if rows else 'empty_unverified'
            if rows and entry.get('missing_symbols'):status='partial_sample'
            entry.update(status=status,row_count=len(rows),
                         data_file=filename,data_sha256=sha256((folder/filename).read_bytes()).hexdigest(),
                         available_at=received.isoformat())
        except Exception as exc:
            entry.update(status='failed',error_type=type(exc).__name__,error=str(exc),available_at=datetime.now(TZ).isoformat())
        _write(folder/'manifest.json',manifest)
    return dict(path=str(folder),entries=[{k:e.get(k) for k in
                ('kind','provider','symbols','status','row_count','earliest','latest','error_type')} for e in manifest['entries']])


@lru_cache(maxsize=4096)
def _manifest(path):
    return json.loads(path.read_text('utf8'))


def read(day,kind,as_of,provider=None,symbol=None,interval=None):
    """Read the latest matching receipt available at cutoff; no network or restamping."""
    cutoff=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    if symbol:symbol=_symbol(symbol,quote=kind=='quotes')
    candidates=[]
    for path in (ROOT/day/'live_market').glob('*/manifest.json'):
        meta=_manifest(path)
        for entry in meta['entries']:
            if entry['kind']!=kind or (provider and entry['provider']!=provider):continue
            if symbol and symbol not in entry['symbols']:continue
            if interval is not None and entry.get('interval_minutes')!=interval:continue
            if datetime.fromisoformat(entry['available_at'])>cutoff:continue
            candidates.append(dict(status=entry['status'],available_at=entry['available_at'],
                                   source_path=str(path),metadata=entry))
    if not candidates:return None
    packet=max(candidates,key=lambda p:datetime.fromisoformat(p['available_at']))
    filename=packet['metadata'].get('data_file')
    rows=json.loads((Path(packet['source_path']).parent/filename).read_text('utf8')) if filename else []
    packet['rows']=[r for r in rows if not symbol or r['symbol']==symbol]
    return packet


def poll_minutes(symbols,*,check=False,at=None):
    """One invocation from the existing minute cadence; no loop or scheduler.

    Begin at 09:15 on exchange sessions. An attempt already recorded in the
    same wall-clock minute, including a failure, is reused rather than retried.
    The clock override is available only for a read-only integration check.
    """
    if at is not None and not check:raise ValueError('at is only for check=True')
    now=at or datetime.now(TZ)
    if isinstance(now,str):now=datetime.fromisoformat(now)
    if now.tzinfo is None:raise ValueError('at requires timezone')
    now=now.astimezone(TZ);day=now.date().isoformat();minute=now.hour*60+now.minute
    cache=HERE.parents[3]/'private/research/market-patterns-20261105/market-cache.json'
    provider=Path(json.loads(cache.read_text('utf8'))['provider'])
    calendar=set()
    for name in ('day.txt','day_future.txt'):
        path=provider/'calendars'/name
        if path.exists():calendar.update(path.read_text('utf-8-sig').splitlines())
    eligible=day in calendar and (555<=minute<=690 or 780<=minute<=900)
    result=dict(at=now.isoformat(),eligible=eligible,check_only=check,
                cadence='existing_trader_intraday_once_per_minute',start='09:15',
                provider='sina',interval_minutes=1,requested_native_limit=3,
                execution_qualification='unchanged; native labels and actual receipt clocks retained')
    if not eligible:return dict(result,status='outside_trading_session',requested_symbols=[])
    symbols=list(dict.fromkeys(_symbol(s) for s in symbols));pending=[];reused=[]
    for symbol in symbols:
        packet=read(day,'minutes',now,provider='sina',symbol=symbol,interval=1)
        attempted=packet and datetime.fromisoformat(packet['metadata']['requested_at']).replace(second=0,microsecond=0)==now.replace(second=0,microsecond=0)
        (reused if attempted else pending).append(symbol)
    result.update(requested_symbols=pending,reused_symbols=reused)
    if check:return dict(result,status='read_only_plan')
    if not pending:return dict(result,status='already_attempted_this_minute')
    return dict(result,status='capture_returned',capture=fetch(pending,kinds=('minutes',),provider='sina',interval=1,minute_limit=3))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--symbols',nargs='+',required=True)
    parser.add_argument('--provider',choices=['sina','tencent'],default='sina')
    parser.add_argument('--kinds',nargs='+',choices=['quotes','minutes'],default=['quotes','minutes'])
    parser.add_argument('--interval',type=int,default=1)
    parser.add_argument('--minute-limit',type=int,default=1970)
    args=parser.parse_args()
    result=fetch(args.symbols,args.kinds,args.provider,args.interval,minute_limit=args.minute_limit)
    print(json.dumps(result,ensure_ascii=False))
    raise SystemExit(0 if all(e['status']=='ok_sample' for e in result['entries']) else 1)
