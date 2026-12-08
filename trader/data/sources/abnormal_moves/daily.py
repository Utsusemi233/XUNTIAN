"""Update only the requested scenario scope, using existing response archives."""
from datetime import datetime,timezone,timedelta
from pathlib import Path
import gzip,json
import pandas as pd

from . import adapter
from .capture_benchmarks import capture as capture_benchmarks
from .capture_exchange_events import calendar_days,capture_sse,capture_szse_range
from .event_history import read_events
from ..local_minutes.daily_history import FORWARD

TZ=timezone(timedelta(hours=8))


def _board(symbol):
    benchmark=adapter.benchmark_for(symbol)
    return 'sse_star' if benchmark=='SH000688' else 'sse_main' if symbol.startswith('SH') and benchmark else 'szse' if symbol.startswith('SZ') and benchmark else None


def _published(day,cutoff):
    return {r['symbol']:(packet,r) for _,_,packet in adapter._packets(day,pd.Timestamp(cutoff)) for r in packet['rows']}


def _old_indices(packet,benchmark,days):
    values={};formed=pd.Timestamp(packet['formed_at'])
    for source in packet.get('benchmark_sources',[]):
        if source.get('symbol')!=benchmark:continue
        path=Path(source['path'])
        if not path.exists() or pd.Timestamp(path.stat().st_mtime,unit='s',tz='UTC')>formed:return None
        raw=json.loads(path.read_text('utf8'))
        for cells in raw.get('rows',[]):
            row=dict(zip(raw['fields'],cells));day=row.get('date')
            if day in days:
                stamp=pd.Timestamp(source['received_at'])
                if day not in values or stamp>=values[day][1]:values[day]=(float(row['close']),stamp)
    return {day:v[0] for day,v in values.items()}


def _forward_values(symbol,days,cutoff):
    values={}
    for path in FORWARD.glob('*.json.gz'):
        if path.name[:10] not in days:continue
        with gzip.open(path,'rt',encoding='utf8') as f:raw=json.load(f)
        stamp=pd.Timestamp(raw['observed_at']);day=raw['day']
        if not raw.get('session') or stamp<pd.Timestamp(day+'T15:00:00+08:00'):continue
        if stamp>cutoff or (day in values and stamp<=values[day][0]):continue
        q=raw.get('quotes',{}).get(symbol,{})
        values[day]=(stamp,tuple(q.get(k) for k in ('close','prev_close','seasoned'))+(bool(q.get('volume')),str(q.get('source_time',''))[:8]))
    return {day:v[1] for day,v in values.items()}


def _changed(symbol,packet,row,days,indices,events,cutoff):
    benchmark=adapter.benchmark_for(symbol)
    if not benchmark:return False
    board=_board(symbol)
    complete=events['coverage'][board]['complete']
    if complete!=(row.get('official_reset_history_status')=='complete_published_range'):return True
    clean=lambda e:{k:v for k,v in e.items() if k!='source'}
    old=[clean(e) for e in row.get('published_events',[])]
    new=[clean(e) for e in events['events'] if e['symbol']==symbol]
    if sorted(map(lambda e:json.dumps(e,sort_keys=True),old))!=sorted(map(lambda e:json.dumps(e,sort_keys=True),new)):return True
    current={day:v[0] for (code,day),v in indices.items() if code==benchmark and day in days}
    if _old_indices(packet,benchmark,days)!=current:return True
    formed=pd.Timestamp(packet['formed_at'])
    for source in row.get('stock_sources',[]):
        path=Path(source['path'])
        if path.exists() and pd.Timestamp(path.stat().st_mtime,unit='s',tz='UTC')>formed:return True
    resume=adapter.HERE/'resumptions.json'
    if resume.exists() and pd.Timestamp(resume.stat().st_mtime,unit='s',tz='UTC')>formed:
        latest=next((r.get('resumed_on') for r in json.loads(resume.read_text('utf8')) if r['symbol']==symbol and r['resumed_on']<=days[-1] and pd.Timestamp(r['observed_at'])<=cutoff),None)
        if latest!=(row.get('resumption') or {}).get('resumed_on'):return True
    if any(p.name[:10] in days and pd.Timestamp(p.stat().st_mtime,unit='s',tz='UTC')>formed for p in FORWARD.glob('*.json.gz')):
        if _forward_values(symbol,days,pd.Timestamp(packet['as_of']))!=_forward_values(symbol,days,cutoff):return True
    return False


def update(symbols,market_day,*,archive_only=False):
    wanted=sorted(set(symbols));now=datetime.now(TZ)
    if market_day>now.date().isoformat() or now<datetime.fromisoformat(market_day+'T15:00:00+08:00'):
        return dict(status='signal_not_closed',market_day=market_day,requested=wanted)
    if not wanted:return dict(status='no_requested_symbols',market_day=market_day,requested=[])
    calendar=calendar_days();end=calendar.index(market_day)
    days=calendar[max(0,end-30):end+1];event_days=days[-30:]
    indices,_=adapter._benchmarks(pd.Timestamp(now));events=read_events(event_days,pd.Timestamp(now));jobs=[]
    benchmarks=adapter.required_live_benchmarks(wanted)
    ranges={}
    for code in benchmarks:
        missing=[d for d in days if (code,d) not in indices]
        if missing:ranges.setdefault((missing[0],missing[-1]),[]).append(code)
    for span,codes in ranges.items():
        jobs.append(('benchmarks:'+','.join(codes),lambda s=span,c=codes:capture_benchmarks(*s,symbols=c)))
    for board in sorted({_board(s) for s in wanted}-{None}):
        covered=set(events['coverage'][board].get('covered_days',[]));absent=[d for d in event_days if d not in covered]
        if not absent:continue
        if board=='szse':jobs.append((board,lambda a=absent:capture_szse_range(a[0],a[-1])))
        else:
            count=len([d for d in event_days if d>=absent[0]])
            jobs.append((board,lambda b=board,n=count:capture_sse('star' if b=='sse_star' else 'main',market_day,n)))
    captured={}
    if not archive_only:
        for name,call in jobs:
            try:captured[name]=call()
            except Exception as exc:captured[name]=dict(status='failed',error_type=type(exc).__name__)
    now=datetime.now(TZ);cutoff=pd.Timestamp(now)
    indices,_=adapter._benchmarks(cutoff);events=read_events(event_days,cutoff);published=_published(market_day,now)
    missing=[s for s in wanted if s not in published]
    changed=[s for s in wanted if s in published and _changed(s,*published[s],days,indices,events,cutoff)]
    selected=sorted(set(missing+changed));result=None
    if selected:result=adapter.publish_requested(selected,market_day,refresh=True)
    return dict(status='updated' if selected else 'reused',market_day=market_day,requested=wanted,
        missing=missing,changed=changed,published=selected,reused=[s for s in wanted if s not in selected],
        capture=captured,publication=result,archive_only=archive_only)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--day',required=True)
    parser.add_argument('--symbols',nargs='*',default=[]);parser.add_argument('--archive-only',action='store_true');args=parser.parse_args()
    try:result=update(args.symbols,args.day,archive_only=args.archive_only)
    except Exception as exc:result=dict(status='source_update_failed',error_type=type(exc).__name__,error=str(exc))
    print(json.dumps(result,ensure_ascii=False))
