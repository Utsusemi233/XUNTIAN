"""Versioned full-period replications. Never combine different A releases."""
from pathlib import Path
from datetime import datetime,timedelta
import json,statistics
from observation import atomic_json


def reconcile(config,out,now):
    settings=config.get('live_repeats')
    if not settings:return
    # An absent lock is a deployment problem, never permission to open a new
    # cohort. Upgrades require an explicit supervisor instruction and lock.
    if settings.get('exam_release'):
        from model_exam_release import verify
        verify(settings)


def report(config,out):
    settings=config.get('live_repeats',{});active=settings.get('active_id')
    tasks=[t for t in config['tasks'] if t.get('formal_role') and t.get('compiler_id')==active and not t.get('retired') and not t.get('frozen')]
    if not tasks:return
    from model_supp11_reports import closed,performance,attribution
    result=dict(compiler_version=active,exam_compiler_hash=active,exam_snapshot_sha256=settings.get('exam_release',{}).get('snapshot_sha256'),run_mode=config.get('run_mode'),active_accounts=len(tasks),status='running',roles={})
    for role in ('original','bold','bold-environment'):
        peers=[t for t in tasks if t['formal_role']==role];series=[closed(t['root']) for t in peers];common=sorted(set.intersection(*(set(d['equity']['day'] for d in seq) for seq in series))) if series else []
        metrics=[]
        for task,days in zip(peers,series):
            sample=[d for d in days if d['equity']['day'] in common];metrics.append(dict(repeat=task['repeat'],root=task['root'],performance=performance(sample)))
            atomic_json(Path(task['root'])/'按买型成绩.json',attribution(days))
        values=[m['performance']['net_return'] for m in metrics] if common else []
        from model_supp11_reports import benchmark_at
        result['roles'][role]=dict(repeats=len(peers),common_sessions=len(common),individual=metrics,mean=statistics.mean(values) if values else None,worst=min(values) if values else None,distribution=sorted(values),benchmarks={s:benchmark_at(out,common[-1],s) for s in ('SH510300','SH512100')} if common else {},completed=bool(common) and len(common)==203,scope='按当前启用账本的共同已提交日期列经验分布；冻结账不混入，未满203日不是全程结论')
    if all(v['completed'] for v in result['roles'].values()):result['status']='complete'
    atomic_json(out/'同实盘编译器三重复.json',result)
