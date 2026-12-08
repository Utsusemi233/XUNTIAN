"""Native scheduled guardian; a minute tick recovers workers without Codex."""
from pathlib import Path
from datetime import datetime,timezone
import argparse,ctypes,json,os,subprocess,sys,time
if sys.platform=='win32':
    import platform
    platform._wmi=None
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE),str(WORK/'j-brain')]
from observation import atomic_json
ROOT=HERE/'daily_exam_v2/model-v31-supervision-supp11'


def alive(pid,updated=None):
    if not pid:return False
    kernel=ctypes.windll.kernel32;kernel.OpenProcess.restype=ctypes.c_void_p
    handle=kernel.OpenProcess(0x1000,False,int(pid))
    if not handle:return False
    try:
        code=ctypes.c_ulong();kernel.GetExitCodeProcess(ctypes.c_void_p(handle),ctypes.byref(code))
        if code.value!=259:return False
        if updated:
            create=ctypes.c_ulonglong();exit_time=ctypes.c_ulonglong();kr=ctypes.c_ulonglong();user=ctypes.c_ulonglong()
            if kernel.GetProcessTimes(ctypes.c_void_p(handle),ctypes.byref(create),ctypes.byref(exit_time),ctypes.byref(kr),ctypes.byref(user)):
                created=create.value/1e7-11644473600
                if created>datetime.fromisoformat(updated).timestamp()+5:return False
        return True
    finally:kernel.CloseHandle(ctypes.c_void_p(handle))


def read(path):return json.loads(path.read_text('utf-8-sig')) if path.exists() else {}


def tick(root=ROOT):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    lock=(root/'supervisor.lock').open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    import msvcrt
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:lock.close();return dict(status='another_tick_active')
    try:
        config=read(root/'config.json');now=datetime.now().astimezone();results=[]
        from model_live_cohorts import reconcile
        reconcile(config,root,now)
        config['tasks'].sort(key=lambda t:(1,int(read(Path(t['root'])/'progress.json').get('sessions',0) or 0)) if t.get('formal_role') else (0,0))
        occupied=sum(alive(read(Path(t['root'])/'worker-status.json').get('pid'),read(Path(t['root'])/'worker-status.json').get('updated_at')) for t in config['tasks'] if not t.get('frozen'))
        for task in config['tasks']:
            folder=Path(task['root']);folder.mkdir(parents=True,exist_ok=True);state=read(folder/'worker-status.json');process=read(folder/'process.json');summary=read(folder/'summary.json')
            if task.get('frozen') or task.get('retired'):
                results.append(dict(name=task['name'],status='frozen',sessions=read(folder/'progress.json').get('sessions')));continue
            pid=state.get('pid');is_alive=alive(pid,state.get('updated_at'))
            heartbeat=read(folder/'worker-heartbeat.json');age=(now-datetime.fromisoformat(heartbeat['at'])).total_seconds() if heartbeat else None
            progress=read(folder/'progress.json');progress['supervision']=dict(at=now.isoformat(),alive=is_alive,heartbeat_age_seconds=age,status='停滞' if age is not None and age>7200 else 'running' if is_alive else 'exited')
            if task.get('kind')=='live':
                release=read(folder/'live-config.json').get('exam_release',{})
                progress.update(exam_compiler_hash=task['compiler_id'],exam_snapshot_sha256=release.get('snapshot_sha256'))
            atomic_json(folder/'progress.json',progress)
            terminal=summary.get('status') in ('complete','complete_with_errors','bounded_segment_complete') or state.get('status') in ('complete','complete_with_errors','bounded_segment_complete')
            paused=(folder/'failure-threshold.json').exists()
            if not is_alive and not terminal and not paused:
                resource=read(folder/'resource-pause.json')
                if resource.get('retry_after') and now<datetime.fromisoformat(resource['retry_after']):
                    progress.update(status='waiting_resource',resource_pause=resource);atomic_json(folder/'progress.json',progress)
                    results.append(dict(name=task['name'],status='waiting_resource',reason=resource['reason'],retry_after=resource['retry_after'],sessions=progress.get('sessions'),through=progress.get('through')));continue
                launcher=process.get('launcher_pid')
                if alive(launcher,process.get('started_at')) and process.get('guard_run_id'):continue
                if occupied>=config.get('max_workers',999):results.append(dict(name=task['name'],status='queued_capacity'));continue
                if task.get('kind')=='live':
                    if task['compiler_id']!=config['live_repeats']['active_id'] or not config['live_repeats'].get('exam_release'):
                        results.append(dict(name=task['name'],status='awaiting_exam_lock'));continue
                generation=now.strftime('%Y%m%dT%H%M%S%f');env=dict(os.environ,XUNTIAN_REPLAY_ROOT=str(folder),XUNTIAN_REPLAY_RUN_ID=generation)
                env.update(XUNTIAN_MIMO_SLOT_DIR=str(root/'api-slots'),XUNTIAN_MIMO_MAX_CONCURRENT=str(config.get('max_http_calls',5)),XUNTIAN_BALANCE_RETRY_MINUTES=str(config.get('balance_retry_minutes',60)))
                logs=folder/'guardian-logs';logs.mkdir(exist_ok=True)
                args=[config['python'],'-X','utf8',str(HERE/'model_replay_worker.py'),'--kind',task['kind'],'--root',str(folder)]
                if task.get('until'):args.extend(['--until',task['until']])
                with (logs/(generation+'.log')).open('wb') as out,(logs/(generation+'-error.log')).open('wb') as err:
                    child=subprocess.Popen(args,cwd=WORK,env=env,stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
                atomic_json(folder/'process.json',dict(launcher_pid=child.pid,started_at=now.isoformat(),guard_run_id=generation,entry='model_replay_worker.py',previous_worker=state,root=str(folder)))
                occupied+=1
                results.append(dict(name=task['name'],status='launched',launcher_pid=child.pid));continue
            results.append(dict(name=task['name'],status='threshold_paused' if paused else 'complete' if terminal else 'running' if is_alive else 'exited',pid=pid,through=progress.get('through'),sessions=progress.get('sessions'),failed=progress.get('failed_sessions')))
        atomic_json(root/'status.json',dict(at=now.isoformat(),tasks=results,restart_poll_seconds=60,heartbeat_seconds=3600,stalled_after_seconds=7200))
        try:
            from model_supp11_reports import refresh
            refresh(config,root)
            from model_live_cohorts import report
            report(config,root)
            from model_billing_summary import refresh as billing
            billing(root)
            old_error=read(root/'report-error.json')
            if old_error and old_error.get('status')!='resolved':atomic_json(root/'report-error.json',dict(old_error,status='resolved',resolved_at=now.isoformat()))
        except Exception as exc:atomic_json(root/'report-error.json',dict(at=now.isoformat(),error=repr(exc)))
        return results
    finally:lock.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--root',type=Path,default=ROOT);args=parser.parse_args();print(json.dumps(tick(args.root),ensure_ascii=False),flush=True)
