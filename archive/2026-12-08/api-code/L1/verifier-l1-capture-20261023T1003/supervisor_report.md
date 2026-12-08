# 原账户接续与实际输入工程回报

本轮已从归属核查继续修到可调用接口。Q001/R001采样与R003原job均归监督窗口01a163df-bd55-7a43-904c-1cad9c00032d，不接管。R00309:20失败终止。R006原指定writer是本线程，但当时交接pending；当前原账未登记它，时窗已过，不补接。

现有capture_once新增kind="l1"：先ZZ价带、后Sina盘口，去掉“取得盘口后固定再等2.1秒取价带”造成的2秒新鲜度冲突。原bundle顺序保留，401/403/429停点与无重试保留；--kind l1已进入现CLI，真实--help退出0。7项新离线捕获检查一次通过，合成输入全部testOnly，未实例化账户。

旧日历只到10/22，本次沿原已配置fuyao入口取1次新日历、1次证券检索（另1次metadata目录读取），无重试或新付费模型。新日历实际loader接受10/23，243日。新德明利元数据确认001309.SZ/CNY/SZ，但list_date为空。未假造该字段；用本机已有深交所1110/tab1原始XLSX，重新解析第480行代码/简称/上市日2022-07-01，严格绑定原raw和原取得回执。原件545615字节/SHAf1d3825f9a6cfaff4c47ff665a7893af1e557f126bcd069a74e57f0e518dc493未改。本次新补充回执用10:17实际派生钟，不倒记到00:56或R006输入。

新SZSE_A_LIST_XLSX_V1拒绝错误端点/参数、错误raw/来源回执SHA、错名称、重复代码、错表头和未来上市日；设ZIP/XML大小与文本列边界。9个不同新场景首轮5过4报错（漏import json），补import后仅重跑4项全部通过，旧失败回执保留。真实calendar+metadata+supplement已经由ReceiptReader.metadata读通；这只证明上市日期等静态输入，不能证明今天可成交。

采用监督已完成的stage/observer模型保护：旧通用CLI不能把未来L1计划当bar接单或撮合，兼容bar子集保留。未重跑原保护测试。工作源码原字节备份在production-before-guard；production_integration.patch可审阅。集成首次写4文件后因review-copy/cli.py路径不存在中断，实际路径是review-copy/paperlab/cli.py，随后仅完成CLI；错误如实保留在回执。

原v2候选21件文件及manifest保持；manifest SHAca7976293f9fa88a2ccc9222c60c2aa7a08e79dd81d78df08a42b8bc9907b6b7仍未变。新增candidate-v2.1-szse-listing只复制其代码与源定义、补capture和XLSX读取，未复制账户或CLI默认账户入口；完整新代码身份与manifest另存。实际bind_explicit按本线程真实ID、唯一原账户路径、genesis f885fe4fe4e3917b30b6d6b9d571c9b22e73255ddacf54f883389c68c287f94a构造执行/估值API，没调用任何账户方法。v2首次绑定过程还用审计钩子禁止账户I/O；新v2.1同一显式工厂再次绑定，不称旧native状态重验。owner_profile_v2_1.json是未来新计划的完整模型/估值身份输入，不是投资决定或R006迟接ACK。

10:23:04.545至10:23:19.901做了一次真实双包读取：2 HTTP请求、0重试。ZZ价带TLS握手超时（URLError，HTTP码null）；Sina盘口HTTP200。结果LIVE_INPUTS_REJECTED_NO_RETRY，组未齐，不能造可执行报价或冒称完整接单链通过。已保存盘口另作首次原始字段/来源钟结构解码，实际也拒绝：包源钟2026-10-23T10:23:24+08:00晚于原取得钟2026-10-23T10:23:19.773039+08:00共4.226961秒，PACKET_SOURCE_CLOCK_AFTER_RECEIPT。没有判断供应商/本机谁错误，不用等待或容差治好原包。结果见saved_book_analysis.json；不在后来重认证新鲜度、不补旧窗。无原假说评分、stage、observe、value或交易。

10:24:05.203只读核原账户8文件仍逐一等于原native后指纹：13事件/原tip8728ac3e30f55ff9d8c79b239053ac5370c328f7168c14f5b26d603159b75c88、1000万/NAV1、0仓0成交、5plan/仅P161取消订单。没有新账户或账户事件。安装、旧native/环境/锁/旧实验均未重跑。

下一实际动作沿owner_profile_v2_1和static_qualification_refs接一份真正新的未来PRINCIPAL精确决定，再取得它当时的新鲜证据；本次失败源不重试，任何后续新时点不能补R006。旧分钟源仍不认证；新L1是另一个明确声明容量和时钟假设的模拟模型，不能静默替换原分钟订单。Q00110:30由活原worker继续。当前完成接口/静态输入与真实失败定位，不宣称共同研究收益目标完成。

10:28:50补充只读定位：W32Time服务Running，但w32tm /query /status显示Leap Indicator3未同步、stratum0、source Free-running System Clock，上次成功同步10/18 17:27:14。没有改时钟/时间服务/网络，也未发NTP校时或新行情请求。这是本机时钟偏差的具体线索，不确定谁的真实UTC正确；不能等待/加容差治好已经超前的源包。记录local_time_diagnosis.json。原R001研究没有source<=received这项评分门，本次执行诊断不能变成对原研究的新增排除或改样规则。
