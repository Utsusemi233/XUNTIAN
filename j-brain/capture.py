"""沿现有QCE入口读取J群；保存活任务id供接续，不发送群消息。"""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, build_opener

from data_pipeline import HERE, DB, GROUPS, jsonl, stamp, read, write, ingest


def _reload_expired_token(security_path, rejected_token):
    """Ask QCE's existing config watcher to rotate an expired local token."""
    path=Path(security_path)
    if read(path)['accessToken']!=rejected_token:return
    # Official SecurityManager.load_config rotates expired tokens. Do not edit
    # the token, expiry, secret key, whitelist, or authentication settings.
    stat=path.stat()
    os.utime(path,ns=(stat.st_atime_ns,time.time_ns()))
    for _ in range(10):
        time.sleep(.2)
        try:
            if read(path)['accessToken']!=rejected_token:return
        except (OSError,json.JSONDecodeError):
            continue
    raise RuntimeError('QCE未完成过期令牌热加载；保留失败状态')


def _qce_call(opener,security_path,route,body=None):
    for attempt in range(2):
        token=read(security_path)['accessToken']
        request=Request('http://127.0.0.1:40653'+route,
            data=json.dumps(body).encode('utf8') if body is not None else None,
            headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'},
            method='POST' if body is not None else 'GET')
        try:
            with opener.open(request,timeout=40) as stream:response=json.load(stream)
        except HTTPError as error:
            try:
                if attempt or error.code!=403:raise
                try:code=json.load(error).get('error',{}).get('code')
                except (ValueError,AttributeError):raise error
                if code!='TOKEN_EXPIRED':raise error
            finally:error.close()
            _reload_expired_token(security_path,token)
            continue
        if not response.get('success'):raise RuntimeError('QCE请求失败')
        return response['data']


def incremental_windows(latest,state,groups,now):
    windows={}
    for gid in groups:
        if gid not in latest:continue
        previous=state.get(gid,{})
        if previous.get('status')=='running' and previous.get('task_id'):
            windows[gid]=(stamp(previous['start']),stamp(previous['end']))
            continue
        end_seen=stamp(previous['end']) if previous.get('status')=='completed' and not previous.get('audio_gaps') else latest[gid]
        windows[gid]=(max(latest[gid],end_seen)-timedelta(minutes=10),now)
    return windows


def run(*,audio_gaps=False,groups=None):
    groups=GROUPS if groups is None else set(groups)
    if not groups<=GROUPS:raise ValueError('采集范围不是既有J群')
    config=read(DB.parent/'runtime-config.json')
    opener=build_opener(ProxyHandler({}))
    def call(route,body=None):
        return _qce_call(opener,config['qceSecurityPath'],route,body)
    windows={}
    now=datetime.now(timezone.utc)
    path=HERE/'data/capture_current.json'
    state=read(path) if path.exists() else {}
    if audio_gaps:
        grouped=defaultdict(list)
        for r in jsonl(HERE/'data/j_media.jsonl'):
            if r['type']=='audio' and not r['path']:
                grouped[r['gid']].append(stamp(r['time']))
        for gid,values in grouped.items():
            if gid in groups:windows[gid]=(min(values)-timedelta(minutes=1),max(values)+timedelta(minutes=1))
    else:
        latest={}
        for r in jsonl(HERE/'data/chat_all.jsonl'):
            gid=r['gid'];at=stamp(r['time'])
            latest[gid]=max(latest.get(gid,at),at)
        windows=incremental_windows(latest,state,groups,now)
    failures=[]
    for gid,(start,end) in sorted(windows.items()):
        current=state.get(gid,{})
        if audio_gaps and current.get('status')=='completed' and current.get('audio_gaps') and current.get('start')==start.isoformat() and current.get('end')==end.isoformat():
            print(json.dumps(dict(gid=gid,status='same_audio_window_already_completed')),flush=True)
            continue
        if current.get('status') in ('completed','failed','cancelled') or not current.get('task_id'):
            body=dict(peer=dict(chatType=2,peerUid=gid,peerUin=gid,guildId=''),
                sessionName='J大脑_'+gid+'_'+now.strftime('%Y%m%dT%H%M%S'),format='JSON',
                filter=dict(startTime=int(start.timestamp()),endTime=int(end.timestamp()),includeRecalled=True),
                options=dict(batchSize=5000,includeResourceLinks=True,includeSystemMessages=True,
                    filterPureImageMessages=False,prettyFormat=True,preferGroupMemberName=True,
                    skipDownloadResourceTypes=['image','video','file'] if audio_gaps else ['video','file'],
                    outputDir=str(DB.parent/'qce_exports')))
            try:
                created=call('/api/messages/export',body)
            except Exception as e:
                failure=dict(status='start_failed',error_type=type(e).__name__,
                    http_status=getattr(e,'code',None),attempted_at=datetime.now(timezone.utc).isoformat())
                current['latest_attempt']=failure
                state[gid]=current;write(path,state)
                failures.append(gid)
                print(json.dumps(dict(gid=gid,**failure)),flush=True)
                continue
            current=dict(task_id=created['taskId'],status='running',start=start.isoformat(),end=end.isoformat(),audio_gaps=audio_gaps)
            state[gid]=current;write(path,state)
        print(json.dumps(dict(gid=gid,status='polling_existing_task')),flush=True)
        deadline=time.monotonic()+1800
        while True:
            observed=call('/api/tasks/'+current['task_id'])
            status=observed.get('status')
            if status in ('completed','failed','cancelled'):
                current['status']=status
                write(path,state)
                print(json.dumps(dict(gid=gid,status=status)),flush=True)
                break
            if time.monotonic()>deadline:
                print(json.dumps(dict(gid=gid,status='still_running_resume_same_task')),flush=True)
                return
            time.sleep(3)
    ingest()
    if failures:
        raise RuntimeError('群聊增量采集未完成：'+','.join(failures))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--audio-gaps',action='store_true')
    args=parser.parse_args()
    run(audio_gaps=args.audio_gaps)


if __name__=='__main__':
    main()
