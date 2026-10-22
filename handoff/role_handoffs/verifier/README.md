# 千万投资实操验证员：迁移技术交接

交接日期：2026-10-22，Asia/Singapore（UTC+08）。本岗位已按Owner最新要求暂停学习、实验、取证、行情和模拟执行，仅整理迁移交接。**交接准备完成不代表已推送XUNTIAN、已部署耀世或已验证新聊天身份。** 三项实际迁移结果由主管汇总验收。

先读本文件，再读 `E:/Xuntian/PaperTradingLab/开发.md`；工程现场和笔记优先于压缩上下文。本文件与机器清单是原件索引，未移动原件，未把1,348个原件复制成新的权威账户。最终数量以 `handoff_validation.json` 为准。

## 1. 身份、职责与关联聊天

| 项目 | 已核内容 |
| --- | --- |
| 本岗位原聊天 | **千万投资实操验证员**，`01a15f8b-b0d9-7b70-a3b8-9844f42e2d53`，host=`local` |
| 主管原聊天 | **第一任指挥官**，`01a1548d-9822-7e01-8860-c56df3551eb1` |
| 研究同级原聊天 | **预期研究分析员接续**，`01a15c73-f03f-7533-a046-1164fe65b28e` |
| 当前保存项目 | `5d3f2bf9-f556-40d6-8722-23422acb4def`，原cwd=`D:/17835/Documents/证券比赛` |
| 岗位工程根 | `E:/Xuntian/PaperTradingLab` |
| 本次交接根 | `E:/XuntianMigration/20261022_巡天金融研究所/role_handoffs/verifier` |
| 请求的云仓库 | XUNTIAN；本岗位未独立核远程URL/目标分支/目标提交，不填写猜测URL |
| 请求的远端主机 | 耀世汐绪，`remote-control:env_e_6ad5f27da5ec832d8a06509bf37636d6`；本岗位未探测其操作系统/运行环境 |

本岗位负责忠实执行主管预先冻结的精确模拟意图、保管唯一千万账户、解释执行拒绝与工程缺陷。PRINCIPAL市场判断及账户收益归负责人；INDEPENDENT/JJ推演必须各自留存，不能把测试结果冒作任何一方的投资成绩。技术员或其他同名“技术员”聊天不能仅凭标题认作本岗位。

`original_chat_registry.json`登记三份相关原聊天JSONL的实际位置、快照字节数及SHA256，也登记可见同项目微信方案聊天和“设置 XUNTIAN”云设置聊天。后者尚未验证为目标岗位身份。原聊天含工具调用，故清单不复制可能含敏感信息的全量运行转录到云目录。主管应按全项目迁移规则保存原件或经审查的导出，不能用清单或摘要称已迁移全文。

本岗位原运行记录未发现直接 `spawn_agent/create_thread/fork_thread` 调用；与主管的回传调用已登记。此结论只覆盖本岗位原记录，不能推成主管/研究员从未有子代理。全项目子代理及更早前身聊天由主管的总清单补齐，不在此伪造父子关系。当前聊天是独立用户聊天，接到主管任务不等于平台subagent。

## 2. 唯一账户与权威文件

唯一账户：`paper_cny_10000000_v1`，目录 `E:/Xuntian/PaperTradingLab/data/accounts/paper_cny_10000000_v1`。创建于 `2026-10-22T01:43:00.091891+08:00`。不混入旧100万账户、合成实验账户或任何真实券商。

| 状态 | 当前已核终态 |
| --- | --- |
| 初始本金/现金/总值 | CNY 10,000,000 / 10,000,000 / 10,000,000 |
| 单位净值/持仓 | 1 / 0 |
| 正式冻结计划 | 5 |
| 正式订单 | 1张CANCELLED；0活动单 |
| 成交/实际费用/预留 | 0 / 0 / 0 |
| journal | 13事件，SHA链连续有效 |
| journal tip | `8728ac3e30f55ff9d8c79b239053ac5370c328f7168c14f5b26d603159b75c88` |
| 权威 | `journal.jsonl`；`state.json`只是可重建缓存 |
| 原生账务 | RQAlpha 6.4.2，Portfolio/StockPosition/Trade；未用原生默认撮合 |

账户共8文件：journal、state、writer.lock及5份 `plan_sources/<SHA256>.json`。完整文件SHA和原保存/导入钟见 `account_and_formal_freezes.json`。本轮只用JSON/哈希独立校验全链、nativeState字符串hash及缓存一致性，没有调用账户引擎、CLI、restore/init、observe或撤单。

账户内calendar仍标记 `BOOTSTRAP_ONLY_NOT_TRADING_AUTHORITY`，仅有初始化两日，不能据此认定真实交易日历已获完整认证。执行证据另引用实际既有243交易日日历回执。无持仓不意味着公司行动接口已修复。

迁移时逐字节复制并核hash，保留journal全部事件及原始plan_sources，不重建空账户、不重置起点、不把实验成交导入。writer.lock的存在不等于活跃writer；内核锁与文件内容不同，不能通过删除锁文件抢写。目标启用前必须保持单一正式writer，原主机继续保持暂停。

## 3. 全部本岗位原冻结及执行终态

| 正式计划 | 精确意图与终态 |
| --- | --- |
| `principal_20261022_preopen_p126_v1` | 原盘前空orders；只冻结研究，不从text生成单。归档SHA `de564fc9baa35b7919c94bb5217c375b5f00e3e0eacbf5114c6796b4cf26258e` |
| `principal_20261022_p150_robot_probe_v1` | 688017，400股，限267，接受last[264,267]，10:35期限。新源last263.56；未stage。SHA `0f9060eb8872d41aa5f8b98de562f7411f93e3ca356ed7092d1aece642c60417` |
| `principal_20261022_p153_robot_repair_v1` | 688017，400股，限267，接受last[265,267]，11:29期限。新源264.83；未stage。SHA `08ce469daa3a01f6d237eff9cdbd5658ff87fa4808429c025f678608b6854f5c` |
| `principal_20261022_p157_liya_acceptance_v1` | 300296，16,000股，限6.25，13:01起接单、13:15期限。P158新源6.40超上界；未stage。SHA `46d392265a5aae1236c2423879c84f89662c40e16fe17d7fdc2fdaf0806f9c20` |
| `principal_20261022_p161_dapu_acceptance_v1` | 301666，300股，限350，last≥340，无last上限，14:30期限。唯一stage后取消，0成交。SHA `1124fad0a58896139628adc901decd35b259442dafeedfe6f3a9ad2d47a4cf41` |

五份负责人原件与账户归档已逐对核同。源路径、精确期限/订单、原decisionSavedAt和importedAt以机器清单为准；不能用迁移钟替代原决定钟。全部期限已过，暂停期间或迁移后均不复活。

P161于14:16:25.565891 stage，预留105032.55，其中32.55是费用估计，实际费用0。三次observe均NO_FILL：首轮分钟HTTP200后body读取超时，无原实体；后二轮分钟close371.50/368分别与异步Sina last371/367不等，被源v2门槛拒绝。14:30:08.793027取消全余量、释放全预留。不能据此补成交，不能断言期间市场从未触350。

另有5个隔离run、6条DECISION_FROZEN，原审计序号/hash/逻辑钟/实际钟/内容登记于 `isolated_runs_and_freezes.json`。其中旧schema1与后续schema2分别保留；曾有两股开发5批段夹带全日对账布尔值，已关闭保留，之后另建剔除字段的新绑定段；不覆盖历史。隔离合成两日2成交/费用10.52/净损12.52是人工机制结果。已见九股2,160根分钟与两股480根段都不是盲测或正式账户收益。

主管持有的P151/P155排名、独立/JJ冻结及研究员更早历史冻结由其各自清单交接；本岗位不重新冻结/重新评分，也不声称上述11项覆盖全项目所有研究冻结。

## 4. 源码、测试、回执与依赖

正式源码共12个 `.py`，位于 `src/paperlab/`：

- `native.py`：RQAlpha账务，进程全局Environment，多个book只能顺序激活。
- `storage.py`：权威账本hash链、不可变计划、意图/预留、到期取消、内核锁、原生状态。
- `replay.py`：分批释放、冻结/订单、后续完整bar撮合、成本与schema2续跑。
- `forward.py`：一次有限执行观测；真实原件、时钟、资格、完整bar与账户接线。
- `source_contracts.py`：源v2、固定SDK/Sina第一方脚本hash、原HTTP实体/请求绑定、组合盘口。
- `market_rules.py`：普通主板/科创/创业板限价规则。
- `listing_evidence.py`：SSE上市日PDF、SZSE上市公告和新上市月表的限定原件适配。
- `capture.py`：至多3个既有匿名源请求的单次采集；不写账户；当前暂停不得调用。
- `adapter.py`、`source_evidence.py`：既有分钟与回执资料接入；含E盘固定路径。
- `cli.py`、`__init__.py`：入口与包。

工程根README有分批新增描述，其中源v2关于异步last相等、P157/P161“仅准备”等叙述保留了当批状态；当前结论须依开发笔记和P161/P162/P163终态，不据旧段落继续操作。

8个测试文件静态共77个test方法。7份已保存Windows批次结果分别为34、8、5、8、8、8、6项通过；这些检查发生于不同改动时点，不等于当前全套重跑。P162另4项纯函数反例保存在原P162目录。`test_evidence_inventory.json`留路径/hash/统计，本轮未执行测试或实验。测试依赖原件和固定脚本，脱离外部证据目录可能失败，不能删断言掩盖缺原件。

关键回执根：

| 阶段 | 原件/回执目录（均在E盘） |
| --- | --- |
| 首批至科创及P143 | `E:/Xuntian/Research/2026-10-22_千万模拟账户与无前视回放/`，04—09等原回执、交易机制原件 |
| P150 | `…/2026-10-19_夜间全市场剧本研究/150_0940市场复核与新模拟计划/验证员新计划回执/` |
| P151 | `…/151_新旧JJ同输入前瞻与当前反馈/上市资格缺口修复/` |
| P153 | `…/153_午前修复与买方变化/模拟实操回执/` |
| P157/P158 | `…/157_午后执行前推演与来源学习/模拟执行准备/`；`…/158_午后第一反应与模拟执行/实际模拟执行/` |
| P161准备/执行 | `…/161_午后路径与存储业务核对/模拟执行准备/`；同P161的`实际模拟执行/` |
| P162 | `…/162_反弹扩散与限价机会成本/执行源契约离线诊断/` |
| P163 | `…/163_尾盘检验与来源补课/分钟源契约取证/` |

完整绝对路径/字节数/SHA在 `artifact_inventory.json`。`external_reference_graph.json`追踪已扫描JSON的精确文件值引用；Markdown内联路径与代码常量另列，不能把零缺失解释为任何任意运行入口的全部依赖均闭合。P162误目录里早期两份JSON副本保留，正确终态目录如上；不为迁移清理旧材料。

本机Python **3.12.14**，RQAlpha **6.4.2**，pypdf **6.10.0**，NumPy **2.3.5**，pandas **3.0.1**，h5py **3.16.0**。`.venv/pyvenv.cfg`启用`include-system-site-packages=true`，继承Codex捆绑Python依赖，共观察到85个distribution；不是自足可搬运venv。`rqdatac`未安装，当前最小账务不以它作为数据服务。

`runtime_inventory.json`保存实际分发元数据和来源位置。`requirements-observed-windows.txt`是Windows观察清单，包含继承的PDF等额外库；不能当Linux锁文件。`requirements-direct-candidate.txt`只列当前直接第三方依赖，目标端传递依赖/轮子/构建尚未验证。NumPy/pandas/h5py/hdf5plugin/rqrisk等须重新取得适配目标平台的发行物，不能复制Windows `.pyd/.dll`。

保留 `vendor/rqalpha-6.4.2.tar.gz`、`vendor/RQAlpha_LICENSE`、来源回执及所有修改前快照。sdist SHA为`deb2fda12e36d3ea04ad0abea1b2306857e897515d496f67c6d18e760da064b9`。官方HEAD、annotated tag与PyPI sdist是不同证据，未做逐文件等价认证，迁移不顺便升级/改许可。本项目现存个人非商业用途边界和许可原文继续随原件保留。

## 5. 已知缺陷与尚未完成的契约

**未修的正式缺陷：源v2要求异步`current.close == bar.close`。** P162已证明不等不能诊断复权错误，相等也不足认证OHLC；这个检查会把正常时序变化误拒。P162只是离线诊断，未应用补丁；P163取证仍缺端点契约。不能放宽为容差、加known开关或为了补成交删掉门槛。

固定SDK版本为`zzquant/zzshare@0571b8024f097e7932ecbaa95fba9662fca35db3`。daily有0/1/2定义，`stk_mins`只透传kwargs。分钟专段明确vol=股、amount=元；OHLC原价保证、价格单位、时间标签/完成语义仍不充分。最少还需源方对 `/v3/market/kline/minute/{code}` 明确三组原文及适用服务版本/生效期：

1. candle_mode=0是否返回不复权OHLC，默认/合法模式及价格量额单位。
2. trade_time时区及确切起止区间，午休/尾段如何计。
3. 当前/未来尾格含义，何时最终完成，是否修订及源水位。

P163四个新官方资源额度已用完，原文URL/版本/hash均存原P163；主页未列OpenAPI入口，不猜路径、不重抓相同commit。未来尾格确在原HTTP实体，本地未生成；具体原因未获官方解释。现有扶摇历史仅1d/1w/1mo，已核新浪当前盘口不等于同完成分钟原价OHLC；没有本轮认证可立即替换的分钟执行源。暂停期间不继续这一取证任务。

其他边界：没有真实前瞻合格bar成交；日线次日开盘、部分成交、真实排队、北交所、竞价/盘后、市价/风险/退市/IPO前五日等未实现。复杂公司行动未支持，除权接口曾schema错误；跨日旧库存缺合格事件资料时不能日切。官方上市日补证只是历史上市日，不代替当前状态。120秒时效、请求取得差≤10秒等是当前锁定模拟规则。日志能发现本机不一致，不能防有权限者整体重写，也不是独立时间公证。

成本保持5bps不利tick、共享bar量1%、全额成交无部分、佣金万3最低5元（全佣假设）、双向过户费0.01‰、卖出印花税按2023-08-28切换。费用仅支持已核2022-07-01以后的沪深普通A股。T+1、整手/价格带/笼子/源门槛均不因迁移改变。

## 6. Windows→Linux：已见障碍与未测项

| 项目 | 代码/本地实证 | 目标端必须验收 |
| --- | --- | --- |
| 启动器/venv | run.ps1固定`.venv\\Scripts\\python.exe`，当前venv指向C盘Codex运行时 | 新建目标Python环境；改用目标解释器入口，不能原封搬venv |
| 绝对路径 | adapter.py:9、source_evidence.py:14及原件/计划/fixture JSON含E:路径 | 单独路径解析层和完整映射；**不改写被hash绑定的原JSON/journal/native原串** |
| 文件锁 | storage.py:52—68分nt/msvcrt和POSIX/fcntl | Linux锁忙、异常退出释放、单writer及目标文件系统语义；仅有分支代码不是已测兼容 |
| 原子写入 | os.fsync+os.replace；hash链每事件持久保存 | 目标文件系统/容器卷权限、rename和崩溃边界；不能假定网络盘与本地盘等价 |
| 依赖与原生状态 | 精确检查rqalpha版本，使用内部账务API；Windows已恢复过状态 | Linux发行物、导入、原状态读回、T+1及费用隔离回归 |
| 编码/字节 | UTF-8/GB18030、原始bin/PDF/gzip、中文文件名 | Git/打包禁止原件自动换行转换；原实体按byte保留，文件名大小写/Unicode核对 |
| 时间 | 内部固定UTC+08；bar和源时钟不能替换为采集钟 | 目标主机时钟/时区和显式偏移；不要把UTC标签误当+08 |
| 并发 | RQAlpha Environment是进程全局单例 | 每次顺序激活book，唯一账户单writer；聊天独立不等于可多writer |
| 外部能力 | API/浏览器/账号绑定由Codex宿主提供；本岗位只读其既有回执 | 目标逐项绑定与权限验收；代码进Git不自动迁移登录态/连接器 |

Linux尚未实际运行，目标主机也未由本岗位访问。不要把这些代码审查结论标作跨平台通过。Windows绝对路径在Linux的`Path`语义不同，仅创建名为`E:`的目录或替换字符串不能当已完成适配。现阶段也没有授权本岗位修改正式引擎进行端口移植。

## 7. 凭据位置

只登记已确认的配置位置 `C:/Users/17835/.codex/config.toml`；本轮未读取或复制其内容。PaperTradingLab当前匿名capture不含本地secret配置；连接器账号凭据由应用管理。`credential_locations.json`列位置与未核边界，不包含值。不能把旧凭据、登录态、`.codex`运行目录或系统site-packages整体提交到仓库；其他API具体配置由对应岗位交接，不能猜造路径。

## 8. 启动、验收及暂停期间允许的步骤

本岗位本轮只完成清点/哈希与文档，下面是接班步骤，**没有执行这些目标端命令**。Owner当前暂停要求持续有效；任何实验、行情或订单须待主管按Owner最新范围恢复，不能因读到启动说明自动执行。

1. 阅读本README、原开发笔记和P161/P162/P163终态。核源聊天ID、角色、云仓库remote/branch/commit及目标主机，记录实际结果。只改名/复制提示词不算身份验收。
2. 依artifact清单复制源码、数据、vendor许可/源包及外部原件，原机保持；不用`.venv`。对journal/plan/原实体实行byte-preserving传输，Git属性须禁自动换行转换。由主管选择实际目录并登记原Windows→目标路径映射。
3. 先用本交接内的独立只读工具校验账户副本（只依赖Python标准库，不导入RQAlpha）：

   ```bash
   python3 role_handoffs/verifier/verify_account_readonly.py \
     --account-dir /实际目标/PaperTradingLab/data/accounts/paper_cny_10000000_v1 \
     --baseline role_handoffs/verifier/account_and_formal_freezes.json
   ```

   应返回13事件、固定tip、8文件hash与五份plan归档一致、缓存等于末payload、1000万/NAV1/零持仓成交费用预留/1取消单。失败保持只读，保留原件，不截尾、不重建空账户。
4. 目标依赖安装、路径解析适配和启动器改造要在隔离代码副本进行。保持RQAlpha6.4.2及既有许可/成本/时序规则；生成目标平台安装记录和锁清单。原账本的字段/原件hash不修改。本文两个requirements文件均不宣称可直接形成已验收Linux环境。
5. 主管允许恢复迁移验收后，先在目标副本运行导入与原生状态只读恢复，再在**隔离临时账户**做锁/异常退出、T+1、同ID幂等、费用、序列恢复/哈希损坏拒绝、三板块机制和原件绑定测试。已有测试预定入口（先完成路径/fixture依赖）：

   ```bash
   # 在目标PaperTradingLab隔离副本根；此命令尚未运行。
   PYTHONPATH="$PWD/src:$PWD/tests" python -m unittest discover -s tests -p 'test*.py'
   ```

   目标状态入口可用`PYTHONPATH="$PWD/src" python -m paperlab.cli status`；它会写`data/status_latest.json`但不应写账户journal，仍需前后hash验证。不能用`init-account`代替恢复验收。check/synthetic/diagnostic/resume会写报告/实验；freeze/stage/observe/cancel可写正式journal；capture会请求行情；暂停期间均不调用。
6. 新聊天身份验收应在独立目标聊天完成：返回其实际threadId/host/cwd、角色verifier、原threadId、实际Git remote/commit、README和源码hash、固定账户tip/统计及挑战串`verifier-migration-20261022-01a15f8b`。主管通过目标聊天read_thread及目标文件核对，目标ID须与主管、研究员不同，并确认只是读文件没有账户变更。模板 `destination_identity_challenge.json` 不是已执行回执。
7. 将Linux/Windows实际结果分别落盘；只有目标身份、文件、依赖/锁/原生恢复均通过才可称迁移验收完成。之后仍保留P161取消、未完成分钟契约及旧冻结，不能自动开单、恢复报价或重跑旧研究。当前唯一正式writer的切换须由主管明确记录。

## 9. 交付清单与本轮验证

- `handoff_manifest.json`：主机器清单，索引其他文件、角色边界、冻结终态和未完成项。
- `artifact_inventory.json` / `external_reference_graph.json`：原件路径/大小/hash与引用图。
- `account_and_formal_freezes.json` / `isolated_runs_and_freezes.json`：正式与隔离冻结分别登记。
- `runtime_inventory.json` / `code_platform_inventory.json` / 两份requirements：本机实际依赖与静态平台障碍。
- `test_evidence_inventory.json`：已有测试证据，不是本轮重跑。
- `original_chat_registry.json` / `credential_locations.json`：原聊天/关联和配置位置，不输出凭据值。
- `verify_account_readonly.py`：目标副本的标准库只读校验入口。
- `destination_identity_challenge.json`：尚未执行的目标独立聊天验收模板。
- `handoff_validation.json` / `handoff_file_checksums.json`：本轮统计及交接文件自身hash。
- `build_inventory.py`：仅Windows原现场重建清单的只读脚本，会更新本交接目录，不操作账户；不要当Linux启动器或定时任务。

本轮0行情/0实验/0测试执行/0账户变更；已完成全账本纯JSON链校验、五对原计划/归档核同和文件清点。正式账户8文件及正式12源码须与P163完成指纹相同，最终核对写入 `handoff_validation.json`。交接不修改JJ、固定基线、账户机制、收费模型或调度；不恢复Opptrix或Hermes。
