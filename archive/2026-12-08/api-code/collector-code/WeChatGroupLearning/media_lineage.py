"""Recover missing legacy media identities from verified local historical snapshots."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from snapshot_storage import ensure_materialized

IDENTITY = ('group_key','group_id','shard','local_id','server_id','version_hash','source_ts')
BASE = ('group_key','group_id','shard','local_id','source_ts')


def _sha(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024*1024), b''):
            value.update(block)
    return value.hexdigest()


def _manifest_file(manifest, relative):
    matches = [e for e in manifest['files'] if e['path'] == relative]
    if len(matches) != 1:
        raise ValueError('ORIGIN_MANIFEST_FILE_NOT_UNIQUE')
    entry = matches[0]
    if type(entry['bytes']) is not int or entry['bytes'] < 0 or not re.fullmatch(r'[0-9a-f]{64}',entry['sha256']):
        raise ValueError('ORIGIN_MANIFEST_FILE_INVALID')
    return entry


def _origin(base, name):
    if not isinstance(name,str) or not re.fullmatch(r'wechat-[A-Za-z0-9+_-]{1,100}',name):
        raise ValueError('ORIGIN_SNAPSHOT_NAME_INVALID')
    root = (base/name).resolve()
    if root.parent != base:
        raise ValueError('ORIGIN_OUTSIDE_SNAPSHOT_PARENT')
    raw = (root/'manifest.json').read_bytes()
    manifest = json.loads(raw)
    if manifest['snapshot'] != name:
        raise ValueError('ORIGIN_SNAPSHOT_IDENTITY_MISMATCH')
    ensure_materialized(root)
    expected = _manifest_file(manifest,'messages.sqlite')
    database = (root/'messages.sqlite').resolve()
    if not database.is_relative_to(root) or database.stat().st_size != expected['bytes'] or _sha(database) != expected['sha256']:
        raise ValueError('ORIGIN_DATABASE_HASH_MISMATCH')
    return root, manifest, database, expected, hashlib.sha256(raw).hexdigest()


def recover_legacy_media(media, carrying_snapshot):
    """Derive only missing server/version fields; current messages never supply them."""
    base = Path(carrying_snapshot).resolve().parent
    cache, result = {}, []
    for entry in media:
        record = dict(entry)
        missing = [k for k in ('server_id','version_hash') if entry.get(k) in (None,'')]
        if not missing:
            result.append(record)
            continue
        try:
            if any(entry.get(k) in (None,'') for k in BASE) or any(type(entry[k]) is not int for k in ('local_id','source_ts')):
                raise ValueError('LEGACY_BASE_IDENTITY_INCOMPLETE')
            name = entry.get('asset_origin_snapshot')
            if not isinstance(name,str):
                raise ValueError('ORIGIN_SNAPSHOT_NAME_INVALID')
            if name not in cache:
                try:
                    cache[name] = _origin(base,name)
                except (OSError,ValueError,TypeError,KeyError) as error:
                    cache[name] = error
            if isinstance(cache[name],Exception):
                raise cache[name]
            root, manifest, database, expected, manifest_sha = cache[name]
            with closing(sqlite3.connect(database.as_uri()+'?mode=ro&immutable=1',uri=True)) as source:
                source.execute('PRAGMA query_only=ON')
                parent = source.execute('SELECT '+','.join(IDENTITY)+',media_json FROM messages '
                                        'WHERE group_key=? AND shard=? AND local_id=?',
                                        (entry['group_key'],entry['shard'],entry['local_id'])).fetchone()
            if parent is None:
                raise ValueError('ORIGIN_PARENT_MISSING')
            identity = dict(zip(IDENTITY,parent[:-1]))
            if any(entry.get(k) not in (None,'') and str(entry[k]) != str(identity[k]) for k in IDENTITY):
                raise ValueError('ORIGIN_DECLARED_IDENTITY_CONFLICT')
            if any(identity[k] in (None,'') for k in IDENTITY):
                raise ValueError('ORIGIN_PARENT_IDENTITY_INCOMPLETE')
            linked = [e for e in json.loads(parent[-1]) if e.get('sha256') == entry.get('sha256')]
            if len(linked) != 1 or any(linked[0].get(k) != identity[k] for k in BASE):
                raise ValueError('ORIGIN_MEDIA_LINK_NOT_UNIQUE_OR_CONFLICTING')
            if any(linked[0].get(k) not in (None,'') and str(linked[0][k]) != str(identity[k]) for k in IDENTITY):
                raise ValueError('ORIGIN_MEDIA_DECLARED_IDENTITY_CONFLICT')
            relative = linked[0]['path']
            picture = (root/relative).resolve()
            pin = _manifest_file(manifest,relative)
            if not picture.is_relative_to(root) or pin['sha256'] != entry['sha256'] or picture.stat().st_size != pin['bytes'] or _sha(picture) != pin['sha256']:
                raise ValueError('ORIGIN_MEDIA_HASH_MISMATCH')
            for key in missing:
                record[key] = identity[key]
            record['identity_recovery'] = {
                'status':'VERIFIED_HISTORICAL_SNAPSHOT_LINK',
                'recorded_at':datetime.now(timezone.utc).isoformat(),
                'origin_snapshot':name, 'origin_manifest_sha256':manifest_sha,
                'origin_database_sha256':expected['sha256'], 'origin_database_bytes':expected['bytes'],
                'origin_media_path':relative, 'origin_media_sha256':pin['sha256'],
                'origin_parent':identity, 'recovered_fields':missing,
                'current_parent_used_to_infer_identity':False
            }
        except (OSError,ValueError,TypeError,KeyError,sqlite3.Error) as error:
            reason = str(error)
            if not re.fullmatch(r'[A-Z_]+',reason):
                reason = type(error).__name__
            record['identity_recovery'] = {'status':'UNAVAILABLE','reason':reason}
        result.append(record)
    return result
