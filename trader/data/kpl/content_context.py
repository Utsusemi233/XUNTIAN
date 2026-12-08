"""Bounded, as-observed KPL announcement and review context."""
from __future__ import annotations

import argparse
from datetime import date, datetime
import json
from pathlib import Path

from . import content_features as content


# Each entry is a previously observed read-only request, using its first page.
KINDS = (
    'notice_center', 'notice_merger', 'notice_dividend', 'notice_transfer',
    'notice_contract', 'notice_increase', 'notice_decrease', 'notice_earnings',
    'flash_important', 'flash_ai', 'review_bright', 'review_drawdown',
    'review_sectors', 'review_market', 'sentiment_live_news',
)
NAMES = {
    'notice_center':'公告中心分类标题', 'notice_merger':'并购重组明细',
    'notice_dividend':'分红明细', 'notice_transfer':'股权转让明细',
    'notice_contract':'中标合作明细', 'notice_increase':'增持回购明细',
    'notice_decrease':'减持明细', 'notice_earnings':'业绩披露明细',
    'flash_important':'重要快讯', 'flash_ai':'平台 AI 解读分类',
    'review_bright':'盘面亮点', 'review_drawdown':'盘面回撤',
    'review_sectors':'板块复盘', 'review_market':'市场复盘',
    'sentiment_live_news':'市场情绪新闻',
}
GROUPS = {'BGCZ':'并购重组','YJPL':'业绩披露','FHSZ':'分红送转',
          'ZCJC':'增持减持','GQZR':'股权转让','ZBHZ':'中标合作'}


def _time(value):
    result = datetime.fromisoformat(value) if isinstance(value, str) else value
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('as_of requires timezone')
    return result


def _params(kind, focus_date=''):
    return content.request_spec(kind, focus_date=focus_date)[1]


def _matches(entry, kind, expected):
    if entry.get('kind') != kind:
        return False
    params = entry.get('request_params') or {}
    if kind == 'notice_earnings' and expected is None:
        # The date is an observed UI selection; retain it in the provenance.
        fixed = _params(kind, '2000-01-01')
        return all(params.get(k) == v for k, v in fixed.items() if k != 'Quart')
    return params == expected


def _find(day, kind, cutoff, expected, successful=False):
    folder = content.ROOT / day / 'kpl_features'
    candidates = []
    for path in folder.glob('*/manifest.json'):
        manifest = json.loads(path.read_text(encoding='utf-8'))
        for entry in manifest.get('entries', []):
            if not _matches(entry, kind, expected):
                continue
            observed = entry.get('observed_at')
            # An interrupted/in-flight request is evidence of an attempt, not data.
            if not observed:
                requested = entry.get('requested_at')
                if not successful and requested and _time(requested) <= cutoff:
                    candidates.append((_time(requested), {'entry':entry, 'manifest':path, 'data':None}))
                continue
            if _time(observed) > cutoff:
                continue
            ok = entry.get('status') in ('nonempty', 'empty_or_scalar') and str(entry.get('errcode')) == '0'
            raw = entry.get('response_file')
            if successful and (not ok or not raw):
                continue
            data = json.loads((path.parent / raw).read_text(encoding='utf-8')) if raw else None
            candidates.append((_time(observed), {'entry':entry, 'manifest':path, 'data':data}))
    return max(candidates, key=lambda item:item[0])[1] if candidates else None


def _excerpt(value, path='', changes=None):
    """Keep supplier field names and record every excerpt made for size."""
    if changes is None:
        changes = []
    if isinstance(value, str) and len(value) > 180:
        changes.append({'field':path, 'shown_chars':180, 'total_chars':len(value)})
        return value[:180]
    if isinstance(value, list):
        if len(value) > 3:
            changes.append({'field':path, 'shown_items':3, 'total_items':len(value)})
        return [_excerpt(v, f'{path}[{i}]', changes) for i, v in enumerate(value[:3])]
    if isinstance(value, dict):
        return {k:_excerpt(v, f'{path}.{k}' if path else k, changes) for k,v in value.items()}
    return value


def _provenance(packet):
    e = packet['entry']
    params = e.get('request_params') or {}
    return {'source_url':e.get('source_url'),
            'selection_params':{k:params[k] for k in ('Type','Index','st','Tag','Quart') if k in params},
            'observed_at':e['observed_at'], 'published_at':None,
            'manifest_path':str(packet['manifest']), 'response_file':e.get('response_file'),
            'response_sha256':e.get('response_sha256')}


def context(day, as_of):
    """Return only same-day archives actually received by the cutoff."""
    date.fromisoformat(day)
    cutoff = _time(as_of)
    if day > cutoff.astimezone(content.TZ).date().isoformat():
        raise ValueError('day is after cutoff')
    result = {'day':day, 'information_cutoff':cutoff.isoformat(), 'sources':{}, 'features':{},
              'scope':'供应商当次返回的首批数据；每类限量展示，较长字段按原文截取，完整响应见清单。',
              'publication_time_note':'单条精确发布时间未核实，published_at 为 null；原始日期及时间字段保留。'}
    for kind in KINDS:
        expected = None if kind == 'notice_earnings' else _params(kind)
        packet = _find(day, kind, cutoff, expected, successful=True)
        if not packet:
            result['features'][kind] = {'name':NAMES[kind], 'status':'not_available_at_cutoff'}
            continue
        e, data = packet['entry'], packet['data']
        result['sources'][kind] = _provenance(packet)
        feature = {'name':NAMES[kind], 'status':e['status'], 'source_key':kind}
        if kind == 'flash_ai':
            feature['attribution'] = '平台 AI 解读分类；当前列表保留来源快讯及平台原始 ai_rate、ai_read 字段，未取得 AI 解读正文'
        if kind == 'notice_center':
            rows = [{'category_key':key, 'category':label, 'Name':data[key].get('Name'),
                     'time':data[key].get('time'), 'Count':data[key].get('Count')}
                    for key,label in GROUPS.items() if isinstance(data.get(key), dict)]
            limit = 6
        else:
            key = 'list' if kind == 'sentiment_live_news' else 'List'
            rows = data.get(key)
            if not isinstance(rows, list):
                feature.update(status='unverified_schema', raw_field=key)
                result['features'][kind] = feature
                continue
            limit = 2
        shown = []
        for row in rows[:limit]:
            changes = []
            if kind in ('flash_important','flash_ai') and isinstance(row,dict):
                keys = ('CID','Time','Title','Content','Source','Stocks','ai_rate','ai_read')
                row = {key:row[key] for key in keys if key in row}
            excerpt = _excerpt(row, changes=changes)
            # Provider dates remain in the raw row; do not promote them to a
            # precise publication timestamp without verified semantics.
            shown.append({'raw':excerpt, 'truncated_fields':changes})
        feature.update(rows=shown, received_rows=len(rows), shown_rows=len(shown))
        result['features'][kind] = feature
    available = sum(bool(f.get('rows')) for f in result['features'].values())
    result['available_feature_count'] = available
    result['status'] = 'available' if available == len(KINDS) else 'partial' if available else 'not_available_at_cutoff'
    result['use'] = '用于查看事件、风险与板块线索；计划、预计和实施状态以供应商原文字段为准。'
    return result


def capture_daily(day):
    """Reuse same-day attempts; request missing read-only kinds only on that day."""
    date.fromisoformat(day)
    now = datetime.now(content.TZ)
    if day > now.date().isoformat():
        raise ValueError('Cannot capture a future day')
    if day != now.date().isoformat():
        return {'day':day, 'status':'archive_only_recovery', 'entries':[]}
    entries, missing = [], []
    for kind in KINDS:
        expected = None if kind == 'notice_earnings' else _params(kind)
        packet = _find(day, kind, now, expected, successful=True)
        if packet:
            entries.append({'kind':kind, 'status':'reused', 'source_path':str(packet['manifest']),
                            'observed_at':packet['entry']['observed_at']})
            continue
        attempt = _find(day, kind, now, expected)
        if attempt:
            entries.append({'kind':kind, 'status':'previous_attempt',
                            'attempt_status':attempt['entry'].get('status'),
                            'source_path':str(attempt['manifest'])})
        elif kind != 'notice_earnings':
            missing.append(kind)
    if missing:
        captured = content.collect(missing, '', '')
        entries.extend({**e, 'run':captured['path']} for e in captured['entries'])

    if not any(e['kind'] == 'notice_earnings' for e in entries):
        current = datetime.now(content.TZ)
        latest = _find(day, 'notice_latest', current, _params('notice_latest'), successful=True)
        if not latest:
            previous = _find(day, 'notice_latest', current, _params('notice_latest'))
            if not previous:
                content.collect(['notice_latest'], '', '')
                latest = _find(day, 'notice_latest', datetime.now(content.TZ), _params('notice_latest'), successful=True)
        report_day = ((latest or {}).get('data') or {}).get('Disclo', {}).get('BG')
        try:
            date.fromisoformat(report_day)
        except (TypeError, ValueError):
            entries.append({'kind':'notice_earnings', 'status':'missing_observed_report_date'})
        else:
            captured = content.collect(['notice_earnings'], '', '', focus_date=report_day)
            entries.extend({**e, 'run':captured['path']} for e in captured['entries'])
    complete = all(e['status'] in ('reused','nonempty','empty_or_scalar') for e in entries)
    return {'day':day, 'status':'available' if complete else 'partial', 'entries':entries,
            'scope':'仅公告、快讯及市场和板块复盘的已验证只读首批接口'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    r = sub.add_parser('context'); r.add_argument('--day',required=True); r.add_argument('--as-of',required=True)
    c = sub.add_parser('capture-daily'); c.add_argument('--day',required=True)
    args = parser.parse_args()
    value = context(args.day,args.as_of) if args.command == 'context' else capture_daily(args.day)
    print(json.dumps(value,ensure_ascii=False))
