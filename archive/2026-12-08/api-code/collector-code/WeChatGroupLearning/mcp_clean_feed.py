"""Project-local read-only MCP over the verified daily clean feed.

No native WeChat session, keys, collector, model, or outbound network is used.
"""
from pathlib import Path
from contextlib import closing
import json
import sqlite3
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from snapshot_storage import ensure_materialized

FEED = Path(r'E:\XUNTIAN\workspace\private\data_feeds\wechat')
mcp = FastMCP('xuntian-wechat-clean-feed-readonly')
READONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def snapshot():
    pointer = json.loads((FEED / 'current.json').read_text(encoding='utf-8'))
    name = pointer['snapshot']
    if not isinstance(name, str) or Path(name).name != name or name in ('.', '..'):
        raise ValueError('Invalid verified snapshot pointer')
    root = FEED / name
    if not root.resolve().is_relative_to(FEED.resolve()):
        raise ValueError('Snapshot outside project data feed')
    ensure_materialized(root)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if manifest['snapshot'] != name:
        raise ValueError('Snapshot identity differs from pointer')
    return root, manifest


def query(group_key, limit, offset, keyword='', sender='', start='', end='', order='asc', sender_id=''):
    root, manifest = snapshot()
    allowed = {g['key'] for g in manifest['groups']}
    if group_key and group_key not in allowed:
        return {'error': 'Unauthorized group'}
    where = ['group_key IN (' + ','.join('?' for _ in allowed) + ')']
    args = sorted(allowed)
    for value, clause in ((group_key, 'group_key=?'), (keyword, 'content LIKE ?'),
                          (sender, 'sender_name LIKE ?'), (sender_id, 'sender_username=?'),
                          (start, 'source_time_local>=?'),
                          (end, 'source_time_local<?')):
        if value:
            where.append(clause)
            args.append('%' + value + '%' if 'LIKE' in clause else value)
    clause = ' WHERE ' + ' AND '.join(where)
    with closing(sqlite3.connect((root / 'messages.sqlite').as_uri() + '?mode=ro&immutable=1', uri=True)) as c, c:
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA query_only=ON')
        total = c.execute('SELECT count(*) FROM messages' + clause, args).fetchone()[0]
        rows = c.execute('SELECT * FROM messages' + clause + ' ORDER BY source_ts ' + order
                         + ',group_key ' + order + ',shard ' + order + ',local_id ' + order
                         + ' LIMIT ? OFFSET ?', [*args, limit, offset]).fetchall()
    return {'snapshot': manifest['snapshot'], 'total': total, 'offset': offset,
            'messages': [dict(r) for r in rows], 'learning_status': 'UNREAD_UNLESS_ACTUALLY_READ'}


@mcp.tool(annotations=READONLY)
def wechat_sources() -> dict:
    """Report the current daily snapshot and coverage. Capture does not mean learning or live collection here."""
    _, manifest = snapshot()
    return {**{k: manifest[k] for k in ('snapshot', 'created_at', 'groups', 'counts', 'limitations')},
            'mode': 'read_only_daily_snapshot', 'target_native_wechat_login_required': False}


@mcp.tool(annotations=READONLY)
def wechat_history(group_key: str, limit: int = 100, offset: int = 0,
                   start_date: str = '', end_date: str = '', sender: str = '', order: str = 'asc',
                   sender_id: str = '') -> dict:
    """Page original source times. sender is a nickname substring; sender_id is an exact stable ID. Both intersect."""
    if not group_key or not 1 <= limit <= 1000 or offset < 0 or order not in ('asc', 'desc'):
        return {'error': 'Specify an authorized group, limit 1..1000, offset>=0, order asc/desc'}
    return query(group_key, limit, offset, sender=sender, start=start_date, end=end_date, order=order,
                 sender_id=sender_id)


@mcp.tool(annotations=READONLY)
def wechat_search(keyword: str, group_key: str = '', limit: int = 50, sender_id: str = '') -> dict:
    """Search authorized chat material; optional sender_id matches the exact stable actor, not a nickname."""
    if not keyword or len(keyword) > 200 or not 1 <= limit <= 200:
        return {'error': 'keyword 1..200 characters, limit 1..200'}
    return query(group_key, limit, 0, keyword=keyword, order='desc', sender_id=sender_id)


@mcp.tool(annotations=READONLY)
def wechat_articles(limit: int = 30) -> dict:
    """List the actually captured article index. Read original files and images separately before marking them learned."""
    if not 1 <= limit <= 100:
        return {'error': 'limit 1..100'}
    root, _ = snapshot()
    return {'articles': json.loads((root / 'articles.json').read_text(encoding='utf-8'))[:limit],
            'snapshot_root': str(root), 'feed_root': str(FEED)}


if __name__ == '__main__':
    mcp.run(transport='stdio')
