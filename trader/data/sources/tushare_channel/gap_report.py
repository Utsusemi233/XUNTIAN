"""Inventory the post-package KPL gap and existing non-equivalent fallbacks."""
from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[3]
SNAPSHOTS = WORK / 'trader/data/daily_snapshots'
TZ = timezone(timedelta(hours=8))


def report(end_day):
    end = date.fromisoformat(end_day)
    now = datetime.now(TZ)
    if end > now.date():
        raise ValueError('end day is in the future')
    cache = json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text(encoding='utf8'))
    calendar = Path(cache['provider'])/'calendars/day_future.txt'
    calendar_days = calendar.read_text(encoding='utf-8-sig').splitlines()
    if not calendar_days or calendar_days[-1] < end_day:
        raise ValueError('calendar ends before the requested date')
    days = [x for x in calendar_days if '2026-07-15' <= x <= end_day]
    if not days or days != sorted(set(days)):
        raise ValueError('calendar does not cover the requested gap')
    archive = HERE/'packages/kpl_list'
    source = json.loads((archive/'source.json').read_text(encoding='utf8'))
    history = pd.read_parquet(archive/'data.parquet', columns=['trade_date'])
    archive_days = set(history.trade_date.astype(str))
    alternate = HERE/'packages/limit_list_d'
    alternate_source = json.loads((alternate/'source.json').read_text(encoding='utf8'))
    alternate_rows = pd.read_parquet(alternate/'data.parquet', columns=['trade_date'])
    alternate_counts = alternate_rows.trade_date.astype(str).value_counts().to_dict()
    attempts = {}
    for path in (HERE/'validation').rglob('*.meta.json'):
        entry = json.loads(path.read_text(encoding='utf8'))
        if entry.get('api') != 'kpl_list':
            continue
        selection = entry.get('selection') or {}
        day = selection.get('trade_date')
        if day:
            attempts.setdefault(day,[]).append({'status':entry.get('status'), 'tag':selection.get('tag'),
                                               'observed_at':entry.get('observed_at'),'path':str(path)})
    rows = []
    for day in days:
        compact = day.replace('-','')
        ladder = []
        for path in sorted((SNAPSHOTS/day/'zt_ladder').glob('*/manifest.json')):
            m = json.loads(path.read_text(encoding='utf8'))
            raw_path = path.parent/'raw.json'
            if not raw_path.exists() or m.get('day') != day:
                continue
            raw = json.loads(raw_path.read_text(encoding='utf8'))
            if raw.get('date') == day:
                ladder.append({'path':str(path),'available_at':m.get('available_at'),
                               'rows':m.get('row_count')})
        ak = []
        for path in sorted((SNAPSHOTS/day/'akshare').glob('*/manifest.json')):
            m = json.loads(path.read_text(encoding='utf8'))
            for e in m.get('entries',[]):
                if e.get('kind') == 'limit_up':
                    ak.append({'path':str(path),'status':e.get('status'),'rows':e.get('rows'),
                               'available_at':e.get('available_at')})
        day_attempts = attempts.get(compact,[])
        rows.append({'day':day,'kpl_archive':compact in archive_days,
                     'kpl_live_attempt_statuses':';'.join(str(x['status']) for x in day_attempts),
                     'kpl_live_attempt_files':json.dumps(day_attempts,ensure_ascii=False),
                     'zt_ladder_available':bool(ladder), 'zt_ladder_sources':json.dumps(ladder,ensure_ascii=False),
                     'ak_limit_up_available':any(x['status']=='available' for x in ak),
                     'ak_limit_up_attempts':json.dumps(ak,ensure_ascii=False),
                     'limit_list_d_archive_rows':int(alternate_counts.get(compact,0))})
    target = HERE/'gaps'/now.strftime('%Y%m%dT%H%M%S%f%z')
    target.mkdir(parents=True,exist_ok=False)
    path = target/'trading_day_gaps.csv'
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    summary={'start':'2026-07-15','end':end_day,'generated_at':now.isoformat(),
             'trading_days':len(rows),'kpl_archive_days':sum(r['kpl_archive'] for r in rows),
             'verified_kpl_live_days':0,
             'zt_ladder_days':sum(r['zt_ladder_available'] for r in rows),
             'ak_limit_up_days':sum(r['ak_limit_up_available'] for r in rows),
             'limit_list_d_archive_days':sum(bool(r['limit_list_d_archive_rows']) for r in rows),
             'without_any_fallback':sum(not r['zt_ladder_available'] and not r['ak_limit_up_available'] and not r['limit_list_d_archive_rows'] for r in rows),
             'limit_list_d_archive_source':str(alternate/'source.json'),
             'limit_list_d_local_verified_at':alternate_source['local_verified_at'],
             'calendar_path':str(calendar),'calendar_sha256':hashlib.sha256(calendar.read_bytes()).hexdigest(),
             'kpl_archive_source':str(archive/'source.json'), 'kpl_archive_last_day':source['last_day'],
             'gap_file':str(path),'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
             'scope':'仅记录已有归档和尝试，ZT-ladder/东财和limit_list_d不是开盘啦原始榜单；后取得的历史文件不代表当时已知。'}
    # Do not silently count an unexamined successful API result as complete KPL data.
    successful = [(r['day'],r['kpl_live_attempt_files']) for r in rows if 'ok' in r['kpl_live_attempt_statuses'].split(';')]
    summary['unreviewed_live_success_days'] = successful
    (target/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return summary


if __name__ == '__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--end',required=True);args=p.parse_args()
    print(json.dumps(report(args.end),ensure_ascii=False))
