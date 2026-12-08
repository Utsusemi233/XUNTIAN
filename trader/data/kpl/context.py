"""Small, as-of market context from the archived KPL responses; no model calls."""
from datetime import datetime, timedelta
import json
from pathlib import Path
from statistics import median

try:
    from .collector import read_sectors, read_snapshot, TZ
    from .content_features import read_snapshot as read_content
except ImportError:
    from collector import read_sectors, read_snapshot, TZ
    from content_features import read_snapshot as read_content


def timestamp(value):
    try:
        return datetime.fromtimestamp(float(value), TZ)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def build(day, as_of):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    if day > cutoff.date().isoformat():
        raise ValueError('signal date is after the decision cutoff')
    output = {'day': day, 'information_cutoff': cutoff.isoformat(), 'sources': {},
              'use': '辅助识别主线、情绪及事件催化；来源观点不等于已验证的交易信号。'}

    def packet(kind):
        result = read_snapshot(day, kind, cutoff.isoformat())
        if result:
            output['sources'][kind] = {k: result[k] for k in ('available_at', 'source_path')}
            return result['pages'][0]
        return None

    sectors = read_sectors(day, cutoff.isoformat())
    if sectors:
        output['sources']['sector_strength'] = {k: sectors[k] for k in ('available_at', 'source_path')}
        output['sector_strength'] = {
            'universe_count': len(sectors['rows']), 'selection': '按强度降序前10个，非全部板块',
            'top': [{k: r[k] for k in ('code', 'name', 'strength')} for r in
                    sorted(sectors['rows'], key=lambda r: (-r['strength'], r['code']))[:10]],
            'interpretation': '供应商原始强度，尚未确认与J口中的强度完全同义。'}

    hot_topics = packet('hot_topics')
    if hot_topics and hot_topics.get('Day') == day:
        rows = hot_topics.get('List', [])
        output['hot_topics'] = {
            'reported_count': hot_topics.get('Count'), 'received_count': len(rows),
            'selection': '供应商最强风口榜原顺序前10；用于候选线索，不直接决定买入。',
            'top': [{'symbol': str(row[0]), 'name': row[1], 'supplier_tags': row[12]}
                    for row in rows[:10] if isinstance(row, list) and len(row) > 12],
        }

    reason = packet('reason')
    if reason and reason.get('date') == day:
        output['limit_review_counts'] = {'supplier_fields': reason.get('nums', {}),
            'note': '涨停复盘口径，与实时情绪榜计数分列。'}
        themes = []
        for group in reason.get('list', []):
            stocks = group.get('StockList', [])
            themes.append({'code': group.get('ZSCode'), 'name': group.get('ZSName'),
                'reported_count': group.get('num'), 'examples': [
                    {'symbol': str(row[0]), 'name': row[1], 'board_label': row[9],
                     'tags': row[11], 'supplier_reason_excerpt': str(row[17])[:240]}
                    for row in stocks[:3] if isinstance(row, list) and len(row) > 17]})
        output['limit_themes'] = themes[:10]

    sentiment = packet('sentiment_now')
    if sentiment:
        values = sentiment.get('list', {})
        output['market_counts'] = {'advancers': values.get('SZJS'), 'decliners': values.get('XDJS'),
                                  'limit_up': values.get('ZTJS'), 'limit_down': values.get('DTJS')}

    volume = packet('volume_history')
    if volume:
        rows = [r for r in volume.get('info', []) if r.get('Date', '') <= day]
        rows = sorted(rows, key=lambda r: r['Date'], reverse=True)
        today = next((r for r in rows if r['Date'] == day), None)
        prior = [float(r['lastPoint']) for r in rows if r['Date'] < day][:60]
        if today and len(prior) == 60 and median(prior) > 0:
            output['volume_to_prior60_median'] = round(float(today['lastPoint']) / median(prior), 6)
            output['volume_scope'] = 'MarketSCLNKLine Type=0；同口径相对量能，无绝对单位换算。'

    performances = {}
    for kind in ('yesterday_limit', 'yesterday_streak', 'yesterday_broken'):
        response = packet(kind)
        if not response or str(response.get('day')) != day.replace('-', ''):
            continue
        trend = [r for r in response.get('trend', []) if
                 datetime.fromisoformat(day + 'T' + r[0] + ':00+08:00') <= cutoff]
        previous = response.get('preclose_px')
        if trend and previous and float(previous) > 0:
            performances[kind] = {'change_pct': round((float(trend[-1][1]) / float(previous) - 1) * 100, 4),
                                  'last_point_time': trend[-1][0]}
    if performances:
        output['previous_limit_groups'] = performances

    news = packet('news')
    if news:
        rows = []
        for row in news.get('List', []):
            published = timestamp(row.get('Time'))
            if not published or not cutoff - timedelta(days=1) <= published <= cutoff:
                continue
            rows.append({'id': row.get('CID'), 'published_at': published.isoformat(),
                         'title': row.get('Title'), 'source': row.get('Source'),
                         'stocks': row.get('Stocks', []), 'excerpt': str(row.get('Content', ''))[:300]})
        output['news'] = sorted(rows, key=lambda r: r['published_at'], reverse=True)[:12]

    topics = packet('tomorrow_topics')
    if topics:
        rows = []
        for group in topics.get('List', []):
            for row in group.get('List', []):
                published = timestamp(row.get('Time'))
                if not published or not cutoff - timedelta(days=2) <= published <= cutoff:
                    continue
                rows.append({'id': row.get('ID'), 'published_at': published.isoformat(),
                             'title': row.get('Title'), 'heat': row.get('HotVal')})
        output['topic_headlines'] = sorted(rows, key=lambda r: r['published_at'], reverse=True)[:10]
    center = read_content(day, 'notice_center', cutoff.isoformat())
    if center:
        output['sources']['notice_center'] = {
            'available_at': center['observed_at'], 'source_path': center['source_path']}
        labels = {'BGCZ': '并购重组', 'YJPL': '业绩披露', 'FHSZ': '分红送转',
                  'ZCJC': '增持减持/回购', 'GQZR': '股权转让', 'ZBHZ': '中标/合作'}
        rows = []
        for key, label in labels.items():
            section = center['data'].get(key, {})
            category_at = timestamp(section.get('time'))
            if not section.get('Name') or (category_at and category_at > cutoff):
                continue
            rows.append({'category': label, 'headline': section['Name'],
                         'category_headline_time': category_at.isoformat() if category_at else None,
                         'supplier_today_update_count': section.get('Count'),
                         'listed_companies': [{'symbol': str(r[0]), 'name': r[1]}
                                              for r in section.get('List', [])[:3]
                                              if isinstance(r, list) and len(r) >= 2]})
        output['announcement_center'] = {
            'featured_headline': center['data'].get('GongGao'), 'categories': rows,
            'time_scope': 'time是分类标题时间，不给下面每家公司继承该发布时间；数值与计划状态以原公告核对。'}
    output['status'] = 'available' if output['sources'] else 'not_available_at_cutoff'
    return output


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--as-of', required=True)
    parser.add_argument('--output')
    args = parser.parse_args()
    result = build(args.day, args.as_of)
    if args.output:
        Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps({'status': result['status'], 'sources': len(result['sources']), 'path': args.output}, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False))
