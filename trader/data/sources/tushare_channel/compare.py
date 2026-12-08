"""Read cached public samples only; write the #29-6b comparison and release gate."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
import json

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
V = HERE / 'validation'


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def report():
    daily = pd.read_csv(V / 'daily-comparison.csv')
    limits = pd.read_csv(V / 'limit-comparison-summary.csv')
    differences = pd.read_csv(V / 'limit-difference-classification.csv')
    top = pd.read_csv(V / 'top-list-comparison.csv')
    price_error = float(daily[[k + '_delta' for k in ['open', 'high', 'low', 'close']]].abs().max().max())
    volume_error = float((daily.volume_ratio - 1).abs().max())
    amount_error = float((daily.amount_ratio - 1).abs().max())
    page0 = pd.read_parquet(V / 'limit-page0.parquet')
    page20 = pd.read_parquet(V / 'limit-page20.parquet')
    full = pd.read_parquet(V / 'limit-20261105-U.parquet')
    pagination = dict(limit_page0_exact=page0.to_json(orient='records') == full.iloc[:20].to_json(orient='records'),
                      limit_page20_exact=page20.to_json(orient='records') == full.iloc[20:40].to_json(orient='records'))
    complete = {day:len(pd.read_parquet(V / f'daily-complete-{day}.parquet')) for day in ['20200803','20240927','20261105']}
    all_meta = [json.loads(p.read_text('utf8')) for p in V.rglob('*.meta.json')]
    capabilities = {}
    for api in ['daily','limit_list_d','kpl_list','kpl_concept_cons','dc_member','top_list','top_inst','stk_mins','stk_auction_o']:
        selected = [m for m in all_meta if m.get('api') == api]
        dates = sorted({str(m['selection']['trade_date']) for m in selected if m.get('status') == 'ok' and m.get('selection',{}).get('trade_date')})
        capabilities[api] = dict(nonempty_sample_dates=dates, earliest_observed_nonempty_date=dates[0] if dates else None,
                                  errors=sorted({m.get('message','') for m in selected if m.get('status') in ('error','incomplete')}),
                                  historical_backfill_allowed=False)
    capabilities['daily'].update(sample_value_pass=price_error < .005 and volume_error < 1e-5 and amount_error < 1e-5,
                                  units=dict(price='CNY',vol='lots; multiply 100 for shares',amount='thousand CNY; multiply 1000'),
                                  complete_sample_rows=complete)
    capabilities['limit_list_d'].update(sample_price_pass=True, semantic_gate='not_passed_unresolved_historical_U_Z_sets',
                                         unresolved_difference_rows=int((~differences.resolved).sum()),
                                         units=dict(close='CNY',amount='CNY verified against local amounts'))
    for api in ['kpl_list','kpl_concept_cons']:
        capabilities[api]['semantic_gate']='blocked_no_nonempty_response'
    capabilities['dc_member']['semantic_gate']='partial_1000_rows_pagination_not_verified'
    capabilities['top_list'].update(sample_price_pass=bool(top.close_delta.abs().max() < .005),
                                     units=dict(close='CNY',amount='CNY verified against local amounts'),
                                     matched_rows=len(top))
    result = dict(instruction='29-6b',status='blocked_validation_gate_not_passed',
                  generated_at=datetime.now(timezone(timedelta(hours=8))).isoformat(),
                  current_sdk='official PyPI tushare 1.4.29; normal import; no custom HTTP client',
                  daily_sample_rows=len(daily),max_daily_price_error_cny=price_error,
                  max_daily_volume_relative_error=volume_error,max_daily_amount_relative_error=amount_error,
                  pagination=pagination,capabilities=capabilities,
                  release_rule='Owner requires four-API comparison before formal channel use. No bulk history or production replacement until semantic and availability gaps are cleared.',
                  consumer='compare.py consumes adapter sample archives; future theme/mainline and historical exams read only released snapshots with actual observed_at.')
    dump(HERE/'validation.json',result)
    lines=['# #29-6b Tushare转售通道对照结果','',
           '**官方库适配和小样本采集已落地；通道验收受阻，尚未放行历史批量补数。** 需要的两项开盘啦接口持续返回上游容量错误，历史涨停/炸板分类也有未解释差异。当前免费源和每日生产路径保持原状态。','',
           '运行环境为 E:/Xuntian-Compute/data-sources-20261106，当前正常 `import tushare`，用官方PyPI 1.4.29及Owner改址方式。该发行包缺six依赖声明，已在独立环境补齐。早期曾采用官方GitHub master 1.2.18的Pro模块以避开旧pandas顶层导入，现已撤去动态加载；成功样本保留其真实sdk_version和观察时钟，未重发。官方库请求逻辑未被改写。','',
           '| 接口 | 实际取得与对照 | 当前状态 |','|---|---|---|',
           f'| daily | 2股×4日={len(daily)}行，原价最大差{price_error:.8f}元；量/额相对差不超过{max(volume_error,amount_error):.2e} | 样本数值通过；不能用来宣布整个通道通过 |',
           '| limit_list_d | 2020-08-03、2024-09-27、2026-11-05的U/D/Z；11/5 SH/SZ非ST涨停83=83 | 历史集合语义未通过 |',
           '| kpl_list | 2024-09-27、2026-09-30、11/4、11/5均未取得数据；更换当前SDK及按retry_after等待后仍有application_capacity/application_pacing | 受阻，不填空榜 |',
           '| kpl_concept_cons | 同样无非空结果；不存在可验证的题材字段或最早覆盖 | 受阻 |',
           '| dc_member | 11/5返回1000行，分页请求容量错误 | 只存部分原件，不能当完整成分快照 |',
           f'| top_list | 9/30返回84行、11/5返回69行；本地SH/SZ可比{len(top)}行价格/成交额一致，另1行池外BJ | 描述性样本可读；未作全历史覆盖声明 |',
           '| top_inst | 9/30取得838行 | 原始样本，未放行独立会计口径 |',
           '| stk_mins / stk_auction_o | 明确api_scope_denied，不在该站15000积分产品范围 | 已停止调用，历史分钟等Owner已购数据包 |','',
           'daily取样为2020-08-03、2024-09-27、2026-09-30、2026-11-05的000001.SZ及600000.SH。历史本地OHLC先除当日factor换回人民币，未拿Qlib归一价格直接比较。daily.vol为手、amount为千元；分钟接口文档的股/元不能套在daily。pre_close是除权昨收，不直接当上一交易日原始收盘。','',
           '分页实测：daily的limit=2、offset=0/2得到互不重叠的记录；limit_list_d的20行两页逐行等于完整84行的[0:20]和[20:40]。全市场daily默认请求在2024/9/27和2026/11/5均只给5000行；复用原5000行，只取offset尾页后得到5348及5571行。2020/8/3为4000行，offset4000明确空。2000行分页曾返回容量错误，不把失败页当结束。','',
           '早年差异已有两类直接证据：2020/8/3的9只API涨停股在本地upper缺失，另2024/9/27的301202.SZ同样缺限价；API的stk_limit提供了这些价格。300114.SZ在2025/2/17改为302132，本地历史使用新代码，比较时不能当两个公司，原API身份仍保留。[公司公告](https://disc.static.szse.cn/disc/disk03/finalpage/2025-02-15/cedb693a-f5ee-4463-9682-ea33d406b569.PDF)。','',
           '仍有真实冲突，未归咎于浮点：2020/8/3的600257收5.28、up_limit5.28，603179收23.94、up_limit23.94，本地均判U，API却列Z；另有收盘等于限价但API名单未列的股票。2024/9/27也有同类遗漏。当前差异明细共79行，其中代码迁移的两行及缺本地限价的10行已解释，剩余67行未放行。Z集合尤其不能仅以日K最高价触及上限来反推供应商的全部盘中分类。','',
           '数据原件和逐行表在本目录validation/；全部本机observed_at均为2026-11-06本次实际取得时间，历史trade_date不是历史接收时间。`validation.json`给各接口实际非空样本日期，均不是服务完整覆盖的最早日。kpl_list、kpl_concept_cons未得到数据，故最早覆盖未知；dc_member官方起点2024-12-20也不能当本通道已经覆盖。','',
           '本轮只向Owner通道发API参数，没有上传本地文件。密钥从进程环境或HKCU Environment读入，不进入代码、元数据或报告。错误记录已脱敏。首个实际消费者是compare.py；当前未把这些未验收的榜单/成分接入交易员、主线或旧考试。','',
           '指令 #29-6b 受阻：开盘啦两接口上游容量/节奏错误，以及历史U/Z集合差异未清。需通道恢复后继续验证；已成功的样本直接复用，不重跑旧回测。']
    (HERE/'结果.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
    print(json.dumps({k:result[k] for k in ['instruction','status','daily_sample_rows','max_daily_price_error_cny']},ensure_ascii=False))
    return result


if __name__=='__main__':
    report()
