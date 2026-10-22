# Analyst迁移交接

学习已按本次迁移指令暂停。H977已完成，H978未准备、未派读；本目录是本地只读清单，云端传输和三角色独立聊天由第一任指挥官统一安排，本分支尚未上传或创建聊天。

入口：[机器可读总清单](E:/XuntianMigration/20261022_巡天金融研究所/role_handoffs/analyst/handoff_manifest.json)、[逐项任务](E:/XuntianMigration/20261022_巡天金融研究所/role_handoffs/analyst/tasks.jsonl)、[校验结果](E:/XuntianMigration/20261022_巡天金融研究所/role_handoffs/analyst/validation.json)、[缺口](E:/XuntianMigration/20261022_巡天金融研究所/role_handoffs/analyst/gaps_and_limits.json)。

## 精确恢复停点

已实际读59834/98913条本地canonical父记录；本聊天325批、22548条。9月10日1200/1674，余474。最后原源15:00:58，下一条为2026-09-10 15:01:06 +08（07:01:06Z），gid928263807、seq35031、id7683802372467799696、offset1200、下一批H978。ID必须保持字符串，不能用seq替代gid+id。

当前原状态仍在接班运行.json中，迁移暂停覆盖见本清单，原状态未改写。原指针、数据库、H977自身/JJ/下一窗稿共六份保护对象的前后SHA一致。迁移期间不运行准备/登记脚本，不读下一包正文。

## 接收顺序

1. 先读本README、handoff_manifest.json、tasks.jsonl与gaps_and_limits.json。以本轮暂停和H978未开始为当前状态，不套用前任H653计划。
2. 保留files.jsonl所列原字节、原目录、原SHA与missing状态。根窗口统一搬运，分析员未复制整库；共享依赖的列入不代表接管其他角色。
3. sources.jsonl的89份源文件本次全部重新核SHA一致；数据库保存canonical父键、源path/ordinal与实际登记。completed_batches.jsonl逐批保留H001—H977及readSession/笔记；注册阅读不等预测有效。
4. frozen_artifacts.jsonl保留429条证书记录、381条不同文件路径，前任81份全部MATCH，所有本次列出的证书也MATCH。原九失败、各日主备、迟到补价、20+1待验证命题分别保留，不重新评分或延长原期限。
5. thread_links.json保留当前、前任、第一任指挥官、验证员身份及5段原始聊天文件。原任务全文仍在原始JSONL/压缩文件，用original_task_references.jsonl逐条字节定位；不摘改原文。监督转述标明并非Owner逐字原话。
6. 原聊天当前段持续增长，按cutoff_bytes和前缀SHA定位本次范围；总迁移方停窗后补核尾部。一个历史zst段未解压逐条索引，但完整压缩原件路径、字节数和SHA已保留。agent_operation_references.jsonl只定位原工具调用，不将调用直接当作子代理成功执行。
7. 云端收到后先核文件、原源SHA、SQLite只读quick_check与下一精确键；再由根窗口确认恢复。Windows绝对路径需在独立适配副本映射，技术说明见technical_handoff.json；不得直接改冻结稿/原件/原数据库来伪装迁移成功。

## 清单覆盖与实际限制

当前统计列20185条不同物理路径，实际存在20076，缺失引用109，存在文件约3.897 GB。重新计算SHA的19880份，其余大文件仅旧哈希或stat，逐条明确。原始聊天5段另列thread_links.json，不混入以上研究文件字节总计；本目录只是路径/状态/哈希清单，未复制这些内容。

media_bindings.jsonl有49361条媒体引用，包含导出重叠及elements/resources重复，不能当独立样本；其中MD5不符5510条引用、缺文件430条引用。没有localPath的173条另列，不能用文件名猜图。全量元数据扫描包含未读日期，不增加任何学习登记。

原学习仍是1545容器至少看过静态帧、105动画未完整、转写3/11、原音0。286旧seq槽不是已证服务器缺消息。公众号策略阻断、视频未看、原音未听、错MD5、来源缺失均保留。

三段8/28主备迟到补价有实际本地比较，原窗口和失败保留；银之杰全天240行原响应仍远端，本地仅31行切片。分钟单位/复权/标签定义未核，0量及图片时钟冲突不删除，价格情景不是账户收益。

Kronos/KiT目录、协议、源码、摘要/评分、旧反例和未完成远端路径均列为冻结依赖。当前不是新推理或全量本地复算；技术角色负责GPU与远端输出。历史JJ1.2.11保持隔离，已暴露旧J/结果/后日期方法案例，blind=false，不部署、不升级。

## 聊天与分工

- 当前“预期研究分析员接续”：01a15c73-f03f-7533-a046-1164fe65b28e。
- 已归档前任“预期研究分析员”：01a0a57e-f8e6-7540-ab03-88f2583bfdb6；H652→H653交接已核。
- “第一任指挥官”：01a1548d-9822-7e01-8860-c56df3551eb1；负责根迁移与统筹。
- “千万投资实操验证员”：01a15f8b-b0d9-7b70-a3b8-9844f42e2d53；独立角色，不标成分析员子代理。

实时账户、8711/8721、自动化、GPU最新状态本分支没有复核，也没有改动；原市场到期与MISSED/late保留，由对应角色接续。Opptrix和Hermes已经退役，不恢复为依赖。未检查、抄写或输出任何凭据。

## 文件用途

|文件|用途|
|---|---|
|handoff_manifest.json / tasks.jsonl|机器入口、专项DONE/部分/待办/失败、原窗与下一键|
|files.jsonl / sources.jsonl|物理原文件与源目录、鲜核SHA或明确未鲜核|
|media_bindings.jsonl / media_without_local_path.jsonl|原消息ordinal/JSON指针到媒体及真实缺口|
|frozen_artifacts.jsonl|原证书、原哈希与本次核验，不改原稿|
|completed_batches.jsonl / pending_claims.json|逐批实际阅读、原待验证命题和追加反馈|
|pending_work_indexes.jsonl / transcripts_status.json|未闭合文件入口及文字/原音状态|
|thread_links.json / original_task_references.jsonl|旧窗口关联、原任务原文定位与日志截止|
|agent_operation_references.jsonl|子代理/跨聊天工具调用原始定位及证据限制|
|technical_handoff.json|运行时、只读SQLite schema、辅助源码、Windows路径映射问题|
|inventory_roots.json / directory_and_unresolved_references.jsonl|递归范围与仅目录引用，避免漏搬或扩大范围|
|gaps_and_limits.json / validation.json|未完成事项、保护对象不变及实际执行边界|
|SHA256SUMS.json|本目录新交付文件校验，不是原库传输回执|

build_inventory.py、index_original_conversations.py、assemble_handoff.py只用于生成本地元数据交接，不会恢复学习或部署。重跑会更新本目录清单，不能用重跑后的时间冒充原学习完成时间。
