"""Read-only attribution of a completed fixed-p00 source-update account.

No matcher, fitting, market scan or model is called here. Announcement-based
no-trading labels are joined after execution, never supplied to the strategy.
"""
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json
import math
import sqlite3
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from training_account import BOOK, HERE, TZ, prepare, write_report
from observation import atomic_json, clean

ROOT = HERE / 'daily_exam_v2/entry-audit'
OLD = ROOT / 'account-training-p00-tick-correction'
NEW = ROOT / 'account-training-p00-exit-source-update'
FOUR = ('SH600555', 'SH603963', 'SZ002411', 'SH603603')


def load(root):
    result = {key: json.loads((root / filename).read_text('utf8')) for key, filename in
              [('summary', 'summary.json'), ('orders', 'orders.json'),
               ('trades', 'trades.json'), ('windows', 'source-windows.json')]}
    with closing(sqlite3.connect('file:' + (root / 'training.sqlite').resolve().as_posix() + '?mode=ro', uri=True)) as db:
        result['state'] = json.loads(db.execute('SELECT state FROM books WHERE id=?', (BOOK,)).fetchone()[0])
        result['journal'] = [json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? ORDER BY seq', (BOOK,))]
    assert len(result['journal']) == len(result['trades'])
    assert all(all(trade[k] == value for k, value in saved.items())
               for saved, trade in zip(result['journal'], result['trades'])), 'Export differs from actual ledger'
    return result


def share_audit(account, b):
    """Independently rebuild shares, dated entitlements and bonus availability."""
    lots = []; entitlements = {}; claims = defaultdict(float); sales = []; bonuses = []
    trades = defaultdict(list)
    for trade in account['trades']:
        trades[trade['day']].append(trade)
    for t, day in enumerate(b['days']):
        if not '2021-01-04' <= day <= '2023-12-29':
            continue
        for event in b['corporate']['ex'].get(t, []):
            for captured in entitlements.get(str(event['id']), []):
                claims[captured['origin']] += captured['quantity'] * event['cash']
                bonus = math.floor(captured['quantity'] * event['bonus'] + 1e-8)
                if bonus:
                    listing = b['days'][event['listing']] if event['listing'] < len(b['days']) else '9999-12-31'
                    lots.append(dict(captured, quantity=bonus, buy_day=b['days'][t-1], available_day=listing))
                    bonuses.append(dict(symbol=captured['symbol'], origin_order_id=captured['origin'],
                                        ex_day=day, quantity=bonus, available_day=listing))
        for trade in trades[day]:
            if trade['side'] == 'buy':
                lots.append(dict(symbol=trade['symbol'], origin=trade['order_id'],
                                 quantity=trade['quantity'], buy_day=day, available_day=day))
                continue
            origin = trade['origin_order_id']
            held = [lot for lot in lots if lot['origin'] == origin]
            quantity = sum(lot['quantity'] for lot in held)
            sellable = sum(lot['quantity'] for lot in held if lot['buy_day'] < day and lot['available_day'] <= day)
            assert trade['quantity'] <= sellable + 1e-8, (trade['order_id'], sellable)
            assert abs(trade['quantity'] - quantity) < 1e-8, 'Whole-position exit changed'
            sales.append(dict(order_id=trade['order_id'], symbol=trade['symbol'], day=day,
                              quantity=quantity, independently_sellable=sellable,
                              latest_available_day=max(lot['available_day'] for lot in held)))
            lots = [lot for lot in lots if lot['origin'] != origin]
        for event in b['corporate']['records'].get(t, []):
            symbol = b['symbols'][event['j']]
            entitlements[str(event['id'])] = [dict(lot) for lot in lots if lot['symbol'] == symbol]
    expected = Counter()
    actual = Counter()
    for lot in lots:
        expected[(lot['origin'], lot['buy_day'], lot['available_day'])] += lot['quantity']
    for lot in account['state']['lots']:
        actual[(lot['origin']['id'], lot['buy_day'], lot.get('available_day', lot['buy_day']))] += lot['quantity']
    assert expected == actual, 'Final independent shares differ from ledger'
    assert abs(sum(claims.values()) - account['summary']['gross_dividend_claims']) < .001
    return dict(sales=sales, bonus_lots=bonuses, claims_by_origin=dict(claims), final_lots_match=True,
                T1_and_bonus_listing_violations=0)


def plan_contributions(account, audit):
    by_origin = {}
    for trade in account['trades']:
        if trade['side'] == 'buy':
            by_origin[trade['order_id']] = dict(plan_id=trade['training_plan_id'], symbol=trade['symbol'],
                buy_day=trade['day'], buy_quantity=trade['quantity'], buy_price=trade['price'],
                buy_cash=trade['notional'] + trade['fee'], sell_proceeds=0., fees=trade['fee'], exits=[],
                remaining_quantity=0., remaining_value=0., dividend_claim=0.)
    for trade in account['trades']:
        if trade['side'] == 'sell':
            row = by_origin[trade['origin_order_id']]
            row['sell_proceeds'] += trade['notional'] - trade['fee']; row['fees'] += trade['fee']
            row['exits'].append(trade)
    for lot in account['state']['lots']:
        row = by_origin[lot['origin']['id']]
        row['remaining_quantity'] += lot['quantity']
        row['remaining_value'] += lot['quantity'] * account['state']['marks'][lot['symbol']]['price']
    for origin, claim in audit['claims_by_origin'].items():
        by_origin[origin]['dividend_claim'] += claim
    result = {}
    for origin, row in by_origin.items():
        row['origin_order_id'] = origin
        row['net_contribution'] = row['sell_proceeds'] - row['buy_cash'] + row['remaining_value'] + row['dividend_claim']
        assert row['plan_id'] not in result
        result[row['plan_id']] = row
    assert abs(sum(r['net_contribution'] for r in result.values()) -
               (account['summary']['terminal_equity'] - account['summary']['initial_cash'])) < .001
    return result


def compare():
    before = json.loads((NEW / 'original-file-identities.json').read_text('utf8'))
    now = {str(p.relative_to(OLD)): sha256(p.read_bytes()).hexdigest() for p in OLD.rglob('*') if p.is_file()}
    assert now == before, 'Old account bytes changed'
    old, new = load(OLD), load(NEW)
    assert old['summary']['parameters'] == new['summary']['parameters']
    b = prepare(frozen_diagnosis=True)
    new['summary']['corporate_ambiguous_held_symbols'] = sorted(
        set(b['corporate']['ambiguous_symbols']) & {t['symbol'] for t in new['trades']})
    held = {(r.symbol, r.day) for r in pd.read_csv(NEW/'positions-by-day.csv').itertuples()}
    new['summary']['unexplained_held_factor_changes'] = [r for r in
        old['summary'].get('unexplained_held_factor_changes', []) if (r['symbol'],r['day']) in held]
    new['summary']['factor_change_audit_scope'] = 'previously identified frozen-input ambiguity retained when still held; no new factor rescaling'
    new['summary']['native_quantity_basis'] = 'old annual CSV shares_per_native_unit=100 assumption retained; new accepted Parquet uses explicit shares unit1, Bao5m remains native5m'
    old_audit, new_audit = share_audit(old, b), share_audit(new, b)
    old_plans, new_plans = plan_contributions(old, old_audit), plan_contributions(new, new_audit)
    from trader.data.sources.local_minutes.scoring_view import TRAINING_EXIT
    no_trading = {(r['symbol'], r['day']): r for r in pd.read_csv(TRAINING_EXIT / 'no-trading-keys.csv').to_dict('records')}
    windows = {(r['symbol'], r['day']): r for r in new['windows']}
    gap_rows = []
    for key, window in windows.items():
        if window['native_rows']:
            continue
        evidence = no_trading.get(key)
        gap_rows.append(dict(symbol=key[0], day=key[1], reader_status=window['status'],
            classification=evidence['reason'] if evidence else 'unexplained_source_gap',
            evidence_level=evidence['evidence_level'] if evidence else None,
            evidence_observed_at=evidence['observed_at'] if evidence else None,
            posthoc_only=True))
    pd.DataFrame(gap_rows).to_csv(NEW / 'remaining-source-gaps-classified.csv', index=False, encoding='utf-8-sig')
    original_batch = pd.read_csv(TRAINING_EXIT/'consumer-windows.csv')
    original_keys = set(zip(original_batch.symbol, original_batch.day))
    unexplained = [r for r in gap_rows if r['classification'] == 'unexplained_source_gap']
    gap_groups = defaultdict(list)
    for row in unexplained:
        gap_groups[row['symbol']].append(row['day'])
    exit_rows = []
    for order in new['orders']:
        if order['action'] not in ('sell', 'reduce'):
            continue
        window = windows[(order['symbol'], order['execute_day'])]
        evidence = no_trading.get((order['symbol'], order['execute_day']))
        reason = ('filled' if order['status'] == 'filled' else
                  evidence['reason'] if not window['native_rows'] and evidence else
                  'unexplained_source_gap' if not window['native_rows'] else
                  order.get('last_wait_reason') or order['status'])
        t, j = b['days'].index(order['execute_day']), b['symbols'].index(order['symbol'])
        if order['status'] != 'filled' and window['native_rows'] and not all(
                math.isfinite(float(b['data'][field][t,j])) for field in ('upper','lower')):
            reason = 'missing_price_limit'
        if order['status'] == 'filled':
            assert evidence is None, 'A filled day is classified as no trading'
        exit_rows.append(dict(order_id=order['id'], origin_order_id=order['origin_order_id'],
            training_plan_id=order['training_plan_id'], symbol=order['symbol'], day=order['execute_day'],
            status=order['status'], native_rows=window['native_rows'], classified_reason=reason,
            original_last_wait_reason=order.get('last_wait_reason'), posthoc_source_label=True))
    pd.DataFrame(exit_rows).to_csv(NEW / 'exit-order-days-classified.csv', index=False, encoding='utf-8-sig')
    four = []; four_ids = set()
    for symbol in FOUR:
        prior = next(r for r in old_plans.values() if r['symbol'] == symbol and r['remaining_quantity'] > 0)
        plan_id = prior['plan_id']; four_ids.add(plan_id); current = new_plans.get(plan_id)
        orders = [o for o in new['orders'] if current and o.get('origin_order_id') == current['origin_order_id']]
        exits = current['exits'] if current else []
        failed = [r for r in exit_rows if current and r['origin_order_id'] == current['origin_order_id'] and r['status'] != 'filled']
        four.append(dict(symbol=symbol, plan_id=plan_id, old_entry_day=prior['buy_day'],
            old_quantity=prior['buy_quantity'], old_marked_contribution=prior['net_contribution'],
            new_entry=current, first_legal_order_at=orders[0]['decided_at'] if orders else None,
            first_actual_exit=exits[0] if exits else None,
            status='not_entered_in_changed_chain' if not current else
                   'exited' if current['remaining_quantity'] == 0 else 'still_held',
            unfilled_order_days=len(failed), unfilled_reason_counts=dict(Counter(r['classified_reason'] for r in failed))))
    attribution = []
    for plan_id in sorted(set(old_plans) | set(new_plans)):
        prior, current = old_plans.get(plan_id), new_plans.get(plan_id)
        group = ('four_original_open_positions' if plan_id in four_ids else 'other_common_plan' if prior and current else
                 'newly_filled_plan' if current else 'no_longer_filled_plan')
        attribution.append(dict(plan_id=plan_id, symbol=(current or prior)['symbol'], group=group,
            old_net_contribution=prior['net_contribution'] if prior else 0.,
            new_net_contribution=current['net_contribution'] if current else 0.,
            delta=(current['net_contribution'] if current else 0.) - (prior['net_contribution'] if prior else 0.),
            old_buy_quantity=prior['buy_quantity'] if prior else 0., new_buy_quantity=current['buy_quantity'] if current else 0.,
            old_fees=prior['fees'] if prior else 0., new_fees=current['fees'] if current else 0.))
    table = pd.DataFrame(attribution)
    table.to_csv(NEW / 'plan-change-attribution.csv', index=False, encoding='utf-8-sig')
    groups = table.groupby('group').agg(plans=('plan_id','size'), delta=('delta','sum'), old_fees=('old_fees','sum'), new_fees=('new_fees','sum')).reset_index().to_dict('records')
    old_s, new_s = old['summary'], new['summary']
    delta = {key: new_s[key] - old_s[key] for key in
             ('terminal_equity','ending_cash','ending_receivable','fees','buy_fills','sell_fills','net_return')}
    delta['market_value'] = sum(p['market_value'] for p in new_s['ending_positions']) - sum(p['market_value'] for p in old_s['ending_positions'])
    buys = lambda a: sum(t['notional'] for t in a['trades'] if t['side'] == 'buy')
    sells = lambda a: sum(t['notional'] for t in a['trades'] if t['side'] == 'sell')
    bridge = dict(buy_notional_effect=buys(old)-buys(new), sell_notional_effect=sells(new)-sells(old),
        fee_effect=-delta['fees'], paid_dividend_effect=(new_s['gross_dividend_claims']-new_s['ending_receivable'])-
        (old_s['gross_dividend_claims']-old_s['ending_receivable']))
    assert abs(sum(bridge.values()) - delta['ending_cash']) < .001
    assert abs(delta['ending_cash'] + delta['market_value'] + delta['ending_receivable'] - delta['terminal_equity']) < .001
    assert abs(table.delta.sum() - delta['terminal_equity']) < .001
    old_equity, new_equity = pd.read_csv(OLD/'equity.csv'), pd.read_csv(NEW/'equity.csv')
    prefix = '2021-01-11'
    pd.testing.assert_frame_equal(old_equity.loc[old_equity.day.lt(prefix)].reset_index(drop=True),
                                  new_equity.loc[new_equity.day.lt(prefix)].reset_index(drop=True), check_exact=True)
    assert [t for t in old['trades'] if t['day'] < prefix] == [t for t in new['trades'] if t['day'] < prefix]
    joined = old_equity.merge(new_equity,on='day',suffixes=('_old','_new'))
    changed = joined.loc[(joined.equity_old-joined.equity_new).abs().gt(.001)]
    result = dict(formed_at=datetime.now(TZ).isoformat(), old_directory=str(OLD), new_directory=str(NEW),
        original_files_unchanged=len(before), original_summary_sha256=before['summary.json'],
        parameters_unchanged=True, prefix_equity_and_trades_identical=True,
        delta=delta, cash_bridge=bridge, first_changed_close=changed.day.iloc[0] if len(changed) else None,
        contribution_groups=groups, four_original_positions=four,
        remaining_source_classifications=dict(Counter(r['classification'] for r in gap_rows)),
        unexplained_source_by_symbol=[dict(symbol=symbol,days=len(days),first=min(days),last=max(days))
                                      for symbol,days in sorted(gap_groups.items())],
        unexplained_source_in_original_batch=sum((r['symbol'],r['day']) in original_keys for r in unexplained),
        newly_filled_plans=[new_plans[r['plan_id']] for r in attribution if r['group']=='newly_filled_plan'],
        unfilled_exit_classifications=dict(Counter(r['classified_reason'] for r in exit_rows if r['status'] != 'filled')),
        actual_exit_source_delivery_windows=sum(bool(r.get('exit_source_delivery')) and r['native_rows']>0 for r in new['windows']),
        source_identities={name:sha256((TRAINING_EXIT/name).read_bytes()).hexdigest() for name in
                           ('available-keys.csv','no-trading-keys.csv','reader-verification.json')},
        independent_share_audit=new_audit, no_trading_labels='posthoc explanations only, excluded from historical signals',
        scope='one fixed-p00 seen-training suffix replay; no model, fitting or test-period account')
    atomic_json(NEW/'source-update-comparison.json', clean(result))
    new['summary']['remaining_source_classifications'] = result['remaining_source_classifications']
    new['summary']['actual_exit_source_delivery_windows'] = result['actual_exit_source_delivery_windows']
    atomic_json(NEW/'summary.json', new['summary'])
    new_s = write_report(NEW)
    write_comparison_report(result, old_s, new_s)
    return result


def write_comparison_report(result, old, new):
    rows = ['# 固定 p00 补源训练对照', '',
        f"同一5,490候选和p00参数，复用至2021-01-08的5个闭市状态，从2021-01-11顺序重算。资料截止由{old['source_cutoff']}更新为{new['source_cutoff']}；仅用于已见2021—2023训练诊断。", '',
        '| 项目 | 原账 | 补源账 | 差额 |', '| --- | ---: | ---: | ---: |']
    for label, key in [('期末已知价净值（元）','terminal_equity'),('现金（元）','ending_cash'),
                       ('应收（元）','ending_receivable'),('费用（元）','fees'),
                       ('买入成交笔数','buy_fills'),('卖出成交笔数','sell_fills')]:
        rows.append(f"| {label} | {old[key]:,.2f} | {new[key]:,.2f} | {result['delta'][key]:+,.2f} |")
    rows += [f"| 累计净收益 | {old['net_return']:.2%} | {new['net_return']:.2%} | {100*result['delta']['net_return']:+.2f}个百分点 |", '',
        f"补源账年化{new['annualized_return']:.2%}，日收盘最大回撤{new['max_drawdown']:.2%}，期末{len(new['ending_positions'])}只库存；其中{len(new['ending_stale_marks'])}只沿最后已知旧报价标记。净值包含未出售库存。首个净值变化日为{result['first_changed_close']}，不能把后续全部差额机械归因于四笔退出。", '',
        '| 原长期持仓 | 原数量 | 补源账入场数量 | 首个合法卖单 | 首次实际退出确认 | 结果及未成原因 |',
        '| --- | ---: | ---: | --- | --- | --- |']
    for row in result['four_original_positions']:
        current, exit = row['new_entry'], row['first_actual_exit']
        stamp = f"{exit['recorded_at']}，{exit['price']:.2f}元，{exit['quantity']:g}股，{exit['interval_minutes']}m栏" if exit else '无'
        status = dict(exited='已退出',still_held='继续持有',not_entered_in_changed_chain='新资金链未入场')[row['status']]
        reason = json.dumps(row['unfilled_reason_counts'],ensure_ascii=False)
        rows.append(f"| {row['symbol']} | {row['old_quantity']:g} | {current['buy_quantity'] if current else 0:g} | {row['first_legal_order_at'] or '无'} | {stamp} | {status}；未成{row['unfilled_order_days']}日，{reason} |")
    rows += ['', '成交时钟为历史完整栏结束的确认钟。新数量随此前资金和持仓链变化；各笔按training_plan_id关联，不把新旧数量当成相同规模的纯退出试验。未成交日单到期，退出意图和库存继续保留。', '',
        '| 差额归组 | 入场计划数 | 净值贡献差额（元） |', '| --- | ---: | ---: |']
    names = dict(four_original_open_positions='四笔原期末持仓对应计划',other_common_plan='其余新旧均入场计划',
                 newly_filled_plan='新增成交计划',no_longer_filled_plan='新账未再成交的原计划')
    for row in result['contribution_groups']:
        rows.append(f"| {names[row['group']]} | {row['plans']} | {row['delta']:+,.2f} |")
    rows += ['', '各计划贡献按实际卖出净款−买入含费支出＋期末市值＋已确认分红权利计算，包含变化后的数量、费用和库存。分组是账务差额归并，不是分别重跑的因果反事实。逐计划见plan-change-attribution.csv。', '',
        '现金差额可由实际流水勾稽：', '', '| 现金变化来源 | 金额（元） |', '| --- | ---: |']
    labels = dict(buy_notional_effect='买入本金支出变化',sell_notional_effect='卖出本金回收变化',
                  fee_effect='费用变化',paid_dividend_effect='已付分红变化')
    for key, value in result['cash_bridge'].items():
        rows.append(f"| {labels[key]} | {value:+,.2f} |")
    rows += ['', f"现金差额{result['delta']['ending_cash']:+,.2f}＋库存市值差额{result['delta']['market_value']:+,.2f}＋应收差额{result['delta']['ending_receivable']:+,.2f}＝净值差额{result['delta']['terminal_equity']:+,.2f}元。", '',
        f"本账户实际使用本批补源{result['actual_exit_source_delivery_windows']}个原生窗口。其余无路径证券日的后补分类为{json.dumps(result['remaining_source_classifications'],ensure_ascii=False)}；未成交退出日单分类为{json.dumps(result['unfilled_exit_classifications'],ensure_ascii=False)}。详见remaining-source-gaps-classified.csv和exit-order-days-classified.csv。数量均为证券日或日单，不是独立交易笔数。", '',
        '原批1172个缺口已有614条真实路径、558个无交易解释；原四笔1136个未成退出日单对应595条路径和541个实际无交易日。这些是旧缺口的来源分解，新账户退出后不再消费的后续窗口不能算成额外成交。停牌/退市公告及Bao停牌状态均在本次撮合之后分类，未回填为历史卖出信号。未解释的新缺源继续保留。', '',
        f"未解释缺口落在原1172批次中的数量为{result['unexplained_source_in_original_batch']}。新增持仓链的未知退出路径分布如下；本净值仍受这些缺口影响。", '',
        '| 证券 | 未解释缺口证券日 | 首日 | 末日 |', '| --- | ---: | --- | --- |']
    for row in result['unexplained_source_by_symbol']:
        rows.append(f"| {row['symbol']} | {row['days']} | {row['first']} | {row['last']} |")
    rows += ['', '两笔新增成交沿原候选和原规则产生，其入场至实际退出净贡献为：', '',
             '| 证券 | 入场日 | 实际退出日 | 净贡献（元） |', '| --- | --- | --- | ---: |']
    for row in result['newly_filled_plans']:
        rows.append(f"| {row['symbol']} | {row['buy_day']} | {row['exits'][-1]['day'] if row['exits'] else '仍持有'} | {row['net_contribution']:+,.2f} |")
    rows += ['',
        f"原目录{result['original_files_unchanged']}个文件SHA逐一不变，原summary SHA为{result['original_summary_sha256']}。复用前缀的净值与逐笔完全一致；实际SQLite逐笔共有字段、现金、费用和分组净值差额均已对账。独立按买入、登记日权利、除权送股及上市可用日重建全程数量，整单T+1与送股可用日越界0，期末库存与账本一致。", '',
        '原冻结日线界缺失仍阻止成交，分类使用missing_price_limit；前缀旧原始原因字段保留。旧年度CSV数量假设与原费用假设继续沿用，新Parquet数量明确按股、Bao原生5m保持5m。公司行为冲突与原已知因子口径疑点保留在summary.json，不用补源掩盖。', '',
        '本轮只有一次固定p00训练后缀重算；模型、搜参、重新拟合及2024以后账户考试均为0。结果改善退出可靠性和资金使用判断，不等于完整五类交易员或#29全部完成。', '']
    (NEW/'补源对照.md').write_text('\n'.join(rows),encoding='utf8')


if __name__ == '__main__':
    result = compare()
    keys = ('formed_at','original_files_unchanged','delta','first_changed_close','contribution_groups',
            'remaining_source_classifications','unexplained_source_by_symbol',
            'unexplained_source_in_original_batch','actual_exit_source_delivery_windows')
    print(json.dumps(clean({k:result[k] for k in keys}),ensure_ascii=False))
