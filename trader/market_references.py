"""A/B shared closed-session support, resistance and calendar context."""
from datetime import date,datetime,timedelta
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
import json
import re
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
LEVELS=('high20','low20','high60','low60','high_ytd','low_ytd','ma20','ma60','ma250','box_high','box_low','support','resistance')

def import_calendar(source=None,destination=None):
    source=Path(source) if source else ROOT/'带教/时间节奏表_2026.jsonl'
    destination=Path(destination) if destination else ROOT/'data/calendar/2026.json'
    base=json.loads(destination.read_text('utf8'));events=base['events']
    def key(row):
        name=row['name'];url=row['source'];kind=name
        if 'stats.gov.cn' in url:
            if re.search('CPI|PPI',name):kind='NBS-CPI-PPI'
            elif 'PMI' in name or '采购经理' in name:kind='NBS-PMI'
            elif '国民经济运行' in name or 'GDP' in name:kind='NBS-macro'
            elif re.search('工业.*利润|工业经济效益',name):kind='NBS-profit'
        if 'FOMC' in name:kind='FOMC'
        return row['day'],row.get('time'),kind
    known={key(row) for row in events}
    for line in source.read_text('utf8').splitlines():
        if not line.strip():continue
        day=json.loads(line)
        for event in day.get('日程',[]):
            if not event.get('可用自') or not event.get('来源'):continue
            row=dict(day=day['date'],name=event['事项'],time=event.get('北京时间') or '未定',announced_at=event['可用自'],source=event['来源'],status=event.get('状态','预定'))
            if row['status']=='日历预估':row['name']+='（日历预估，非确定日）'
            if key(row) not in known:events.append(row);known.add(key(row))
    base.update(events=sorted(events,key=lambda e:(e['day'],e.get('time',''))),c_source=str(source))
    temporary=destination.with_suffix('.tmp');temporary.write_text(json.dumps(base,ensure_ascii=False,indent=2),'utf8');temporary.replace(destination)
    return len(events)

def bundle_frame(bundle,t,symbol):
    j=bundle['symbols'].index(symbol);data=bundle['data'];factor=data['factor'][t,j]
    first=min(max(0,t-259),next((i for i,d in enumerate(bundle['days']) if d[:4]==bundle['days'][t][:4]),t))
    f=pd.DataFrame({'day':bundle['days'][first:t+1]})
    for field in ('open','high','low','close','upper','lower','amount'):
        f[field]=data[field][first:t+1,j]/factor if field!='amount' else data[field][first:t+1,j]
    return f

def reference_curves(frame,previous_frame=None,*,timestamp_basis='end'):
    if frame.empty:return {},{}
    f=frame.sort_values('timestamp').copy()
    if timestamp_basis=='start':
        clock=f.timestamp.dt.strftime('%H:%M');continuous=clock.between('09:30','11:29')|clock.between('13:00','14:56')
        f=f[continuous|clock.eq('09:25')].copy()
        f.loc[continuous[f.index],'timestamp']+=pd.to_timedelta(f.loc[continuous[f.index]].get('interval_minutes',pd.Series(1,index=f.index)),unit='m')
    elif timestamp_basis!='end':raise ValueError('Minute timestamps must be explicitly start or end')
    if f.empty:return {},{}
    first=f.iloc[0];amount=f.amount_yuan.cumsum()
    curve={stamp.strftime('%H:%M'):float(value) for stamp,value in zip(f.timestamp,amount)}
    auction=dict(clock=first.timestamp.strftime('%H:%M'),price=float(first.open),amount_yuan=float(first.amount_yuan),
                 interval_minutes=int(first.get('interval_minutes',1)),label='原生竞价' if first.timestamp.strftime('%H:%M')=='09:25' else '开盘代理')
    auction['previous_ratio']=None
    if previous_frame is not None and not previous_frame.empty:
        prior=previous_frame.sort_values('timestamp').iloc[0]
        if prior.timestamp.strftime('%H:%M')==auction['clock'] and int(prior.get('interval_minutes',1))==auction['interval_minutes'] and prior.amount_yuan>0:
            auction['previous_ratio']=float(first.amount_yuan/prior.amount_yuan)
    return curve,auction

def number(value):
    return round(float(value),2) if value is not None and np.isfinite(value) else None

def profile(frame,day,*,symbol,name='',benchmark=None):
    """Rows must be in signal-day comparable prices; no rows after day enter."""
    f=frame.loc[frame.day.le(day)].sort_values('day').copy()
    f=f[np.isfinite(f[['high','low','close']]).all(axis=1)&f.close.gt(0)]
    if f.empty or f.iloc[-1].day!=day:return dict(status='缺信号日原生价格',constants={})
    close=float(f.iloc[-1].close);y=f[f.day.str[:4].eq(day[:4])];values={}
    for suffix,g in [('20',f.tail(20)),('60',f.tail(60)),('_ytd',y)]:
        values['high'+suffix]=number(g.high.max()) if len(g) else None
        values['low'+suffix]=number(g.low.min()) if len(g) else None
    for n in (20,60,250):values['ma'+str(n)]=number(f.tail(n).close.mean()) if len(f)>=n else None
    values.update(box_high=values['high20'],box_low=values['low20'])
    tail=f.tail(61).reset_index(drop=True);gaps=[]
    for i in range(1,len(tail)):
        a,b=tail.iloc[i-1],tail.iloc[i];later=tail.iloc[i:]
        if b.low>a.high and later.low.min()>a.high:gaps.append([number(a.high),number(later.low.min()),'上',b.day])
        if b.high<a.low and later.high.max()<a.low:gaps.append([number(later.high.max()),number(a.low),'下',b.day])
    g=f.tail(60);bands=[]
    if 'amount' in g and g.amount.notna().any() and float(g.high.max())>float(g.low.min()):
        weights,edges=np.histogram((g.high+g.low+g.close)/3,bins=np.linspace(g.low.min(),g.high.max(),13),weights=g.amount.fillna(0))
        bands=[[number(edges[i]),number(edges[i+1])] for i in np.argsort(weights)[::-1][:2] if weights[i]>0]
    levels=[v for v in values.values() if v is not None]+[v for row in gaps for v in row[:2]]+[v for row in bands for v in row]
    values['support']=max((v for v in levels if v<close),default=None)
    values['resistance']=min((v for v in levels if v>close),default=None)
    if day>='2026-11-12':
        for n in (5,10):values['ma'+str(n)]=number(f.tail(n).close.mean()) if len(f)>=n else None
    tick=lambda x:float(Decimal(str(x)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP))
    stock=symbol.startswith(('SH60','SH68','SZ00','SZ30','BJ'))
    upper=f.iloc[-1].get('upper');lower=f.iloc[-1].get('lower');rate=None
    if upper is not None and lower is not None and np.isfinite([upper,lower]).all() and upper>lower>0:
        observed=(upper-lower)/(upper+lower);rate=min((.05,.1,.2,.3),key=lambda r:abs(r-observed))
        if abs(rate-observed)>.003:rate=None
    limits=[tick(close*(1+rate)),tick(close*(1-rate))] if stock and len(f)>=5 and rate is not None else [None,None]
    regulatory=[]
    if stock and benchmark is not None and 'ST' not in name.upper():
        b=benchmark.loc[benchmark.day.le(day)].set_index('day')
        for length,up,down in ((3,30 if rate==.2 else 20,-30 if rate==.2 else -20),(10,100,-50),(30,200,-70)):
            p=f.tail(length+1)
            if len(p)!=length+1 or not set(p.day)<=set(b.index):regulatory.append([length,None,None]);continue
            dev=(float(p.iloc[-1].close/p.iloc[0].close)-float(b.loc[p.iloc[-1].day,'close']/b.loc[p.iloc[0].day,'close']))*100
            regulatory.append([length,number(up-dev),number(dev-down)])
    return dict(status='已收盘',symbol=symbol,day=day,close=number(close),constants=values,
        distances_pct={k:number((v/close-1)*100) if v is not None else None for k,v in values.items()},
        gaps=gaps,bands=bands,regulatory=regulatory,next_limits=limits,
        basis='统一信号日复权尺度；箱体=20日极值；密集区=60日日线典型价按成交额分12箱前2带，非真实筹码；异动为未按公告重置的价格诊断，官方剩余距离缺；次日涨跌停为正常上市状态昨收理论价，除权/特殊状态另核')

def compact_profiles(profiles):
    # Exactly three rows per instrument, with column definitions shared once.
    columns=LEVELS+('ma5','ma10') if any('ma5' in p['constants'] for p in profiles.values()) else LEVELS
    return dict(一='代码,收盘;level列：前6项为[价,距收盘%]，其余为价；不足期数空',level列=list(columns),
        二='60日未补缺口[下,上,方向];60日成交密集带[下,上]',
        三='未重置异动诊断[窗日,上距pp,下距pp];次日理论涨跌停[上,下]',
        口径='信号日复权尺度；箱=20日极值；密集=日线典型价按成交额12箱前2带，非筹码；异动未按公告重置，非官方余量；涨跌停依当日板幅推次日正常状态理论价，除权/状态变化另核',
        行={s:[[p.get('close'),*[([p['constants'].get(k),p.get('distances_pct',{}).get(k)] if k in LEVELS[:6] else p['constants'].get(k)) for k in columns]],
              [[row[:3] for row in p.get('gaps',[])],p.get('bands',[])],[p.get('regulatory',[]),p.get('next_limits',[None,None])]] for s,p in profiles.items()})

def time_context(day,calendar,decision_at,events_path=None):
    d=date.fromisoformat(day);calendar=sorted(set(calendar));i=calendar.index(day)
    previous=date.fromisoformat(calendar[i-1]) if i else None
    following=date.fromisoformat(calendar[i+1]) if i+1<len(calendar) else None
    # Holiday clusters require a weekday closure, not an ordinary weekend.
    breaks=[]
    for j in range(1,len(calendar)):
        a=date.fromisoformat(calendar[j-1]);b=date.fromisoformat(calendar[j])
        if (b-a).days>1 and any((a+timedelta(days=n)).weekday()<5 for n in range(1,(b-a).days)):breaks.append(j)
    before=min((j-i for j in breaks if j>i),default=None)
    after=min((i-j+1 for j in breaks if j<=i),default=None)
    path=Path(events_path) if events_path else ROOT/'data/calendar/2026.json';events=[]
    if path.exists():
        source=json.loads(path.read_text('utf8'))
        for r in source['events']:
            if r['announced_at']<=decision_at and day<=r['day']<=(d+timedelta(days=3)).isoformat():events.append([r['day'],r['name'],r.get('time','未定')])
    return dict(日期=day,星期='一二三四五六日'[d.weekday()],节前第几交易日=before if before is not None and before<=5 else None,
        节后第几交易日=after if after is not None and after<=5 else None,月末=bool(following and following.month!=d.month),
        季末=bool(following and (following.year,(following.month-1)//3)!=(d.year,(d.month-1)//3)),
        未来三天已公开日程=events,日程口径='仅日期和事前公告，不含结果；未收录或未公开会议为缺')
