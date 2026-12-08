import json
from pathlib import Path
import sqlite3
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collector import schema
from migration_identity import FIELDS, ensure_identity_schema, load_heads, store_source_message


def message(shard, local_id, server_id='9001', version='v1', content='original', group_id='group-a'):
    row = dict(group_key='test', group_id=group_id, shard=shard, local_id=local_id,
               server_id=server_id, version_hash=version, source_ts=100,
               sort_seq=100, sender_id='1', sender_username='speaker', sender_name='display',
               msg_type='text', content=content, raw_json=json.dumps({'local_id': local_id, 'content': content}),
               links_json='[]', first_obtained_at='2026-10-22T00:00:00+08:00', last_obtained_at='2026-10-22T00:00:00+08:00')
    return tuple(row[k] for k in FIELDS)


class SourceIdentityContinuity(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        schema(self.c)
        ensure_identity_schema(self.c)
        old = message('old-shard', 100)
        self.old_raw = old[FIELDS.index('raw_json')]
        self.c.execute('INSERT INTO messages VALUES (' + ','.join('?' for _ in FIELDS) + ')', old)
        self.c.execute('INSERT INTO current_messages VALUES (?,?,?,?)', ('group-a', 'old-shard', 100, 'v1'))
        self.heads = load_heads(self.c, 'group-a')

    def tearDown(self):
        self.c.close()

    def test_moved_shard_retains_raw_versions_without_duplicate_current(self):
        result = store_source_message(self.c, message('new-shard', 7, version='native-v1'), self.heads, 't1')
        self.assertEqual(result['new_versions'], 1)
        self.assertEqual(result['new_logical_messages'], 0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM messages').fetchone()[0], 2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM latest_messages').fetchone()[0], 1)
        self.assertEqual(self.c.execute('SELECT shard,local_id FROM latest_messages').fetchone(), ('old-shard', 100))
        self.assertEqual(self.c.execute("SELECT raw_json FROM messages WHERE shard='old-shard'").fetchone()[0], self.old_raw)
        self.assertEqual(self.c.execute('SELECT shard,max(local_id) FROM source_current_messages').fetchone(), ('new-shard', 7))

    def test_second_cycle_creates_no_duplicate_version_or_logical_message(self):
        native = message('new-shard', 7, version='native-v1')
        store_source_message(self.c, native, self.heads, 't1')
        result = store_source_message(self.c, native, self.heads, 't2')
        self.assertEqual(result['new_versions'], 0)
        self.assertEqual(result['new_logical_messages'], 0)
        self.assertEqual(self.c.execute('SELECT count(*) FROM messages').fetchone()[0], 2)
        self.assertEqual(self.c.execute('SELECT count(*) FROM source_identity_aliases').fetchone()[0], 1)

    def test_changed_content_selects_new_current_and_keeps_original(self):
        store_source_message(self.c, message('new-shard', 7, version='native-v2', content='edited'), self.heads, 't2')
        self.assertEqual(self.c.execute('SELECT content,shard FROM latest_messages').fetchone(), ('edited', 'new-shard'))
        self.assertEqual(self.c.execute('SELECT count(*) FROM messages').fetchone()[0], 2)
        self.assertEqual(self.c.execute("SELECT content FROM messages WHERE shard='old-shard'").fetchone()[0], 'original')

    def test_server_id_is_scoped_to_group(self):
        result = store_source_message(self.c, message('new-shard', 7, group_id='group-b'), load_heads(self.c, 'group-b'), 't1')
        self.assertEqual(result['new_logical_messages'], 1)
        self.assertEqual(self.c.execute('SELECT count(*) FROM latest_messages').fetchone()[0], 2)

    def test_reused_physical_identity_cannot_overwrite_another_message(self):
        with self.assertRaises(RuntimeError):
            store_source_message(self.c, message('old-shard', 100, server_id='different', version='other'), self.heads, 't1')
        self.assertEqual(self.c.execute('SELECT server_id,content FROM latest_messages').fetchone(), ('9001', 'original'))

    def test_missing_server_id_does_not_merge_unrelated_equal_text(self):
        for local in (1, 2):
            store_source_message(self.c, message('new-shard', local, server_id='0', version='zero-' + str(local)), self.heads, 't1')
        self.assertEqual(self.c.execute("SELECT count(*) FROM latest_messages WHERE server_id='0'").fetchone()[0], 2)


if __name__ == '__main__':
    unittest.main()
