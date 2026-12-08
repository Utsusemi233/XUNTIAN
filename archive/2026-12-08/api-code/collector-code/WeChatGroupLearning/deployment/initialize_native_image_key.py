"""Explicit one-time image-key initialization for one already authorized PID."""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import importlib
import io
import json
import msvcrt
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pid',required=True,type=int)
    args=parser.parse_args()
    job=ROOT/'deployment'/('native-image-key-init-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'))
    job.mkdir(exist_ok=False)
    result={'started_utc':datetime.now(timezone.utc).isoformat(),'explicit_pid':args.pid,
            'only_current_authorized_account':True,'other_processes_scanned':False,
            'read_only_process_query_and_memory':True,'ui_actions':False,'image_vault_created':False,
            'database_vault_changed':False,'plaintext_key_files_written':False,
            'key_values_or_fingerprints_emitted':False}
    lock=(ROOT/'deployment/native_cycle.lock').open('a+b');lock.seek(0);acquired=False
    try:
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1);acquired=True
        except OSError:
            result['status']='SKIPPED_EXISTING_NATIVE_CYCLE'
            return 2
        from media_capture import saved_reader
        from replica_backend import module,PRIVATE
        import win32crypt
        from PIL import Image
        vault=PRIVATE/'image_key.dpapi'
        if vault.exists():raise RuntimeError('Existing image vault must not be overwritten')
        k32=ctypes.WinDLL('kernel32',use_last_error=True)
        k32.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD]
        k32.OpenProcess.restype=wintypes.HANDLE
        k32.QueryFullProcessImageNameW.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPWSTR,ctypes.POINTER(wintypes.DWORD)]
        k32.CloseHandle.argtypes=[wintypes.HANDLE]
        handle=k32.OpenProcess(0x1000,False,args.pid)
        if not handle:raise PermissionError('Normal process query failed')
        try:
            buffer=ctypes.create_unicode_buffer(32768);size=wintypes.DWORD(len(buffer))
            if not k32.QueryFullProcessImageNameW(handle,0,buffer,ctypes.byref(size)):raise OSError('Process path query failed')
            if Path(buffer.value).resolve()!=Path(r'D:\Program Files\Weixin\Weixin.exe').resolve():raise RuntimeError('Unexpected process executable')
        finally:k32.CloseHandle(handle)
        db=saved_reader()
        got=module().extract_master_key_from_cfg(args.pid)
        if not got:raise RuntimeError('Fixed source reader returned no current-version material')
        master,cfg,wxid=got;del master,got
        if not wxid.startswith('wxid_') or not db.account.startswith(wxid+'_'):raise RuntimeError('Account identity differs')
        aes=hashlib.md5((str(cfg)+wxid).encode()).hexdigest()[:16];xor=cfg&255
        media=importlib.import_module('wechatauto.media').MediaDownloader(db,save_dir=str(job))
        media._scan_aes_key=lambda *a,**k:None
        entries=json.loads((ROOT/'exports/media/manifest.json').read_text(encoding='utf-8'))
        allowed={g['key'] for g in json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))['groups']}
        candidates=[c for e in entries if e['group_key'] in allowed for c in e['local_candidates'] if c['container']=='V2']
        valid=[]
        for entry in candidates[:3]:
            path=(Path(db.account_dir)/entry['account_relative_path']).resolve()
            if not path.is_relative_to(Path(db.account_dir).resolve()):raise RuntimeError('Candidate escapes confirmed account')
            if hashlib.sha256(path.read_bytes()).hexdigest()!=entry['sha256']:raise RuntimeError('Candidate changed after inventory')
            plain=media.decrypt_image(str(path),aes,xor)
            with Image.open(io.BytesIO(plain)) as image:image.verify()
            valid.append({'account_relative_path':entry['account_relative_path'],'decoded_file_verified':True,'actual_visual_read':False})
        if len(valid)<3:raise RuntimeError('Three actual local images must validate before persistence')
        payload=bytearray(json.dumps({'account':db.account,'image_aes':aes,'image_xor':xor,
                    'createdUTC':datetime.now(timezone.utc).isoformat()},separators=(',',':')).encode())
        try:
            protected=win32crypt.CryptProtectData(bytes(payload),'WeChat current-account local image key',None,None,None,0)
            if not hmac.compare_digest(bytes(payload),win32crypt.CryptUnprotectData(protected,None,None,None,0)[1]):raise RuntimeError('Protected vault readback differs')
            with vault.open('xb') as out:out.write(protected)
        finally:payload[:]=b'\0'*len(payload)
        result.update(status='CURRENT_ACCOUNT_IMAGE_KEY_VALIDATED_AND_CURRENTUSER_DPAPI_PROTECTED',
                      image_vault_created=True,image_vault=str(vault),local_validation=valid,
                      normal_currentuser_dpapi_readback='passed',actual_visual_read=False)
        return 0
    except Exception as exc:
        result.update(status='IMAGE_KEY_INITIALIZATION_FAILED_WITHOUT_BYPASS',error_type=type(exc).__name__)
        return 1
    finally:
        result['ended_utc']=datetime.now(timezone.utc).isoformat()
        (job/'receipt.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        if acquired:
            lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
        lock.close()
        print(json.dumps({'status':result['status'],'image_vault_created':result['image_vault_created'],
                          'receipt':str(job/'receipt.json')},ensure_ascii=False))


if __name__=='__main__':raise SystemExit(main())
