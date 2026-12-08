"""只加载已审阅组件的 db.py；不加载发送、注入或桌面驱动模块。"""
from __future__ import annotations
import importlib
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import types
import sqlite3
import win32crypt

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / 'data' / 'private'
CACHE = ROOT / 'data' / 'replica_cache'
KEY_FILE = PRIVATE / 'replica_keys.dpapi'
CONFIG = PRIVATE / 'replica_config.json'
for folder in (PRIVATE, CACHE, ROOT / '.cache' / 'temp'):
    folder.mkdir(parents=True, exist_ok=True)
os.environ['TEMP'] = os.environ['TMP'] = str(ROOT / '.cache' / 'temp')
os.environ['WECHATAUTO_KEYS_DIR'] = str(PRIVATE / 'unused_stable')
tempfile.tempdir = os.environ['TEMP']


def module():
    if 'wechatauto.db' not in sys.modules:
        package = types.ModuleType('wechatauto')
        package.__path__ = [str(ROOT / 'vendor' / 'wechatauto-replica' / 'wechatauto')]
        sys.modules['wechatauto'] = package
        logger = types.ModuleType('wechatauto.logger')
        logger.wxlog = logging.getLogger('wechatauto.db')
        sys.modules['wechatauto.logger'] = logger
    return importlib.import_module('wechatauto.db')


def store_keys(reader):
    if not reader._keys:
        return
    payload = json.dumps({rel: value.hex() for rel, value in reader._keys.items()}).encode()
    protected = win32crypt.CryptProtectData(payload, 'WeChat research local keys', None, None, None, 0)
    temporary = KEY_FILE.with_suffix('.tmp')
    temporary.write_bytes(protected)
    temporary.replace(KEY_FILE)


def connect(db_storage: str | None = None, initialize: bool = False):
    if db_storage is None:
        db_storage = json.loads(CONFIG.read_text(encoding='utf-8'))['db_storage']
    source = Path(db_storage).resolve()
    if source.name != 'db_storage' or not source.is_dir():
        raise ValueError('需要现有账号的 db_storage 目录')
    mod = module()
    # 保留上游读取器，显式设置账号和 E 盘工作目录；不执行跨账号自动选择。
    reader = mod.WeChatDB.__new__(mod.WeChatDB)
    reader.db_dir = str(source.parent.parent)
    reader.account = source.parent.name
    reader.account_dir = str(source.parent)
    reader.workdir = str(CACHE)
    reader.keys_file = str(KEY_FILE)
    reader.master_key = None
    reader.cfg_dword = None
    reader._keys = {}
    reader._db_files = reader._collect_db_files()
    reader._save_keys = lambda: store_keys(reader)
    reader._try_other_accounts = lambda: False
    reader._select_account_by_keys = lambda candidates: False
    if KEY_FILE.exists():
        plain = win32crypt.CryptUnprotectData(KEY_FILE.read_bytes(), None, None, None, 0)[1]
        reader._keys = {rel: bytes.fromhex(value) for rel, value in json.loads(plain).items()}
        reader._keys = {rel: key for rel, key in reader._keys.items() if reader._key_works(rel)}
    if initialize or not reader._keys:
        print('Scanning current logged-in Weixin process; key bytes are not logged.', flush=True)
        reader._keys.update(reader.extract_keys())
        store_keys(reader)
    reader.unkeyed = [rel for rel, _, _ in reader._db_files if not reader._key_works(rel)]
    if not reader._keys:
        raise RuntimeError('新版读取组件未取得有效数据库密钥')
    CONFIG.write_text(json.dumps({'db_storage': str(source)}, ensure_ascii=False, indent=2), encoding='utf-8')
    return reader


def verify_groups(reader):
    requested = json.loads((ROOT / 'groups.json').read_text(encoding='utf-8'))['groups']
    contacts = reader.get_groups()
    result = []
    for group in requested:
        want = group['name'].replace(' ', '')
        matches = [{k: item.get(k) for k in ('username', 'name', 'owner', 'member_count')}
                   for item in contacts
                   if (item.get('remark') or item.get('nick_name') or item.get('name') or '').replace(' ', '') == want]
        result.append(dict(key=group['key'], requested=group['name'], matches=matches))
    (ROOT / 'data' / 'verified_groups.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def pin_existing_snapshots(reader):
    """对已生成的快照做有限批次读取；缺失库首次生成后也固定到同一路径。"""
    original = reader._open
    opened = {}
    def read_snapshot(rel):
        if rel not in opened:
            path = CACHE / rel.replace('\\','__').replace('/','__')
            if not path.exists():
                c = original(rel)
                c.close()
            opened[rel] = path
        c = sqlite3.connect(opened[rel].resolve().as_uri()+'?mode=ro',uri=True)
        c.row_factory = sqlite3.Row
        c.text_factory = module()._sqlite_text_factory
        c.execute('PRAGMA query_only=ON')
        return c
    reader._open = read_snapshot
    return reader


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--db-dir')
    p.add_argument('--init', action='store_true')
    args = p.parse_args()
    db = connect(args.db_dir, args.init)
    print(json.dumps({'keys_verified': len(db._keys), 'missing_databases': db.unkeyed}, ensure_ascii=False))
    print(json.dumps(verify_groups(db), ensure_ascii=False, indent=2))
