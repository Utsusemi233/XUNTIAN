"""Stage the new #29 exam with the approved grid and real coverage.

This does not rescore the old rolling25 outcomes. Since appendix II, the
actual first daily exam lives in daily_exam_v1; this is coverage metadata.
"""
from dataclasses import asdict
from itertools import product
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from engine import Parameters

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1]


def parameter_grid(path=HERE / 'grid.json'):
    raw = Path(path).read_bytes()
    grid = json.loads(raw)
    rows = []
    for start, retreat, reversal, deadline, bands,top_n in product(grid['startup_confirmation'],
        grid['retreat_share_drop'], grid['reversal_sessions'], grid['arbitrage_deadline'], grid['volume_bands'],grid.get('mainline_top_n',[None])):
        p = Parameters(startup_confirmation=start, retreat_share_drop=retreat,
            grid_source=grid['source_heading'], reversal_sessions=reversal,
            arbitrage_deadline=deadline, volume_low=bands[0], volume_high=bands[1],mainline_top_n=top_n)
        rows.append(dict(parameter_id=f'p{len(rows):02}', **asdict(p)))
    if len(rows) != (64 if 'mainline_top_n' in grid else 32):
        raise ValueError('Expected the approved appendix parameter combinations')
    return rows, hashlib.sha256(raw).hexdigest()


def select_training_result(results, train_start, test_start):
    """Select from complete account-level training runs, never test results.

    Results require parameter_id, start, end, annual_return, maximum_drawdown,
    all_inputs_verified and last_fill_day. Zero drawdown with positive return
    sorts first; no-trade/zero return cannot manufacture an infinite score.
    Ties use the prespecified grid order, not the following quarter.
    """
    grid, _ = parameter_grid()
    ids = {x['parameter_id']: i for i, x in enumerate(grid)}
    eligible = []
    for r in results:
        if r['parameter_id'] not in ids:
            raise ValueError('Result not in approved grid')
        if r['start'] != train_start or r['end'] >= test_start or (r.get('last_fill_day') and r['last_fill_day'] >= test_start):
            raise ValueError('Training boundary violation')
        if not r.get('all_inputs_verified'):
            continue
        ret, dd = r.get('annual_return'), r.get('maximum_drawdown')
        if ret is None or dd is None:
            continue
        score = ret / dd if dd > 0 else float('inf') if ret > 0 else 0. if ret == 0 else -float('inf')
        eligible.append((score, -ids[r['parameter_id']], r))
    return max(eligible, key=lambda x: x[:2])[2] if eligible else None


def stage(end='2026-10-30', out=HERE / 'output/rolling'):
    grid, digest = parameter_grid()
    native = np.load(WORK / 'handoff/claude/daily_ohlc.npz', allow_pickle=False)
    days = pd.Series(native['days'].astype(str))
    native.close()
    regimes = pd.read_parquet(WORK / 'trader/env/policy/by_day.parquet')
    packages = WORK / 'trader/data/sources/tushare_channel/packages'
    concept_days = pd.read_parquet(packages / 'kpl_concept_cons/data.parquet', columns=['trade_date']).trade_date.unique()
    concept_days = pd.Series(pd.to_datetime(concept_days).strftime('%Y-%m-%d'))
    kpl_days = [p.name for p in (WORK / 'trader/data/daily_snapshots').iterdir()
                if p.is_dir() and any((p / 'kpl').glob('*/sector_strength.csv'))]
    kpl_days = pd.Series(kpl_days, dtype=str)
    states_path=HERE/'output/daily-states-allstocks.parquet'
    states=pd.read_parquet(states_path) if states_path.exists() else pd.DataFrame()
    rows = []
    for quarter in pd.period_range('2024Q1', pd.Timestamp(end).to_period('Q'), freq='Q'):
        start = quarter.start_time
        train_start = (start - pd.DateOffset(years=3)).strftime('%Y-%m-%d')
        test_start = start.strftime('%Y-%m-%d')
        test_end = min(quarter.end_time.strftime('%Y-%m-%d'), end)
        mask = regimes.day.between(test_start, test_end)
        test_states=states.loc[states.day.between(test_start,test_end)] if len(states) else pd.DataFrame()
        rows.append(dict(fold=str(quarter), train_start=train_start,
            train_end=(start - pd.Timedelta(days=1)).strftime('%Y-%m-%d'), test_start=test_start, test_end=test_end,
            daily_training_sessions=int((days.ge(train_start) & days.lt(test_start)).sum()),
            daily_test_sessions=int(days.between(test_start, test_end).sum()),
            kpl_strength_source_dates_train=int((kpl_days.ge(train_start) & kpl_days.lt(test_start)).sum()),
            kpl_strength_source_dates_test=int(kpl_days.between(test_start, test_end).sum()),
            kpl_membership_source_dates_train=int((concept_days.ge(train_start) & concept_days.lt(test_start)).sum()),
            kpl_membership_source_dates_test=int(concept_days.between(test_start, test_end).sum()),
            regime_ids=';'.join(regimes.loc[mask, 'regime_id'].drop_duplicates()), grid_combinations=len(grid),
            state_scenario_observations_test=len(test_states),
            active_state_scenario_observations_test=int(test_states.state.isin(['启动','主升','分歧']).sum()) if len(test_states) else None,
            selected_parameter_id=None, tested_fills=None, annual_return=None, maximum_drawdown=None,
            qualified=None, status='coverage_reference_daily_initial_elsewhere',
            reason='actual daily results: daily_exam_v1/accounting-review; minute verification is a later revision'))
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(grid).to_csv(out / 'parameter-grid.csv', index=False, encoding='utf-8-sig')
    pd.DataFrame(rows).to_csv(out / 'scores.csv', index=False, encoding='utf-8-sig')
    (out / 'run.json').write_text(json.dumps(dict(kind='new_rule29_exam_staging_not_return_results',
        parameter_grid_sha256=digest, parameter_combinations=len(grid), folds=len(rows),
        selection='prior_three_years_annual_return_divided_by_maximum_drawdown',
        test_cohort_clock='entry_session_quarter', environment_clock='signal_session',
        daily_operational_definitions='rule29/daily.py and proposals.py; fixed comparisons, no additional searched parameters',
        returns_computed=False, model_calls=0, old_outcomes_reused=False,
        minute_status_source=str(WORK / 'trader/data/sources/local_minutes/接口与结果.md'),
        fee_source='Appendix II allows existing paper-broker assumptions for the first daily examination; see daily_exam_v1/costs.json',
        next='Read the completed daily_exam_v1 first; minute verification revises execution later without searching the seen holdout again'),
        ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    print(json.dumps(dict(folds=len(rows), parameter_combinations=len(grid), returns_computed=False,
                          first_training_sessions=rows[0]['daily_training_sessions'], path=str(out)), ensure_ascii=False))
    return rows


if __name__ == '__main__':
    stage()
