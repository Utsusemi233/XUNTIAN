S1 外围不暴跌＋首栏走强（35→30%）
前提：09:25补录美股05-27不暴跌；09:35首栏SH603率先走强。
此刻起认法：SH603 price>previous_close 且 amount_progress_ratio>=1.5（09:30—10:30时段），并price>high20；美股05-27补录收盘跌幅未超-3%。
失效：SH603 price<previous_close 且 duration_minutes:5，或price<ma20，或美股补录为暴跌。

S2 外强内不接力（45%）
前提：外围强但A股不接力，沃格竞价翻绿或高开回补，量能进度≤0.7。
此刻起认法：沃格 price<previous_close（翻绿）；或 auction_gap_pct>=0.01 后回补至 price<=previous_close；且 amount_progress_ratio<=0.7（09:30起持续，当前时点确认）。
失效：沃格 price>previous_close 且 amount_progress_ratio>=1.5，或所属板块涨停家数较此刻扩大。

S3 代理跌破4850（20→25%）
前提：510300代理跌逾1.2%（4850失守），跌停>35扩大。
此刻起认法：SH000300当前涨跌<=-0.012 且 price<4850，同一时点全市场跌停家数>35。
失效：SH000300涨跌>=-0.005 且 price>4850，跌停家数回落至≤20。

备注：10:00仅见SH000300开盘缺口-1.26%、SZ399006-1.68%（均为auction_gap_pct口径），指数现价/涨跌、4850得失、跌停家数、美股补录、SH603与沃格报价皆缺，逐条留人工，不从个股推全市；三主题涨停家数0。候选、仓位、限价、时段、持仓动作沿原剧本，不新增动作。