"""Lossless local snapshot blocks, observation-byte deltas and disposable read cache."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
import argparse
import ctypes
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time
from uuid import uuid4
import zlib

try:
    import msvcrt
except ModuleNotFoundError:
    msvcrt = None

WORKSPACE = Path(r'E:\XUNTIAN\workspace')
DEFAULT_STORE = WORKSPACE/'private/data_feeds/wechat/.snapshot-block-store'
RECIPE = '.snapshot-blocks.json'
BLOCK_SIZE = 256 * 1024
MAX_DEPTH = 4
LEASE_SECONDS = 20 * 60
ASSET_LINK_LIMIT = 900
HEX = re.compile(r'[0-9a-f]{64}')


class StorageError(ValueError):
    pass


class MaintenanceBudgetExceeded(StorageError):
    pass


def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda:source.read(4*1024*1024),b''):digest.update(block)
    return digest.hexdigest()


def xor_blocks(left, right):
    return (int.from_bytes(left, 'little') ^ int.from_bytes(right, 'little')).to_bytes(
        len(left), 'little'
    )


def safe_root(root):
    root=Path(root).resolve()
    if not root.is_relative_to(WORKSPACE.resolve()):
        raise StorageError('Snapshot/cache must remain within the workspace')
    return root


def relative_file(root,name):
    relative=PurePosixPath(name)
    if (not isinstance(name,str) or relative.is_absolute() or '..' in relative.parts
            or ':' in name or '\\' in name or not relative.parts):
        raise StorageError('Unsafe snapshot file path')
    path=(root/name).resolve()
    if not path.is_relative_to(root):raise StorageError('Snapshot file escapes root')
    return path


def packable(name):
    p=PurePosixPath(name)
    return name=='messages.sqlite' or (len(p.parts)>1 and p.parts[0] in {'jsonl','media','article_files'})


def atomic_new(path,raw):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name('.'+path.name+'.tmp-'+uuid4().hex)
    with temporary.open('xb') as out:out.write(raw);out.flush();os.fsync(out.fileno())
    try:
        # These links contain only compressed immutable blocks/metadata, never SQLite.
        os.link(temporary,path)
    except FileExistsError:
        if path.read_bytes()!=raw:raise StorageError('Existing immutable storage value differs')
    finally:
        temporary.unlink()


@contextmanager
def snapshot_lock(root):
    if msvcrt is None:
        raise StorageError('Windows cache locking is unavailable; complete legacy exports remain readable')
    lock=(root/'.snapshot-storage.lock').open('a+b')
    if lock.tell()==0:lock.write(b'0');lock.flush()
    deadline=time.monotonic()+20
    try:
        while True:
            lock.seek(0)
            try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1);break
            except OSError:
                if time.monotonic()>=deadline:raise StorageError('Snapshot cache lock is busy')
                time.sleep(.05)
        try:yield
        finally:lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
    finally:lock.close()


class BlockStore:
    def __init__(self,root=DEFAULT_STORE):
        self.root=safe_root(root)

    def path(self,key):
        if not isinstance(key,str) or not HEX.fullmatch(key):raise StorageError('Invalid content hash')
        return self.root/key[:2]/(key[2:]+'.block')

    def read(self,key,trail=()):
        if key in trail or len(trail)>MAX_DEPTH:raise StorageError('Block delta cycle/depth exceeded')
        with self.path(key).open('rb') as source:
            line=source.readline(4097)
            if len(line)>4096 or not line.endswith(b'\n'):raise StorageError('Invalid block header')
            header=json.loads(line)
            payload=source.read(BLOCK_SIZE*2+4097)
            if len(payload)>BLOCK_SIZE*2+4096:raise StorageError('Oversized encoded block')
        if (header.get('schema')!=1 or header.get('sha256')!=key
                or type(header.get('bytes')) is not int or not 0<header['bytes']<=BLOCK_SIZE
                or type(header.get('depth')) is not int or not 0<=header['depth']<=MAX_DEPTH):
            raise StorageError('Invalid block identity/length')
        decoder=zlib.decompressobj()
        decoded=decoder.decompress(payload,BLOCK_SIZE+1)
        if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail or len(decoded)>BLOCK_SIZE:
            raise StorageError('Invalid or oversized compressed block')
        if header.get('codec')=='xor-zlib':
            base,old=self.read(header.get('base'),(*trail,key))
            if len(base)!=len(decoded) or header['depth']!=old['depth']+1:
                raise StorageError('Delta base length/depth differs')
            decoded=xor_blocks(decoded,base)
        elif header.get('codec')!='zlib' or header.get('base') is not None or header['depth']!=0:
            raise StorageError('Unknown block codec')
        if len(decoded)!=header['bytes'] or hashlib.sha256(decoded).hexdigest()!=key:
            raise StorageError('Reconstructed block SHA differs')
        return decoded,header

    def put(self,raw,base=None):
        if not raw or len(raw)>BLOCK_SIZE:raise StorageError('Invalid raw block length')
        key=hashlib.sha256(raw).hexdigest();path=self.path(key)
        if path.exists():
            existing,header=self.read(key)
            if existing!=raw:raise StorageError('Existing content block differs')
            return key,0,header['codec']
        compressed=zlib.compress(raw,3)
        header={'schema':1,'sha256':key,'bytes':len(raw),'codec':'zlib','base':None,'depth':0}
        if base:
            previous,old=self.read(base)
            if len(previous)==len(raw) and old['depth']<MAX_DEPTH:
                delta=zlib.compress(xor_blocks(raw,previous),3)
                if len(delta)+80<len(compressed):
                    compressed=delta
                    header.update(codec='xor-zlib',base=base,depth=old['depth']+1)
        encoded=(json.dumps(header,separators=(',',':'))+'\n').encode()+compressed
        atomic_new(path,encoded)
        # Read the actual stored bytes before publishing a recipe.
        if self.read(key)[0]!=raw:raise StorageError('New block readback differs')
        return key,len(encoded),header['codec']


def load_recipe(root):
    root=safe_root(root)
    manifest_raw=(root/'manifest.json').read_bytes()
    manifest=json.loads(manifest_raw)
    recipe=json.loads((root/RECIPE).read_text(encoding='utf-8'))
    if (recipe.get('schema')!=1 or recipe.get('snapshot')!=manifest['snapshot']
            or recipe.get('manifest_sha256')!=hashlib.sha256(manifest_raw).hexdigest()):
        raise StorageError('Storage recipe does not bind the original manifest')
    expected={entry['path']:entry for entry in manifest['files'] if packable(entry['path'])}
    rows=recipe.get('files')
    if not isinstance(rows,list) or len(rows)!=len(expected):raise StorageError('Recipe coverage differs')
    seen=set()
    for row in rows:
        name=row['path'];relative_file(root,name)
        if name in seen or name not in expected:raise StorageError('Duplicate/unknown packed file')
        seen.add(name)
        if row['bytes']!=expected[name]['bytes'] or row['sha256']!=expected[name]['sha256']:
            raise StorageError('Recipe file differs from original manifest')
        if type(row['bytes']) is not int or row['bytes']<0 or not HEX.fullmatch(row['sha256']):
            raise StorageError('Invalid packed file length/hash')
        if not isinstance(row.get('chunks'),list):raise StorageError('Packed chunks missing')
        if len(row['chunks'])!=(row['bytes']+BLOCK_SIZE-1)//BLOCK_SIZE:
            raise StorageError('Packed chunk count differs')
        if any(not isinstance(k,str) or not HEX.fullmatch(k) for k in row['chunks']):
            raise StorageError('Invalid packed chunk reference')
    return recipe


def verify_recipe(root,store_root=DEFAULT_STORE,deadline=None):
    recipe=load_recipe(root);store=BlockStore(store_root)
    for row in recipe['files']:
        digest=hashlib.sha256();size=0
        for key in row['chunks']:
            if deadline is not None and time.monotonic() >= deadline:
                raise MaintenanceBudgetExceeded('Snapshot maintenance time budget expired')
            raw,_=store.read(key);digest.update(raw);size+=len(raw)
        if size!=row['bytes'] or digest.hexdigest()!=row['sha256']:
            raise StorageError('Full reconstructed file SHA differs')
    return {'files_verified':len(recipe['files']),'all_original_file_bytes_reconstruct':True}


def seal_snapshot(root,store_root=DEFAULT_STORE,previous=None):
    root=safe_root(root);store=BlockStore(store_root)
    if (root/RECIPE).exists():
        result=verify_recipe(root,store_root)
        return {**result,'recipe_reused':True,'new_block_file_bytes':0,'new_blocks':0}
    manifest_raw=(root/'manifest.json').read_bytes();manifest=json.loads(manifest_raw)
    previous_rows={}
    if previous and (Path(previous)/RECIPE).exists():
        previous_rows={r['path']:r for r in load_recipe(previous)['files']}
    rows=[];new_bytes=0;new_blocks=0;reused=0;delta_blocks=0
    for entry in manifest['files']:
        if not packable(entry['path']):continue
        source=relative_file(root,entry['path']);digest=hashlib.sha256();size=0;chunks=[]
        prior=previous_rows.get(entry['path'],{}).get('chunks',[])
        with source.open('rb') as stream:
            while raw:=stream.read(BLOCK_SIZE):
                index=len(chunks);base=prior[index] if index<len(prior) else None
                key,written,codec=store.put(raw,base)
                chunks.append(key);digest.update(raw);size+=len(raw)
                new_bytes+=written;new_blocks+=bool(written);reused+=not bool(written)
                delta_blocks+=bool(written) and codec=='xor-zlib'
        if size!=entry['bytes'] or digest.hexdigest()!=entry['sha256']:
            raise StorageError('Source file changed or failed original manifest SHA')
        rows.append({k:entry[k] for k in ('path','bytes','sha256')}|{'chunks':chunks})
    recipe={'schema':1,'snapshot':manifest['snapshot'],
            'manifest_sha256':hashlib.sha256(manifest_raw).hexdigest(),
            'created_utc':datetime.now(timezone.utc).isoformat(),'block_size':BLOCK_SIZE,
            'files':rows,'original_manifest_and_receipts_modified':False}
    atomic_new(root/RECIPE,(json.dumps(recipe,ensure_ascii=False,indent=2)+'\n').encode('utf-8'))
    result=verify_recipe(root,store_root)
    return {**result,'recipe_reused':False,'new_block_file_bytes':new_bytes,'new_blocks':new_blocks,
            'reused_block_references':reused,'new_delta_blocks':delta_blocks}


def ensure_materialized(root,store_root=None,lease=True,verify_existing=False):
    root=Path(root).resolve()
    if not (root/RECIPE).exists():return root
    root=safe_root(root)
    if store_root is None:store_root=root.parent/'.snapshot-block-store'
    with snapshot_lock(root):
        recipe=load_recipe(root);store=BlockStore(store_root)
        for row in recipe['files']:
            target=relative_file(root,row['path'])
            if target.exists():
                if target.stat().st_size!=row['bytes'] or (verify_existing and sha(target)!=row['sha256']):
                    raise StorageError('Existing materialized bytes differ; retained without overwrite')
                continue
            target.parent.mkdir(parents=True,exist_ok=True)
            temporary=target.with_name('.'+target.name+'.restore-'+uuid4().hex)
            digest=hashlib.sha256();size=0
            with temporary.open('xb') as output:
                for key in row['chunks']:
                    raw,_=store.read(key);output.write(raw);digest.update(raw);size+=len(raw)
                output.flush();os.fsync(output.fileno())
            if size!=row['bytes'] or digest.hexdigest()!=row['sha256']:
                raise StorageError('Restoration failed; temporary evidence retained')
            # Windows rename is atomic and refuses an existing destination.
            if os.name!='nt':raise StorageError('This cache publisher currently requires Windows')
            try:temporary.rename(target)
            except FileExistsError:
                if sha(target)!=row['sha256']:raise StorageError('Concurrent restored file differs')
                temporary.unlink()
        if lease:(root/'.snapshot-read-lease').touch()
    return root


def storage_policy(path):
    path=Path(path)
    if not path.exists():return {'enabled':False}
    policy=json.loads(path.read_text(encoding='utf-8'))
    if (policy.get('schema')!=1 or type(policy.get('enabled')) is not bool
            or policy.get('keep_recent')!=2
            or not isinstance(policy.get('legacy_full_snapshots'),list)
            or any(not isinstance(n,str) or not re.fullmatch(r'wechat-[A-Za-z0-9+_-]{1,100}',n)
                   for n in policy['legacy_full_snapshots'])):
        raise StorageError('Invalid snapshot storage policy')
    return policy


def share_asset(source,target,expected_sha,store_root=DEFAULT_STORE):
    """Share only immutable ordinary media/article bytes; SQLite is never linked."""
    source=safe_root(source);target=safe_root(target);store=safe_root(store_root)
    if target.parent.name not in {'media','article_files'} or not HEX.fullmatch(expected_sha):
        raise StorageError('Only verified ordinary asset paths can be shared')
    forbidden=('.sqlite','.db','-wal','-shm','-journal')
    if source.name.lower().endswith(forbidden) or target.name.lower().endswith(forbidden):
        raise StorageError('Database and sidecar files cannot be shared')
    with source.open('rb') as check:
        if check.read(16)==b'SQLite format 3\x00':raise StorageError('SQLite bytes cannot be shared')
    if target.exists():
        if sha(target)!=expected_sha:raise StorageError('Existing asset differs; retained')
        return target
    assets=store/'assets'/expected_sha[:2];assets.mkdir(parents=True,exist_ok=True)
    with snapshot_lock(store):
        part=0
        while True:
            canonical=assets/(expected_sha+f'.{part}.asset')
            if not canonical.exists():
                temporary=canonical.with_name('.'+canonical.name+'.new-'+uuid4().hex)
                with source.open('rb') as src,temporary.open('xb') as dst:
                    shutil.copyfileobj(src,dst,4*1024*1024);dst.flush();os.fsync(dst.fileno())
                if sha(temporary)!=expected_sha:
                    raise StorageError('Asset copy differs; temporary evidence retained')
                temporary.rename(canonical)
            if sha(canonical)!=expected_sha:raise StorageError('Immutable asset pool differs')
            if canonical.stat().st_nlink<ASSET_LINK_LIMIT:break
            part+=1
        canonical.chmod(stat.S_IREAD)
        target.parent.mkdir(parents=True,exist_ok=True)
        os.link(canonical,target)
        if sha(target)!=expected_sha:raise StorageError('Linked asset readback differs')
    return target


@contextmanager
def cold_file(path):
    """Deny every data reader/writer while checking and removing this cold cache name."""
    from ctypes import wintypes
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateFileW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,
                                ctypes.c_void_p,wintypes.DWORD,wintypes.DWORD,wintypes.HANDLE]
    kernel.CreateFileW.restype=wintypes.HANDLE
    kernel.CloseHandle.argtypes=[wintypes.HANDLE]
    handle=kernel.CreateFileW('\\\\?\\'+str(path.resolve()),0x80000000,4,None,3,0,None)
    if handle==ctypes.c_void_p(-1).value:raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except Exception:
        kernel.CloseHandle(handle);raise
    with os.fdopen(descriptor,'rb') as source:yield source


def has_materialized_cache(root):
    jsonl = root/'jsonl'
    return (root/'messages.sqlite').is_file() or (
        jsonl.is_dir() and any(path.is_file() for path in jsonl.rglob('*'))
    )


def evict_snapshot(root,store_root=DEFAULT_STORE,protected=(),ignore_lease=False,deadline=None,
                   recent_witnesses=()):
    root=safe_root(root)
    pointer=root.parent/'current.json'
    if pointer.exists():
        selected=json.loads(pointer.read_text(encoding='utf-8'))['snapshot']
        if root.name==selected:
            return {'evicted_files':0,'reason':'CURRENT_OR_RECENT_SNAPSHOT'}
        newer={p.name for p in recent_witnesses
               if p.parent==root.parent and p.name.startswith('wechat-') and p.name>root.name and p.is_dir()}
        if len(newer)<2:
            latest=sorted((p.name for p in root.parent.glob('wechat-*') if p.is_dir()),reverse=True)[:2]
            if root.name in latest:
                return {'evicted_files':0,'reason':'CURRENT_OR_RECENT_SNAPSHOT'}
    if root.name in set(protected):return {'evicted_files':0,'reason':'PROTECTED_SNAPSHOT'}
    if (root/'messages.sqlite-wal').exists() or (root/'messages.sqlite-shm').exists():
        return {'evicted_files':0,'reason':'SQLITE_SIDECAR_PRESENT'}
    marker=root/'.snapshot-read-lease'
    if not ignore_lease and marker.exists() and time.time()-marker.stat().st_mtime<LEASE_SECONDS:
        return {'evicted_files':0,'reason':'RECENT_READER'}
    with snapshot_lock(root):
        # Recheck after the same lock used by materialization/lease renewal.
        if not ignore_lease and marker.exists() and time.time()-marker.stat().st_mtime<LEASE_SECONDS:
            return {'evicted_files':0,'reason':'RECENT_READER'}
        # Only the database and JSONL files are evictable; media and article
        # paths are permanent. Avoid parsing hundreds of already-cold recipes.
        if not has_materialized_cache(root):
            return {'evicted_files':0,'reason':'NO_EVICTABLE_CACHE'}
        recipe=load_recipe(root);removed=[];retained=[]
        # A previously evicted snapshot needs no reconstruction to do nothing.
        candidates=[]
        for row in recipe['files']:
            path=relative_file(root,row['path'])
            if (path.exists() and PurePosixPath(row['path']).parts[0] not in {'media','article_files'}
                    and not path.stat().st_file_attributes & 1):
                candidates.append(row)
        if not candidates:
            return {'evicted_files':0,'reason':'NO_EVICTABLE_CACHE'}
        try:
            verified=verify_recipe(root,store_root,deadline=deadline)
        except MaintenanceBudgetExceeded:
            return {'evicted_files':0,'reason':'MAINTENANCE_BUDGET_EXCEEDED'}
        for row in recipe['files']:
            path=relative_file(root,row['path'])
            if not path.exists():continue
            if PurePosixPath(row['path']).parts[0] in {'media','article_files'}:
                retained.append({'path':row['path'],'reason':'PERMANENT_ASSET_PATH'});continue
            # Immutable shared ordinary files are already physically deduplicated.
            if path.stat().st_file_attributes & 1:
                retained.append({'path':row['path'],'reason':'READONLY_SHARED_FILE'});continue
            # No SQLite connection is ever linked. Cold cache eviction is separate.
            try:
                with cold_file(path) as source:
                    digest=hashlib.sha256()
                    for block in iter(lambda:source.read(4*1024*1024),b''):
                        if deadline is not None and time.monotonic() >= deadline:
                            raise MaintenanceBudgetExceeded('Snapshot maintenance time budget expired')
                        digest.update(block)
                    if deadline is not None and time.monotonic() >= deadline:
                        raise MaintenanceBudgetExceeded('Snapshot maintenance time budget expired')
                    if path.stat().st_size!=row['bytes'] or digest.hexdigest()!=row['sha256']:
                        raise StorageError('Cold cache changed; original error bytes retained')
                    path.unlink()
                removed.append(row['path'])
            except MaintenanceBudgetExceeded:
                return {**verified,'evicted_files':len(removed),'removed_paths':removed,
                        'retained':retained,'reason':'MAINTENANCE_BUDGET_EXCEEDED',
                        'metadata_and_original_manifest_kept':True}
            except OSError as error:
                retained.append({'path':row['path'],'reason':type(error).__name__})
        return {**verified,'evicted_files':len(removed),'removed_paths':removed,'retained':retained,
                'metadata_and_original_manifest_kept':True}


def maintain_snapshots(feed,policy,store_root=DEFAULT_STORE,max_snapshots=None,deadline=None):
    """Only post-cutover derived caches; legacy snapshots remain complete."""
    if not policy.get('enabled'):return {'enabled':False,'status':'NOT_REQUIRED'}
    feed=safe_root(feed);legacy=set(policy['legacy_full_snapshots']);results=[]
    inventory=sorted(feed.glob('wechat-*'))
    latest=[]
    for root in reversed(inventory):
        if root.is_dir():latest.append(root)
        if len(latest)==2:break
    roots=[root for root in inventory
           if root.name not in legacy and has_materialized_cache(root) and (root/RECIPE).is_file()]
    attempted=0;status='COMPLETED';remaining=0
    for index,root in enumerate(roots):
        if (max_snapshots is not None and attempted>=max_snapshots) or (deadline is not None and time.monotonic()>=deadline):
            status='INCOMPLETE_BOUNDED';remaining=len(roots)-index;break
        item={'snapshot':root.name,**evict_snapshot(
            root,store_root,protected=legacy,deadline=deadline,recent_witnesses=latest)}
        results.append(item)
        if 'files_verified' in item:attempted+=1
        if item.get('reason')=='MAINTENANCE_BUDGET_EXCEEDED':
            status='INCOMPLETE_BOUNDED';remaining=len(roots)-index;break
    return {'enabled':True,'status':status,'snapshots':results,'snapshots_not_examined':remaining,
            'legacy_full_snapshot_count':len(legacy)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['seal','restore','verify'])
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--store',type=Path,default=DEFAULT_STORE)
    args=parser.parse_args()
    if args.action=='seal':result=seal_snapshot(args.root,args.store)
    elif args.action=='verify':result=verify_recipe(args.root,args.store)
    else:ensure_materialized(args.root,args.store,verify_existing=True);result={'restored':True}
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
