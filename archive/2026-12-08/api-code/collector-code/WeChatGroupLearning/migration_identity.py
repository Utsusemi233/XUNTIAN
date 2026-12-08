"""Preserve physical source versions and deduplicate current nonzero server IDs.

Source shards and local IDs remain untouched in messages. Separate source-current
pointers retain native watermarks; current_messages remains the logical head.
"""
FIELDS = ('group_key', 'group_id', 'shard', 'local_id', 'server_id', 'version_hash',
          'source_ts', 'sort_seq', 'sender_id', 'sender_username', 'sender_name',
          'msg_type', 'content', 'raw_json', 'links_json', 'first_obtained_at', 'last_obtained_at')
SEMANTIC = ('source_ts', 'sender_username', 'msg_type', 'content', 'links_json')


def ensure_identity_schema(conn):
    conn.executescript('''
    CREATE TABLE IF NOT EXISTS source_current_messages (
      group_id TEXT, shard TEXT, local_id INTEGER, version_hash TEXT,
      server_id TEXT, canonical_shard TEXT, canonical_local_id INTEGER,
      canonical_version_hash TEXT, observed_at TEXT,
      PRIMARY KEY(group_id,shard,local_id));
    CREATE TABLE IF NOT EXISTS source_identity_aliases (
      group_id TEXT, shard TEXT, local_id INTEGER, version_hash TEXT,
      server_id TEXT, canonical_shard TEXT, canonical_local_id INTEGER,
      canonical_version_hash TEXT, reason TEXT, first_linked_at TEXT, last_observed_at TEXT,
      PRIMARY KEY(group_id,shard,local_id,version_hash));
    ''')


def load_heads(conn, group_id):
    result = {}
    names = ','.join(FIELDS)
    for row in conn.execute('SELECT ' + names + ' FROM latest_messages WHERE group_id=?', (group_id,)):
        item = dict(zip(FIELDS, row))
        sid = str(item['server_id'] or '')
        if sid in ('', '0'):
            continue
        if sid in result:
            raise RuntimeError('Existing logical server identity is ambiguous; archive not collapsed')
        result[sid] = item
    return result


def store_source_message(conn, values, heads, observed_at):
    item = dict(zip(FIELDS, values))
    sid = str(item['server_id'] or '')
    physical = (item['group_id'], item['shard'], item['local_id'])
    before = conn.total_changes
    conn.execute('INSERT OR IGNORE INTO messages VALUES (' + ','.join('?' for _ in FIELDS) + ')', values)
    added = conn.total_changes - before
    conn.execute('UPDATE messages SET last_obtained_at=? WHERE group_id=? AND shard=? AND local_id=? AND version_hash=?',
                 (observed_at, *physical, item['version_hash']))
    existing = heads.get(sid) if sid not in ('', '0') else None
    if sid in ('', '0'):
        row = conn.execute('SELECT ' + ','.join(FIELDS) + ' FROM latest_messages WHERE group_id=? AND shard=? AND local_id=?', physical).fetchone()
        existing = dict(zip(FIELDS, row)) if row else None
    same = existing is not None and all(existing[k] == item[k] for k in SEMANTIC)
    result = {'new_versions': added, 'new_logical_messages': int(existing is None),
              'logical_duplicates_reused': int(same),
              'updated_logical_messages': int(existing is not None and not same)}
    if same:
        canonical = existing
        reason = 'same_server_identity_and_semantics_existing_canonical_retained'
        conn.execute('UPDATE messages SET last_obtained_at=? WHERE group_id=? AND shard=? AND local_id=? AND version_hash=?',
                     (observed_at, canonical['group_id'], canonical['shard'], canonical['local_id'], canonical['version_hash']))
    else:
        # Never silently reuse a physical local identity for another logical ID.
        occupied = conn.execute('SELECT m.server_id FROM messages m JOIN current_messages c '
                                'ON m.group_id=c.group_id AND m.shard=c.shard AND m.local_id=c.local_id '
                                'AND m.version_hash=c.version_hash WHERE m.group_id=? AND m.shard=? AND m.local_id=?', physical).fetchone()
        if occupied and sid not in ('', '0') and str(occupied[0] or '') != sid:
            raise RuntimeError('Physical source identity was reused for a different server message')
        if existing:
            conn.execute('DELETE FROM current_messages WHERE group_id=? AND shard=? AND local_id=?',
                         (existing['group_id'], existing['shard'], existing['local_id']))
        conn.execute('INSERT INTO current_messages VALUES (?,?,?,?) ON CONFLICT(group_id,shard,local_id) '
                     'DO UPDATE SET version_hash=excluded.version_hash', (*physical, item['version_hash']))
        canonical = item
        if sid not in ('', '0'):
            heads[sid] = item
        reason = 'new_server_identity' if existing is None else 'new_observed_semantic_version'
    alias = (*physical, item['version_hash'], sid, canonical['shard'], canonical['local_id'],
             canonical['version_hash'], reason, observed_at, observed_at)
    conn.execute('INSERT INTO source_identity_aliases VALUES (?,?,?,?,?,?,?,?,?,?,?) '
                 'ON CONFLICT(group_id,shard,local_id,version_hash) DO UPDATE SET '
                 'canonical_shard=excluded.canonical_shard,canonical_local_id=excluded.canonical_local_id,'
                 'canonical_version_hash=excluded.canonical_version_hash,reason=excluded.reason,'
                 'last_observed_at=excluded.last_observed_at', alias)
    conn.execute('INSERT INTO source_current_messages VALUES (?,?,?,?,?,?,?,?,?) '
                 'ON CONFLICT(group_id,shard,local_id) DO UPDATE SET version_hash=excluded.version_hash,'
                 'server_id=excluded.server_id,canonical_shard=excluded.canonical_shard,'
                 'canonical_local_id=excluded.canonical_local_id,canonical_version_hash=excluded.canonical_version_hash,'
                 'observed_at=excluded.observed_at', (*physical, item['version_hash'], sid, canonical['shard'],
                                                    canonical['local_id'], canonical['version_hash'], observed_at))
    return result
