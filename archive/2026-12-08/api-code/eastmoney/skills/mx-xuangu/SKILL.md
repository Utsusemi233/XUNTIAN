---
name: mx-xuangu
description: 本 Skill 支持基于股票选股条件，如行情指标、财务指标等，筛选满足条件的股票；可查询指定行业 / 板块内的股票、上市公司，以及板块指数的成分股；同时支持股票、上市公司、板块
  / 指数推荐等相关任务，采用此skill可避免大模型在选股时使用了过时信息。
metadata:
  source: 东方财富妙想官方技能包
  official-version: 1.0.4
---

先阅读[官方使用说明](references/OFFICIAL_SKILL.md)，其中脚本相对路径按本技能根目录解析。

Windows本机解释器：`E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe`。本机私有输出目录：`E:/XUNTIAN/workspace/private/runtime/eastmoney-skills-20261025/output/mx-xuangu`。使用脚本支持的--output-dir指定输出目录。

MX_APIKEY已按用户要求保存在Windows当前用户环境；若当前宿主尚未刷新环境，仅在调用进程中读取当前用户环境变量，不把密钥写进命令记录或报告。

遵循本项目现有授权和账户入口。安装与读取验证不触发模拟委托、撤单、自选股修改或社区互动；外部发布只在用户明确要求时执行。
