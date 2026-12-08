"""Small #23 candidate files for the actual trader consumer, not a total JSON."""
from pathlib import Path
from datetime import datetime
from contextlib import closing
import json,sys,argparse,sqlite3
import numpy as np
import pandas as pd

LOCAL=Path(__file__).resolve().parent;HERE=LOCAL.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(LOCAL))
from inputs import TZ,fetch_prices,save
from playbook import BOOK,MODES,COMMON,attach_live_day
from market import Market


def held_symbols(path=HERE.parent/'trader/books.sqlite'):
    path=Path(path)
    if not path.exists():return set()
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        states=db.execute('SELECT state FROM books').fetchall()
    return {lot['symbol'] for (text,) in states for lot in json.loads(text).get('lots',[]) if float(lot['quantity'])>0}


def indicator_row(day,symbol,market,chart):
    """Same raw-CNY MA for a fresh candidate or a held-but-untriggered lot."""
    at=datetime.now(TZ).isoformat();row=dict(symbol=symbol,day=day,ma10=None,ma60=None,signal_low=None,
        source_observed_at=None,calculated_at=at,indicator_status='price_history_unavailable')
    if symbol in market._symbols and market.ready(day):
        f=market.frame(day)
        if symbol not in f.index:return row
        f=f.loc[symbol];factor=float(f.factor)
        if not np.isfinite(factor) or factor<=0:return row
        row['signal_low']=float(f.low/factor)
        t=market._dates.get(day);j=market._symbols[symbol]
        for n in (10,60):
            v=market.data['close'][max(0,t-n+1):t+1,j] if t is not None else []
            row[f'ma{n}']=float(np.mean(v)/factor) if len(v)==n and np.isfinite(v).all() else None
        if day in getattr(market,'_obs',{}):row['source_observed_at']=market._obs[day][1].get('observed_at')
        row['indicator_status']='ok' if row['ma10'] is not None else 'insufficient_price_history'
    elif (symbol,day) in chart.index:
        f=chart.loc[(symbol,day)]
        if pd.isna(f.get('close_adj')) or f.close<=0:return row
        history=chart.loc[symbol].loc[:day];factor=float(f.close_adj/f.close)
        row['signal_low']=float(f.low);row['source_observed_at']=f.observed_at
        for n in (10,60):
            value=history.close_adj.rolling(n,min_periods=n).mean().iloc[-1]/factor
            row[f'ma{n}']=float(value) if pd.notna(value) else None
        row['indicator_status']='ok' if row['ma10'] is not None else 'insufficient_price_history'
    return row


def json_value(value):
    if isinstance(value,dict):return {k:json_value(v) for k,v in value.items()}
    if isinstance(value,list):return [json_value(v) for v in value]
    if value is None or pd.isna(value):return None
    return value.item() if isinstance(value,np.generic) else value


def index_context(day):
    bars=pd.read_parquet(LOCAL/'bars.parquet')
    hs=bars.loc[bars.symbol.eq('SH000300')].set_index('day').sort_index()
    if day not in hs.index:
        now=datetime.now(TZ)
        if day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):return None
        packet=fetch_prices('SH000300',day,LOCAL,start_override=day)
        hs=pd.concat([hs,pd.DataFrame([dict(r,observed_at=packet['observed_at']) for r in packet['rows']]).set_index('day')]).sort_index()
    through=hs.loc[:day];r=through.iloc[-1]
    if r.name!=day:return None
    prior_low=through.low.shift(1).rolling(60,min_periods=60).min().iloc[-1]
    ma20=through.close.rolling(20,min_periods=20).mean().iloc[-1]
    return dict(day=day,close=float(r.close),prior60_low=float(prior_low),ma20=float(ma20),
        break_prior60=bool(r.close<prior_low) if pd.notna(prior_low) else None,
        restore_ma20=bool(r.close>=ma20) if pd.notna(ma20) else None,observed_at=r.observed_at)


def export(day,out=BOOK,market=None):
    out=Path(out);at=datetime.now(TZ).isoformat()
    signals=pd.read_parquet(out/'signals_daily.parquet');signals=signals.loc[signals.day.eq(day)&signals.instrument_kind.ne('index_proxy')]
    scores=pd.read_csv(out/'exam_scores.csv')
    env=pd.read_parquet(HERE.parent/'trader/env/labels.parquet');today=env.loc[env.day.eq(day)]
    cell=today.iloc[0].cell if len(today)==1 else None
    rows=[];quote_rows=[];market=attach_live_day(market or Market('forward'),day)
    chart=pd.read_parquet(LOCAL/'bars.parquet').set_index(['symbol','day'])
    modes={m['pattern_id']:dict(COMMON,**m) for m in MODES}
    for r in signals.to_dict('records'):
        mode=modes[r['pattern_id']];symbol=r['symbol'];stock=r['instrument_kind']=='stock'
        indicator=indicator_row(day,symbol,market,chart);low=indicator['signal_low']
        if low is None:continue
        exit_rules={}
        if r['pattern_id']=='mainline-ma-pullback':exit_rules={'close_below_field':'ma10'}
        elif r['pattern_id']=='prosperity-trend':exit_rules={'close_below_field':'ma60'}
        elif r['pattern_id']!='rule-j-goodprice':exit_rules={'close_below':low}
        g=scores.loc[scores.split.eq('exam')&scores.pattern_id.eq(r['pattern_id'])&scores.env_cell.eq(r['env_cell'])&scores.instrument_kind.eq(r['instrument_kind'])]
        if stock:g=g.loc[g.band.eq(r['band'])]
        grade=g.iloc[0] if len(g)==1 else None
        rows.append(dict(symbol=symbol,pattern_id=r['pattern_id'],sleeve=r['sleeve'],triggered=True,
            usable=False,env_cell=cell,card_id=None,grade_reason='legacy_fixed_split_pending_rolling25',
            setup=f"{mode['name']}收盘条件触发；原信号日{day}"+(f"；行业{r['industry']}" if pd.notna(r.get('industry')) else ''),
            target_weight=.05 if stock else .10,max_open_gap=float(r['max_open_gap']),
            exit_rules=exit_rules,stop_loss_pct=mode['stop_loss_pct'],take_profit_pct=None,
            max_holding_sessions=mode['max_holding_sessions'],action='set_target',
            n=int(grade.n) if grade is not None else 0,mean_net=grade.mean_net if grade is not None else None,
            trimmed_mean=grade.trimmed_mean if grade is not None else None,
            qualification_available_at=grade.qualification_available_at if grade is not None else None,
            tradable=True,band=int(r['band']) if stock else None))
        quote_rows.append(indicator)
    already={r['symbol'] for r in quote_rows}
    for symbol in sorted(held_symbols()-already):quote_rows.append(indicator_row(day,symbol,market,chart))
    macro=pd.read_parquet(LOCAL/'macro_features.parquet');macro=macro.loc[macro.day.eq(day)]
    if len(macro)==1 and pd.notna(macro.iloc[0].li_defense):
        defense=bool(macro.iloc[0].li_defense)
        rows.append(dict(symbol='SH515080' if defense else 'SH510300',pattern_id='rule-li-defense',sleeve='core',
            triggered=True,usable=False,env_cell=cell,card_id=None,setup='进攻转防御条件为真' if defense else '防御组合条件为假',
            target_weight=.60,max_open_gap=.03,exit_rules={},stop_loss_pct=None,take_profit_pct=None,max_holding_sessions=None,
            action='set_target',n=0,mean_net=None,trimmed_mean=None,grade_reason='allocation_book_pending',tradable=True))
    context=index_context(day)
    if context is not None and (context['break_prior60'] or context['restore_ma20']):
        reduce=context['break_prior60']
        rows.append(dict(symbol='SH510300',pattern_id='index-gates',sleeve='core',triggered=True,usable=False,
            env_cell=cell,card_id=None,setup='沪深300跌破前60日最低点' if reduce else '沪深300收盘站上20日线',
            target_weight=.30 if reduce else .60,max_open_gap=.03,exit_rules={},stop_loss_pct=None,take_profit_pct=None,
            max_holding_sessions=None,action='reduce_core_cap' if reduce else 'restore_core_cap',n=0,mean_net=None,
            trimmed_mean=None,grade_reason='allocation_overlay_account_result_pending',tradable=True))
    packet=dict(day=day,available_at=datetime.now(TZ).isoformat(),exam_ready=False,candidates=json_value(rows),
        qualification_source='legacy_fixed_split_pending_rolling25',
        environment_available=len(today)==1,index_context=json_value(context),
        missing_inputs=[] if len(today)==1 else ['same_day_environment_pending_core_close_packet'],
        note='Index research proxies are not executable candidates; card_id is supplied only by active-card owner.')
    save(out/f'candidates-{day}.json',packet)
    pd.DataFrame(quote_rows,columns=['symbol','day','ma10','ma60','signal_low','source_observed_at','calculated_at','indicator_status']).to_csv(out/f'quotes-indicators-{day}.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(day=day,candidates=len(rows),env_cell=cell,path=str(out/f'candidates-{day}.json')),ensure_ascii=False),flush=True)
    return packet


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--day',required=True);args=parser.parse_args();export(args.day)
