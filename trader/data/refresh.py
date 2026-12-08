"""Refresh independent public-source archives for the existing evening driver."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from workspace.trader.data.kpl.collector import capture, TZ
    from workspace.trader.data.kpl.content_context import capture_daily as collect_content
    from workspace.trader.data.kpl.market_features import capture_daily as collect_market
    from workspace.trader.data.sources.zt_ladder.adapter import collect as collect_ladder
    from workspace.trader.data.sources.akshare_sources.collector import collect as collect_akshare
    from workspace.trader.data.sources.akshare_sources.members import collect as collect_members
    from workspace.trader.data.sources.market_background.daily import collect as collect_background
    from workspace.trader.data.context import build
else:
    from .kpl.collector import capture, TZ
    from .kpl.content_context import capture_daily as collect_content
    from .kpl.market_features import capture_daily as collect_market
    from .sources.zt_ladder.adapter import collect as collect_ladder
    from .sources.akshare_sources.collector import collect as collect_akshare
    from .sources.akshare_sources.members import collect as collect_members
    from .sources.market_background.daily import collect as collect_background
    from .context import build

HERE = Path(__file__).resolve().parent
PUBLIC_KINDS = ['sector_live', 'reason', 'sentiment_now', 'volume_history',
                'yesterday_limit', 'yesterday_streak', 'yesterday_broken',
                'hot_topics', 'tomorrow_topics', 'news']


def refresh(day, *, archive_only=False):
    now = datetime.now(TZ)
    datetime.strptime(day, '%Y-%m-%d')
    if day > now.date().isoformat():
        raise ValueError('Future signal day')
    results = {}
    # A next-morning recovery cannot relabel live KPL responses as yesterday's.
    jobs = {} if archive_only else {'zt_ladder': lambda: collect_ladder(day)}
    if archive_only:
        results = {name: {'status': 'archive_only_requested'} for name in
                   ('zt_ladder', 'kpl', 'kpl_market', 'kpl_content', 'akshare', 'akshare_members', 'market_background')}
    elif day == now.date().isoformat():
        jobs.update(kpl=lambda: capture(day, PUBLIC_KINDS),
                    kpl_market=lambda: collect_market(day),
                    kpl_content=lambda: collect_content(day),
                    akshare=lambda: collect_akshare(day, ['limit_up', 'broken', 'limit_down',
                        'strong', 'yesterday_limit', 'concepts', 'dragon_tiger', 'popularity']),
                    akshare_members=lambda: collect_members(day),
                    market_background=lambda: collect_background(day))
    else:
        results['kpl'] = {'status': 'archive_only_recovery'}
        results['kpl_market'] = {'status': 'archive_only_recovery'}
        results['kpl_content'] = {'status': 'archive_only_recovery'}
        results['akshare'] = {'status': 'archive_only_recovery'}
        results['akshare_members'] = {'status': 'archive_only_recovery'}
        results['market_background'] = {'status': 'archive_only_recovery'}
    for name, call in jobs.items():
        try:
            results[name] = call()
        except Exception as exc:
            results[name] = {'status': 'failed', 'error_type': type(exc).__name__}
    cutoff = datetime.now(TZ).isoformat()
    context = build(day, cutoff)
    target = HERE / 'daily_snapshots' / day
    target.mkdir(parents=True, exist_ok=True)
    (target / 'context-preview.json').write_text(
        json.dumps(context, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'day': day, 'available_at': cutoff, 'sources': results,
            'mode': 'archive_only' if archive_only else 'refresh',
            'context_status': {name: value.get('status') for name, value in context.items()
                               if isinstance(value, dict)},
            'context_path': str(target / 'context-preview.json')}


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--archive-only', action='store_true',
                        help='Read existing archives; do not duplicate an active collection')
    args = parser.parse_args()
    print(json.dumps(refresh(args.day, archive_only=args.archive_only), ensure_ascii=False))
