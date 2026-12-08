"""#23-4 fixed mode definitions and input preparation; independent offline work."""
from pathlib import Path
from datetime import datetime
import json,sys,re,tarfile
import numpy as np
import pandas as pd
import yaml

LOCAL=Path(__file__).resolve().parent;HERE=LOCAL.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(LOCAL))
from inputs import PROVIDER,RESEARCH,TZ
from market import Market,_limits,_active,_cap_bin

BOOK=HERE.parent/'trader/playbook'
COMMON=dict(version='v1-fixed-before-exam',development=['2020-08-03','2023-12-31'],exam=['2024-01-01','2026-10-30'],
    parameter_policy='fixed before reading exam trade outcomes; no threshold search',entry='next_session_open',
    max_open_gap=.03,take_profit_pct=None,entry_opening_limit='void',fee_per_side=.001,
    exit_clock='close condition -> following session open; T+1',status='ungraded')
MODES=[
 dict(pattern_id='mainline-ma-pullback',name='主线龙头均线低吸',sleeve='short',max_holding_sessions=5,
    trigger=dict(mainline=True,leader_rank_max=3,leader_rank_by='point-in-time free float capitalization',
        volume='today adjusted volume < previous five-session mean',touch='low<=MA5<=close OR low<=MA10<=close'),
    stop_loss_pct=None,exit_rules=['close below MA10','five completed holding sessions'],requires=['dated_CSRC_industry','daily_free_float_cap']),
 dict(pattern_id='mainline-reversal',name='强主线隔日反包',sleeve='short',max_holding_sessions=5,
    trigger=dict(mainline=True,strong='close>=MA20',prior_return_max=-.05,recovery='close>=prior_close+(prior_prev_close-prior_close)/2'),
    stop_loss_pct=None,exit_rules=['close below signal-day low','five completed holding sessions'],requires=['dated_CSRC_industry']),
 dict(pattern_id='ice-repair-firstboard',name='冰点后修复首板',sleeve='short',max_holding_sessions=5,
    trigger=dict(prior_emotion='冰点',emotion='修复',board_height=1,closing_limit_up=True),
    stop_loss_pct=None,exit_rules=['close below signal-day low','five completed holding sessions'],requires=['dated_limit_prices']),
 dict(pattern_id='same-tier-catchup',name='同梯队补涨',sleeve='short',max_holding_sessions=5,
    trigger=dict(leader='rank1 free-float cap closes limit-up',same_industry=True,same_cap_bin=True,
        target_day_return_max=0.,targets=3,target_order='free-float cap descending then symbol'),
    stop_loss_pct=None,exit_rules=['close below signal-day low','five completed holding sessions'],requires=['daily_free_float_cap','daily_total_cap']),
 dict(pattern_id='rule-j-goodprice',name='好价格',sleeve='medium',max_holding_sessions=60,
    trigger=dict(drawdown_from_high120_max=-.25,ma250_distance_abs_max=.08,volume5_to60_max_exclusive=.6),
    stop_loss_pct=.10,exit_rules=['close 10% below split-adjusted entry','60 completed holding sessions'],requires=['250_complete_price_sessions']),
 dict(pattern_id='rule-j-capitulation',name='放量出清',sleeve='medium',max_holding_sessions=20,
    trigger=dict(prior_day_drawdown_from_high120_max=-.25,amount_to_inclusive60_min=2.,close_above_low_min_exclusive=.03),
    stop_loss_pct=None,exit_rules=['close below signal-day low','20 completed holding sessions'],requires=['actual_OHLC_amount']),
 dict(pattern_id='prosperity-trend',name='景气+趋势',sleeve='medium',max_holding_sessions=60,
    trigger=dict(median_latest_disclosed_parent_profit_yoy_min_exclusive=.20,close_above_ma60=True),
    stop_loss_pct=None,exit_rules=['close below MA60','60 completed holding sessions'],requires=['dated_CSRC_sector_proxy','parent_profit_versions']),
 dict(pattern_id='rule-li-defense',name='进攻转防御',sleeve='core',max_holding_sessions=None,
    trigger=dict(us10y_change5_bp_min=15.,brent_change5_min=.08,external_combination='OR',turnover5_below60=True),
    stop_loss_pct=None,exit_rules=['switch 510300/515080/cash under core hard caps; unknown preserves prior state'],
    requires=['historical_external_publication_clocks','allocation_book'],role='allocation_switch'),
 dict(pattern_id='index-gates',name='指数关口',sleeve='core',max_holding_sessions=None,
    trigger=dict(reduce='HS300 close < previous 60-session low',restore='close>=inclusive MA20'),
    stop_loss_pct=None,exit_rules=['reduce core cap by half on break; restore after MA20 recovery; hard risk caps still apply'],
    requires=['allocation_book'],role='allocation_overlay')]


def write_definitions(out=BOOK):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    for mode in MODES:
        path=out/(mode['pattern_id']+'.yaml')
        if not path.exists():
            target=.05 if mode['sleeve']=='short' else .10 if mode['sleeve']=='medium' else .60
            path.write_text(yaml.safe_dump(dict(COMMON,**mode,target_weight=target),allow_unicode=True,sort_keys=False),encoding='utf8')
    print(json.dumps(dict(definitions=len(MODES),folder=str(out)),ensure_ascii=False),flush=True)


def prepare_cap_panels(market,out=LOCAL):
    path=out/'cap_panels.npz'
    if path.exists():return path
    days=np.array([d for d in market.days if d>='2020-08-03']);symbols=np.array(market.symbols)
    calendar=(PROVIDER/'calendars/day.txt').read_text().splitlines();positions=pd.Index(calendar).get_indexer(days)
    columns={s:i for i,s in enumerate(symbols)};fields=('free_share','total_share','total_mv')
    arrays={f:np.full((len(days),len(symbols)),np.nan,np.float32) for f in fields}
    pattern=re.compile(r'daily_basic/features/([a-z]{2}\d{6})/(free_share|total_share|total_mv).day.bin')
    with tarfile.open(RESEARCH/'inputs/daily_basic_qlib_features.tar.gz','r|gz') as archive:
        for item in archive:
            match=pattern.fullmatch(item.name)
            if not match or match[1].upper() not in columns:continue
            a=np.frombuffer(archive.extractfile(item).read(),dtype='<f4');index=positions-int(a[0])+1
            valid=(positions>=0)&(index>=1)&(index<len(a));arrays[match[2]][valid,columns[match[1].upper()]]=a[index[valid]]
    np.savez_compressed(path,days=days,symbols=symbols,**arrays)
    print(json.dumps(dict(stage='cap_panels',days=len(days),symbols=len(symbols),total_cap_values=int(np.isfinite(arrays['total_mv']).sum())),ensure_ascii=False),flush=True)
    return path


def rolling(values,window):
    return pd.DataFrame(values).rolling(window,min_periods=window).mean().to_numpy()


def attach_live_day(market,day):
    """Extend this reader instance only; never mutate Market's cached bundle."""
    if day in market._dates or not market.ready(day):return market
    pending=[d for d in market.calendar if market.days[-1]<d<=day]
    frames=[]
    for completed in pending:
        if not market.ready(completed):
            raise ValueError(f'missing closed session for rolling indicators: {completed}')
        frames.append(market.frame(completed).reindex(market.symbols))
    data=dict(market.data)
    for key in ('open','high','low','close','upper','lower','volume','amount','factor'):
        if key in data:data[key]=np.vstack([data[key],*[frame[key].to_numpy()[None,:] for frame in frames]])
    market.data=data;market._dates=dict(market._dates)
    market._dates.update({d:len(market.days)+i for i,d in enumerate(pending)})
    market.days=[*market.days,*pending]
    return market


def generate_signals(market,local=LOCAL,only=None,only_day=None):
    labels=pd.read_parquet(HERE.parent/'trader/env/labels.parquet').set_index('day')
    industries=pd.read_parquet(HERE.parent/'trader/env/industry_daily.parquet')
    main=industries.loc[industries.mainline].groupby('day').industry.agg(set).to_dict()
    with np.load(prepare_cap_panels(market,local)) as p:
        days=[str(d) for d in p['days']];symbols=[str(s) for s in p['symbols']]
        if symbols!=market.symbols:raise ValueError('cap/market symbol mismatch')
        raw_free=np.where(p['free_share']>0,p['free_share'],np.nan);raw_total=np.where(p['total_share']>0,p['total_share'],np.nan)
        more=[d for d in labels.index if d>days[-1]]
        if more:
            missing=np.full((len(more),len(symbols)),np.nan)
            raw_free=np.vstack([raw_free,missing]);raw_total=np.vstack([raw_total,missing]);days.extend(more)
        free=pd.DataFrame(raw_free).ffill(limit=5).to_numpy();total=pd.DataFrame(raw_total).ffill(limit=5).to_numpy()
    cap_day={d:i for i,d in enumerate(days)}
    close=market.data['close'];volume=market.data['volume'];factor=market.data['factor']
    use_short_ma=only is None or any(p in only for p in ('mainline-ma-pullback','mainline-reversal'))
    ma5=rolling(close,5) if use_short_ma else None;ma10=rolling(close,10) if use_short_ma else None;ma20=rolling(close,20) if use_short_ma else None
    adjusted_volume=np.divide(volume,factor,out=np.full_like(volume,np.nan),where=factor>0)
    v5=rolling(adjusted_volume,5)
    records=[];mode_by_id={m['pattern_id']:dict(COMMON,**m) for m in MODES}
    def add(day,symbol,pattern,industry=None,band=None,kind='stock'):
        if only is not None and pattern not in only:return
        if only_day is not None and day!=only_day:return
        mode=mode_by_id[pattern]
        records.append(dict(day=day,symbol=symbol,pattern_id=pattern,sleeve=mode['sleeve'],triggered=True,
            usable=False,env_cell=labels.loc[day,'cell'],max_open_gap=mode['max_open_gap'],
            stop_loss_pct=mode['stop_loss_pct'],take_profit_pct=None,max_holding_sessions=mode['max_holding_sessions'],
            exit_rules=json.dumps(mode['exit_rules'],ensure_ascii=False),card_id=None,industry=industry,band=band,
            instrument_kind=kind,source_observed_at=labels.loc[day,'source_observed_at']))
    for n,day in enumerate(labels.index):
        if only_day is not None and day!=only_day:continue
        if not market.ready(day) or day not in cap_day:continue
        t=market._dates[day];frame=market.frame(day).copy();known=_active(frame)&frame.band.isin((10,20))
        # Forward quotes can omit or reorder historical instruments.
        raw=frame.close/frame.factor
        fcap=raw*pd.Series(free[cap_day[day]],index=symbols).reindex(frame.index)*10000
        tcap=raw*pd.Series(total[cap_day[day]],index=symbols).reindex(frame.index)*10000
        frame['free_cap_est']=fcap;frame['cap_bin_est']=[_cap_bin(v/1e8) for v in tcap]
        scope=frame.loc[known&frame.industry.isin(main.get(day,set()))]
        leaders=scope.loc[scope.free_cap_est.gt(0)].rename_axis('symbol').reset_index().sort_values(['industry','free_cap_est','symbol'],ascending=[True,False,True])
        leaders['rank']=leaders.groupby('industry').cumcount()+1
        for row in (leaders.loc[leaders['rank'].le(3)] if only is None or 'mainline-ma-pullback' in only else leaders.iloc[:0]).itertuples():
            j=market._symbols[row.symbol]
            touch=(row.low<=ma5[t,j]<=row.close) or (row.low<=ma10[t,j]<=row.close)
            if t and touch and adjusted_volume[t,j]<v5[t-1,j]:add(day,row.symbol,'mainline-ma-pullback',row.industry,row.band)
        for symbol,row in (scope if only is None or 'mainline-reversal' in only else scope.iloc[:0]).iterrows():
            j=market._symbols[symbol]
            if t>=2 and close[t-1,j]/close[t-2,j]-1<=-.05 and row.close>=ma20[t,j] and row.close>=close[t-1,j]+(close[t-2,j]-close[t-1,j])/2:
                add(day,symbol,'mainline-reversal',row.industry,int(row.band))
        if n and labels.iloc[n-1].emotion=='冰点' and labels.loc[day,'emotion']=='修复':
            for symbol,row in frame.loc[known&_limits(frame)&frame.board_height.eq(1)].iterrows():
                add(day,symbol,'ice-repair-firstboard',row.industry,int(row.band))
        catchup=frame.loc[known&frame.industry.notna()&frame.free_cap_est.gt(0)]
        catchup_leaders=catchup.rename_axis('symbol').reset_index().sort_values(['industry','free_cap_est','symbol'],ascending=[True,False,True]).drop_duplicates('industry',keep='first')
        for industry,group in catchup.groupby('industry'):
            first=catchup_leaders.loc[catchup_leaders.industry.eq(industry)]
            if first.empty:continue
            leader=frame.loc[first.iloc[0].symbol]
            if not bool(_limits(pd.DataFrame([leader],index=[leader.name])).iloc[0]):continue
            capbin=leader.cap_bin_est
            if capbin=='未映射':continue
            candidates=group.loc[group.cap_bin_est.eq(capbin)&group.close.le(group.prev_close)&group.free_cap_est.gt(0)]
            candidates=candidates.rename_axis('symbol').reset_index().sort_values(['free_cap_est','symbol'],ascending=[False,True]).head(3)
            for row in candidates.itertuples():add(day,row.symbol,'same-tier-catchup',industry,int(row.band))
        if n%300==0:print(json.dumps(dict(stage='short_signals',day=day,signals=len(records))),flush=True)
    assets=pd.read_parquet(local/'asset_features.parquet').sort_values(['symbol','day'])
    if only is not None:return pd.DataFrame(records),dict(ma10=ma10,ma20=ma20)
    for symbol,group in assets.groupby('symbol'):
        if TARGET_KIND(symbol) not in ('sector_index','theme_etf','style_etf'):continue
        for flag,pattern in [('goodprice','rule-j-goodprice'),('capitulation','rule-j-capitulation')]:
            previous=False
            for r in group.itertuples():
                value=bool(getattr(r,flag)) if pd.notna(getattr(r,flag)) else False
                if value and not previous and r.day in labels.index:
                    add(r.day,symbol,pattern,kind='index_proxy' if TARGET_KIND(symbol)=='sector_index' else 'etf')
                previous=value
        if TARGET_KIND(symbol)=='sector_index':
            previous=False
            for r in group.itertuples():
                value=pd.notna(r.prosperity) and bool(r.prosperity) and pd.notna(r.ma60_distance) and r.ma60_distance>=0
                if value and not previous and r.day in labels.index:add(r.day,symbol,'prosperity-trend',kind='index_proxy')
                previous=value
    return pd.DataFrame(records),dict(ma10=ma10,ma20=ma20)


def TARGET_KIND(symbol):
    from inputs import TARGETS
    return TARGETS[symbol]['kind']


def cash_adjusted_return(entry,exit_price,entry_day,exit_day,symbol,dividends,splits,fee=.001):
    """One initial ETF share; cash claims included, never reinvested twice."""
    events=sorted([e for e in splits if e['symbol']==symbol and entry_day<e['effective_date']<=exit_day],key=lambda e:e['effective_date'])
    ratio=float(np.prod([e['new_shares_per_old_share'] for e in events])) if events else 1.
    cash=0.
    for r in dividends.loc[dividends.symbol.eq(symbol)].itertuples():
        if entry_day<=r.record_date<exit_day:
            entitled=float(np.prod([e['new_shares_per_old_share'] for e in events if e['effective_date']<=r.record_date]))
            cash+=entitled*r.cash_dividend_cny_per_share
    return (ratio*exit_price*(1-fee)+cash)/(entry*(1+fee))-1,cash,ratio


def evaluate_trades(signals,market,indicators,local=LOCAL,end='2026-10-30'):
    from p2_replay import StockQuotes,FEE
    quotes=StockQuotes(market.daily_path)
    bars=pd.read_parquet(local/'bars.parquet').set_index(['symbol','day'])
    chart=pd.read_parquet(local/'asset_features.parquet').set_index(['symbol','day'])
    divs=pd.read_csv(local/'etf_dividends.csv');splits=json.loads((local/'etf_splits.json').read_text())
    modes={m['pattern_id']:m for m in MODES};calendar=market.calendar;positions={d:i for i,d in enumerate(calendar)}
    results=[]
    for row in signals.to_dict('records'):
        if row['day']>end:continue
        mode=modes[row['pattern_id']];i=positions[row['day']];entry_day=calendar[i+1]
        result=dict(row,status='pending_not_mature',entry_day=entry_day,exit_day=None,entry_price=None,exit_price=None,net_return=None,
            split_ratio=1.,cash_distribution=0.,exit_reason=None)
        is_stock=row['instrument_kind']=='stock';symbol=row['symbol']
        def value(day,kind,adjusted=False):
            if is_stock:
                t=market._dates.get(day);j=market._symbols.get(symbol)
                if t is None or j is None:return None
                v=float(market.data[kind][t,j]);return v if np.isfinite(v) and v>0 else None
            if (symbol,day) not in bars.index:return None
            key=kind+'_adj' if adjusted and row['instrument_kind']=='etf' else kind
            v=bars.loc[(symbol,day),key];return float(v) if pd.notna(v) and v>0 else None
        opening=value(entry_day,'open');signal_close=value(row['day'],'close',adjusted=True)
        opening_chart=value(entry_day,'open',adjusted=True)
        if entry_day>end:results.append(result);continue
        if opening is None or signal_close is None or opening_chart is None:
            result['status']='pending_missing_entry';results.append(result);continue
        result['entry_price']=opening
        if is_stock:
            status=quotes.auction_status(entry_day,symbol)
            if status!='filled':result['status']='pending_'+status if status.startswith('missing') else status;results.append(result);continue
        if opening_chart/signal_close-1>row['max_open_gap']:
            result['status']='opening_gap_void';results.append(result);continue
        if is_stock and quotes.quote(entry_day,symbol,'open') is None:
            result['status']='pending_missing_execution';results.append(result);continue
        signal_low=value(row['day'],'low',adjusted=True);planned=None;reason=None
        for k in range(i+1,min(i+1+int(row['max_holding_sessions']),len(calendar)-1)):
            day=calendar[k]
            if day>end:break
            close=value(day,'close',adjusted=True)
            if close is None:continue
            if row['pattern_id']=='mainline-ma-pullback':
                t=market._dates.get(day);j=market._symbols[symbol];stop=t is not None and close<indicators['ma10'][t,j]
            elif row['pattern_id']=='rule-j-goodprice':stop=close<opening_chart*.9
            elif row['pattern_id']=='prosperity-trend':
                distance=chart.loc[(symbol,day),'ma60_distance'] if (symbol,day) in chart.index else np.nan
                stop=pd.notna(distance) and distance<0
            else:stop=signal_low is not None and close<signal_low
            if stop or k==i+int(row['max_holding_sessions']):
                planned=calendar[k+1];reason='close_stop_next_open' if stop else 'time_stop_next_open';break
        if planned is None or planned>end:results.append(result);continue
        exit_price=quotes.quote(planned,symbol,'open') if is_stock else value(planned,'open')
        result.update(exit_day=planned,exit_reason=reason)
        if exit_price is None:result['status']='pending_missing_exit';results.append(result);continue
        if planned<=entry_day:raise ValueError('T+0 sale')
        if row['instrument_kind']=='etf':net,cash,ratio=cash_adjusted_return(opening,exit_price,entry_day,planned,symbol,divs,splits,FEE)
        else:net=exit_price*(1-FEE)/(opening*(1+FEE))-1;cash=0.;ratio=1.
        result.update(status='resolved',exit_price=exit_price,net_return=net,cash_distribution=cash,split_ratio=ratio)
        results.append(result)
    return pd.DataFrame(results)


def statistics(group):
    f=group.loc[group.status.eq('resolved')].sort_values(['entry_day','symbol']);v=f.net_return.to_numpy(float);n=len(v)
    trimmed=np.sort(v)[:max(0,n-int(np.ceil(n*.05)))]
    streak=worst=0
    for x in v:streak=streak+1 if x<0 else 0;worst=max(worst,streak)
    win=v[v>0];loss=v[v<0]
    return dict(n=n,win_rate=float(np.mean(v>0)) if n else None,
        profit_factor=float(win.sum()/abs(loss.sum())) if len(loss) else None,
        mean_net=float(np.mean(v)) if n else None,trimmed_mean=float(np.mean(trimmed)) if len(trimmed) else None,
        max_consecutive_loss=worst,pending_missing=int(group.status.str.startswith('pending_missing').sum()),
        pending_not_mature=int(group.status.eq('pending_not_mature').sum()),triggered=len(group))


def grade(trades,out=BOOK):
    from itertools import product
    from environment import EMOTIONS
    available_at=datetime.now(TZ).isoformat();rows=[]
    cells=[f"{e}|{t}|{m}" for e,t,m in product(EMOTIONS,('线上','线下'),('有主线','无主线'))]
    for mode in MODES:
        subsets=[('stock',10),('stock',20)] if mode['sleeve']=='short' else [('etf',None),('index_proxy',None)]
        for split,first,last in [('development','2020-08-03','2023-12-31'),('exam','2024-01-01','2026-10-30')]:
            pool=trades.loc[trades.pattern_id.eq(mode['pattern_id'])&trades.day.between(first,last)]
            for cell in cells:
                for kind,band in subsets:
                    g=pool.loc[pool.env_cell.eq(cell)&pool.instrument_kind.eq(kind)]
                    if band is not None:g=g.loc[g.band.eq(band)]
                    s=statistics(g);minimum=50 if mode['sleeve']=='short' else 20
                    passed=s['n']>=minimum and s['mean_net'] is not None and s['mean_net']>0 and s['trimmed_mean'] is not None and s['trimmed_mean']>=0
                    reason='graded' if mode['sleeve'] in ('short','medium') else 'allocation_book_required'
                    if mode['pattern_id']=='prosperity-trend' and kind=='etf':reason='tradable_sector_ETF_mapping_missing'
                    usable=split=='exam' and passed and reason=='graded' and kind!='index_proxy'
                    rows.append(dict(pattern_id=mode['pattern_id'],split=split,env_cell=cell,instrument_kind=kind,band=band,
                        **s,gate_passes=passed,usable=usable,grade_reason=reason,qualification_available_at=available_at))
    scores=pd.DataFrame(rows);scores.to_csv(out/'exam_scores.csv',index=False,encoding='utf-8-sig')
    for pattern,g in scores.groupby('pattern_id'):g.to_csv(out/f'{pattern}.csv',index=False,encoding='utf-8-sig')
    return scores


def run():
    write_definitions();market=Market('replay');signals,indicators=generate_signals(market)
    signals.to_parquet(BOOK/'signals_daily.parquet',index=False)
    trades=evaluate_trades(signals,market,indicators);trades.to_parquet(BOOK/'exam_trades.parquet',index=False)
    scores=grade(trades)
    latest=signals.loc[signals.day.eq(signals.day.max())].copy()
    for i,row in latest.iterrows():
        g=scores.loc[scores.split.eq('exam')&scores.pattern_id.eq(row.pattern_id)&scores.env_cell.eq(row.env_cell)&scores.instrument_kind.eq(row.instrument_kind)]
        if row.instrument_kind=='stock':g=g.loc[g.band.eq(row.band)]
        if len(g):
            r=g.iloc[0]
            # The score is available only now; never inject it into the historical
            # signal rows or claim it was known in a prior rehearsal decision.
            for key in ('n','mean_net','trimmed_mean','qualification_available_at'):latest.loc[i,key]=r[key]
            latest.loc[i,'usable']=bool(r.usable)
    latest.to_csv(BOOK/'candidates_latest.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(stage='done',signals=len(signals),trades=trades.status.value_counts().to_dict(),
        exam_usable_cells=int(scores.loc[scores.split.eq('exam'),'usable'].sum()),latest_day=latest.day.max(),latest_candidates=len(latest)),ensure_ascii=False),flush=True)


def repair_catchup():
    market=Market('replay');signals,indicators=generate_signals(market,only={'same-tier-catchup'})
    path=BOOK/'signals_daily.parquet';old=pd.read_parquet(path);kept=old.loc[old.pattern_id.ne('same-tier-catchup')]
    pd.concat([kept,signals],ignore_index=True).sort_values(['day','pattern_id','symbol']).to_parquet(path,index=False)
    new=evaluate_trades(signals,market,indicators);path=BOOK/'exam_trades.parquet';old=pd.read_parquet(path)
    kept_trades=old.loc[old.pattern_id.ne('same-tier-catchup')]
    trades=pd.concat([kept_trades,new],ignore_index=True).sort_values(['day','pattern_id','symbol'])
    trades.to_parquet(path,index=False);scores=grade(trades)
    print(json.dumps(dict(stage='catchup_spec_fix',new_signals=len(signals),new_trades=new.status.value_counts().to_dict(),
        other_trades_reused=len(kept_trades),exam_usable=int(scores.loc[scores.split.eq('exam'),'usable'].sum())),ensure_ascii=False),flush=True)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument('--repair-catchup',action='store_true');args=parser.parse_args()
    if args.repair_catchup:repair_catchup()
    else:run()
