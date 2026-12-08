"""Export, verify and atomically publish one completed native collection."""
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone, timedelta
from contextlib import closing
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from snapshot_storage import ensure_materialized, maintain_snapshots, seal_snapshot, storage_policy
FEED = Path(r'E:\XUNTIAN\workspace\private\data_feeds\wechat')
GROUPS = {'weiping_chat', 'weiping_share', 'yangshen', 'xueqiu_retail', 'xiaomi_hstech'}


def sha(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def readonly(p):
    c = sqlite3.connect(p.resolve().as_uri() + '?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA query_only=ON')
    return c


def checkpoint(path, result):
    if path is None:
        return
    temp=path.with_name(path.name+'.tmp')
    with temp.open('w',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,indent=2)
        out.write('\n');out.flush();os.fsync(out.fileno())
    os.replace(temp,path)


def publish(collection_path, run_id, transfer_archive=False, checkpoint_path=None, timeout_seconds=None):
    started_monotonic=time.monotonic()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    job = ROOT / 'deployment' / ('native-publish-' + stamp)
    job.mkdir(exist_ok=False)
    result = {'started_utc': datetime.now(timezone.utc).isoformat(), 'run_id': run_id,
              'collection_receipt': str(collection_path), 'pointer_published': False,
              'publication_mode': 'transfer_archive' if transfer_archive else 'native_local',
              'learning_cursor_changed': False, 'prediction_changed': False}
    old_pointer = None
    intended_pointer = None
    pointer_replaced = False
    try:
        collection = json.loads(collection_path.read_text(encoding='utf-8'))
        assert collection.get('finished_at') and {g['key'] for g in collection['groups']} == GROUPS
        old_pointer = (FEED / 'current.json').read_bytes()
        old = FEED / json.loads(old_pointer)['snapshot']
        ensure_materialized(old)
        policy=storage_policy(ROOT/'deployment/snapshot-storage-policy.json')
        use_blocks=policy['enabled'] and not transfer_archive
        env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        command = [sys.executable, '-B', str(ROOT / 'export_clean_feed.py'), '--day',
                   datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d'), '--run-id', run_id,
                   '--collection-receipt', str(collection_path), '--assets-snapshot', str(old)]
        if not transfer_archive:
            command.append('--native-local')
        proc = subprocess.run(command, capture_output=True, text=True, encoding='utf-8',
                              env=env, timeout=300, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        (job / 'export.stdout.private.log').write_text(proc.stdout, encoding='utf-8')
        (job / 'export.stderr.private.log').write_text(proc.stderr, encoding='utf-8')
        assert proc.returncode == 0, 'Native clean export failed; previous pointer retained'
        exported = json.loads(proc.stdout)
        source = Path(exported['directory'])
        snapshot = exported['snapshot']
        assert re.fullmatch(r'wechat-[A-Za-z0-9+_-]{1,100}', snapshot), 'Invalid snapshot identity'
        if transfer_archive:
            assert source.name == snapshot
            archive = Path(exported['archive'])
            assert sha(archive) == exported['SHA256'] and archive.stat().st_size == exported['bytes']
        else:
            assert exported.get('publication_mode') == 'native_local'
            assert source.resolve() == (FEED / ('.pending-' + snapshot)).resolve(), 'Invalid local staging path'
            assert Path(exported['final_directory']).resolve() == (FEED / snapshot).resolve()
            assert all(exported[k] is None for k in ('archive', 'bytes', 'SHA256', 'BandizipExitCode'))
        assert sha(source / 'manifest.json') == exported['manifest_sha256']
        manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
        assert manifest['snapshot'] == snapshot and {g['key'] for g in manifest['groups']} == GROUPS
        assert Path(manifest['source_archive']).resolve() == (ROOT / 'data/messages.sqlite').resolve()
        expected = {r['path']: r for r in manifest['files']}
        assert len({n.casefold() for n in expected}) == len(manifest['files'])
        for n in expected:
            path = PurePosixPath(n)
            assert not path.is_absolute() and '..' not in path.parts and ':' not in n and '\\' not in n
        if transfer_archive:
            with zipfile.ZipFile(archive) as z:
                names = z.namelist()
                assert len({n.casefold() for n in names}) == len(names)
                assert set(names) == set(expected) | {'manifest.json'}
                assert z.testzip() is None
        else:
            assert {p.relative_to(source).as_posix() for p in source.rglob('*') if p.is_file()} == set(expected) | {'manifest.json'}
        proofs = []
        for name, row in expected.items():
            p = source / name
            assert p.resolve().is_relative_to(source.resolve())
            assert p.stat().st_size == row['bytes'] and sha(p) == row['sha256']
            proofs.append({'path': name, 'bytes': row['bytes'], 'sha256': row['sha256']})
        with closing(readonly(source / 'messages.sqlite')) as db:
            assert [r[0] for r in db.execute('PRAGMA quick_check')] == ['ok']
            counts = {r[0]: {'count': r[1], 'last_ts': r[2]} for r in db.execute(
                      'SELECT group_key,count(*),max(source_ts) FROM messages GROUP BY group_key')}
            assert sum(g['count'] for g in counts.values()) == manifest['counts']['current_messages']
            assert all(counts[g['key']]['count'] == g['archive_unique_messages'] for g in collection['groups'])
            duplicate = db.execute("SELECT count(*) FROM (SELECT group_id,server_id FROM messages "
                         "WHERE server_id NOT IN ('','0') GROUP BY group_id,server_id HAVING count(*)>1)").fetchone()[0]
            assert duplicate == 0
            with closing(readonly(old / 'messages.sqlite')) as previous:
                known = {(r[0], str(r[1])) for r in previous.execute('SELECT group_id,server_id FROM messages')}
                previous_tail = previous.execute('SELECT max(source_ts) FROM messages').fetchone()[0]
            sample = None
            for row in db.execute('SELECT group_key,group_id,server_id,shard,local_id,version_hash,source_ts,content '
                                  'FROM messages WHERE source_ts>? ORDER BY source_ts DESC', (previous_tail,)):
                if (row['group_id'], str(row['server_id'])) not in known and row['content']:
                    sample = dict(row)
                    break
        final_target = FEED / snapshot
        assert not final_target.exists(), 'Snapshot already exists; inspect instead of replacing'
        target = source
        if transfer_archive:
            target = final_target
            target.mkdir(exist_ok=False)
            for src in source.rglob('*'):
                if not src.is_file():
                    continue
                dst = target / src.relative_to(source)
                dst.parent.mkdir(parents=True, exist_ok=True)
                with src.open('rb') as f, dst.open('xb') as out:
                    shutil.copyfileobj(f, out, 4 * 1024 * 1024)
                assert sha(dst) == sha(src)
        queries = []
        reader = target / 'read_clean_feed.py'
        for group in sorted(GROUPS):
            q = subprocess.run([sys.executable, '-B', str(reader), '--root', str(target), 'history',
                                '--group', group, '--limit', '1'], capture_output=True, text=True,
                               encoding='utf-8', env=env, timeout=30,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            assert q.returncode == 0
            d = json.loads(q.stdout)
            assert d['snapshot'] == snapshot and d['total'] == counts[group]['count']
            queries.append({'tool': 'history', 'group': group, 'total': d['total'], 'actual_rows': len(d['messages'])})
        if sample:
            tz = timezone(timedelta(hours=8))
            start = datetime.fromtimestamp(sample['source_ts'], tz)
            q = subprocess.run([sys.executable, '-B', str(reader), '--root', str(target), 'history',
                                '--group', sample['group_key'], '--start', start.isoformat(),
                                '--end', (start + timedelta(seconds=1)).isoformat(), '--limit', '1000'],
                               capture_output=True, text=True, encoding='utf-8', env=env, timeout=30,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            assert q.returncode == 0
            rows = json.loads(q.stdout)['messages']
            assert any(r['server_id'] == sample['server_id'] and r['content'] == sample['content'] for r in rows)
            result['new_native_message_cli_proof'] = {k: sample[k] for k in
                   ('group_key', 'group_id', 'server_id', 'shard', 'local_id', 'version_hash', 'source_ts')}
            result['new_native_message_cli_proof']['body_readable_not_emitted'] = True
            keyword = sample['content'].strip()[:4]
            if keyword:
                q = subprocess.run([sys.executable, '-B', str(reader), '--root', str(target), 'search',
                                    '--group', sample['group_key'], '--keyword', keyword, '--limit', '1'],
                                   capture_output=True, text=True, encoding='utf-8', env=env, timeout=30,
                                   creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                assert q.returncode == 0 and json.loads(q.stdout)['total'] > 0
                queries.append({'tool': 'search', 'group': sample['group_key'], 'matched': True, 'body_emitted': False})
        available=json.loads((target/'media.json').read_text(encoding='utf-8'))['available']
        native_media=[e for e in available if e.get('asset_origin')=='native_local_capture']
        result['native_local_media_entries']=len(native_media)
        result['media_quality_counts']={}
        for entry in available:
            quality=entry.get('quality','unspecified')
            result['media_quality_counts'][quality]=result['media_quality_counts'].get(quality,0)+1
        for entry in reversed(native_media):
            with closing(readonly(target/'messages.sqlite')) as db:
                bound=db.execute('SELECT source_time_local FROM messages WHERE group_key=? AND shard=? AND local_id=? AND version_hash=?',
                       (entry['group_key'],entry['shard'],entry['local_id'],entry['version_hash'])).fetchone()
            if not bound:continue
            start=datetime.fromisoformat(bound['source_time_local'])
            query=subprocess.run([sys.executable,'-B',str(reader),'--root',str(target),'history',
                    '--group',entry['group_key'],'--start',start.isoformat(),'--end',(start+timedelta(seconds=1)).isoformat(),
                    '--limit','1000'],capture_output=True,text=True,encoding='utf-8',env=env,timeout=30,
                    creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            assert query.returncode==0
            matched=[row for row in json.loads(query.stdout)['messages'] if row['shard']==entry['shard']
                     and row['local_id']==entry['local_id'] and row['version_hash']==entry['version_hash']]
            assert len(matched)==1 and any(e['path']==entry['path'] and e['sha256']==entry['sha256']
                       for e in json.loads(matched[0]['media_json']))
            assert entry['target_visual_read'] is False
            result['native_media_cli_proof']={k:entry[k] for k in ('group_key','shard','local_id','version_hash','path','sha256','quality','target_visual_read')}
            break
        assert (FEED / 'current.json').read_bytes() == old_pointer, 'Concurrent publisher changed pointer'
        (job / 'current.before.json').write_bytes(old_pointer)
        if not transfer_archive:
            source.rename(final_target)
            target = final_target
            result['directory_transition'] = {'prepared': str(source), 'published': str(target), 'rename_completed': True}
        assert (FEED / 'current.json').read_bytes() == old_pointer, 'Concurrent publisher changed pointer'
        if use_blocks:
            store=FEED/'.snapshot-block-store'
            baseline=seal_snapshot(old,store)
            current_storage=seal_snapshot(target,store,previous=old)
            result['snapshot_storage']={'baseline':baseline,'current':current_storage,
                'store':str(store),'raw_sqlite_hardlinked':False,
                'original_manifest_and_observation_clocks_retained':True}
        assert (FEED / 'current.json').read_bytes() == old_pointer, 'Concurrent publisher changed pointer'
        temp = FEED / ('.current.' + stamp + '.tmp')
        intended_pointer = (json.dumps({'snapshot': snapshot}) + '\n').encode('utf-8')
        with temp.open('xb') as f:
            f.write(intended_pointer)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, FEED / 'current.json')
        pointer_replaced = True
        result.update(pointer_published=True, snapshot=snapshot, snapshot_root=str(target))
        result.update(status='NATIVE_COLLECTION_CLEAN_PUBLISHED', pointer_published=True,
                      snapshot=snapshot, snapshot_root=str(target), previous_snapshot=old.name,
                      counts=manifest['counts'], groups=counts, actual_queries=queries,
                      source_archive=str(ROOT / 'data/messages.sqlite'),
                      zip_sha256=exported['SHA256'], manifest_sha256=exported['manifest_sha256'],
                      duplicate_logical_server_ids=duplicate, media_scope='verified prior assets and available native local captures; quality and unread state recorded per file',
                      actual_collection_warnings_preserved=bool(collection.get('warnings')))
        (job / 'file-proof.json').write_text(json.dumps(proofs, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        result['job_directory']=str(job)
        result['storage_maintenance']={'status':'PENDING'}
        result['status']='SNAPSHOT_PUBLISHED_MAINTENANCE_PENDING'
        checkpoint(checkpoint_path,result)
        if use_blocks:
            budget=75.0
            if timeout_seconds is not None:
                budget=max(0.0,min(budget,timeout_seconds-(time.monotonic()-started_monotonic)-20.0))
            try:
                result['storage_maintenance']=maintain_snapshots(
                    FEED,policy,store,max_snapshots=2,deadline=time.monotonic()+budget)
            except Exception as maintenance_error:
                result['storage_maintenance']={'status':'FAILED',
                    'error_type':type(maintenance_error).__name__,'error':str(maintenance_error)}
        else:
            result['storage_maintenance']={'status':'NOT_REQUIRED'}
        maintenance_status=result['storage_maintenance']['status']
        result['status']=('NATIVE_COLLECTION_CLEAN_PUBLISHED' if maintenance_status in ('COMPLETED','NOT_REQUIRED')
                          else 'SNAPSHOT_PUBLISHED_MAINTENANCE_FAILED' if maintenance_status=='FAILED'
                          else 'SNAPSHOT_PUBLISHED_MAINTENANCE_INCOMPLETE')
        result['ended_utc'] = datetime.now(timezone.utc).isoformat()
        (job / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        (target / 'target-acceptance-receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        checkpoint(checkpoint_path,result)
        return result
    except Exception as exc:
        observation = {'observed_utc': datetime.now(timezone.utc).isoformat(), 'state': 'UNREADABLE'}
        try:
            current = (FEED / 'current.json').read_bytes()
            observation.update(bytes=len(current), sha256=hashlib.sha256(current).hexdigest())
            if intended_pointer is not None and current == intended_pointer:
                observation['state'] = 'INTENDED_SNAPSHOT_CURRENT'
            elif old_pointer is not None and current == old_pointer:
                observation['state'] = 'PREVIOUS_POINTER_CURRENT'
            else:
                observation['state'] = 'OTHER_POINTER_CURRENT'
        except OSError as pointer_error:
            observation['error_type'] = type(pointer_error).__name__
        status = ('SNAPSHOT_PUBLISHED_FOLLOWUP_FAILED' if pointer_replaced else
                  'PUBLISH_FAILED_PREVIOUS_POINTER_RETAINED' if observation['state'] == 'PREVIOUS_POINTER_CURRENT' else
                  'PUBLISH_FAILED_POINTER_STATE_UNCONFIRMED')
        result.update(status=status, error_type=type(exc).__name__, error=str(exc),
                      pointer_replace_completed=pointer_replaced, pointer_observation=observation,
                      ended_utc=datetime.now(timezone.utc).isoformat())
        try:
            (job / 'failure.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        except Exception as report_error:
            if hasattr(exc, 'add_note'):
                exc.add_note('Publication failure report could not be written: ' + type(report_error).__name__)
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--collection-receipt', type=Path, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--transfer-archive', action='store_true', help='Explicitly create and verify a transport ZIP plus a delivery copy')
    parser.add_argument('--checkpoint', type=Path)
    parser.add_argument('--timeout-seconds', type=float)
    args = parser.parse_args()
    result=publish(args.collection_receipt,args.run_id,args.transfer_archive,args.checkpoint,args.timeout_seconds)
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['status']=='NATIVE_COLLECTION_CLEAN_PUBLISHED' else 1)
