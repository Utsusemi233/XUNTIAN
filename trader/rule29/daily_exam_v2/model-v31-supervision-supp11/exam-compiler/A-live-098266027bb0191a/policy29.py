"""The approved #29 policy for new decisions; older saved decisions stay replayable."""
from datetime import datetime
from pathlib import Path
import copy
import json
import math

HERE = Path(__file__).resolve().parent
VERSION = '29-stock-opportunity-v1'
EFFECTIVE = '2026-11-09'
ENTRY_EXITS = {
    '尾盘买/低吸套利': '下一交易日早盘冲高卖或竞价±1%挂卖；10:30前没冲高，在回本附近退出。',
    '分歧低吸': '等反包或冲高卖；3个交易日内没有反包就退出。',
    '主升趋势': '主线主升时持有；分歧减半，退潮清仓。',
    '打板/接力': '晋级继续持有，断板卖；下一交易日竞价弱于预期开盘卖。',
    '中线好价格': '主线回到主升后按趋势持有，长期趋势破坏退出。',
}


def active(value):
    return value.get('policy_version') == VERSION or value.get('permissions', {}).get('policy_version') == VERSION


def is_etf(symbol):
    return symbol.startswith(('SH51', 'SH56', 'SH58', 'SZ15', 'SZ16'))


def stock_metadata(cutoff):
    import pandas as pd
    path=Path('D:/ADownload/baidu/tushare_15000_history_by_api_packages_20260627/stock_basic/stock_basic_all_status_snapshot_20261012.parquet')
    if not path.exists() or datetime.fromtimestamp(path.stat().st_mtime,cutoff.tzinfo)>cutoff:return {}
    return {r['ts_code'][-2:]+r['ts_code'][:6]:dict(name=r['name'],industry=r['industry'])
        for r in pd.read_parquet(path,columns=['ts_code','name','industry']).to_dict('records')
        if isinstance(r.get('industry'),str)}


def reference(day, cutoff):
    path = HERE / 'allocation29a/current' / (day + '.json')
    if not path.exists():
        path = HERE / 'allocation29a/latest.json'
    if path.exists():
        body = json.loads(path.read_text('utf-8-sig'))
        if (body.get('signal_day') == day and body.get('data_cutoff') and
                datetime.fromisoformat(body['data_cutoff']) <= cutoff and
                datetime.fromisoformat(body['rendered_at']) <= cutoff):
            return body
    return dict(signal_day=day, status='missing_current_reference', execution_effect='none')


def restrictions(excluded):
    return dict(policy_version=VERSION, effective_from=EFFECTIVE,
        stock_max=.12, theme_max=.30, total_max=1., stock_amount5_fraction=.02,
        new_position_sleeves=['core', 'medium', 'short', 'trial'],
        excluded_stocks=sorted(excluded), no_appliance_stocks=True, no_future_data=True,
        drawdown_role='report_only', environment_role='reference_only',
        etf_role='industry_sector_theme_only_with_reason', candidate_stock_min_fraction=.5,
        commission_rate=.0003, minimum_commission=5., commission_basis='existing_paper_broker_assumption',
        idle_cash_return=0.,
        slippage_rate=.001, execution_support='from 2026-11-09: qualified live minute events; otherwise actual auction matches/open/close only; unknown conditions wait')


def etf_context(day,cutoff,quotes):
    """Consume the source producer's catalog; never turn a subset into all ETFs."""
    import pandas as pd
    from .data.sources.etf_universe.adapter import industry_etfs
    packet=industry_etfs(day,cutoff)
    summary={k:v for k,v in packet.items() if k not in ('eligible','provisional','excluded')}
    summary.update(eligible_count=len(packet.get('eligible',[])),
        provisional_count=len(packet.get('provisional',[])),execution_status='awaiting_complete_current_universe')
    available=[]
    for path in (HERE/'data/sources/etf_universe/snapshots').glob('*/manifest.json'):
        m=json.loads(path.read_text('utf8'))
        at=datetime.fromisoformat(m['available_at'])
        if at<=cutoff:available.append((at,m))
    if not available:return {},summary,[]
    manifest=max(available,key=lambda item:item[0])[1]
    metadata={}
    for row in pd.read_parquet(manifest['catalog']).to_dict('records'):
        code=row['ts_code'];symbol=code[-2:]+code[:6];q=quotes.get(symbol,{})
        if not q.get('close') or q.get('day')!=day:continue
        if datetime.fromisoformat(q['observed_at'])>cutoff:continue
        listed=row.get('list_date');delisted=row.get('delist_date')
        if not listed or listed>day or (isinstance(delisted,str) and delisted<=day):continue
        classification=row.get('classification')
        eligible=classification in ('equity_industry','equity_theme')
        metadata[symbol]=dict(name=row.get('fund_name'),etf_eligible=eligible,
            etf_classification=classification,tracking_index=row.get('tracking_index_code'),
            classification_available_at=manifest['available_at'],listing_confirmed_by='actual_dated_quote',
            metadata_verified_through=row.get('verified_through'))
    actions=[]
    if packet.get('complete') is True and packet.get('eligible') and not packet.get('provisional'):
        rows=packet['eligible'];weight=1/len(rows)
        actions=[dict(symbol=r['ts_code'][-2:]+r['ts_code'][:6],sleeve='core',action='buy',
            target_weight=weight,reason='全部行业ETF按证券等权买入持有对照',references=[]) for r in rows]
        summary['execution_status']='ready'
    return metadata,summary,actions


def liquidity(day, cutoff, symbols, observation_dir, calendar):
    """Five completed sessions before the next open, all visible at cutoff."""
    import gzip
    import numpy as np
    days = [d for d in calendar if d <= day][-5:]
    values = {s: {} for s in symbols if not is_etf(s)}
    history = HERE.parent / 'handoff/claude/daily_ohlc.npz'
    if history.exists():
        with np.load(history, allow_pickle=False) as data:
            dates = {str(d): i for i, d in enumerate(data['days'])}
            names = {str(s): i for i, s in enumerate(data['symbols'])}
            if 'amount' in data.files and any(d in dates for d in days):
                amount = data['amount']
                for s in values:
                    if s not in names: continue
                    for d in days:
                        if d in dates:
                            v = float(amount[dates[d], names[s]])
                            if math.isfinite(v) and v >= 0: values[s][d] = v
    for d in days:
        for path in sorted(Path(observation_dir).glob(d + 'T*.json.gz'), reverse=True):
            with gzip.open(path, 'rt', encoding='utf8') as stream: packet = json.load(stream)
            if not packet.get('session') or datetime.fromisoformat(packet['observed_at']) > cutoff: continue
            for s in values:
                v = packet.get('quotes', {}).get(s, {}).get('amount_yuan')
                if v is not None and math.isfinite(float(v)) and float(v) >= 0: values[s][d] = float(v)
            break
    return {s: dict(amount5_mean_yuan=sum(v.values()) / 5 if len(v) == 5 else None,
                    sessions=sorted(v), as_of=day) for s, v in values.items()}


def candidates(support):
    rows = []
    for original in support.get('candidates', []):
        c = copy.deepcopy(original)
        if c.get('role') in ('allocation_switch', 'allocation_overlay') or c.get('pattern_id') in ('rule-li-defense', 'index-gates'): continue
        if c.get('kind') not in ('stock','etf'):continue
        # Old fixed stops are not the new approved entry-dependent defaults.
        if c.get('policy_version')!=VERSION:
            for key in ('stop_loss_pct', 'take_profit_pct', 'max_holding_sessions', 'exit_rules'):
                c.pop(key, None)
            c['watch_only']=True
        if c.get('policy_version')!=VERSION:
            c['eligible'] = c.get('kind') not in ('index_proxy', 'sector_index')
            c['ineligible_reasons'] = [] if c['eligible'] else ['not_tradable']
        rows.append(c)
    return rows


def theme(order):
    return order.get('theme_id') or order.get('card_id') or order['symbol']


def normalize_action(row):
    row = copy.deepcopy(row)
    entry = row.get('entry_type')
    if entry not in ENTRY_EXITS: raise ValueError('新仓须注明 #29 的买入类型')
    row.setdefault('exit_plan', ENTRY_EXITS[entry])
    row.setdefault('execution_window', 'open')
    row.setdefault('order_type','limit' if row.get('limit_price') is not None else 'conditional' if row.get('condition') else 'market')
    if row['order_type'] not in ('market','limit','conditional'):raise ValueError('未知订单类型')
    if row['order_type']=='market' and (row.get('condition') or row.get('limit_price') is not None):
        raise ValueError('有附加条件的订单不能标成无条件市价单')
    row.setdefault('exit_rules', {})
    if entry == '分歧低吸':
        after_entry=row.get('exit_conditions',{}).get('parameters',{}).get('reversal_sessions',3)
        row['exit_rules'].setdefault('max_holding_sessions',after_entry+1)
    if entry == '中线好价格': row['exit_rules'].setdefault('close_below_field', 'ma250')
    row['policy_version'] = VERSION
    return row
