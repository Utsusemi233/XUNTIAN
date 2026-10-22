# verifier云端只读验收小包

本包用于private `Utsusemi233/XUNTIAN` 的代码/账户只读迁移验收。目标仓库私有属性和云Linux/耀世Windows分工来自主管已核的迁移笔记；本岗位本轮没有推送或登录目标主机。全量原件主存储由主管安排到耀世 `E:/XUNTIAN`，本包不携带Windows venv、原聊天、API凭据或200MB研究历史。

原 `role_handoffs/verifier` 的18文件交接保持不变。本包是独立新增材料，不替代原件、不新建正式账户、不恢复学习/实验/行情/模拟执行。源码保留已有执行能力，因此不要自行运行 `paperlab.cli`。下面入口只导入Python标准库，不导入RQAlpha，也不执行原工程测试。

## 直接验收

在目标仓库根运行：

```bash
python3 -I -S -B cloud_seed/verifier/tools/audit_seed.py
```

或在本包根运行 `python3 -I -S -B tools/audit_seed.py`。无需pip安装、连接器、网络或Windows盘符。`-I -S -B`隔离用户环境/site-packages并禁止写pycache。入口验证：

- `seed_manifest.json`固定的原字节、精确仓库文件列表及映射目标SHA。
- 完整8文件账户的13事件hash链、nativeState字符串hash、state缓存与末事件一致。
- 本金/现金/总值1000万、NAV1、0持仓/成交/费用/预留；5计划、1 CANCELLED/0活动单。
- 五份负责人Windows原sourcePath显式映射到同字节plan_sources归档，不改原JSON。
- 缺原件、路径穿越、调用者SHA不符均拒绝；账户/固定payload前后不变。

原验账助手及baseline位于 `tools/verify_account_readonly.py` 和 `baseline/account_and_formal_freezes.json`，均从原18文件交接按原字节复制。也可独立运行：

```bash
python3 -I -S -B cloud_seed/verifier/tools/verify_account_readonly.py \
  --account-dir cloud_seed/verifier/PaperTradingLab/data/accounts/paper_cny_10000000_v1 \
  --baseline cloud_seed/verifier/baseline/account_and_formal_freezes.json
```

本机验收结果与实际平台见 `acceptance_receipt.json`。只有真正从目标Linux运行后得到的回执才能证明该只读入口在Linux通过；本机Windows结果不作Linux实测。即便入口在Linux通过，也不等于RQAlpha依赖、POSIX锁、原生恢复、行情源或成交链已通过。

## 包内原件与路径

- `PaperTradingLab/data/accounts/paper_cny_10000000_v1/`：唯一账户全部8文件，含writer.lock及5个plan_sources。journal是权威，state只是缓存；不删锁、不改账、不补成交。
- `PaperTradingLab/src/paperlab/`：正式12源码，逐字节复制，未替换硬编码路径或源v2门槛。
- `PaperTradingLab/tests/`：原8测试文件，仅供阅读/后续隔离验收；本次不运行。
- `config/requirements-direct-candidate.txt`：原候选直接依赖文本；不是Linux已验收锁文件，当前只读入口不需要安装它。
- `licenses/RQAlpha_LICENSE`：现存许可原文。此小包不携带引擎安装包或Windows二进制，也不改变用途/许可。
- `baseline/`及`tools/`：原baseline/只读助手与新增离线验收入口。
- `adaptation/windows_paths.py`：新增精确映射解析层，只读、目标SHA校验、拒绝目录穿越/种子树外目标；未monkeypatch pathlib，未改正式引擎。

`path_mapping.json`按每个原Windows绝对路径登记目标相对路径和原SHA。五份负责人原sourcePath只有在与归档字节完全相同时才作为alias；alias不新增或替换冻结文件。没有广泛E盘前缀替换，也不会为未复制对象猜路径。原账本和baseline内的Windows字符串全部保留。正式源码直接`Path(ref['path'])`的调用尚未接这个新解析层，所以本包不是可继续模拟执行的Linux端口。

## 还需要哪些原件

只读入口所需原件已包含，**无包外依赖**。`needed-originals.json`逐文件列出不随包进入Git的实际依赖、用途、原路径、字节数/SHA及引用者，覆盖账户支持证据、固定Sina/分钟SDK文件、原上市fixture及其递归原件、既有历史适配入口。

这些原件用于将来解释来源或执行既有工程机制检查，不是当前验账缺口；没有复制不能宣称那些验证已通过。需要时由主管从耀世私有原件区按清单提供并核SHA，追加明确映射；不能伪造原件、修改原回执/历史hash或把日K改当分钟。凭据文件如有引用只登记配置位置，不读取值或加入Git。动态ResearchAPI目录也单列为未完成运行接入，不把一个根路径当全部依赖已核。

## Git文件列表与凭据检查

`repository_file_list.json`给出本包可提交到上述private仓库的精确相对文件列表。`.gitattributes`禁止本子树自动换行转换，须一起提交；不使用全目录扫描把venv、私有聊天、token配置或历史行情一起加进Git。`secret_scan_report.json`记录凭据模式和候选文件检查结果，仅输出规则/文件/行号，不输出命中值。它是有限模式检查，不能证明任意未知格式凭据不存在。

本包只含复制的代码、测试、账户及说明；API配置、应用登录态、DPAPI密钥、SSH私钥、`.codex/config.toml`及原始聊天均不在本包。源码中的匿名行情入口是保留的代码，本次不调用。发现凭据应保留原件于主管的私有区，仅记录路径并停止将该原件加入Git；不能静默涂改后声称原字节一致。

## 不变的状态与限制

账户tip仍为 `8728ac3e30f55ff9d8c79b239053ac5370c328f7168c14f5b26d603159b75c88`。P161订单保持取消，全部原期限已过；没有恢复旧订单、补成交或改变费用/T+1。源v2异步last相等门槛缺陷、分钟原价/时间标签/完成修订契约仍未修；P162/P163已完成的工作不重做。

`source_guard.json`记录原18文件、账户8文件和正式12源码的原SHA；本轮结束再次核同。该文件及验收回执只说明本岗位的复制和本机只读核对，不表示主管已完成目标独立聊天绑定、仓库推送、耀世全量原件传输或删源验收。原件均保留，当前不提示删源。
