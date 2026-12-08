---
name: mx-search
description: 本skill基于东方财富妙想搜索能力，基于金融场景进行信源智能筛选，用于获取涉及时效性信息或特定事件信息的任务，包括新闻、公告、研报、政策、交易规则、具体事件、各种影响分析、以及需要检索外部数据的非常识信息等。避免AI在搜索金融场景信息时，参考到非权威、及过时的信息。
metadata:
  source: 东方财富妙想官方技能包
  official-version: 1.0.5
---

先阅读[官方使用说明](references/OFFICIAL_SKILL.md)，其中脚本相对路径按本技能根目录解析。

Windows本机解释器：`E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe`。本机私有输出目录：`E:/XUNTIAN/workspace/private/runtime/eastmoney-skills-20261025/output/mx-search`。查询字符串后使用第二个位置参数指定输出目录。

本机CLI每次使用独立的 `mx_search_<UUID>/` 目录，先保存 `query.txt` 和API解析值 `response.json`，再展示及生成 `content.txt`；同一问句再次查询保留旧结果。原JSON不是HTTP报文字节，也不是已核事实。业务状态非整数0或结构待核时退出2，运行/保存异常退出1；不自动重试。默认输出用上述私有目录，可由调用进程的 `MX_OUTPUT_DIR` 覆盖。原官方说明与原ZIP保留，网络查询类的方法未改。

MX_APIKEY已按用户要求保存在Windows当前用户环境；若当前宿主尚未刷新环境，仅在调用进程中读取当前用户环境变量，不把密钥写进命令记录或报告。

遵循本项目现有授权和账户入口。安装与读取验证不触发模拟委托、撤单、自选股修改或社区互动；外部发布只在用户明确要求时执行。
