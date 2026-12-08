"""Render the completed first daily examination without resimulating trades."""
from itertools import product
from pathlib import Path
import json

import pandas as pd

from engine import BUY_TYPES
from kpl_exam import HERE,OUT


def run():
    root=OUT/'accounting-review'
    stats=json.loads((root/'summary.json').read_text('utf8'))
    review=json.loads((root/'review.json').read_text('utf8'))
    benchmarks=json.loads((OUT/'benchmarks.json').read_text('utf8'))
    quarter=pd.read_csv(root/'quarter-scores.csv')
    occupied=pd.read_csv(root/'pattern-environment.csv')
    lookup={(r['entry_type'],r['env_cell']):r for r in occupied.to_dict('records')}
    cells=[]
    for kind,emotion,index,mainline in product(BUY_TYPES,('冰点','修复','发酵/高潮','退潮'),('线上','线下'),('有主线','无主线')):
        cell='|'.join([emotion,index,mainline]);r=lookup.get((kind,cell))
        measured=kind in (BUY_TYPES[1],BUY_TYPES[2])
        if r:
            row=dict(r,status='observed_daily_initial',usable=False)
        elif measured:
            row=dict(entry_type=kind,env_cell=cell,closed_trades=0,pending=0,mean_net_ex_dividend=None,
                win_rate=None,trimmed_mean_ex_dividend=None,status='no_test_entry',usable=False)
        else:
            row=dict(entry_type=kind,env_cell=cell,closed_trades=None,pending=None,mean_net_ex_dividend=None,
                win_rate=None,trimmed_mean_ex_dividend=None,status='not_generated_in_daily_initial',usable=None)
        cells.append(row)
    pd.DataFrame(cells).to_csv(root/'usable-cells.csv',index=False,encoding='utf-8-sig')
    rows=[dict(book='新 KPL 主线股票规则',instrument_kind='stock',**{k:stats[k] for k in ('total_return','annual_return','maximum_drawdown')})]
    labels={'hold-510300':'510300 买入持有','local4-sector-board-etf-ew':'本地 4 只行业/板块 ETF 等权','old-rule-reference-not-rerun':'旧规则既有曲线参考'}
    for b in benchmarks:
        rows.append(dict(book=labels[b['book']],instrument_kind=b['instrument_kind'],**{k:b[k] for k in ('total_return','annual_return','maximum_drawdown')}))
    pd.DataFrame(rows).to_csv(root/'comparison.csv',index=False,encoding='utf-8-sig')
    lines=['# #29 附表二：新规则日线初版成绩','',
        '**结论：本版未达标，不能作为已验证可用的交易规则。** 2024Q1–2026Q2 累计收益 '+f"{stats['total_return']:.2%}，年化 {stats['annual_return']:.2%}，最大回撤 {stats['maximum_drawdown']:.2%}。"+
        '10 个季度只有 2026Q2 为正。这个结论针对本版程序定义，不能等同于 J 本人的交易成绩。','',
        '| 方案 | 类别 | 累计收益 | 年化 | 最大回撤 |','| --- | --- | ---: | ---: | ---: |']
    for r in rows:lines.append(f"| {r['book']} | {r['instrument_kind']} | {r['total_return']:.2%} | {r['annual_return']:.2%} | {r['maximum_drawdown']:.2%} |")
    lines += ['',
        'ETF 行单列为对照，新规则账户只买股票。4 只本地 ETF 为 515050、588000、588170、588200，偏向科技，**不能代表全部行业 ETF**；全行业对照仍待完整历史行情与证券范围。旧规则行直接归一化已有曲线，沿用旧费用，不重开旧考试。','',
        '| 季度 | 训练选定组合 | 当季收益 | 当季最大回撤 | 买入 / 卖出 |',
        '| --- | --- | ---: | ---: | ---: |']
    for r in quarter.to_dict('records'):
        lines.append(f"| {r['fold']} | {r['parameter_id']} | {r['total_return']:.2%} | {r['maximum_drawdown']:.2%} | {r['buys']} / {r['sells']} |")
    lines += ['',
        f"账户从 1,000 万元降至 {stats['terminal']:,.2f} 元，共 601 个交易日、321 次买入、469 次卖出分笔；311 笔持仓周期已结束，10 笔未结束。平均股票仓位 {stats['mean_stock_exposure']:.2%}，已付模拟费用 {stats['fees']:,.2f} 元，税前现金分红 {stats['dividends_gross']:,.2f} 元。790 笔成交中 T+0 为 0，卖出量均未超过此前可卖库存。",
        '',
        '已闭合的主升趋势持仓 307 笔，未归属现金分红的平均净收益 −3.66%；分歧低吸只有 4 笔，平均 −1.35%。主升趋势在八个有样本环境格中七格亏损，唯一正均值格只有九笔，去掉最好 5% 后仍为负。分歧低吸样本不足以确认可用。`usable-cells.csv` 列全五类买入 × 16 格；未生成的三类标为未考试，不能当成零收益。','',
        '## 本次实际执行的定义','',
        '主线直接来自赠送 KPL 包的日终题材字段。截至 2026-06-30 使用 116,439 条记录、777 个题材字符串；每只股票只沿用截止当天最后一次非空题材集合，后来的标签不倒灌早年。没有完整历史成分的地方明确称为“日终标签重建”，不把涨停名单说成板块全部成分。',
        '',
        '板块成交占比、涨停集中度、扩散、相对强弱由当时已知标签股票和日线计算。历史原生强度不足，五项中强度保留未知，另外四项要有三项连续转强才启动；启动天数和退潮占比回落只取附表值。主线龙头辨识度为最早涨停或板块最大涨幅，再按相对强弱、成交额排序；前一日龙头保留身份用于判断今日分歧，避免拿新赢家替换旧龙头。财务只用可用日期早于信号日的披露版本。','',
        '本版生成两类股票入场：启动/主升状态切换的趋势候选，以及主线强股下跌后触及 MA5/MA10 并收回的分歧低吸候选。五类卖法接口都已提供，尾盘套利、打板接力、中线好价格尚未生成可考试入场。10:00/10:30 在这一版没有触发机会，32 个规定组合保留完整记录，但这两个时刻对应的日线曲线相同。','',
        '每季度从此前三年的 32 个组合中，按账户年化收益/最大回撤选择，平局按 p00–p31 原序。训练中最优组合也全部亏损，没有用考试表现另选组合。季度按实际入场日归属，跨季度持仓保留原入场退出参数；各折冻结文件在上级目录 `fit-季度.json`。','',
        '成交用收盘后信号，在下一交易日按经当日因子换算的原价限价测试：买入最低价穿过一个价位、卖出最高价穿过一个价位才成交，封死涨跌停排除，成交记在限价。日线模型按先卖后买顺序处理，不能证明盘中先后顺序与具体可成交时刻；分钟修正版须核对。所有标的严格 T+1，不卖新买库存，不按回撤暂停，不设旧止损或移动止盈。单股 12%、原入场主线 30%、此前五日均额 2% 限制用于开仓。','',
        '地量只保留主升且成交占比继续增加的抱团候选。放量下跌与高位连续爆量的减仓数量尚无精确定义，本版没有补造固定减仓比例；这仍是规则修正版的缺口。','',
        '## 费用、公司行为与核对','',
        '按现有模拟佣金万三、最低 5 元，卖出印花税按 2023-08-28 前千一/之后万五，过户费万分之 0.1，另收 0.1% 滑点成本。它们是已配置模拟假设，不是确认的实盘券商费率。2022-07 前训练段过户费按同一模拟口径延伸；现金分红以税前金额计，未模拟持有期个人所得税。','',
        '股票分红送转从本地 dividend 包读取，SHA256 已与侧车相符；登记日记录资格、除权日计应收款及送转权益、支付日入现金，未上市送股不可提前出售。同日最新可知版本仍冲突的事件不擅选。查到的 null/0 重复表示已统一后复核，十折选择未变、训练网格未重跑，考试每日净值最大变化 '+f"{review['test_maximum_nav_change_cny']:.2f} 元。"+
        '两只曾被标注竞争版本的股票实际均未跨对应股权登记日持有，不能把标签直接当成收益缺口。','',
        '另有 2024-06-25/26 四只持仓的八个小幅因子变化诊断，原价与原件保留，没有凭因子跳动虚构送股；详见 `review.json`。','',
        '15 项纯规则/因果检查、3 项实际日线账户检查、1 项现有 rule_trader 消费接口检查分批通过，共 19 项。没有修改正式账本、晚间 inputs/run/decisions 或已发布预案；Astra 可通过 `rule29.bridge.trader_candidates` 送入当前规则交易员，真实消费者的提案路径已经调用验证。正式夜间数据接线和启用仍由 Astra 完成。','',
        '## 文件与下一步','',
        '- `accounting-review/quarter-scores.csv`：十折初版成绩与制度期。',
        '- `accounting-review/comparison.csv`：个股账户和 ETF 对照分列。',
        '- `accounting-review/usable-cells.csv`：五类买入 × 16 环境格，未考试项为缺值。',
        '- `accounting-review/trades.parquet`、`round-trips.csv`、`equity.csv`：逐笔、持仓周期和共享资金账户净值。',
        '- `training-all.csv`、`fits.json`、`exam-spec.json`：320 个训练组合结果、冻结参数与事前范围。',
        '',
        '已执行 #29 附表二第 2 项的日线初版考试。#29-5 整体仍待正式夜间采用、其余三类入场、量能减仓定义、全部行业 ETF 对照和分钟成交修正版。按原计划 11/8 晚交修正版；继续使用已冻结参数，不通过留出期重新搜索。模型调用 0。']
    (OUT/'初版成绩.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    (HERE/'结果.md').write_text('''# #29-5 当前交付

| 当前事项 | 状态 |
| --- | --- |
| #29 附表二第 2 项日线初版 | 已完成 2024Q1–2026Q2 十折新收益考试，结果未达标 |
| 正式夜间接线 | 交 Astra；当前 rule_trader 提案消费接口已实调验证 |

新方案累计 −66.29%，年化 −35.34%，最大回撤 74.55%；321 次买入、469 次卖出，T+0 成交 0。19 项检查分批通过。核对公司行为重复记录后每日净值变化为 0，十折已选参数没有改变。

主结果见 [日线初版成绩](daily_exam_v1/初版成绩.md)，实际逐笔和环境格表在 `daily_exam_v1/accounting-review/`。日线考试用赠送 KPL 日终题材加日线，不能与此前 CSRC 候选诊断底稿混算。`daily_exam_v1/prepared.pkl` 是本模块生成的本地可信缓存，不是卖家可执行文件。

稳定接口见 [接口](接口.md)。`bridge.trader_candidates` 可接当前 `rule_trader.propose_actions`，不修改其余负责人入口。旧一次性考试、旧 holdout 和已发布预案未重开，模型调用 0。

#29-5 整体尚未完成：余下三类入场、量能减仓规模、全部行业 ETF 对照和分钟核对仍待修正版；正式晚间接线由 Astra 负责。原行情 Sol 继续分钟口径；费用沿现有模拟假设，不冒称真实券商费率。按附表二 11/8 晚交修正版，不重新搜索已看过的考试期。
''',encoding='utf8')
    diagnostic=OUT/'attribution/attribution.json'
    if diagnostic.exists() and json.loads(diagnostic.read_text('utf8')).get('original_returns_valid_for_method_inference') is False:
        count=json.loads(diagnostic.read_text('utf8'))['out_of_range_fills']
        for path,link in ((OUT/'初版成绩.md','attribution/亏损归因一页.md'),(HERE/'结果.md','daily_exam_v1/attribution/亏损归因一页.md')):
            body=path.read_text('utf8');title,rest=body.split('\n',1)
            notice=f'\n> 后续诊断：原版发现 {count} 笔价格越出当日 K 线范围的成交。−35.34% / 74.55% 保留作查错记录，不能作为有效撮合成绩评价方法。代码检查已修，未重跑账户、未重选参数。见 [归因一页]({link})。\n'
            path.write_text(title+'\n'+notice+rest,encoding='utf8')
    corrected=OUT/'correction/run.json'
    if corrected.exists() and json.loads(corrected.read_text('utf8')).get('status')=='completed_fixed_fit_diagnostic_correction':
        s=json.loads((OUT/'correction/summary.json').read_text('utf8'))
        for path,link in ((OUT/'初版成绩.md','correction/纠错事实.md'),(HERE/'结果.md','daily_exam_v1/correction/纠错事实.md')):
            body=path.read_text('utf8');title,rest=body.split('\n',1)
            notice=f'\n> 已按原十折冻结参数完成一次价格范围纠错重建：诊断年化 {s["annual_return"]:.2%}、最大回撤 {s["maximum_drawdown"]:.2%}，越界成交和 T+0 均为 0。原训练也可能受同一错误影响，本账不能替代完整有效滚动成绩，不是独立验收。见 [纠错事实]({link})。\n'
            path.write_text(title+'\n'+notice+rest,encoding='utf8')
    print(str(OUT/'初版成绩.md'))


if __name__=='__main__':run()
