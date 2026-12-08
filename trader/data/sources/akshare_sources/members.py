"""Daily concept membership snapshots, using AKShare's existing pagination."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.error import URLError

from .collector import ROOT, TZ, read_snapshot
from ..live_market.adapter import _stdlib_request


class SourceAccessRejected(RuntimeError):
    """An explicit upstream access or rate-limit response; stop this run."""


class SourceDayChanged(RuntimeError):
    """A page was requested or received after the target day ended."""


def _get_public_page(url, params):
    """Use verified HTTPS without the failing AKShare requests.Session path."""
    from akshare.utils import http
    try:
        return _stdlib_request('GET', url, params=params, timeout=20,
                               headers={'Referer': 'https://quote.eastmoney.com/',
                                        'User-Agent': 'Mozilla/5.0'})
    except Exception as exc:
        # Preserve the official push2 disconnect/rate-limit classification.
        http._raise_if_push2_ban(url, exc)
        raise


def _check_access(response, payload):
    if response.status_code in (401, 403, 407, 412, 429):
        raise SourceAccessRejected(f'Upstream HTTP {response.status_code}')
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
        text = response.text.lower()
        denied = ('too many requests', 'rate limit', 'access denied', 'forbidden',
                  '请先登录', '登录后', '访问过于频繁', '权限不足', '验证码')
        if any(marker in text for marker in denied):
            raise SourceAccessRejected('Upstream returned an access/login/rate-limit message')
    response.raise_for_status()


def collect(day, codes=None, *, max_attempts=3, backoff_seconds=2.0):
    import akshare as ak
    from akshare.exceptions import RateLimitError
    import requests
    if not 1 <= max_attempts <= 5 or not 0 <= backoff_seconds <= 30:
        raise ValueError('invalid retry settings')
    if day != datetime.now(TZ).date().isoformat():
        raise ValueError('Concept membership is a current snapshot, not historical data')
    directory = read_snapshot(day, 'concepts', datetime.now(TZ))
    if not directory:
        raise ValueError('Missing dated concept directory')
    boards = {r['板块代码']: r['板块名称'] for r in directory['rows']}
    selected = list(codes) if codes is not None else list(boards)
    if any(code not in boards for code in selected):
        raise ValueError('Board code is absent from the actual directory')
    folder = ROOT / day / 'akshare_members'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / 'manifest.json'
    manifest = json.loads(path.read_text('utf8')) if path.exists() else dict(
        day=day, package_version=ak.__version__, directory_source=directory['source_path'],
        directory_available_at=directory['available_at'], directory_boards=len(boards), entries={})
    fetch = ak.stock_board_concept_cons_em.__globals__['fetch_paginated_data']
    original_page = fetch.__globals__['_get_page']
    consecutive_failures = 0
    stop_reason = None
    manifest['last_run'] = dict(started_at=datetime.now(TZ).isoformat(),
                                transport='urllib_verified_https', selected_boards=len(selected),
                                max_attempts=max_attempts, backoff_seconds=backoff_seconds,
                                status='running')

    def save():
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf8')
        tmp.replace(path)

    save()
    for code in selected:
        if datetime.now(TZ).date().isoformat() != day:
            stop_reason = 'source_day_changed'
            break
        prior = manifest['entries'].get(code)
        if prior and prior['status'] == 'available':
            continue
        for attempt in range(1, max_attempts+1):
            if datetime.now(TZ).date().isoformat() != day:
                stop_reason = 'source_day_changed'
                break
            entry = dict(code=code, name=boards[code], requested_at=datetime.now(TZ).isoformat(),
                         transport='urllib_verified_https', raw_responses=[], attempt_in_run=attempt,
                         status='running')
            if prior:
                entry['previous_attempts'] = prior.get('previous_attempts', []) + [
                    {k: v for k, v in prior.items() if k != 'previous_attempts'}]
            request_dir = folder / code / datetime.now(TZ).strftime('%H%M%S%f')
            request_dir.mkdir(parents=True, exist_ok=False)
            manifest['entries'][code] = entry
            save()

            def record(url, params):
                if datetime.now(TZ).date().isoformat() != day:
                    raise SourceDayChanged('Source request day changed during pagination')
                response = _get_public_page(url, params)
                observed = datetime.now(TZ).isoformat()
                name = f'page-{len(entry["raw_responses"])+1:03d}.body'
                (request_dir / name).write_bytes(response.content)
                try:
                    payload = response.json()
                except ValueError:
                    payload = None
                raw = payload.get('data') if isinstance(payload, dict) else None
                raw = raw if isinstance(raw, dict) else {}
                entry['raw_responses'].append(dict(file=str((request_dir/name).relative_to(folder)),
                    url=url, params=dict(params), observed_at=observed, status=response.status_code,
                    sha256=sha256(response.content).hexdigest(),
                    total=raw.get('total'), received_rows=len(raw.get('diff') or [])))
                save()
                if datetime.fromisoformat(observed).astimezone(TZ).date().isoformat() != day:
                    raise SourceDayChanged('Source page was received after the target day')
                _check_access(response, payload)
                return response

            retryable = False
            try:
                fetch.__globals__['_get_page'] = record
                frame = ak.stock_board_concept_cons_em(symbol=code)
                target = request_dir / 'members.json'
                target.write_text(frame.to_json(orient='records', force_ascii=False), encoding='utf8')
                totals = {r['total'] for r in entry['raw_responses'] if r['total'] is not None}
                complete = (bool(len(frame)) and totals == {len(frame)}
                            and frame['代码'].nunique() == len(frame)
                            and sum(r['received_rows'] for r in entry['raw_responses']) == len(frame))
                entry.update(status='available' if complete else 'partial_or_empty', rows=len(frame),
                             file=str(target.relative_to(folder)), complete=complete,
                             supplier_total=next(iter(totals)) if len(totals)==1 else None,
                             data_sha256=sha256(target.read_bytes()).hexdigest())
            except Exception as exc:
                entry.update(status='failed', error_type=type(exc).__name__, error=str(exc))
                if isinstance(exc, SourceDayChanged):
                    stop_reason = 'source_day_changed'
                elif isinstance(exc, (SourceAccessRejected, RateLimitError)):
                    stop_reason = 'upstream_access_or_rate_limit_rejected'
                else:
                    retryable = isinstance(exc, (TimeoutError, ConnectionError, URLError,
                        requests.exceptions.Timeout, requests.exceptions.ConnectionError))
                    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
                        retryable = 500 <= exc.response.status_code < 600
            finally:
                fetch.__globals__['_get_page'] = original_page
            entry['available_at'] = datetime.now(TZ).isoformat()
            entry['retryable'] = retryable
            manifest['entries'][code] = entry
            save()
            if entry['status']=='available' or stop_reason or not retryable or attempt==max_attempts:
                break
            delay = backoff_seconds * 2**(attempt-1)
            entry['retry_delay_seconds'] = delay
            save()
            prior = entry
            time.sleep(delay)
        if stop_reason:
            break
        consecutive_failures = consecutive_failures + 1 if entry['status']!='available' else 0
        if stop_reason:
            break
        if consecutive_failures >= 3:
            stop_reason = 'three_consecutive_source_failures'
            break
        time.sleep(0.5)
    available = sum(e['status'] == 'available' for e in manifest['entries'].values())
    manifest['last_run'].update(status='finished', completed_at=datetime.now(TZ).isoformat(),
                                available_boards=available, stop_reason=stop_reason)
    save()
    return dict(day=day, path=str(path), directory_boards=len(boards), available_boards=available,
                attempted_boards=len(manifest['entries']),
                member_rows=sum(e.get('rows', 0) for e in manifest['entries'].values()
                                if e['status']=='available'),
                stop_reason=stop_reason,
                status='available' if available == len(boards) else 'partial')


def read_board(day, code, as_of):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    if day > cutoff.astimezone(TZ).date().isoformat():
        return None
    path = ROOT / day / 'akshare_members' / 'manifest.json'
    if not path.exists():
        return None
    manifest = json.loads(path.read_text('utf8'))
    entry = manifest['entries'].get(code)
    if not entry or entry['status'] != 'available' or datetime.fromisoformat(entry['available_at']) > cutoff:
        return None
    return dict(code=code, name=entry['name'], available_at=entry['available_at'], source_path=str(path),
                rows=json.loads((path.parent / entry['file']).read_text('utf8')))


def context(day, as_of, codes=()):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    path = ROOT / day / 'akshare_members' / 'manifest.json'
    if not path.exists() or day > cutoff.astimezone(TZ).date().isoformat():
        return dict(status='not_available_at_cutoff', available_boards=0, boards=[])
    manifest = json.loads(path.read_text('utf8'))
    available = [e for e in manifest['entries'].values() if e['status']=='available'
                 and datetime.fromisoformat(e['available_at'])<=cutoff]
    result = dict(status='available' if len(available)==manifest['directory_boards'] else
                  'partial' if available else 'not_available_at_cutoff',
                  available_boards=len(available), directory_boards=manifest['directory_boards'],
                  source_path=str(path), boards=[],
                  scope='当日实际获得的概念目录及成分；目录含昨日涨停等统计板块。成员覆盖只对完整分页成功的板块计数，不能倒填历史成分。')
    for code in list(codes)[:8]:
        packet = read_board(day, code, cutoff)
        if not packet:
            continue
        result['boards'].append(dict(code=code, name=packet['name'], available_at=packet['available_at'],
            member_count=len(packet['rows']),
            leaders=[{k:r.get(k) for k in ('代码','名称','涨跌幅','成交额')} for r in packet['rows'][:5]]))
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--codes', nargs='+')
    parser.add_argument('--max-attempts', type=int, default=3)
    parser.add_argument('--backoff-seconds', type=float, default=2.0)
    args = parser.parse_args()
    result = collect(args.day, args.codes, max_attempts=args.max_attempts, backoff_seconds=args.backoff_seconds)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['status']=='available' else 1)
