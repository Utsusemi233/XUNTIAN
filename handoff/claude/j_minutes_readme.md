# J 分钟行情本地交接

数据整理于2026-11-05。标的来自现有 `j_mentioned_codes.csv` 的232只股票和 `j_self_trades.csv` 的46只股票；合并233只，新增的一只是亨通光电SH600487。只交数据，J skill由Claude处理。

本批5分钟表有209,808根、233只股票；1分钟总表有156,629根、233只股票，其中既有本地来源113,158根，公开Parquet来源43,471根。实际日期与查询失败见 `j_minutes_summary.json` 和 `j_minutes_1m_hf_summary.json`。这里的5分钟数据不能替代同一日期的1分钟数据。

| 文件 | 内容 |
|---|---|
| j_minutes_5m.csv.gz | BaoStock实际历史返回，frequency=5、adjustflag=3，不复权；volume为股，amount_yuan为元。 |
| j_minutes_1m.csv.gz | 全部已取得的1分钟线，逐行保留来源、复权口径与量额单位。 |
| j_minutes_1m_existing.csv.gz | 从已有新浪原生分钟明细和东方财富导出筛选233只标的；保留实际分钟与原始量额。 |
| j_minutes_1m_hf.csv.gz | 从公开分证券Parquet按请求日期读取的1分钟数据；不复权，成交量股、成交额元，原时钟UTC+8。 |
| j_minutes_1m_hf_coverage.csv / j_minutes_1m_hf_summary.json | 公开源的实际日期覆盖、文件读取范围与错误；完整JSON名为j_minutes_1m_hf_summary.json。 |
| j_minutes_5m_existing.csv.gz | 已有东方财富5分钟表，独立保存，不与BaoStock拼接；volume为手（每手100股），amount_yuan为元。 |
| j_minutes_mentions.csv | 1591次原话字面匹配、645个代码日；保留消息ID、UTC和北京时间、原文及来源。字面命中用于定位，不自动认定为本人买卖。 |
| j_minutes_trade_windows.csv | 51条既有自述交易，各列当日及随后3个交易日，共204行，并列两种粒度的实际栏数。该CSV的date、quote直接沿用Claude原表，未重新认定成交日期或成交价。 |
| j_minutes_coverage.csv | 233只股票×63个交易日的覆盖；requested_date标识本次具体需要的代码日。整天缺失与不在请求日期内分开标注。 |
| j_minutes_1m_gaps.csv | 有1分钟观测的代码日，列出相对常规240分钟网格的缺栏与额外时间点；整天未取得数据见coverage。 |
| j_minutes_summary.json | 行数、来源路径、日期、查询错误、重复键、OHLCV检查与覆盖汇总。 |

时间统一带`+08:00`。正常5分钟网格为09:35—11:30、13:05—15:00，每日48栏。1分钟正常网格为09:31—11:30、13:01—15:00；部分来源另有09:30开盘点，保留为额外原始观测。

请求日期来自本人原话所在交易日及随后3个交易日；非交易日发言从下个交易日起取4日，最晚到现有完整交易日2026-11-04。另纳入51条自述的204个窗口行。共1808个去重请求代码日，1790个有完整48根5分钟线，18个没有5分钟线。每只股票以所需日期的最早至最晚一次查询，因此表中还包含中间交易日；最初已取到的25只完整区间原返回也保留。

本地既有1分钟覆盖9月23、24日和部分股票10月30日；公开源补到部分标的7月31日—8月7日，8月7日全源截点10:21，因此当天不完整。其余日期仍缺历史1分钟。新浪现存原生明细中常缺14:58、14:59等分钟，逐项留在缺口表；没有插值、补零或从日线拆造分钟。未返回的交易日尚未逐一核定是否停牌，不能把无数据直接当成停牌。

当前缺少5分钟的18个请求代码日如下。它们没有用其他粒度补齐，也未自行认定停牌。

| 证券 | 缺失日期 |
|---|---|
| SH600825 新华传媒 | 2026-09-09, 2026-09-10, 2026-09-11, 2026-09-14, 2026-09-15, 2026-09-16, 2026-09-17 |
| SH603221 爱丽家居 | 2026-08-05, 2026-08-11, 2026-08-12, 2026-08-13, 2026-08-17 |
| SH605577 龙版传媒 | 2026-09-09, 2026-09-10, 2026-09-11 |
| SZ300862 蓝盾光电 | 2026-08-19, 2026-08-20, 2026-08-21 |

新浪1分钟volume按已有原生导出的股数口径保留；东方财富1分钟仍用volume_unit=source_raw_unverified，未强行换算。这两项1分钟来源复权状态未另核，adjustment明确标为native_source_adjustment_unverified；公开Parquet源则明确为不复权。需要跨来源比较价格时先确认口径。已有对照说明见 `E:/XUNTIAN/workspace/private/research/jj-skill-building/20261031_全群盘面与模式转变/market/market_alignment.md`。

公开来源为[neigezhu/china-a-share-1min-ohlcv](https://huggingface.co/datasets/neigezhu/china-a-share-1min-ohlcv)，本批只下载所需Parquet行组并按请求日期筛选，没有下载全部历史。原始抽取与请求信息保留在 `E:/XUNTIAN/workspace/private/research/j-skill-export-20261105/raw-hf-1m/`。源文件返回404的标的保留缺口，不改用其他证券顶替。

每行source_file指向本机可读输入或本批原返回；upstream_raw_file保留旧上游路径，部分路径属于旧电脑，不表示该旧路径今天仍存在。新浪可读输入为 `E:/XUNTIAN/workspace/private/notebook_working/D_证券比赛/J神认知链研究库/05_新版JSkill研究/2026-09-28_交接接续与全市场准备/全市场分钟最终明细/逐股原生分钟_双日.csv`。本批BaoStock原返回在 `E:/XUNTIAN/workspace/private/research/j-skill-export-20261105/raw-baostock-5m/`；调用使用现存SDK的query_history_k_data_plus。

这些是11月5日可得的历史原料。分钟路径和聊天自述分别保留，不据此声称真实成交、事前可得或技能检验已完成。没有调用模型、改变每日任务或外发文件。
