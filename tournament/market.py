"""Dated local market inputs and the P0 state/sector/promotion question adapter.

Historical prices and limits share the #4 adjusted scale. Forward observations
are linked through their actual previous-close references; absent future bars
remain unavailable. This module neither fetches quotes nor writes the ledger.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import gzip
import importlib.util
import json
from pathlib import Path

import numpy as np
import pandas as pd

WORKSPACE = Path(__file__).resolve().parent.parent
RESEARCH = WORKSPACE / 'private/research/market-patterns-20261105'
HANDOFF = WORKSPACE / 'handoff/claude'
TZ = timezone(timedelta(hours=8))
REQUIRED = ('open','high','low','close','prev_close','upper','cap_yi','volume','industry','band','board_height')
FEE = .002


def _now():
    return datetime.now(TZ)


def _number(value):
    try:
        x = float(value)
        return x if np.isfinite(x) else np.nan
    except (TypeError, ValueError):
        return np.nan


def _native(value):
    if isinstance(value, np.generic):
        value = value.item()
    return None if isinstance(value,float) and not np.isfinite(value) else value


@lru_cache(maxsize=2)
def _bundle(path, modified):
    with np.load(path, allow_pickle=False) as z:
        return {key:z[key] for key in ('days','symbols','open','high','low','close','upper','lower','factor','volume','amount','is_st') if key in z.files}


def _bands(days, symbols, st_path):
    spec = importlib.util.spec_from_file_location('tournament_existing_grid',RESEARCH/'grid/grid_stats.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    lines = st_path.read_text('utf-8-sig').splitlines() if st_path.exists() else []
    return module.regime_bands(np.asarray(days),np.asarray(symbols),lines)


def _active(frame):
    return ((frame[['open','high','low','close','volume']]>0).all(axis=1) &
            np.isfinite(frame[['open','high','low','close','volume']]).all(axis=1))


def _limits(frame, field='upper'):
    tolerance = frame.get('factor',pd.Series(1.,index=frame.index)).abs()*.0051
    limit = frame[field]
    return _active(frame) & (limit>0) & ((frame['close']-limit).abs()<=tolerance)


def _cap_bin(value):
    return '未映射' if not np.isfinite(value) or value<=0 else '<50亿' if value<50 else '50–200亿' if value<200 else '≥200亿'


class Market:
    def __init__(self, mode='replay', *, daily_path=None, industry_path=None,
                 cap_path=None, calendar_path=None, observation_dir=None, index_paths=None, st_path=None,
                 as_of=None):
        if mode not in ('replay','forward'):
            raise ValueError("mode must be 'replay' or 'forward'")
        self.mode = mode
        if as_of is not None and as_of.utcoffset() is None:
            raise ValueError("as_of must include a timezone")
        self.as_of = as_of.astimezone(TZ) if as_of is not None else None
        self.daily_path = Path(daily_path or HANDOFF/'daily_ohlc.npz')
        self.data = _bundle(str(self.daily_path),self.daily_path.stat().st_mtime_ns)
        self.days = [str(x) for x in self.data['days']]
        self.symbols = [str(x) for x in self.data['symbols']]
        self._dates = {day:i for i,day in enumerate(self.days)}
        self._symbols = {symbol:i for i,symbol in enumerate(self.symbols)}
        if calendar_path is None:
            provider = Path(json.loads((RESEARCH/'market-cache.json').read_text('utf8'))['provider'])
            calendar_path = provider/'calendars/day_future.txt'
        self.calendar = sorted(set(Path(calendar_path).read_text('utf-8-sig').splitlines()) | set(self.days))
        self.observation_dir = Path(observation_dir or RESEARCH/'forward/observations')
        self._obs = {}
        self._obs_stamp = None
        self._next_observed = None
        self._frames = OrderedDict()
        self._stats_cache = {}
        self._band = _bands(self.days,self.symbols,Path(st_path or RESEARCH/'inputs/hf-st.txt'))
        self._industry = []
        ipath = Path(industry_path or HANDOFF/'industry_by_date.json')
        if ipath.exists():
            records = json.loads(ipath.read_text('utf8'))
            snapshots = {}
            for r in records.get('industry',[]):
                day=r.get('as_of',r.get('asof'))
                if day and r.get('vendor_date',day)<=day:
                    snapshots.setdefault(day,{})[r['symbol']]=r['industry']
            self._industry = sorted(snapshots.items())
        self._industry_days = [x[0] for x in self._industry]
        self._cap = None
        cpath = Path(cap_path or RESEARCH/'grid/inputs/total_mv.npz')
        if cpath.exists():
            with np.load(cpath,allow_pickle=False) as z:
                self._cap = z['total_mv']
                self._cap_days = {str(s):i for i,s in enumerate(z['dates'])}
                names = {str(s):i for i,s in enumerate(z['symbols'])}
                self._cap_columns = np.array([names.get(s,-1) for s in self.symbols])
        self._indices = {}
        default_indices = [RESEARCH/'grid/inputs/hs300-daily.json',
            WORKSPACE/'tournament/chinext-history.json',
            RESEARCH.parent/'speaker-edge-20261105/scoring/market-v1/extra-index.daily.json']
        for path in (index_paths if index_paths is not None else default_indices):
            path=Path(path)
            if not path.exists():continue
            records=json.loads(path.read_text('utf8'))
            if isinstance(records,dict):records=records.get('rows',[])
            for r in records:
                day=r.get('session',r.get('day'))
                symbol=r.get('symbol')
                if day and symbol and r.get('observed',True):self._indices[(day,symbol)]=r
        self._prepare_history()
        self._refresh()

    def _prepare_history(self):
        d=self.data
        c=d['close'];shape=c.shape
        self._prev=np.full(shape,np.nan,np.float32);self._prev[1:]=c[:-1]
        consecutive=np.array([False]+[bisect_left(self.calendar,self.days[t])-bisect_left(self.calendar,self.days[t-1])==1 for t in range(1,len(self.days))])
        self._prev[~consecutive]=np.nan
        valid=np.ones(shape,bool)
        for key in ('open','high','low','close','volume'):valid &= np.isfinite(d[key]) & (d[key]>0)
        tolerance=np.abs(d.get('factor',np.ones(shape,np.float32)))*.0051
        normal=valid & np.isfinite(d['upper']) & (d['upper']>0)
        up=normal & (np.abs(c-d['upper'])<=tolerance)
        down=valid & (d['lower']>0) & (np.abs(c-d['lower'])<=tolerance)
        self._height=np.full(shape,-1,np.int16)
        streak=np.full(shape[1],-1,np.int16)
        for t in range(shape[0]):
            if not consecutive[t]:streak[:]=-1
            streak=np.where(~normal[t],-1,np.where(~up[t],0,np.where(streak>=0,streak+1,-1)))
            self._height[t]=streak
        comparable=valid & np.isfinite(self._prev) & (self._prev>0)
        count=comparable.sum(axis=1)
        breadth=np.divide((comparable & (c>self._prev)).sum(axis=1),count,out=np.full(len(c),np.nan),where=count>0)
        limits=normal.sum(axis=1)
        balance=np.divide(up.sum(axis=1)-down.sum(axis=1),limits,out=np.full(len(c),np.nan),where=limits>0)
        previous_up=np.zeros(shape,bool);previous_up[1:]=up[:-1];previous_up[~consecutive]=False
        eligible=previous_up & normal
        promotion=np.divide((eligible & up).sum(axis=1),eligible.sum(axis=1),out=np.full(len(c),np.nan),where=eligible.sum(axis=1)>0)
        shsz=np.array([s.startswith(('SH','SZ')) for s in self.symbols])
        amount=d.get('amount',np.full(shape,np.nan,np.float32))
        wanted=valid & shsz
        turnover=np.where(wanted,amount,0).sum(axis=1,dtype=float)
        heights=np.maximum(self._height,0).max(axis=1)
        self._historical_stats={day:dict(stock_count=int(valid[t].sum()),limit_count=int(limits[t]),
            up_count=int(up[t].sum()),down_count=int(down[t].sum()),max_height=int(heights[t]),
            breadth=_native(breadth[t]),limit_balance=_native(balance[t]),promotion=_native(promotion[t]),
            height=int(heights[t]),turnover=_native(turnover[t])) for t,day in enumerate(self.days)}

    def _refresh(self):
        if self.mode!='forward' or not self.observation_dir.exists():return
        now=min(_now(),self.as_of) if self.as_of is not None else _now()
        stamp=self.observation_dir.stat().st_mtime_ns
        if stamp==self._obs_stamp and not (self._next_observed and now>=self._next_observed):return
        selected={};published={};future=[]
        for path in sorted(self.observation_dir.glob('*.json.gz')):
            with gzip.open(path,'rt',encoding='utf8') as f:batch=json.load(f)
            day=batch.get('day')
            observed=datetime.fromisoformat(batch['observed_at'].replace('Z','+00:00'))
            if observed.tzinfo is None:observed=observed.replace(tzinfo=TZ)
            observed=observed.astimezone(TZ)
            if day!=path.name[:10] or not batch.get('session'):continue
            close_time=datetime.fromisoformat(day+'T15:00:00+08:00')
            if not close_time<=observed<close_time.replace(hour=9)+timedelta(days=1):continue
            if observed>now:
                future.append(observed);continue
            if observed<=published.get(day,datetime.min.replace(tzinfo=TZ)):continue
            selected[day]=(path,batch);published[day]=observed
            self.calendar=sorted(set(self.calendar)|set(batch.get('calendar',[])))
        self._obs=selected
        self._next_observed=min(future) if future else None
        self._frames.clear();self._stats_cache.clear();self._obs_stamp=stamp

    def ready(self,day):
        self._refresh()
        now=min(_now(),self.as_of) if self.as_of is not None else _now()
        if self.mode=='forward' and (day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15)):return False
        if day in self._obs:return any(_number(q.get('close'))>0 for s,q in self._obs[day][1].get('quotes',{}).items() if _stock(s))
        return day in self._dates and self._historical_stats[day]['stock_count']>0

    def _industry_for(self,day,symbols):
        i=bisect_right(self._industry_days,day)-1
        snapshot=self._industry[i][1] if i>=0 else {}
        return [snapshot.get(s,None) for s in symbols]

    def _historical_frame(self,day):
        i=self._dates[day];d=self.data
        frame=pd.DataFrame({k:d[k][i] for k in ('open','high','low','close','upper','lower','volume','amount','factor') if k in d},index=pd.Index(self.symbols,name='symbol'))
        frame['prev_close']=self._prev[i]
        frame['band']=self._band[i];frame['board_height']=self._height[i]
        frame['industry']=self._industry_for(day,self.symbols)
        frame['cap_yi']=np.nan
        if self._cap is not None and day in self._cap_days:
            columns=self._cap_columns;known=columns>=0
            frame.loc[np.asarray(self.symbols)[known],'cap_yi']=self._cap[self._cap_days[day],columns[known]]/10000.
        return frame

    def frame(self,day):
        self._refresh()
        if self.mode=='forward' and (day>_now().date().isoformat() or (day==_now().date().isoformat() and _now().hour<15)):
            raise KeyError(f'Future market date {day}')
        if day in self._frames:
            self._frames.move_to_end(day);return self._frames[day]
        if day in self._obs:
            batch=self._obs[day][1]
            records={s:q for s,q in batch['quotes'].items() if _stock(s)}
            raw=pd.DataFrame.from_dict(records,orient='index');raw.index.name='symbol'
            for col in ('open','high','low','close','prev_close','upper','lower','cap_yi','volume','amount_yuan','band'):
                raw[col]=pd.to_numeric(raw.get(col,pd.Series(np.nan,index=raw.index)),errors='coerce')
            position=bisect_left(self.calendar,day)
            previous=self.frame(self.calendar[position-1]) if position and self.ready(self.calendar[position-1]) else pd.DataFrame(columns=REQUIRED)
            prior=previous.reindex(raw.index)
            factor=prior['close']/raw['prev_close']
            # A newly observed instrument starts in raw yuan; future observations link to it.
            factor=factor.where(np.isfinite(factor)&(factor>0),1.)
            frame=raw.copy()
            for col in ('open','high','low','close','prev_close','upper','lower'):frame[col]=raw[col]*factor
            frame['factor']=factor
            frame['amount']=raw['amount_yuan']
            frame['volume']=raw['volume']*100.  # Tencent f6 is lots; historical #4 volume is shares.
            fallback=_bands([day],list(frame.index),RESEARCH/'inputs/hf-st.txt')[0]
            frame['band']=np.where(frame['band'].isin((5,10,20,30)),frame['band'],fallback).astype(int)
            frame['industry']=self._industry_for(day,list(frame.index))
            height=prior['board_height'].fillna(-1).to_numpy(dtype=int)
            known=_active(frame)&(frame['upper']>0)
            up=_limits(frame)
            frame['board_height']=np.where(~known,-1,np.where(~up,0,np.where(height>=0,height+1,-1))).astype(int)
        elif day in self._dates:
            frame=self._historical_frame(day)
        else:
            raise KeyError(f'No actual market bar for {day}')
        self._frames[day]=frame
        if len(self._frames)>16:self._frames.popitem(last=False)
        return frame

    def index_bar(self,day,symbol):
        self._refresh()
        if self.mode=='forward' and (day>_now().date().isoformat() or (day==_now().date().isoformat() and _now().hour<15)):return None
        if day in self._obs:
            b=self._obs[day][1]
            row=b.get('indices',{}).get(symbol) or b.get('quotes',{}).get(symbol)
            if row is not None:return row
        return self._indices.get((day,symbol))

    def stats(self,day):
        self._refresh()
        if self.mode=='forward' and (day>_now().date().isoformat() or (day==_now().date().isoformat() and _now().hour<15)):return None
        if day not in self._obs:return self._historical_stats.get(day)
        if day in self._stats_cache:return self._stats_cache[day]
        f=self.frame(day);active=_active(f);up=_limits(f);down=_limits(f,'lower')
        comparable=active&(f['prev_close']>0)
        position=bisect_left(self.calendar,day)
        promotion=None
        if position and self.ready(self.calendar[position-1]):
            prior=self.frame(self.calendar[position-1]);pool=prior.index[_limits(prior)]
            eligible=f.reindex(pool);known=_active(eligible)&(eligible['upper']>0)
            if known.any():promotion=float(_limits(eligible)[known].mean())
        normal=active&(f['upper']>0)
        shsz=active&f.index.str.startswith(('SH','SZ'))
        amounts=f.loc[shsz,'amount']
        state=dict(stock_count=int(active.sum()),limit_count=int(normal.sum()),up_count=int(up.sum()),down_count=int(down.sum()),
            max_height=int(max(0,f.loc[active,'board_height'].max())),height=int(max(0,f.loc[active,'board_height'].max())),
            breadth=float((f.loc[comparable,'close']>f.loc[comparable,'prev_close']).mean()) if comparable.any() else None,
            limit_balance=float((up.sum()-down.sum())/normal.sum()) if normal.any() else None,promotion=promotion,
            turnover=float(amounts.sum()) if len(amounts) and amounts.notna().all() else None)
        self._stats_cache[day]=state
        return state


def _stock(symbol):
    return len(symbol)==8 and (symbol.startswith(('SH60','SH68','SZ00','SZ30','BJ')))


def market_state(market,day):
    """#7-C's prior-252-session, 10/90-percentile votes; no future thresholds."""
    current=market.stats(day)
    if current is None:return '待核'
    i=bisect_left(market.calendar,day)
    past=[market.stats(d) for d in market.calendar[max(0,i-252):i]]
    low=high=0
    for key in ('breadth','limit_balance','promotion','height'):
        values=[r[key] for r in past if r and r.get(key) is not None]
        if len(values)<60 or current.get(key) is None:return '待核'
        lo,hi=np.quantile(values,[.1,.9])
        if lo<hi:
            low+=int(current[key]<=lo);high+=int(current[key]>=hi)
    return '冰点' if low>=2 and high<2 else '高潮' if high>=2 and low<2 else '普通'


def _sectors(frame):
    eligible=_active(frame)&(frame['prev_close']>0)&frame['industry'].notna()
    f=frame.loc[eligible].copy()
    if f.empty:return pd.DataFrame(columns=['return','up_count','members'])
    f['move']=f['close']/f['prev_close']-1
    f['up']=_limits(f).astype(int)
    return f.groupby('industry',sort=True).agg(**{'return':('move','mean'),'up_count':('up','sum'),'members':('move','count')})


def market_questions(market,day):
    if not market.ready(day):return
    frame=market.frame(day);stats=market.stats(day)
    state=market_state(market,day)
    def make(family,template,subject,text,metric,horizon=1,**rule):
        return dict(family=family,template=template,subject=subject,text=text,horizon=horizon,
            rule=dict(metric=metric,subject=subject,signal_day=day,horizon=horizon,**rule),features=dict(state=state))
    for template,text,metric,threshold,op in (
        ('limit_up_increase','明日涨停家数多于今日吗？','up_count',stats['up_count'],'>'),
        ('limit_down_over_30','明日跌停超过30家吗？','down_count',30,'>'),
        ('height_not_lower','明日最高连板高度不低于今日吗？','max_height',stats['max_height'],'>='),
        ('breadth_over_half','明日上涨家数占比超过50%吗？','breadth',.5,'>'),
        ('turnover_increase','明日沪深两市成交额高于今日吗？','turnover',stats['turnover'],'>')):
        yield make('state',template,'market',text,'state_value',field=metric,threshold=threshold,op=op)
    position=bisect_left(market.calendar,day)
    pool=[]
    if position and market.ready(market.calendar[position-1]):
        prior=market.frame(market.calendar[position-1]);pool=list(prior.index[_limits(prior)])
    yield make('state','previous_limit_pool_positive','market','上一交易日涨停股，明日开盘买入至收盘的等权净收益为正吗？',
        'pool_return',members=pool,fee=FEE,threshold=0,entry='next_open',unbuyable='cash')
    yield make('state','hs300_positive_5d','SH000300','未来5个交易日沪深300，从次日开盘到到期收盘扣0.2%后为正吗？',
        'index_return',5,fee=FEE,threshold=0,entry='next_open')
    yield make('state','chinext_beats_hs300_5d','SZ399006','未来5个交易日创业板指从次日开盘到到期收盘跑赢沪深300吗？',
        'index_excess',5,benchmark='SH000300',fee=FEE,threshold=0,entry='next_open')
    sectors=_sectors(frame)
    top=sectors.sort_values('return',ascending=False,kind='stable').head(10)
    for industry in top.index:
        yield make('sector','remain_top10',str(industry),f'{industry}明日收盘较昨收的行业等权涨幅仍居前10吗？',
            'sector_top10',rank=10,return_basis='close_over_prev_close')
    leaders=sectors[sectors['up_count']>0].sort_values('up_count',ascending=False,kind='stable').head(3)
    for industry in leaders.index:
        members=list(frame.index[_active(frame)&frame['industry'].eq(industry)])
        yield make('sector','beats_all_a',str(industry),f'{industry}明日开盘至收盘等权净收益跑赢全A等权吗？',
            'sector_excess',members=members,benchmark_members=list(frame.index[_active(frame)]),universe_day=day,
            fee=FEE,entry='next_open',unbuyable='cash',weighting='signal_day_equal_weight')
    for symbol,row in frame.loc[_limits(frame)&(frame['board_height']>=1)].iterrows():
        draft=make('stock','promote',symbol,f'{symbol}今日{int(row.board_height)}板，明日仍涨停收盘吗？','promote')
        special=row['band']==20 and row['board_height']==1 and row['cap_yi']>=200 and row['high']>row['low']
        draft['features'].update(height=int(row['board_height']),band=int(row['band']),cap_bin=_cap_bin(row['cap_yi']),
            paper_rules=['large_first_board_3d'] if special else [])
        yield draft


def _basket(market,entry,end,members,fee):
    """Fixed equal weights. Opening-limit components stay cash, as event peers do."""
    if not members:return 'void'
    a=market.frame(entry).reindex(members);b=market.frame(end).reindex(members)
    opening=a['open'].to_numpy(float);upper=a['upper'].to_numpy(float)
    tolerance=a.get('factor',pd.Series(1.,index=a.index)).to_numpy(float)*.0051
    volume=a['volume'].to_numpy(float)
    eligible=np.isfinite(opening)&(opening>0)&np.isfinite(upper)&(upper>0)&np.isfinite(volume)&(volume>0)
    eligible &= opening<upper-tolerance
    close=b['close'].to_numpy(float)
    if not (np.isfinite(close[eligible]).all() and (close[eligible]>0).all()):return 'pending'
    returns=np.zeros(len(members));returns[eligible]=close[eligible]/opening[eligible]-1-fee
    return float(returns.mean())


def resolve_market(market,day,rule):
    """day is the current as-of date; entry/end remain fixed to signal_day."""
    if rule.get('metric')=='easyk_10d':
        from easyk_ledger import settle
        return settle(market,day,rule)
    signal=rule.get('signal_day');horizon=rule.get('horizon')
    if not signal or horizon not in (1,5):return 'void'
    i=bisect_left(market.calendar,signal)
    if i>=len(market.calendar) or market.calendar[i]!=signal:return 'void'
    if i+horizon>=len(market.calendar):return 'pending'
    entry,end=market.calendar[i+1],market.calendar[i+horizon]
    if day<end or not market.ready(end):return 'pending'
    metric=rule.get('metric');subject=rule.get('subject')
    if metric=='promote':
        f=market.frame(end)
        if subject not in f.index or not _active(f.loc[[subject]]).any() or not f.loc[subject,'upper']>0:return 'pending'
        return int(_limits(f.loc[[subject]]).iloc[0])
    if metric=='state_value':
        value=(market.stats(end) or {}).get(rule.get('field'));threshold=rule.get('threshold')
        if value is None or threshold is None:return 'pending'
        return int(value>=threshold if rule.get('op')=='>=' else value>threshold)
    if metric=='sector_top10':
        sectors=_sectors(market.frame(end))
        if subject not in sectors.index:return 'pending'
        return int(subject in sectors.sort_values('return',ascending=False,kind='stable').head(int(rule.get('rank',10))).index)
    if not market.ready(entry):return 'pending'
    fee=float(rule.get('fee',FEE))
    if metric in ('index_return','index_excess'):
        def index_return(symbol):
            a=market.index_bar(entry,symbol);b=market.index_bar(end,symbol)
            opening=_number((a or {}).get('open'));close=_number((b or {}).get('close'))
            return close/opening-1-fee if opening>0 and close>0 else None
        value=index_return(subject)
        if value is None:return 'pending'
        if metric=='index_excess':
            benchmark=index_return(rule.get('benchmark','SH000300'))
            if benchmark is None:return 'pending'
            value-=benchmark
        return int(value>float(rule.get('threshold',0)))
    if metric in ('pool_return','sector_excess'):
        value=_basket(market,entry,end,rule.get('members',[]),fee)
        if isinstance(value,str):return value
        if metric=='sector_excess':
            members=rule.get('benchmark_members')
            if not isinstance(members,list):return 'void'
            benchmark=_basket(market,entry,end,members,fee)
            if isinstance(benchmark,str):return benchmark
            value-=benchmark
        return int(value>float(rule.get('threshold',0)))
    return 'void'
