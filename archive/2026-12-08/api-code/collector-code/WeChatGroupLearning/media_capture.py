"""有限读取本机已有图片；不点击界面、不播放音视频、不请求远程原图。"""
from __future__ import annotations
import argparse
from contextlib import closing
from datetime import datetime,timezone,timedelta
import hashlib
import importlib
import json
import msvcrt
import os
from pathlib import Path
import re
import sqlite3
import sys
import win32crypt
from image_validation import inspect_local_image
from replica_backend import ROOT,PRIVATE,connect,pin_existing_snapshots


def saved_reader():
    # Apply the same saved-key-only gate as ordinary collection before connect().
    sys.path.insert(0,str(ROOT/'deployment'))
    from native_preflight import probe
    gate=json.loads((ROOT/'deployment/native-cutover.json').read_text(encoding='utf-8'))
    if not (gate.get('owner_confirmed_native_account') and gate.get('source_schedule_stopped_confirmed')):
        raise RuntimeError('Native cutover is not confirmed')
    check=probe(gate['db_storage'],PRIVATE/'replica_keys.dpapi')
    if not check['all_required_saved_keys_valid']:
        raise RuntimeError('Saved native database keys are not valid')
    config=json.loads((PRIVATE/'replica_config.json').read_text(encoding='utf-8'))
    if Path(config['db_storage']).resolve()!=Path(gate['db_storage']).resolve():
        raise RuntimeError('Saved account directory differs from confirmed native directory')
    return pin_existing_snapshots(connect())


def named_image_md5(row):
    """从命名图片字段取引用；支持原始文本和已安装zstd消息，不把任意密钥当MD5。"""
    for field in ('content','compress_content'):
        value=row.get(field)
        if isinstance(value,bytes):
            if value[:4]==b'\x28\xb5\x2f\xfd':
                try:
                    import zstandard
                    value=zstandard.ZstdDecompressor().decompress(value,max_output_size=200000)
                except Exception:
                    continue
            if len(value)>200000:continue
            try:value=value.decode('utf-8')
            except UnicodeDecodeError:continue
        if not isinstance(value,str) or len(value)>200000:continue
        matches=set(re.findall(r'<img\b[^>]*\bmd5\s*=\s*[\"\x27]([0-9a-fA-F]{32})[\"\x27]',value,re.I))
        if len(matches)==1:return next(iter(matches)).lower()
    return None


def validate_targets(group,limit,targets):
    if targets is None:return None
    fields={'group_key','group_id','shard','local_id','version_hash','server_id','source_ts'}
    if type(limit) is not int or not 1<=limit<=20 or type(targets) is not list or not 1<=len(targets)<=limit:
        raise ValueError('TARGET_COUNT_MUST_FIT_FINITE_LIMIT')
    result=[];seen=set()
    for target in targets:
        if type(target) is not dict or set(target)!=fields or target['group_key']!=group:
            raise ValueError('EXACT_TARGET_IDENTITY_REQUIRED')
        if any(type(target[k]) is not str or not target[k].strip() for k in ('group_key','group_id','shard','version_hash','server_id')):
            raise ValueError('TARGET_STRING_IDENTITY_INVALID')
        if any(type(target[k]) is not int or not 0<=target[k]<2**63 for k in ('local_id','source_ts')):
            raise ValueError('TARGET_INTEGER_IDENTITY_INVALID')
        if not re.fullmatch(r'[0-9a-f]{64}',target['version_hash']) or not target['server_id'].isdigit():
            raise ValueError('TARGET_VERSION_OR_SERVER_INVALID')
        key=(target['group_id'],target['shard'],target['local_id'])
        if key in seen:raise ValueError('DUPLICATE_TARGET_PARENT')
        seen.add(key);result.append(dict(target))
    return result


def prioritize_capture_rows(rows,group,limit,history):
    """Try new versions first, then rotate oldest attempts, including decoded tiers."""
    if type(limit) is not int or not 1<=limit<=20 or type(history) is not list:
        raise ValueError('FINITE_MEDIA_HISTORY_SELECTION_REQUIRED')
    fields=('group_id','shard','local_id','version_hash','server_id','source_ts')
    def identity(row):
        return tuple(str(row.get(k)) if k=='server_id' else row.get(k) for k in fields)
    checked={}
    for entry in history:
        if not isinstance(entry,dict) or entry.get('group_key')!=group:continue
        try:
            observed=datetime.fromisoformat(entry.get('checked_at') or entry.get('obtained_at'))
            if observed.tzinfo is None:raise ValueError('Unqualified attempt clock')
            stamp=observed.timestamp()
        except (ValueError,TypeError,OverflowError,OSError):stamp=0.0
        key=identity(entry)
        checked[key]=max(checked.get(key,float('-inf')),stamp)
    def priority(row):
        key=identity(row)
        return (1,checked[key],-row['source_ts']) if key in checked else (0,0,-row['source_ts'])
    return sorted(rows,key=priority)[:limit]


def select_capture_rows(con,group,limit,targets=None,history=None):
    targets=validate_targets(group,limit,targets)
    fields='group_id,shard,local_id,version_hash,server_id,source_ts,sender_name'
    if targets is None:
        candidate_limit=20 if history is not None else limit
        rows=[dict(r) for r in con.execute("SELECT "+fields+" FROM latest_messages WHERE group_key=? AND msg_type='图片' ORDER BY source_ts DESC,shard,local_id LIMIT ?",(group,candidate_limit))]
        return (prioritize_capture_rows(rows,group,limit,history) if history is not None else rows),[]
    rows=[];failures=[]
    for target in targets:
        parent=con.execute('SELECT '+fields+',msg_type,content FROM latest_messages WHERE group_key=? AND shard=? AND local_id=?',
                           (group,target['shard'],target['local_id'])).fetchone()
        status=None;row=dict(parent) if parent else None
        if row is None:status='TARGET_PARENT_NOT_CURRENT'
        elif row['msg_type']!='图片':status='TARGET_NOT_IMAGE'
        elif any(str(row[k])!=str(target[k]) for k in target if k!='group_key'):status='TARGET_IDENTITY_MISMATCH'
        else:
            md5s=set(re.findall(r'\bmd5=[\"\x27]?([0-9a-fA-F]{32})\b',row['content'] or ''))
            if len(md5s)!=1:status='TARGET_IMAGE_REFERENCE_UNKNOWN'
            else:
                row['expected_image_md5']=next(iter(md5s)).lower()
                row.pop('content');row.pop('msg_type');rows.append(row)
        if status:
            failures.append({**target,'status':status,'selection_matched':False,'quality':'not_available',
                             'checked_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),
                             'actual_visual_read':False,'process_key_extraction_allowed':False,'local_candidates':[]})
    return rows,failures


def capture(group,limit,db=None,targets=None):
    allowed={x['key']:x for x in json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))['groups']}
    if group not in allowed:raise ValueError('未授权的群')
    targets=validate_targets(group,limit,targets)
    if targets is not None:
        # Reject stale targets before constructing a native reader or touching image keys.
        with closing(sqlite3.connect((ROOT/'data/messages.sqlite').resolve().as_uri()+'?mode=ro',uri=True)) as preview:
            preview.row_factory=sqlite3.Row;preview.execute('PRAGMA query_only=ON')
            selected,failures=select_capture_rows(preview,group,limit,targets)
        if not selected:return failures
    db=db or saved_reader()
    mod=importlib.import_module('wechatauto.media')
    dest=ROOT/'exports'/'media'/group;dest.mkdir(parents=True,exist_ok=True)
    media=mod.MediaDownloader(db,save_dir=str(dest))
    upstream_reference=media._img_md5
    def selected_reference(row):
        return named_image_md5(row) or upstream_reference(row)
    media._img_md5=selected_reference
    keyfile=PRIVATE/'image_key.dpapi'
    def load():
        if not keyfile.exists():return None
        plain=bytearray(win32crypt.CryptUnprotectData(keyfile.read_bytes(),None,None,None,0)[1])
        try:
            value=plain.decode()
            if value.startswith('{'):
                saved=json.loads(value)
                if saved['account']!=db.account:raise RuntimeError('Image key account differs')
                media._xor_key=saved['image_xor']
                value=saved['image_aes']
            return value if media._validate_key(value) else None
        finally:plain[:]=b'\0'*len(plain)
    media._load_persisted_key=load
    def prohibited(*args,**kwargs):
        raise RuntimeError('Media capture does not initialize or replace image keys')
    media._persist_key=prohibited
    media._scan_aes_key=lambda *a,**k:None
    con=sqlite3.connect((ROOT/'data'/'messages.sqlite').resolve().as_uri()+'?mode=ro',uri=True)
    con.row_factory=sqlite3.Row
    con.execute('PRAGMA query_only=ON')
    con.execute('BEGIN')
    manifest_path=ROOT/'exports'/'media'/'manifest.json'
    existing=json.loads(manifest_path.read_text(encoding='utf-8')) if manifest_path.exists() else []
    rows,selection_failures=select_capture_rows(con,group,limit,targets,history=existing)
    entries=list(selection_failures)
    for row in rows:
        expected_md5=row.pop('expected_image_md5',None)
        uid,shard,mid=row['group_id'],row['shard'],row['local_id']
        entry={'group_key':group,**dict(row),
               'obtained_at':datetime.now(timezone(timedelta(hours=8))).isoformat(),'actual_visual_read':False,
               'process_key_extraction_allowed':False,'local_candidates':[],'selection_matched':True}
        try:
            native=con.execute('SELECT shard,local_id,version_hash,server_id FROM source_current_messages '
                    'WHERE group_id=? AND canonical_shard=? AND canonical_local_id=? AND canonical_version_hash=? '
                    'ORDER BY observed_at DESC LIMIT 1',(uid,shard,mid,row['version_hash'])).fetchone()
            if native is None:
                entry.update(status='NATIVE_ID_NOT_MAPPED',quality='not_available')
                entries.append(entry)
                continue
            entry['native_identity']=dict(native)
            native_row=db.get_message_row(uid,native['local_id'],local_type=3,shard=native['shard'])
            if not native_row or str(native_row['server_id'])!=str(row['server_id']):
                entry.update(status='NATIVE_SNAPSHOT_ID_MISMATCH',quality='not_available')
                entries.append(entry)
                continue
            image_md5=media._img_md5(native_row)
            if expected_md5 and (not isinstance(image_md5,str) or image_md5.lower()!=expected_md5):
                entry.update(status='NATIVE_IMAGE_REFERENCE_MISMATCH',quality='not_available')
                entries.append(entry)
                continue
            if (expected_md5 or named_image_md5(native_row)) and isinstance(image_md5,str) and re.fullmatch(r'[0-9a-fA-F]{32}',image_md5):
                entry['source_image_md5']=image_md5.lower()
            files=media._image_files(uid,image_md5) if image_md5 else {}
            for tier,(candidate,size) in files.items():
                p=Path(candidate).resolve()
                relative=p.relative_to(Path(db.account_dir).resolve()).as_posix()
                with p.open('rb') as source:header=source.read(6)
                entry['local_candidates'].append({'tier':tier,'account_relative_path':relative,'bytes':size,
                    'sha256':hashlib.sha256(p.read_bytes()).hexdigest(),
                    'container':'V2' if header==mod.V2_MAGIC else 'V1' if header==mod.V1_MAGIC else 'legacy_or_unknown'})
            if not files:
                entry.update(status='LOCAL_FILE_MISSING' if image_md5 else 'IMAGE_REFERENCE_NOT_FOUND',quality='not_available')
                entries.append(entry)
                continue
            # Upstream defaults scan all account attachments for sample headers.
            # Keep every probe inside this selected, authorized message instead.
            sample=next(iter(files.values()))[0]
            def probe_header():
                with open(sample,'rb') as source:header=source.read(32)
                return header[15:31] if header[:6]==mod.V2_MAGIC else header[mod.V1_HEADER_SZ:mod.V1_HEADER_SZ+16]
            media._probe_ct=lambda *a,**k:probe_header()
            media._collect_templates=lambda *a,**k:[p for tier,(p,size) in files.items() if tier=='thumb']
            if all(x['container']=='V2' for x in entry['local_candidates']) and not keyfile.exists():
                entry.update(status='LOCAL_ENCRYPTED_IMAGE_KEY_NOT_SAVED',quality='not_available')
                entries.append(entry)
                continue
            path=media.download_image(uid,native['local_id'],save_dir=str(dest),tier='best',shard=native['shard'])
            if not path:entry.update(status='LOCAL_FILE_MISSING',quality='not_available')
            else:
                p=Path(path)
                entry.update(path=str(p), **inspect_local_image(p))
                entry.update(status='DECODED',sha256=hashlib.sha256(p.read_bytes()).hexdigest(),
                             quality='thumbnail' if '_thumb' in p.stem else 'original_tier' if p.stem.endswith('_h') else 'local_default_download')
        except Exception as exc:
            entry.update(status='FAILED',error=str(exc)[:300])
        entries.append(entry)
    con.close()
    forbidden=[n for n in sys.modules if n.startswith('wechatauto.') and n not in ('wechatauto.db','wechatauto.logger','wechatauto.media')]
    if forbidden:raise RuntimeError('Unexpected upstream modules loaded')
    persisted=[x for x in entries if x.get('selection_matched',True)]
    if not persisted:return entries
    replace={(x['group_key'],x['shard'],x['local_id']) for x in persisted}
    all_entries=[x for x in existing if (x['group_key'],x['shard'],x['local_id']) not in replace]+persisted
    temporary=manifest_path.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(all_entries,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    os.replace(temporary,manifest_path)
    return entries


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--group',default='weiping_share',help='Whitelist group key, or all five authorized groups')
    p.add_argument('--limit',type=int,default=2)
    p.add_argument('--targets-file',type=Path,help='Optional JSON {targets:[complete canonical parent identities]}; one allowed group, max20')
    args=p.parse_args()
    job=ROOT/'deployment'/('native-media-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    job.mkdir(exist_ok=False)
    result={'started_utc':datetime.now(timezone.utc).isoformat(),'process_key_extraction_allowed':False,
            'image_key_changed':False,'ui_actions':False,'network_downloads':False,'audio_video_played':False,
            'actual_visual_read':False,'status':'STARTING'}
    lock=(ROOT/'deployment/native_cycle.lock').open('a+b')
    lock.seek(0);acquired=False
    try:
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1);acquired=True
        except OSError:
            result['status']='SKIPPED_EXISTING_NATIVE_CYCLE'
            return 0
        allowed=[x['key'] for x in json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))['groups']]
        groups=allowed if args.group=='all' else [args.group]
        if not set(groups)<=set(allowed):raise ValueError('未授权的群')
        targets=None;finite_limit=max(1,min(20,args.limit))
        if args.targets_file:
            if len(groups)!=1 or args.targets_file.stat().st_size>20000:raise ValueError('FINITE_SINGLE_GROUP_TARGET_FILE_REQUIRED')
            raw=args.targets_file.read_bytes();payload=json.loads(raw)
            if type(payload) is not dict or set(payload)!={'targets'}:raise ValueError('TARGET_FILE_SHAPE_REQUIRED')
            targets=validate_targets(groups[0],finite_limit,payload['targets'])
            result['target_file']={'path':str(args.targets_file.resolve()),'sha256':hashlib.sha256(raw).hexdigest(),'count':len(targets)}
        db=None if targets is not None else saved_reader()
        result['entries']=[entry for group in groups for entry in capture(group,finite_limit,db,targets=targets)]
        result['upstream_modules_loaded']=sorted(n for n in sys.modules if n.startswith('wechatauto.'))
        result['status']='FINITE_LOCAL_MEDIA_CHECK_FINISHED'
        return 0
    except Exception as exc:
        result.update(status='FINITE_LOCAL_MEDIA_CHECK_FAILED',error_type=type(exc).__name__)
        return 1
    finally:
        result['ended_utc']=datetime.now(timezone.utc).isoformat()
        (job/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if acquired:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        lock.close()
        counts={}
        for entry in result.get('entries',[]):counts[entry['status']]=counts.get(entry['status'],0)+1
        print(json.dumps({'status':result['status'],'counts':counts,'receipt':str(job/'receipt.json')},ensure_ascii=False))


if __name__=='__main__':
    raise SystemExit(main())
