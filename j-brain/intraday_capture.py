"""Trading-session QQ originals only. No market refresh, transcription or model call."""
import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime,timedelta
import json
import subprocess
import traceback

import capture
from data_pipeline import HERE,DB,GROUPS,TZ,jsonl,stamp,read,trading_calendar

TASK='Xuntian-J-Intraday-Capture'
UPSTREAM='Xuntian-QQ-TwoGroups-Incremental'
SLOTS=tuple(list(range(9*60+15,11*60+31,15))+list(range(13*60,15*60+1,15)))


def eligible(at,calendar):
    local=at.astimezone(TZ);minute=local.hour*60+local.minute
    return local.date().isoformat() in calendar and (555<=minute<=690 or 780<=minute<=900)


def next_slot(at,calendar):
    local=at.astimezone(TZ)
    for day in sorted(d for d in calendar if d>=local.date().isoformat()):
        midnight=datetime.fromisoformat(day).replace(tzinfo=TZ)
        for minute in SLOTS:
            moment=midnight+timedelta(minutes=minute)
            if moment>local:return moment.isoformat()
    return None


def upstream_groups(at):
    # Reuse the live two-group producer without changing its all-day 10-minute schedule.
    command=f"$t=Get-ScheduledTask -TaskName '{UPSTREAM}' -ErrorAction Stop; $i=$t | Get-ScheduledTaskInfo; @{{state=$t.State.ToString();result=$i.LastTaskResult;at=([DateTimeOffset]$i.LastRunTime).ToString('o')}} | ConvertTo-Json -Compress"
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
            capture_output=True,text=True,encoding='utf8',timeout=15,check=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
        status=json.loads(result.stdout.lstrip('\ufeff'))
        fresh=timedelta(0)<=at-stamp(status['at'])<=timedelta(minutes=15)
        healthy=status['state']!='Disabled' and (status['result']==0 or status['state']=='Running')
        if fresh and healthy:
            return set(read(DB.parent/'runtime-config.json')['groups']) & GROUPS
    except (OSError,subprocess.SubprocessError,ValueError,KeyError):
        pass
    return set()


def export_groups(covered,state):
    pending={gid for gid,value in state.items() if value.get('status')=='running' and value.get('task_id')}
    return (GROUPS-covered) | (pending & GROUPS)


def run(*,check=False,at=None):
    now=at or datetime.now(TZ);calendar=set(trading_calendar())
    result=dict(at=now.isoformat(),eligible=eligible(now,calendar),next_slot=next_slot(now,calendar),check_only=check)
    if not result['eligible']:return dict(result,status='outside_trading_session')
    state_path=HERE/'data/capture_current.json';state=read(state_path) if state_path.exists() else {}
    covered=upstream_groups(now);groups=export_groups(covered,state)
    result.update(upstream_groups_reused=len(covered),export_groups=len(groups))
    if check:
        latest={}
        for row in jsonl(HERE/'data/chat_all.jsonl'):
            gid=row['gid'];moment=stamp(row['time']);latest[gid]=max(latest.get(gid,moment),moment)
        windows=capture.incremental_windows(latest,state,groups,now)
        return dict(result,status='read_only_plan',windows={gid:dict(start=start.isoformat(),end=end.isoformat(),
            resumes_existing=state.get(gid,{}).get('status')=='running') for gid,(start,end) in windows.items()})
    # Reuse the same persisted QCE task IDs and cursor; ingest only joins local originals.
    capture.run(groups=groups)
    return dict(result,status='capture_returned')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--check',action='store_true');parser.add_argument('--at')
    args=parser.parse_args()
    if args.at and not args.check:parser.error('--at仅可用于只读检查')
    at=stamp(args.at) if args.at else None
    if args.check:
        print(json.dumps(run(check=True,at=at),ensure_ascii=False));return
    # A normal operational log, beside the existing private capture state; no chat text or secrets.
    with (HERE/'data/capture_intraday.log').open('a',encoding='utf8') as log,redirect_stdout(log),redirect_stderr(log):
        try:print(json.dumps(run(),ensure_ascii=False),flush=True)
        except Exception:
            traceback.print_exc();raise


if __name__=='__main__':main()
