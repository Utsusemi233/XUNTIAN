"""Supply production closing packets to the same reference builders as the named exam."""
from datetime import datetime
import json
from pathlib import Path

import numpy as np
import pandas as pd

from . import market_references as shared
from .data.sources.live_market.adapter import read
from .data.sources.local_minutes.index_archive import daily as index_daily,minutes as index_minutes
from .data.sources.local_minutes.adapter import read_window
from .data.sources.abnormal_moves.adapter import benchmark_for
from .rule29.template_history import Market


def closing_inputs(context,data,journal):
    day=context['day'];cutoff=datetime.fromisoformat(context['information_cutoff'])
    market=Market('forward',as_of=cutoff)
    groups=data['前三题材']
    names={r['symbol']:r.get('name','') for g in groups for r in g['front']+g['core']}
    symbols=set(names)|{r['symbol'] for r in data['持仓成本']['positions']}|set(data['持仓成本']['monitors'])
    dates=[d for d in market.calendar if d<=day]
    dates=sorted(set(dates[-260:])|{d for d in dates if d[:4]==day[:4]})
    index_symbols={s for s in symbols if s.startswith(('SH000','SZ399'))}
    frames={}
    indices=index_daily()
    for s in index_symbols:
        bars=[dict(r,day=d,amount=r.get('amount_yuan',r.get('amount'))) for d in dates if (r:=market.index_bar(d,s))]
        daily=indices[indices.symbol.eq(s)&indices.day.isin(dates)]
        frames[s]=pd.concat([pd.DataFrame(bars),daily],ignore_index=True).drop_duplicates('day',keep='last')
    # The forward Market links archive and live prices across corporate actions.
    # Convert that common scale to signal-day yuan before using B's profile.
    bundle=dict(days=market.days,symbols=market.symbols,data=market.data)
    native=max((i for i,d in enumerate(market.days) if d<=day),default=-1)
    extra={d:market.frame(d) for d in dates if d not in market.days and market.ready(d)}
    prices=['open','high','low','close','upper','lower']
    for symbol in symbols-index_symbols:
        base=pd.DataFrame(columns=['day',*prices,'amount'])
        factor=None
        if native>=0 and symbol in market.symbols:
            base=shared.bundle_frame(bundle,native,symbol)
            factor=market.data['factor'][native,market.symbols.index(symbol)]
        rows=[dict(f.loc[symbol,prices+['amount','factor']],day=d) for d,f in extra.items() if symbol in f.index]
        if rows:
            last=rows[-1]['factor']
            if np.isfinite(last) and last>0:
                if factor is not None:base[prices]=base[prices]*factor/last
                tail=pd.DataFrame(rows);tail[prices]=tail[prices]/last
                base=pd.concat([base,tail],ignore_index=True)
        frames[symbol]=base
    profiles={};constants={};auction_inputs={}
    receipt=Path(journal)/f'{day}-auction-0925.json'
    captured=json.loads(receipt.read_text('utf8'))['rows'] if receipt.exists() else {}
    for symbol,frame in sorted(frames.items()):
        bm=benchmark_for(symbol)
        benchmark=indices[indices.symbol.eq(bm)] if bm else None
        profile=shared.profile(frame,day,symbol=symbol,name=names.get(symbol,'') or '',benchmark=benchmark)
        profiles[symbol]=profile
        values=dict(profile['constants'])
        if not frame.empty and 'upper' in frame and frame.iloc[-1].day==day:
            row=frame.iloc[-1]
            if pd.notna(row.upper) and row.upper>0:values['yesterday_limit_up']=bool(abs(row.close-row.upper)<.005)
        packet=read(day,'minutes',cutoff,provider='sina',symbol=symbol,interval=1)
        bars=[(pd.Timestamp(r['supplier_time'])+pd.Timedelta(minutes=1),r.get('open'),r.get('amount_raw'),1)
              for r in (packet or {}).get('rows',[]) if r['supplier_time'][:10]==day and r['supplier_time'][11:16]>='09:30']
        f=pd.DataFrame(bars,columns=['timestamp','open','amount_yuan','interval_minutes'])
        f['amount_yuan']=pd.to_numeric(f['amount_yuan'],errors='coerce')
        f=f.dropna().drop_duplicates('timestamp').sort_values('timestamp')
        if f.empty or f.iloc[0].timestamp.strftime('%H:%M')!='09:31':
            if symbol in index_symbols:f=index_minutes(symbol,day)
            else:
                local=read_window(symbol,day,day,as_of=cutoff)
                f=local['frame'].rename(columns={'amount_native':'amount_yuan'}) if local['status']=='available_for_research' else pd.DataFrame()
        if not f.empty and f.iloc[0].timestamp.strftime('%H:%M') in ('09:25','09:30','09:31'):
            f=f.dropna(subset=['amount_yuan','open'])
            if not f.empty and f.iloc[0].timestamp.strftime('%H:%M') in ('09:25','09:30','09:31'):
                curve,first=shared.reference_curves(f,timestamp_basis='start')
                if first['clock']=='09:25':first['interval_minutes']=0
                values['previous_amount_curve']=curve
                values['previous_auction']=first
        row=captured.get(symbol)
        if row and datetime.fromisoformat(row['observed_at'])<=cutoff:
            values['previous_auction']=dict(clock='09:25',price=row['price'],amount_yuan=row['amount_yuan'],
                                            interval_minutes=0,label='原生竞价')
        prior=values.get('previous_auction')
        auction_inputs[symbol]=[prior['clock'],prior['price'],prior['amount_yuan'],prior['label']] if prior else None
        constants[symbol]=values
    packet=dict(压力支撑=shared.compact_profiles(profiles),昨日竞价=auction_inputs,竞价列='时刻、价、成交额元、口径；空为缺',
                时间节奏=shared.time_context(data['今日事实']['execute_day'],market.calendar,cutoff.isoformat()))
    return packet,constants
