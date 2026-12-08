"""Replay serialization warnings and bounded transport retries (v31 supp11)."""
from datetime import datetime
from pathlib import Path
import http.client,json,math,os,re,time,urllib.error,warnings
from contextlib import contextmanager
from hashlib import sha256


def call_path(root,identity):
    retry=any(word in identity for word in ('-retry-','-restart-','-execution-repair')) or len(identity)>90
    name='r-'+sha256(identity.encode('utf8')).hexdigest()[:24] if retry else identity
    return Path(root)/'calls'/(name+'.json')


@contextmanager
def api_slot():
    directory=os.environ.get('XUNTIAN_MIMO_SLOT_DIR')
    if not directory:yield None;return
    import msvcrt
    folder=Path(directory);folder.mkdir(parents=True,exist_ok=True);handle=None
    while handle is None:
        for number in range(int(os.environ.get('XUNTIAN_MIMO_MAX_CONCURRENT','5'))):
            candidate=(folder/f'{number}.lock').open('a+b');candidate.write(b'0');candidate.flush();candidate.seek(0)
            try:msvcrt.locking(candidate.fileno(),msvcrt.LK_NBLCK,1);handle=candidate;break
            except OSError:candidate.close()
        if handle is None:time.sleep(1)
    try:yield number
    finally:handle.close()


def committed_days(root):
    import sqlite3
    from contextlib import closing
    path=Path(root)/'training.sqlite'
    if not path.exists():return []
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='history'").fetchone():return []
        row=db.execute("SELECT state FROM history WHERE kind IN ('CLOSE','INIT') ORDER BY seq DESC LIMIT 1").fetchone()
    return json.loads(row[0])['close_days'] if row else []


def failure_window(reviews,root):
    policy=Path(root)/'failure-policy.json'
    baseline=int(json.loads(policy.read_text('utf8')).get('baseline_sessions',0)) if policy.exists() else 0
    sample=reviews[baseline:];failed=sum(bool(r.get('session_error')) for r in sample)
    return dict(baseline_sessions=baseline,sample_sessions=len(sample),failed_days=failed,failure_rate=failed/len(sample) if sample else 0.,historical_failed_days=sum(bool(r.get('session_error')) for r in reviews[:baseline]))


def json_value(value):
    paths=[]
    def visit(item,path):
        if isinstance(item,dict):return {str(k):visit(v,path+'.'+str(k)) for k,v in item.items()}
        if isinstance(item,(list,tuple)):return [visit(v,f'{path}[{i}]') for i,v in enumerate(item)]
        if type(item).__module__.startswith('numpy') and hasattr(item,'item'):item=item.item()
        if isinstance(item,float) and not math.isfinite(item):paths.append(path);return None
        return item
    result=visit(value,'$')
    if paths:
        row=dict(at=datetime.now().astimezone().isoformat(),warning='nonfinite_to_null',count=len(paths),paths=paths[:100])
        root=os.environ.get('XUNTIAN_REPLAY_ROOT')
        if root:
            with (Path(root)/'runtime-warnings.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
        warnings.warn(f'NaN/Inf replaced with null: {len(paths)} fields',RuntimeWarning,stacklevel=2)
    return result


def transient(exc):
    if isinstance(exc,urllib.error.HTTPError):return exc.code in (408,429,500,502,503,504)
    return isinstance(exc,(TimeoutError,ConnectionError,urllib.error.URLError,http.client.IncompleteRead,http.client.RemoteDisconnected)) or isinstance(exc,RuntimeError) and str(exc) in ('provider_stream_incomplete','provider_stream_error')


def transport_retry(identity,record):
    match=re.search(r'-transport-retry-(\d+)$',identity);number=int(match[1]) if match else 0
    base=identity[:match.start()] if match else identity
    if number>=4:
        generation=os.environ.get('XUNTIAN_REPLAY_RUN_ID')
        if generation and record.get('guard_run_id')!=generation:return base+'-restart-'+generation
        raise RuntimeError('Transport retries exhausted (5 attempts): '+identity)
    time.sleep(min(60,2**(number+1)))
    return base+f'-transport-retry-{number+1}'
