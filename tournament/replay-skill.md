# 历史回放技能分表 · 2026-10-31

累计 1,513 个出题日、522,222 道题、1,858,776 个概率；468,073 道已结算，51,925 道作废。其中 1,313 道出题时没有同题型已成熟历史，只用于积累标签。

按单模板统计，最近 40 个交易日有6 个预测者与题型组合达到稳定胜过基准的统计标准。其中技能分最高的是 ml-lgbm 的 remain_top10，400 道配对题，技能分 0.0797（按结算日重抽的 95% 区间 0.0362 至 0.1224）。

## 最近 40 个交易日

模式：replay；截至 2026-10-31（UTC+8）。结算窗口：2026-08-28 至 2026-10-30。窗口已结算题 10,548 道；可比预测 38,243 条。

| 类别 | 题型 | 预测者 | 40日配对N | 结算日数 | Brier | 同题基线Brier | 技能分 | 技能95%区间 | ECE | 稳定胜过 | 全累计配对N |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| event | open_above_prev_close_2pct | baseline | 875 | 39 | 0.0690 | 0.0690 | 0.0000 | [0.0000, 0.0000] | 0.0146 | 否 | 41203 |
| event | open_above_prev_close_2pct | ml-lgbm | 875 | 39 | 0.0698 | 0.0690 | -0.0117 | [-0.1718, 0.0875] | 0.0238 | 否 | 38801 |
| event | open_above_prev_close_2pct | rule-event | 875 | 39 | 0.0685 | 0.0690 | 0.0078 | [-0.0459, 0.0435] | 0.0108 | 否 | 41203 |
| event | open_above_prev_close_2pct | rule-promote | 875 | 39 | 0.0690 | 0.0690 | 0.0000 | [0.0000, 0.0000] | 0.0146 | 否 | 41203 |
| event | outperform_size50_5d | baseline | 2139 | 39 | 0.2484 | 0.2484 | 0.0000 | [0.0000, 0.0000] | 0.0160 | 否 | 90896 |
| event | outperform_size50_5d | ml-lgbm | 2139 | 39 | 0.2494 | 0.2484 | -0.0040 | [-0.0104, 0.0022] | 0.0275 | 否 | 85094 |
| event | outperform_size50_5d | rule-event | 2139 | 39 | 0.2479 | 0.2484 | 0.0018 | [-0.0021, 0.0057] | 0.0169 | 否 | 90896 |
| event | outperform_size50_5d | rule-promote | 2139 | 39 | 0.2484 | 0.2484 | 0.0000 | [0.0000, 0.0000] | 0.0160 | 否 | 90896 |
| sector | beats_all_a | baseline | 120 | 40 | 0.2488 | 0.2488 | 0.0000 | [0.0000, 0.0000] | 0.0213 | 否 | 4533 |
| sector | beats_all_a | ml-lgbm | 120 | 40 | 0.2493 | 0.2488 | -0.0023 | [-0.0685, 0.0633] | 0.1104 | 否 | 4227 |
| sector | beats_all_a | rule-event | 120 | 40 | 0.2488 | 0.2488 | 0.0000 | [0.0000, 0.0000] | 0.0213 | 否 | 4533 |
| sector | beats_all_a | rule-lead-cooling | 5 | 5 | 0.1923 | 0.2383 | 0.1928 | [-0.1339, 0.3736] | 0.1797 | 否 | 210 |
| sector | beats_all_a | rule-promote | 120 | 40 | 0.2488 | 0.2488 | 0.0000 | [0.0000, 0.0000] | 0.0213 | 否 | 4533 |
| sector | beats_all_a | rule-seres-auto | 1 | 1 | 0.3843 | 0.2703 | -0.4217 | — | 0.6199 | 否 | 37 |
| sector | remain_top10 | baseline | 400 | 40 | 0.1391 | 0.1391 | 0.0000 | [0.0000, 0.0000] | 0.0370 | 否 | 15108 |
| sector | remain_top10 | ml-lgbm | 400 | 40 | 0.1281 | 0.1391 | 0.0797 | [0.0362, 0.1224] | 0.0372 | 是 | 14088 |
| sector | remain_top10 | rule-event | 400 | 40 | 0.1391 | 0.1391 | 0.0000 | [0.0000, 0.0000] | 0.0370 | 否 | 15108 |
| sector | remain_top10 | rule-lead-cooling | 0 | 0 | — | — | — | — | — | 否 | 15 |
| sector | remain_top10 | rule-promote | 400 | 40 | 0.1391 | 0.1391 | 0.0000 | [0.0000, 0.0000] | 0.0370 | 否 | 15108 |
| sector | remain_top10 | rule-seres-auto | 0 | 0 | — | — | — | — | — | 否 | 25 |
| state | breadth_over_half | baseline | 40 | 40 | 0.2431 | 0.2431 | 0.0000 | [0.0000, 0.0000] | 0.0544 | 否 | 1511 |
| state | breadth_over_half | ml-lgbm | 40 | 40 | 0.2306 | 0.2431 | 0.0513 | [-0.1112, 0.1955] | 0.1280 | 否 | 1409 |
| state | breadth_over_half | rule-event | 40 | 40 | 0.2431 | 0.2431 | 0.0000 | [0.0000, 0.0000] | 0.0544 | 否 | 1511 |
| state | breadth_over_half | rule-lead-cooling | 13 | 13 | 0.2379 | 0.2419 | 0.0163 | [-0.2133, 0.2272] | 0.0303 | 否 | 433 |
| state | breadth_over_half | rule-promote | 40 | 40 | 0.2431 | 0.2431 | 0.0000 | [0.0000, 0.0000] | 0.0544 | 否 | 1511 |
| state | breadth_over_half | rule-state | 40 | 40 | 0.2412 | 0.2431 | 0.0077 | [-0.0744, 0.0981] | 0.1107 | 否 | 1511 |
| state | chinext_beats_hs300_5d | baseline | 40 | 40 | 0.2486 | 0.2486 | 0.0000 | [0.0000, 0.0000] | 0.2472 | 否 | 1503 |
| state | chinext_beats_hs300_5d | ml-kronos | 23 | 23 | 0.1978 | 0.2481 | 0.2029 | [-0.1159, 0.4964] | 0.1888 | 否 | 1362 |
| state | chinext_beats_hs300_5d | ml-lgbm | 40 | 40 | 0.2773 | 0.2486 | -0.1156 | [-0.2901, 0.0489] | 0.2960 | 否 | 1405 |
| state | chinext_beats_hs300_5d | rule-event | 40 | 40 | 0.2486 | 0.2486 | 0.0000 | [0.0000, 0.0000] | 0.2472 | 否 | 1503 |
| state | chinext_beats_hs300_5d | rule-promote | 40 | 40 | 0.2486 | 0.2486 | 0.0000 | [0.0000, 0.0000] | 0.2472 | 否 | 1503 |
| state | chinext_beats_hs300_5d | rule-state | 40 | 40 | 0.2456 | 0.2486 | 0.0120 | [-0.0378, 0.0682] | 0.2341 | 否 | 1503 |
| state | chinext_beats_hs300_5d | rule-supply | 38 | 38 | 0.2406 | 0.2486 | 0.0320 | [0.0036, 0.0587] | 0.2400 | 否 | 1250 |
| state | csi1000_return_lt_minus3_5d | baseline | 40 | 40 | 0.2877 | 0.2877 | 0.0000 | [0.0000, 0.0000] | 0.2313 | 否 | 1503 |
| state | csi1000_return_lt_minus3_5d | ml-lgbm | 40 | 40 | 0.3219 | 0.2877 | -0.1190 | [-0.1991, -0.0174] | 0.3087 | 否 | 1405 |
| state | csi1000_return_lt_minus3_5d | rule-state | 40 | 40 | 0.2929 | 0.2877 | -0.0180 | [-0.0512, 0.0157] | 0.2488 | 否 | 1503 |
| state | height_not_lower | baseline | 40 | 40 | 0.2232 | 0.2232 | 0.0000 | [0.0000, 0.0000] | 0.0605 | 否 | 1511 |
| state | height_not_lower | ml-lgbm | 40 | 40 | 0.2335 | 0.2232 | -0.0461 | [-0.1614, 0.0526] | 0.1306 | 否 | 1409 |
| state | height_not_lower | rule-event | 40 | 40 | 0.2232 | 0.2232 | 0.0000 | [0.0000, 0.0000] | 0.0605 | 否 | 1511 |
| state | height_not_lower | rule-promote | 40 | 40 | 0.2232 | 0.2232 | 0.0000 | [0.0000, 0.0000] | 0.0605 | 否 | 1511 |
| state | height_not_lower | rule-state | 40 | 40 | 0.2165 | 0.2232 | 0.0302 | [-0.0508, 0.0992] | 0.0919 | 否 | 1511 |
| state | hs300_amplitude_above_median20_1d | baseline | 40 | 40 | 0.2507 | 0.2507 | 0.0000 | [0.0000, 0.0000] | 0.0360 | 否 | 1511 |
| state | hs300_amplitude_above_median20_1d | ml-lgbm | 40 | 40 | 0.2130 | 0.2507 | 0.1507 | [-0.0297, 0.3217] | 0.1438 | 否 | 1409 |
| state | hs300_amplitude_above_median20_1d | rule-state | 40 | 40 | 0.2397 | 0.2507 | 0.0441 | [-0.0545, 0.1319] | 0.1378 | 否 | 1511 |
| state | hs300_entry_adverse_gt3_5d | baseline | 40 | 40 | 0.2729 | 0.2729 | 0.0000 | [0.0000, 0.0000] | 0.1967 | 否 | 1503 |
| state | hs300_entry_adverse_gt3_5d | ml-lgbm | 40 | 40 | 0.2924 | 0.2729 | -0.0714 | [-0.2030, 0.0921] | 0.2851 | 否 | 1405 |
| state | hs300_entry_adverse_gt3_5d | rule-state | 40 | 40 | 0.2799 | 0.2729 | -0.0256 | [-0.0853, 0.0277] | 0.2009 | 否 | 1503 |
| state | hs300_positive_5d | baseline | 40 | 40 | 0.2283 | 0.2283 | 0.0000 | [0.0000, 0.0000] | 0.2897 | 否 | 1503 |
| state | hs300_positive_5d | ml-kronos | 40 | 40 | 0.2048 | 0.2283 | 0.1030 | [-0.3168, 0.4786] | 0.2300 | 否 | 1437 |
| state | hs300_positive_5d | ml-lgbm | 40 | 40 | 0.2319 | 0.2283 | -0.0160 | [-0.2011, 0.1483] | 0.2724 | 否 | 1405 |
| state | hs300_positive_5d | rule-bank-growth | 22 | 22 | 0.1940 | 0.2315 | 0.1620 | [0.0046, 0.2920] | 0.1375 | 否 | 481 |
| state | hs300_positive_5d | rule-event | 40 | 40 | 0.2283 | 0.2283 | 0.0000 | [0.0000, 0.0000] | 0.2897 | 否 | 1503 |
| state | hs300_positive_5d | rule-promote | 40 | 40 | 0.2283 | 0.2283 | 0.0000 | [0.0000, 0.0000] | 0.2897 | 否 | 1503 |
| state | hs300_positive_5d | rule-state | 40 | 40 | 0.2356 | 0.2283 | -0.0323 | [-0.1266, 0.0609] | 0.3004 | 否 | 1503 |
| state | hs300_positive_5d | rule-supply | 38 | 38 | 0.2227 | 0.2289 | 0.0270 | [0.0036, 0.0504] | 0.2659 | 否 | 1250 |
| state | limit_down_over_30 | baseline | 40 | 40 | 0.1167 | 0.1167 | 0.0000 | [0.0000, 0.0000] | 0.0844 | 否 | 1511 |
| state | limit_down_over_30 | ml-lgbm | 40 | 40 | 0.1387 | 0.1167 | -0.1885 | [-0.5443, 0.0059] | 0.1675 | 否 | 1409 |
| state | limit_down_over_30 | rule-event | 40 | 40 | 0.1167 | 0.1167 | 0.0000 | [0.0000, 0.0000] | 0.0844 | 否 | 1511 |
| state | limit_down_over_30 | rule-promote | 40 | 40 | 0.1167 | 0.1167 | 0.0000 | [0.0000, 0.0000] | 0.0844 | 否 | 1511 |
| state | limit_down_over_30 | rule-state | 40 | 40 | 0.1286 | 0.1167 | -0.1020 | [-0.3726, 0.0712] | 0.1103 | 否 | 1511 |
| state | limit_up_increase | baseline | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0225 | 否 | 1511 |
| state | limit_up_increase | ml-lgbm | 40 | 40 | 0.2033 | 0.2482 | 0.1807 | [-0.0921, 0.4325] | 0.0951 | 否 | 1409 |
| state | limit_up_increase | rule-event | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0225 | 否 | 1511 |
| state | limit_up_increase | rule-promote | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0225 | 否 | 1511 |
| state | limit_up_increase | rule-state | 40 | 40 | 0.2222 | 0.2482 | 0.1046 | [-0.1382, 0.3391] | 0.0925 | 否 | 1511 |
| state | previous_limit_pool_positive | baseline | 40 | 40 | 0.2517 | 0.2517 | 0.0000 | [0.0000, 0.0000] | 0.0466 | 否 | 1511 |
| state | previous_limit_pool_positive | ml-lgbm | 40 | 40 | 0.2768 | 0.2517 | -0.0996 | [-0.2279, 0.0295] | 0.2351 | 否 | 1409 |
| state | previous_limit_pool_positive | rule-event | 40 | 40 | 0.2517 | 0.2517 | 0.0000 | [0.0000, 0.0000] | 0.0466 | 否 | 1511 |
| state | previous_limit_pool_positive | rule-promote | 40 | 40 | 0.2517 | 0.2517 | 0.0000 | [0.0000, 0.0000] | 0.0466 | 否 | 1511 |
| state | previous_limit_pool_positive | rule-state | 40 | 40 | 0.2553 | 0.2517 | -0.0142 | [-0.0932, 0.0546] | 0.0767 | 否 | 1511 |
| state | star50_positive_5d | baseline | 40 | 40 | 0.2283 | 0.2283 | 0.0000 | [0.0000, 0.0000] | 0.2019 | 否 | 1503 |
| state | star50_positive_5d | ml-kronos | 22 | 22 | 0.2416 | 0.2169 | -0.1138 | [-0.5667, 0.3060] | 0.3435 | 否 | 1446 |
| state | turnover_increase | baseline | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0233 | 否 | 1511 |
| state | turnover_increase | ml-lgbm | 40 | 40 | 0.2310 | 0.2482 | 0.0696 | [-0.1185, 0.2546] | 0.1663 | 否 | 1409 |
| state | turnover_increase | rule-event | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0233 | 否 | 1511 |
| state | turnover_increase | rule-promote | 40 | 40 | 0.2482 | 0.2482 | 0.0000 | [0.0000, 0.0000] | 0.0233 | 否 | 1511 |
| state | turnover_increase | rule-state | 40 | 40 | 0.2922 | 0.2482 | -0.1769 | [-0.3343, -0.0277] | 0.1544 | 否 | 1511 |
| stock | net_return_positive_1d | baseline | 2108 | 40 | 0.2456 | 0.2456 | 0.0000 | [0.0000, 0.0000] | 0.0379 | 否 | 95687 |
| stock | net_return_positive_1d | rule-event | 2108 | 40 | 0.2448 | 0.2456 | 0.0034 | [0.0008, 0.0062] | 0.0306 | 是 | 95687 |
| stock | net_return_positive_1d | rule-promote | 2108 | 40 | 0.2444 | 0.2456 | 0.0049 | [-0.0013, 0.0111] | 0.0302 | 否 | 95687 |
| stock | net_return_positive_2d | baseline | 2123 | 40 | 0.2396 | 0.2396 | 0.0000 | [0.0000, 0.0000] | 0.0487 | 否 | 95378 |
| stock | net_return_positive_2d | rule-event | 2123 | 40 | 0.2390 | 0.2396 | 0.0029 | [-0.0006, 0.0063] | 0.0453 | 否 | 95378 |
| stock | net_return_positive_2d | rule-promote | 2123 | 40 | 0.2373 | 0.2396 | 0.0097 | [0.0020, 0.0172] | 0.0356 | 是 | 95378 |
| stock | promote | baseline | 2303 | 40 | 0.1636 | 0.1636 | 0.0000 | [0.0000, 0.0000] | 0.0337 | 否 | 106064 |
| stock | promote | ml-lgbm | 2303 | 40 | 0.1510 | 0.1636 | 0.0769 | [0.0474, 0.1049] | 0.0143 | 是 | 100874 |
| stock | promote | rule-event | 2303 | 40 | 0.1569 | 0.1636 | 0.0406 | [0.0256, 0.0557] | 0.0380 | 是 | 106064 |
| stock | promote | rule-promote | 2303 | 40 | 0.1521 | 0.1636 | 0.0698 | [0.0485, 0.0903] | 0.0141 | 是 | 106064 |

技能分为 1−预测者Brier/同题baseline Brier；区间按结算交易日整批配对重抽。仅最近40交易日配对样本≥200、技能分>0且95%下界>0才标稳定胜过。不足两个结算日或基线Brier为零时不报有效区间。ECE按10档加权绝对校准差计算，<0.05为校准。

全历史累计：已结算题 468,073 道；可比预测 1,671,945 条。累计数不参与40日稳定性门槛。

## 本周统计

2026-10-26 至 2026-10-31：新题 1,501 道，结算 1,397 道。

| 类别 | 题型 | 预测者 | 本周配对N | Brier | 同题基线Brier | 技能分 | ECE |
| --- | --- | --- | --- | --- | --- | --- | --- |
| event | open_above_prev_close_2pct | baseline | 162 | 0.0942 | 0.0942 | 0.0000 | 0.0160 |
| event | open_above_prev_close_2pct | ml-lgbm | 162 | 0.0960 | 0.0942 | -0.0193 | 0.0568 |
| event | open_above_prev_close_2pct | rule-event | 162 | 0.0951 | 0.0942 | -0.0092 | 0.0127 |
| event | open_above_prev_close_2pct | rule-promote | 162 | 0.0942 | 0.0942 | 0.0000 | 0.0160 |
| event | outperform_size50_5d | baseline | 278 | 0.2463 | 0.2463 | 0.0000 | 0.0021 |
| event | outperform_size50_5d | ml-lgbm | 278 | 0.2503 | 0.2463 | -0.0165 | 0.0907 |
| event | outperform_size50_5d | rule-event | 278 | 0.2448 | 0.2463 | 0.0060 | 0.0056 |
| event | outperform_size50_5d | rule-promote | 278 | 0.2463 | 0.2463 | 0.0000 | 0.0021 |
| sector | beats_all_a | baseline | 15 | 0.2491 | 0.2491 | 0.0000 | 0.0126 |
| sector | beats_all_a | ml-lgbm | 15 | 0.2489 | 0.2491 | 0.0008 | 0.2972 |
| sector | beats_all_a | rule-event | 15 | 0.2491 | 0.2491 | 0.0000 | 0.0126 |
| sector | beats_all_a | rule-promote | 15 | 0.2491 | 0.2491 | 0.0000 | 0.0126 |
| sector | remain_top10 | baseline | 50 | 0.1600 | 0.1600 | 0.0000 | 0.0013 |
| sector | remain_top10 | ml-lgbm | 50 | 0.1606 | 0.1600 | -0.0036 | 0.1118 |
| sector | remain_top10 | rule-event | 50 | 0.1600 | 0.1600 | 0.0000 | 0.0013 |
| sector | remain_top10 | rule-promote | 50 | 0.1600 | 0.1600 | 0.0000 | 0.0013 |
| state | breadth_over_half | baseline | 5 | 0.2244 | 0.2244 | 0.0000 | 0.2535 |
| state | breadth_over_half | ml-lgbm | 5 | 0.2500 | 0.2244 | -0.1140 | 0.3596 |
| state | breadth_over_half | rule-event | 5 | 0.2244 | 0.2244 | 0.0000 | 0.2535 |
| state | breadth_over_half | rule-lead-cooling | 2 | 0.2716 | 0.2523 | -0.0765 | 0.1466 |
| state | breadth_over_half | rule-promote | 5 | 0.2244 | 0.2244 | 0.0000 | 0.2535 |
| state | breadth_over_half | rule-state | 5 | 0.2356 | 0.2244 | -0.0500 | 0.2453 |
| state | chinext_beats_hs300_5d | baseline | 5 | 0.2444 | 0.2444 | 0.0000 | 0.4943 |
| state | chinext_beats_hs300_5d | ml-kronos | 3 | 0.1327 | 0.2443 | 0.4566 | 0.3559 |
| state | chinext_beats_hs300_5d | ml-lgbm | 5 | 0.2432 | 0.2444 | 0.0050 | 0.4874 |
| state | chinext_beats_hs300_5d | rule-event | 5 | 0.2444 | 0.2444 | 0.0000 | 0.4943 |
| state | chinext_beats_hs300_5d | rule-promote | 5 | 0.2444 | 0.2444 | 0.0000 | 0.4943 |
| state | chinext_beats_hs300_5d | rule-state | 5 | 0.2439 | 0.2444 | 0.0017 | 0.4927 |
| state | chinext_beats_hs300_5d | rule-supply | 5 | 0.2327 | 0.2444 | 0.0476 | 0.4824 |
| state | csi1000_return_lt_minus3_5d | baseline | 5 | 0.4444 | 0.4444 | 0.0000 | 0.4522 |
| state | csi1000_return_lt_minus3_5d | ml-lgbm | 5 | 0.4762 | 0.4444 | -0.0717 | 0.5651 |
| state | csi1000_return_lt_minus3_5d | rule-state | 5 | 0.4639 | 0.4444 | -0.0438 | 0.4454 |
| state | height_not_lower | baseline | 5 | 0.2584 | 0.2584 | 0.0000 | 0.1349 |
| state | height_not_lower | ml-lgbm | 5 | 0.2685 | 0.2584 | -0.0393 | 0.2200 |
| state | height_not_lower | rule-event | 5 | 0.2584 | 0.2584 | 0.0000 | 0.1349 |
| state | height_not_lower | rule-promote | 5 | 0.2584 | 0.2584 | 0.0000 | 0.1349 |
| state | height_not_lower | rule-state | 5 | 0.2776 | 0.2584 | -0.0744 | 0.4882 |
| state | hs300_amplitude_above_median20_1d | baseline | 5 | 0.2484 | 0.2484 | 0.0000 | 0.0908 |
| state | hs300_amplitude_above_median20_1d | ml-lgbm | 5 | 0.2492 | 0.2484 | -0.0032 | 0.3356 |
| state | hs300_amplitude_above_median20_1d | rule-state | 5 | 0.2178 | 0.2484 | 0.1233 | 0.2445 |
| state | hs300_entry_adverse_gt3_5d | baseline | 5 | 0.4156 | 0.4156 | 0.0000 | 0.4185 |
| state | hs300_entry_adverse_gt3_5d | ml-lgbm | 5 | 0.4422 | 0.4156 | -0.0641 | 0.4378 |
| state | hs300_entry_adverse_gt3_5d | rule-state | 5 | 0.4111 | 0.4156 | 0.0109 | 0.4208 |
| state | hs300_positive_5d | baseline | 5 | 0.2283 | 0.2283 | 0.0000 | 0.2610 |
| state | hs300_positive_5d | ml-kronos | 5 | 0.1701 | 0.2283 | 0.2548 | 0.2574 |
| state | hs300_positive_5d | ml-lgbm | 5 | 0.2633 | 0.2283 | -0.1536 | 0.3669 |
| state | hs300_positive_5d | rule-bank-growth | 2 | 0.1307 | 0.2130 | 0.3864 | 0.3615 |
| state | hs300_positive_5d | rule-event | 5 | 0.2283 | 0.2283 | 0.0000 | 0.2610 |
| state | hs300_positive_5d | rule-promote | 5 | 0.2283 | 0.2283 | 0.0000 | 0.2610 |
| state | hs300_positive_5d | rule-state | 5 | 0.2313 | 0.2283 | -0.0135 | 0.2998 |
| state | hs300_positive_5d | rule-supply | 5 | 0.2284 | 0.2283 | -0.0006 | 0.2618 |
| state | limit_down_over_30 | baseline | 5 | 0.2768 | 0.2768 | 0.0000 | 0.1918 |
| state | limit_down_over_30 | ml-lgbm | 5 | 0.2790 | 0.2768 | -0.0079 | 0.2769 |
| state | limit_down_over_30 | rule-event | 5 | 0.2768 | 0.2768 | 0.0000 | 0.1918 |
| state | limit_down_over_30 | rule-promote | 5 | 0.2768 | 0.2768 | 0.0000 | 0.1918 |
| state | limit_down_over_30 | rule-state | 5 | 0.2673 | 0.2768 | 0.0342 | 0.2987 |
| state | limit_up_increase | baseline | 5 | 0.2454 | 0.2454 | 0.0000 | 0.0721 |
| state | limit_up_increase | ml-lgbm | 5 | 0.0501 | 0.2454 | 0.7957 | 0.1818 |
| state | limit_up_increase | rule-event | 5 | 0.2454 | 0.2454 | 0.0000 | 0.0721 |
| state | limit_up_increase | rule-promote | 5 | 0.2454 | 0.2454 | 0.0000 | 0.0721 |
| state | limit_up_increase | rule-state | 5 | 0.0849 | 0.2454 | 0.6541 | 0.2770 |
| state | previous_limit_pool_positive | baseline | 5 | 0.2981 | 0.2981 | 0.0000 | 0.3715 |
| state | previous_limit_pool_positive | ml-lgbm | 5 | 0.3923 | 0.2981 | -0.3158 | 0.4280 |
| state | previous_limit_pool_positive | rule-event | 5 | 0.2981 | 0.2981 | 0.0000 | 0.3715 |
| state | previous_limit_pool_positive | rule-promote | 5 | 0.2981 | 0.2981 | 0.0000 | 0.3715 |
| state | previous_limit_pool_positive | rule-state | 5 | 0.3358 | 0.2981 | -0.1265 | 0.3836 |
| state | star50_positive_5d | baseline | 5 | 0.2020 | 0.2020 | 0.0000 | 0.4494 |
| state | star50_positive_5d | ml-kronos | 5 | 0.0010 | 0.2020 | 0.9950 | 0.0278 |
| state | turnover_increase | baseline | 5 | 0.2456 | 0.2456 | 0.0000 | 0.0734 |
| state | turnover_increase | ml-lgbm | 5 | 0.2719 | 0.2456 | -0.1069 | 0.5034 |
| state | turnover_increase | rule-event | 5 | 0.2456 | 0.2456 | 0.0000 | 0.0734 |
| state | turnover_increase | rule-promote | 5 | 0.2456 | 0.2456 | 0.0000 | 0.0734 |
| state | turnover_increase | rule-state | 5 | 0.3613 | 0.2456 | -0.4712 | 0.5821 |
| stock | net_return_positive_1d | baseline | 271 | 0.2459 | 0.2459 | 0.0000 | 0.0332 |
| stock | net_return_positive_1d | rule-event | 271 | 0.2449 | 0.2459 | 0.0041 | 0.0250 |
| stock | net_return_positive_1d | rule-promote | 271 | 0.2470 | 0.2459 | -0.0042 | 0.0313 |
| stock | net_return_positive_2d | baseline | 264 | 0.2346 | 0.2346 | 0.0000 | 0.0869 |
| stock | net_return_positive_2d | rule-event | 264 | 0.2341 | 0.2346 | 0.0020 | 0.0812 |
| stock | net_return_positive_2d | rule-promote | 264 | 0.2316 | 0.2346 | 0.0126 | 0.0759 |
| stock | promote | baseline | 297 | 0.1519 | 0.1519 | 0.0000 | 0.0556 |
| stock | promote | ml-lgbm | 297 | 0.1407 | 0.1519 | 0.0733 | 0.0306 |
| stock | promote | rule-event | 297 | 0.1424 | 0.1519 | 0.0623 | 0.0184 |
| stock | promote | rule-promote | 297 | 0.1378 | 0.1519 | 0.0926 | 0.0405 |

本周首次发布：无。

题型注册变更：无变化（未提供注册变更记录；偶发无事件不视为删除）。

| 类别 | 题型 | 本周出题 | 本周结算 | 活动日数 |
| --- | --- | --- | --- | --- |
| event | open_above_prev_close_2pct | 169 | 162 | 5 |
| event | outperform_size50_5d | 419 | 278 | 5 |
| sector | beats_all_a | 15 | 15 | 5 |
| sector | remain_top10 | 50 | 50 | 5 |
| state | breadth_over_half | 5 | 5 | 5 |
| state | chinext_beats_hs300_5d | 5 | 5 | 5 |
| state | csi1000_return_lt_minus3_5d | 5 | 5 | 5 |
| state | height_not_lower | 5 | 5 | 5 |
| state | hs300_amplitude_above_median20_1d | 5 | 5 | 5 |
| state | hs300_entry_adverse_gt3_5d | 5 | 5 | 5 |
| state | hs300_positive_5d | 5 | 5 | 5 |
| state | limit_down_over_30 | 5 | 5 | 5 |
| state | limit_up_increase | 5 | 5 | 5 |
| state | previous_limit_pool_positive | 5 | 5 | 5 |
| state | star50_positive_5d | 5 | 5 | 5 |
| state | turnover_increase | 5 | 5 | 5 |
| stock | net_return_positive_1d | 263 | 271 | 5 |
| stock | net_return_positive_2d | 263 | 264 | 5 |
| stock | promote | 262 | 297 | 5 |

单模板窗口统计（不代替P1关口）：6 个预测者×题型达到40日稳定胜过标准。
## P1关口（#12）

截至2026-10-31：尚在收集，未到11/30。程序回放窗口截至2026-10-30；前向窗口截至2026-10-31。

程序按family×template看回放，前向同组技能分≥0才记方向未翻转；没有成熟前向时写待确认。模型与人类仅用前向，同一family内全部模板的配对损失合并后计算Brier、技能分和区间，不平均各模板技能分、不跨预测者凑样本。近40个结算交易日N≥200、技能分>0且95%下限>0才稳定胜出。

| 程序预测者 | family | 模板 | 回放N | 回放技能 | 95%区间 | 前向N | 前向技能 | 判断 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ml-lgbm | event | open_above_prev_close_2pct | 875 | -0.0117 | [-0.1718, 0.0875] | 0 | — | 回放未稳定胜出 |
| rule-event | event | open_above_prev_close_2pct | 875 | 0.0078 | [-0.0459, 0.0435] | 0 | — | 回放未稳定胜出 |
| rule-promote | event | open_above_prev_close_2pct | 875 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放未稳定胜出 |
| ml-lgbm | event | outperform_size50_5d | 2139 | -0.0040 | [-0.0104, 0.0022] | 0 | — | 回放未稳定胜出 |
| rule-event | event | outperform_size50_5d | 2139 | 0.0018 | [-0.0021, 0.0057] | 0 | — | 回放未稳定胜出 |
| rule-promote | event | outperform_size50_5d | 2139 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放未稳定胜出 |
| ml-lgbm | sector | beats_all_a | 120 | -0.0023 | [-0.0685, 0.0633] | 0 | — | 回放样本不足 |
| rule-event | sector | beats_all_a | 120 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-lead-cooling | sector | beats_all_a | 5 | 0.1928 | [-0.1339, 0.3736] | 0 | — | 回放样本不足 |
| rule-promote | sector | beats_all_a | 120 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-seres-auto | sector | beats_all_a | 1 | -0.4217 | — | 0 | — | 回放样本不足 |
| ml-lgbm | sector | remain_top10 | 400 | 0.0797 | [0.0362, 0.1224] | 0 | — | 前向方向待确认 |
| rule-event | sector | remain_top10 | 400 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放未稳定胜出 |
| rule-lead-cooling | sector | remain_top10 | 0 | — | — | 0 | — | 回放样本不足 |
| rule-promote | sector | remain_top10 | 400 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放未稳定胜出 |
| rule-seres-auto | sector | remain_top10 | 0 | — | — | 0 | — | 回放样本不足 |
| ml-lgbm | state | breadth_over_half | 40 | 0.0513 | [-0.1112, 0.1955] | 0 | — | 回放样本不足 |
| rule-event | state | breadth_over_half | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-lead-cooling | state | breadth_over_half | 13 | 0.0163 | [-0.2133, 0.2272] | 0 | — | 回放样本不足 |
| rule-promote | state | breadth_over_half | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | breadth_over_half | 40 | 0.0077 | [-0.0744, 0.0981] | 0 | — | 回放样本不足 |
| ml-kronos | state | chinext_beats_hs300_5d | 23 | 0.2029 | [-0.1159, 0.4964] | 0 | — | 回放样本不足 |
| ml-lgbm | state | chinext_beats_hs300_5d | 40 | -0.1156 | [-0.2901, 0.0489] | 0 | — | 回放样本不足 |
| rule-event | state | chinext_beats_hs300_5d | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | chinext_beats_hs300_5d | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | chinext_beats_hs300_5d | 40 | 0.0120 | [-0.0378, 0.0682] | 0 | — | 回放样本不足 |
| rule-supply | state | chinext_beats_hs300_5d | 38 | 0.0320 | [0.0036, 0.0587] | 0 | — | 回放样本不足 |
| ml-lgbm | state | csi1000_return_lt_minus3_5d | 40 | -0.1190 | [-0.1991, -0.0174] | 0 | — | 回放样本不足 |
| rule-state | state | csi1000_return_lt_minus3_5d | 40 | -0.0180 | [-0.0512, 0.0157] | 0 | — | 回放样本不足 |
| ml-lgbm | state | height_not_lower | 40 | -0.0461 | [-0.1614, 0.0526] | 0 | — | 回放样本不足 |
| rule-event | state | height_not_lower | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | height_not_lower | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | height_not_lower | 40 | 0.0302 | [-0.0508, 0.0992] | 0 | — | 回放样本不足 |
| ml-lgbm | state | hs300_amplitude_above_median20_1d | 40 | 0.1507 | [-0.0297, 0.3217] | 0 | — | 回放样本不足 |
| rule-state | state | hs300_amplitude_above_median20_1d | 40 | 0.0441 | [-0.0545, 0.1319] | 0 | — | 回放样本不足 |
| ml-lgbm | state | hs300_entry_adverse_gt3_5d | 40 | -0.0714 | [-0.2030, 0.0921] | 0 | — | 回放样本不足 |
| rule-state | state | hs300_entry_adverse_gt3_5d | 40 | -0.0256 | [-0.0853, 0.0277] | 0 | — | 回放样本不足 |
| ml-kronos | state | hs300_positive_5d | 40 | 0.1030 | [-0.3168, 0.4786] | 0 | — | 回放样本不足 |
| ml-lgbm | state | hs300_positive_5d | 40 | -0.0160 | [-0.2011, 0.1483] | 0 | — | 回放样本不足 |
| rule-bank-growth | state | hs300_positive_5d | 22 | 0.1620 | [0.0046, 0.2920] | 0 | — | 回放样本不足 |
| rule-event | state | hs300_positive_5d | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | hs300_positive_5d | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | hs300_positive_5d | 40 | -0.0323 | [-0.1266, 0.0609] | 0 | — | 回放样本不足 |
| rule-supply | state | hs300_positive_5d | 38 | 0.0270 | [0.0036, 0.0504] | 0 | — | 回放样本不足 |
| ml-lgbm | state | limit_down_over_30 | 40 | -0.1885 | [-0.5443, 0.0059] | 0 | — | 回放样本不足 |
| rule-event | state | limit_down_over_30 | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | limit_down_over_30 | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | limit_down_over_30 | 40 | -0.1020 | [-0.3726, 0.0712] | 0 | — | 回放样本不足 |
| ml-lgbm | state | limit_up_increase | 40 | 0.1807 | [-0.0921, 0.4325] | 0 | — | 回放样本不足 |
| rule-event | state | limit_up_increase | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | limit_up_increase | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | limit_up_increase | 40 | 0.1046 | [-0.1382, 0.3391] | 0 | — | 回放样本不足 |
| ml-lgbm | state | previous_limit_pool_positive | 40 | -0.0996 | [-0.2279, 0.0295] | 0 | — | 回放样本不足 |
| rule-event | state | previous_limit_pool_positive | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | previous_limit_pool_positive | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | previous_limit_pool_positive | 40 | -0.0142 | [-0.0932, 0.0546] | 0 | — | 回放样本不足 |
| ml-kronos | state | star50_positive_5d | 22 | -0.1138 | [-0.5667, 0.3060] | 0 | — | 回放样本不足 |
| ml-lgbm | state | turnover_increase | 40 | 0.0696 | [-0.1185, 0.2546] | 0 | — | 回放样本不足 |
| rule-event | state | turnover_increase | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-promote | state | turnover_increase | 40 | 0.0000 | [0.0000, 0.0000] | 0 | — | 回放样本不足 |
| rule-state | state | turnover_increase | 40 | -0.1769 | [-0.3343, -0.0277] | 0 | — | 回放样本不足 |
| rule-event | stock | net_return_positive_1d | 2108 | 0.0034 | [0.0008, 0.0062] | 0 | — | 前向方向待确认 |
| rule-promote | stock | net_return_positive_1d | 2108 | 0.0049 | [-0.0013, 0.0111] | 0 | — | 回放未稳定胜出 |
| rule-event | stock | net_return_positive_2d | 2123 | 0.0029 | [-0.0006, 0.0063] | 0 | — | 回放未稳定胜出 |
| rule-promote | stock | net_return_positive_2d | 2123 | 0.0097 | [0.0020, 0.0172] | 0 | — | 前向方向待确认 |
| ml-lgbm | stock | promote | 2303 | 0.0769 | [0.0474, 0.1049] | 0 | — | 前向方向待确认 |
| rule-event | stock | promote | 2303 | 0.0406 | [0.0256, 0.0557] | 0 | — | 前向方向待确认 |
| rule-promote | stock | promote | 2303 | 0.0698 | [0.0485, 0.0903] | 0 | — | 前向方向待确认 |

模型与人类尚无已发布的前向概率。

11/30状态模型不足200题写‘样本不足’，不算失败，12/31再判。其他组的判断独立进行。
旧预测只作原版本证据；改动预测者使用新ID，按下一周新题验收，不将旧题补写为新版本前向。


![近40个交易日各题型的十档概率与实际命中率](replay-skill-calibration.svg)

基础率使用本题型发布前已结算的全部结果。晋级规则按板高、制度、市值档与当天行情状态细分。事件规则按公告类别、市值档、首板条件估计，也使用已有 #7-B 公告版本覆盖期内、此前日期可见的扣非意外方向，以及 #7-D 的回购与控股股东增持公告共现条件。各细分格以 20 个上一层频率的等效样本平滑；资料不足时退回较粗条件。

rule-state 仅回答状态题，使用环境表中预先固定的四列联合分档历史频率。空档退回同题型频率；其独立全历史与40日成绩见 [rule-state 回放表](replay-rule-state.md)。


## 已发布题型

| 类别 | 模板 | 题数 |
|---|---|---:|
| event | open_above_prev_close_2pct | 41,269 |
| event | outperform_size50_5d | 116,869 |
| sector | beats_all_a | 4,539 |
| sector | remain_top10 | 15,130 |
| state | breadth_over_half | 1,513 |
| state | chinext_beats_hs300_5d | 1,513 |
| state | csi1000_return_lt_minus3_5d | 1,513 |
| state | height_not_lower | 1,513 |
| state | hs300_amplitude_above_median20_1d | 1,513 |
| state | hs300_entry_adverse_gt3_5d | 1,513 |
| state | hs300_positive_5d | 1,513 |
| state | limit_down_over_30 | 1,513 |
| state | limit_up_increase | 1,513 |
| state | previous_limit_pool_positive | 1,513 |
| state | star50_positive_5d | 1,513 |
| state | turnover_increase | 1,513 |
| stock | net_return_positive_1d | 109,627 |
| stock | net_return_positive_2d | 109,627 |
| stock | promote | 107,005 |

20% 非一字、市值至少 200 亿的首板，对应次日晋级题；回购对应次日开盘涨逾 2% 和五日同市值对照题。同股同日按一个对应模板计一次。原 3 日、20 日纸面盈亏和公告 21 日去重继续由原纸面账本计算。

- buyback_20d → open_above_prev_close_2pct，10,356 道。
- buyback_20d → outperform_size50_5d，10,356 道。
- large_first_board_3d → net_return_positive_1d，801 道。
- large_first_board_3d → net_return_positive_2d，801 道。
- large_first_board_3d → promote，801 道。


P0 关口同时要求历史技能分表和真实任务自动出题、到期自动结算。11/30 P1 按总监督 #12：rule-*、ml-* 以历史回放成绩判断，前向只核对技能方向；llm-*、human-* 只用真实前向，同一 family 内合并全部题型计样本。状态题模型样本不足写‘样本不足’，不算失败，顺延至12/31。稳定胜过仍要求技能分>0、95%区间下限>0、配对N≥200；现行计分窗口仍为近40个结算交易日，未将全历史累计替代这一窗口。单个状态模板窗口最多40题，故其窗口样本仍不足；全历史成绩单列参考。11/6、11/9 P0 验收继续按原口径。

## #17 · 9:25 决策专题（2026-11-06）

**加入开盘跳空后，LightGBM 在全历史有小幅概率优势，最近40个结算日未保持。** 此专题使用新目标“开盘入场、第二交易日收盘退出，扣0.2%后为正”，与昨晚晋级预测分开。88,137题、234,626个概率存于[独立历史库](E:/XUNTIAN/workspace/tournament/auction17/history.sqlite)，不包含在本页顶部原晚间库的总数中，也未写入正式前向。

| 同题评价区间 | 预测者 | 配对N | 技能分 | 95%区间 |
|---|---|---:|---:|---|
| 2021–2026-10 | baseline | 75,801 | 0 | 基准 |
| 2021–2026-10 | rule-promote | 75,801 | +0.00169 | [−0.00248, +0.00542] |
| 2021–2026-10 | ml-lgbm | 75,801 | +0.01238 | [+0.00380, +0.02271] |
| 2021–2026-10 | 当时40日最佳单个 | 75,801 | +0.00876 | [+0.00038, +0.01857] |
| 最近40个结算日 | baseline | 2,098 | 0 | 基准 |
| 最近40个结算日 | rule-promote | 2,098 | +0.00579 | [−0.00133, +0.01250] |
| 最近40个结算日 | ml-lgbm | 2,098 | −0.00538 | [−0.01905, +0.00769] |
| 最近40个结算日 | 当时40日最佳单个 | 2,098 | +0.00336 | [−0.00294, +0.01064] |

baseline为同10%／20%制度、实际板高、固定g档的已成熟频率；rule-promote在原条件中加g档，ML仅在原Alpha158上加g，24个季度模型使用固定参数。发布代理时刻为入场日09:25:01，截止09:30；没有倒填成昨晚，旧09:15截止不用于此专题。开盘涨停全部void，不用全天走势识别“一字”。日线开盘价代替9:25观察，9:30成交价及滑点尚未验证；这张表不证明钱账盈利。[逐题、年度及分档成绩](E:/XUNTIAN/workspace/tournament/auction17/skill.csv) · [时点和接口](E:/XUNTIAN/workspace/tournament/auction17/接口.md)。纸面收益另见 #17 的固定 B_auction 对照。

固定 B_auction 的6,636笔入场未把这点技能转成现金超额：零息年化−3.30%，计息年化−2.36%、最大回撤24.39%；同口径现金年化+1.63%。同A_risk上限的原B_promote、B_net2计息年化分别−7.67%、−2.00%。[三项诊断和钱账](E:/XUNTIAN/workspace/tournament/p2_replay/diagnostics17/结果.md)保留全部分档及零息对照，没有根据这些结果重选参数。
