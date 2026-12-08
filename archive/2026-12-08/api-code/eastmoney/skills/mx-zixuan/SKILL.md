---
name: mx-zixuan
description: 妙想自选管理skill，基于东方财富通行证账户数据及行情底层数据构建，支持通过自然语言查询、添加、删除自选股。
metadata:
  source: 东方财富妙想官方技能包
  official-version: 1.0.0
---

先阅读[官方使用说明](references/OFFICIAL_SKILL.md)，其中脚本相对路径按本技能根目录解析。

Windows本机解释器：`E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe`。本机私有输出目录：`E:/XUNTIAN/workspace/private/runtime/eastmoney-skills-20261025/output/mx-zixuan`。使用脚本支持的--output-dir指定输出目录。

MX_APIKEY已按用户要求保存在Windows当前用户环境；若当前宿主尚未刷新环境，仅在调用进程中读取当前用户环境变量，不把密钥写进命令记录或报告。

遵循本项目现有授权和账户入口。安装与读取验证不触发模拟委托、撤单、自选股修改或社区互动；外部发布只在用户明确要求时执行。
