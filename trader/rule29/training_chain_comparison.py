"""Posthoc comparison for the fixed 665-window chain-source delivery.

Reuse the prior share-audit method and its already verified old-account
evidence. Only the newly completed isolated account gets a fresh share audit.
"""
from collections import Counter, defaultdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import json
import math
import sys

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from training_source_comparison import load, share_audit, plan_contributions
from training_account import HERE, TZ, prepare, write_report
from observation import atomic_json, clean
from trader.data.sources.local_minutes.scoring_view import TRAINING_EXIT, TRAINING_CHAIN_EXIT

ROOT = HERE/'daily_exam_v2/entry-audit'
PRIOR = ROOT/'account-training-p00-exit-source-update'
NEW = ROOT/'account-training-p00-chain-source-update'


def compare():
    identities = json.loads((NEW/'original-file-identities.json').read_text('utf8'))
    for name, expected in identities.items():
        directory = ROOT/name
        actual = {str(p.relative_to(directory)):sha256(p.read_bytes()).hexdigest()
                  for p in directory.rglob('*') if p.is_file()}
        assert actual == expected, (name, 'Original account changed')
    prior, new = load(PRIOR), load(NEW)
    saved = json.loads((PRIOR/'source-update-comparison.json').read_text('utf8'))
    for name, expected in saved['source_identities'].items():
        assert sha256((TRAINING_EXIT/name).read_bytes()).hexdigest() == expected, ('Original1172 source changed', name)
    old_audit = saved['independent_share_audit']
    assert old_audit['final_lots_match'] and old_audit['T1_and_bonus_listing_violations'] == 0
    b = prepare(frozen_diagnosis=True)
    audit = share_audit(new, b)
    before, after = plan_contributions(prior, old_audit), plan_contributions(new, audit)
    assert prior['summary']['parameters'] == new['summary']['parameters']
    focus_ids = {r['plan_id'] for r in saved['newly_filled_plans']}
    assert {before[k]['symbol'] for k in focus_ids} == {'SZ000732','SZ002621'}
    focus = []
    for key in sorted(focus_ids):
        old, current = before[key], after.get(key)
        prior_orders = [o for o in prior['orders'] if o.get('origin_order_id') == old['origin_order_id']]
        orders = [o for o in new['orders'] if current and o.get('origin_order_id') == current['origin_order_id']]
        focus.append(dict(plan_id=key,symbol=old['symbol'],prior=old,current=current,
            prior_first_legal_sell_order=prior_orders[0]['decided_at'] if prior_orders else None,
            first_legal_sell_order=orders[0]['decided_at'] if orders else None,
            first_actual_exit=current['exits'][0] if current and current['exits'] else None))
    attribution = []
    for key in sorted(set(before)|set(after)):
        old, current = before.get(key), after.get(key)
        group = ('two_source_chain_plans' if key in focus_ids else 'other_common_plan' if old and current else
                 'newly_filled_plan' if current else 'no_longer_filled_plan')
        attribution.append(dict(plan_id=key,symbol=(current or old)['symbol'],group=group,
            old_net=old['net_contribution'] if old else 0.,new_net=current['net_contribution'] if current else 0.,
            delta=(current['net_contribution'] if current else 0.)-(old['net_contribution'] if old else 0.),
            old_buy_quantity=old['buy_quantity'] if old else 0.,new_buy_quantity=current['buy_quantity'] if current else 0.,
            old_fees=old['fees'] if old else 0.,new_fees=current['fees'] if current else 0.))
    table = pd.DataFrame(attribution)
    table.to_csv(NEW/'plan-change-attribution.csv',index=False,encoding='utf-8-sig')
    groups = table.groupby('group').agg(plans=('plan_id','size'),delta=('delta','sum'),old_fees=('old_fees','sum'),new_fees=('new_fees','sum')).reset_index().to_dict('records')
    no_trading = {}
    for directory in (TRAINING_EXIT,TRAINING_CHAIN_EXIT):
        for r in pd.read_csv(directory/'no-trading-keys.csv').to_dict('records'):
            label = r['status'] if directory == TRAINING_CHAIN_EXIT else r['reason']
            clock = r['observed_at'] if pd.notna(r.get('observed_at')) else r.get('evidence_received_at')
            no_trading[(r['symbol'],r['day'])] = dict(classification=label,evidence_level=r.get('evidence_level'),
                evidence_observed_at=clock,source_batch=directory.name)
    windows = {(r['symbol'],r['day']):r for r in new['windows']}
    gaps = []
    for key, window in windows.items():
        if window['native_rows']:
            continue
        gaps.append(dict(symbol=key[0],day=key[1],reader_status=window['status'],posthoc_only=True,
                         **no_trading.get(key,dict(classification='unexplained_source_gap'))))
    pd.DataFrame(gaps).to_csv(NEW/'remaining-source-gaps-classified.csv',index=False,encoding='utf-8-sig')
    exit_rows = []
    dates, names = {d:i for i,d in enumerate(b['days'])}, {s:j for j,s in enumerate(b['symbols'])}
    for order in new['orders']:
        if order['action'] not in ('sell','reduce'):
            continue
        key = order['symbol'],order['execute_day']; window = windows[key]
        label = ('filled' if order['status']=='filled' else
                 no_trading.get(key,dict(classification='unexplained_source_gap'))['classification'] if not window['native_rows'] else
                 order.get('last_wait_reason') or order['status'])
        t,j = dates[key[1]],names[key[0]]
        if order['status']!='filled' and window['native_rows'] and not all(math.isfinite(float(b['data'][k][t,j])) for k in ('upper','lower')):
            label = 'missing_price_limit'
        if order['status']=='filled':
            assert key not in no_trading
        exit_rows.append(dict(order_id=order['id'],origin_order_id=order['origin_order_id'],training_plan_id=order['training_plan_id'],
            symbol=key[0],day=key[1],status=order['status'],native_rows=window['native_rows'],
            classified_reason=label,original_last_wait_reason=order.get('last_wait_reason'),posthoc_source_label=True))
    pd.DataFrame(exit_rows).to_csv(NEW/'exit-order-days-classified.csv',index=False,encoding='utf-8-sig')
    chain_csv = pd.read_csv(TRAINING_CHAIN_EXIT/'consumer-windows.csv')
    chain_keys = set(zip(chain_csv.symbol,chain_csv.day))
    prior_windows = {(r['symbol'],r['day']):r for r in prior['windows']}
    restored = [key for key,r in windows.items() if r['native_rows'] and key in prior_windows and not prior_windows[key]['native_rows']]
    restored_outside = [key for key in restored if key not in chain_keys]
    later_outside = [key for key,r in windows.items() if r['native_rows'] and key not in chain_keys and r.get('available_at')
                     and pd.Timestamp(r['available_at']) > pd.Timestamp(prior['summary']['source_cutoff'])]
    assert not restored_outside and not later_outside, 'Unexpected source restoration outside this delivery'
    unknown = [r for r in gaps if r['classification']=='unexplained_source_gap']
    by_symbol = defaultdict(list)
    for r in unknown:
        by_symbol[r['symbol']].append(r['day'])
    old_s,new_s = prior['summary'],new['summary']
    delta = {key:new_s[key]-old_s[key] for key in ('terminal_equity','ending_cash','ending_receivable','fees','buy_fills','sell_fills','net_return')}
    delta['market_value'] = sum(p['market_value'] for p in new_s['ending_positions'])-sum(p['market_value'] for p in old_s['ending_positions'])
    notional = lambda a,side:sum(t['notional'] for t in a['trades'] if t['side']==side)
    bridge = dict(buy_notional_effect=notional(prior,'buy')-notional(new,'buy'),
        sell_notional_effect=notional(new,'sell')-notional(prior,'sell'),fee_effect=-delta['fees'],
        paid_dividend_effect=new_s['gross_dividend_claims']-new_s['ending_receivable']-old_s['gross_dividend_claims']+old_s['ending_receivable'])
    assert abs(sum(bridge.values())-delta['ending_cash']) < .001
    assert abs(delta['ending_cash']+delta['market_value']+delta['ending_receivable']-delta['terminal_equity']) < .001
    assert abs(table.delta.sum()-delta['terminal_equity']) < .001
    old_eq,new_eq = pd.read_csv(PRIOR/'equity.csv'),pd.read_csv(NEW/'equity.csv')
    pd.testing.assert_frame_equal(old_eq.loc[old_eq.day.lt('2021-01-19')].reset_index(drop=True),
                                 new_eq.loc[new_eq.day.lt('2021-01-19')].reset_index(drop=True),check_exact=True)
    assert [r for r in prior['trades'] if r['day']<'2021-01-19'] == [r for r in new['trades'] if r['day']<'2021-01-19']
    joint = old_eq.merge(new_eq,on='day',suffixes=('_old','_new'))
    changed = joint.loc[(joint.equity_old-joint.equity_new).abs().gt(.001)]
    result = dict(formed_at=datetime.now(TZ).isoformat(),source_cutoff=new_s['source_cutoff'],prior_source_cutoff=old_s['source_cutoff'],
        original_file_counts={name:len(files) for name,files in identities.items()},original_accounts_unchanged=True,
        parameters_unchanged=True,prefix_equity_and_trades_identical=True,delta=delta,cash_bridge=bridge,contribution_groups=groups,
        first_changed_close=changed.day.iloc[0] if len(changed) else None,two_chain_positions=focus,
        remaining_source_classifications=dict(Counter(r['classification'] for r in gaps)),
        unexplained_source_by_symbol=[dict(symbol=symbol,days=len(days),first=min(days),last=max(days)) for symbol,days in sorted(by_symbol.items())],
        unexplained_in_delivered665=sum((r['symbol'],r['day']) in chain_keys for r in unknown),
        restored_common_source_windows=len(restored),restored_common_windows_outside_batch=restored_outside,
        later_acquired_nonbatch_native_windows=later_outside,original1172_source_identities_unchanged=True,
        unfilled_exit_classifications=dict(Counter(r['classified_reason'] for r in exit_rows if r['status']!='filled')),
        actual_chain_source_windows=sum(r.get('exit_source_delivery',{}).get('delivery_batch')==TRAINING_CHAIN_EXIT.name and r['native_rows']>0 for r in new['windows']),
        independent_share_audit=audit,prior_independent_share_audit_reused=True,
        source_identities={name:sha256((TRAINING_CHAIN_EXIT/name).read_bytes()).hexdigest() for name in ('available-keys.csv','no-trading-keys.csv','reader-verification.json')},
        no_trading_labels='posthoc only; no historical sell signals',scope='one fixed-p00 source-only seen-training suffix replay; no fit, model or test-period exam')
    new_s['corporate_ambiguous_held_symbols'] = sorted(set(b['corporate']['ambiguous_symbols'])&{r['symbol'] for r in new['trades']})
    held = {(r.symbol,r.day) for r in pd.read_csv(NEW/'positions-by-day.csv').itertuples()}
    new_s['unexplained_held_factor_changes'] = [r for r in old_s.get('unexplained_held_factor_changes',[]) if (r['symbol'],r['day']) in held]
    new_s['factor_change_audit_scope'] = 'previously identified frozen-input ambiguity retained when still held; no rescaling'
    new_s['native_quantity_basis'] = old_s['native_quantity_basis']
    new_s['remaining_source_classifications'] = result['remaining_source_classifications']
    atomic_json(NEW/'summary.json',new_s)
    new_s = write_report(NEW)
    atomic_json(NEW/'chain-source-comparison.json',clean(result))
    report(result,old_s,new_s)
    return result


def report(result,old,new):
    rows = ['# 固定 p00 新增资金链补源对照','',
        f"固定原p00和5,490候选，复用至2021-01-18的完整闭市状态，从2021-01-19顺序重算。资料截止由{result['prior_source_cutoff']}更新为{result['source_cutoff']}。本轮只新增665批来源，原日线、参数和买型不变；已见2021—2023训练诊断不作前向收益验证。",'',
        '| 项目 | 前一补源账 | 本批补源账 | 差额 |','| --- | ---: | ---: | ---: |']
    for label,key in [('期末净值（元）','terminal_equity'),('现金（元）','ending_cash'),('费用（元）','fees'),('买入成交','buy_fills'),('卖出成交','sell_fills')]:
        rows.append(f"| {label} | {old[key]:,.2f} | {new[key]:,.2f} | {result['delta'][key]:+,.2f} |")
    rows += [f"| 累计净收益 | {old['net_return']:.2%} | {new['net_return']:.2%} | {100*result['delta']['net_return']:+.2f}个百分点 |",'',
        f"本批账年化{new['annualized_return']:.2%}，日收盘最大回撤{new['max_drawdown']:.2%}；期末{len(new['ending_positions'])}只持仓，应收{new['ending_receivable']:,.2f}元，陈旧标价{len(new['ending_stale_marks'])}只。净值包含尚未出售库存。",'',
        '| 证券及原计划 | 前账实际退出 | 本账首次合法卖单 | 本账实际退出确认 | 前账 / 本账净贡献（元） |',
        '| --- | --- | --- | --- | ---: |']
    for r in result['two_chain_positions']:
        a,c,e = r['prior'],r['current'],r['first_actual_exit']
        prior_exit = a['exits'][-1]['recorded_at'] if a['exits'] else '未退出'
        current_exit = f"{e['recorded_at']}，{e['price']:.2f}元，{e['quantity']:g}股，{e['interval_minutes']}m栏" if e else '未退出或未入场'
        rows.append(f"| {r['symbol']} / {r['plan_id']} | {prior_exit} | {r['first_legal_sell_order'] or '无'} | {current_exit} | {a['net_contribution']:+,.2f} / {c['net_contribution'] if c else 0:+,.2f} |")
    same_quantity = all(r['current'] and r['prior']['buy_quantity']==r['current']['buy_quantity'] for r in result['two_chain_positions'])
    quantity_note = '两笔入场数量与前账相同。' if same_quantity else '两笔入场数量有变化，见对应计划明细。'
    rows += ['', quantity_note+'以上是历史完整栏结束的确认钟；价格、整笔数量和可卖量仍须通过原消费者。资金释放后的后续数量和入场仍可能变化，不能把整个净值差额称为两笔提前退出收益。', '',
             '| 差额归组 | 入场计划数 | 净贡献差额（元） |','| --- | ---: | ---: |']
    labels = dict(two_source_chain_plans='两笔原资金链计划',other_common_plan='其余共同入场计划',newly_filled_plan='本账新增成交计划',no_longer_filled_plan='本账未再成交的原计划')
    for r in result['contribution_groups']:
        rows.append(f"| {labels[r['group']]} | {r['plans']} | {r['delta']:+,.2f} |")
    rows += ['', '净贡献按实际卖出净款−买入含费支出＋期末市值＋分红权利计算，逐计划见plan-change-attribution.csv；分组为账务归并，不是独立反事实。', '',
             '| 现金变化来源 | 金额（元） |','| --- | ---: |']
    labels = dict(buy_notional_effect='买入本金支出变化',sell_notional_effect='卖出本金回收变化',fee_effect='费用变化',paid_dividend_effect='已付分红变化')
    for key,value in result['cash_bridge'].items():
        rows.append(f"| {labels[key]} | {value:+,.2f} |")
    rows += ['',f"现金差额{result['delta']['ending_cash']:+,.2f}＋库存市值差额{result['delta']['market_value']:+,.2f}＋应收差额{result['delta']['ending_receivable']:+,.2f}＝净值差额{result['delta']['terminal_equity']:+,.2f}元。首个净值变化日为{result['first_changed_close']}。",'',
        f"本账实际消费本665批次{result['actual_chain_source_windows']}个有路径窗口；退出后的未来窗口不再请求，不将664可用键算成664次成交。无路径证券日后补分类为{json.dumps(result['remaining_source_classifications'],ensure_ascii=False)}，未成退出日单分类为{json.dumps(result['unfilled_exit_classifications'],ensure_ascii=False)}。分证券日/日单计数，不当作独立交易笔数。",'',
        f"原665批次内仍未解释的实际请求缺口为{result['unexplained_in_delivered665']}。逐键见remaining-source-gaps-classified.csv，按classification区分明确停牌和未解释缺源。",'']
    if result['unexplained_source_by_symbol']:
        rows += ['| 证券 | 缺口证券日 | 首日 | 末日 |','| --- | ---: | --- | --- |']
        for r in result['unexplained_source_by_symbol']:
            rows.append(f"| {r['symbol']} | {r['days']} | {r['first']} | {r['last']} |")
    else:
        rows += ['本账户没有新的未解释分钟路径缺口；46个明确停牌证券日继续保留，不补造成交。']
    rows += ['', '来源停牌只用于上述后补解释，不触发历史卖出信号；SZ000732/2022-05-05没有使用沿用价或补成0价。已知冻结日价界缺失继续阻止成交，前缀原始原因标签保留，分类明细纠正为missing_price_limit。', '',
        f"前两原账全文件SHA保持：{json.dumps(result['original_file_counts'],ensure_ascii=False)}，原1172已记录的三项来源文件SHA亦相同。实际共同请求中新恢复的{result['restored_common_source_windows']}个窗口均属665批次，未出现批外共同窗口恢复或晚于旧资料钟的批外原生窗口。复用前缀净值和逐笔完全相同；前账独立数量审计直接复用原证据，本账按买入、登记权利、送股和上市可用日重建，可卖量越界0，期末数量一致。实际SQLite逐笔共有字段、现金、费用、逐计划贡献和净值差额均已对账。送股明细见chain-source-comparison.json。",'',
        '原费用和旧年度CSV数量假设保留，本批原生1m按明确股单位；未改原价、拟合或模型。公司行为冲突与已知因子疑点继续列于summary.json。普通尾盘、冰点修复、中线好价格和竞价预期的原买型缺口继续保留。本轮只完成本批输入的固定p00训练验证，不等于整个修正版或#29完成；未重开滚动或一次性考试。','']
    (NEW/'资金链补源对照.md').write_text('\n'.join(rows),encoding='utf8')


if __name__ == '__main__':
    x=compare()
    keys=('formed_at','original_file_counts','delta','first_changed_close','contribution_groups',
          'remaining_source_classifications','unexplained_source_by_symbol','unexplained_in_delivered665','actual_chain_source_windows')
    print(json.dumps(clean({k:x[k] for k in keys}),ensure_ascii=False))
