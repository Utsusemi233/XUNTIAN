"""Read exported research data; reconstruct an exact local cache when needed."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from snapshot_storage import ensure_materialized


def resolve_root(root):
    root = Path(root).resolve()
    if (root / 'current.json').is_file():
        pointer = json.loads((root / 'current.json').read_text(encoding='utf-8'))
        name = pointer['snapshot']
        if Path(name).name != name or name in ('.', '..'):
            raise ValueError('Invalid snapshot pointer')
        root = root / name
    return ensure_materialized(root)


def main():
    # JSON output must remain readable when Windows redirects stdout to a pipe.
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', default=str(Path(__file__).parent))
    p.add_argument('action', choices=['sources', 'history', 'search', 'articles'])
    p.add_argument('--group', default='')
    p.add_argument('--limit', type=int, default=20)
    p.add_argument('--offset', type=int, default=0)
    p.add_argument('--keyword', default='')
    p.add_argument('--sender', default='', help='Display-name substring (LIKE); may match different people')
    p.add_argument('--sender-id', default='', help='Exact stable sender_username; intersects --sender when both are set')
    p.add_argument('--start', default='', help='Inclusive ISO local date/time (+08:00)')
    p.add_argument('--end', default='', help='Exclusive ISO local date/time (+08:00)')
    a = p.parse_args()
    root = resolve_root(a.root)
    if not 1 <= a.limit <= 1000 or a.offset < 0:
        p.error('limit 1..1000, offset >= 0')
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    if a.action == 'sources':
        result = {k: manifest[k] for k in ('snapshot', 'created_at', 'groups', 'counts', 'limitations')}
    elif a.action == 'articles':
        result = json.loads((root / 'articles.json').read_text(encoding='utf-8'))[a.offset:a.offset+a.limit]
    else:
        allowed = {g['key'] for g in manifest['groups']}
        if a.group and a.group not in allowed:
            p.error('Unknown group')
        where, args = [], []
        for value, clause in ((a.group, 'group_key=?'), (a.keyword, 'content LIKE ?'),
                              (a.sender, 'sender_name LIKE ?'), (a.sender_id, 'sender_username=?'),
                              (a.start, 'source_time_local>=?'),
                              (a.end, 'source_time_local<?')):
            if value:
                where.append(clause)
                args.append('%'+value+'%' if 'LIKE' in clause else value)
        if a.action == 'search' and not a.keyword:
            p.error('search requires --keyword')
        clause = ' WHERE '+' AND '.join(where) if where else ''
        with closing(sqlite3.connect((root/'messages.sqlite').as_uri()+'?mode=ro', uri=True)) as c, c:
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA query_only=ON')
            total = c.execute('SELECT count(*) FROM messages'+clause, args).fetchone()[0]
            rows = c.execute('SELECT * FROM messages'+clause+' ORDER BY source_ts,group_key,shard,local_id LIMIT ? OFFSET ?', args+[a.limit,a.offset]).fetchall()
        result = {'snapshot':manifest['snapshot'], 'total':total, 'offset':a.offset,
                  'messages':[dict(r) for r in rows], 'learning_status':'UNREAD_UNLESS_ACTUALLY_READ'}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
