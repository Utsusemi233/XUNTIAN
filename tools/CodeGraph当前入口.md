查询当前 PaperLab 开发源码，先运行：

```powershell
python -I -B -X utf8 E:/XUNTIAN/workspace/tools/project_codegraph.py current paperlab
python -I -B -X utf8 E:/XUNTIAN/workspace/tools/project_codegraph.py call-sites '@paperlab' _assert_assumptions_unchanged
```

查询本机工具源码，用 `current tools` 或在查询中写 `'@tools'`。原来的显式快照名仍可使用。每次会核选中快照的清单身份、原源码、复制源码和成功建图回执；过时、缺失或尚未选择时拒绝，不猜测最新目录，也不自动建图或切换。

`query`、`callers`、`callees` 默认最多返回10条，可用 `--limit N` 指定1至1000条。例如 `query '@paperlab' ReceiptReader --limit 20`。结果提示截断时，再按当前问题扩大条数；不要把前10条当成全部定义或调用方。`call-sites`仍默认50条。

`paperlab`绑定开发源码目录，`tools`绑定工具目录。同一个scope不能悄悄换成另一个源码目录。它们是代码查询入口，不表示部署、行情资格、原R122交易包选择或交易权限；原冻结包仍按其原回执与身份。

以后确有源码修改时，先完成检查、用新的名字建图，再显式选择：

```powershell
python -I -B -X utf8 E:/XUNTIAN/workspace/tools/project_codegraph.py select paperlab NEW_SNAPSHOT_NAME
```

选择前仍核新图与源码，重复选择同一身份不重复写版本。当前指针在 `E:/XUNTIAN/workspace/private/codegraph/current-indexes.json`，每次变更的独立副本在同目录 `registry-revisions`。指针完整替换前失败会保留上一当前值；历史目录中可能有尚未成为当前值的候选，文件存在本身不代表采用。另有写入者时直接报busy，不删除对方锁或排队等待。

查询与选择均不会运行所索引的业务程序、自动安装依赖或创建智能体。图的调用关系仍是静态线索，`call-sites`补Python语法位置，未解析的动态调用和别名须结合源码检查。

接回现有研究角色的完整当前段，可运行`read_research_handoff.py`；第一监督用`--role supervisor`显式读取，用法见[研究接续读取](E:/XUNTIAN/workspace/tools/研究接续读取.md)。不完整读取返回INCOMPLETE及退出码2。该入口纳入当前tools代码索引；读取笔记不等于查询线程运行状态或派发任务。


妙想已安装的数据技能可用 `current mxdata` 或查询别名 `'@mxdata'`，绑定 C:/Users/Utsusemi/.codex/skills/mx-data。当前包含同名指标列及Excel工作表命名修复；例如 `call-sites '@mxdata' table_to_rows`。终端和Excel导出共用转换层，相关检查在 tools/test_mx_data_columns.py。原官方包和安装基线保留；后续安装更新前参考[本地修复](E:/XUNTIAN/workspace/private/supervision/01a163df-bd55-7a43-904c-1cad9c00032d/20261025_妙想同名指标列修复/修复与两项复盘.md)，避免覆盖当前消费者修复。

已保存的原生会议复制转写可用[原生会议转写读取](E:/XUNTIAN/workspace/tools/原生会议转写读取.md)按时刻接续。它合并阅读投影中的完全重复，保留修订与无时标片段；不操作会议或替代实际学习。当前tools已包含读取器和7项检查，可查 `call-sites '@tools' read_window`。

已安装妙想模拟组合脚本可查 `current mxmoni` 或 `call-sites '@mxmoni' response_succeeded`，源为 C:/Users/Utsusemi/.codex/skills/mx-moni。当前状态判断修复覆盖终端显示和CLI退出码，原404缓存及10项离线检查通过；这不是账户已绑定、资金单位已验收或委托已成交的证据。改动与原件见第一监督20261025_妙想模拟失败状态/失败状态修复与两项复盘.md。

2026-10-25续：@mxmoni已更新为当前金额单位修复源，`call-sites '@mxmoni' format_money`可见资金/持仓显示的11处语法调用。金额按currencyUnit、现价按priceDec，官方示例与离线CLI验证通过；真实外部账户仍待绑定状态变化后核验。

2026-10-25续：@mxmoni现为原响应留存修复源；`call-sites '@mxmoni' save_raw_response`覆盖普通main及自动两个响应。每次独立子目录、先JSON后展示，准确输出路径由命令返回，旧回执不覆盖。

2026-10-25续：@mxmoni现含撤单范围修复，可查`call-sites '@mxmoni' parse_cancel_params`。原通用提取器不再参与撤单；API层、金额及回执函数保持已有实现。

2026-10-25续：@mxmoni现为买卖字段/元价参数修复源，可查`call-sites '@mxmoni' extract_trade_info`到main。前次取消范围、状态、金额及留存保留；24项相关离线检查通过，真实外部绑定/成交仍另核。
