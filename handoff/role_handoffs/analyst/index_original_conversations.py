"""Index original task/conversation locations without copying or editing original content."""
import json,hashlib,datetime,io,importlib.util,collections,os
from pathlib import Path
T=Path(__file__).resolve().parent
C=Path(r'C:\Users\17835\.codex')
CURRENT='01a15c73-f03f-7533-a046-1164fe65b28e'
OLD='01a0a57e-f8e6-7540-ab03-88f2583bfdb6'
seed=json.loads((T/'manifest_seed.json').read_text(encoding='utf-8'))
paths=[p for p in (C/'sessions/2026/10/21').glob('*'+CURRENT+'*.jsonl')]
paths+=list((C/'archived_sessions').glob('*'+OLD+'*.jsonl*'))
def sha(p,limit=None):
    h=hashlib.sha256()
    with p.open('rb') as f:
        left=limit
        while left is None or left>0:
            c=f.read(1048576 if left is None else min(1048576,left))
            if not c:break
            h.update(c)
            if left is not None:left-=len(c)
    return h.hexdigest()
def out(n,d):(T/n).write_text(json.dumps(d,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
taskrefs=[];oprefs=[];logs=[]
ops=('spawn_agent','followup_task','send_message','create_thread','fork_thread','handoff_thread')
for p in sorted(paths):
    compressed=p.suffix=='.zst';volatile=CURRENT in p.name
    size=p.stat().st_size
    row={'path':str(p),'thread_id':CURRENT if volatile else OLD,'compressed':compressed,
         'volatile_active_log':volatile,'cutoff_bytes':size,'sha256_of_cutoff_bytes':sha(p,size),
         'sha256_scope':'BYTE_PREFIX_AT_SCAN_START' if volatile else 'WHOLE_COMPRESSED_FILE' if compressed else 'WHOLE_FILE',
         'event_type_counts':{},'canonical_task_refs':0,'agent_operation_refs':0,
         'raw_content_copied':False}
    if compressed and importlib.util.find_spec('zstandard') is None:
        row['index_state']='ORIGINAL_COMPRESSED_FILE_PRESERVED_MODULE_UNAVAILABLE_NOT_INDEXED'
        logs.append(row);continue
    raw=p.open('rb');stream=raw
    if compressed:
        import zstandard
        stream=io.BufferedReader(zstandard.ZstdDecompressor().stream_reader(raw))
    pos=0;line_no=0;count=collections.Counter();bad=0
    try:
        while True:
            if not compressed and pos>=size:break
            b=stream.readline()
            if not b:break
            start=pos;pos+=len(b);line_no+=1
            if not compressed and pos>size:break
            try:d=json.loads(b)
            except Exception:bad+=1;continue
            count[d.get('type','UNKNOWN')]+=1
            pay=d.get('payload',{})
            if d.get('type')=='session_meta':
                row['session_metadata_subset']={k:pay.get(k) for k in ('id','timestamp','cwd','originator','source','thread_source') if k in pay}
            if d.get('type')!='response_item':continue
            typ=pay.get('type')
            txt=None;kind=None;pointer=None
            if typ=='message' and pay.get('role')=='user':
                txt=json.dumps(pay.get('content',[]),ensure_ascii=False,separators=(',',':'))
                kind='CANONICAL_USER_MESSAGE';pointer='/payload/content'
            elif typ=='function_call_output' and '<codex_delegation>' in str(pay.get('output','')):
                txt=str(pay['output']);kind='SUPERVISOR_DELEGATION_NOT_OWNER_VERBATIM';pointer='/payload/output'
            loc={'original_path':str(p),'line_1based':line_no,'byte_offset':start,'byte_length':len(b),
                 'offset_scope':'DECOMPRESSED_STREAM' if compressed else 'ORIGINAL_FILE_BYTES',
                 'original_event_sha256':hashlib.sha256(b).hexdigest(),'timestamp':d.get('timestamp'),
                 'thread_id':row['thread_id']}
            if txt is not None:
                ref={**loc,'kind':kind,'json_pointer':pointer,'content_sha256':hashlib.sha256(txt.encode('utf-8')).hexdigest(),
                     'preservation':'ORIGINAL_VERBATIM_RETAINED_AT_LOCATOR_NO_REWRITE_OR_REDACTION'}
                if kind.startswith('SUPERVISOR'):
                    import re
                    m=re.search(r'<sender_thread_id>([^<]+)</sender_thread_id>',txt)
                    if m:ref['sender_thread_id']=m.group(1)
                taskrefs.append(ref);row['canonical_task_refs']+=1
            if typ in ('function_call','custom_tool_call'):
                name=str(pay.get('name',''));args=pay.get('arguments',pay.get('input',''))
                matched=[o for o in ops if o in name]
                if name in ('functions.exec','exec'):
                    matched=[o for o in ops if 'mcp__codex_app__'+o in str(args) or 'collaboration.'+o in str(args)]
                if matched:
                    safe={}
                    try:
                        ad=json.loads(args) if isinstance(args,str) else args
                        if isinstance(ad,dict):
                            safe={k:ad[k] for k in ('target','task_name','threadId','hostId','fork_turns','model','reasoning_effort') if k in ad}
                    except (ValueError,TypeError):pass
                    if name in ('functions.exec','exec'):
                        import re
                        targets=re.findall(r'(?:threadId|target)\s*:\s*["\x27]([A-Za-z0-9_./:-]{4,150})["\x27]',str(args))
                        if targets:safe['literal_target_candidates']=list(dict.fromkeys(targets))
                    oprefs.append({**loc,'tool_name':name,'operation_name_matches':matched,'json_pointer':'/payload/arguments' if 'arguments' in pay else '/payload/input',
                     'association_metadata_as_recorded':safe,'arguments_copied':False,'status':'CALL_REFERENCE_ONLY_NOT_PROOF_OF_SUCCESS_OR_HIERARCHY'})
                    row['agent_operation_refs']+=1
    finally:
        stream.close()
        if not raw.closed:raw.close()
    row.update(index_state='INDEXED_CANONICAL_RESPONSE_ITEMS',event_type_counts=dict(count),malformed_or_partial_lines=bad,
               indexed_stream_bytes=pos,original_size_after_scan=p.stat().st_size)
    logs.append(row)
for n,rows in [('original_task_references.jsonl',taskrefs),('agent_operation_references.jsonl',oprefs)]:
    with (T/n).open('w',encoding='utf-8',newline='\n') as f:
        for r in rows:f.write(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n')
out('thread_links.json',{'verified_app_metadata':seed['verified_thread_metadata'],
 'predecessor':seed['predecessor_thread'],'current_thread_id':CURRENT,
 'relationships':[{'from':OLD,'to':CURRENT,'relation':'H652_TO_H653_ANALYST_SUCCESSION_VERIFIED_BY_HANDOFF'},
  {'from':'01a1548d-9822-7e01-8860-c56df3551eb1','to':CURRENT,'relation':'SUPERVISOR_ASSIGNMENTS'},
  {'from':'01a15f8b-b0d9-7b70-a3b8-9844f42e2d53','to':CURRENT,'relation':'PEER_ROLE_NOT_CHILD'}],
 'raw_conversation_segments':logs,'original_task_reference_count':len(taskrefs),'agent_operation_reference_count':len(oprefs),
 'association_limits':['工具调用索引只覆盖所列原始段落和可见工具名/exec内显式调用；不据此推断全局不存在子代理。',
 '原文留在原始JSONL或压缩段落，清单逐条定位，不摘改、不脱敏重写。传输由根窗口按授权统一执行。',
 '调用记录不是成功回执；原工具参数可能包含上下文，索引不复制参数。',
 '当前聊天文件继续增长，截止字节以各段cutoff_bytes为准；最终停止后由总迁移方另核尾部。'],
 'created_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat()})
print(json.dumps({'segments':len(logs),'task_refs':len(taskrefs),'operation_refs':len(oprefs),
                  'states':dict(collections.Counter(d['index_state'] for d in logs))},ensure_ascii=False))
