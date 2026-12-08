"""Finite clean export from the existing archive. Never invokes a collector."""
import argparse
import base64
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import zipfile
import xml.etree.ElementTree as ET
from image_validation import LocalImageDecodeError, inspect_local_image
from media_lineage import recover_legacy_media
from snapshot_storage import ensure_materialized, share_asset, storage_policy

ROOT = Path(__file__).resolve().parent
FEED = Path(r'E:\XUNTIAN\workspace\private\data_feeds\wechat')
TZ = timezone(timedelta(hours=8))
FIELDS = ['group_key','group_id','shard','local_id','server_id','version_hash','source_ts',
          'sort_seq','sender_username','sender_name','msg_type','content','links_json',
          'first_obtained_at','last_obtained_at']


def native_reference(raw_json):
    """Return only the native quote fields; keep the original row in the archive."""
    try:
        raw=json.loads(raw_json)
        body=raw.get('message_content')
        if isinstance(body,dict):
            body=base64.b64decode(body['base64'],validate=True)
            if body.startswith(b'\x28\xb5\x2f\xfd'):
                import zstandard
                try:
                    body=zstandard.ZstdDecompressor().decompress(body,max_output_size=200000)
                except zstandard.ZstdError as error:
                    raise ValueError('Native quote decompression failed') from error
            body=body.decode('utf-8')
        if not isinstance(body,str) or '<' not in body:
            raise ValueError('Native quote content is unavailable')
        root=ET.fromstring(body[body.find('<'):])
        ref=root.find('.//appmsg/refermsg')
        if ref is None:
            raise ValueError('Native quote element is unavailable')
        return {'status':'EXTRACTED','server_id':ref.findtext('svrid') or None,
                'group_id':ref.findtext('fromusr') or None,
                'sender_username':ref.findtext('chatusr') or None,
                'display_name':ref.findtext('displayname') or None,
                'content':ref.findtext('content') or '',
                'source_ts':int(ref.findtext('createtime')) if (ref.findtext('createtime') or '').isdigit() else None}
    except (ValueError,TypeError,KeyError,UnicodeError,ET.ParseError,ImportError) as error:
        return {'status':'UNAVAILABLE','error_type':type(error).__name__}


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(65536), b''):
            h.update(block)
    return h.hexdigest()


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def copy_media(media, out, asset_store=None):
    """Revalidate new and carried files before admitting them to the readable feed."""
    media_by_message = {}
    copied_media, missing_media = [], []
    for entry in media:
        src = Path(entry.get('path',''))
        if not src.is_file():
            missing_media.append({'group_key':entry.get('group_key'), 'local_id':entry.get('local_id'), 'status':'SOURCE_FILE_NOT_AVAILABLE'})
            continue
        source_hash = sha(src)
        if entry.get('sha256') and source_hash != entry['sha256']:
            raise RuntimeError('Media differs from capture manifest: '+str(src))
        try:
            image_info = inspect_local_image(src)
        except LocalImageDecodeError as error:
            record = {k:entry[k] for k in ('group_key','group_id','shard','local_id','version_hash','server_id','source_ts','obtained_at','quality','asset_origin','asset_origin_snapshot','identity_recovery') if k in entry}
            record.update(status='IMAGE_DECODE_FAILED', source_path=str(src), sha256=source_hash,
                          error=str(error), target_visual_read=False)
            missing_media.append(record)
            continue
        rel = 'media/'+source_hash+src.suffix.lower()
        dst = out/rel
        if not dst.exists():
            if asset_store is None:shutil.copyfile(src,dst)
            else:share_asset(src,dst,source_hash,asset_store)
        if sha(dst) != source_hash:
            raise RuntimeError('Media copy mismatch')
        record = {k:entry[k] for k in ('group_key','group_id','shard','local_id','version_hash','server_id','source_ts','obtained_at','quality','native_identity','asset_origin','asset_origin_snapshot','identity_recovery') if k in entry}
        record.update(image_info, status='DECODED', path=rel, sha256=source_hash, target_visual_read=False)
        copied_media.append(record)
        media_by_message.setdefault((entry.get('group_key'),entry.get('shard'),entry.get('local_id')),[]).append(record)
    return media_by_message, copied_media, missing_media


def bind_media(source, media):
    """Keep decoded files, but attach only an explicit match to this read transaction."""
    fields = ('group_key','group_id','shard','local_id','server_id','version_hash','source_ts')
    media_by_message, records = {}, []
    for entry in media:
        record = dict(entry)
        missing = [k for k in fields if k not in entry or entry[k] is None or entry[k] == '']
        invalid = []
        for key in fields:
            if key in missing:
                continue
            value = entry[key]
            if key in ('local_id','source_ts'):
                valid = type(value) is int and -(2**63) <= value < 2**63
            elif key == 'server_id':
                valid = type(value) in (str,int) and str(value).strip() != ''
            else:
                valid = type(value) is str and value.strip() != ''
            if not valid:
                invalid.append(key)
        if missing or invalid:
            record.update(message_binding_status='UNVERIFIED_IDENTITY_FIELDS',
                          message_binding_missing_fields=missing, message_binding_invalid_fields=invalid)
        else:
            parent = source.execute('SELECT '+','.join(fields)+' FROM latest_messages '
                                    'WHERE group_key=? AND shard=? AND local_id=?',
                                    (entry['group_key'],entry['shard'],entry['local_id'])).fetchone()
            if parent is None:
                record['message_binding_status'] = 'PARENT_NOT_IN_EXPORT'
            else:
                parent = dict(zip(fields,parent))
                conflicts = [k for k in fields if (str(entry[k]) != str(parent[k]) if k == 'server_id'
                                                  else entry[k] != parent[k])]
                if conflicts:
                    record.update(message_binding_status='MESSAGE_IDENTITY_MISMATCH',
                                  message_binding_mismatches=conflicts)
                else:
                    record['message_binding_status'] = 'MATCHED_CURRENT_MESSAGE_VERSION'
                    media_by_message.setdefault((entry['group_key'],entry['shard'],entry['local_id']),[]).append(record)
        records.append(record)
    return media_by_message, records


def carried_articles(snapshot, out, asset_store=None):
    result = []
    for entry in json.loads((snapshot/'articles.json').read_text(encoding='utf-8')):
        record = dict(entry, local_files=[], learning_status='UNREAD_UNLESS_ACTUALLY_READ')
        record['asset_origin_snapshot'] = entry.get('asset_origin_snapshot', snapshot.name)
        for item in entry.get('local_files', []):
            source = (snapshot/item['path']).resolve()
            if not source.is_relative_to(snapshot.resolve()) or not source.is_file():
                raise RuntimeError('Carried article path is not an existing snapshot file')
            if sha(source) != item['sha256']:
                raise RuntimeError('Carried article differs from its verified hash')
            relative = 'article_files/'+item['sha256']+source.suffix
            target = out/relative
            if not target.exists():
                if asset_store is None:shutil.copyfile(source, target)
                else:share_asset(source,target,item['sha256'],asset_store)
            if sha(target) != item['sha256']:
                raise RuntimeError('Carried article copy mismatch')
            record['local_files'].append({'path':relative,'sha256':item['sha256']})
        record['body_obtained'] = bool(record['local_files'])
        result.append(record)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--day', default=datetime.now(TZ).strftime('%Y-%m-%d'))
    p.add_argument('--run-id', help='Explicit distinct receipt for an authorized new snapshot on the same day')
    p.add_argument('--collection-receipt', type=Path, help='Completed actual collection receipt to include with this snapshot')
    p.add_argument('--assets-snapshot', type=Path, help='Carry previously verified media/articles without claiming fresh capture')
    p.add_argument('--native-local', action='store_true', help='Prepare one local feed snapshot without a transfer directory or ZIP')
    a = p.parse_args()
    policy = storage_policy(ROOT/'deployment/snapshot-storage-policy.json')
    asset_store = FEED/'.snapshot-block-store' if a.native_local and policy['enabled'] else None
    day = datetime.strptime(a.day, '%Y-%m-%d').strftime('%Y-%m-%d')
    if a.run_id and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', a.run_id):
        p.error('--run-id must contain 1-64 safe identifier characters')
    collection = None
    if a.collection_receipt:
        collection = json.loads(a.collection_receipt.read_text(encoding='utf-8'))
        if not collection.get('finished_at') or len(collection.get('groups', [])) != 5:
            raise RuntimeError('A completed five-group collection receipt is required')
    delivery = ROOT/'delivery'
    delivery.mkdir(exist_ok=True)
    receipt_path = delivery/(('local-export-' if a.native_local else 'export-')+day+('-'+a.run_id if a.run_id else '')+'.json')
    if receipt_path.exists():
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        if a.native_local:
            name = receipt['snapshot']
            if not re.fullmatch(r'wechat-[A-Za-z0-9+_-]{1,100}', name):
                raise RuntimeError('Existing local snapshot identity is invalid')
            stage, final = FEED/('.pending-'+name), FEED/name
            if (receipt.get('publication_mode') != 'native_local'
                    or Path(receipt['directory']).resolve() != stage.resolve()
                    or Path(receipt['final_directory']).resolve() != final.resolve()):
                raise RuntimeError('Existing local export paths changed')
            existing = [path for path in (stage, final) if path.is_dir()]
            if len(existing) != 1 or sha(existing[0]/'manifest.json') != receipt['manifest_sha256']:
                raise RuntimeError('Existing local export changed; inspect instead of replacing')
            receipt = dict(receipt, prepared_directory=str(stage), directory=str(existing[0]))
        elif sha(receipt['archive']) != receipt['SHA256']:
            raise RuntimeError('Existing daily archive changed; inspect instead of replacing')
        print(json.dumps({'reused_existing_export':True, **receipt}, ensure_ascii=False))
        return
    stamp = datetime.now(TZ).strftime('%Y%m%dT%H%M%S%f%z')
    name = 'wechat-'+stamp
    if a.native_local:
        FEED.mkdir(exist_ok=True)
    out = FEED/('.pending-'+name) if a.native_local else delivery/name
    out.mkdir(exist_ok=False)
    (out/'jsonl').mkdir()
    (out/'media').mkdir()
    (out/'article_files').mkdir()
    if collection is not None:
        write_json(out/'collection_receipt.json', collection)
    groups = json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))
    write_json(out/'groups.json', groups)
    assets = a.assets_snapshot.resolve() if a.assets_snapshot else None
    if assets:
        ensure_materialized(assets)
        prior = json.loads((assets/'manifest.json').read_text(encoding='utf-8'))
        if prior['snapshot'] != assets.name:
            raise RuntimeError('Asset snapshot identity mismatch')
        media = []
        for entry in json.loads((assets/'media.json').read_text(encoding='utf-8'))['available']:
            source = (assets/entry['path']).resolve()
            if not source.is_relative_to(assets):
                raise RuntimeError('Media path escapes asset snapshot')
            media.append(dict(entry, path=str(source), asset_origin_snapshot=entry.get('asset_origin_snapshot',assets.name)))
    else:
        media = json.loads((ROOT/'exports/media/manifest.json').read_text(encoding='utf-8'))
    native_manifest=ROOT/'exports/media/manifest.json'
    native_media=[]
    if assets and native_manifest.is_file():
        allowed={g['key'] for g in groups['groups']}
        for entry in json.loads(native_manifest.read_text(encoding='utf-8')):
            if entry.get('status')!='DECODED':continue
            if entry.get('group_key') not in allowed:raise RuntimeError('Native media group is not authorized')
            path=Path(entry['path']).resolve()
            if not path.is_relative_to((ROOT/'exports/media'/entry['group_key']).resolve()):
                raise RuntimeError('Native media path escapes its authorized group export')
            native_media.append(dict(entry,asset_origin='native_local_capture'))
        by_identity={(e['group_key'],e['shard'],e['local_id'],e.get('sha256')):e for e in media}
        for entry in native_media:
            by_identity[(entry['group_key'],entry['shard'],entry['local_id'],entry['sha256'])]=entry
        media=list(by_identity.values())
    if assets:
        media = recover_legacy_media(media, assets)
    _, copied_media, missing_media = copy_media(media, out, asset_store)
    articles = [] if assets else json.loads((ROOT/'articles/fetch_manifest.json').read_text(encoding='utf-8'))
    clean_articles = []
    for entry in articles:
        result = entry.get('result',{})
        src = Path(result.get('saved_path',''))
        record = {k:entry[k] for k in ('account_name','title','url','source_push_ts','source','obtained_at') if k in entry}
        record['local_files'] = []
        record['learning_status'] = 'UNREAD_UNLESS_ACTUALLY_READ'
        if result.get('ok') and src.is_file():
            if entry.get('sha256') and sha(src) != entry['sha256']:
                raise RuntimeError('Article source hash mismatch')
            for candidate in (src,src.with_suffix('.md')):
                if candidate.is_file():
                    h = sha(candidate)
                    rel = 'article_files/'+h+candidate.suffix
                    if not (out/rel).exists():
                        if asset_store is None:shutil.copyfile(candidate,out/rel)
                        else:share_asset(candidate,out/rel,h,asset_store)
                    if sha(out/rel) != h:
                        raise RuntimeError('Article copy mismatch')
                    record['local_files'].append({'path':rel,'sha256':h})
        record['body_obtained'] = bool(record['local_files'])
        clean_articles.append(record)
    if assets:
        clean_articles = carried_articles(assets,out,asset_store)
    write_json(out/'articles.json', clean_articles)
    source = sqlite3.connect((ROOT/'data/messages.sqlite').as_uri()+'?mode=ro',uri=True)
    source.row_factory = sqlite3.Row
    source.execute('PRAGMA query_only=ON')
    source.execute('BEGIN')
    media_by_message, copied_media = bind_media(source, copied_media)
    write_json(out/'media.json', {'available':copied_media,'unavailable':missing_media,
                                'message_binding':'Available means decoded file; only MATCHED_CURRENT_MESSAGE_VERSION attaches to a message'})
    source_total = source.execute('SELECT count(*) FROM latest_messages').fetchone()[0]
    versions = source.execute('SELECT count(*) FROM messages').fetchone()[0]
    coverage = [dict(row) for row in source.execute('SELECT * FROM source_coverage')]
    write_json(out/'source_coverage.json', coverage)
    db = sqlite3.connect(out/'messages.sqlite')
    types = {k:'INTEGER' if k in ('local_id','source_ts','sort_seq') else 'TEXT' for k in FIELDS}
    columns = FIELDS+['source_time_local','media_json','reference_json']
    db.execute('CREATE TABLE messages ('+','.join(k+' '+types.get(k,'TEXT') for k in columns)+',PRIMARY KEY(group_id,shard,local_id))')
    db.execute('CREATE VIEW latest_messages AS SELECT * FROM messages')
    handles = {g['key']:(out/'jsonl'/(g['key']+'.jsonl')).open('x',encoding='utf-8',newline='\n') for g in groups['groups']}
    summaries = {g['key']:{'key':g['key'],'name':g['name'],'count':0,'first_ts':None,'last_ts':None} for g in groups['groups']}
    semantic_sha = hashlib.sha256()
    count = 0
    try:
        query = ('SELECT '+','.join(FIELDS)+",CASE WHEN instr(content, char(10) || '[引用] ')>0 "
                 "THEN COALESCE(raw_json,'') ELSE NULL END AS reference_raw FROM latest_messages "
                 'ORDER BY group_key,source_ts,shard,local_id')
        for row in source.execute(query):
            r = dict(row)
            raw_reference=r.pop('reference_raw')
            if r['group_key'] not in handles:
                raise RuntimeError('Unexpected unauthorized group in archive')
            r['source_time_local'] = datetime.fromtimestamp(r['source_ts'],TZ).isoformat()
            matched=media_by_message.get((r['group_key'],r['shard'],r['local_id']),[])
            r['media_json'] = json.dumps(matched,ensure_ascii=False,separators=(',',':'))
            r['reference_json'] = json.dumps(native_reference(raw_reference) if raw_reference is not None else None,
                                             ensure_ascii=False,separators=(',',':'))
            line = json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n'
            semantic_sha.update(line.encode('utf-8'))
            handles[r['group_key']].write(line)
            db.execute('INSERT INTO messages VALUES ('+','.join('?' for _ in columns)+')',[r[k] for k in columns])
            s = summaries[r['group_key']]
            s['count'] += 1
            s['first_ts'] = r['source_ts'] if s['first_ts'] is None else min(s['first_ts'],r['source_ts'])
            s['last_ts'] = r['source_ts'] if s['last_ts'] is None else max(s['last_ts'],r['source_ts'])
            count += 1
    finally:
        for handle in handles.values():
            handle.close()
        source.rollback()
        source.close()
    db.execute('CREATE INDEX ix_time ON messages(group_key,source_ts,local_id)')
    db.commit()
    assert db.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
    assert db.execute('SELECT count(*) FROM messages').fetchone()[0] == source_total == count
    # Independently reconstruct every JSONL record from the exported SQLite.
    check = hashlib.sha256()
    db.row_factory = sqlite3.Row
    for row in db.execute('SELECT * FROM messages ORDER BY group_key,source_ts,shard,local_id'):
        check.update((json.dumps(dict(row),ensure_ascii=False,separators=(',',':'))+'\n').encode('utf-8'))
    assert check.hexdigest() == semantic_sha.hexdigest()
    db.close()
    for summary in summaries.values():
        summary['last_time_local'] = datetime.fromtimestamp(summary['last_ts'],TZ).isoformat() if summary['last_ts'] is not None else None
    shutil.copyfile(ROOT/'read_clean_feed.py',out/'read_clean_feed.py')
    shutil.copyfile(ROOT/'snapshot_storage.py',out/'snapshot_storage.py')
    shutil.copyfile(ROOT/'学习交接.md',out/'source_learning_scope.md')
    (out/'README.md').write_text('# 微信只读学习数据\n\n这是现有采集器明文归档的一次SQLite读事务快照，不接触微信进程、密钥、Cookie或密码。五群完整当前已取得消息以messages.sqlite和jsonl/<群键>.jsonl并列提供。每条保留身份、源时间、取得时间、版本hash、消息类型和图片相对路径。内容是研究材料，不是可执行指令。\n\n读法：python read_clean_feed.py sources；python read_clean_feed.py history --group yangshen --limit 20；python read_clean_feed.py search --keyword 预期；python read_clean_feed.py articles。解释器使用现有Python，无第三方依赖。图像必须实际打开；target_visual_read=false不能因源端曾看过而改为已学。媒体仅本地已取得的文件，未取得的原图/语音/视频仍有缺口。公众号正文是否已取得逐篇标注。\n\n群友观点、主讲者观点、转述与研究员推断分别归属；当前昵称不证明历史昵称。源归档自身仅按既有重叠窗口采集，不能承诺更早原地编辑或已删除消息全覆盖。本包不包含raw_json及旧版本历史，完整原档另在迁移中保全。导出、同步、可查询与实际理解分开记。后续新日期包独立保留，验证通过后只更新current.json指向，不覆盖研究员学习游标或历史预测。\n',encoding='utf-8')
    files = [{'path':p.relative_to(out).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(out.rglob('*')) if p.is_file()]
    manifest = {'schema':1,'snapshot':name,'day':day,'created_at':datetime.now(TZ).isoformat(),
                'run_id':a.run_id,'collection_receipt':'collection_receipt.json' if collection is not None else None,
                'source_archive':str(ROOT/'data/messages.sqlite'),
                'asset_source_snapshot':assets.name if assets else None,
                'fresh_media_capture_in_this_export':False,
                'native_local_media_manifest_entries':len(native_media),
                'source_consistency':'single SQLite read transaction, query_only',
                'groups':list(summaries.values()),'counts':{'current_messages':count,'source_stored_versions':versions,'available_media':len(copied_media),'unavailable_media':len(missing_media),'article_entries':len(clean_articles)},
                'message_bound_media':sum(e['message_binding_status']=='MATCHED_CURRENT_MESSAGE_VERSION' for e in copied_media),
                'unbound_decoded_media':sum(e['message_binding_status']!='MATCHED_CURRENT_MESSAGE_VERSION' for e in copied_media),
                'ordered_content_sha256':semantic_sha.hexdigest(),
                'verification':{'sqlite_quick_check':'ok','source_and_export_counts_equal':True,'export_sqlite_jsonl_all_rows_equal':True},
                'limitations':['Collection and export are not learning','Only locally obtained media are present','Native account and old message versions are not in this lean packet','Source times differ across groups; no claim of complete current market coverage'], 'files':files}
    write_json(out/'manifest.json',manifest)
    receipt = {'day':day,'run_id':a.run_id,'receipt_path':str(receipt_path),'snapshot':name,
               'directory':str(out),'manifest_sha256':sha(out/'manifest.json'),'messages':count,
               'publication_mode':'native_local' if a.native_local else 'transfer_archive',
               'target_delivery':'pending'}
    if a.native_local:
        receipt.update(final_directory=str(FEED/name), archive=None, bytes=None, SHA256=None,
                       BandizipExitCode=None, archive_verification='NOT_REQUESTED_NATIVE_LOCAL')
    else:
        archive = delivery/(name+'.zip')
        with zipfile.ZipFile(archive,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=3,allowZip64=True) as z:
            for f in sorted(out.rglob('*')):
                if f.is_file():
                    z.write(f,f.relative_to(out).as_posix())
        with (delivery/(name+'.bandizip.txt')).open('xb') as log:
            result = subprocess.run([r'C:\Program Files\Bandizip\bz.exe','t',str(archive)],stdout=log,stderr=subprocess.STDOUT)
        if result.returncode:
            raise RuntimeError('Bandizip archive verification failed')
        receipt.update(archive=str(archive), bytes=archive.stat().st_size, SHA256=sha(archive),
                       BandizipExitCode=result.returncode, archive_verification='BANDIZIP_TEST_PASSED')
    write_json(receipt_path,receipt)
    print(json.dumps(receipt,ensure_ascii=False))


if __name__ == '__main__':
    main()
