# 银华日利 511880 现金收益数据

数据：[cash-511880.csv](cash-511880.csv)。基金为银华交易型货币市场基金 A 类（交易代码 511880），不是 C 类的每万份收益，也不是交易所市价。

来源：东方财富天天基金 [511880 基金净值历史](https://fund.eastmoney.com/511880.html)及 [净值历史接口](https://fund.eastmoney.com/pingzhongdata/511880.js)；本地 AKShare `fund_em.py` 的 `fund_open_fund_info_em` 使用该接口。单位净值和累计净值均来自接口，年度每份分红来自[历史分红表](https://fund.stockstar.com/funds/f10/fundfh_511880.html)，与[基金分红记录](https://fundf10.eastmoney.com/fhsp_511880.html)核对。取数时间：2026-11-06T13:27:40.504234+08:00。原始响应 SHA-256：`96476fe067fb10f30cfe24c5ac53eb6ed94d4c95c4fc4b267ea20a921ba41690`；CSV SHA-256：`4d5d4bc374ad0ae058d856351921bc96ba6447d263406f2fd3dca78c559d6cdd`。

CSV 覆盖 2020-12-29 至 2026-10-30，共 1413 个交易日，含 2020 年底前值。2021-01-01 至 2026-10-30 与项目本地交易日历一致，无缺口。源数据另有非交易日 2022-12-31, 2023-12-31, 2024-06-30，净值与前一个交易日相同，未重复列入。

- `date`、`previous_nav_date`：本次及前次交易日基金净值日。
- `unit_nav_cny_per_share`、`previous_unit_nav_cny_per_share`、`cumulative_nav_cny_per_share`：每份单位净值、前值和累计净值，元/份。
- `cash_dividend_cny_per_share`：净值分红日的每份现金分红，元/份；净值口径的分红日与场内除息日可能不同。
- `cash_return`：小数收益率，计算为 `(当日单位净值 + 当日净值分红 − 前一单位净值) / 前一单位净值`。每一行的分子与同期累计净值增量均核对一致。用于 NAV 回报的事后记账，已包含分红影响，不能再把分红重复加到该收益率。
- `cash_return_available_by_date`：按基金[2025 年第 1 号招募说明书](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2025-04-30/511880_20250430_1CDZ.pdf)“不晚于每个开放日的次日”披露，标记最迟披露的自然日；不代表已掌握实际披露的具体时刻。历史接口是目前回取结果，未验证逐日历史版本或修订时间。
- `known_return_nav_date_at_open` 和 `cash_rate_known_at_open`：仅取最迟披露自然日早于当前交易日的最近一条收益及其净值日，作为保守的开盘可知历史收益。它是过去的单期 NAV 收益，并非当日预知收益或年化利率；可能含过去节假日的多日收益。

[基金招募说明书](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2025-04-30/511880_20250430_1CDZ.pdf)规定 A、B 类节假日收益计入节前最后交易日净值；基金净值在周五或节前交易日已反映随后的周末或节假日收益，不对非交易日再逐日加息；若按不同的持有区间记账，须处理这一时间归属。这里的 `cash_return` 是按基金净值构造的现金替代基准，不包含场内买卖溢折价、手续费和实际申赎约束，也不声称可按净值即时交易。现金仓位的日内变化需由回测自行定义适用时点。

年度抽核：按 CSV 中当年 `cash_return` 逐日连乘，2021—2024 年依次为 2.1116%、1.6965%、1.7838%、1.5198%；[官方招募说明书](https://www.sse.com.cn/disclosure/fund/announcement/c/new/2025-04-30/511880_20250430_1CDZ.pdf)披露的 A 类年度净值增长率依次为 2.1341%、1.6966%、1.7840%、1.5198%。2021 年差约 −0.0225 个百分点，原因尚未查明；2022—2024 年接近。
