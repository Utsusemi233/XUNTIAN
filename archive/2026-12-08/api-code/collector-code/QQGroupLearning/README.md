# 双群只读采集

## 2026-10-19 J事件与实际学习接入

原十分钟采集完成后调用`j_learning.py`：canonical身份、版本检测、上下文队列、实际Codex阅读与MD回执分开。额外重要事件每日最多5次，合并/冷却，沿原聊天；原三固定复核窗不变。只请求既有采集库、不新开QQ采集器。见[J发言模块说明](J发言模块说明.md)及`j-learning/latest.json`；送达与实际学习是否通过以真实回执为准，不能凭代码存在推定。

用户2026-10-17明确授权。群白名单仅146329994、860316836；复用QQ Chat Exporter 6.2.10/NapCat4.18.19与QQ保存账号。不发送消息、不下单、不调用语言模型API。

- `collector.py`：一次有限运行，命令 `python collector.py`；状态latest.json，游标state.json，原件raw/exports，自己的SQLite去重库messages.sqlite。认知笔记在`E:/Xuntian/Knowledge/J认知笔记/`，只写待学队列及采集状态，不改阅读登记。
- Windows任务 `Xuntian-QQ-TwoGroups-Incremental`：每十分钟+当前用户登录，交互用户/普通权限，忽略重叠，最多6分钟。没有唤醒机器/修改电源设置。停用：`Disable-ScheduledTask -TaskName Xuntian-QQ-TwoGroups-Incremental`；恢复：Enable-ScheduledTask。不要删未知锁或重置现有游标。
- 原有QCE内置计划仍空，未再开第二套重复计划。QQ进程正常在线，不反复重新登录；离线用现有保存账号快捷登录，15分钟冷却。WebUI不在且QQ也不在时复用现有launcher隐藏启动；已有QQ无WebUI不强杀，报需处理。扫码/验证码/设备确认需要用户，未知会话不自动处理。
- 凭据在原安装/用户配置按原权限保存，程序每次内存读取；不复制token/cookie到E或包中。现安装launcher忽略-q，持久autoLoginAccount与NAPCAT_QUICK_ACCOUNT才是本次核到的路径。没有修改安装代码。
- 缺口按序号每群每轮最多10次×100条、两群合计20次；没有拉齐前不跨洞推进游标。连续三轮同洞无进展停自动重试，人工复核，不靠跳水位报完成。历史范围受真实接口权限/保留期限制。
- 导出只在发现新seq时进行，时间从上次成功窗前5分钟起，按group+id+版本哈希去重；撤回通常产生新序列，旧消息同seq静默修改/无新尾号不保证即时检测。这是已知覆盖边界。资源由QCE导出后镜像相对路径，原件路径约束保留，不扩大QCE允许目录。
- SDK RPC方法白名单只有getAioFirstViewLatestMsgs/getMsgsBySeqAndCount。未来升级后API可能变，READY只证明这一轮成功，不宣称永久自动登录或历史完整。

真实首跑、任务调度回执和部署XML在本目录；首日导出与故障恢复证据在`E:/Xuntian/Research/2026-10-17_QQ双群自动接入与认知笔记/工程/`。SQLite和全量原始消息属于采集工程，记忆笔记始终纯MD。收件箱状态UNREAD_PENDING_CODEX，必须活跃Codex实际看过再写学习。


## 13:40序列共用修复

拍一拍可与普通消息共用seq，所以count条数不等于覆盖count个位置。现以最多100条重叠页和身份已核导出的实得序列共同验证连续性，不跨洞或重置gap计数。主键始终是group+messageId+版本hash，不能改成group+seq。newVersions含既有消息解析字段变化；newMessageIds与existingMessageVersionChanges另报，不能拿版本数当新发言数。13:35旧回执的误报与13:40恢复原件保留。
