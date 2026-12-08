"""Archive KPL research data; the optional QR session is kept outside data files."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
SNAPSHOTS = HERE.parent / 'daily_snapshots'
TZ = timezone(timedelta(hours=8))
UA = 'lhb/5.12.3 (com.kaipanla.www; build:0; iOS 16.7.2) Alamofire/5.12.3'
COMMON = {'PhoneOSNew': '1', 'VerSion': '6.2.20.2', 'apiv': 'w47', 'Red': '0'}


def spec(kind, day, offset=0):
    history = 'https://apphis.longhuvip.com/w1/api/index.php'
    live = 'https://apphwhq.longhuvip.com/w1/api/index.php'
    query = {
        'sector': (history, {'a':'RealRankingInfo','c':'ZhiShuRanking','Date':day,'Index':str(offset),'Order':'1','PhoneOSNew':'1','Type':'5','VerSion':'5.20.0.2','ZSType':'7','apiv':'w41','st':'60','RStart':'0925','REnd':'1500'}),
        'sector_live': ('https://apphq.longhuvip.com/w1/api/index.php',{'a':'RealRankingInfo','c':'ZhiShuRanking','Index':str(offset),'Order':'1','PhoneOSNew':'2','Type':'1','VerSion':'5.12.0.3','ZSType':'7','apiv':'w34','st':'80'}),
        'reason': (history, dict(COMMON,a='GetPlateInfo_w38',c='HisLimitResumption',Date=day,Index=str(offset),st='100')),
        'money': (history, dict(COMMON,a='GetMoneyDetail',c='Emotion',Day=day)),
        'sentiment_history': (history, dict(COMMON,a='ChangeStatistics',c='HisHomeDingPan',Index='0',st='100')),
        'break_history': (history, dict(COMMON,a='ZhangTingPoBan',c='HisHomeDingPan')),
        'volume_history': (history, dict(COMMON,a='MarketSCLNKLine',c='HisHomeDingPan',Type='0')),
        'sentiment_now': (live, dict(COMMON,a='MoodNumCount',c='MarketMood')),
        'ladder_now': (live, dict(COMMON,a='GetZhangTingTianTi_W47',c='FuPanLa')),
        'yesterday_limit': (live, dict(COMMON,a='GetTrendIncremental',c='ZhiShuL2Data',StockID='801900',Day='')),
        'yesterday_streak': (live, dict(COMMON,a='GetTrendIncremental',c='ZhiShuL2Data',StockID='801902',Day='')),
        'yesterday_broken': (live, dict(COMMON,a='GetTrendIncremental',c='ZhiShuL2Data',StockID='801903',Day='')),
        'hot_topics': (live, dict(COMMON,a='GetFengKListBest',c='StockFengKData',Time='')),
        'tomorrow_topics': ('https://applhb.longhuvip.com/w1/api/index.php',dict(COMMON,a='InfoList',c='Topic',Index='0',st='10')),
        'news': ('https://apparticle.longhuvip.com/w1/api/index.php',dict(COMMON,a='GetList',c='PCNewsFlash',Index='0',st='20',Date='',Type='0')),
    }
    return query[kind]


def fetch(url, params, timeout=15):
    # The documented client sends POST with parameters on the URL, not POST body.
    req=Request(url+'?'+urlencode(params),data=b'',method='POST',headers={'User-Agent':UA,'Accept':'application/json'})
    with urlopen(req, timeout=timeout) as response:
        return response.status, response.read()


def capture(day, kinds):
    date.fromisoformat(day)
    now=datetime.now(TZ)
    if day > now.date().isoformat():raise ValueError('日期不能晚于取得日期')
    only_today={'sector_live','sentiment_now','ladder_now','yesterday_limit','yesterday_streak','yesterday_broken','hot_topics','tomorrow_topics','news'}
    if day!=now.date().isoformat() and only_today.intersection(kinds):
        raise ValueError('实时接口只能存入取得当天，不得回填历史')
    run=SNAPSHOTS/day/'kpl'/now.strftime('%Y%m%dT%H%M%S%f%z')
    run.mkdir(parents=True,exist_ok=False)
    manifest={'requested_day':day,'captured_at':now.isoformat(),'source':'开盘啦接口；采集适配器为本项目实现','entries':[],'historical_clock':'observed_at是本次取得时间，不是历史时点可得证明'}
    sectors=[]
    for kind in kinds:
        offsets=range(0,360,60) if kind=='sector' else range(0,400,80) if kind=='sector_live' else range(0,500,100) if kind=='reason' else (0,)
        completed=False
        for offset in offsets:
            url,params=spec(kind,day,offset)
            entry={'kind':kind,'offset':offset,'source_url':url,'request_params':params,'requested_at':datetime.now(TZ).isoformat()}
            try:
                if kind=='hot_topics':
                    try:
                        from .login import fetch_hot_topics, MOBILE_HEADERS
                    except ImportError:
                        from login import fetch_hot_topics, MOBILE_HEADERS
                    entry['client_profile']='mobile'
                    entry['user_agent']=MOBILE_HEADERS['User-Agent']
                    entry['authentication']='Owner扫码授权；凭据不归档'
                    body=json.dumps(fetch_hot_topics(params),ensure_ascii=False).encode('utf-8')
                    status=200
                else:
                    status,body=fetch(url,params)
                entry['observed_at']=datetime.now(TZ).isoformat()
                entry['http_status']=status
                raw_name=f'{kind}_{offset:03d}.json';(run/raw_name).write_bytes(body)
                entry['raw_file']=raw_name;entry['sha256']=hashlib.sha256(body).hexdigest()
                data=json.loads(body.decode('utf-8-sig'))
                entry['errcode']=data.get('errcode');entry['response_keys']=list(data)
                text=json.dumps(data,ensure_ascii=False)
                if any(s in text for s in ('请登录','需要登录','登录后','未登录','登录状态失效','login required')):
                    entry['status']='login_required';manifest['entries'].append(entry);break
                if str(data.get('errcode','0')) not in ('0','None'):
                    entry['status']='upstream_error';manifest['entries'].append(entry);break
                rows=data.get('list',[])
                if kind in ('sector','sector_live'):
                    server_days=data.get('Day')
                    entry['server_days']=server_days
                    if not ((isinstance(server_days,list) and day in server_days) or server_days==day):
                        entry['status']='day_unverified';manifest['entries'].append(entry);break
                    if not isinstance(rows,list):
                        entry['status']='unexpected_schema';manifest['entries'].append(entry);break
                    entry['row_count']=len(rows)
                    for row in rows:
                        if not isinstance(row,list) or len(row)<7:
                            raise ValueError('sector row schema mismatch')
                        sectors.append({'day':day,'response_position':len(sectors)+1,'code':str(row[0]),'name':row[1],
                                        'strength':row[2],'turnover':row[5],'net_amount':row[6],
                                        'observed_at':entry['observed_at']})
                    entry['status']='ok' if rows else 'empty'
                    manifest['entries'].append(entry)
                    if len(rows)<int(params['st']):completed=bool(sectors);break
                elif kind=='reason':
                    entry['row_count']=len(rows) if isinstance(rows,list) else None
                    entry['response_date']=data.get('date')
                    if entry['response_date']!=day:
                        entry['status']='day_unverified';manifest['entries'].append(entry);break
                    entry['status']='ok' if rows else 'empty'
                    manifest['entries'].append(entry)
                    if not isinstance(rows,list) or len(rows)<100:completed=True;break
                else:
                    entry['status']='ok' if any(v for k,v in data.items() if k not in ('errcode','ttag')) else 'empty'
                    if kind=='hot_topics':
                        entry['row_count']=len(data.get('list') or data.get('List') or [])
                        entry['response_date']=data.get('Day')
                        entry['status']=('day_unverified' if data.get('Day')!=day else
                                         'ok' if entry['row_count'] else 'empty')
                    manifest['entries'].append(entry);completed=True;break
            except (HTTPError,URLError,TimeoutError,OSError,ValueError,json.JSONDecodeError) as exc:
                entry.update(status='request_or_parse_error',error_type=type(exc).__name__,observed_at=datetime.now(TZ).isoformat())
                manifest['entries'].append(entry);break
        if kind in ('sector','sector_live','reason'):
            manifest.setdefault('pagination_complete',{})[kind]=completed
    if sectors:
        with (run/'sector_strength.csv').open('w',encoding='utf-8-sig',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(sectors[0]));writer.writeheader();writer.writerows(sectors)
    manifest['available_at']=datetime.now(TZ).isoformat()
    (run/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return {'run':str(run),'sector_rows':len(sectors),'pagination_complete':manifest.get('pagination_complete',{}),
            'entries':[{'kind':x['kind'],'offset':x['offset'],'status':x['status'],'row_count':x.get('row_count')} for x in manifest['entries']]}


def read_sectors(day, as_of=None, mode='forward'):
    """Read complete sectors; historical reconstruction retains actual retrieval time."""
    if mode not in ('forward','historical-reconstruction'):raise ValueError('unsupported mode')
    if mode=='historical-reconstruction' and as_of:raise ValueError('历史重建模式不使用前向截止时间')
    cutoff=datetime.fromisoformat(as_of) if as_of else datetime.now(TZ)
    if cutoff.tzinfo is None:raise ValueError('as_of必须包含时区')
    root=SNAPSHOTS/day/'kpl'
    if not root.exists():return None
    for manifest_path in sorted(root.glob('*/manifest.json'),reverse=True):
        packet=json.loads(manifest_path.read_text(encoding='utf-8'))
        sector_entries=[x for x in packet['entries'] if x['kind'] in ('sector','sector_live')]
        if not any(packet.get('pagination_complete',{}).get(k) for k in ('sector','sector_live')) or not sector_entries:continue
        ready=max([x['observed_at'] for x in sector_entries]+[packet.get('available_at','')])
        if mode=='forward' and datetime.fromisoformat(ready)>cutoff:continue
        csvpath=manifest_path.parent/'sector_strength.csv'
        if not csvpath.exists():continue
        with csvpath.open(encoding='utf-8-sig',newline='') as f:rows=list(csv.DictReader(f))
        for row in rows:
            row['response_position']=int(row['response_position'])
            for key in ('strength','turnover','net_amount'):row[key]=float(row[key])
        return {'day':day,'mode':mode,'available_at':ready,
                'source_path':str(csvpath),'ordering':'接口原顺序，未保证按强度降序','rows':rows}
    return None


def read_snapshot(day,kind,as_of=None):
    """Read the most recent available raw capture; callers inspect item-level dates."""
    cutoff=datetime.fromisoformat(as_of) if as_of else datetime.now(TZ)
    if cutoff.tzinfo is None:raise ValueError('as_of必须包含时区')
    root=SNAPSHOTS/day/'kpl'
    if not root.exists():return None
    for manifest_path in sorted(root.glob('*/manifest.json'),reverse=True):
        packet=json.loads(manifest_path.read_text(encoding='utf-8'))
        entries=[x for x in packet['entries'] if x['kind']==kind and x.get('status')=='ok']
        if not entries:continue
        ready=max([x['observed_at'] for x in entries]+[packet.get('available_at','')])
        if datetime.fromisoformat(ready)>cutoff:continue
        if kind in ('sector','sector_live','reason') and not packet.get('pagination_complete',{}).get(kind):continue
        items=[json.loads((manifest_path.parent/x['raw_file']).read_text(encoding='utf-8-sig')) for x in entries]
        return {'day':day,'kind':kind,'available_at':ready,
                'source_path':str(manifest_path),'pages':items}
    return None


def main():
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='command',required=True)
    c=sub.add_parser('collect');c.add_argument('--day',required=True);c.add_argument('--kinds',nargs='+',required=True,
        choices=['sector','sector_live','reason','money','sentiment_history','break_history','volume_history','sentiment_now','ladder_now','yesterday_limit','yesterday_streak','yesterday_broken','hot_topics','tomorrow_topics','news'])
    v=sub.add_parser('read-sector');v.add_argument('--day',required=True);v.add_argument('--as-of');v.add_argument('--mode',choices=['forward','historical-reconstruction'],default='forward')
    raw=sub.add_parser('read-snapshot');raw.add_argument('--day',required=True);raw.add_argument('--kind',required=True);raw.add_argument('--as-of')
    args=parser.parse_args()
    result=(capture(args.day,args.kinds) if args.command=='collect' else
            read_sectors(args.day,args.as_of,args.mode) if args.command=='read-sector' else
            read_snapshot(args.day,args.kind,args.as_of))
    print(json.dumps(result,ensure_ascii=False))
    if args.command=='collect' and (any(x['status'] in ('login_required','upstream_error','request_or_parse_error','unexpected_schema','day_unverified') for x in result['entries']) or any(not ok for ok in result['pagination_complete'].values())):
        sys.exit(1)


if __name__=='__main__':main()
