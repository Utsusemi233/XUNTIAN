"""Feed the one existing trader decision after the closing/J collections, from 21:00."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
WORK=HERE.parent
TZ=timezone(timedelta(hours=8))
QLIB='E:/Xuntian-Compute/experiments/20261026-qlib-native-v1/venv/Scripts/python.exe'
PAPER='E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe'
SOURCES='E:/Xuntian-Compute/data-sources-20261106/Scripts/python.exe'


def step(script,*args,python=QLIB,cwd=None):
    r=subprocess.run([python,'-B','-X','utf8',str(script),*args],capture_output=True,
                     text=True,encoding='utf8',errors='replace',cwd=cwd,
                     creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    lines=r.stdout.strip().splitlines()
    try:result=json.loads(lines[-1]) if lines else {}
    except ValueError:result={'status':'non_json_output'}
    return {'exit':r.returncode,'result':result,'stderr':r.stderr[-1200:]}


def current_day(at):
    db=WORK/'tournament/tournament.sqlite'
    if not db.exists():return None
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True,timeout=30)) as conn:
        rows=conn.execute("SELECT day,published_at FROM daily_runs WHERE mode='forward' AND issued>0 ORDER BY day DESC").fetchall()
    return next((day for day,stamp in rows if datetime.fromisoformat(stamp)<=at),None)


def model_state(day,purpose='daily'):
    path=HERE/'books.sqlite'
    if not path.exists():return None
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trader_model_calls'").fetchone():return None
        row=db.execute('SELECT status FROM trader_model_calls WHERE purpose=? AND day=?',(purpose,day)).fetchone()
    return row[0] if row else None


def held_symbols():
    path=HERE/'books.sqlite'
    if not path.exists():return []
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("SELECT state FROM books WHERE id=?",('trader-xuntian-v1',)).fetchone()
    return sorted({lot['symbol'] for lot in json.loads(row[0])['lots'] if lot['quantity']>0}) if row else []


def settle_without_next_plan(signal,status):
    path=HERE/'journal'/f'{signal}-screenplay-reconciliation.json'
    if signal>='2026-11-09' and (not path.exists() or
            (json.loads(path.read_text('utf8')).get('plan_id') and not model_state(signal,'evening-review'))):
        job=step(HERE/'run.py','settle','--day',signal,python=PAPER)
        status['reconciliation']={'exit':job['exit'],'path':str(path) if path.exists() else None}
    return status


def ensure_topic_packet(day,path,status):
    packet=HERE/'rule29'/'output'/(day+'.json')
    incomplete=packet.exists() and day>='2026-11-12' and not json.loads(packet.read_text('utf8')).get('limit_review_groups')
    if day>='2026-11-12' and (incomplete or not packet.exists()) and '--public-archives-only' not in sys.argv:
        source=HERE/'data/daily_snapshots'/day/'kpl'
        pages=[json.loads(p.read_text('utf8')).get('pagination_complete',{}) for p in source.glob('*/manifest.json')]
        if not (any(p.get('reason') for p in pages) and any(p.get('sector') or p.get('sector_live') for p in pages)):
            status['steps']['dated_topics']=step('-m','trader.data.kpl.collector','collect','--day',day,
                '--kinds','sector','reason',python=PAPER,cwd=WORK)
    if not packet.exists() or incomplete:
        status['steps']['rule29']=step('-c','import platform; platform._wmi=None; from trader.rule29.observation import build; build('+repr(day)+')',python=PAPER,cwd=WORK)
        path.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')


def main():
    at=datetime.now(TZ)
    warmup='--prepare-sources' in sys.argv
    early=at.date().isoformat()=='2026-11-10' and at.strftime('%H:%M')>='20:10'
    recovery=at.weekday()>=5 and not warmup and at.date().isoformat()>='2026-11-14'
    # Normal evening and the existing next-morning recovery have the same window.
    signal=(at.date()-timedelta(days=int(at.hour<9))).isoformat()
    if not (at.hour>=21 or at.hour<9 or early or recovery or warmup and at.hour>=15) or signal<'2026-11-06':
        return dict(status='outside_trader_evening_window',day=signal)
    if signal>='2026-11-13':
        if str(WORK/'tournament') not in sys.path:sys.path.insert(0,str(WORK/'tournament'))
        from tournament import _calendar
        signal=max(d for d in _calendar() if d<=signal)
    if recovery and model_state(signal)=='complete':
        return dict(status='no_pending_weekend_plan',day=signal)
    day=current_day(at)
    # Keep the Sunday deadline as the automatic backstop for the v31 decision.
    # An already issued daily-v4 is reused under its original clock and key.
    revision_start=datetime.fromisoformat('2026-11-08T21:05:00+08:00')
    revision_end=datetime.fromisoformat('2026-11-09T09:00:00+08:00')
    if revision_start<=at<revision_end:
        if day!='2026-11-06':
            return dict(status='revision_core_not_published',day='2026-11-06',latest_core=day)
        existing=model_state(day,'daily-v4')
        flags=['--public-archives-only'] if '--public-archives-only' in sys.argv else []
        result=step(HERE/'run.py','daily','--day',day,'--revision','v4',*flags,python=PAPER)
        return dict(day=day,revision='v4',status=result['result'].get('status','decision_failed'),
                    decision=result,previous=existing)
    if warmup:day=signal
    if day!=signal:
        if signal<'2026-11-13':
            return settle_without_next_plan(signal,dict(status='current_core_not_published',day=signal,latest_core=day))
        path=HERE/'journal'/f'{signal}-evening-inputs.json'
        path.parent.mkdir(parents=True,exist_ok=True)
        receipt=json.loads(path.read_text('utf8')) if path.exists() else dict(day=signal,steps={})
        receipt.update(core_status='current_core_not_published',latest_core=day,
                       core_note='题库缺失已标记，继续核验本交易日独立收盘行情',updated_at=at.isoformat())
        upstream=WORK/'private/research/speaker-edge-20261105/j/last-daily-run.json'
        if upstream.is_file() and 'core_failure' not in receipt:
            original=json.loads(upstream.read_text('utf8'))
            failure=original.get('steps',{}).get('tournament',{})
            if original.get('completed','').startswith(signal) and failure.get('exit'):
                receipt['core_failure']=dict(at=original['completed'],source=str(upstream),**failure)
        path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf8')
        day=signal
    existing=model_state(day)
    if existing:
        # run.py owns paid-call idempotence, order idempotence and rendering recovery.
        flags=['--retry-failed'] if existing=='failed' and day>='2026-11-12' else []
        path=HERE/'journal'/f'{day}-evening-inputs.json'
        if flags and path.is_file():ensure_topic_packet(day,path,json.loads(path.read_text('utf8')))
        r=step(HERE/'run.py','daily','--day',day,*flags,python=PAPER)
        if path.exists():
            status=json.loads(path.read_text('utf8'))
            prior=status.get('decision',{})
            if prior.get('result',{}).get('status')!='decision_queued':
                if prior:status['decision_before_recovery']=prior
                status.update(decision=r,status=decision_status(r),updated_at=datetime.now(TZ).isoformat())
                path.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
        return dict(day=day,status=decision_status(r),previous=existing,decision=r)
    path=HERE/'journal'/f'{day}-evening-inputs.json'
    status=json.loads(path.read_text('utf8')) if path.exists() else dict(day=day,steps={})
    path.parent.mkdir(parents=True,exist_ok=True)
    jobs=[
        ('market',WORK/'tournament/midline19/daily_support.py',['update','--day',day,'--held',*held_symbols()],QLIB),
        ('cash',HERE/'update_cash.py',[],QLIB),
        ('public_sources',HERE/'data/refresh.py',
         ['--day',day]+(['--archive-only'] if '--public-archives-only' in sys.argv else []),SOURCES),
        ('public_context',HERE/'teacher_forward20.py',['context'],QLIB),
    ]
    if day>='2026-11-11':
        jobs.append(('market_phase','-m',['trader.environment_officer',day],PAPER))
        if '--public-archives-only' not in sys.argv:
            jobs.append(('defensive_style','-m',['trader.data.sources.defensive_style',day],SOURCES))
    for name,script,args,python in jobs:
        if warmup and name not in ('cash','public_sources','defensive_style'):continue
        prior=status['steps'].get(name)
        if prior and prior['exit']==0 and (name!='market' or prior['result'].get('status')=='ok'):
            continue
        status['steps'][name]=step(script,*args,python=python,cwd=WORK) if script=='-m' else step(script,*args,python=python)
        status['updated_at']=datetime.now(TZ).isoformat()
        path.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
        if name=='market' and (status['steps'][name]['exit']!=0 or status['steps'][name]['result'].get('status')!='ok'):
            return settle_without_next_plan(signal,dict(day=day,status='trader_market_not_ready',inputs=str(path),market=status['steps'][name]))
    if warmup:return dict(day=day,status='public_source_warmup_finished',inputs=str(path))
    ensure_topic_packet(day,path,status)
    flags=['--public-archives-only'] if '--public-archives-only' in sys.argv else []
    result=step(HERE/'run.py','daily','--day',day,*flags,python=PAPER)
    status=json.loads(path.read_text('utf8'))
    status['decision']=result
    status['status']=decision_status(result)
    status['updated_at']=datetime.now(TZ).isoformat()
    path.write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
    return dict(day=day,status=status['status'],decision=result,
                inputs=str(path))


def decision_status(job):
    result=job['result']
    if 'HTTP 402' in str(result.get('error','')):return '等充值'
    return result.get('status','decision_failed')


def scheduled():
    result=main()
    if '--prepare-sources' in sys.argv:return result
    while result.get('status')=='trader_market_not_ready':
        day=result['day']
        first=datetime.fromisoformat(day+'T21:05:00+08:00')
        deadline=(first+timedelta(days=1)).replace(hour=1,minute=0)
        now=datetime.now(TZ)
        path=HERE/'journal'/f'{day}-evening-inputs.json'
        receipt=json.loads(path.read_text('utf8'))
        next_slot=min(first+timedelta(minutes=30*max(1,int((now-first).total_seconds()//1800)+1)),deadline)
        retry=dict(at=now.isoformat(),market=result['market']['result'].get('status'),
                   fatal=result['market']['result'].get('fatal',[]))
        if now>=deadline:
            retry.update(status='alarm',message='01:00 行情仍缺，晚间预案未签发')
        else:retry.update(status='retry_scheduled',next_at=next_slot.isoformat())
        receipt.setdefault('market_retries',[]).append(retry)
        path.write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf8')
        if now>=deadline:
            # The scheduled task's nonzero exit and the Windows Application log surface the alarm.
            if sys.platform=='win32':
                subprocess.run(['eventcreate','/T','ERROR','/ID','113','/L','APPLICATION','/D',
                    f'Xuntian-Trader-Evening {day} 行情缺失，预案未签发。详见 {path}'],capture_output=True,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            return result
        time.sleep(max(0,(next_slot-datetime.now(TZ)).total_seconds()))
        result=main()
    return result


if __name__=='__main__':
    result=scheduled()
    print(json.dumps(result,ensure_ascii=False))
    failed=result.get('decision',{}).get('exit',0) or result.get('status') in ('trader_market_not_ready','decision_failed')
    sys.exit(1 if failed else 0)
