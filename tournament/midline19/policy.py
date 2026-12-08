"""Official policy dates -> a descriptive, non-optimised SH/SZ regime column (#25-C)."""
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from hashlib import sha256
from html import unescape
from pathlib import Path
import argparse
import json
import re
import sys

import pandas as pd

LOCAL = Path(__file__).resolve().parent
ENV = LOCAL.parent.parent / 'trader/env'
POLICY = ENV / 'policy'
sys.path.insert(0, str(LOCAL))
from inputs import TZ

REGIME_COLUMNS = ['regime_id', 'regime_name', 'regime_start_day', 'regime_event_ids',
                  'regime_clock_basis', 'policy_catalog_version']
BASE_ID = 'CN-A-PRE20200301'


def load_catalog(path=POLICY / 'events.json'):
    return json.loads(Path(path).read_text('utf-8-sig'))


def first_usable_date(event):
    """No intraday publication time is invented from a date-only official page."""
    if not event['regime_eligible'] or event['effective_date'] is None:
        return None
    effective = date.fromisoformat(event['effective_date'])
    # All archived publication clocks here have date precision. Requiring the
    # following calendar day also prevents a later confirmation leaking backward.
    known = date.fromisoformat(event['evidence_available_date']) + timedelta(days=1)
    if event['effective_timing'] == 'after_close':
        effective += timedelta(days=1)
    return max(effective, known).isoformat()


def transitions(calendar, catalog=None):
    catalog = catalog or load_catalog()
    calendar = sorted(set(calendar))
    grouped = {}
    for event in catalog['events']:
        usable = first_usable_date(event)
        if usable is None:
            continue
        i = bisect_left(calendar, usable)
        if i == len(calendar):
            continue
        grouped.setdefault(calendar[i], []).append(event)
    rows = []
    for day, events in sorted(grouped.items()):
        events = sorted(events, key=lambda e: e['event_id'])
        rows.append(dict(regime_id='CN-A-' + day.replace('-', ''), regime_start_day=day,
                         regime_name='＋'.join(e['title'] for e in events),
                         regime_event_ids=json.dumps([e['event_id'] for e in events], ensure_ascii=False)))
    return rows


def regime_rows(days, calendar, catalog=None):
    """One consecutive phase per date; never cross product policy flags or outcomes."""
    catalog = catalog or load_catalog()
    phases = transitions(calendar, catalog)
    starts = [r['regime_start_day'] for r in phases]
    result = []
    for day in days:
        i = bisect_right(starts, day) - 1
        row = (dict(phases[i]) if i >= 0 else
               dict(regime_id=BASE_ID, regime_start_day='2020-01-01',
                    regime_name='2020年初既有制度', regime_event_ids='[]'))
        result.append(dict(day=day, **row,
                           regime_clock_basis='official_publication_date_reconstruction_next_session',
                           policy_catalog_version=catalog['version']))
    return pd.DataFrame(result, columns=['day'] + REGIME_COLUMNS)


def attach_regimes(frame, calendar=None, catalog=None):
    """Used by the existing environment producer, without changing its 16 cells."""
    if calendar is None:
        bars = pd.read_parquet(LOCAL / 'bars.parquet', columns=['symbol', 'day'])
        calendar = bars.loc[bars.symbol.eq('SH000300') & bars.day.ge('2020-01-01'), 'day'].tolist()
    frame = frame.drop(columns=REGIME_COLUMNS, errors='ignore')
    return frame.merge(regime_rows(frame.day.tolist(), calendar, catalog), on='day', how='left', validate='one_to_one')


def regime_for(day, path=POLICY / 'by_day.parquet'):
    """Exact date -> regime row; absent or future dates are not forward-filled."""
    frame = pd.read_parquet(path)
    row = frame.loc[frame.day.eq(day)]
    return row.iloc[0].to_dict() if len(row) == 1 else None


def cache_sources(catalog, out=POLICY):
    """Archive each referenced official original once; no network in daily labeling."""
    import requests
    source_dir = out / 'sources'
    source_dir.mkdir(parents=True, exist_ok=True)
    urls = sorted({u for e in catalog['events'] for u in e['sources']})

    def fetch(url):
        key = sha256(url.encode()).hexdigest()[:16]
        meta_path = source_dir / (key + '.json')
        if meta_path.exists():
            old = json.loads(meta_path.read_text('utf8'))
            return old
        observed = datetime.now(TZ).isoformat()
        try:
            response = requests.get(url, timeout=25, headers={'User-Agent': 'Mozilla/5.0'})
            observed = datetime.now(TZ).isoformat()
            body = response.content
            suffix = '.pdf' if body.startswith(b'%PDF') else '.html'
            raw = key + suffix
            (source_dir / raw).write_bytes(body)
            if suffix == '.html':
                encoding = 'utf8' if b'utf-8' in body[:8000].lower() or b'utf8' in body[:8000].lower() else response.apparent_encoding
                html = body.decode(encoding or 'utf8', errors='replace')
                plain = unescape(re.sub('<[^>]+>', ' ', re.sub(r'<(script|style)\b[^>]*>.*?</\1>', '', html, flags=re.I | re.S)))
                (source_dir / (key + '.txt')).write_text(re.sub(r'\s+', ' ', plain).strip(), encoding='utf8')
            meta = dict(url=url, final_url=response.url, observed_at=observed, status=response.status_code,
                        raw_file=raw, sha256=sha256(body).hexdigest(), bytes=len(body))
        except requests.RequestException as exc:
            meta = dict(url=url, observed_at=observed, status='fetch_failed', error=str(exc))
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf8')
        return meta

    with ThreadPoolExecutor(max_workers=4) as pool:
        sources = list(pool.map(fetch, urls))
    pd.DataFrame(sources).to_csv(out / 'sources.csv', index=False, encoding='utf-8-sig')
    return sources


def source_coverage(out, catalog):
    """Keep HTTP originals and parsed official-page fallbacks distinguishable."""
    path = out / 'sources.csv'
    if not path.exists():
        return {}
    sources = pd.read_csv(path)
    web = {}
    for file in sorted((out / 'sources').glob('web-verification-*.json')):
        evidence = json.loads(file.read_text('utf8'))
        for block in re.split(r'\n-{20,}\n', evidence['result']):
            if 'Total lines:' not in block:
                continue
            for url in sources.url:
                if '(' + url + ')' in block:
                    web[url] = str(file.relative_to(out))
    sources['web_parsed_file'] = sources.url.map(web)
    raw = sources.status.astype(str).eq('200')
    sources['local_evidence_available'] = raw | sources.web_parsed_file.notna()
    sources.to_csv(path, index=False, encoding='utf-8-sig')
    known = set(sources.loc[sources.local_evidence_available, 'url'])
    return dict(source_urls=len(sources), raw_html_sources=int(raw.sum()),
                web_parsed_fallback_sources=int((~raw & sources.web_parsed_file.notna()).sum()),
                uncached_secondary_urls=sources.loc[~sources.local_evidence_available, 'url'].tolist(),
                events_without_local_official_evidence=[e['event_id'] for e in catalog['events'] if not set(e['sources']) & known])


def build(out=POLICY, env=ENV, local=LOCAL, fetch=False):
    out, env, local = Path(out), Path(env), Path(local)
    catalog = load_catalog(out / 'events.json')
    if fetch:
        sources = cache_sources(catalog, out)
        print(json.dumps(dict(source_count=len(sources), cached_ok=sum(r['status'] == 200 for r in sources)), ensure_ascii=False), flush=True)
    bars = pd.read_parquet(local / 'bars.parquet', columns=['symbol', 'day'])
    calendar = sorted(bars.loc[bars.symbol.eq('SH000300') & bars.day.between('2020-01-01', catalog['as_of_date']), 'day'].unique())
    daily = regime_rows(calendar, calendar, catalog)
    daily.to_parquet(out / 'by_day.parquet', index=False)
    daily.to_csv(out / 'by_day.csv', index=False, encoding='utf-8-sig')
    phases = daily.groupby(REGIME_COLUMNS, dropna=False).day.agg(['min', 'max', 'count']).reset_index()
    phases = phases.rename(columns={'min': 'first_day', 'max': 'last_day', 'count': 'sessions'}).sort_values('first_day')
    phases.to_csv(out / 'regimes.csv', index=False, encoding='utf-8-sig')
    event_rows = []
    for event in catalog['events']:
        row = {k: v for k, v in event.items() if k != 'sources'}
        row['source_urls'] = json.dumps(event['sources'], ensure_ascii=False)
        usable = first_usable_date(event)
        row['earliest_usable_date'] = usable
        i = bisect_left(calendar, usable) if usable is not None else len(calendar)
        row['regime_start_day'] = calendar[i] if i < len(calendar) else None
        row['status_asof'] = ('outside_SH_SZ_scope' if event['event_id'] == 'bse-open-2021' else
                             'effective_date_unknown' if event['effective_date'] is None else
                             'not_yet_effective' if event['effective_date'] > catalog['as_of_date'] else 'effective')
        event_rows.append(row)
    pd.DataFrame(event_rows).to_csv(out / 'events.csv', index=False, encoding='utf-8-sig')
    # Backfill ONLY this descriptive column. Existing labels and exams are reused.
    path = env / 'labels.parquet'
    old = pd.read_parquet(path)
    labeled = attach_regimes(old, calendar, catalog)
    pd.testing.assert_frame_equal(old.drop(columns=REGIME_COLUMNS, errors='ignore'), labeled.drop(columns=REGIME_COLUMNS))
    temp = env / 'labels.policy.tmp.parquet'
    labeled.to_parquet(temp, index=False)
    temp.replace(path)
    at = datetime.now(TZ).isoformat()
    meta = dict(version=catalog['version'], generated_at=at, policy_as_of=catalog['as_of_date'],
                daily_first=calendar[0], daily_last=calendar[-1], daily_rows=len(daily), regimes=len(phases),
                environment_first=old.day.min(), environment_last=old.day.max(), environment_rows=len(old),
                events=len(event_rows), unimplemented_event_ids=[r['event_id'] for r in event_rows if r['status_asof'] == 'not_yet_effective'],
                consumers=['workspace/tournament/midline19/environment.py:make_labels', 'workspace/trader/env/labels.parquet'],
                clock_basis=catalog['historical_clock_basis'],
                policy='Sequential descriptive boundaries only; no returns used; no change to fixed exam files or 16-cell values.')
    meta.update(source_coverage(out, catalog))
    (out / 'coverage.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf8')
    print(json.dumps(meta, ensure_ascii=False), flush=True)
    return meta


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--fetch', action='store_true')
    args = parser.parse_args()
    build(fetch=args.fetch)
