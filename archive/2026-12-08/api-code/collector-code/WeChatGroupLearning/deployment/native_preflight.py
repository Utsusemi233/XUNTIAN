"""DB-only saved-key checks. This module never calls backend.connect()."""
from pathlib import Path
from datetime import datetime, timezone
import argparse
import hashlib
import importlib
import importlib.metadata
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
STAGED_VAULT = Path(r'E:\XUNTIAN\private_runtime\wechat-vault-staging-20261022T1217\recipient-currentuser\replica_keys.dpapi')
EXPECTED_READER_SHA = '9d4eba69e868dea8000d8acdbaed723149cf8732c52e097f23fb3b07fa5ddc55'


def probe(db_storage, vault):
    started = datetime.now(timezone.utc).isoformat()
    path = Path(db_storage).resolve()
    vault = Path(vault).resolve()
    result = {'started_utc': started, 'runtime': str(ROOT), 'candidate_db_storage': str(path),
              'saved_vault': str(vault), 'backend_connect_called': False,
              'process_key_extraction_called': False, 'live_vault_changed': False,
              'plaintext_key_files_written': False, 'key_values_or_fingerprints_emitted': False,
              'native_collector_started': False, 'candidate_only': vault == STAGED_VAULT.resolve(),
              'python': sys.version, 'prefix': sys.prefix, 'base_prefix': sys.base_prefix}
    modules = {'cryptography': 'cryptography', 'pywin32': 'win32crypt', 'pycryptodome': 'Crypto',
               'zstandard': 'zstandard', 'beautifulsoup4': 'bs4', 'httpx': 'httpx',
               'mcp': 'mcp', 'pillow': 'PIL'}
    imported = {}
    for distribution, module in modules.items():
        importlib.import_module(module)
        imported[distribution] = importlib.metadata.version(distribution)
    result['actual_dependency_imports'] = imported
    reader_path = ROOT / 'vendor/wechatauto-replica/wechatauto/db.py'
    assert hashlib.sha256(reader_path.read_bytes()).hexdigest() == EXPECTED_READER_SHA
    assert path.name == 'db_storage' and path.is_dir(), 'Expected an existing account db_storage'
    assert vault.is_file(), 'Saved protected vault is missing'
    sys.path.insert(0, str(ROOT))
    backend = importlib.import_module('replica_backend')
    db_module = backend.module()
    # Defense against accidental future calls: this check has no process-scanning path.
    def prohibited(*args, **kwargs):
        raise RuntimeError('Native process key extraction is disabled in saved-key preflight')
    for name in ('extract_keys', 'extract_master_key', '_find_weixin_pids'):
        setattr(db_module.WeChatDB, name, prohibited)
    loaded = sorted(n for n in sys.modules if n.startswith('wechatauto.'))
    assert loaded == ['wechatauto.db', 'wechatauto.logger'], 'Unexpected upstream modules loaded'
    result['upstream_modules_loaded'] = loaded
    result['db_reader_sha256'] = EXPECTED_READER_SHA
    win32crypt = importlib.import_module('win32crypt')
    plain = bytearray(win32crypt.CryptUnprotectData(vault.read_bytes(), None, None, None, 0)[1])
    try:
        payload = json.loads(plain)
        assert isinstance(payload, dict) and payload, 'Saved vault is empty or malformed'
        if vault == STAGED_VAULT.resolve():
            assert len(payload) == 21, 'Original staged vault key count differs'
        keys = {rel.replace('/', '\\'): bytes.fromhex(value) for rel, value in payload.items()}
        assert all(len(v) in (32, 48) for v in keys.values()), 'Unexpected saved key representation'
        if vault == STAGED_VAULT.resolve():
            assert all(len(v) == 32 for v in keys.values()), 'Original staged key representation differs'
        result['saved_key_entries'] = len(keys)
        result['normal_currentuser_dpapi_unprotect'] = 'passed'
        checks = []
        found = {}
        for p in sorted(path.rglob('*.db')):
            rel = str(p.relative_to(path)).replace('/', '\\')
            if rel.lower().startswith('migrate\\'):
                continue
            found[rel] = p
            key = keys.get(rel)
            valid = False
            read_status = 'not_checked_no_saved_key'
            if key:
                with p.open('rb') as f:
                    page = f.read(db_module.PAGE_SZ)
                valid = bool(db_module._verify_enc_key(key, page))
                read_status = 'page1_authenticated' if valid else 'saved_key_does_not_authenticate_page1'
            checks.append({'relative_db': rel, 'bytes': p.stat().st_size,
                           'saved_key_present': key is not None, 'page1_authenticated': valid,
                           'status': read_status})
        required = {'contact\\contact.db', 'session\\session.db'}
        import re
        required.update(rel for rel in found if re.fullmatch(r'message\\message_\d+\.db', rel))
        valid_names = {r['relative_db'] for r in checks if r['page1_authenticated']}
        result['database_checks'] = checks
        result['database_count'] = len(checks)
        result['authenticated_saved_keys'] = len(valid_names)
        result['saved_keys_without_matching_db'] = sorted(set(keys) - set(found))
        result['required_collector_databases'] = sorted(required)
        result['required_databases_not_authenticated'] = sorted(required - valid_names)
        result['all_required_saved_keys_valid'] = bool(required) and required <= valid_names
        result['status'] = 'SAVED_KEY_DB_ONLY_CHECK_PASSED' if result['all_required_saved_keys_valid'] else 'SAVED_KEYS_NOT_APPLICABLE_TO_REQUIRED_TARGET_DATABASES'
        del keys, payload
    finally:
        plain[:] = b'\0' * len(plain)
    result['ended_utc'] = datetime.now(timezone.utc).isoformat()
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--db-storage', required=True)
    p.add_argument('--vault', default=str(STAGED_VAULT))
    p.add_argument('--receipt', required=True)
    args = p.parse_args()
    receipt_path = Path(args.receipt).resolve()
    assert receipt_path.is_relative_to(Path(r'E:\XUNTIAN').resolve())
    try:
        result = probe(args.db_storage, args.vault)
    except Exception as exc:
        result = {'status': 'PRECHECK_FAILED_WITHOUT_NATIVE_INITIALIZATION',
                  'error_type': type(exc).__name__, 'native_collector_started': False,
                  'backend_connect_called': False, 'process_key_extraction_called': False,
                  'plaintext_key_files_written': False}
    with receipt_path.open('x', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'database_checks'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
