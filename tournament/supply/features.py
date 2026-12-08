"""Observed plan-flow subtotals, not estimates of unobserved market announcements."""
from bisect import bisect_right
from collections import defaultdict
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from long_inputs import CSRC_TO_INDEX, INDEX

VARIANTS = ('disclosed', 'with_est')
AMOUNTS = ('sell_upper_yuan', 'sell_upper_yuan_est', 'buyback_lower_yuan', 'increase_lower_yuan')
FEATURE_PATH = HERE/'observed-features.parquet'


def industry_lookup():
    source = json.loads((ROOT.parent/'handoff/claude/industry_by_date.json').read_text('utf8'))
    snapshots = defaultdict(dict)
    for r in source['industry']:
        if r.get('vendor_date', '') <= r['as_of']:
            snapshots[r['as_of']][r['symbol']] = CSRC_TO_INDEX.get(str(r.get('industry'))[:3])
    dates = sorted(snapshots)
    def lookup(day, symbol):
        i = bisect_right(dates, day)-1
        return snapshots[dates[i]].get(symbol) if i >= 0 else None
    return lookup


def denominators():
    market = pd.read_csv(HERE/'free-float-market-coverage.csv')
    market['scope'] = 'market'
    groups = pd.read_csv(HERE/'free-float-industry-coverage.csv.gz')
    groups['scope'] = groups.industry.str[:3].map(CSRC_TO_INDEX)
    fields = ['price_observed', 'free_covered', 'covered_subtotal_yuan']
    groups = groups.dropna(subset=['scope']).groupby(['day','scope'],as_index=False)[fields].sum(min_count=1)
    return pd.concat([market[['day','scope',*fields]],groups],ignore_index=True).rename(
        columns={'covered_subtotal_yuan':'observed_free_float_yuan'})


def observed_flows(plans, calendar, lookup):
    """Unknown amounts remain null; only quantified documents enter each signed subtotal."""
    plans = plans.drop_duplicates(['id','symbol','category']).copy()
    if 'duplicate_plan_of' in plans:
        plans = plans[plans.duplicate_plan_of.fillna('').eq('')].copy()
    for column in AMOUNTS:
        if column not in plans:plans[column] = np.nan
        plans[column] = pd.to_numeric(plans[column],errors='coerce')
        plans.loc[~np.isfinite(plans[column]) | (plans[column]<0),column] = np.nan
    plans = plans.loc[plans.usable_session.isin(calendar)].copy()
    plans['index_scope'] = [lookup(str(d),s) for d,s in zip(plans.usable_session,plans.symbol)]
    market = plans.assign(scope='market')
    sector = plans.dropna(subset=['index_scope']).assign(scope=lambda f:f.index_scope)
    scoped = pd.concat([market,sector],ignore_index=True)
    result = []
    for variant in VARIANTS:
        f = scoped.copy()
        sell = f.sell_upper_yuan
        estimated = f.category.eq('减持') & sell.isna() & f.sell_upper_yuan_est.notna()
        if variant == 'with_est':sell = sell.combine_first(f.sell_upper_yuan_est)
        amount = pd.Series(np.nan,index=f.index)
        for category, values, sign in [('减持',sell,1),('回购',f.buyback_lower_yuan,-1),('增持',f.increase_lower_yuan,-1)]:
            mask = f.category.eq(category)
            amount.loc[mask] = values.loc[mask]*sign
        f['signed_quantified_yuan'] = amount
        f['known'] = amount.notna().astype(int)
        f['missing'] = amount.isna().astype(int)
        f['estimated'] = (estimated & (variant=='with_est')).astype(int)
        grouped = f.groupby(['usable_session','scope'],sort=True)
        for (day,scope), rows in grouped:
            # min_count keeps a day with only unknown amounts unknown, rather than zero.
            row = dict(day=day,scope=scope,variant=variant,plan_count=len(rows),
                quantified_count=int(rows.known.sum()),missing_amount_count=int(rows.missing.sum()),
                estimated_count=int(rows.estimated.sum()),
                observed_net_yuan=rows.signed_quantified_yuan.sum(min_count=1))
            # Separate disclosed and estimated amounts in the exported data as requested.
            for column in AMOUNTS:
                row[column] = rows[column].sum(min_count=1)
            result.append(row)
    return pd.DataFrame(result)


def rank_windows(frame, calendar):
    """Fixed 250 exchange-session window; rank only observed values, recording their count."""
    parts = []
    for (_, _), group in frame.groupby(['scope','variant'],sort=False):
        g = group.set_index('day').reindex(calendar)
        values = g.observed_net_supply
        window = values.rolling(250,min_periods=1)
        g['window_valid_days'] = window.count().astype(int)
        pct = window.rank(method='max',pct=True)*100
        pct.iloc[:249] = np.nan
        g['percentile'] = pct.where(values.notna())
        g['supply_band'] = np.select([g.percentile.lt(20),g.percentile.gt(80)],['low','high'],default='middle')
        g.loc[g.percentile.isna(),'supply_band'] = None
        parts.append(g.reset_index())
    return pd.concat(parts,ignore_index=True)


def build(plans, denominator, calendar, lookup, *, coverage_end, coverage_start='2020-08-01', covered_days=None):
    flows = observed_flows(plans,calendar,lookup)
    grid = pd.MultiIndex.from_product([calendar,['market',*INDEX],VARIANTS],names=['day','scope','variant']).to_frame(index=False)
    frame = grid.merge(flows,on=['day','scope','variant'],how='left',validate='one_to_one')
    frame = frame.merge(denominator,on=['day','scope'],how='left',validate='many_to_one')
    observed = frame.day.between(coverage_start,coverage_end)
    if covered_days is not None:observed &= frame.day.isin(covered_days)
    no_indexed_plan = observed & frame.plan_count.isna()
    # Zero means no matching plan in the observed index; it never fills a missing amount.
    frame.loc[no_indexed_plan,['plan_count','quantified_count','missing_amount_count','estimated_count','observed_net_yuan']] = 0
    frame['observed_net_supply'] = frame.observed_net_yuan / frame.observed_free_float_yuan
    frame.loc[~observed | frame.observed_free_float_yuan.le(0),'observed_net_supply'] = np.nan
    frame['available_at'] = frame.day+'T20:10:00+08:00'
    frame['scope_kind'] = np.where(frame.scope.eq('market'),'observed_plan_index','csrc_industry_proxy')
    frame = rank_windows(frame,calendar)
    return frame


def main():
    from event_source import HISTORY_END
    plans = pd.read_csv(HERE/'plan-amounts.csv.gz',dtype={'id':str,'symbol':str})
    denominator = denominators()
    calendar = sorted(denominator.day.unique())
    result = build(plans,denominator,calendar,industry_lookup(),coverage_end=HISTORY_END.isoformat())
    temp = FEATURE_PATH.with_suffix('.tmp.parquet');result.to_parquet(temp,index=False);temp.replace(FEATURE_PATH)
    summary = result.groupby(['variant','scope']).agg(days=('day','size'),
        days_with_value=('observed_net_supply','count'),days_with_band=('supply_band','count'),
        quantified_plans=('quantified_count','sum'),missing_plans=('missing_amount_count','sum'),
        window_min=('window_valid_days','min'))
    print(summary.to_string())


if __name__ == '__main__':main()
