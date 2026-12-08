# 微信五群与公众号只读接入

用户于2026年10月22日授权将可用连接组件部署到E盘，读取指定五群、学习其历史与群友反应，并告知第一任指挥官。群用途和原话分别保留在 `groups.json`、`用户授权与来源用途.md`。

读取器使用 `fanyuantaier/wechatauto-replica` 的数据库模块，固定提交 `d322c4a9b1124228820bab363e5676016f188fc6`。不加载该仓库的UIA、注入、发送或自动回复模块。数据库密钥仅保存在当前Windows用户的DPAPI密文中，解释器、缓存和采集成果位于本目录。

入口：`学习交接.md`；采集实得范围：`latest.json`；完整本机现存消息：`data/messages.sqlite` 的 `latest_messages` 视图；原始消息各版本：`messages` 表；五群最近100条：`exports/`。原始微信数据仍在原目录，读取源文件不迁移、不改写。

正常有限采集：

```powershell
& 'E:\Xuntian\WeChatGroupLearning\.venv\Scripts\python.exe' 'E:\Xuntian\WeChatGroupLearning\collector.py'
```

本地MCP启动：

```powershell
& 'E:\Xuntian\WeChatGroupLearning\.venv\Scripts\python.exe' 'E:\Xuntian\WeChatGroupLearning\mcp_server.py'
```

只提供来源状态、按群历史、关键词搜索及已下载公众号清单。MCP查询读取归档，不因每次查询重复解密微信主库。未暴露消息发送或收费模型调用。

采集与阅读分别登记。`UNREAD_PENDING_CODEX` 只表示待实际学习；图片、语音和视频是否取得原件、是否实际看过或听过，另按资源回执判断。历史最早日期仅是本机可得范围，不称建群以来完整历史。当前显示名不保证等于当时昵称。群友情绪是所选群的样本，不代表全市场。

## 后续采集

Windows任务 `Xuntian-WeChat-FiveGroups-Incremental` 每十分钟及用户登录时运行，普通交互用户、隐藏启动、重叠跳过、单次最多十分钟，不唤醒机器。首轮隐藏任务2026-10-22 10:44:52开始、10:50:27完成，五群新增26条。正常增量从每群每分片水位回看500个local_id并取得后续新消息；更早的原地修改不保证自动发现，需 `collector.py --full` 才全量重新比对。不会将版本变更都当新发言。

暂停采集可用 `Disable-ScheduledTask -TaskName Xuntian-WeChat-FiveGroups-Incremental`；恢复用 `Enable-ScheduledTask`。这只控制采集，不更改现有J学习及市场复核自动化。
