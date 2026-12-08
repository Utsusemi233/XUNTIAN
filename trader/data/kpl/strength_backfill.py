"""Backfill native strength for one already archived ranking, one board at a time."""
from __future__ import annotations
import argparse
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from . import collector, market_features as market, strength_history


def collect(selection_day, priority):
    date.fromisoformat(selection_day)
    now = datetime.now(market.TZ)
    day = now.date().isoformat()
    sector = collector.read_sectors(selection_day, now.isoformat())
    if not sector:
        raise ValueError('complete archived ranking not available')
    rows = sector['rows']
    by_code = {str(r['code']):r for r in rows}
    if len(by_code) != len(rows) or any(c not in by_code for c in priority):
        raise ValueError('priority must contain unique codes from the ranking')
    codes = list(dict.fromkeys(priority)) + [str(r['code']) for r in rows if str(r['code']) not in priority]
    previous = {}
    for path in sorted(market.ROOT.glob('*/kpl_strength_history/*/manifest.json')):
        m = json.loads(path.read_text(encoding='utf8'))
        if m.get('status') != 'boundary_observed' or m.get('board') not in by_code:
            continue
        source = Path(m['source_file'])
        if source.exists() and sha256(source.read_bytes()).hexdigest() == m.get('sha256'):
            previous[m['board']] = (path, m)
    index = strength_history.PageIndex(day)
    run = market.ROOT / day / 'kpl_strength_history' / ('batch-' + now.strftime('%Y%m%dT%H%M%S%f%z'))
    run.mkdir(parents=True, exist_ok=False)
    report = dict(selection_day=selection_day, selection_source=sector['source_path'],
                  selection_available_at=sector['available_at'], ranking_boards=len(rows),
                  priority_codes=priority, started_at=now.isoformat(), status='running',
                  entries=[], scope='仅原生曲线；零值保留，含义未核；曲线原值与排名强度分列；历史点非当时取得证明')
    path = run / 'manifest.json'
    def save():
        tmp = run / 'manifest.tmp'
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
        tmp.replace(path)
    save()
    consecutive_failures = 0
    for code in codes:
        if datetime.now(market.TZ).date().isoformat() != day:
            report['stop_reason'] = 'source_day_changed'
            break
        row = by_code[code]
        if code in previous:
            source_path, packet = previous[code]
            entry = dict(code=code, name=row['name'], ranking_position=row['response_position'],
                         priority=code in priority, status='reused', source_path=str(source_path),
                         available_at=packet['available_at'], rows=packet['rows'], earliest=packet['earliest'],
                         latest=packet['latest'], zero_count=packet['zero_count'])
            consecutive_failures = 0
        else:
            packet = strength_history.capture_history(day, code, selection_day=selection_day, page_index=index)
            manifests = sorted((market.ROOT / day / 'kpl_strength_history').glob('*/manifest.json'))
            match = [p for p in manifests if str(p.parent / 'strength.csv') == packet['source_file']]
            if len(match) != 1:
                raise RuntimeError('history artifact not located')
            entry = dict(code=code, name=row['name'], ranking_position=row['response_position'],
                         priority=code in priority, status=packet['status'], source_path=str(match[0]),
                         available_at=packet['available_at'], rows=packet['rows'], earliest=packet['earliest'],
                         latest=packet['latest'], zero_count=packet['zero_count'], failure=packet['failure'])
            consecutive_failures = 0 if packet['status'] == 'boundary_observed' else consecutive_failures + 1
        report['entries'].append(entry)
        report['updated_at'] = datetime.now(market.TZ).isoformat()
        save()
        print(json.dumps(entry, ensure_ascii=False), flush=True)
        failure = entry.get('failure') or {}
        if failure.get('status') in ('login_required', 'upstream_error'):
            report['stop_reason'] = failure['status']
            break
        if consecutive_failures >= 3:
            report['stop_reason'] = 'three_consecutive_incomplete_boards'
            break
    report['status'] = 'complete' if len(report['entries']) == len(codes) else 'partial'
    report['finished_at'] = datetime.now(market.TZ).isoformat()
    save()
    return dict(manifest=str(path), status=report['status'], boards=len(report['entries']),
                stop_reason=report.get('stop_reason'))


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--selection-day', required=True)
    parser.add_argument('--priority', nargs='*', default=[])
    args=parser.parse_args()
    print(json.dumps(collect(args.selection_day,args.priority),ensure_ascii=False),flush=True)
