"""#23 producer hook only. Does not invoke the core daily, model, or account."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import argparse,json,sys,time
import numpy as np
import pandas as pd
from requests import RequestException

LOCAL=Path(__file__).resolve().parent;HERE=LOCAL.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(LOCAL))
from inputs import TARGETS,TZ,fetch_prices,attach_prev_close,decorate_core_quotes,PROVIDER
from market import Market,_active
import closing_sources
from inputs import save


def retry_quote(read):
    for attempt in range(4):
        try:return read()
        except (RequestException,ValueError,KeyError,TypeError):
            if attempt==3:raise
            time.sleep(2**attempt)


def prices(day):
    now=datetime.now(TZ)
    if day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):return dict(status='session_not_closed',day=day)
    bars=pd.read_parquet(LOCAL/'bars.parquet');etf=pd.read_parquet(LOCAL/'etf_daily.parquet');fresh=[];errors={}
    today=bars.loc[bars.day.eq(day)]
    raw_known=set(today.loc[today.close.gt(0),'symbol'])
    adj_known=set(today.loc[today.close_adj.gt(0),'symbol'])
    verified=day>='2026-11-12'
    evidence_path=LOCAL/'sources'/f'confirmed-close-{day}.json'
    evidence=json.loads(evidence_path.read_text('utf8')) if evidence_path.exists() else {}
    if verified:
        raw_known={s for s in raw_known if s in evidence and evidence[s]['close']==today.loc[today.symbol.eq(s),'close'].iloc[0]}
    if raw_known==set(TARGETS) and all(s in adj_known for s,v in TARGETS.items() if v['tradable']) and etf.loc[etf.day.eq(day),'symbol'].nunique()==7:
        return dict(status='ok',day=day,assets_today=len(today),existing_closed_prices_reused=True,errors={},quote_sources=evidence)
    def one(symbol):
        if symbol in raw_known:return symbol,None,None
        if verified:
            try:
                row,receipt=closing_sources.confirmed(symbol,day,TARGETS[symbol]['tradable'],
                    lambda:retry_quote(lambda:fetch_prices(symbol,day,LOCAL,start_override=day,require_end=True)))
                return symbol,(row,receipt),None
            except ValueError as exc:return symbol,None,str(exc)
        existing=etf.loc[etf.symbol.eq(symbol)&etf.day.eq(day)&etf.close.gt(0)]
        if len(existing):return symbol,existing.iloc[0][['symbol','day','open','high','low','close','volume','amount','observed_at']].to_dict(),None
        try:
            packet=retry_quote(lambda:fetch_prices(symbol,day,LOCAL,start_override=day,require_end=True))
            rows=[dict(r,observed_at=packet['observed_at']) for r in packet['rows'] if r['day']==day]
            if len(rows)!=1:raise ValueError('exact closed day unavailable')
            return symbol,rows[0],None
        except (RequestException,ValueError,KeyError,TypeError) as e:return symbol,None,str(e)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for symbol,row,error in pool.map(one,TARGETS):
            if error:errors[symbol]=error
            elif row:
                if verified:
                    row,evidence[symbol]=row
                fresh.append(row)
    if verified and errors:
        missing=list(errors)
        try:mx,source=closing_sources.mx_closes(missing,day,LOCAL)
        except (OSError,ImportError,ValueError,KeyError,TypeError,RequestException):mx={}
        for symbol in missing:
            if symbol not in mx:continue
            try:row=closing_sources.snapshot(symbol,day,True)
            except (RequestException,ValueError,KeyError,IndexError,OSError):continue
            places=3 if TARGETS[symbol]['tradable'] else 2
            if round(mx[symbol],places)!=round(row['close'],places):continue
            row['observed_at']=datetime.now(TZ).isoformat()
            evidence[symbol]=dict(symbol=symbol,day=day,close=row['close'],pair=['tencent','eastmoney_mx'],
                readings=dict(tencent=row,eastmoney_mx=dict(day=day,close=mx[symbol],source=str(source),
                    observed_at=row['observed_at'])))
            fresh.append(row);del errors[symbol]
    if verified:
        for row in fresh:row['close_sources']='+'.join(evidence[row['symbol']]['pair'])
        save(evidence_path,evidence)
    if fresh:bars=pd.concat([bars,pd.DataFrame(fresh)],ignore_index=True).drop_duplicates(['symbol','day'],keep='last')
    adjusted=[]
    for symbol in [s for s,v in TARGETS.items() if v['tradable'] and s not in adj_known]:
        try:
            try:packet=retry_quote(lambda:fetch_prices(symbol,day,LOCAL,adjustment=1,require_end=True))
            except (RequestException,ValueError,KeyError,TypeError):
                if not verified:raise
                packet=closing_sources.qfq(symbol,day)
                if symbol in evidence:evidence[symbol]['adjusted_source']=packet['source']
            adjusted.extend([dict(symbol=symbol,day=r['day'],**{k+'_adj':r[k] for k in ('open','high','low','close')},adjusted_observed_at=packet['observed_at']) for r in packet['rows']])
        except (RequestException,ValueError,KeyError,TypeError) as e:errors[symbol+'_qfq']=str(e)
    if adjusted:
        q=pd.DataFrame(adjusted).set_index(['symbol','day'])
        for c in ('open_adj','high_adj','low_adj','close_adj','adjusted_observed_at'):
            replacement=q[c].reindex(pd.MultiIndex.from_frame(bars[['symbol','day']])).to_numpy()
            bars[c]=pd.Series(replacement,index=bars.index).combine_first(bars[c] if c in bars else pd.Series(index=bars.index,dtype=float))
    calendar=(PROVIDER/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()
    bars=attach_prev_close(bars,calendar).sort_values(['symbol','day'])
    tmp=LOCAL/'bars.tmp.parquet';bars.to_parquet(tmp,index=False);tmp.replace(LOCAL/'bars.parquet')
    funds=bars.loc[bars.symbol.isin([s for s,v in TARGETS.items() if v['tradable']]),
        ['symbol','day','open','high','low','close','prev_close','volume','amount','observed_at']]
    funds=decorate_core_quotes(funds)
    if 'close_sources' in bars:
        saved_sources=bars.set_index(['symbol','day']).close_sources
        historical=saved_sources.reindex(pd.MultiIndex.from_frame(funds[['symbol','day']])).to_numpy()
        funds['source']=pd.Series(historical,index=funds.index).combine_first(funds.get('source',pd.Series(index=funds.index,dtype=object)))
    if verified:
        for symbol,receipt in evidence.items():
            funds.loc[funds.day.eq(day)&funds.symbol.eq(symbol),'source']='+'.join(receipt['pair'])
        save(evidence_path,evidence)
    funds.to_parquet(LOCAL/'etf_daily.parquet',index=False)
    funds.loc[funds.day.eq(day)].to_csv(LOCAL/f'etf-quotes-{day}.csv',index=False,encoding='utf-8-sig')
    coverage=pd.read_csv(LOCAL/'price_coverage.csv').set_index('symbol')
    for symbol,g in bars.groupby('symbol'):
        coverage.loc[symbol,'first']=g.day.min();coverage.loc[symbol,'last']=g.day.max();coverage.loc[symbol,'n']=len(g)
        coverage.loc[symbol,'observed_at']=g.loc[g.day.eq(g.day.max()),'observed_at'].iloc[0]
    coverage.reset_index().to_csv(LOCAL/'price_coverage.csv',index=False,encoding='utf-8-sig')
    return dict(status='ok' if not errors else 'partial',day=day,assets_today=int(bars.day.eq(day).sum()),errors=errors,quote_sources=evidence)


def append_profit_day(day,market):
    from features import parent_profit_asof
    from financials import CSRC_TO_INDEX,INDEX
    f=market.frame(day);p=parent_profit_asof(day).set_index('symbol')
    f=f.loc[_active(f)].copy();f['sector_index']=f.industry.astype(str).str[:3].map(CSRC_TO_INDEX)
    f['parent_yoy']=f.index.to_series().map(p.parent_netprofit_yoy_pct);f['period']=f.index.to_series().map(p.period)
    f['available_date']=f.index.to_series().map(p.available_date);rows=[]
    for symbol in INDEX:
        g=f.loc[f.sector_index.eq(symbol)];known=g.loc[g.parent_yoy.notna()]
        rows.append(dict(day=day,symbol=symbol,median_parent_yoy_pct=known.parent_yoy.median(),known_parent_yoy=len(known),
            known_classified_members=len(g),coverage=len(known)/len(g) if len(g) else np.nan,
            oldest_report_period=known.period.min() if len(known) else None,newest_report_period=known.period.max() if len(known) else None,
            max_available_date=known.available_date.max() if len(known) else None,
            membership_basis='dated_CSRC_TO_INDEX_proxy_NOT_exact_CSI_constituents',
            profit_basis='known_parent_profit_levels_same_period_prior_year'))
    path=LOCAL/'industry_profit.parquet';old=pd.read_parquet(path);new=pd.DataFrame(rows)
    pd.concat([old.loc[old.day.ne(day)],new],ignore_index=True).to_parquet(path,index=False)


def closing_quotes(day,market,held):
    status=prices(day)
    if status['status'] not in ('ok','partial'):return status
    errors=dict(status.get('errors',{}))
    evidence=dict(status.get('quote_sources',{}))
    for symbol in set(held)-set(TARGETS):
        def holding_close():
            frame=market.frame(day)
            if symbol not in frame.index or not frame.at[symbol,'close']>0:
                raise ValueError('missing held stock close: '+symbol)
        try:retry_quote(holding_close)
        except (ValueError,KeyError,TypeError) as exc:
            if day<'2026-11-12':
                errors[symbol]=str(exc)
                continue
            def no_primary():raise ValueError('core held close unavailable')
            try:
                _,receipt=closing_sources.confirmed(symbol,day,None,no_primary)
                evidence[symbol]=dict(receipt,held_fallback=True)
            except ValueError as error:errors[symbol]=str(error)
    critical=set(held)|{'SH000300','SZ399006'}
    fatal=sorted(k for k in errors if k.removesuffix('_qfq') in critical)
    if fatal:return dict(status='required_quotes_missing',day=day,errors=errors,fatal=fatal)
    return dict(status='ok',day=day,errors=errors,quote_sources=evidence)


def update(day,held=()):
    from environment import update_day
    from features import build as feature_build
    from playbook import generate_signals,BOOK,attach_live_day
    from candidates import export
    env=pd.read_parquet(HERE/'env_features.parquet');target=env.loc[env.date.eq(day)]
    if len(target)!=1 or pd.isna(target.iloc[0].source_observed_at):return dict(status='core_environment_not_ready',day=day)
    market=Market('forward')
    if not market.ready(day):return dict(status='core_closed_stock_packet_not_ready',day=day)
    quotes=closing_quotes(day,market,held)
    if quotes['status']!='ok':return quotes
    append_profit_day(day,market);feature_build()
    result=update_day(day,market)
    if result['status'] not in ('ok','existing_day_reused'):return result
    market=attach_live_day(market,day)
    signals,_=generate_signals(market,only_day=day)
    path=BOOK/'signals_daily.parquet';old=pd.read_parquet(path)
    if signals.empty:signals=old.iloc[:0].copy()
    pd.concat([old.loc[old.day.ne(day)],signals],ignore_index=True).to_parquet(path,index=False)
    packet=export(day,market=market)
    return dict(status='ok',day=day,cell=result.get('cell'),candidates=len(packet['candidates']),
                exam_recomputed=False,errors=quotes['errors'],quote_sources=quotes['quote_sources'])


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=['prices','update']);p.add_argument('--day',required=True)
    p.add_argument('--held',nargs='*',default=[]);a=p.parse_args()
    print(json.dumps(prices(a.day) if a.action=='prices' else update(a.day,a.held),ensure_ascii=False),flush=True)
