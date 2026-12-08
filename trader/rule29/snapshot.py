"""Current dated KPL observation entry point; CSRC reference is explicit legacy."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1]
sys.path.insert(0, str(HERE))
from engine import VERSION, Parameters, mainline_step, rank_leaders, entry_candidates


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(x) for x in value]
    if isinstance(value, np.generic):
        value = value.item()
    return None if isinstance(value, float) and not np.isfinite(value) else value


def local_package_summary():
    root = WORK / 'trader/data/sources/tushare_channel/packages'
    return {api: {k: v for k, v in json.loads((root / api / 'source.json').read_text('utf8')).items()
                  if k in ('rows', 'days', 'first_day', 'last_day', 'local_verified_at', 'interpretation', 'data')}
            for api in ('kpl_list', 'limit_list_d', 'kpl_concept_cons')}


def csrc_observations(market, day):
    """Measured CSRC proxy directions; never relabel a CSRC group as a KPL theme."""
    f = market.frame(day).copy()
    active = f.index.str.startswith(('SH60', 'SH68', 'SZ00', 'SZ30', 'BJ')) & f['close'].gt(0) & f['prev_close'].gt(0) & f['amount'].gt(0)
    f = f.loc[active].copy()
    f['day_return'] = f['close'] / f['prev_close'] - 1
    f['up'] = f['close'].gt(f['prev_close'])
    f['limit_up'] = (f['close'] - f['upper']).abs().le(f['factor'].abs() * .0051)
    total_amount = f['amount'].sum()
    total_up = f['limit_up'].sum()
    market_return = f['day_return'].mean()
    g = f.dropna(subset=['industry']).groupby('industry').agg(
        amount=('amount', 'sum'), members=('close', 'size'), diffusion=('up', 'mean'),
        limit_ups=('limit_up', 'sum'), sector_return=('day_return', 'mean'))
    g['amount_share'] = g['amount'] / total_amount
    g['limit_concentration'] = g['limit_ups'] / total_up if total_up else np.nan
    g['relative_strength'] = g['sector_return'] - market_return
    return f, g


def prepare_csrc_reference(day, as_of=None, out=None, parameters=None, setups=None):
    cutoff = as_of or datetime.now(timezone(timedelta(hours=8))).isoformat()
    if datetime.fromisoformat(cutoff).tzinfo is None:
        raise ValueError('as_of must include timezone')
    sys.path.insert(0, str(WORK / 'tournament'))
    from market import Market
    market = Market(mode='forward', as_of=datetime.fromisoformat(cutoff))
    i = market.calendar.index(day)
    previous_day = market.calendar[i - 1]
    stock_frame, sectors = csrc_observations(market, day)
    _, prior = csrc_observations(market, previous_day)
    sector_snapshot = market._industry_days[bisect_right(market._industry_days, day) - 1]
    sys.path.insert(0, str(WORK / 'tournament/midline19'))
    feature = module('rule29_features', WORK / 'tournament/midline19/features.py')
    profits = feature.parent_profit_asof(day).set_index('symbol')
    reference_path = WORK / 'trader/allocation29a/latest.json'
    ref = json.loads(reference_path.read_text('utf8'))
    volume = ref['components'] if ref['signal_day'] == day and datetime.fromisoformat(ref['data_cutoff']) <= datetime.fromisoformat(cutoff) else {}
    collector = module('rule29_kpl', WORK / 'trader/data/kpl/collector.py')
    kpl = collector.read_sectors(day, as_of=cutoff)
    kpl_prior = collector.read_sectors(previous_day, as_of=cutoff)
    prior_kpl = {x['code']: x for x in kpl_prior['rows']} if kpl_prior else {}
    kpl_rows = []
    for row in kpl['rows'] if kpl else []:
        before = prior_kpl.get(row['code'])
        kpl_rows.append(dict(row, strength_rising=(row['strength'] > before['strength']) if before else None,
                             status='measured_strength_only_membership_metrics_missing'))
    # Sort actual strength values; source response position is not a ranking.
    kpl_rows.sort(key=lambda x: (-x['strength'], x['code']))
    states, leaders = [], []
    for sector, row in sectors.iterrows():
        before = prior.loc[sector] if sector in prior.index else None
        def rising(key):
            return bool(row[key] > before[key]) if before is not None and pd.notna(row[key]) and pd.notna(before[key]) else None
        members = stock_frame.loc[stock_frame['industry'].eq(sector)]
        top_symbol = members.sort_values(['day_return', 'amount'], ascending=False).index[0]
        leader = members.loc[top_symbol]
        facts = dict(day=day, previous_session_day=previous_day, sector_id='csrc:' + sector,
            source_kind='dated_CSRC_proxy_not_KPL_theme', source='Market.frame: daily_ohlc.npz plus archived forward closing packets',
            available_at=None, strength_rising=None, share_rising=rising('amount_share'),
            limit_concentration_rising=rising('limit_concentration'), diffusion_rising=rising('diffusion'),
            relative_strength_rising=rising('relative_strength'),
            leading_relative_strength=bool(row['relative_strength'] == sectors['relative_strength'].max()),
            leader_divergence=None, sector_intact=None, diffusion_reversing=(None if rising('diffusion') is None else bool(row['diffusion'] < before['diffusion'])),
            amount_share=float(row['amount_share']), share_peak=None,
            leader_structure_broken=None)
        state = mainline_step(facts, parameters=parameters or Parameters())
        state.update(measurements=clean(row.to_dict()), membership_day=sector_snapshot)
        states.append(state)
        pool = []
        for symbol, stock in members.iterrows():
            p = profits.loc[symbol].to_dict() if symbol in profits.index else {}
            pool.append(dict(symbol=symbol, instrument_kind='stock', relative_strength=float(stock.day_return - row['sector_return']),
                amount=float(stock.amount), day_return=float(stock.day_return), first_limit_time=None,
                financial_not_dragging=None, financial_basis='interpretation_not_defined',
                parent_netprofit=p.get('PARENTNETPROFIT'), parent_netprofit_yoy_pct=p.get('parent_netprofit_yoy_pct'),
                financial_available_date=p.get('available_date'), membership_day=sector_snapshot,
                price_raw_yuan=float(stock['close'] / stock['factor'])))
        leaders.extend(entry_candidates(rank_leaders(pool, state), volume, setups, parameters))
    output = Path(out) if out else HERE / 'output'
    output.mkdir(parents=True, exist_ok=True)
    recognized = [x for x in leaders if x['recognizable']]
    unmapped=stock_frame.loc[stock_frame.industry.isna() | stock_frame.industry.eq('')].copy()
    timestamp = datetime.now(timezone(timedelta(hours=8))).isoformat()
    result = dict(version=VERSION, day=day, generated_at=timestamp, as_of=cutoff,
        role='measured_research_candidates_not_execution_orders', mainline_states=states,
        market_visibility='Market(as_of) enforces archived source cutoff; no synthetic exact publication time assigned to aggregates',
        kpl_strength=kpl_rows, kpl_source=None if not kpl else {k: kpl[k] for k in ('source_path', 'available_at', 'mode')},
        volume_reference=volume, candidates=recognized, scored_universe_count=len(leaders),
        source_stock_count=len(stock_frame),unmapped_stock_count=len(unmapped),
        unmapped_stock_role='watch_pending_dated_membership; not silently assigned a sector',packages=local_package_summary(),
        state_scope='CSRC proxies and KPL sectors are separate; no crosswalk inferred',
        parameter_grid_status='appendix_grid_available_32_combinations_not_fitted', model_calls=0,
        account_writes=False, new_return_examination=False)
    (output / (day + '.json')).write_text(json.dumps(clean(result), ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf8')
    pd.DataFrame([dict(sector_id=x['sector_id'], state=x['state'], confirmation=x['confirmation'],
        strengthening_streak=x['strengthening_streak'], **x['measurements']) for x in states]).to_csv(output / 'states.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame([{k: v for k, v in x.items() if not isinstance(v, (dict, list))} for x in leaders]).to_csv(output / 'scored-universe.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame([{k: v for k, v in x.items() if not isinstance(v, (dict, list))} for x in recognized]).to_csv(output / 'candidates.csv', index=False, encoding='utf-8-sig')
    unmapped[['day_return','amount','industry']].to_csv(output/'unmapped-stocks.csv',index=True,encoding='utf-8-sig')
    summary = dict(day=day, file=str(output / (day + '.json')), csrc_sectors=len(states),
        kpl_sectors=len(kpl_rows), source_stocks=len(stock_frame),unmapped_stocks=len(unmapped),
        scored_universe=len(leaders), stock_candidates=len(recognized), ready=sum(x['ready'] for x in recognized),
        model_calls=0, return_examination=False)
    print(json.dumps(summary, ensure_ascii=False))
    return result


def prepare(day, as_of=None, out=None, parameters=None, setups=None):
    """Current producer: dated KPL observations, never the CSRC prototype."""
    if parameters is not None or setups is not None:
        raise ValueError('This observation producer does not select parameters or authorize setups')
    if __package__:
        from .observation import build
    else:
        from observation import build
    return build(day,as_of,out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--as-of')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    prepare(args.day, args.as_of, args.out)
