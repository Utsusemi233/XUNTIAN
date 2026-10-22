"""Verify only the new handoff artifacts and protected original stop; no learning."""
from pathlib import Path
import json,hashlib,sqlite3,re,datetime
T=Path(__file__).resolve().parent
def digest(p,limit=None):
    a=hashlib.sha256()
    with Path(p).open('rb') as f:
        left=limit
        while left is None or left>0:
            b=f.read(1048576 if left is None else min(1048576,left))
            if not b:break
            a.update(b)
            if left is not None:left-=len(b)
    return a.hexdigest()
def read(n):return json.loads((T/n).read_text(encoding='utf-8-sig'))
counts={};errors=[]
for p in T.iterdir():
    if p.suffix=='.json':
        try:json.loads(p.read_text(encoding='utf-8-sig'))
        except Exception as e:errors.append({'file':p.name,'error':str(e)})
    elif p.suffix=='.jsonl':
        count=0
        with p.open(encoding='utf-8') as f:
            for i,s in enumerate(f,1):
                try:json.loads(s);count+=1
                except Exception as e:errors.append({'file':p.name,'line':i,'error':str(e)})
        counts[p.name]=count
man=read('handoff_manifest.json');v=read('validation.json')
for field,value in man.items():
    if isinstance(value,str) and value.endswith(('.json','.jsonl','.md')) and not (T/value).exists():
        if value!='SHA256SUMS.json':errors.append({'missing_manifest_target':value})
protected={p:{'before':h,'now':digest(p),'same':digest(p)==h} for p,h in v['protected_before'].items()}
if not all(d['same'] for d in protected.values()):errors.append({'protected_changed':protected})
for target in re.findall(r'\]\(([^)\n]+)\)',(T/'README.md').read_text(encoding='utf-8')):
    if not Path(target).exists():errors.append({'broken_readme_link':target})
raw=read('thread_links.json')
logchecks=[]
for d in raw['raw_conversation_segments']:
    actual=digest(d['path'],d['cutoff_bytes'])
    item={'path':d['path'],'cutoff_bytes':d['cutoff_bytes'],'prefix_or_file_sha_matches':actual==d['sha256_of_cutoff_bytes']}
    logchecks.append(item)
    if not item['prefix_or_file_sha_matches']:errors.append(item)
checked=0
handles={}
try:
    with (T/'original_task_references.jsonl').open(encoding='utf-8') as f:
        for line in f:
            d=json.loads(line)
            if d['offset_scope']!='ORIGINAL_FILE_BYTES':continue
            if d['original_path'] not in handles:handles[d['original_path']]=open(d['original_path'],'rb')
            h=handles[d['original_path']];h.seek(d['byte_offset']);b=h.read(d['byte_length'])
            if hashlib.sha256(b).hexdigest()!=d['original_event_sha256']:errors.append({'task_locator_mismatch':d})
            checked+=1
finally:
    for h in handles.values():h.close()
db=Path(read('technical_handoff.json')['database_path'])
con=sqlite3.connect('file:'+db.as_posix()+'?mode=ro',uri=True)
total=con.execute('select count(*) from actual_reads').fetchone()[0]
nextkey=con.execute('select m.gid,m.id,m.seq,m.sourceTime from messages m left join actual_reads a using(gid,id) where a.id is null order by m.day,m.sourceTime,m.gid,m.seq,m.id limit 1').fetchone()
con.close()
expected=man['learning_stop']['next_key']
if total!=59834 or list(nextkey)!=[expected['gid'],expected['id'],expected['seq'],expected['sourceTime']]:errors.append({'stop_changed':{'total':total,'next':nextkey}})
for root in [db.parent,Path(r'E:\Xuntian\Research\2026-10-21_主动学习\接班_111913_连续承接')]:
    if list(root.glob('H978*')):errors.append({'unexpected_H978_prepared_files':[str(p) for p in root.glob('H978*')]})
qa={'verified_at':datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat(),
    'status':'PASS_LOCAL_MANIFEST_AND_LOCATORS_ONLY' if not errors else 'FAIL',
    'jsonl_rows':counts,'protected_originals':protected,'original_chat_byte_prefix_checks':logchecks,
    'original_task_locators_checked':checked,'actual_reads_now':total,'next_key_now':list(nextkey),
    'errors':errors,'cloud_transfer_verified':False,'semantic_relearning_or_prediction_test':False}
(T/'delivery_QA.json').write_text(json.dumps(qa,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
checks={'scope':'NEW_HANDOFF_FILES_ONLY_EXCLUDING_THIS_CHECKSUM_FILE',
        'files':[{'name':p.name,'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(T.iterdir()) if p.is_file() and p.name!='SHA256SUMS.json']}
(T/'SHA256SUMS.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'status':qa['status'],'errors':len(errors),'new_handoff_files_hashed':len(checks['files']),
                  'new_handoff_bytes':sum(d['bytes'] for d in checks['files']),'task_locators_verified':checked,'protected_same':all(d['same'] for d in protected.values())},ensure_ascii=False))
if errors:raise SystemExit(1)
