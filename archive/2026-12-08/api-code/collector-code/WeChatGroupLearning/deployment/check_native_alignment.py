"""Read native snapshots and check message identity continuity before writing."""
from pathlib import Path
from datetime import datetime, timezone
import json
import sqlite3
import sys
from native_preflight import ROOT, probe

stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
out = ROOT / 'deployment' / ('native-alignment-' + stamp + '.json')
receipt = {'started_utc': datetime.now(timezone.utc).isoformat(), 'archive_written': False,
           'source_files_modified': False, 'process_key_extraction_allowed': False}
try:
    login = json.loads((ROOT / 'deployment/native-login-confirmation.json').read_text(encoding='utf-8'))
    preflight = probe(login['db_storage'], ROOT / 'data/private/replica_keys.dpapi')
    assert preflight['all_required_saved_keys_valid']
    sys.path.insert(0, str(ROOT))
    import replica_backend as backend
    reader = backend.pin_existing_snapshots(backend.connect())
    verified = backend.verify_groups(reader)
    assert len(verified) == 5 and all(len(g['matches']) == 1 for g in verified)
    yang = next(g for g in verified if g['key'] == 'yangshen')
    assert yang['matches'][0]['username'] == '49606718740@chatroom'
    archive = sqlite3.connect((ROOT / 'data/messages.sqlite').as_uri() + '?mode=ro', uri=True)
    archive.execute('PRAGMA query_only=ON')
    groups = []
    mismatch = 0
    for g in verified:
        uid = g['matches'][0]['username']
        known = {(r[0], r[1]): (r[2], r[3]) for r in archive.execute(
                 'SELECT shard,local_id,source_ts,server_id FROM latest_messages WHERE group_id=?', (uid,))}
        info = {'group_key': g['key'], 'group_id': uid, 'archive_current': len(known),
                'native_current': 0, 'overlapping_local_identities': 0, 'new_local_identities': 0,
                'different_source_ts_at_same_identity': 0, 'different_nonzero_server_id_at_same_identity': 0,
                'native_last_ts': None, 'shards': []}
        for connection, table in reader._msg_conns(uid):
            shard = reader._shard_label(connection)
            safe_table = table.replace(']', ']]')
            stats = connection.execute('SELECT count(*),min(create_time),max(create_time),max(local_id) FROM [' + safe_table + ']').fetchone()
            info['shards'].append({'shard': shard, 'count': stats[0], 'first_ts': stats[1], 'last_ts': stats[2], 'max_local_id': stats[3]})
            info['native_current'] += stats[0]
            if stats[2] is not None:
                info['native_last_ts'] = max(info['native_last_ts'] or 0, stats[2])
            for local_id, ts, server_id in connection.execute('SELECT local_id,create_time,server_id FROM [' + safe_table + ']'):
                old = known.get((shard, local_id))
                if old is None:
                    info['new_local_identities'] += 1
                    continue
                info['overlapping_local_identities'] += 1
                if ts != old[0]:
                    info['different_source_ts_at_same_identity'] += 1
                if str(server_id or '') not in ('', '0') and str(old[1] or '') not in ('', '0') and str(server_id) != str(old[1]):
                    info['different_nonzero_server_id_at_same_identity'] += 1
            connection.close()
        mismatch += info['different_source_ts_at_same_identity'] + info['different_nonzero_server_id_at_same_identity']
        groups.append(info)
        print(json.dumps({'stage': 'group_identity_alignment_checked', **info}, ensure_ascii=False), flush=True)
    archive.close()
    receipt['groups'] = groups
    receipt['identity_discontinuities'] = mismatch
    receipt['verified_native_key_entries'] = preflight['authenticated_saved_keys']
    receipt['status'] = 'NATIVE_IDENTITY_ALIGNMENT_PASSED' if mismatch == 0 else 'IDENTITY_DISCONTINUITY_ARCHIVE_NOT_CHANGED'
    if mismatch:
        raise RuntimeError('Native local identities differ from the received archive')
except Exception as exc:
    receipt.setdefault('status', 'ALIGNMENT_FAILED_ARCHIVE_NOT_CHANGED')
    receipt['error_type'] = type(exc).__name__
finally:
    receipt['ended_utc'] = datetime.now(timezone.utc).isoformat()
    out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'receipt': str(out), 'status': receipt['status']}, ensure_ascii=False), flush=True)
