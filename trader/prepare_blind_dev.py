"""Build the fixed 50-day development leakage probe locally; never call MiMo."""
from bisect import bisect_right
import argparse
import json
from pathlib import Path
import random
import sys

import numpy as np
import pandas as pd

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from trader.blind import project, VERSION
from trader.backtest_rule import AsOfGrades, CoreAllocation, clean
from trader.inputs import EXCLUDED

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
FIRST, LAST = '2020-08-03', '2023-12-29'
SEED = 240350


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + '\n', encoding='utf8')


def build(out):
    out = Path(out)
    if (out / 'selection.local.json').exists():
        raise ValueError('Fixed selection already exists; reuse its original dates and payloads')
    labels = pd.read_parquet(HERE / 'env/labels.parquet').set_index('day')
    days = sorted(d for d in labels.index if FIRST <= d <= LAST)
    rng = random.Random(SEED)
    selected = rng.sample(days, 50)  # Random order prevents probe ID from encoding chronology.
    # Select dates before reading candidates, prices or outcomes.
    out.mkdir(parents=True, exist_ok=True)
    selection = dict(development=[FIRST, LAST], seed=SEED, days=selected,
        selection='50 dates sampled without replacement, independent of outcomes',
        stage='local_input_preparation_no_model_calls', mask_version=VERSION)
    dump(out / 'selection.local.json', selection)
    bars = pd.read_parquet(WORK / 'tournament/midline19/bars.parquet')
    macro = pd.read_parquet(WORK / 'tournament/midline19/macro_features.parquet').set_index('day')
    core = CoreAllocation(bars, macro.reset_index())
    signals = pd.read_parquet(HERE / 'playbook/signals_daily.parquet')
    setup_trades = pd.read_parquet(HERE / 'playbook/exam_trades.parquet')
    # The grader's < signal-day rule is shared with #23-5. Do not load final exam scores.
    grades = AsOfGrades(setup_trades.loc[setup_trades.day.le(LAST)])
    categories = setup_trades[['pattern_id', 'env_cell', 'instrument_kind', 'band', 'sleeve']].drop_duplicates()
    raw_industry = json.loads((WORK / 'handoff/claude/industry_by_date.json').read_text('utf8'))
    industries = {}
    for r in raw_industry.get('industry', []):
        at = r.get('as_of', r.get('asof'))
        if at and r.get('vendor_date', at) <= at:
            industries.setdefault(at, {})[r['symbol']] = r['industry']
    industry_days = sorted(industries)
    source = WORK / 'handoff/claude/daily_ohlc.npz'
    with np.load(source, allow_pickle=False) as z:
        price_days = [str(v) for v in z['days']]
        symbols = [str(v) for v in z['symbols']]
        # Slice the development period once. No examination prices enter this probe builder.
        stop = bisect_right(price_days, LAST)
        prices = {k: z[k][:stop].copy() for k in ('close', 'open', 'high', 'low', 'volume', 'factor')}
    day_index = {d: i for i, d in enumerate(price_days[:stop])}
    payloads, keys = [], []
    for probe, day in enumerate(selected, 1):
        i = day_index[day]
        prior = bisect_right(industry_days, day)
        industry = industries[industry_days[prior - 1]] if prior else {}
        eligible = [j for j, s in enumerate(symbols) if s not in EXCLUDED
            and industry.get(s) not in ('家用电器', '家电')
            and s.startswith(('SH', 'SZ'))
            and i >= 19 and np.isfinite(prices['close'][i-19:i+1, j]).all()
            and (prices['close'][i-19:i+1, j] > 0).all()
            and np.isfinite(prices['volume'][i, j]) and prices['volume'][i, j] > 0]
        j = rng.choice(eligible); target = symbols[j]
        factor = float(prices['factor'][i, j])
        if not np.isfinite(factor) or factor <= 0:
            raise ValueError('Selected asset lacks a current normalization factor')
        closing = prices['close'][:i+1, j] / factor
        stock = dict(symbol=target, kind='stock', industry=industry.get(target), role='probe_target',
            close=float(closing[-1]), ma10=float(np.mean(closing[-10:])),
            ma60=float(np.mean(closing[-60:])) if i >= 59 and np.isfinite(closing[-60:]).all() else None)
        volume_mean = float(np.mean(prices['volume'][i-19:i+1, j]))
        stock['history'] = [dict(offset=t-i,
            **{k: float(prices[k][t, j] / factor) for k in ('open', 'high', 'low', 'close')},
            volume_to_mean=float(prices['volume'][t, j] / volume_mean)) for t in range(i-19, i+1)]
        universe = [stock]
        for asset, role in [('SH510300', 'core_broad'), ('SH515080', 'core_dividend'), ('SH000300', 'market_index')]:
            history = bars.loc[bars.symbol.eq(asset) & bars.day.le(day)].sort_values('day').tail(60)
            if history.empty or history.iloc[-1].day != day:
                continue
            # Use adjusted past ratios where provided. The current raw close is only a local anchor.
            r = history.iloc[-1]; adjusted = history.close_adj.notna().all()
            basis = history.close_adj if adjusted else history.close
            scale_to_raw = float(r.close / basis.iloc[-1])
            item = dict(symbol=asset, kind='index' if asset == 'SH000300' else 'etf', role=role,
                close=float(r.close), ma10=float(basis.tail(10).mean() * scale_to_raw),
                ma60=float(basis.mean() * scale_to_raw) if len(history) == 60 else None,
                history=[dict(offset=n-19, close=float(v * scale_to_raw))
                    for n, v in enumerate(basis.tail(20))])
            universe.append(item)
        cell = labels.loc[day, 'cell']
        grade_rows = []
        for r in categories.loc[categories.env_cell.eq(cell)].to_dict('records'):
            grade_rows.append(dict(clean(r), **grades.at(day, r)))
        account = dict(known_equity=1., cash=1., positions=[], drawdown=0., net_value=1.)
        candidates = core.candidates(day, account, cell)
        for r in signals.loc[signals.day.eq(day) & signals.symbol.eq(target)].to_dict('records'):
            r = clean(r); g = grades.at(day, r)
            r.update(g, eligible=g['usable'], exit_rules={})
            candidates.append(r)
        context = dict(day=day, universe=universe, account=account, environment_cell=cell,
            environment=clean(macro.loc[day].to_dict()) if day in macro.index else {},
            index_context=core.index_context(day), candidates=candidates, playbook_grades=grade_rows,
            questions=[], active_cards=[], short_ready=any(r['usable'] for r in grade_rows))
        payload, key = project(context, seed=SEED + probe)
        probe_id = f'PROBE_{probe:03d}'
        payloads.append(dict(probe_id=probe_id, target=key['assets'][target], input=payload))
        keys.append(dict(probe_id=probe_id, day=day, target_symbol=target, key=key,
            stock_chance_pool=len(eligible), month=day[:7]))
    with (out / 'model-inputs.jsonl').open('w', encoding='utf8') as stream:
        for r in payloads:
            stream.write(json.dumps(r, ensure_ascii=False, allow_nan=False) + '\n')
    dump(out / 'answers.local.json', dict(keys=keys, source=str(source),
        account='empty snapshot for identity probes, not a trading replay',
        missing='No historical mainline cards, teacher text or model decisions were fabricated',
        limitation='Masking and low guessing accuracy cannot establish a model training cutoff or absence of memorized history'))
    return dict(status='prepared_without_model_call', samples=len(payloads),
        first=min(selected), last=max(selected), payload=str(out / 'model-inputs.jsonl'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=HERE / 'backtest/blind-dev')
    args = parser.parse_args()
    print(json.dumps(build(args.out), ensure_ascii=False))
