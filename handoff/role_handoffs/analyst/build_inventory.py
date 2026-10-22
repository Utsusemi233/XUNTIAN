"""Read-only source inventory. Writes only alongside this script; never resumes learning."""
import os, sys, json, re, sqlite3, hashlib, datetime, collections, platform
from pathlib import Path
T=Path(__file__).resolve().parent
R=Path(r'E:\Xuntian\Research\2026-10-21_主动学习\接班_111913_连续承接')
H=Path(r'E:\Xuntian\Research\2026-10-19_J全历史重学')
K=Path(r'E:\Xuntian\Knowledge\J认知笔记')
OLD=Path(r'E:\Xuntian\Research\2026-10-21_历史学习换窗交接_111020')
RES=Path(r'C:\Users\17835\OneDrive\文档\QQChatExporter\exports\resources')
DB=H/'历史重学索引.sqlite'
NOW=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat()
def read(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
def write(n,d): (T/n).write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def lines(n,items):
    with (T/n).open('w',encoding='utf-8',newline='\n') as f:
        for d in items:f.write(json.dumps(d,ensure_ascii=False,separators=(',',':'))+'\n')
def digest(p,md5=False):
    a=hashlib.sha256();b=hashlib.md5() if md5 else None
    with Path(p).open('rb') as f:
        for c in iter(lambda:f.read(1024*1024),b''):
            a.update(c)
            if b:b.update(c)
    return a.hexdigest(),b.hexdigest() if b else None
state=read(R/'接班运行.json')
protected=[R/'接班运行.json',DB,K/'99_接续/当前任务.md',R/'H977_自己的理解.md',R/'H977读后_JJ推演.md',R/'H977_下一未读窗口_独立条件.md']
before={str(p):digest(p)[0] for p in protected}
con=sqlite3.connect('file:'+DB.as_posix()+'?mode=ro',uri=True)
con.row_factory=sqlite3.Row
totals={'canonical_parents':con.execute('select count(*) from messages').fetchone()[0],
        'actual_reads':con.execute('select count(*) from actual_reads').fetchone()[0],
        'current_session_reads':con.execute('select count(*) from actual_reads where readSession=?',(state['readSession'],)).fetchone()[0]}
nextrow=dict(con.execute('select m.* from messages m left join actual_reads a on m.gid=a.gid and m.id=a.id where a.id is null order by m.day,m.sourceTime,m.gid,m.seq,m.id limit 1').fetchone())
write('protected_before.json',{'created_at':NOW,'sha256':before,'totals':totals,'next_unread_metadata_only':nextrow})
files={};refs=[];frozen=[];hashcache={}
def add(p,scope,prior=None,force=False):
    p=Path(str(p));key=os.path.normcase(os.path.abspath(p))
    if not p.is_absolute():return
    if p.is_dir():
        refs.append({'path':str(p),'scope':scope,'kind':'DIRECTORY_REFERENCE_ONLY'});return
    d=files.setdefault(key,{'path':str(p),'scopes':set(),'prior_sha256':set(),'force_hash':False})
    d['scopes'].add(scope)
    if prior and re.fullmatch('[0-9a-fA-F]{64}',str(prior)):d['prior_sha256'].add(prior.lower())
    d['force_hash']|=force
def tree(root,scope):
    root=Path(root)
    if not root.exists():
        refs.append({'path':str(root),'scope':scope,'kind':'MISSING_ROOT'});return
    for base,dirs,names in os.walk(root,followlinks=False):
        keep=[]
        for d in dirs:
            p=Path(base)/d
            if p.is_symlink() or getattr(p.stat(),'st_file_attributes',0)&0x400:
                refs.append({'path':str(p),'scope':scope,'kind':'REPARSE_DIRECTORY_NOT_FOLLOWED'})
            else:keep.append(d)
        dirs[:]=keep
        for n in names:add(Path(base)/n,scope)
roots=[
 (H,'HISTORY_PACKETS_RECEIPTS_AND_SOURCE_INDEX'),
 (R.parent,'ANALYST_CURRENT_AND_PREDECESSOR_RESEARCH'),
 (R.parent.parent/'2026-10-20_主动学习','INHERITED_ANALYST_RESEARCH'),
 (R.parent.parent/'2026-10-21_历史研究接班','ACCEPTANCE_RECORDS'),
 (OLD,'PREDECESSOR_STOP_HANDOFF'),
 (K,'SHARED_KNOWLEDGE_DEPENDENCY_METADATA_ONLY'),
 (R.parent.parent/'2026-10-19_夜间全市场剧本研究/91_日本贸易与承接再选择/JJ研究新副本_1.2.11/jj-skill','ISOLATED_HISTORICAL_JJ_1_2_11'),
 (R.parent.parent/'2026-10-19_夜间全市场剧本研究/107_旧主备补价与资金表达','LATE_PRICE_SHARED_DEPENDENCY'),
 (R.parent.parent/'2026-10-19_夜间全市场剧本研究/09_量化排序的实际含义','QUANT_INTERPRETATION_DEPENDENCY'),
 (R.parent.parent/'2026-10-19_Kronos_KiT历史对照','FROZEN_MODEL_COMPARISON_DEPENDENCY'),
 (Path(r'D:\17835\Documents\证券比赛\J神认知链研究库\01_原始资料\02_语音原文件'),'INHERITED_ORIGINAL_LECTURE_MEDIA_METADATA_ONLY'),
 (Path(r'D:\17835\Documents\证券比赛\J神认知链研究库\01_原始资料\03_语音转写与行情验证'),'INHERITED_TRANSCRIPTS_AND_VALIDATION_DEPENDENCIES')]
for root,scope in roots:tree(root,scope)
authority=Path(r'D:\17835\Documents\证券比赛')
add(authority/'AGENTS.md','WORKSPACE_AUTHORITY',force=True)
add(authority/'J神认知链研究库/00_入口/README.md','RESEARCH_ENTRY',force=True)
for p in [Path(r'E:\Xuntian\QQGroupLearning\j_learning.py'),Path(r'E:\Xuntian\QQGroupLearning\J发言模块说明.md'),Path(r'C:\Users\17835\.codex\skills\investment-principal\SKILL.md')]:
    add(p,'SHARED_HELPER_OR_METHOD_REFERENCE_NOT_RUNTIME_DEPLOYMENT',force=True)
for n in ['用户对话原文_持续追加.md','助手核心回复_持续追加.md','用户交易范围与选股偏好.md']:
    add(authority/'J神认知链研究库/05_新版JSkill研究/2026-09-15_靳卫萍学习录音'/n,'SHARED_ORIGINAL_DIALOGUE_OR_PREFERENCE',force=True)
f81=read(OLD/'81份冻结判断_SHA256.json')
for p,sha in f81.items():
    add(p,'PREDECESSOR_81_FROZEN',sha,True)
    frozen.append({'path':p,'expected_sha256':sha,'certificate':str(OLD/'81份冻结判断_SHA256.json'),'baseline':'PREDECESSOR_81'})
def jsonrefs(x,certificate,jp=''):
    if isinstance(x,dict):
        for k,v in x.items():
            loc=jp+'/'+str(k).replace('~','~0').replace('/','~1')
            if re.match(r'^[A-Za-z]:[\\/]',str(k)) and isinstance(v,str) and re.fullmatch('[0-9a-fA-F]{64}',v):
                add(k,'CERTIFICATE_PATH_REFERENCE',v,True)
                if '/files/' in loc or 'oldAndNewFrozenDraftsUnchanged' in loc:
                    frozen.append({'path':k,'expected_sha256':v,'certificate':str(certificate),'json_pointer':loc,'baseline':'AS_RECORDED_CERTIFICATE_NOT_AUTOMATICALLY_IMMUTABLE'})
            jsonrefs(v,certificate,loc)
    elif isinstance(x,list):
        for i,v in enumerate(x):jsonrefs(v,certificate,jp+'/'+str(i))
    elif isinstance(x,str) and re.match(r'^[A-Za-z]:[\\/]',x) and '\n' not in x and len(x)<2000:
        add(x,'EXACT_JSON_PATH_REFERENCE')
for p in list(R.glob('*.json'))+list(OLD.glob('*.json'))+[H/'录音转写本轮清单.json',H/'源文件清单.json']:
    try:jsonrefs(read(p),p)
    except (ValueError,OSError):refs.append({'path':str(p),'kind':'JSON_REFERENCE_PARSE_FAILED'})
# Resolve absolute Markdown links only; do not interpret research bodies or run helpers.
mds=list(R.glob('*.md'))+[OLD/'完整工作交接_原窗口停止.md',K/'07_模型对照/00_入口.md']
transcripts=read(H/'录音转写本轮清单.json');mds += [Path(d['path']) for d in transcripts]
for p in mds:
    if not p.exists():continue
    for s in re.findall(r'\]\(<?([A-Za-z]:[\\/][^)\n]+)>?\)',p.read_text(encoding='utf-8-sig')):
        s=s.rstrip('>').split('#')[0]
        add(s,'ABSOLUTE_MARKDOWN_LINK_REFERENCE')
union=read(H/'实际已看媒体_跨窗去重合并_H977.json')
for d in union['images']:add(d['path'],'PREVIOUS_STATIC_VIEW_BYTE_CONTAINER',d.get('sha256'))
sources=[dict(d) for d in con.execute('select * from sources order by path')]
canonical={(d['path'],d['ordinal']):(d['gid'],d['id']) for d in con.execute('select path,ordinal,gid,id from messages')}
actual={(d[0],d[1]) for d in con.execute('select gid,id from actual_reads')}
bindings=[];no_local=[]
def mediawalk(x,jp,ctx):
    if isinstance(x,dict):
        typ=x.get('type')
        d=x.get('data',x)
        if isinstance(d,dict) and typ in ('image','voice','audio','video','file'):
            lp=d.get('localPath');url=d.get('url','')
            if not lp and isinstance(url,str) and url.startswith('resources/'):lp=url
            row={**ctx,'json_pointer':jp,'element_type':typ,'expected_md5':d.get('md5'),'declared_size':d.get('size')}
            if lp:
                p=Path(lp) if re.match(r'^[A-Za-z]:[\\/]',lp) else RES/str(lp).removeprefix('resources/').removeprefix('resources\\')
                row.update(local_path_as_recorded=lp,resolved_path=str(p))
                bindings.append(row);add(p,'ORIGINAL_MEDIA_REFERENCE')
            else:no_local.append(row)
        for k,v in x.items():mediawalk(v,jp+'/'+str(k).replace('~','~0').replace('/','~1'),ctx)
    elif isinstance(x,list):
        for i,v in enumerate(x):mediawalk(v,jp+'/'+str(i),ctx)
for s in sources:
    p=Path(s['path']);add(p,'CANONICAL_SOURCE_JSON',s['sha256'],True)
    if not p.is_file():s['fresh_verification']='MISSING';continue
    sh,_=digest(p);hashcache[os.path.normcase(str(p))]=(sh,None)
    s.update(fresh_sha256=sh,fresh_verification='MATCH' if sh==s['sha256'] else 'MISMATCH')
    d=read(p)
    for i,m in enumerate(d.get('messages',[])):
        key=canonical.get((str(p),i))
        ctx={'source_path':str(p),'ordinal':i,'message_id':str(m.get('id','')),'seq':m.get('seq'),
             'canonical_parent':key is not None,'canonical_gid':key[0] if key else None,
             'canonical_parent_previously_read':bool(key and key in actual)}
        mediawalk(m.get('content',{}),'/messages/'+str(i)+'/content',ctx)
lines('sources.jsonl',sources)
print('source_catalog_and_media_bindings',len(sources),len(bindings),flush=True)
file_rows=[]
for key,d in sorted(files.items()):
    p=Path(d['path']);row={k:v for k,v in d.items() if k not in ('force_hash',)}
    row['scopes']=sorted(row['scopes']);row['prior_sha256']=sorted(row['prior_sha256'])
    row['exists']=p.is_file()
    if p.is_file():
        st=p.stat();row.update(bytes=st.st_size,mtime_ns=st.st_mtime_ns)
        media='ORIGINAL_MEDIA_REFERENCE' in d['scopes'] or p.suffix.lower() in ('.jpg','.jpeg','.png','.gif','.webp','.mp3','.mp4','.m4a','.wav','.ogg','.silk','.amr')
        fresh=d['force_hash'] or st.st_size <= (2*1024*1024 if media else 8*1024*1024)
        if fresh:
            sha,md=digest(p,md5=media) if key not in hashcache or media else hashcache[key]
            row.update(fresh_sha256=sha,hash_status='FRESH_SHA256',fresh_md5=md)
            hashcache[key]=(sha,md)
            if d['prior_sha256']:row['fresh_matches_any_prior']=sha in d['prior_sha256']
        else:row['hash_status']='PRIOR_HASH_AND_STAT_ONLY' if d['prior_sha256'] else 'STAT_ONLY_LARGE_FILE'
        row['changed_during_read']=p.stat().st_size!=st.st_size or p.stat().st_mtime_ns!=st.st_mtime_ns
    else:row['hash_status']='MISSING_AS_REFERENCED'
    file_rows.append(row)
lines('files.jsonl',file_rows)
fmap={os.path.normcase(d['path']):d for d in file_rows}
for b in bindings:
    f=fmap.get(os.path.normcase(b['resolved_path']),{});b['exists']=f.get('exists',False)
    md=f.get('fresh_md5')
    b['binding_check']='MISSING_FILE' if not b['exists'] else ('MD5_MATCH' if md and b.get('expected_md5') and md.lower()==b['expected_md5'].lower() else 'MD5_MISMATCH' if md and b.get('expected_md5') else 'EXISTS_MD5_NOT_VERIFIED' if b.get('expected_md5') else 'EXISTS_NO_EXPECTED_MD5')
lines('media_bindings.jsonl',bindings);lines('media_without_local_path.jsonl',no_local)
seen=set();ff=[]
for d in frozen:
    k=(d['path'],d['expected_sha256'],d['certificate'])
    if k in seen:continue
    seen.add(k);f=fmap.get(os.path.normcase(d['path']),{})
    d.update(exists=f.get('exists',False),fresh_sha256=f.get('fresh_sha256'))
    d['check']='MISSING' if not d['exists'] else 'MATCH' if d['fresh_sha256']==d['expected_sha256'] else 'DIFFERS_FROM_OLD_CERTIFICATE'
    ff.append(d)
lines('frozen_artifacts.jsonl',ff)
batches=[]
for d in con.execute('select a.batch,a.readSession,count(*) parents,sum(m.isJ) canonicalJ,min(m.sourceTime) firstSourceTime,max(m.sourceTime) lastSourceTime,min(m.day) firstDay,max(m.day) lastDay from actual_reads a join messages m using(gid,id) group by a.batch,a.readSession order by min(m.sourceTime),a.batch'):
    row=dict(d);row['current_chat_session']=row['readSession']==state['readSession']
    row['notes']=[d[0] for d in con.execute('select distinct note from actual_reads where batch=? and readSession=?',(row['batch'],row['readSession']))]
    row['receipt_candidates']=[str(p) for p in (H/(row['batch']+'_实际学习回执.json'),) if p.exists()]
    row['status']='ACTUAL_READ_REGISTERED_NOT_PREDICTION_VALIDATION';batches.append(row)
lines('completed_batches.jsonl',batches)
lines('directory_and_unresolved_references.jsonl',list({(d['path'],d.get('kind'),d.get('scope')):d for d in refs}.values()))
write('transcripts_status.json',{'source':str(H/'录音转写本轮清单.json'),'entries_as_recorded':transcripts,'original_audio_listened':0,'migration_reading_claim':False})
write('pending_claims.json',{'source':str(R/'接班运行.json'),'state_sha256':before[str(R/'接班运行.json')],
 'latestPendingFutureExpectation':state.get('latestPendingFutureExpectation'),
 'additionalPendingFutureExpectations':state.get('additionalPendingFutureExpectations'),
 'expectationFeedbackAppendOnly':state.get('expectationFeedbackAppendOnly'),
 'rule':'原字段原状态保留；迟到反馈分别追加。原期限不顺延，费用不补造，不在迁移中重新判胜。'})
after={str(p):digest(p)[0] for p in protected}
stats={'files':len(file_rows),'existing_files':sum(d['exists'] for d in file_rows),'missing_file_references':sum(not d['exists'] for d in file_rows),
 'bytes_existing':sum(d.get('bytes',0) for d in file_rows),'fresh_sha256_files':sum('fresh_sha256' in d for d in file_rows),
 'changed_while_inventoried':sum(d.get('changed_during_read',False) for d in file_rows),
 'source_files':len(sources),'source_bytes':sum(d['bytes'] for d in sources),'source_hash_results':dict(collections.Counter(d['fresh_verification'] for d in sources)),
 'media_binding_references':len(bindings),'media_binding_checks':dict(collections.Counter(d['binding_check'] for d in bindings)),
 'media_without_local_path':len(no_local),'frozen_certificate_entries':len(ff),'frozen_certificate_checks':dict(collections.Counter(d['check'] for d in ff)),
 'predecessor_81_checks':dict(collections.Counter(d['check'] for d in ff if d['baseline']=='PREDECESSOR_81')),
 'completed_batch_session_groups':len(batches),'current_chat_batches':sum(d['current_chat_session'] for d in batches),**totals}
write('inventory_statistics.json',stats)
write('validation.json',{'created_at':NOW,'scope':'READ_ONLY_LOCAL_INVENTORY','protected_before':before,'protected_after':after,
 'all_six_protected_unchanged':before==after,'actual_reads_unchanged':con.execute('select count(*) from actual_reads').fetchone()[0]==totals['actual_reads'],
 'next_key_as_recorded':state['nextMetadataOnly'],'next_unread_db':nextrow,
 'H978_packet_paths_existing':[str(p) for root in (H,R) for p in root.glob('H978*')],
 'source_libraries_copied':False,'remote_upload_performed':False,'new_learning_performed':False,
 'original_files_written_by_this_script':False,'new_chats_created':False,
 'notes':['当前聊天JSONL仍增长，另记截止字节前缀；共享知识库文件只做元数据与哈希扫描。','媒体绑定含导出重叠及elements/resources重复引用，不是独立样本数。','旧证书哈希差异可能来自后来合法追加，不据此改写原件；详见每条原证书。']})
write('inventory_roots.json',{'created_at':NOW,'recursive_roots':[{'path':str(p),'scope':s} for p,s in roots],'metadata_scan_is_semantic_learning':False,
 'excluded':['整个.codex运行目录/凭据/缓存','整个QQ resources未引用文件','当前市场账户和服务配置','其他角色未引用完整研究根目录']})
print(json.dumps(stats,ensure_ascii=False),flush=True)
con.close()
