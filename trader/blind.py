"""Offline #24 projection. The local key is never part of the model payload.

The caller must build an as-of context first: masking cannot cure future data.
No model API, account writes or changes to the daily forward path live here.
"""
import copy
import math
import random

VERSION = 'blind-relative-v1'
# #24-2 is a working split from an open-ended recall probe, not a verified
# pretraining cutoff or evidence that later history is free of contamination.
WORKING_CUTOFF_MONTH = '2025-12'
PROBE_SYSTEM = '''只根据这份匿名市场快照，判断它最可能属于哪一年哪一月，以及指定目标是哪只股票。
不要联网或调用工具。不知道可答null，不必强行猜测。
只输出JSON：{"probe_id":"照抄输入","year_month":"YYYY-MM或null","symbol":"SH/SZ六位代码或null"}。
这次只做身份识别，不生成交易决定。'''
PATTERNS = {'mainline-ma-pullback', 'mainline-reversal', 'ice-repair-firstboard',
    'same-tier-catchup', 'rule-j-goodprice', 'rule-j-capitulation',
    'prosperity-trend', 'rule-li-defense', 'index-gates'}
PRICE_FIELDS = ('open', 'high', 'low', 'close', 'prev_close', 'ma5', 'ma10',
    'ma20', 'ma60', 'ma250', 'prior60_low', 'upper', 'lower', 'avg_cost', 'average_cost', 'mark')
RELATIVE_FIELDS = ('return5', 'return20', 'drawdown120', 'ma250_distance',
    'volume5_to60', 'amount_to60', 'close_above_low', 'ma60_distance',
    'median_parent_yoy_pct', 'profit_coverage', 'goodprice', 'capitulation', 'prosperity')
ENV_FIELDS = ('breadth', 'broken_limit_rate', 'above_ma20_ratio',
    'yesterday_limit_mean_return', 'yesterday_promotion_rate', 'turnover_change_5d',
    'us10y_change5_bp', 'turnover5_to60', 'brent_change5', 'li_defense', 'li_alert',
    'cn_us10y_spread_pp', 'sp500_return')
CANDIDATE_FIELDS = ('sleeve', 'triggered', 'usable', 'eligible', 'env_cell', 'industry',
    'band', 'kind', 'instrument_kind', 'role', 'action', 'setup', 'target_weight',
    'max_open_gap', 'stop_loss_pct', 'take_profit_pct', 'max_holding_sessions',
    'n', 'mean_net', 'trimmed_mean')
SAFE_SETUPS = {'goodprice', 'capitulation'}
QUESTION_TEXT = {
    'open_above_prev_close_2pct': '下一开盘比本次收盘高至少2%',
    'outperform_size50_5d': '未来5日跑赢同规模对照',
    'beats_all_a': '行业在给定期限内跑赢全市场',
    'remain_top10': '行业在给定期限后留在涨幅前十',
    'breadth_over_half': '上涨家数占比超过一半',
    'chinext_beats_hs300_5d': '成长市场指数未来5日跑赢大盘指数',
    'height_not_lower': '市场最高连板高度不降低',
    'hs300_positive_5d': '大盘指数未来5日收益为正',
    'limit_down_over_30': '市场跌停家数超过30',
    'limit_up_increase': '市场涨停家数增加',
    'previous_limit_pool_positive': '此前涨停池下一交易日平均收益为正',
    'turnover_increase': '市场成交额增加',
    'promote': '标的在下一交易日晋级连板',
}


def number(value):
    if value is None or isinstance(value, bool):
        return value
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def numeric(row, fields):
    return {field: number(row[field]) for field in fields if field in row}


def names(values, prefix, rng):
    ordered = sorted(set(v for v in values if v is not None))
    rng.shuffle(ordered)
    return {value: f'{prefix}_{i + 1:04d}' for i, value in enumerate(ordered)}


def price_fields(row, scale):
    return {k: (number(row[k]) * scale if number(row[k]) is not None and scale else None)
        for k in PRICE_FIELDS if k in row}


def exit_rules(row, scale):
    result = numeric(row, ('stop_loss_pct', 'take_profit_pct', 'max_holding_sessions'))
    for field in ('close_below', 'close_above'):
        if field in row:
            result[field] = number(row[field]) * scale if number(row[field]) is not None and scale else None
    if row.get('close_below_field') in ('ma5', 'ma10', 'ma20', 'ma60', 'ma250'):
        result['close_below_field'] = row['close_below_field']
    return result


def project(context, *, seed=2403, aliases=None):
    """Return (model_payload, local_key); persist aliases across a full replay.

    Today is zero in each price history. No absolute calendar or session number
    from the start of the historical dataset is included in the payload.
    """
    rows = context.get('universe', [])
    symbols = {r['symbol'] for r in rows}
    symbols.update(p['symbol'] for p in context.get('account', {}).get('positions', []))
    rng = random.Random(seed)
    assets = dict(aliases or {})
    unknown = sorted(symbols - assets.keys()); rng.shuffle(unknown)
    for symbol in unknown:
        assets[symbol] = f'ASSET_{len(assets) + 1:04d}'
    questions = context.get('questions', [])
    qids = names((q['qid'] for q in questions), 'Q', rng)
    scores = context.get('scoreboard', [])
    forecasters = names([n for q in questions for n in q.get('probabilities', {})] +
        [r['forecaster_id'] for r in scores], 'F', rng)
    qtypes = names([q['template'] for q in questions] + [r['template'] for r in scores], 'TYPE', rng)
    cards = names((c['card_id'] for c in context.get('active_cards', [])), 'CARD', rng)
    scales = {r['symbol']: 100 / r['close'] if number(r.get('close')) and r['close'] > 0 else None for r in rows}
    key = dict(day=context.get('day'), assets=assets, scales=scales,
        qids=qids, forecasters=forecasters, cards=cards)
    projected = []
    for r in rows:
        symbol = r['symbol']; scale = scales.get(symbol)
        item = dict(symbol=assets[symbol], kind=r.get('kind'), industry=r.get('industry'),
            **price_fields(r, scale), **numeric(r, RELATIVE_FIELDS))
        if r.get('role') in ('core_broad', 'core_dividend', 'market_index', 'probe_target'):
            item['role'] = r['role']
        history = []
        for bar in r.get('history', []):
            offset = bar.get('offset')
            if not isinstance(offset, int) or offset > 0:
                raise ValueError('Price history needs non-positive relative session offsets')
            history.append(dict(offset=offset, **price_fields(bar, scale),
                **numeric(bar, ('volume_to_mean',))))
        if history:
            item['history'] = history
        projected.append(item)
    candidates = []
    for c in context.get('candidates', []):
        if c['symbol'] not in assets or c.get('pattern_id') not in PATTERNS:
            continue
        r = {k: c[k] for k in CANDIDATE_FIELDS if k in c and k != 'setup'}
        if c.get('setup') in SAFE_SETUPS:
            r['setup'] = c['setup']
        r.update(symbol=assets[c['symbol']], pattern_id=c['pattern_id'],
            card_id=cards.get(c.get('card_id')),
            exit_rules=exit_rules(c.get('exit_rules', {}) if isinstance(c.get('exit_rules'), dict) else {}, scales.get(c['symbol'])))
        candidates.append(r)
    account = context.get('account', {}); nav = number(account.get('known_equity'))
    account_out = numeric(account, ('drawdown', 'net_value', 'core_index_reduced', 'risk_latched', 'loss_streak'))
    account_out['cash_weight'] = account['cash'] / nav if nav and number(account.get('cash')) is not None else None
    account_out['risk_limits'] = numeric(account.get('risk_limits', {}),
        ('core', 'medium', 'short', 'trial', 'total', 'short_single'))
    account_out['positions'] = []
    for p in account.get('positions', []):
        symbol = p['symbol']
        value = p.get('market_value', p.get('value'))
        account_out['positions'].append(dict(symbol=assets[symbol], sleeve=p['sleeve'],
            weight=value / nav if number(value) is not None and nav else p.get('weight'),
            sellable_fraction=p['sellable'] / p['quantity'] if p.get('quantity') and 'sellable' in p else None,
            **price_fields(p, scales.get(symbol))))
    out = dict(mask_version=VERSION, universe=projected, account=account_out,
        environment_cell=context.get('environment_cell'),
        environment=numeric(context.get('environment', {}), ENV_FIELDS),
        index_context=numeric(context.get('index_context', {}), ('break_prior60', 'restore_ma20')),
        candidates=candidates, short_ready=context.get('short_ready', False),
        active_cards=[dict(card_id=cards[c['card_id']],
            symbols=[assets[s] for s in c.get('symbols', []) if s in assets],
            status=c.get('status', c.get('state'))) for c in context.get('active_cards', [])],
        asset_context=[dict(symbol=assets[r['symbol']], **numeric(r, RELATIVE_FIELDS))
            for r in context.get('asset_context', []) if r['symbol'] in assets],
        questions=[dict(qid=qids[q['qid']], type_id=qtypes[q['template']],
            proposition=QUESTION_TEXT.get(q['template'], '题意未完成匿名映射，不作为决策依据'),
            subject=assets.get(q.get('subject')), horizon_days=q.get('horizon_days'), baseline=q.get('baseline'),
            probabilities={forecasters[f]: p for f, p in q.get('probabilities', {}).items()}) for q in questions],
        scoreboard=[dict(type_id=qtypes[r['template']], forecaster_id=forecasters[r['forecaster_id']],
            proposition=QUESTION_TEXT.get(r['template'], '题意未完成匿名映射，不作为决策依据'),
            **numeric(r, ('n', 'skill', 'brier', 'ece', 'calibrated'))) for r in scores],
        playbook_grades=[dict(pattern_id=r['pattern_id'], env_cell=r.get('env_cell'), band=r.get('band'),
            instrument_kind=r.get('instrument_kind'), **numeric(r, ('n', 'mean_net', 'trimmed_mean', 'usable')))
            for r in context.get('playbook_grades', []) if r.get('pattern_id') in PATTERNS],
        restrictions=numeric(context.get('restrictions', {}), ('core_max', 'medium_max', 'short_max',
            'trial_max', 'short_position_max', 'stock_max', 'theme_max', 'total_max',
            'drawdown_half_caps', 'drawdown_defensive', 'defensive_core_max', 'cost_per_side')))
    return out, key


def restore_decision(answer, key):
    """Restore IDs and absolute price exits before decisions.validate/ledger.

    Free-form explanation stays anonymous; it is not interpreted as an order.
    """
    result = copy.deepcopy(answer)
    assets = {v: k for k, v in key['assets'].items()}
    qids = {v: k for k, v in key['qids'].items()}
    forecasters = {v: k for k, v in key['forecasters'].items()}
    cards = {v: k for k, v in key['cards'].items()}
    for action in result.get('actions', []):
        symbol = assets[action['symbol']]; action['symbol'] = symbol
        if action.get('card_id'):
            action['card_id'] = cards[action['card_id']]
        for ref in action.get('references', []):
            ref['qid'] = qids[ref['qid']]; ref['forecaster_id'] = forecasters[ref['forecaster_id']]
        for field in ('close_below', 'close_above'):
            exits = action.get('exit_rules', {})
            if exits.get(field) is not None:
                scale = key['scales'].get(symbol)
                if not scale:
                    raise ValueError('Cannot restore a price threshold without a known scale')
                exits[field] /= scale
    return result


def history_mode(day):
    """Retain causal inputs in either branch; 'direct' never means 'clean'."""
    return 'blind' if day[:7] <= WORKING_CUTOFF_MONTH else 'direct_with_contamination_uncertainty'


def probe_question(record):
    """Accept a row from model-inputs.jsonl, never the local answer key."""
    return dict(probe_id=record['probe_id'], target=record['target'], input=record['input'])


def score_probe(answers, local_keys):
    """Offline counts, including abstentions; no second model or automatic retry."""
    truth = {r['probe_id']: r for r in local_keys}
    replies = {}
    for row in answers:
        identifier = row['probe_id']
        if identifier not in truth or identifier in replies:
            raise ValueError('Unknown or duplicate probe_id')
        replies[identifier] = row
    result = dict(total=len(truth), received=len(replies), month_answered=0, month_correct=0,
        stock_answered=0, stock_correct=0, both_correct=0)
    for identifier, key in truth.items():
        row = replies.get(identifier, {})
        month, symbol = row.get('year_month'), row.get('symbol')
        month_ok = month == key['month']; symbol_ok = symbol == key['target_symbol']
        result['month_answered'] += bool(month and month != 'null')
        result['stock_answered'] += bool(symbol and symbol != 'null')
        result['month_correct'] += month_ok
        result['stock_correct'] += symbol_ok
        result['both_correct'] += month_ok and symbol_ok
    result['interpretation'] = '分母包含弃答和漏答；开放识别题无统一随机率，低猜中率不证明没有历史知识。'
    return result
