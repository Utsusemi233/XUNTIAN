"""Local, read-only integration of the reviewed upstream WeChat data reader.

Original WeChat files are opened for reading only. Runtime paths stay under this
project. This module never prints database keys and does not invoke LLM APIs.
"""
from __future__ import annotations
import ctypes
import ctypes.wintypes as wt
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'data' / 'private'
CACHE = ROOT / 'data' / 'decrypted_cache'
for folder in (STATE, CACHE, ROOT / '.cache' / 'temp'):
    folder.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = os.environ['TMP'] = str(ROOT / '.cache' / 'temp')
tempfile.tempdir = os.environ['TEMP']
sys.path.insert(0, str(ROOT / 'vendor' / 'wechat-mcp-server'))


def configure():
    from wechat_cli_mcp.core import config
    config.STATE_DIR = str(STATE)
    config.CONFIG_FILE = str(STATE / 'config.json')
    config.KEYS_FILE = str(STATE / 'all_keys.json')
    from wechat_cli_mcp.core.db_cache import DBCache
    DBCache.CACHE_DIR = str(CACHE)
    DBCache.MTIME_FILE = str(CACHE / '_mtimes.json')
    return config


def connect():
    configure()
    from wechat_cli_mcp.context import get_context
    return get_context(str(STATE / 'config.json'))


def initialize(db_dir: str):
    config = configure()
    from wechat_cli_mcp.keys import scanner_windows as scanner
    # Explicit pointer-sized WinAPI signatures; never request write access.
    k = scanner.kernel32
    k.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k.OpenProcess.restype = wt.HANDLE
    k.ReadProcessMemory.argtypes = [wt.HANDLE, ctypes.c_uint64, ctypes.c_void_p,
                                   ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
    k.ReadProcessMemory.restype = wt.BOOL
    k.VirtualQueryEx.argtypes = [wt.HANDLE, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_size_t]
    k.VirtualQueryEx.restype = ctypes.c_size_t
    k.CloseHandle.argtypes = [wt.HANDLE]
    k.CloseHandle.restype = wt.BOOL

    def safe_log(*parts, **kwargs):
        text = ' '.join(str(x) for x in parts)
        if 'enc_key=' in text:
            return
        print(text, flush=True)

    scanner.print = safe_log
    keys = scanner.extract_keys(db_dir, config.KEYS_FILE)
    (STATE / 'config.json').write_text(json.dumps({
        'db_dir': str(Path(db_dir).resolve()),
        'keys_file': config.KEYS_FILE,
        'decrypted_dir': str(CACHE),
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'initialized': True, 'matched_salts': len(keys)}, ensure_ascii=False))


def read_only_db(path):
    conn = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
    conn.execute('PRAGMA query_only=ON')
    return conn


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('command', choices=['init', 'verify-groups'])
    p.add_argument('--db-dir')
    args = p.parse_args()
    if args.command == 'init':
        if not args.db_dir:
            p.error('--db-dir is required')
        initialize(args.db_dir)
    else:
        ctx = connect()
        names = ctx.get_contact_names()
        groups = json.loads((ROOT / 'groups.json').read_text(encoding='utf-8'))['groups']
        output = []
        for group in groups:
            target = group['name'].replace(' ', '')
            matches = [{'username': uid, 'name': name} for uid, name in names.items()
                       if '@chatroom' in uid and name.replace(' ', '') == target]
            output.append({'key': group['key'], 'requested': group['name'], 'matches': matches})
        dest = ROOT / 'data' / 'verified_groups.json'
        dest.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(output, ensure_ascii=False, indent=2))
