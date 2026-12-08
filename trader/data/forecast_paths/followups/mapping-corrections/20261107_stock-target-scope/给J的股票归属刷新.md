# 股票目标归属修正

原结果已生效：38条记录中的48个股票提及对象从预测 `objects` 移到 `background_observations`。27条现为 `object_unresolved`，其余11条仍保留有证据支持的目标；背景的三日价格完整，不再使预测对象完成。原J增量链已自动采用，本窗未再次调用更新；随后原链自然重入为checked=0、changed=0。修正批次应看本目录 `change.json`，而非把最新例行检查的0当作没有修正。

| 案例 | 当前预测对象 | 保留的背景观察 | 状态 |
| --- | --- | --- | --- |
| J-2026-08-25-005，target飞龙股份（002536） | 空 | SZ002837英维克，原4日日线及分钟材料 | object_unresolved |
| J-2026-09-28-001，target大盘/短线出手节点 | 空 | SZ000045深纺织，原4日日线及分钟材料 | object_unresolved |

没有依据target给飞龙新增SZ002536，也未给大盘强配指数。原话中的英维克业绩、深纺织沾边只是现有背景。背景身份保留原 `mapping`、原 `role` 和价格来源，并另标 `observation_role=background_literal_mention_not_forecast_target`。

有可靠证据的目标仍保留：长飞光纤SH601869由原target和原话同名支持，哈药SH600664沿已有明确reply_to父消息更正，世运电路SH603920沿原target和原话支持；同段其他公司的价格归入背景。目标里出现一个代码、原话却只提到另一只证券，不构成新增目标身份的依据。

原接口和字段变化如下：

```python
from workspace.trader.data.sources.local_minutes import read_forecast_followup

row = read_forecast_followup('J-2026-08-25-005')
assert row['objects'] == []
assert row['market_followup_status'] == 'object_unresolved'
background = row['background_observations'][0]  # SZ002837，不能呈现为飞龙走势
```

`objects`、`original_intent.grouping.objects` 和 `observed_intraday_sources` 只含被支持的预测对象。背景分别在 `background_observations`、`background_intraday_sources`；背景不决定 `market_followup_status`。`observations.csv` 已排除这两条的目标价格，`background-observations.csv` 保留其原价；`candidate-status.csv` 同时列目标与背景ID。原 `target / claim / horizon / source_ids / securities` 没有改写，原意命中与outcome仍空。

保真检查确认：38条中的61套目标/背景日线包和25个原生分钟视图与修正前值完全相同；48个转背景对象共192行日线CSV。38条输入和价格源均未变化，复用了既有观察，没有重新读日线价格或分钟路径。另662条结果保持相同。两阶段有4个重复候选，和前一轮7条板块修正合计涉及41个不同记录，不能直接相加为45。

本目录的 `before-results.jsonl / before-state.json / before-summary.json` 于04:32:27、修改股票策略前保存，旧代码为CodeGraph v17。38条替换前的完整结果也已分别写入原 `mapping-history/`，逐条内容哈希与本次旧快照一致。`corrections.jsonl` 提供候选ID、发布日期、旧/新形成时刻、移入背景的ID和旧结果路径；`corrected-results.jsonl` 是38条已生效结果快照。日常读取仍用原API。

日记继续由J维护，本窗未写日记或修改J消费者。请按本目录精确候选ID和旧形成token，刷新相应“目标后续”派生段：对象未核定的记录不再用背景证券价格说明目标后路；如保留背景价格，单列“背景观察”，不要放回预测对象分组。板块阶段的旧增量只是当时快照，涉及股票的这4个重叠候选以本次结果为准。无需重新解读全量日记或运行模型、行情和收益。

11项回归检查通过，包括两个指定问题、合法个股名称/代码、哈药前文证据、背景日线/分钟隔离、保留价格复用和成熟缓存；没有重复模型、账户、行情或考试。
