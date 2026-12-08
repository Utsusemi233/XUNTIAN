# #23-1 纸面账接口

代码位于 E:/XUNTIAN/workspace/trader/，正式库由集成入口指定为 books.sqlite。复用原 paperlab.storage.exclusive 及原账户目录 writer.lock；不初始化或提交旧账的 state、journal、冻结计划。每个比较账本金1000万元，core/medium/short/trial共用一份现金；比较账净值不能相加。

实际账本与测试使用解释器：E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe。它可导入原paperlab.storage及其RQAlpha依赖；CLI读取Parquet所需依赖由集成入口处理。

```python
from trader.ledger import open_or_connect, execution_permissions
from trader.rule_trader import propose_actions, benchmark_actions
ledger = open_or_connect(db_path, calendar, mode="paper")
ledger.init(portfolio_id, created_at, initial_cash=10_000_000)
ledger.snapshot(portfolio_id, cutoff)  # 或 day="YYYY-MM-DD"
permissions = execution_permissions(context, short_ready=False)
account = ledger.update_permissions(portfolio_id, observed_at, permissions)  # Pro之前调用，返回含risk_limits的快照
ledger.queue_decision(portfolio_id, decision_id, decided_at, actions, rules_version,
    diary="", risk_p=None, input_ref=None, permissions=permissions, signal_day=None)
ledger.settle_open(day, quotes, cutoff, cash_returns=[], corporate_actions=[], portfolio_id=None)
ledger.mark_close(day, quotes, cutoff, cash_returns=[], corporate_actions=[], portfolio_id=None)
ledger.trades(portfolio_id)
rule_actions = propose_actions(context, short_ready=False)
etf_actions = benchmark_actions("benchmark-510300")
```

portfolio_id固定为trader-xuntian-v1、trader-rule-v1、benchmark-510300、benchmark-515080。rehearsal仅用于临时库，可指定临时account_directory；paper强制原账户锁目录。两种模式都拒绝未来成交。rehearsal保留实际decided_at及报价observed_at，以signal_day指向历史信号日，实际当前cutoff处理过去开盘；不算正式历史预测。init及相同decision_id的重送幂等；已有决定不能换内容。输入时间须含时区。跨午夜补跑传signal_day=真实信号交易日，执行日取该日下一交易日；decided_at仍保留实际时间。paper必须早于执行日09:00，否则抛出Missed decision deadline，不能顺延冒充准时；rehearsal允许实际当前时钟排历史开盘，仍拒绝未来成交。

动作字段与Pro一致：symbol/sleeve/action/target_weight/reason/references，引用含qid/forecaster_id/prob；references可为空，调用方validate负责核对真实pattern/card/previous_decision依据并保存basis。target_weight占整个交易员净值。接受max_open_gap（别名gap_cap）、stop_loss_pct（正负均规范为负）、take_profit_pct、max_holding_sessions及数值exit_rules。文字stop_loss/take_profit/waiting_for保留，不猜译。数值条件None按未设置移除；候选None不注入number转换，不改成0；exit_rules须为结构化dict，文字列表拒绝执行。risk_p仅保存，不决定仓位。

资格来自调用方permissions，不从模型文字认定。update_permissions(portfolio_id, observed_at, permissions)仅更新可信输入与持续指数状态，不产生决定、订单或成交，也不改last_decision；observed_at保留本次处理的实际时钟。模型失败时仍可按已更新的风险上限处理开盘。execution_permissions(context, short_ready=...)提取同批candidates/environment_cell/active_cards；候选的usable、env_cell、setup及固定退出数值会注入订单，高开上限只能收紧。成绩单未就绪传False，短线上限为0。中线卡支持status或state字段，必须包含对应symbols；等好价格须候选setup=goodprice。同卡或同theme_id合计不超过25%。eligible=False的候选由规则交易员跳过。抽象set_target按当前该仓权重映射buy/add/reduce/hold；配置切换卖出原底仓ETF。reduce_core_cap/restore_core_cap通过permissions.index_context及持久core_index_reduced状态约束整个底仓，未知或未触发维持原状态；该约束将当前底仓上限再减半，两个买入持有基准豁免。

3.0硬上限：底仓60%、中线50%、短线20%、试错5%、合计100%；个股10%、短线单笔5%。DD≥8%各子仓减半；DD≥15%只留底仓30%、试错5%，收回从峰值至最低点一半损失后解除。连续4笔已实现亏损后短线单笔降至2.5%，非亏损成交重置。硬裁剪、无预算或缺价原因保留在orders；无法卖出的被动超限列在risk_overhang。两个ETF对照始终买入持有，不套用交易员的策略仓位与DD规则。

报价为{symbol: {day, observed_at, open或close, upper, lower可选, tick=0.01, factor=1, prev_close, source, price_basis="unadjusted"}}，价格单位元。开盘只读取open、上下限、factor、前收；不读当天HLCV。开盘观测最早9:25、收盘最早15:00；必须早于cutoff。缺价pending，涨停开盘买入void，高开超招式上限void；已知跌停开盘卖出pending。上下限比较容差均为tick×0.51；ETF实际报价传0.001，旧输入缺tick时沿用股票0.01。股票/ETF使用T+1与支持的申报数量，买卖各0.1%费用；发生调仓时为最多一轮全卖全买预留开盘净值0.2%的手续费空间，避免后续费用把先成交子仓推过上限。未成交普通开盘单收盘过期；强制退出保留到下一开盘。

数值止损/止盈/持有期于收盘检查，次日实际交易日开盘执行。支持exit_rules.close_below/close_above/close_below_field；缺少指标字段明确记录。触发单不会被后续模型决定撤掉，同日新买单让位给退出单。持有期包括买入日；触发按整个同子仓同标的退出。hold/add附新数值条件时更新剩余持仓的退出条件，版本和引用保留。

现金沿#17：仅按开盘下单后现金基数计实际NAV期收益，公布后下一交易开盘入账；不按总净值计息、不再乘休息日。现金率字段date/cash_return/cash_return_available_by_date/known_at。公司行动支持唯一event_id的现金分红（symbol/type/known_at/record_date/ex_date/payment_date/cash_per_share）及明确拆并股（effective_date/ratio）。分红除息转应收、发放日收盘转现金；不从价格跳变猜行动。rehearsal可保留实际归档接收时钟、按已确认历史经济日入账；paper仍要求开盘时已知该行动。

规则交易员只用同批模式候选，按pattern_id、symbol固定排序，使用模式给定target_weight或position_weight；缺省core30%、medium10%、short5%、trial1%，再过同一风控。它不按p或skill排名。候选明确给出的action按原值执行；core配置招式可以更新已有持仓，按固定排序每个标的只取首个候选，reduce不会改写成buy。普通持仓无新触发时沿用持仓及退出规则。ETF对照首次用benchmark_actions排单，此后持有；是否再投入分红由集成入口明确安排，不能每天重新买入冒充买入持有。



验证（2026-11-06）：trader.test_ledger23 共16项通过。只使用临时库测试会计、因果时点、原锁互斥、跨午夜信号日/09:00截止、退出优先、仓位、现金公布与分红拆股。真实归档报价机制彩排在 rehearsal-ledger23/：11/5原始开盘11.71元，试错仓买42600股、费用498.85元；11/6缺开盘报价为0成交，11/9返回pending_future_open。它是撮合机制彩排，不是模型历史预测或策略收益证据。原主账户state/journal的修改时间仍为2026-10-25 21:38:49。



ETF tick修复：新增2项定向测试通过，覆盖距上下限3个tick仍成交、恰好触限仍拦截、缺tick保留股票默认；此前16项证据复用，本次未全套重跑。

新增消费者定向证据：eligible=False跳过、实际归档时钟的历史分红、None数值条件、抽象目标与持续指数底仓约束分别验证通过；原16项与ETF两项证据按相关变化复用。

