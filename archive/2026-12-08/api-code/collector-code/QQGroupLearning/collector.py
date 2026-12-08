"""Finite, read-only QQ ingestion. This program never calls a language model or sends messages."""
from pathlib import Path
from datetime import datetime,timezone,timedelta
from urllib.request import Request,urlopen
import json,os,sys,time,hashlib,sqlite3,subprocess,msvcrt,shutil
ROOT=Path(__file__).parent
SOURCE=Path('E:/Xuntian/Research/2026-10-17_QQ双群自动接入与认知笔记')
NOTE=Path('E:/Xuntian/Knowledge/J认知笔记')
sys.path.insert(0,str(ROOT/'lib'))
from qce_client import call,GROUPS
from napcat_session import Session,INSTALL,ACCOUNT
TZ=timezone(timedelta(hours=8)); OUT=Path('C:/Users/17835/OneDrive/文档/QQChatExporter/exports')
def now():return datetime.now(TZ).isoformat()
def write(p,x):
 p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8');os.replace(tmp,p)
def rpc(method,params):
 if method not in ['MsgApi.getMsgsBySeqAndCount','MsgApi.getAioFirstViewLatestMsgs']:raise RuntimeError('READ_API_ALLOWLIST')
 peer=params[0]
 if peer.get('chatType')!=2 or peer.get('peerUid') not in GROUPS:raise RuntimeError('GROUP_ALLOWLIST')
 b={'method':method,'params':params}
 with urlopen(Request('http://127.0.0.1:40654/rpc',data=json.dumps(b).encode(),headers={'Content-Type':'application/json'}),timeout=20) as f:x=json.load(f)
 if not x.get('ok') or x.get('result',{}).get('result')!=0:raise RuntimeError('QQ_READ_FAILED')
 return x
def connection(state,receipt):
 try:s=Session()
 except Exception:
  if time.time()-state.get('lastBootAttempt',0)<900:raise RuntimeError('BOOT_COOLDOWN')
  state['lastBootAttempt']=time.time();write(ROOT/'state.json',state)
  # Never kill an existing QQ session. An uninstrumented active QQ needs attention.
  proc=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',"@(Get-Process QQ -ErrorAction SilentlyContinue).Count"],capture_output=True,text=True,creationflags=0x08000000)
  if proc.stdout.strip() not in ['','0']:raise RuntimeError('EXISTING_QQ_WITHOUT_WEBUI_NEEDS_ATTENTION')
  env=os.environ.copy();env.update({'NAPCAT_PATCH_PACKAGE':str(INSTALL/'qqnt.json'),'NAPCAT_LOAD_PATH':str(INSTALL/'loadNapCat.js'),'NAPCAT_INJECT_PATH':str(INSTALL/'NapCatWinBootHook.dll'),'NAPCAT_MAIN_PATH':str(INSTALL/'napcat.mjs'),'NAPCAT_QUICK_ACCOUNT':ACCOUNT,'QCE_NO_AUTO_OPEN':'1'})
  # Avoid persisting auth-bearing loader stdout. Source config and login tokens stay in place.
  p=subprocess.Popen([str(INSTALL/'NapCatWinBootMain.exe'),'D:/Program Files/QQ.exe',str(INSTALL/'NapCatWinBootHook.dll'),'-q',ACCOUNT],cwd=INSTALL,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=0x08000000)
  receipt['boot']={'at':now(),'pid':p.pid};time.sleep(15);s=Session()
 st=s.status();receipt['loginBefore']=st
 if not st.get('isLogin') or st.get('isOffline'):
  if time.time()-state.get('lastLoginAttempt',0)<900:raise RuntimeError('LOGIN_COOLDOWN')
  state['lastLoginAttempt']=time.time();write(ROOT/'state.json',state)
  s.call('/api/QQLogin/SetQuickLogin',{'uin':ACCOUNT});time.sleep(8);st=s.status();receipt['savedAccountLoginAttemptAt']=now()
 if not st.get('isLogin') or st.get('isOffline'):raise RuntimeError('SAVED_ACCOUNT_LOGIN_NOT_READY_USER_VERIFICATION_MAY_BE_REQUIRED')
 receipt['loginAfter']=st
def database():
 db=sqlite3.connect(ROOT/'messages.sqlite',timeout=10)
 db.execute('CREATE TABLE IF NOT EXISTS versions(gid TEXT,id TEXT,hash TEXT,seq INTEGER,sourceTime TEXT,firstCollectedAt TEXT,payload TEXT, PRIMARY KEY(gid,id,hash))')
 return db
def ingest(db,gid,data,collected,origin,queue=True):
 new=[]
 for m in data['messages']:
  body=json.dumps(m,ensure_ascii=False,sort_keys=True);h=hashlib.sha256(body.encode()).hexdigest()
  result=db.execute('INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?,?,?)',(gid,str(m['id']),h,int(m['seq']),m['time'],collected,body))
  if result.rowcount:new.append(m)
 db.commit()
 if new and queue:
  stamp=datetime.now(TZ).strftime('%Y%m%dT%H%M%S')
  for i in range(0,len(new),100):
   p=NOTE/'收件箱/增量'/f'{stamp}_{gid}_{i//100+1:03d}.md';p.parent.mkdir(parents=True,exist_ok=True)
   text=f'# {GROUPS[gid]} 增量\n\n状态：UNREAD_PENDING_CODEX。自动整理不是学习。\n\n实际取得：{collected}\n原件：{origin}\n\n'
   for m in new[i:i+100]:
    sender=m.get('sender',{});c=m.get('content',{})
    text+=f"## {datetime.fromtimestamp(m['timestamp']/1000,TZ).isoformat()} seq={m['seq']} id={m['id']}\n\n作者：{sender.get('name')} uid={sender.get('uid')}；撤回={m.get('recalled')}\n\n{c.get('text','')}\n\n"
    if c.get('resources'):text+='资源：`'+json.dumps(c['resources'],ensure_ascii=False)+'`\n\n'
    if m.get('type')=='reply':text+='回复原元素：`'+json.dumps(c.get('elements'),ensure_ascii=False)+'`\n\n'
   p.write_text(text,encoding='utf-8')
 return len(new)
def seed():
 db=database();manifest=json.loads((SOURCE/'工程/最终语料清单.json').read_text(encoding='utf-8'))
 state={'schema':1,'createdAt':now(),'groups':{},'lastBootAttempt':0,'lastLoginAttempt':0}
 for item in manifest:
  d=json.loads((SOURCE/'原始输入'/item['name']).read_text(encoding='utf-8'))
  n=ingest(db,item['group'],d,item['exportRequestedAt'],str(SOURCE/'原始输入'/item['name']),queue=False)
  state['groups'][item['group']]={'cursorSeq':item['maxSeq'],'exportThroughEpoch':1792211395,'scopeStart':'2026-10-15T00:00:00+08:00','seedRows':n,'boundaryVerified':True}
 write(ROOT/'state.json',state);db.close();return state
def run():
 ROOT.mkdir(parents=True,exist_ok=True)
 lock=open(ROOT/'collector.lock','a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
 try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
 except OSError:return {'status':'SKIPPED_ALREADY_RUNNING','at':now()}
 receipt={'startedAt':now(),'status':'RUNNING','scope':list(GROUPS),'groups':[],'semanticLearning':'UNREAD_PENDING_CODEX'}
 state=json.loads((ROOT/'state.json').read_text(encoding='utf-8'))
 try:
  connection(state,receipt);db=database();calls=0
  for gid,name in GROUPS.items():
   st=state['groups'][gid];peer={'chatType':2,'peerUid':gid,'guildId':''}
   head=rpc('MsgApi.getAioFirstViewLatestMsgs',[peer,1]);ms=head['result']['msgList']
   tail=max([int(m['msgSeq']) for m in ms]+[st['cursorSeq']]);begin=st['cursorSeq']+1;seen=set();pagefiles=[]
   group={'gid':gid,'oldCursor':st['cursorSeq'],'observedTail':tail,'newVersions':0}
   if st.get('gapFailures',0)>=3:
    group['gap']='REPEATED_GAP_NEEDS_MANUAL_REVIEW_NO_AUTO_RETRY';receipt['groups'].append(group);continue
   groupCalls=0;sdkRows=0
   # Count is message records, not unique sequence positions. Poke/system records
   # can share a seq with a chat message. Keep bounded overlap instead of equating
   # a 100-record page with 100 covered positions.
   for lower in range(begin,tail+1,80):
    if calls>=20 or groupCalls>=10:break
    upper=min(lower+79,tail);x=rpc('MsgApi.getMsgsBySeqAndCount',[peer,str(upper),100,True,True]);calls+=1;groupCalls+=1
    sdkRows+=len(x['result']['msgList'])
    seen.update(int(m['msgSeq']) for m in x['result']['msgList'])
    p=ROOT/'raw'/datetime.now(TZ).strftime('%Y-%m-%d')/f'{gid}_{upper}_{time.time_ns()}.json';write(p,x);pagefiles.append(str(p));time.sleep(.3)
   if tail>st['cursorSeq']:
    contiguous=st['cursorSeq']
    while contiguous<tail and contiguous+1 in seen:contiguous+=1
    sdkUniqueSeqCount=len(seen)
    # Export cache then verify actual returned ids/seq too. SDK page length alone
    # cannot establish a missing message. No cursor can cross an unobserved seq.
    end=int(time.time());body={'peer':dict(peer,peerUin=gid),'sessionName':name,'format':'JSON','filter':{'startTime':st['exportThroughEpoch']-300,'endTime':end,'includeRecalled':True},'options':{'batchSize':5000,'includeResourceLinks':True,'includeSystemMessages':True,'filterPureImageMessages':False,'prettyFormat':True,'preferGroupMemberName':True,'skipDownloadResourceTypes':['video','file'],'outputDir':str(OUT)}}
    response=call('/api/messages/export',body);task=response['data']['taskId'];status={}
    for attempt in range(20):
     status=call('/api/tasks/'+task)['data']
     if status['status'] in ['completed','failed','cancelled']:break
     time.sleep(2)
    if status.get('status')!='completed':raise RuntimeError('EXPORT_NOT_COMPLETED_'+gid)
    src=OUT/response['data']['fileName'];dst=ROOT/'exports'/src.name;dst.parent.mkdir(exist_ok=True);shutil.copy2(src,dst)
    data=json.loads(dst.read_text(encoding='utf-8'))
    if data.get('chatInfo',{}).get('peerUid')!=gid:raise RuntimeError('EXPORT_GROUP_IDENTITY_MISMATCH')
    exportSeq={int(m['seq']) for m in data['messages'] if str(m.get('seq','')).isdigit()}
    seen.update(exportSeq);contiguous=st['cursorSeq']
    while contiguous<tail and contiguous+1 in seen:contiguous+=1
    for message in data['messages']:
     for resource in message.get('content',{}).get('resources',[]):
      url=resource.get('url','')
      if not url.startswith('resources/'):continue
      source=(OUT/url).resolve()
      if not source.is_relative_to(OUT.resolve()):raise RuntimeError('RESOURCE_PATH_ESCAPE')
      if source.is_file():
       target=ROOT/'exports'/url;target.parent.mkdir(parents=True,exist_ok=True)
       if not target.exists():shutil.copy2(source,target)
    beforeIds=db.execute('SELECT COUNT(DISTINCT id) FROM versions WHERE gid=?',(gid,)).fetchone()[0]
    group['newVersions']=ingest(db,gid,data,now(),str(dst))
    afterIds=db.execute('SELECT COUNT(DISTINCT id) FROM versions WHERE gid=?',(gid,)).fetchone()[0]
    group['newMessageIds']=afterIds-beforeIds
    group['existingMessageVersionChanges']=group['newVersions']-group['newMessageIds']
    group['sdkReturnedRecords']=sdkRows;group['sdkUniqueSeqCount']=sdkUniqueSeqCount
    group['coveredSeqCountBySDKOrVerifiedExport']=len(seen)
    group['export']={'taskId':task,'messages':len(data['messages']),'resourceSummary':status.get('resourceSummary'),'path':str(dst)}
    st['gapFailures']=st.get('gapFailures',0)+1 if contiguous==st['cursorSeq'] and contiguous<tail else 0
    st['cursorSeq']=contiguous
    if contiguous>=tail:st['exportThroughEpoch']=end
    else:group['gap']='BOUNDED_BACKFILL_PENDING_NO_WATERMARK_SKIP'
   group['cursorAfter']=st['cursorSeq'];receipt['groups'].append(group)
  db.close();receipt['status']='PARTIAL_BACKFILL_PENDING' if any(g.get('gap') for g in receipt['groups']) else 'READY';receipt['sdkHistoryCalls']=calls
 except Exception as e:
  receipt['status']='NEEDS_ATTENTION';receipt['errorType']=str(e).split('\n')[0][:350]
 finally:
  # Reuse the committed local export DB: this hook never requests QQ history.
  # Detection/queue delivery is deliberately separate from actual Codex learning.
  try:
   from j_learning import after_collection
   receipt['jLearningDetection']=after_collection(ROOT,NOTE)
  except Exception as e:
   receipt['jLearningDetection']={'status':'NEEDS_ATTENTION','errorType':type(e).__name__,'detail':str(e)[:250]}
  receipt['finishedAt']=now();write(ROOT/'state.json',state);write(ROOT/'latest.json',receipt)
  file=ROOT/'runs'/datetime.now(TZ).strftime('%Y-%m-%d')/(datetime.now(TZ).strftime('%H%M%S')+'.json');write(file,receipt)
  # Atomic small Markdown queue index. Do not overwrite semantic read markers.
  pending=sorted((NOTE/'收件箱/增量').glob('*.md')) if (NOTE/'收件箱/增量').exists() else []
  p=NOTE/'99_接续/采集状态.md';p.parent.mkdir(parents=True,exist_ok=True)
  p.write_text('# 双群采集状态\n\n最后运行：'+receipt['finishedAt']+'\n\n状态：'+receipt['status']+'\n\n增量队列文件数（不等于未读数）：'+str(len(pending))+'\n\n先读 `阅读登记.md` 去重；采集器不判断内容，也不产生交易。\n\n'+('\n'.join('- '+x.relative_to(NOTE).as_posix() for x in pending[-20:]))+'\n',encoding='utf-8')
  lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1);lock.close()
 return receipt
if __name__=='__main__':
 if '--seed' in sys.argv:print(json.dumps(seed(),ensure_ascii=False));sys.exit()
 result=run()
 if sys.stdout:print(json.dumps(result,ensure_ascii=False))
 sys.exit(0 if result['status'] in ['READY','SKIPPED_ALREADY_RUNNING'] else 2)
