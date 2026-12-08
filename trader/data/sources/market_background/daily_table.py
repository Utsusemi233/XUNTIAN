"""One A-share session per row, using the existing background captures."""
from __future__ import annotations

from datetime import date,datetime,timedelta
from decimal import Decimal
import json
from pathlib import Path
import time

import pandas as pd

from .history import CAL,OUT,TZ
from .capture_mx import ROOT
from . import reader

CODES=('510300.SH','510050.SH','510500.SH','588000.SH','588200.SH','588170.SH','159915.SZ')
GLOBAL_NAMES={'纳斯达克':'nasdaq','费城半导体指数':'semiconductor','韩国综合指数':'kospi'}


def _later(*values):
    clocks=[datetime.fromisoformat(str(v)) for v in values if isinstance(v,str) and v]
    return max(clocks).isoformat() if clocks else None


def build(as_of=None,through_day=None):
    """Materialize a version from saved history and published daily packets."""
    cutoff=reader._clock(as_of) if as_of else datetime.now(TZ)
    calendar=[d for d in CAL.read_text(encoding='utf-8-sig').splitlines()
              if '2020-01-01'<=d<=min(through_day or cutoff.date().isoformat(),cutoff.date().isoformat())]
    if not calendar:raise ValueError('No completed domestic session')
    history=reader.read_history(cutoff,calendar[0],calendar[-1])
    if history is None:raise ValueError('Background history not yet locally available')
    manifest=json.loads(Path(history['manifest_path']).read_text(encoding='utf8'))
    base_ready=manifest['available_at']
    daily={d:dict(day=d) for d in calendar}
    flows={}
    for r in history['etf_flows'].to_dict('records'):
        day=str(r['trade_date']);day=day[:4]+'-'+day[4:6]+'-'+day[6:]
        key=(r['ts_code'],day)
        if key[0] not in CODES or day not in daily:continue
        flows[key]=dict(change=r.get('share_change_units'),estimate=r.get('estimated_net_subscriptions_cny'),
                        status=r.get('status'),available_at=_later(base_ready,r.get('share_observed_at'),r.get('price_observed_at')))
    globals_by_name={}
    for name,frame in history['overseas'].items():
        f=frame[['day','close']].copy().sort_values('day');f['close']=pd.to_numeric(f.close,errors='coerce')
        f['change_pct']=f.close.pct_change(fill_method=None)*100
        globals_by_name[name]={r.day:dict(close=r.close,change_pct=r.change_pct,available_at=base_ready)
                               for r in f.itertuples(index=False) if pd.notna(r.close)}
    packets=[];margin_times={}
    for path in ROOT.glob('*/market_background/daily-*/compact-daily.json'):
        packet=json.loads(path.read_text(encoding='utf8'))
        if reader._clock(packet['available_at'])>cutoff:continue
        detail_path=Path(packet['details_path']);detail=json.loads(detail_path.read_text(encoding='utf8'))
        packets.append((packet,detail,str(path)))
        for r in detail.get('margin_rows',[]):
            k=(str(r['trade_date']),r['exchange_id'])
            old=margin_times.get(k);stamp=detail['available_at']
            if old is None or reader._clock(stamp)<reader._clock(old):margin_times[k]=stamp
    for packet,detail,path in sorted(packets,key=lambda p:p[0]['available_at']):
        ready=packet['available_at']
        for r in packet.get('overseas',[]):
            name=GLOBAL_NAMES.get(r.get('index'));day=r.get('day')
            if name and day and day not in globals_by_name[name]:
                globals_by_name[name][day]=dict(close=float(r['close']),change_pct=r.get('change_pct'),available_at=ready)
        for symbol,info in detail.get('share_inputs',{}).items():
            code=symbol[2:]+'.'+symbol[:2];day=info['day'];key=(code,day)
            if code not in CODES or day not in daily:continue
            delta=(Decimal(info['share_10000'])-Decimal(info['previous_share_10000']))*Decimal(10000)
            candidate=dict(change=float(delta),estimate=float(delta*Decimal(info['price_cny'])),status='available',available_at=ready)
            if key not in flows or flows[key]['status']!='available':flows[key]=candidate
    for code in CODES:
        prefix='etf_'+code[:6]
        for (symbol,day),r in flows.items():
            if symbol!=code:continue
            daily[day][prefix+'_share_change']=r['change']
            daily[day][prefix+'_estimated_cny']=r['estimate']
            daily[day][prefix+'_status']=r['status']
            daily[day][prefix+'_available_at']=r['available_at']
    for r in history['bank_tech'].itertuples(index=False):
        if r.day not in daily:continue
        prefix={'SZ399986':'bank','SH000993':'technology'}.get(r.symbol)
        if prefix:
            daily[r.day][prefix+'_close']=r.close;daily[r.day][prefix+'_change_pct']=r.return_pct
            daily[r.day][prefix+'_available_at']=_later(base_ready,r.observed_at)
    for r in history['margin'].to_dict('records'):
        day=str(r['trade_date']);day=day[:4]+'-'+day[4:6]+'-'+day[6:];exchange=r.get('exchange_id')
        if day not in daily or exchange not in ('SSE','SZSE'):continue
        prefix='margin_'+exchange.lower();daily[day][prefix+'_yuan']=r.get('rzrqye')
        daily[day][prefix+'_available_at']=_later(base_ready,r.get('observed_at'),margin_times.get((str(r['trade_date']),exchange)))
    for name,series in globals_by_name.items():
        ordered=sorted(series);j=0;selected=None
        for day in calendar:
            # US close for the domestic session is the previous US date at 21:05.
            ceiling=(date.fromisoformat(day)-timedelta(days=1)).isoformat() if name!='kospi' else day
            while j<len(ordered) and ordered[j]<=ceiling:selected=ordered[j];j+=1
            if selected:
                r=series[selected];daily[day][name+'_day']=selected;daily[day][name+'_close']=r['close']
                daily[day][name+'_change_pct']=r['change_pct'];daily[day][name+'_available_at']=r['available_at']
            if day in series:
                exact=series[day];daily[day][name+'_same_day_close']=exact['close']
                daily[day][name+'_same_day_change_pct']=exact['change_pct']
                daily[day][name+'_same_day_available_at']=exact['available_at']
    frame=pd.DataFrame(list(daily.values())).sort_values('day').reset_index(drop=True)
    for code in CODES:
        for suffix in ('share_change','estimated_cny','status','available_at'):
            name='etf_'+code[:6]+'_'+suffix
            if name not in frame:frame[name]=None
    for prefix in ('nasdaq','semiconductor','kospi'):
        for suffix in ('day','close','change_pct','available_at','same_day_close','same_day_change_pct','same_day_available_at'):
            name=prefix+'_'+suffix
            if name not in frame:frame[name]=None
    for prefix in ('bank','technology'):
        for suffix in ('close','change_pct','available_at'):
            name=prefix+'_'+suffix
            if name not in frame:frame[name]=None
    for prefix in ('margin_sse','margin_szse'):
        for suffix in ('yuan','available_at'):
            name=prefix+'_'+suffix
            if name not in frame:frame[name]=None
    frame['margin_total_yuan']=pd.to_numeric(frame.margin_sse_yuan,errors='coerce')+pd.to_numeric(frame.margin_szse_yuan,errors='coerce')
    frame['technology_minus_bank_pct_points']=pd.to_numeric(frame.technology_change_pct,errors='coerce')-pd.to_numeric(frame.bank_change_pct,errors='coerce')
    OUT.mkdir(parents=True,exist_ok=True)
    stamp=datetime.now(TZ).strftime('%Y%m%dT%H%M%S%f%z');table=OUT/('daily-background-'+stamp+'.parquet')
    frame.to_parquet(table,index=False)
    ready=datetime.now(TZ)+timedelta(seconds=3);target=OUT/('daily-background-'+stamp+'.json')
    info=dict(schema='market-background-daily-v1',available_at=ready.isoformat(),source_cutoff=cutoff.isoformat(),
              rows=len(frame),first_day=calendar[0],last_day=calendar[-1],path=str(table),history_manifest=history['manifest_path'],
              meaning='US index is latest close before the domestic day 21:05; ETF and margin are exact source dates; availability is local observation, not historical publication',
              sources=[p[2] for p in packets])
    target.write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    wait=(ready-datetime.now(TZ)).total_seconds()
    if wait>0:time.sleep(wait)
    return info
