"""Explicit Owner-authorized initialization for one logged-in native account.

Only the pinned db.py is loaded. Keys remain in memory until verified and are
saved with CurrentUser DPAPI. Existing live vaults are never overwritten.
"""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import contextlib
import hashlib
import importlib
import io
import json
import logging
import os
import sys
import ctypes

ROOT = Path(__file__).resolve().parents[1]
BASE = Path(r'E:\XUNTIAN\workspace\private\wechat_native').resolve()
READER_SHA = '9d4eba69e868dea8000d8acdbaed723149cf8732c52e097f23fb3b07fa5ddc55'


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db-storage', required=True)
    p.add_argument('--pid', required=True, type=int)
    args = p.parse_args()
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    run = ROOT / 'deployment' / ('native-key-init-' + stamp)
    run.mkdir(exist_ok=False)
    result = {'started_utc': datetime.now(timezone.utc).isoformat(),
              'owner_authorization': 'Owner confirmed native login and requested E-drive storage plus actual five-group collection',
              'pid': args.pid, 'backend_connect_called': False,
              'explicit_read_only_key_initialization': True, 'plaintext_key_files_written': False,
              'key_values_or_fingerprints_emitted': False, 'live_vault_overwritten': False,
              'native_collection_started': False}
    plain = None
    try:
        storage = Path(args.db_storage).resolve()
        assert storage.is_relative_to(BASE) and storage.name == 'db_storage' and storage.is_dir()
        assert storage.parent.name == 'wxid_3kpdytcw2tjq11_434f', 'Unexpected account'
        login = json.loads((ROOT / 'deployment/native-login-confirmation.json').read_text(encoding='utf-8'))
        assert login['owner_confirmed_login'] is True and login['observed_window_class'] == 'mmui::MainWindow'
        assert login['pid'] == args.pid and Path(login['db_storage']).resolve() == storage
        live_vault = ROOT / 'data/private/replica_keys.dpapi'
        config = ROOT / 'data/private/replica_config.json'
        assert not live_vault.exists(), 'Live vault exists; use saved-key validation instead of overwriting'
        assert not config.exists(), 'Existing explicit account config requires review'
        assert hashlib.sha256((ROOT / 'vendor/wechatauto-replica/wechatauto/db.py').read_bytes()).hexdigest() == READER_SHA
        sys.path.insert(0, str(ROOT))
        logging.disable(logging.CRITICAL)
        backend = importlib.import_module('replica_backend')
        mod = backend.module()
        assert sorted(n for n in sys.modules if n.startswith('wechatauto.')) == ['wechatauto.db', 'wechatauto.logger']
        # Query/read only. No debug privilege, injection, ACL change or fallback.
        handle = mod._k32.OpenProcess(0x0010 | 0x0400, False, args.pid)
        if not handle:
            result['status'] = 'NORMAL_PROCESS_READ_ACCESS_DENIED_NO_BYPASS'
            result['win32_error'] = ctypes.get_last_error()
            return 2
        mod._k32.CloseHandle(handle)
        reader = mod.WeChatDB.__new__(mod.WeChatDB)
        reader.db_dir = str(storage.parent.parent)
        reader.account = storage.parent.name
        reader.account_dir = str(storage.parent)
        reader.workdir = str(ROOT / 'data/replica_cache')
        reader.keys_file = str(run / 'replica_keys.dpapi')
        reader.master_key = None
        reader.cfg_dword = None
        reader._keys = {}
        reader._db_files = reader._collect_db_files()
        reader._save_keys = lambda: None
        reader._try_other_accounts = lambda: False
        reader._select_account_by_keys = lambda candidates: False
        result['db_storage'] = str(storage)
        result['candidate_database_count'] = len(reader._db_files)
        # Restrict the existing extractor to the verified current client PID.
        # Suppress upstream output in memory rather than saving possible secrets.
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            reader._keys = reader._extract_keys_pid(args.pid, set())
        valid = {rel: key for rel, key in reader._keys.items() if reader._key_works(rel)}
        required = {'contact\\contact.db', 'session\\session.db'}
        import re
        required.update(rel for rel, _, _ in reader._db_files if re.fullmatch(r'message\\message_\d+\.db', rel))
        result['verified_key_entries'] = len(valid)
        result['required_databases_not_authenticated'] = sorted(required - set(valid))
        result['unkeyed_databases'] = [rel for rel, _, _ in reader._db_files if rel not in valid]
        if not required <= set(valid):
            result['status'] = 'KEY_INITIALIZATION_INCOMPLETE_NO_LIVE_VAULT_PUBLISHED'
            return 2
        import win32crypt
        plain = bytearray(json.dumps({rel: key.hex() for rel, key in valid.items()}).encode('utf-8'))
        protected = win32crypt.CryptProtectData(bytes(plain), 'WeChat research local keys', None, None, None, 0)
        candidate = run / 'replica_keys.dpapi'
        with candidate.open('xb') as f:
            f.write(protected)
            f.flush()
            os.fsync(f.fileno())
        assert win32crypt.CryptUnprotectData(candidate.read_bytes(), None, None, None, 0)[1] == bytes(plain)
        temporary = live_vault.with_name('.replica_keys.dpapi.' + stamp + '.tmp')
        with temporary.open('xb') as f:
            f.write(protected)
            f.flush()
            os.fsync(f.fileno())
        # On Windows rename fails if the destination already exists.
        os.rename(temporary, live_vault)
        assert win32crypt.CryptUnprotectData(live_vault.read_bytes(), None, None, None, 0)[1] == bytes(plain)
        with config.open('x', encoding='utf-8') as f:
            json.dump({'db_storage': str(storage)}, f, ensure_ascii=False, indent=2)
            f.write('\n')
        result['status'] = 'TARGET_KEYS_VERIFIED_DPAPI_SAVED_NORMAL_READBACK_PASSED'
        result['live_vault'] = str(live_vault)
        result['protected_candidate'] = str(candidate)
        result['config'] = str(config)
        result['upstream_modules_loaded'] = ['wechatauto.db', 'wechatauto.logger']
        return 0
    except Exception as exc:
        result['status'] = 'INITIALIZATION_FAILED_WITHOUT_PERMISSION_BYPASS'
        result['error_type'] = type(exc).__name__
        return 1
    finally:
        if plain is not None:
            plain[:] = b'\0' * len(plain)
        result['ended_utc'] = datetime.now(timezone.utc).isoformat()
        (run / 'receipt.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    raise SystemExit(main())
