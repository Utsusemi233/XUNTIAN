"""One supervised replay process. Recover only the committed ledger prefix."""
from pathlib import Path
from datetime import datetime
import argparse,json,os,sqlite3,sys,threading,time
from contextlib import closing
if sys.platform=='win32':
    import platform
    platform._wmi=None
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE),str(WORK/'j-brain')]
from observation import atomic_json


def recover_calls(root,run_id):
    recovered=[]
    for path in (root/'calls').glob('*.json'):
        record=json.loads(path.read_text('utf8'))
        if record.get('status')!='started' and not (record.get('status')=='failed' and record.get('error_type')=='InsufficientBalanceError'):continue
        recovered.append(dict(path=str(path),original=record))
    if recovered:
        folder=root/'checks';folder.mkdir(exist_ok=True)
        atomic_json(folder/f'unresolved-before-{run_id}.json',recovered)
        for item in recovered:
            reason='余额不足请求被拒绝，保留原402原件，冷却后以独立身份重试' if item['original'].get('error_type')=='InsufficientBalanceError' else '原进程确认退出，原请求保留且用量未知；由独立身份接续，不复用未收到的答卷'
            atomic_json(Path(item['path']),dict(item['original'],status='interrupted',error_type='WorkerRepairRestart',interrupted_at=datetime.now().astimezone().isoformat(),reason=reason))


def recover_prefix(root,run_id):
    path=root/'training.sqlite'
    if not path.exists():return False
    with closing(sqlite3.connect(path)) as db,db:
        row=db.execute("SELECT seq,id,state FROM history WHERE kind IN ('CLOSE','INIT') ORDER BY seq DESC LIMIT 1").fetchone()
        if not row:raise ValueError('Existing ledger has no committed recovery point')
        seq,book,state_text=row;state=json.loads(state_text);day=state['close_days'][-1] if state['close_days'] else ''
        history=db.execute('SELECT * FROM history WHERE id=? AND seq>?',(book,seq)).fetchall()
        trades=db.execute('SELECT * FROM trades WHERE book=? AND day>?',(book,day)).fetchall()
        decisions=[r for r in db.execute('SELECT * FROM decisions WHERE book=?',(book,)) if json.loads(r[2]).get('execute_day','')>day]
        if history or trades or decisions:
            archive=root/'checks'/f'unsettled-before-{run_id}.json';archive.parent.mkdir(exist_ok=True)
            atomic_json(archive,dict(committed_seq=seq,through=day,book=book,history=history,trades=trades,decisions=decisions,previous_book=db.execute('SELECT state FROM books WHERE id=?',(book,)).fetchone()[0],scope='Only unclosed drafts are removed from active tables; all raw rows retained here. Closed days and fills are unchanged.'))
            db.execute('DELETE FROM history WHERE id=? AND seq>?',(book,seq));db.execute('DELETE FROM trades WHERE book=? AND day>?',(book,day))
            db.executemany('DELETE FROM decisions WHERE book=? AND id=?',[(r[0],r[1]) for r in decisions])
        db.execute('UPDATE books SET state=? WHERE id=?',(state_text,book))
    return True


def run(kind,root,until=None):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    if kind=='live':
        from model_exam_release import install
        install(root)
    run_id=os.environ.get('XUNTIAN_REPLAY_RUN_ID') or datetime.now().strftime('%Y%m%dT%H%M%S')
    os.environ['XUNTIAN_REPLAY_ROOT']=str(root);os.environ['XUNTIAN_REPLAY_RUN_ID']=run_id
    lock=(root/'worker.lock').open('a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    if sys.platform=='win32':
        import msvcrt
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    from model_eight_exam import worker_state
    worker_state(root,'starting')
    done=threading.Event()
    def heartbeat():
        while not done.is_set():
            atomic_json(root/'worker-heartbeat.json',dict(at=datetime.now().astimezone().isoformat(),pid=os.getpid(),run_id=run_id))
            with (root/'heartbeats.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(at=datetime.now().astimezone().isoformat(),pid=os.getpid(),run_id=run_id))+'\n')
            done.wait(3600)
    thread=threading.Thread(target=heartbeat,daemon=True);thread.start()
    try:
        recover_calls(root,run_id)
        resume=recover_prefix(root,run_id)
        summary=root/'summary.json'
        if summary.exists():
            old=json.loads(summary.read_text('utf8'))
            if old.get('status') not in ('failed','stopped_attention','day_committed'):raise ValueError('Completed result is immutable; do not restart')
            summary.rename(root/'checks'/f'summary-before-{run_id}.json')
        p=root/'progress.json';progress=json.loads(p.read_text('utf8')) if p.exists() else {}
        progress.update(status='running_with_errors' if progress.get('failed_sessions') else 'running',resumed_at=datetime.now().astimezone().isoformat(),pid=os.getpid());atomic_json(p,progress)
        one_day=kind=='live'
        target=until
        if one_day:
            from model_exam_minutes import named_bundle
            from model_replay_runtime import committed_days
            days=committed_days(root);nextday=next(d for d in named_bundle()['days'] if d>=(days[-1] if days else '2026-01-05') and (not days or d>days[-1]))
            target=min(nextday,until or '2026-11-06')
            from model_live_exam import run as entry
        elif kind=='original':
            from model_eight_exam import run as entry
        else:
            from model_environment_exam import run as entry
        result=entry(root,resume=resume,until=target)
        if one_day and target<(until or '2026-11-06') and result.get('status')=='bounded_segment_complete':
            result=dict(result,status='day_committed');atomic_json(root/'summary.json',result);worker_state(root,'day_committed')
            progress=json.loads((root/'progress.json').read_text('utf8'));progress['status']='day_committed';atomic_json(root/'progress.json',progress)
        if one_day:
            from model_replay_runtime import committed_days,failure_window
            dates=committed_days(root);days=[json.loads((root/'days'/f'{d}.json').read_text('utf8')) for d in dates]
            progress=json.loads((root/'progress.json').read_text('utf8'));settings=json.loads((root/'live-config.json').read_text('utf8'))
            progress.update(compiler_version=settings['compiler_version']['id'],exam_compiler_hash=settings['compiler_version']['id'],exam_snapshot_sha256=settings.get('exam_release',{}).get('snapshot_sha256'),compiler_components=settings['compiler_version']['components'],rule_day=settings['rule_day'],failed_sessions=sum(bool(d.get('session_error')) for d in days),trades=sum(len(d['trades']) for d in days),failure_window=failure_window([d.get('review',{}) for d in days],root))
            atomic_json(root/'progress.json',progress)
        return result
    except BaseException as exc:
        if type(exc).__name__=='InsufficientBalanceError':
            from datetime import timedelta
            now=datetime.now().astimezone()
            minutes=int(os.environ.get('XUNTIAN_BALANCE_RETRY_MINUTES','60'))
            atomic_json(root/'resource-pause.json',dict(reason=f'MiMo余额不足（HTTP 402），保留最后CLOSE；{minutes}分钟后自动尝试同账接续',at=now.isoformat(),retry_after=(now+timedelta(minutes=minutes)).isoformat()))
        worker_state(root,'failed',error_type=type(exc).__name__,message=str(exc));raise
    finally:done.set();thread.join(timeout=1);lock.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--kind',choices=['original','environment','live'],required=True);parser.add_argument('--root',type=Path,required=True);parser.add_argument('--until');args=parser.parse_args()
    print(json.dumps(run(args.kind,args.root,args.until),ensure_ascii=False),flush=True)
