# PaperLab代码候选入口

主可编辑源码新增持仓价格时点报告，分别显示信息钟、账户钟及各证券最后已释放价格的来源和年龄，避免将新信息时刻当成同步估值。当前主图paperlab-valuation-clocks-20261024/replay5ea2ef/clif033；11新+35相关一次46项通过，只改Replay.report，人工净值与收益同。关联不是数据新鲜度或执行许可。原复权、内存回退与报告字段修复保留，工程minor1待下一真实小版复盘；R122仍绑定原c120。详[报告时点修复](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_估值时点与J午后/报告时点修复.md)。

按路径和manifest选择版本，版本号不能代替实际writer采用回执。最新实际采用证据为原PRINCIPAL于2026-10-24 01:44采用V4.5/c120并冻结新R122，见[实际采用](E:/XUNTIAN/workspace/private/research/second-commander/20261024_R122_V4_5接收与未来决定/00_实际采用与替代边界.json)及[本根只读对应核对](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_共享会话依赖同步与R122旁读/R122实际采用_根旁读核对.json)。原R081及更旧外层已退役，历史代码与冻结保留；下文旧段落按历史理解。

| 版本与路径入口 | 修复范围 | 当前采用证据 |
| --- | --- | --- |
| 原V4.1，R076采用回执 | 显式腾讯价带/原年鉴入口 | 原15:12实际采用的历史，manifest bd401256…d207 |
| quant独立V4.2，V4_2_精确订单到期独立候选 | 精确目标到期、锁内caller截止、stage不扫其他单 | 原18:56实际采用并冻结R081，manifest c3e0e183…059d |
| 根V4.3，20261023_盘口与价带时钟分离 | 并发发布、SHA路径解析及读取 | 候选，manifest baf9685f…4d4 |
| 根V4.4，20261023_执行候选三修复整合 | 上述三项合并为同一包 | 候选，manifest d7b955ac…1260 |
| 根V4.5，20261024_候选读取修复整合与新源 | 主源码读取器、回放、实体上限和诊断修复整合 | 原PRINCIPAL已实际采用c120并冻结R122；尚未stage/报价/worker |

V4.4完整manifest SHA为d7b955aca8f10b0bb61033bab54f1e43de92dd5aab69d09bdc728dc29c9d1260，独立profile和精确路径见[整合说明](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261023_执行候选三修复整合/整合与接续边界.md)。13项内存、3项TEST_ONLY真实文件持久化、1项已见盘口路径检查通过；不是实际账户接纳、成交或收益验证。

新图writer-v44-integrated-20261023对应这一份候选的18个代码文件。用project_codegraph.py查询，先核该候选源与图副本SHA；PaperLab主源码当前图paperlab-valuation-clocks-20261024是另一独立范围。两个旧候选包及原冻结保留。

原R078不自动升级，原writer另冻R081（SHA5b3cd1f1d835d54cfeb6f494e5fdf329a2a6bd6bad02965d45bdd99354148ffe）。c3完整profile/采用/冻结已账外对应复核；目标日日历、源资格及其最终外层候选尚待后续实据。根方d7外层仍缺适用的新真实采用/冻结输入，不能用c3回执冒充。没有更改原current_source_release.json或当前账户。

外层当前代码清单SHA4e936ccc11658c897d215db9a3be21d3e35c0087735407613cb2fd2aec125198，详情见[控制组件与接续说明](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261023_外层UNKNOWN与共同认领/控制组件与接续说明.md)。这是V4.4之外的调度/报告组件，不冒新的已采用交易模型；旧v2仍不可启动。

完整外层候选为20261023_生产适配与有限入口/runtime，共7个代码文件，controller manifest SHA dcf16b05afe6458caa9ba3dbe9ddca9668c891e896fe24c553e9df839c44a7f1，图forward-production-gateway-final-20261023。默认检查不读账/请求/启动；9项不同隔离检查通过，包括真实崩溃关联、锁内读取和硬截止清理子孙进程。原writer尚无新V4.4采用和关联新冻结输入，没有实际seal或生产worker。字段及具体使用边界见[有限入口接续说明](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261023_生产适配与有限入口/接续说明.md)。

主源码capture.py已独立修复curl失败诊断保全，SHA9c61f21d183d2ef32af076d1b7483f2fbe2d4045116b6629334b4bbaa1250a97；7项新增检查及本地curl失败实测通过。已采用c3和候选d7包内仍是各自原f1版本，没有换pin或修改冻结。此次主源码改善不直接变成R081执行代码，说明及新17文件图见[采集诊断与R081复核](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261023_采集失败诊断与R081复核/修复与实际采用边界.md)。

R081原principal于19:21接收唯一外层v2的准备：runner a637a067a68109c9813e9141d4a2ddf56cd0c80e51ba83551c56359dcadedd1c，seal ad0d683fb652e81dab0d97568b34a4c5daea95aa1a7795986d8cad116aef1260，原[准备接收回执](E:/XUNTIAN/workspace/private/research/second-commander/20261023_R081_V4_2精确到期与未来决定/07_唯一人工候选_准备接收.json)。图r081-v2-parent-review-20261023仅该外层2代码文件。根方新7项合成材料检查通过，覆盖缺final/未清理/错身份/损坏JSON/确认fill冲突/截至未成交/错计划材料；未import或运行原worker、未开原账户。仍待10/26原人工窗口及当天真实源/日历，详见[父终态复核](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261023_H989余段与全球横截面/R081父终态只读复核.md)。

最新根候选为V4.5，完整manifest SHA为c1207f8f454dcde36f13870e684a47d6919e0063ab55661a40cace7258b867a9，新18文件图writer-v45-reviewed-readers-20261024。25成员中10变15同；四个主引擎改动逐字节整合，future/valuation仅更新实际代码身份所需字段。新包上下文37个引擎方法加2个包/加载器方法通过；未重跑整个项目。具体包、差异、检查范围和构建失败记录见[整合与接续边界](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_候选读取修复整合与新源/整合与接续边界.md)。

V4.5后端已实际被原PRINCIPAL采用为R122。根fc4235独立7文件gateway仍未采用；实际R122选择quant的be21唯一runner/e23seal，不能拼用两套入口或复用旧R081命令。七个seal引用、后端25成员和原研究四依赖已只读核同，没有执行runner或新增账户方法。

V4.5入口路径、默认检查和两小次工程复盘见[入口适配与复盘](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_有限入口版本适配与J续读/入口适配与两小次复盘.md)。旧入口在先前段落中的dcf16/d7身份是历史事实，当前新候选入口是fc4235/c120；不能跨版本混用采用回执或计划。

R122当前唯一入口：E:\XUNTIAN\workspace\private\research\second-commander\agent_notes\quant_learning\R122_V4_5唯一外层候选\run_forward.py，runner SHA be21bb721ff1f43a1d8abb1cb02599996b699b4b496d3c3c5435c71096df535b，seal SHA e23a6362e5e7f7e4a651c6923154d5caed447d5cafda02a2f73fd514f9fab2fc；图r122-v45-sealed-20261024包含runner与prepare_seal两个代码文件，外部后端和七个JSON按各自SHA对应。原身份10/26人工09:32≤start<09:34才可按原新计划运行，当前只是准备。共享研究入口已同步当前CLI pin，原R122四依赖保持；网络仍有连接超时。详[共享修复与接入边界](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_共享会话依赖同步与R122旁读/共享会话修复与接入边界.md)。

独立研究共享入口新增可选--setup-attempts=2模式，700146…11c5/46196…be5a；仅在业务调用前CONNECT/CATALOG失败且正常关闭时重新准备一次。7项针对性检查及实际恢复后4份返回已记录，原R122研究CLI四依赖、交易包和唯一外层未改。默认仍一次，研究功能不可当作R122允许重复报价。见[工程两小次复盘](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261024_研究连接恢复与JJ42接读/准备恢复与两小次复盘.md)。
