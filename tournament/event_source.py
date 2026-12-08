"""Timestamped issuer announcements for replay and prospective tournament questions.

Forward disclosure window: (previous trading day 20:10, current day 20:10].
The actual collection must finish no later than the supplied cutoff.
No date-only announcement is promoted to a guessed disclosure clock.
"""
from __future__ import annotations

import bisect
import gzip
import importlib.util
import json
import re
import time
from datetime import date, datetime, time as day_time, timedelta, timezone
from functools import lru_cache
from pathlib import Path

import requests
from forward_ops import require_window

TZ = timezone(timedelta(hours=8))
BASE = Path('E:/XUNTIAN/workspace/private/research/market-patterns-20261105')
PROVIDER = Path('E:/XUNTIAN/workspace/private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider')
ARCHIVES = (BASE/'grid/inputs/announcement-archive', BASE/'announcement-source/public-categories')
OBSERVATIONS = BASE/'forward/observations'
CALENDAR = PROVIDER/'calendars/day_future.txt'
HISTORY_START = date(2020, 8, 1)
HISTORY_END = date(2026, 11, 4)
ARCHIVE_URL = 'https://np-anotice-stock.eastmoney.com/api/security/ann'
FORECAST_URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
SECTIONS = {'重大合同': (5, 7), '资产重组及回购': (6, 0), '持股变动': (7, 0), '业绩预告': (1, 5)}
_cache = {}

spec = importlib.util.spec_from_file_location('xuntian_existing_announcement_inputs', BASE/'announcement_inputs.py')
_existing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(_existing)


class SourceUnavailable(RuntimeError):
    """Source, coverage, or disclosure-time evidence is insufficient."""


def _time(value):
    if not isinstance(value, str):
        raise ValueError('cutoff must be an ISO timestamp with Beijing offset')
    try:
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('invalid ISO timestamp') from exc
    if value.tzinfo is None or value.utcoffset() != timedelta(hours=8):
        raise ValueError('cutoff must have Beijing UTC+08:00 offset')
    return value.astimezone(TZ)


def _disclosure(row):
    """Conservatively use the later of actual display/production clocks."""
    times = []
    for field in ('display_time', 'eiTime'):
        raw = row.get(field)
        if not isinstance(raw, str) or len(raw) < 19:
            continue
        match = re.match(r'^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:[.:](\d{1,6}))?', raw)
        if not match:
            continue
        if match[2] == '00:00:00' and not (match[3] and int(match[3])):
            continue
        try:
            formatted = match[1]+'T'+match[2]+('.'+match[3] if match[3] else '')
            times.append((datetime.fromisoformat(formatted).replace(tzinfo=TZ), field))
        except ValueError:
            continue
    return max(times, default=(None, None))


def _symbol(issuer):
    code = str(issuer.get('stock_code') or '')
    types = set(str(issuer.get('ann_type') or '').split(','))
    if 'A' not in types:
        return None
    if re.fullmatch(r'6\d{5}', code):
        return 'SH'+code
    if re.fullmatch(r'(00|30)\d{4}', code):
        return 'SZ'+code
    if re.fullmatch(r'[489]\d{5}', code):
        return 'BJ'+code
    return None


def _event(row, issuer, *, actual_seen=None, forecast_keys=()):
    disclosed, field = _disclosure(row)
    symbol = _symbol(issuer)
    title = row.get('title') or ''
    ident = row.get('art_code')
    if not disclosed or not symbol or not ident or not title:
        return None
    category = _existing.category(title)
    forecast = False
    if not category and '业绩预告' in title:
        period = _existing.report_period(title)
        key = (str(row.get('notice_date') or '')[:10], symbol[2:], period)
        if (period and key in forecast_keys and not re.search(_existing.EXCLUDE+r'|更正|修正|致歉|风险|业绩预告的说明|承诺', title)):
            category, forecast = '业绩预增', True
    if category not in ('回购', '业绩预增', '中标', '增持', '减持'):
        return None
    if category in ('回购', '增持', '减持') and re.search(r'(?:回购|增持|减持).{0,12}(?:H股|港股)', title, re.I):
        return None
    visible = max(disclosed, actual_seen) if actual_seen else disclosed
    source = {'provider':'东方财富公告索引', 'url':f'https://pdf.dfcfw.com/pdf/H2_{ident}_1.pdf',
              'title':title, 'disclosure_clock_field':field, 'disclosure_at':disclosed.isoformat(),
              'notice_date':str(row.get('notice_date') or '')[:10] or None,
              'local_observed_at':actual_seen.isoformat() if actual_seen else None}
    if forecast:
        source['classification_source'] = FORECAST_URL
        source['classification_observed_at'] = actual_seen.isoformat()
    return {'symbol':symbol, 'category':category, 'id':str(ident), 'visible_at':visible.isoformat(), 'source':source}


@lru_cache(maxsize=1)
def _calendar():
    try:
        days = CALENDAR.read_text(encoding='utf-8-sig').splitlines()
        if not days or days != sorted(set(days)):
            raise ValueError('calendar not ordered')
        return days
    except (OSError, ValueError) as exc:
        raise SourceUnavailable('trading calendar unavailable') from exc


def _window(day, cutoff, mode='replay'):
    try:
        day = date.fromisoformat(day)
    except (ValueError, TypeError) as exc:
        raise ValueError('day must be YYYY-MM-DD') from exc
    cutoff = _time(cutoff)
    if mode == 'forward':
        require_window(day.isoformat(), cutoff)
    elif cutoff.date() != day:
        raise ValueError('cutoff must fall on the specified Beijing calendar day')
    days = _calendar(); i = bisect.bisect_left(days, day.isoformat())
    if i == 0 or i >= len(days) or days[i] != day.isoformat():
        raise SourceUnavailable('day is not in the local trading calendar')
    previous = date.fromisoformat(days[i-1])
    return day, datetime.combine(previous, cutoff.timetz()), cutoff


@lru_cache(maxsize=1)
def _historical():
    records = {}; missing = []
    y, m = 2020, 8
    while (y, m) <= (2026, 11):
        prefix = f'{y:04d}-{m:02d}'
        directory = ARCHIVES[0] if (y, m) < (2024, 1) else ARCHIVES[1]
        for section in SECTIONS:
            path = directory/f'{prefix}-{section}.json.gz'
            if not path.exists():
                missing.append(prefix+':'+section);continue
            try:
                with gzip.open(path, 'rt', encoding='utf-8') as file:
                    rows = json.load(file)
                if not isinstance(rows, list):raise ValueError('invalid archive')
                for row in rows:
                    for issuer in row.get('codes') or ():
                        event = _event(row, issuer)
                        if event:
                            records[(event['symbol'], event['category'], event['id'])] = event
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise SourceUnavailable('historical announcement archive unreadable') from exc
        y, m = (y+1, 1) if m == 12 else (y, m+1)
    if missing:
        raise SourceUnavailable('historical archive missing sections: '+', '.join(missing[:8]))
    ordered = sorted(records.values(), key=lambda r:(r['visible_at'], r['symbol'], r['category'], r['id']))
    return [r['visible_at'] for r in ordered], ordered


def _pages(url, args, *, data_key):
    """Demand successful complete pagination; an empty valid page is not a failure."""
    result = []; page = 1; seen_ids = set()
    while page <= 400:
        params = dict(args, **({'page_index':page} if data_key=='list' else {'pageNumber':page}))
        try:
            response = requests.get(url, params=params, timeout=(7, 20))
            response.raise_for_status(); payload = response.json()
            if payload.get('success') in (False, 0):raise ValueError('provider rejected request')
            data = payload.get('data') if data_key=='list' else payload.get('result')
            if data_key=='data' and data is None:
                if payload.get('success') is True and payload.get('code') == 0:
                    return result
                raise ValueError('ambiguous empty response')
            if not isinstance(data, dict) or not isinstance(data.get(data_key), list):raise ValueError('incomplete response')
            items = data[data_key]
            total = int(data['total_hits']) if data_key=='list' else int(data.get('count', len(items)))
            pages = (total+99)//100 if data_key=='list' else int(data.get('pages', 1))
            if not items and total>0:raise ValueError('missing page')
            if data_key == 'list':
                ids = [r.get('art_code') for r in items if isinstance(r,dict) and r.get('art_code')]
                if page>1 and ids and not set(ids)-seen_ids:raise ValueError('repeated page')
                seen_ids.update(ids)
            result.extend(items)
            if page >= pages:
                if len(result)<total:raise ValueError('incomplete page count')
                return result
            page += 1
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            raise SourceUnavailable('announcement source unavailable or pagination incomplete') from exc
    raise SourceUnavailable('announcement source exceeded pagination limit')


def _buyback_bundle(day, begin):
    """Reuse a complete daily buyback snapshot when its query cutoff is provable."""
    if begin.date() < day-timedelta(days=6):
        return None
    nominal_end = datetime.combine(day, day_time(20, 10), TZ)
    for path in sorted(OBSERVATIONS.glob(day.isoformat()+'T*.json.gz'), reverse=True):
        try:
            with gzip.open(path, 'rt', encoding='utf-8') as file:
                batch = json.load(file)
            if batch.get('day') != day.isoformat() or batch.get('session') is not True or not isinstance(batch.get('buybacks'),list):
                continue
            observed = _time(batch.get('observed_at'))
            if observed < nominal_end or observed > datetime.now(TZ):
                continue
            items=batch['buybacks']
            # The current collector records completion but not the query's own
            # cutoff. A later included announcement proves that its cutoff was
            # after 20:10; optional explicit cutoff metadata also supplies proof.
            explicit=batch.get('buybacks_cutoff_at')
            if explicit and _time(explicit)>observed:raise ValueError('query cutoff exceeds observation time')
            proved=bool(explicit and _time(explicit)>=nominal_end)
            for row in items:
                if not isinstance(row,dict) or not all(row.get(k) for k in ('id','symbol','title','url','visible_at')):
                    raise ValueError('malformed buyback snapshot')
                visible=_time(row['visible_at'])
                if visible>observed:raise ValueError('observation predates disclosed source')
                if visible>nominal_end:proved=True
            if not proved:
                continue
            events=[]
            for row in items:
                symbol=row['symbol'];title=row['title'];disclosed=_time(row['visible_at'])
                if not re.fullmatch(r'(?:SH6\d{5}|SZ(?:00|30)\d{4}|BJ[489]\d{5})',symbol):continue
                if _existing.category(title)!='回购' or re.search(r'回购.{0,12}(?:H股|港股)',title,re.I):continue
                events.append({'symbol':symbol,'category':'回购','id':str(row['id']),'visible_at':observed.isoformat(),
                  'source':{'provider':'东方财富公告索引（既有收盘采集包）','url':row['url'],'title':title,
                            'disclosure_clock_field':'buybacks.visible_at','disclosure_at':disclosed.isoformat(),
                            'notice_date':str(row.get('day') or '')[:10] or None,
                            'local_observed_at':observed.isoformat(),'observation_path':str(path)}})
            return events
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return None


def _fetch_forward(day, begin):
    start = begin.date()-timedelta(days=7)
    end = day+timedelta(days=1)
    rows = []
    buybacks = _buyback_bundle(day, begin)
    for name, (top, sub) in SECTIONS.items():
        if name == '资产重组及回购' and buybacks is not None:
            continue
        args = {'ann_type':'A','begin_time':str(start),'end_time':str(end),'page_size':100,
                'client_source':'web','f_node':top,'s_node':sub}
        rows.extend(_pages(ARCHIVE_URL, args, data_key='list'))
    args = {'reportName':'RPT_PUBLIC_OP_NEWPREDICT',
            'columns':'SECURITY_CODE,NOTICE_DATE,REPORT_DATE,PREDICT_TYPE,PREDICT_FINANCE',
            'filter':f'''(NOTICE_DATE>='{start}')(NOTICE_DATE<='{end}')(PREDICT_TYPE="预增")(PREDICT_FINANCE="归属于上市公司股东的净利润")''',
            'pageSize':100,'sortColumns':'NOTICE_DATE,SECURITY_CODE,REPORT_DATE','sortTypes':'1,1,1','source':'WEB','client':'WEB'}
    forecasts = _pages(FORECAST_URL, args, data_key='data')
    keys = {(str(r.get('NOTICE_DATE') or '')[:10], str(r.get('SECURITY_CODE') or ''), str(r.get('REPORT_DATE') or '')[:10]) for r in forecasts}
    observed = datetime.now(TZ)
    unique = {(r['symbol'],r['category'],r['id']):r for r in (buybacks or [])}
    for row in rows:
        for issuer in row.get('codes') or ():
            event = _event(row, issuer, actual_seen=observed, forecast_keys=keys)
            if event:
                unique[(event['symbol'], event['category'], event['id'])] = event
    return observed, list(unique.values())


def prepare_forward(day):
    """Collect the current day's live sources before the caller fixes its cutoff."""
    try:
        day = date.fromisoformat(day)
    except (TypeError, ValueError) as exc:
        raise ValueError('day must be YYYY-MM-DD') from exc
    now = datetime.now(TZ)
    try:
        require_window(day.isoformat(), now)
    except ValueError as error:
        raise SourceUnavailable(str(error)) from error
    nominal_end = datetime.combine(day, day_time(20, 10), TZ)
    if now < nominal_end:
        raise SourceUnavailable('forward disclosure window has not closed at 20:10')
    days = _calendar(); i = bisect.bisect_left(days, day.isoformat())
    if i == 0 or i >= len(days) or days[i] != day.isoformat():
        raise SourceUnavailable('day is not in the local trading calendar')
    previous = date.fromisoformat(days[i-1]); begin = datetime.combine(previous, day_time.min, TZ)
    observed, records = _fetch_forward(day, begin)
    _cache[(str(day), str(previous))] = (time.monotonic(), observed, records)
    return {'day':str(day), 'observed_at':observed.isoformat(), 'cached_events':len(records)}


def events_for(day, cutoff, mode):
    """Return visible issuer events; raise SourceUnavailable if a source is incomplete.

    Replay uses source production/display clocks and never infers a time from a date.
    Forward additionally requires the live observation to occur by the supplied cutoff.
    A caller may retry with a later actual cutoff after a just-completed collection.
    """
    try:
        day, begin, end = _window(day, cutoff, mode)
    except ValueError as error:
        if mode == 'forward':
            raise SourceUnavailable(str(error)) from error
        raise
    if mode == 'replay':
        if day < HISTORY_START or end.date() > HISTORY_END:
            raise SourceUnavailable('replay window outside complete local historical archive')
        truncated = begin.date() < HISTORY_START
        if truncated:
            begin = datetime.combine(HISTORY_START, day_time.min, TZ) - timedelta(microseconds=1)
        stamps, records = _historical()
        left = bisect.bisect_right(stamps, begin.isoformat()); right = bisect.bisect_right(stamps, end.isoformat())
        result = records[left:right]
        if truncated:
            result = [{**r, 'source':{**r['source'], 'window_start_truncated_to':HISTORY_START.isoformat()}} for r in result]
        return result
    if mode != 'forward':
        raise ValueError('mode must be replay or forward')
    try:
        require_window(day.isoformat(), datetime.now(TZ))
    except ValueError as error:
        raise SourceUnavailable(str(error)) from error
    nominal_begin = datetime.combine(begin.date(), day_time(20, 10), TZ)
    nominal_end = datetime.combine(day, day_time(20, 10), TZ)
    if end < nominal_end or datetime.now(TZ) < nominal_end:
        raise SourceUnavailable('forward disclosure window has not closed at 20:10')
    key = (str(day), begin.date().isoformat())
    cached = _cache.get(key)
    if cached is None:
        observed, records = _fetch_forward(day, begin)
        _cache[key] = (time.monotonic(), observed, records)
    else:
        _, observed, records = cached
    if observed < nominal_end:
        raise SourceUnavailable('source was collected before the disclosure window closed')
    if observed > end:
        raise SourceUnavailable('source was collected after cutoff; retry with a later actual cutoff')
    # Use source disclosure time for membership; this prevents old backfills from
    # becoming new events merely because the local collection just occurred.
    return sorted((r for r in records if nominal_begin < _time(r['source']['disclosure_at']) <= nominal_end and _time(r['visible_at']) <= end),
                  key=lambda r:(r['visible_at'],r['symbol'],r['category'],r['id']))
