"""Incremental, receipt-backed close background for the existing evening job."""
from __future__ import annotations
import argparse,csv,hashlib,json,time
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError
from zoneinfo import ZoneInfo
import pandas as pd
from .history import CAL,BASE
from .capture_mx import ROOT
from . import reader

TZ=timezone(timedelta(hours=8)); NY=ZoneInfo('America/New_York');SEOUL=ZoneInfo('Asia/Seoul')
ETF=BASE/'tournament/midline19/etf_daily.parquet';BARS=BASE/'tournament/midline19/bars.parquet';ENV=BASE/'tournament/env_features.parquet'
TICKERS=('SH510300','SH510050','SH510500','SH588000','SH588200','SH588170','SZ159915')
INDEXES=(('SZ399986','0.399986','中证银行'),('SH000993','1.000993','中证全指信息技术'))
GLOBAL=(('纳斯达克','100.NDX',NY,16),('费城半导体指数','251.SOX',NY,16),('韩国综合指数','100.KS11',SEOUL,16))


def _calendar():
    days=CAL.read_text(encoding='utf-8-sig').splitlines()
    if days!=sorted(set(days)):raise ValueError('invalid trading calendar')
    return days


def _at(when,day,hour=8,minute=30):
    return datetime.combine(date.fromisoformat(day),datetime.min.time(),TZ)+timedelta(hours=hour,minutes=minute)


def _eligible(days,day,now,kind):
    for i in range(len(days)-1,-1,-1):
        value=days[i]
        if value>day:continue
        d=date.fromisoformat(value)
        if kind=='sz_margin':
            if i+1>=len(days):continue
            release=_at(now,days[i+1])
        else:release=_at(now,value)+timedelta(days=1)
        if now>=release:return value
    return None


def _foreign_end(now,zone,hour,signal_day):
    local=now.astimezone(zone); d=local.date()
    if local.hour<hour:d-=timedelta(days=1)
    while d.weekday()>=5:d-=timedelta(days=1)
    return min(d.isoformat(),signal_day)


def _receipt_key(kind,url,params):
    return kind+'-'+hashlib.sha256((url+'?'+urlencode(sorted(params.items()))).encode()).hexdigest()[:20]


def _receipt(kind,url,params,now,*,headers=None):
    """Keep successful bodies; do not repeat a failed exact request on the same day."""
    key=_receipt_key(kind,url,params)
    for folder in sorted(ROOT.glob('*/market_background/receipts'),reverse=True):
        meta=folder/(key+'.meta.json')
        if not meta.exists():continue
        record=json.loads(meta.read_text(encoding='utf8'))
        if datetime.fromisoformat(record['observed_at'])>now:continue
        body=folder/(key+'.body')
        if record.get('status')=='ok' and body.exists() and hashlib.sha256(body.read_bytes()).hexdigest()==record['sha256']:
            return json.loads(body.read_bytes()),record,str(meta)
        if record.get('status')!='ok' and record['observed_at'][:10]==now.date().isoformat():
            return None,record,str(meta)
    folder=ROOT/now.date().isoformat()/'market_background'/'receipts';folder.mkdir(parents=True,exist_ok=True)
    path=folder/(key+'.meta.json');request_at=datetime.now(TZ)
    full=url+'?'+urlencode(params)
    record={'kind':kind,'source_url':url,'params':params,'requested_at':request_at.isoformat()}
    try:
        req=Request(full,headers=headers or {'User-Agent':'Mozilla/5.0','Accept':'application/json'})
        with urlopen(req,timeout=20) as response:
            body=response.read();record['http_status']=response.status
        record['observed_at']=datetime.now(TZ).isoformat();(folder/(key+'.body')).write_bytes(body)
        record['sha256']=hashlib.sha256(body).hexdigest(); data=json.loads(body.decode('utf-8-sig'))
        has_rows=bool(((data or {}).get('data') or {}).get('klines')) if kind=='kline' else bool((data or {}).get('result'))
        record['status']='ok' if has_rows else 'empty'
    except (HTTPError,URLError,TimeoutError,OSError,ValueError) as exc:
        record.update(status='error',error_type=type(exc).__name__,observed_at=datetime.now(TZ).isoformat())
        if isinstance(exc,HTTPError):
            record['http_status']=exc.code; body=exc.read();(folder/(key+'.body')).write_bytes(body);record['sha256']=hashlib.sha256(body).hexdigest()
        data=None
    path.write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return data,record,str(path)


def _kline(secid,start,end,now):
    params=dict(secid=secid,klt='101',fqt='0',beg=start.replace('-',''),end=end.replace('-',''),lmt='30',
                fields1='f1,f2,f3,f4,f5,f6',fields2='f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61')
    data,meta,path=_receipt('kline','https://push2his.eastmoney.com/api/qt/stock/kline/get',params,now)
    info=(data or {}).get('data') or {};expected=secid.split('.',1)[1]
    if info.get('code')!=expected:return [],meta,path
    rows=[]
    for line in info.get('klines',[]):
        a=line.split(',')
        try:
            d=date.fromisoformat(a[0]).isoformat();close=float(a[2]);pct=float(a[8]) if a[8]!='-' else None
            if d<start or d>end or close<=0:continue
            rows.append(dict(day=d,close=close,change_pct=pct))
        except (ValueError,IndexError):continue
    if len({r['day'] for r in rows})!=len(rows):return [],meta,path
    return sorted(rows,key=lambda r:r['day']),meta,path


def _sse_shares(day,now):
    params={'isPagination':'true','pageHelp.pageSize':'10000','pageHelp.pageNo':'1','pageHelp.beginPage':'1',
            'pageHelp.cacheSize':'1','pageHelp.endPage':'1','sqlId':'COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L','STAT_DATE':day}
    data,meta,path=_receipt('sse-etf','https://query.sse.com.cn/commonQuery.do',params,now,
        headers={'Referer':'https://www.sse.com.cn/','User-Agent':'Mozilla/5.0','Accept':'application/json'})
    values={}
    for x in (data or {}).get('result',[]):
        code=str(x.get('SEC_CODE',''));stat=str(x.get('STAT_DATE',''))[:10]
        if code not in {s[2:] for s in TICKERS if s.startswith('SH')} or stat!=day:continue
        if code in values:return {},meta,path
        try:values[code]=Decimal(str(x['TOT_VOL']))
        except Exception:continue
    return values,meta,path


def _channel(api,label,params,now):
    """Use the existing authorized reseller; preserve receipt and actual return time."""
    folder=ROOT/now.date().isoformat()/'market_background'/'receipts'/'tushare';folder.mkdir(parents=True,exist_ok=True)
    meta_path=folder/(label+'.meta.json');data_path=folder/(label+'.parquet')
    for candidate in sorted(ROOT.glob('*/market_background/receipts/tushare/'+label+'.meta.json'),reverse=True):
        m=json.loads(candidate.read_text(encoding='utf8'));saved=candidate.with_name(label+'.parquet')
        if datetime.fromisoformat(m['observed_at'])>now:continue
        if m.get('status')=='ok' and saved.exists():
            if m.get('sha256') and hashlib.sha256(saved.read_bytes()).hexdigest()!=m['sha256']:continue
            return pd.read_parquet(saved),m,str(candidate)
        if candidate.parent==folder:return None,m,str(candidate)
    from ..tushare_channel.adapter import Channel,dump
    c=Channel(interval=3); frame,m=c.fetch(api,label,folder=folder,reuse_empty=False,**params)
    if m.get('reused_from'):
        saved=Path(m['reused_from'])
        m['observed_at']=max(datetime.fromisoformat(m['observed_at']),datetime.fromtimestamp(saved.stat().st_mtime,TZ)).isoformat()
        meta_path=saved.with_name(saved.stem+'.meta.json')
    else:
        m['requested_at']=m['observed_at'];m['observed_at']=datetime.now(TZ).isoformat()
        if data_path.exists():m['sha256']=hashlib.sha256(data_path.read_bytes()).hexdigest()
        dump(meta_path,m)
    return frame,m,str(meta_path)


def _sse_margin(day,now):
    compact=day.replace('-','');params={'isPagination':'true','beginDate':compact,'endDate':compact,'tabType':'','stockCode':'',
      'pageHelp.pageSize':'5000','pageHelp.pageNo':'1','pageHelp.beginPage':'1','pageHelp.cacheSize':'1','pageHelp.endPage':'5'}
    data,meta,path=_receipt('sse-margin','https://query.sse.com.cn/marketdata/tradedata/queryMargin.do',params,now,
      headers={'Referer':'https://www.sse.com.cn/','User-Agent':'Mozilla/5.0','Accept':'application/json'})
    rows=[r for r in (data or {}).get('result',[]) if str(r.get('opDate'))==compact]
    if len(rows)!=1:return None,meta,path
    r=rows[0]
    try:
        out=dict(exchange_id='SSE',trade_date=compact,rzye=int(r['rzye']),rqye=int(r['rqylje']),
                 rzrqye=int(r['rzrqjyzl']),observed_at=meta['observed_at'],source=path,published_at=None)
        if abs(out['rzye']+out['rqye']-out['rzrqye'])>1:return None,meta,path
        return out,meta,path
    except (ValueError,TypeError,KeyError):return None,meta,path


def _history(now,start,end):
    return reader.read_history(now.isoformat(),start,end)


def _frame(day,now):
    h=_history(now,day,day)
    return (h['etf_flows'],h['available_at'],h['manifest_path']) if h is not None else (pd.DataFrame(),None,None)


def _prior_estimate(base,symbol):
    for item in (base or {}).get('etf_share_estimates',[]):
        if item.get('symbol')==symbol:return dict(item)
    return dict(symbol=symbol,day=None,estimated_cny=None,status='unavailable',observed_at=None)


def _price(symbol,day,now):
    if ETF.exists():
        f=pd.read_parquet(ETF);row=f[(f.symbol==symbol)&(f.day==day)]
        if len(row)==1 and isinstance(row.iloc[0].observed_at,str) and datetime.fromisoformat(row.iloc[0].observed_at)<=now:
            return Decimal(str(row.iloc[0].close)),row.iloc[0].observed_at,str(ETF)
    market='1' if symbol.startswith('SH') else '0'
    rows,meta,path=_kline(market+'.'+symbol[2:],day,day,now)
    matching=[x for x in rows if x['day']==day]
    if len(matching)==1:return Decimal(str(matching[0]['close'])),meta['observed_at'],path
    return None,None,path


def _compute(day,now):
    days=_calendar()
    if day not in days:raise ValueError('signal day not in trading calendar')
    if day>now.date().isoformat() or (day==now.date().isoformat() and now<_at(now,day,15,0)):
        raise ValueError('signal day has not closed')
    base=reader.read_latest(now.isoformat(),through_day=day) or {}; errors=[];sources={};margin_rows=[]
    # Overseas: only sessions that have closed in their own time zone.
    old={x['index']:x for x in base.get('overseas',[])};overseas=[]
    for name,secid,zone,hour in GLOBAL:
        expected=_foreign_end(now,zone,hour,day);prior=old.get(name)
        if prior and prior.get('day','')>=expected:overseas.append(prior);continue
        start=(date.fromisoformat(expected)-timedelta(days=15)).isoformat();rows,meta,path=_kline(secid,start,expected,now);sources['global:'+name]=path
        rows=[r for r in rows if r['change_pct'] is not None]
        if rows:
            r=rows[-1];overseas.append(dict(index=name,day=r['day'],close=r['close'],change_pct=r['change_pct'],observed_at=meta['observed_at']))
        elif prior:overseas.append(prior);errors.append('global_unavailable:'+name)
        else:errors.append('global_unavailable:'+name)
    # Bank/technology: retain old row dates if current close cannot be obtained.
    oldbank={x['code']:x for x in base.get('bank_tech',[])};bank=[]
    bars=pd.read_parquet(BARS) if BARS.exists() else pd.DataFrame()
    for code,secid,name in INDEXES:
        v=bars[(bars.symbol==code)&(bars.day==day)] if len(bars) else pd.DataFrame()
        if len(v)==1 and isinstance(v.iloc[0].observed_at,str) and datetime.fromisoformat(v.iloc[0].observed_at)<=now:
            r=v.iloc[0];bank.append(dict(index=name,code=code,day=day,close=float(r.close),change_pct=(float(r.close)/float(r.prev_close)-1)*100,observed_at=r.observed_at));sources['index:'+code]=str(BARS);continue
        rows,meta,path=_kline(secid,day,day,now);sources['index:'+code]=path
        if rows and rows[-1]['day']==day and rows[-1]['change_pct'] is not None:
            r=rows[-1];bank.append(dict(index=name,code=code,day=day,close=r['close'],change_pct=r['change_pct'],observed_at=meta['observed_at']))
        elif code in oldbank:bank.append(oldbank[code]);errors.append('index_unavailable:'+code)
        else:errors.append('index_unavailable:'+code)
    # Market amount: prefer an already observed report for this day; otherwise
    # use the existing explicitly labelled active-stock aggregate.
    turnover=base.get('turnover',{})
    if turnover.get('day')!=day and ENV.exists():
        f=pd.read_parquet(ENV);v=f[f.date==day]
        if len(v)==1:
            r=v.iloc[0]; stamp=r.source_observed_at
            if isinstance(stamp,str) and datetime.fromisoformat(stamp)<=now and pd.notna(r.turnover_yuan):
                turnover=dict(day=day,amount_yuan=float(r.turnover_yuan),scope='沪深活跃股票样本求和，非已核交易所全市场',observed_at=stamp);sources['turnover']=str(ENV)
    if turnover.get('day')!=day:errors.append('turnover_current_day_unavailable')
    # Latest share day known to have reached its normal publication window.
    share_day=_eligible(days,day,now,'shares');flows=[]
    oldflows={s:_prior_estimate(base,s) for s in TICKERS}
    needed=[s for s in TICKERS if share_day and (oldflows[s].get('day') or '')<share_day]
    share_values={};prev_values={};share_inputs={}
    if needed:
        prev=days[days.index(share_day)-1]
        for target,store in ((share_day,share_values),(prev,prev_values)):
            f,history_time,history_path=_frame(target,now)
            if len(f):
                for r in f.to_dict('records'):
                    key=('SH' if r['ts_code'].endswith('.SH') else 'SZ')+r['ts_code'][:6]
                    if key in needed and pd.notna(r.get('fd_share')):
                        store[key]=(Decimal(str(r['fd_share'])),history_time,history_path)
            need_sse=[s for s in needed if s.startswith('SH') and s not in store]
            if need_sse:
                vals,meta,path=_sse_shares(target,now);sources['sse_shares:'+target]=path
                for sym in need_sse:
                    if sym[2:] in vals:store[sym]=(vals[sym[2:]],meta['observed_at'],path)
            if 'SZ159915' in needed and 'SZ159915' not in store:
                label='share-159915-'+target.replace('-','');params={'ts_code':'159915.SZ','trade_date':target.replace('-','')}
                try:frame,meta,path=_channel('etf_share_size',label,params,now)
                except Exception as exc:
                    frame=None;meta={'error_type':type(exc).__name__};path=None
                    errors.append('sz_shares_error:'+target+':'+type(exc).__name__)
                sources['sz_shares:'+target]=path
                if frame is not None:
                    x=frame[(frame.ts_code=='159915.SZ')&(frame.trade_date.astype(str)==target.replace('-',''))]
                    if len(x)==1:store['SZ159915']=(Decimal(str(x.iloc[0].total_share)),meta['observed_at'],path)
    for sym in TICKERS:
        if sym not in needed:flows.append(oldflows[sym]);continue
        if sym not in share_values or sym not in prev_values:
            flows.append(oldflows[sym]);errors.append('share_unavailable:'+sym);continue
        price,price_time,price_source=_price(sym,share_day,now);sources['etf_price:'+sym]=price_source
        if price is None:
            flows.append(oldflows[sym]);errors.append('share_price_unavailable:'+sym);continue
        value=(share_values[sym][0]-prev_values[sym][0])*Decimal(10000)*price
        share_inputs[sym]=dict(day=share_day,previous_day=prev,share_10000=str(share_values[sym][0]),
            previous_share_10000=str(prev_values[sym][0]),price_cny=str(price),
            share_source=share_values[sym][2],share_observed_at=share_values[sym][1],
            previous_share_source=prev_values[sym][2],previous_share_observed_at=prev_values[sym][1],
            price_source=price_source,price_observed_at=price_time)
        flows.append(dict(symbol=sym,day=share_day,estimated_cny=str(value),status='available',
                          observed_at=max(share_values[sym][1],prev_values[sym][1],price_time)))
    # Keep the latest common two-exchange day for the existing consumer, plus
    # separately retain each exchange's latest observed date in detail.
    history=_history(now,'2020-01-01',day);margin=history['margin'] if history is not None else pd.DataFrame()
    sz_day=_eligible(days,day,now,'sz_margin');sse_day=_eligible(days,day,now,'sse_margin')
    known=[]
    if len(margin):
        for r in margin.to_dict('records'):
            if r.get('exchange_id') in ('SSE','SZSE') and all(pd.notna(r.get(c)) for c in ('rzye','rqye','rzrqye')):
                stamp=r.get('observed_at');source=r.get('source')
                if not isinstance(stamp,str) or not stamp:stamp=history['available_at']
                if not isinstance(source,str) or not source:source=history['manifest_path']
                known.append(dict(exchange_id=r['exchange_id'],trade_date=str(r['trade_date']),rzye=float(r['rzye']),rqye=float(r['rqye']),rzrqye=float(r['rzrqye']),observed_at=stamp,source=source,published_at=None))
    for exchange,target in (('SSE',sse_day),('SZSE',sz_day)):
        if not target:continue
        key=target.replace('-','')
        if any(x['exchange_id']==exchange and x['trade_date']==key for x in known):continue
        if exchange=='SSE':
            row,meta,path=_sse_margin(target,now);sources['sse_margin:'+target]=path
            if row:known.append(row);margin_rows.append(row)
            else:errors.append('sse_margin_unavailable:'+target)
        else:
            try:frame,meta,path=_channel('margin','margin-'+key,{'trade_date':key},now)
            except Exception as exc:
                frame=None;meta={'error_type':type(exc).__name__};path=None
                errors.append('sz_margin_error:'+target+':'+type(exc).__name__)
            sources['sz_margin:'+target]=path
            if frame is not None:
                for r in frame.to_dict('records'):
                    if r.get('exchange_id') not in ('SSE','SZSE') or str(r.get('trade_date'))!=key:continue
                    try:
                        row=dict(exchange_id=r['exchange_id'],trade_date=key,rzye=float(r['rzye']),rqye=float(r['rqye']),rzrqye=float(r['rzrqye']),observed_at=meta['observed_at'],source=path,published_at=None)
                        if abs(row['rzye']+row['rqye']-row['rzrqye'])<=1:known.append(row);margin_rows.append(row)
                    except (TypeError,ValueError,KeyError):pass
            if not any(x['exchange_id']=='SZSE' and x['trade_date']==key for x in known):errors.append('sz_margin_unavailable:'+target)
    pairs={};conflicts=set()
    for r in known:
        key=(r['trade_date'],r['exchange_id']); prior=pairs.get(key[0],{}).get(key[1])
        if key in conflicts:continue
        if prior and any(abs(prior[c]-r[c])>1 for c in ('rzye','rqye','rzrqye')):
            pairs[key[0]].pop(key[1]);conflicts.add(key);errors.append('margin_conflict:'+':'.join(key))
        elif not prior:pairs.setdefault(key[0],{})[key[1]]=r
    common=sorted((d for d,v in pairs.items() if set(v)>={'SSE','SZSE'}),reverse=True)
    marginout={'day':None,'sse_yuan':None,'sse_observed_at':None,'szse':'缺失','nov6':'目标交易日融资融券数据未齐'}
    if common:
        chosen=common[0];a,b=pairs[chosen]['SSE'],pairs[chosen]['SZSE'];actual=chosen[:4]+'-'+chosen[4:6]+'-'+chosen[6:]
        marginout=dict(day=actual,sse_yuan=a['rzrqye'],sse_observed_at=a['observed_at'],
                       szse=f"{actual}深交所融资融券余额{b['rzrqye']:.0f}元",nov6='目标交易日融资融券数据未齐' if actual!=day else '目标交易日数据已取得')
    newest={e:max((d for d,values in pairs.items() if e in values),default=None) for e in ('SSE','SZSE')}
    compact=dict(schema='market-background-compact-v1',market_day=day,overseas=overseas,bank_tech=bank,turnover=turnover,
       etf_share_estimates=flows,etf_estimate_definition='份额较前一交易日增减×同日收盘价；仅资金代理，不识别买方；各项日期为实际来源日期。',
       margin=marginout,kpl_strength='后置，不用于实时盘中认法',published_at='首次发布时间未逐项取得；实际接收钟见各项及详情')
    return compact,dict(sources=sources,errors=errors,share_inputs=share_inputs,margin_rows=margin_rows,latest_margin_by_exchange=newest,reused_from=base.get('details_path'),
                        share_expected_day=share_day,source_clock='观察时间为实际取得，缺项保留原日期，不代表资金身份。')


def collect(day,*,archive_only=False):
    now=datetime.now(TZ)
    if archive_only:
        packet=reader.read_latest(now.isoformat(),through_day=day)
        return dict(status='archive_only',day=day,available_market_day=packet.get('market_day') if packet else None)
    compact,detail=_compute(day,now)
    start=datetime.now(TZ);folder=ROOT/start.date().isoformat()/'market_background'/('daily-'+start.strftime('%Y%m%dT%H%M%S%f%z'));folder.mkdir(parents=True,exist_ok=False)
    ready=datetime.now(TZ)+timedelta(seconds=5)
    detail.update(day=day,created_at=start.isoformat(),available_at=ready.isoformat())
    detail_path=folder/'detail.json';detail_path.write_text(json.dumps(detail,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    compact.update(details_path=str(detail_path),available_at=ready.isoformat())
    path=folder/'compact-daily.json';temporary=folder/'compact-daily.tmp';temporary.write_text(json.dumps(compact,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf8');temporary.replace(path)
    wait=(ready-datetime.now(TZ)).total_seconds()
    if wait>0:time.sleep(wait)
    else:raise RuntimeError('publication exceeded availability bound')
    from .daily_table import build as build_daily_table
    table=build_daily_table(through_day=day)
    return dict(status='partial' if detail['errors'] else 'ok',day=day,path=str(path),available_at=ready.isoformat(),
                daily_table=table['path'],daily_table_available_at=table['available_at'],errors=detail['errors'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--day',required=True);p.add_argument('--archive-only',action='store_true');a=p.parse_args()
    print(json.dumps(collect(a.day,archive_only=a.archive_only),ensure_ascii=False))
