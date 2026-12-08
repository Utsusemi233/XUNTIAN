"""Rebuild only the fixed-parameter account after the fill-range bug.

One account run. Original candidates, ten fits and costs stay frozen. The old
training model had the same bug, so this is not a valid new rolling exam.
"""
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import pickle

import numpy as np
import pandas as pd

from engine import Parameters
from attribution import fill_price_audit
from kpl_exam import OUT,CAPITAL,END,corporate_actions,simulate,costs,save_json,performance

DEST=OUT/'correction'
OLD=OUT/'accounting-review'


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        while block:=stream.read(8*1024*1024):h.update(block)
    return h.hexdigest()


def inventory_assert(actual,expected,day):
    for s in set(actual)|set(expected):
        if abs(actual.get(s,0)-expected.get(s,0))>1e-7:
            raise AssertionError(f'Inventory continuity: {day} {s}')


def verify(bundle,stats,equity,trades,audit):
    price=fill_price_audit(bundle,pd.DataFrame(trades))
    if not price.new_price_range_check.all():raise AssertionError('Corrected fill is outside its bar or lacks one-tick crossing')
    for t in trades:
        if t['side']=='sell' and (t['buy_day']>=t['day'] or t['quantity']>t['sellable_before']):
            raise AssertionError('T+1 violation')
        parts=costs(t['day'],t['side'],t['price'],t['quantity'])
        if any(abs(t[k]-v)>.001 for k,v in parts.items()):raise AssertionError('Fee assumptions changed')
    consumed={}
    for l in audit.get('sell_lots',[]):
        if not l['lot_buy_day']<l['day'] or l['lot_available_day']>l['day']:raise AssertionError('Sold an unavailable lot')
        key=(l['day'],l['symbol'],l['origin_buy_day'])
        consumed[key]=consumed.get(key,0)+l['quantity']
    for t in trades:
        if t['side']=='sell' and abs(consumed.get((t['day'],t['symbol'],t['buy_day']),0)-t['quantity'])>1e-7:
            raise AssertionError('Filled sell is not fully covered by available lot consumption')
    positions={}
    for p in audit.get('positions',[]):positions.setdefault(p['day'],[]).append(p)
    fills={}
    for t in trades:fills.setdefault(t['day'],[]).append(t)
    previous_cash=CAPITAL;previous_inventory={};cash_error=0.;nav_error=0.
    for row in audit['days']:
        day=row['day'];inventory_assert(row['inventory_start'],previous_inventory,day)
        if abs(row['cash_start']-previous_cash)>.01:raise AssertionError('Cash reset between sessions')
        expected_cash=row['cash_start']+row['dividend_cash_paid']+row['sell_cash_credit']-row['buy_cash_debit']
        cash_error=max(cash_error,abs(row['cash_end']-expected_cash))
        if abs(row['cash_end']-expected_cash)>.01 or row['cash_end']<-.01:raise AssertionError('Cash continuity')
        q=dict(previous_inventory)
        for s,n in row['bonus_added'].items():q[s]=q.get(s,0)+n
        for t in fills.get(day,[]):q[t['symbol']]=q.get(t['symbol'],0)+t['quantity']*(1 if t['side']=='buy' else -1)
        inventory_assert(row['inventory_end'],q,day)
        snapshots=positions.get(day,[])
        inventory_assert({p['symbol']:p['quantity'] for p in snapshots},row['inventory_end'],day)
        for p in snapshots:
            if p['quantity']<0 or any(l['quantity']<0 for l in p['lots']):raise AssertionError('Negative inventory')
            if abs(sum(l['quantity'] for l in p['lots'])-p['quantity'])>1e-7:raise AssertionError('Lot quantity discontinuity')
        expected_nav=row['cash_end']+row['receivables']+sum(p['quantity']*p['mark'] for p in snapshots)
        nav_error=max(nav_error,abs(row['equity']-expected_nav))
        if abs(row['equity']-expected_nav)>.01:raise AssertionError('NAV identity')
        previous_cash=row['cash_end'];previous_inventory=row['inventory_end']
    if len(audit['days'])!=len(equity):raise AssertionError('Missing daily audit')
    return price,dict(checked_sessions=len(equity),checked_fills=len(trades),out_of_range_fills=0,
        t_plus_zero_fills=0,sold_quantity_fully_traced_to_available_lots=True,
        fees_match_original_assumptions=True,inventory_continuous=True,negative_inventory_rows=0,
        cash_continuous=True,max_cash_identity_error_cny=cash_error,max_nav_identity_error_cny=nav_error)


def follow_original_99(original,new,orders,decisions,positions):
    bad=pd.read_csv(OUT/'attribution/old-new-fill-check.csv')
    bad=bad.loc[bad.outside_observed_range].copy()
    bad=bad.merge(original[['day','symbol','buy_day','side','theme','parameter_id','reason']],
        on=['day','symbol','buy_day','side'],validate='one_to_one')
    rows=[]
    for r in bad.sort_values(['day','symbol','side']).itertuples():
        match=orders.loc[orders.day.eq(r.day)&orders.symbol.eq(r.symbol)&orders.side.eq(r.side)]
        if r.side=='sell':match=match.loc[match.buy_day.eq(r.buy_day)]
        exact=match.loc[match.theme.eq(r.theme)]
        if len(exact):match=exact
        same_cycle=new.loc[new.symbol.eq(r.symbol)&new.buy_day.eq(r.buy_day)]
        old_cycle_opened=bool((same_cycle.side=='buy').any())
        if len(match) and match.reject_reason.eq('limit_outside_bar').any():outcome='rejected_by_fixed_price_range'
        elif r.side=='sell' and not old_cycle_opened:outcome='old_position_never_opened_in_new_chain'
        elif len(match):outcome=';'.join(sorted(set(match.reject_reason.fillna(match.status))))
        elif r.side=='sell':
            d=decisions.loc[decisions.day.eq(r.day)&decisions.symbol.eq(r.symbol)&decisions.buy_day.eq(r.buy_day)]
            outcome='no_sell_quantity_at_that_date' if len(d) else 'old_cycle_already_closed_or_not_held'
        else:outcome='old_candidate_not_reached_in_new_chain'
        later_buy=new.loc[new.symbol.eq(r.symbol)&new.side.eq('buy')&new.day.ge(r.day)]
        later_sell=same_cycle.loc[same_cycle.side.eq('sell')&same_cycle.day.ge(r.day)]
        current=positions.loc[positions.day.eq(r.day)&positions.symbol.eq(r.symbol)]
        rows.append(dict(day=r.day,symbol=r.symbol,side=r.side,old_buy_day=r.buy_day,old_quantity=r.quantity,
            old_price=r.old_fill_price,day_low=r.day_low,day_high=r.day_high,old_theme=r.theme,
            outcome=outcome,new_matching_attempts=len(match),
            new_attempt_reasons=';'.join(sorted(set(match.reject_reason.dropna()))) if len(match) else None,
            old_cycle_opened_in_new_chain=old_cycle_opened,
            new_end_day_quantity=float(current.quantity.sum()),
            first_later_new_buy=later_buy.day.iloc[0] if len(later_buy) else None,
            first_later_same_cycle_sell=later_sell.day.iloc[0] if len(later_sell) else None,
            later_same_cycle_sell_price=float(later_sell.price.iloc[0]) if len(later_sell) else None))
    result=pd.DataFrame(rows)
    if len(result)!=99:raise AssertionError('Expected exactly the original 99 price violations')
    return result


def trade_chain_diff(original,new):
    keys=['day','symbol','side','buy_day','theme','parameter_id']
    if original.duplicated(keys).any() or new.duplicated(keys).any():raise ValueError('Ambiguous fill identity')
    joined=original[keys+['quantity','price','fee']].merge(new[keys+['quantity','price','fee']],
        on=keys,how='outer',suffixes=('_old','_new'),indicator=True,validate='one_to_one')
    common=joined.loc[joined._merge.eq('both')]
    result=dict(common_fill_identities=len(common),old_fills_not_repeated=int(joined._merge.eq('left_only').sum()),
        new_fill_identities=int(joined._merge.eq('right_only').sum()),
        common_fills_with_changed_quantity=int((common.quantity_old-common.quantity_new).abs().gt(.000001).sum()),
        common_fills_with_changed_price=int((common.price_old-common.price_new).abs().gt(.000001).sum()),
        old_total_notional=float((original.quantity*original.price).sum()),
        new_total_notional=float((new.quantity*new.price).sum()))
    return joined,result


def run():
    DEST.mkdir(parents=True,exist_ok=True)
    if (DEST/'run.json').exists():
        print('Existing correction is complete; read correction/run.json. No account rerun.')
        return
    originals=[OUT/'fits.json',OUT/'costs.json',OLD/'summary.json',OLD/'trades.parquet',OLD/'equity.csv']
    before={str(p):digest(p) for p in originals}
    fits=json.loads((OUT/'fits.json').read_text('utf8'))
    if len(fits)!=10:raise ValueError('Original ten fits required')
    (DEST/'fits-frozen.json').write_bytes((OUT/'fits.json').read_bytes())
    (DEST/'costs-frozen.json').write_bytes((OUT/'costs.json').read_bytes())
    fee=json.loads((OUT/'costs.json').read_text('utf8'))
    if (fee['commission_rate'],fee['minimum_commission'],fee['slippage_rate'],fee['transfer_fee_rate'])!=(.0003,5.,.001,.00001):
        raise ValueError('Original fee assumptions do not match unchanged simulator')
    cache=OUT/'prepared.pkl'
    cache_hash=digest(cache)
    with cache.open('rb') as stream:b=pickle.load(stream)
    # Reproduce the canonical corporate actions used by accounting-review;
    # candidates, state paths and all native price arrays remain untouched.
    b['corporate']=corporate_actions(b['days'],b['symbols'],DEST)
    if digest(DEST/'corporate-action-conflicts.csv')!=digest(OLD/'corporate-action-conflicts.csv'):
        raise ValueError('Corporate-action input differs from original reviewed account')
    chosen={r['fold']:Parameters(**r['parameters']) for r in fits}
    b['parameter_ids']={repr(asdict(chosen[r['fold']])):r['selected_parameter_id'] for r in fits}
    select=lambda day:chosen[str(pd.Timestamp(day).to_period('Q'))]
    audit={}
    stats,equity,trades,rejections,gaps=simulate(b,'2024-01-01',END,select,True,audit=audit)
    price,checks=verify(b,stats,equity,trades,audit)
    new=pd.DataFrame(trades);e=pd.DataFrame(equity)
    original=pd.read_parquet(OLD/'trades.parquet');old_e=pd.read_csv(OLD/'equity.csv')
    original_summary=json.loads((OLD/'summary.json').read_text('utf8'))
    frames={}
    for kind,rows in audit.items():
        f=pd.DataFrame(rows)
        for c in f:
            if f[c].map(lambda x:isinstance(x,(dict,list))).any():
                f[c]=f[c].map(lambda x:json.dumps(x,ensure_ascii=False) if isinstance(x,(dict,list)) else x)
        f.to_csv(DEST/(kind+'.csv'),index=False,encoding='utf-8-sig')
        frames[kind]=pd.DataFrame(rows)
    outcomes=follow_original_99(original,new,frames['orders'],frames['sell_decisions'],frames['positions'])
    outcomes.to_csv(DEST/'original-99-followthrough.csv',index=False,encoding='utf-8-sig')
    merged=e.merge(old_e[['day','equity','cash','receivables','positions']],on='day',suffixes=('_new','_old'),validate='one_to_one')
    merged['equity_difference']=merged.equity_new-merged.equity_old
    merged['cash_difference']=merged.cash_new-merged.cash_old
    merged.to_csv(DEST/'old-new-daily.csv',index=False,encoding='utf-8-sig')
    difference=merged.loc[merged.equity_difference.abs().gt(.01)|merged.cash_difference.abs().gt(.01)]
    first_day=difference.day.iloc[0] if len(difference) else None
    first_bad=pd.read_csv(OUT/'attribution/old-new-fill-check.csv').query('outside_observed_range').day.min()
    if first_day!=first_bad:raise AssertionError('Ledger diverged before/after the first known fill-price error')
    columns=['day','symbol','side','quantity','price','fee','buy_day','reason','parameter_id']
    old_prefix=original.loc[original.day.lt(first_day),columns].reset_index(drop=True)
    new_prefix=new.loc[new.day.lt(first_day),columns].reset_index(drop=True)
    pd.testing.assert_frame_equal(old_prefix,new_prefix,check_dtype=False,check_exact=False,rtol=0,atol=.000001)
    checks['identical_trades_before_first_price_error']=True
    checks['first_divergence_day']=first_day
    for p in originals:
        if digest(p)!=before[str(p)]:raise AssertionError('Original account or fits were overwritten')
    save_json(DEST/'summary.json',stats);save_json(DEST/'checks.json',checks)
    e.to_csv(DEST/'equity.csv',index=False,encoding='utf-8-sig');new.to_parquet(DEST/'trades.parquet',index=False)
    new.to_csv(DEST/'trades.csv',index=False,encoding='utf-8-sig');price.to_csv(DEST/'fill-price-check.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(rejections).to_csv(DEST/'t-plus-one-rejections.csv',index=False,encoding='utf-8-sig')
    quarter=[];old_prior=CAPITAL;new_prior=CAPITAL
    for fit in fits:
        oldpart=old_e.loc[old_e.day.between(fit['test_start'],fit['test_end'])]
        newpart=e.loc[e.day.between(fit['test_start'],fit['test_end'])]
        for label,part,capital in [('original_problem_account',oldpart,old_prior),('fixed_fit_correction',newpart,new_prior)]:
            m=performance(part.equity,capital,part.day.iloc[0],part.day.iloc[-1])
            quarter.append(dict(fold=fit['fold'],parameter_id=fit['selected_parameter_id'],account=label,**m,
                interpretation='diagnostic_not_independent_exam'))
        old_prior=float(oldpart.equity.iloc[-1]);new_prior=float(newpart.equity.iloc[-1])
    pd.DataFrame(quarter).to_csv(DEST/'quarter-comparison.csv',index=False,encoding='utf-8-sig')
    comparison=[]
    for name,s in [('original_problem_account',original_summary),('fixed_fit_correction',stats)]:
        comparison.append(dict(account=name,**{k:s[k] for k in ('terminal','total_return','annual_return','maximum_drawdown','fills','buys','sells','fees','mean_stock_exposure')},
            diagnostic_only=True))
    pd.DataFrame(comparison).to_csv(DEST/'comparison.csv',index=False,encoding='utf-8-sig')
    chain,chain_stats=trade_chain_diff(original,new)
    chain.to_csv(DEST/'trade-chain-diff.csv',index=False,encoding='utf-8-sig')
    run=dict(status='completed_fixed_fit_diagnostic_correction',account_runs=1,training_runs=0,
        parameter_selection_runs=0,model_calls=0,original_files_unchanged=before,prepared_input_sha256=cache_hash,
        frozen_fits_sha256=before[str(OUT/'fits.json')],frozen_costs_sha256=before[str(OUT/'costs.json')],
        first_divergence_day=first_day,original_99_outcomes=outcomes.outcome.value_counts().to_dict(),
        terminal_difference=stats['terminal']-original_summary['terminal'],
        trade_chain_changes=chain_stats,
        interpretation='Original training may contain the same fill bug. Fixed old fits cannot substitute for a complete valid rolling examination.',
        independent_validation=False,tests=checks)
    save_json(DEST/'run.json',run)
    print(json.dumps(dict(status=run['status'],terminal=stats['terminal'],annual=stats['annual_return'],
        maximum_drawdown=stats['maximum_drawdown'],fills=stats['fills'],original_99_outcomes=run['original_99_outcomes'],
        first_divergence_day=first_day),ensure_ascii=False))


if __name__=='__main__':run()
