"""One dated environment table for #11 and J-brain; no state_daily writer.

Contract: date is the ISO exchange session, one row per closed session from
2020-08. Ratios/returns are decimals, turnover_yuan is CNY, counts are nullable
integers. Existing J names remain: breadth, max_height,
yesterday_limit_mean_return, yesterday_multiboard_promotion,
turnover_change_5d, {hs300,chinext,star50}_vs_ma{5,20}, concept_top3 and its
source flags. Add above_ma20_ratio, strict closing-price 20-session highs minus
lows, return_dispersion (population std), yesterday_promotion_rate (all prior
limit-ups), and dated industry_top3 with consecutive appearances in that top 3.

Yesterday-limit premium is today's close / today's previous-close reference
minus one, equally weighted across observed prior limit-ups, without fees.
Multiboard promotion uses yesterday's 2+ board cohort; all-board promotion has
its own column. MA20 and highs/lows require 20 consecutive usable stock closes.
Turnover change means turnover[t] / turnover[t-5] - 1 on the fixed calendar.
Stock metrics include all observed A shares, including Beijing. Turnover covers
Shanghai/Shenzhen stocks only and is accumulated in float64. breadth and
dispersion use observed close/previous-close returns; their denominator is
return_observed_count. Index positions mean close / inclusive SMA - 1.
Industry returns are equally weighted close/previous-close returns under the
latest industry snapshot dated no later than that session; streaks count
successive top-3 appearances, regardless of rank, and reset across missing days.

source_observed_at is the stock observation's actual capture clock. Historical
matrix rows have no such clock and remain null; replay users must state their
close-availability assumption. Index inputs use Market.index_bar first, then
the existing j-brain/data/index_daily.json for gaps (including STAR50). They
are dated published bars, without per-session historical receipt timestamps.

The existing current-snapshot concept history has lookahead. Its compatibility
column remains null and its source flag true; dated industries supply the top 3.
The 56 base columns retain these definitions. Extra dated external columns and
their clocks survive reads and daily refreshes; external_live owns adding them
after the P1 gate. This module does not activate predictors or change schedules.

Public entry points: update_env_features(day=None, market=None, path=DEFAULT),
read_env_features(path=DEFAULT). CLI: python env_features.py update --day ISO.
The existing E:/Xuntian-Compute/venv Python supplies Parquet if the caller's
interpreter lacks pyarrow; consumers can use read_env_features in either one.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import deque
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
from market import Market, RESEARCH, WORKSPACE, _active, _limits, _sectors

DEFAULT=HERE/'env_features.parquet'
START='2020-08-01'
TZ=timezone(timedelta(hours=8))
PARQUET_PYTHON=Path('E:/Xuntian-Compute/venv/Scripts/python.exe')

INT_COLUMNS=('up_count','down_count','valid_stock_count','limit_observed_count',
    'down_limit_observed_count','touched_upper_count','max_height',
    'up_count_10','up_count_20','down_count_10','down_count_20',
    'return_observed_count','ma20_observed_count','new_high_low_observed_count',
    'new_high_20d_count','new_low_20d_count','new_high_minus_low_20d',
    'yesterday_limit_pool_count','yesterday_limit_observed_count',
    'yesterday_multiboard_pool_count','yesterday_multiboard_observed_count','industry_count',
    'industry_top1_streak','industry_top2_streak','industry_top3_streak')
FLOAT_COLUMNS=('broken_limit_rate','breadth','above_ma20_ratio','return_dispersion',
    'yesterday_limit_mean_return','yesterday_promotion_rate','yesterday_multiboard_promotion',
    'turnover_yuan','turnover_change_5d','industry_top1_return','industry_top2_return','industry_top3_return',
    'hs300_close','hs300_vs_ma5','hs300_vs_ma20','chinext_close','chinext_vs_ma5','chinext_vs_ma20',
    'star50_close','star50_vs_ma5','star50_vs_ma20')
STRING_COLUMNS=('date','data_source','source_observed_at','industry_top3',
    'industry_top1','industry_top2','industry_top3_name','concept_top3')
BOOL_COLUMNS=('concept_membership_lookahead','concept_universe_partial')
COLUMNS=('date',)+INT_COLUMNS+FLOAT_COLUMNS+STRING_COLUMNS[1:]+BOOL_COLUMNS


def _coerce(frame):
    frame=frame.copy()
    extras=[name for name in frame if name not in COLUMNS]
    for name in COLUMNS:
        if name not in frame:frame[name]=pd.NA
    for name in INT_COLUMNS:frame[name]=pd.to_numeric(frame[name],errors='coerce').astype('Int64')
    for name in FLOAT_COLUMNS:frame[name]=pd.to_numeric(frame[name],errors='coerce').astype(float)
    for name in STRING_COLUMNS:frame[name]=frame[name].astype('string')
    for name in BOOL_COLUMNS:frame[name]=frame[name].astype('boolean')
    return frame.loc[:,list(COLUMNS)+extras].sort_values('date').reset_index(drop=True)


def _has_arrow():
    import importlib.util
    return importlib.util.find_spec('pyarrow') is not None


def _read_frame(path):
    path=Path(path)
    if _has_arrow():return pd.read_parquet(path)
    code="import pandas as p,sys; f=p.read_parquet(sys.argv[1]); f=f.reset_index() if not isinstance(f.index,p.RangeIndex) else f; print(f.to_json(orient='records',date_format='iso',double_precision=15))"
    result=subprocess.run([str(PARQUET_PYTHON),'-I','-B','-X','utf8','-c',code,str(path)],check=True,capture_output=True,text=True,encoding='utf8')
    return pd.DataFrame(json.loads(result.stdout))


def read_env_features(path=DEFAULT):
    return _coerce(_read_frame(path))


def _write(frame,path):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp.parquet')
    if _has_arrow():frame.to_parquet(temp,index=False)
    else:
        code="import runpy,sys,json,pandas as p; m=runpy.run_path(sys.argv[1]); m['_coerce'](p.DataFrame(json.load(sys.stdin))).to_parquet(sys.argv[2],index=False)"
        subprocess.run([str(PARQUET_PYTHON),'-I','-B','-X','utf8','-c',code,str(Path(__file__).resolve()),str(temp)],
            input=frame.to_json(orient='records',date_format='iso',double_precision=15),check=True,text=True,encoding='utf8',capture_output=True)
    temp.replace(path)


def _now():
    return datetime.now(TZ)


def _closed_end(market,day):
    now=_now()
    if day is None:
        boundary=now.date().isoformat()
        position=bisect_right(market.calendar,boundary) if now.hour>=15 else bisect_left(market.calendar,boundary)
        if not position:raise ValueError('No closed session in calendar')
        return market.calendar[position-1]
    if datetime.strptime(day,'%Y-%m-%d').date().isoformat()!=day:raise ValueError('day must use ISO YYYY-MM-DD')
    if day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):raise ValueError('The requested session has not closed')
    if day not in market.calendar:raise ValueError(f'Not an exchange session: {day}')
    return day


def _fraction(numerator,denominator):
    return float(numerator/denominator) if denominator else np.nan


def _concept_source(folder):
    """Current-snapshot historical concepts are isolated, even if fully populated."""
    folder=Path(folder);path=folder/'coverage.json'
    meta=json.loads(path.read_text('utf8')) if path.exists() else {}
    lookahead=bool(meta.get('membership_lookahead',True))
    partial=meta.get('history_boards',0)<meta.get('boards',1)
    # This delivery has one verified concept source: the current-snapshot history.
    # Its source flags remain visible; its historical rankings are not features.
    return {},lookahead,partial


def _index_features(market,calendar,index_path):
    extra={}
    index_path=Path(index_path)
    if index_path.exists():
        records=json.loads(index_path.read_text('utf8'))
        if isinstance(records,dict):records=records.get('rows',[])
        for row in records:
            day=row.get('session',row.get('date',row.get('day')))
            if day and row.get('symbol') and row.get('observed',True):extra[day,row['symbol']]=row
    result=pd.DataFrame(index=calendar)
    for symbol,prefix in [('SH000300','hs300'),('SZ399006','chinext'),('SH000688','star50')]:
        values=[]
        for day in calendar:
            row=market.index_bar(day,symbol) or extra.get((day,symbol),{})
            value=row.get('close')
            values.append(float(value) if value is not None and np.isfinite(float(value)) and float(value)>0 else np.nan)
        close=pd.Series(values,index=calendar,dtype=float)
        result[prefix+'_close']=close
        for window in (5,20):result[f'{prefix}_vs_ma{window}']=close/close.rolling(window,min_periods=window).mean()-1
    return result


def build_env_features(market,*,start=START,end=None,seed_top3=None,
                       index_path=WORKSPACE/'j-brain/data/index_daily.json',
                       concept_dir=WORKSPACE/'j-brain/data/concepts'):
    """Pure dated calculation. A missing market day remains an empty row, not ffill.

    broken_limit_rate is a daily-high-touch / unsealed-close proxy. Strict 20-day
    highs/lows compare today's close with the preceding 19 closes. Above-MA20
    requires the same complete 20-session window. No return is annualized.
    """
    end=_closed_end(market,end)
    calendar=[d for d in market.calendar if d>=market.days[0] and d<=end]
    target=[d for d in calendar if d>=start]
    if not target:return _coerce(pd.DataFrame())
    first=bisect_left(calendar,target[0])
    if seed_top3 is not None:
        warmup=max(0,first-19)
    else:
        # A full build must also preserve industry streaks that start before August.
        snapshots=getattr(market,'_industry_days',[])
        earliest=bisect_left(calendar,snapshots[0]) if snapshots else 0
        warmup=min(max(0,first-19),earliest)
    concepts,concept_lookahead,concept_partial=_concept_source(concept_dir)
    index_values=_index_features(market,calendar,index_path)
    window=deque(maxlen=20);rows=[];turnovers={};streaks={}
    for position in range(warmup,len(calendar)):
        day=calendar[position]
        row=dict(date=day,data_source='unavailable',concept_membership_lookahead=concept_lookahead,
                 concept_universe_partial=concept_partial,concept_top3=concepts.get(day))
        for name,value in index_values.loc[day].items():row[name]=value
        if not market.ready(day):
            window.append(pd.Series(dtype=float,name=day));turnovers[day]=np.nan
            if day>=target[0]:streaks={};rows.append(row)
            continue
        frame=market.frame(day);active=_active(frame);up=_limits(frame);down=_limits(frame,'lower')
        normal=active&(frame['upper']>0)
        lower_known=active&(frame['lower']>0)
        touched=normal&(frame['high']>=frame['upper']-frame['factor'].abs()*.0051)
        comparable=active&(frame['prev_close']>0)
        returns=frame.loc[comparable,'close']/frame.loc[comparable,'prev_close']-1
        row.update(valid_stock_count=int(active.sum()),limit_observed_count=int(normal.sum()),down_limit_observed_count=int(lower_known.sum()),
            up_count=int(up.sum()),down_count=int(down.sum()),touched_upper_count=int(touched.sum()),
            broken_limit_rate=_fraction((touched&~up).sum(),touched.sum()),breadth=_fraction((returns>0).sum(),len(returns)),
            return_observed_count=len(returns),return_dispersion=float(returns.std(ddof=0)) if len(returns) else np.nan)
        known_heights=frame.loc[active&(frame['board_height']>=0),'board_height']
        row['max_height']=int(known_heights.max()) if len(known_heights) else None
        for band in (10,20):
            row[f'up_count_{band}']=int((up&frame['band'].eq(band)).sum())
            row[f'down_count_{band}']=int((down&frame['band'].eq(band)).sum())
        shsz=active&frame.index.str.startswith(('SH','SZ'))
        amount=frame.loc[shsz,'amount']
        row['turnover_yuan']=float(amount.to_numpy(dtype=float).sum()) if len(amount) and amount.notna().all() else np.nan
        turnovers[day]=row['turnover_yuan']
        previous_amount=turnovers.get(calendar[position-5],np.nan) if position>=5 else np.nan
        row['turnover_change_5d']=row['turnover_yuan']/previous_amount-1 if previous_amount>0 else np.nan
        previous_day=calendar[position-1] if position else None
        if previous_day and market.ready(previous_day):
            prior=market.frame(previous_day);prior_up=_limits(prior)
            pool=list(prior.index[prior_up]);today=frame.reindex(pool)
            observed=_active(today)&(today['prev_close']>0)
            current_limits=_active(today)&(today['upper']>0)
            premium=today.loc[observed,'close']/today.loc[observed,'prev_close']-1
            multi=list(prior.index[prior_up&(prior['board_height']>=2)]);multi_today=frame.reindex(multi)
            multi_known=_active(multi_today)&(multi_today['upper']>0)
            row.update(yesterday_limit_pool_count=len(pool),yesterday_limit_observed_count=int(observed.sum()),
                yesterday_limit_mean_return=float(premium.mean()) if len(premium) else np.nan,
                yesterday_promotion_rate=float(_limits(today)[current_limits].mean()) if current_limits.any() else np.nan,
                yesterday_multiboard_pool_count=len(multi),yesterday_multiboard_observed_count=int(multi_known.sum()),
                yesterday_multiboard_promotion=float(_limits(multi_today)[multi_known].mean()) if multi_known.any() else np.nan)
        close=frame['close'].where(active).astype(float).rename(day)
        window.append(close)
        stack=pd.concat(list(window),axis=1)
        if len(window)==20:
            usable=stack.notna().all(axis=1)&stack.index.isin(frame.index[active])
            eligible=stack.loc[usable]
            row['ma20_observed_count']=row['new_high_low_observed_count']=len(eligible)
            if len(eligible):
                current=eligible.iloc[:,-1];history=eligible.iloc[:,:-1]
                row['above_ma20_ratio']=float((current>eligible.mean(axis=1)).mean())
                row['new_high_20d_count']=int((current>history.max(axis=1)).sum())
                row['new_low_20d_count']=int((current<history.min(axis=1)).sum())
                row['new_high_minus_low_20d']=row['new_high_20d_count']-row['new_low_20d_count']
        obs=getattr(market,'_obs',{}).get(day)
        row['data_source']='tournament_close' if obs else 'daily_ohlc'
        row['source_observed_at']=obs[1].get('observed_at') if obs else None
        if seed_top3 is not None and day==target[0]:streaks=dict(seed_top3)
        if seed_top3 is None or day>=target[0]:
            sectors=_sectors(frame)
            top=sectors.sort_values('return',ascending=False,kind='stable').head(3)
            streaks={str(name):streaks.get(str(name),0)+1 for name in top.index}
            row['industry_count']=len(sectors)
            values=[]
            for rank,(industry,sector) in enumerate(top.iterrows(),1):
                name=str(industry);value=float(sector['return']);streak=streaks[name]
                row['industry_top3_name' if rank==3 else f'industry_top{rank}']=name
                row[f'industry_top{rank}_return']=value;row[f'industry_top{rank}_streak']=streak
                values.append(dict(industry=name,return_decimal=value,consecutive_top3=streak))
            row['industry_top3']=json.dumps(values,ensure_ascii=False,separators=(',',':')) if len(top) else None
        if day>=target[0]:rows.append(row)
    return _coerce(pd.DataFrame(rows))


def update_env_features(day=None,market=None,path=DEFAULT,*,rebuild=False,
                        index_path=WORKSPACE/'j-brain/data/index_daily.json',
                        concept_dir=WORKSPACE/'j-brain/data/concepts'):
    """Upsert the latest closed session(s), preserving unchanged older rows.

    The coordinator calls this after its existing real close capture. No model
    or forecast tables are touched. Parquet writes replace the target atomically.
    """
    market=market or Market('forward');day=_closed_end(market,day);path=Path(path)
    existing=read_env_features(path) if path.exists() and not rebuild else None
    start=START;seed=None
    if existing is not None and len(existing):
        if existing['date'].duplicated().any():raise ValueError('Duplicate dates in env_features')
        start=str(existing['date'].max())
        if day<start:raise ValueError('day precedes existing environment endpoint')
        earlier=existing.loc[existing['date']<start]
        if len(earlier):
            value=earlier.iloc[-1]['industry_top3']
            seed={r['industry']:int(r['consecutive_top3']) for r in json.loads(value)} if pd.notna(value) else {}
    fresh=build_env_features(market,start=start,end=day,seed_top3=seed,index_path=index_path,concept_dir=concept_dir)
    if existing is not None:
        extras=[name for name in existing if name not in COLUMNS]
        if extras:
            fresh=fresh.merge(existing[['date',*extras]],on='date',how='left',validate='one_to_one')
    result=_coerce(pd.concat([existing.loc[existing['date']<start],fresh],ignore_index=True)) if existing is not None else fresh
    _write(result,path)
    return result


def summary(frame):
    return dict(rows=len(frame),columns=len(frame.columns),start=str(frame['date'].min()),end=str(frame['date'].max()),
        missing_market_rows=int(frame['data_source'].eq('unavailable').sum()),
        null_counts={k:int(v) for k,v in frame.isna().sum().items() if v},
        latest=json.loads(frame.tail(1).to_json(orient='records',force_ascii=False,double_precision=15))[0])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['update'])
    parser.add_argument('--day');parser.add_argument('--rebuild',action='store_true')
    args=parser.parse_args()
    print(json.dumps(summary(update_env_features(args.day,rebuild=args.rebuild)),ensure_ascii=False,allow_nan=False))
