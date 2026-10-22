"""Assemble analyst handoff from existing inventory and exact stop metadata."""
import json,sqlite3,sys,platform,datetime,collections,hashlib,os
from pathlib import Path
T=Path(__file__).resolve().parent
R=Path(r'E:\Xuntian\Research\2026-10-21_主动学习\接班_111913_连续承接')
H=Path(r'E:\Xuntian\Research\2026-10-19_J全历史重学')
K=Path(r'E:\Xuntian\Knowledge\J认知笔记')
O=Path(r'E:\Xuntian\Research\2026-10-21_历史学习换窗交接_111020')
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(n,d):(T/n).write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def jl(n,rows):
    with (T/n).open('w',encoding='utf-8',newline='\n') as f:
        for d in rows:f.write(json.dumps(d,ensure_ascii=False,separators=(',',':'))+'\n')
state=read(R/'接班运行.json');stats=read(T/'inventory_statistics.json');seed=read(T/'manifest_seed.json')
files=[json.loads(x) for x in (T/'files.jsonl').read_text(encoding='utf-8').splitlines()]
fmap={os.path.normcase(d['path']):d for d in files}
def evidence(*paths):return [{'path':str(p),'fresh_sha256':fmap.get(os.path.normcase(str(p)),{}).get('fresh_sha256')} for p in paths]
tasks=[]
def task(i,title,status,original_window,next_action,paths,**kw):
    tasks.append({'id':i,'title':title,'status':status,'original_window_or_due':original_window,
     'next_exact_action_or_key':next_action,'evidence':evidence(*paths),'migration_rescores_or_resets_due':False,**kw})
task('HISTORY','全历史重学','PAUSED_FOR_MIGRATION','沿逐日原顺序；迁移指令暂停，不新增期限',
 {'batch':'H978','prepared':False,**state['nextMetadataOnly'],'requires':'迁移负责人明确恢复后再派，当前不准备正文'},
 [R/'接班运行.json',K/'99_接续/当前任务.md',H/'历史重学索引.sqlite'],
 completed_local_parent_reads=59834,local_canonical_parent_denominator=98913,current_chat_added=22548,current_chat_batches=325,
 ordering=['day','sourceTime','gid','seq','id'],read_identity=['gid','id'],unread_today_remaining=474)
task('H977','最后已完成有限批次','DONE_ACTUAL_READING_AND_LOCAL_CLOSURE','2026-09-10 offset960,count240；至源15:00:58',
 '保持DONE；下一源15:01:06，H978未准备',[R/'H977_自己的理解.md',R/'H977读后_JJ推演.md',R/'H977_下一未读窗口_独立条件.md',R/'H977_交付闭合.json',R/'H977_来源媒体与缺口.json',R/'H977_交付可读性与指针核对.json',H/'H977_实际学习回执.json'],
 closed_at='2026-10-22T15:20:13.317102+08:00',blind=False,not_prediction_validation=True)
task('SUCCESSION','原窗口H652到本聊天H653接班','DONE_ACCEPTANCE_VERIFIED','2026-10-21T11:19:13.095133+08:00',
 '保留旧readSession，不冒名重跑；本聊天身份见接班运行.json',
 [O/'完整工作交接_原窗口停止.md',O/'交接元数据.json',Path(r'E:\Xuntian\Research\2026-10-21_历史研究接班\正式接收回执.json')],
 predecessor_total=37286,predecessor_frozen_files=81)
old9=[
 ('普联','原应用主核心，原期限未满足/主选未领先不能由后来回流洗掉；8/14 09:46反证与撤回保留'),
 ('传智','强脉冲后回吐；8/17午间转红、8/21弱均保留，不拿其强替普联算赢'),
 ('泛微','原同伴及8/14备选，未证相对更优；主选失效不自动递补'),
 ('榕基','覆盖较弱、后来被顶/局部修复；缺图不是0分，不删除'),
 ('风华','13:13均价附近反馈与8/17滞涨/此前冲高回吐并存，不扩成MLCC全体成功'),
 ('景旺','8/13升主、8/17板块强它弱、8/24新备观察各守原窗；缺精价不借同板块赢家'),
 ('宝鼎','先弱/反包/滞涨及8/21老载体语境保留，不换新票洗表现'),
 ('金一','后来2.79/+7.72正反馈不等原账户持有盈利'),
 ('恒银','与金一分别核成本/分化/炸板，不借另一只上涨算赢')]
for n,lim in old9:
    task('ORIGINAL9_'+n,'8/12原九对象：'+n,'ORIGINAL_FAILURES_AND_MIXED_FEEDBACK_PRESERVED',
     '8/12自身原冻结；各子命题原期限在原稿，未精确抽取字段，不顺延',
     '按frozen_artifacts.jsonl定位原稿及K/05_待验证；迁移期间不补价/判胜',
     [O/'完整工作交接_原窗口停止.md'],source_lines=[211,235],limitation=lim,not_J_fixed_pool=True,not_current_account=True)
for i,win,pair,lim in [
 ('AUG13','8/13原窗','主景旺/备北大医药/次级冀衡002742','不能用誉衡4.98或软件表补冀衡缺价'),
 ('AUG14','8/14原窗','主普联/备泛微','错序与09:46反证、撤回保留'),
 ('AUG17','8/17原窗','主景旺/备麦格米特','不是后来天孚；板块强它弱不删'),
 ('AUG24','8/24前新窗','主剑桥603083/备景旺603228','国星为后来条件观察；不回改8/17')]:
    task(i,pair,'FROZEN_COMPARISON_FEEDBACK_PARTIAL',win,'原稿与同窗新反馈对读，不按后来赢家更换主备',[O/'完整工作交接_原窗口停止.md'],limitation=lim,source_lines=[228,235])
for i,n,w,res,lim in [
 ('LATE1330','三股13时30至14时00_迟到主备价格反馈.md','2026-08-28 13:30—14:00',
  {'independent_main':'银之杰31.81→31.91','backup':'太平洋3.59→3.58','JJ_main':'曼卡龙13.82→13.73','independent_main_minus_backup_pp':0.59291808,'JJ_main_minus_backup_pp':-0.37267857},
  '93原始行迟到阅读；非盲；单位/复权/分钟标签未核；非账户收益'),
 ('LATE_AGRI','农业三股14时至15时_迟到价格与路径反馈.md','2026-08-28 14:00—14:30及14:30—15:00',
  {'JJ1400_main_minus_backup_pp':-3.089862,'independent1430_main_minus_backup_pp':0.0,'JJ1430_main_minus_backup_pp':1.960784},
  '原主备不换；路径炸板、图与1分钟标签冲突、0量行保留，不补fill'),
 ('LATE1400','原14点独立红银主备_迟到价格闭合.md','2026-08-28 14:00—14:30',
  {'main':'红四方31.60→31.62','backup':'银之杰31.91→32.04','main_minus_backup_pp':-0.3441046614},
  '价格切片迟到闭合2026-10-21T16:52:59；银全天240原始响应仍远端，本地仅31行切片；0新GET')]:
    task(i,'原窗迟到补价：'+i,'DONE_LOCAL_PRICE_SLICE_COMPARISON_WITH_LIMITS',w,'保留迟到身份及原主备，远端完整响应未交齐仍是缺口',[R/n],price_scenario_results=res,limitation=lim,not_account_returns=True)
task('MEDIA','图像/动画/音视频本轮学习','PARTIAL_WITH_REAL_GAPS','原批次各自sourceTime，不以迁移日期重置',
 {'static_container_count':1545,'animation_not_fully_viewed':105,'H977_MD5_mismatch_seqs':[34903,34944,34969,34970,34976],
 'metadata_references':'media_bindings.jsonl；导出重叠和elements/resources重复不可当学习样本'},
 [H/'实际已看媒体_跨窗去重合并_H977.json',R/'H977_来源媒体与缺口.json'],original_audio_listened=0,old_sequence_slots=286,old_slots_not_proven_server_missing=True)
task('TRANSCRIPTS','11份机器转写与原音','PARTIAL_3_OF_11_TEXT_AUDIO_0','各文件原分段/停止点保留',
 '按transcripts_status.json原状态续接；8份PENDING；用户静音要求继续保留',
 [H/'录音转写本轮清单.json'],text_read=3,total=11,audio_listened=0,metadata_inventory_not_learning=True)
task('WECHAT26663','8/23 J26663公众号正文','BLOCKED_SITE_POLICY_BODY_UNREAD','原源8/23',
 '保留访问回执；不换通道绕过策略，不猜正文',[R.parent/'0637_指数节奏与载体承接/H645_公众号原页访问回执.json',O/'完整工作交接_原窗口停止.md'],source_lines=[299,302])
task('VIDEO','B站原始力量等未播放视频','PENDING_NOT_WATCHED','原链接/原队列，不增新到期',
 '原b23.tv/XOnfKLC及K/99_接续/学习队列；静音可确认后才允许后续按授权学习',
 [O/'完整工作交接_原窗口停止.md',K/'99_接续/学习队列.md'])
task('OLD_QUEUES','L13/L14及旧待验证/来源队列','PRESERVED_PENDING_NOT_CLEARED','原source/READY/PENDING与原到期以各文件为准',
 'pending_work_indexes.jsonl逐文件定位；不把旧DONE算本轮完成',
 [K/'99_接续/学习队列.md',K/'99_接续/主动学习.md',O/'全部待验证文档_路径与SHA256.json'])
task('JJ','历史JJ研究方法与独立推演','HISTORICAL_METHOD_AND_FROZEN_OUTPUTS_PRESERVED','各冻结保存时间和源截止各守原窗',
 '隔离JJ1.2.11路径/hash见technical_handoff.json，当前部署版本不加载/替换',
 [R/'接班运行.json',R/'H977读后_JJ推演.md',R/'H977_下一未读窗口_独立条件.md'],blind=False,exposure_as_recorded=state.get('exposure'),installed_or_deployed=False)
task('QUANT','Kronos/KiT v1/v2冻结实验','INHERITED_FROZEN_LOCAL_MATERIALS_NOT_NEW_VALIDATION','原冻结协议/样本/时钟，不能换分母',
 '接收本地实验目录并由量化角色接续远端16条完整路径与GPU单进程；本分支不启动推理',
 [K/'07_模型对照/00_入口.md'],observed='3 origins探索；本地540评分/1440预测汇总；完整16路径远端，未做完整本地复算',
 failures=['五日误差未超过价格常数基线','601898反向警告','000678误杀上涨','603488方向对但幅度差'],
 not_account_execution=True,incremental_prediction_value_unproved=True)
task('SHARED_RUNTIME','实时行情/新闻/QQ/Hub模拟账户/automation-2','OTHER_ROLE_STATUS_NOT_REVERIFIED_HERE','原09:40/14:40/20:40及原到期；其他学习约定以根角色最新授权为准',
 '由第一任指挥官和验证员接续；不由本清单新增行情/交易/调度；当前8711/8721/GPU状态未知',
 [O/'完整工作交接_原窗口停止.md'],source_lines=[356,391],not_real_brokerage_authorization=True)
task('RETIRED','Opptrix与Hermes','RETIRED_DO_NOT_RESTORE','2026-10-19 Owner覆盖旧恢复条款',
 '原历史文件保留，禁止设为迁移/学习依赖',[O/'完整工作交接_原窗口停止.md'])
task('CLOUD','XUNTIAN/耀世云仓库与三角色独立聊天','LOCAL_ANALYST_MANIFEST_DONE_REMOTE_NOT_PERFORMED','本次迁移指令，根角色统一安排',
 '把本目录交第一任指挥官核并传；本分支未验证仓库URL、未上传、未创建云聊天',
 [T/'manifest_seed.json'],authority='SUPERVISOR_CONVEYED_OWNER_DIRECTIVE_NOT_OWNER_VERBATIM')
jl('tasks.jsonl',tasks)
pending=[d for d in files if d['exists'] and str(K/'05_待验证') in d['path'] and Path(d['path']).suffix.lower()=='.md']
jl('pending_work_indexes.jsonl',[{'path':d['path'],'fresh_sha256':d.get('fresh_sha256'),'state':'SOURCE_CONTAINS_ORIGINAL_PENDING_AND_APPEND_ONLY_FEEDBACK_NO_MIGRATION_RESCORE','next_exact_key':{'file':d['path'],'read_after_resume':'从原文最新追加与原子命题的原期限接续，不仅看开头状态'}} for d in pending])
con=sqlite3.connect('file:'+(H/'历史重学索引.sqlite').as_posix()+'?mode=ro',uri=True)
schema=[{'type':d[0],'name':d[1],'sql':d[2]} for d in con.execute("select type,name,sql from sqlite_master where type in ('table','index') order by type,name")]
quick=con.execute('pragma quick_check').fetchall()
helpers=[{'path':d['path'],'fresh_sha256':d.get('fresh_sha256')} for d in files if Path(d['path']).suffix=='.py' and str(R) in d['path']]
latest_helpers=[d for d in helpers if 'H977' in Path(d['path']).name]
tech={'python_executable_observed':sys.executable,'python_version':platform.python_version(),'sqlite_library_version':sqlite3.sqlite_version,
 'database_path':str(H/'历史重学索引.sqlite'),'read_only_connection_used':True,'journal_mode_observed':con.execute('pragma journal_mode').fetchone()[0],
 'quick_check':quick,'sidecars_present':[str(p) for p in H.glob('历史重学索引.sqlite-*')],
 'schema':schema,'identity':{'J_uid':'u_y3zSTwG2cZaAx40SC9cebg','J_uin':'2694425569','canonical_parent_key':['gid','id'],'ids_preserve_as':'TEXT_STRINGS_AVOID_JS_2_POW_53_PRECISION_LOSS'},
 'canonical_source_locator':{'table':'messages','fields':['path','ordinal','gid','id','textHash'],'json_binding':'messages[ordinal]，必须核id与源SHA；seq单独不唯一'},
 'time_convention':'sources UTC Z；本地+08；图时钟/消息时钟/分钟标签分开；不改写原时钟',
 'read_session':state['readSession'],'historical_helper_inventory':helpers,'last_used_H977_helpers':latest_helpers,
 'helper_execution_while_paused':'DO_NOT_RUN_PREPARE_OR_REGISTER_OR_VIEW_MEDIA',
 'future_resume':'当前H977 helper为有限范围白名单，不可直接把batch改H978重跑。明确恢复后在新工作副本适配精确下一范围，保留当前哈希和原状态。',
 'source_path_roots':[{'original_prefix':str(p),'transfer_mapping':'UNASSIGNED_BY_ANALYST_PRESERVE_ORIGINAL_PATH_COLUMN'} for p in [Path(r'E:\Xuntian'),Path(r'D:\17835\Documents\证券比赛'),Path(r'C:\Users\17835\OneDrive\文档\QQChatExporter\exports')]],
 'cloud_path_adaptation':'Windows路径在Python、SQLite sources/messages、JSON与Markdown内均存在。迁移方先搬原字节并核SHA，再另存路径映射/适配副本；不得直接重写冻结原件或拿新路径哈希冒原哈希。',
 'isolated_JJ_path':r'E:\Xuntian\Research\2026-10-19_夜间全市场剧本研究\91_日本贸易与承接再选择\JJ研究新副本_1.2.11\jj-skill',
 'deployed_Skill_modified':False,'database_or_progress_modified':False,'paid_models_or_new_inference_called':False,
 'transport_credentials':'Not read, copied, printed or inventoried by this handoff. Root must use existing authorized connection.'}
write('technical_handoff.json',tech);con.close()
gaps={'file_reference_missing_count':stats['missing_file_references'],'missing_files_index':'files.jsonl filter exists=false',
 'media_reference_checks':stats['media_binding_checks'],'media_counts_are_references_not_unique_messages':True,
 'media_without_local_path_count':stats['media_without_local_path'],'large_files_not_fresh_hashed':stats['existing_files']-stats['fresh_sha256_files'],
 'full_server_history_complete':False,'local_corpus_only':98913,'static_views_not_full_media_complete':True,
 'known_learning_limits':{'static_container_views':1545,'full_animations_pending':105,'transcripts_text_read':3,'transcripts_total':11,'original_audio_listened':0,
  'old_sequence_slots_not_proven_server_missing':286,'H977_wrong_MD5_parent_seqs':[34903,34944,34969,34970,34976]},
 'source_aliases_and_variants':'源文件清单.json保留35同字节别名、历史56正文变体；实际分母以SQLite canonical messages为准，不相加成全服务器。',
 'archived_log_compressed_segment':'一个原始.jsonl.zst完整路径/字节数/哈希保留，当前Python无zstandard，未解压逐条索引，不安装新运行库。',
 'current_chat_log':'持续增长，thread_links.json记录截止字节与前缀SHA；最终尾部应由总迁移方在停窗时复核。',
 'price_limits':['银之杰全天240行HTTP响应仍远端，本地只保留31行切片','分钟单位/复权/时间标签定义未核，图时钟冲突和0量不删','所有涨跌比较是价格情景，不是账户收益'],
 'blocked_sources':['8/23公众号正文站点安全策略阻断，禁止绕过','原始力量等视频未看，不能用标题当内容'],
 'role_limits':['未上传XUNTIAN/耀世，云仓库URL未核','未创建三角色云聊天','实时账户、API健康、GPU执行状态本分支未核','本目录不包含其他角色全部源码/账本；共享依赖不等接管任务']}
write('gaps_and_limits.json',gaps)
manifest={'format_version':1,'role':'analyst','title':'预期研究分析员接续迁移交接','assembled_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
 'status':'LOCAL_READ_ONLY_HANDOFF_READY_LEARNING_PAUSED','authority_source':'manifest_seed.json','cloud_transfer_performed':False,'cloud_chats_created':False,
 'learning_stop':{'completed_batch':'H977','next_batch':'H978','next_prepared':False,'next_key':state['nextMetadataOnly'],
 'historical_total':59834,'local_denominator':98913,'day_prefix':1200,'day_total':1674,'remaining_day':474},
 'roles_and_original_chat_segments':'thread_links.json','statistics':stats,'task_count':len(tasks),
 'pending_claim_count':len(state.get('additionalPendingFutureExpectations',[]))+bool(state.get('latestPendingFutureExpectation')),
 'inventory_membership_and_hashes':'files.jsonl','canonical_original_sources':'sources.jsonl','media_bindings':'media_bindings.jsonl',
 'missing_local_media_paths':'media_without_local_path.jsonl','immutable_and_old_certificates':'frozen_artifacts.jsonl',
 'actual_read_batches':'completed_batches.jsonl','tasks':'tasks.jsonl','claims':'pending_claims.json',
 'pending_problem_indexes':'pending_work_indexes.jsonl','transcripts':'transcripts_status.json','technical_details':'technical_handoff.json',
 'original_task_verbatim_locators':'original_task_references.jsonl','agent_operation_locators':'agent_operation_references.jsonl',
 'directory_references':'directory_and_unresolved_references.jsonl','inventory_roots':'inventory_roots.json','limits':'gaps_and_limits.json',
 'validation':'validation.json','delivery_qa':'delivery_QA.json','delivery_checksums':'SHA256SUMS.json','readme':'README.md',
 'source_writes':0,'source_library_copies':0,'new_learning':0,'account_calls':0}
write('handoff_manifest.json',manifest)
root=str(T).replace('\\','/')
text=f"""# Analyst迁移交接

学习已按本次迁移指令暂停。H977已完成，H978未准备、未派读；本目录是本地只读清单，云端传输和三角色独立聊天由第一任指挥官统一安排，本分支尚未上传或创建聊天。

入口：[机器可读总清单]({root}/handoff_manifest.json)、[逐项任务]({root}/tasks.jsonl)、[校验结果]({root}/validation.json)、[缺口]({root}/gaps_and_limits.json)。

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

当前统计列{stats['files']}条不同物理路径，实际存在{stats['existing_files']}，缺失引用{stats['missing_file_references']}，存在文件约{stats['bytes_existing']/1e9:.3f} GB。重新计算SHA的{stats['fresh_sha256_files']}份，其余大文件仅旧哈希或stat，逐条明确。原始聊天5段另列thread_links.json，不混入以上研究文件字节总计；本目录只是路径/状态/哈希清单，未复制这些内容。

media_bindings.jsonl有{stats['media_binding_references']}条媒体引用，包含导出重叠及elements/resources重复，不能当独立样本；其中MD5不符{stats['media_binding_checks'].get('MD5_MISMATCH',0)}条引用、缺文件{stats['media_binding_checks'].get('MISSING_FILE',0)}条引用。没有localPath的{stats['media_without_local_path']}条另列，不能用文件名猜图。全量元数据扫描包含未读日期，不增加任何学习登记。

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
"""
(T/'README.md').write_text(text,encoding='utf-8')
print(json.dumps({'tasks':len(tasks),'pending_work_files':len(pending),'quick_check':quick,'H978':'NOT_PREPARED'},ensure_ascii=False))
