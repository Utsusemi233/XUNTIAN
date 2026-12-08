"""指定五群的有限只读采集；原始版本、可读导出和学习状态分别保存。"""
from __future__ import annotations
import argparse
import base64
from collections import Counter
from datetime import datetime, timezone, timedelta
import hashlib
import json
import logging
import msvcrt
from pathlib import Path
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from replica_backend import ROOT, CACHE, connect, verify_groups
from migration_identity import ensure_identity_schema, load_heads, store_source_message

TZ = timezone(timedelta(hours=8))
ARCHIVE = ROOT / 'data' / 'messages.sqlite'


def now():
    return datetime.now(TZ).isoformat()


def jsonable(obj):
    if isinstance(obj, bytes):
        return {'base64': base64.b64encode(obj).decode('ascii')}
    raise TypeError(type(obj).__name__)


def readable(content):
    body = re.sub(r'^[^\n:]+:(?:\r?\n)', '', content or '', count=1)
    if '<' not in body:
        return body, []
    xml = body[body.find('<'):]
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return body, []
    links = [x.text for x in root.findall('.//url') if x.text and x.text.startswith(('http://', 'https://'))]
    app = root.find('.//appmsg')
    if app is not None:
        title = app.findtext('title') or ''
        desc = app.findtext('des') or ''
        refer = app.find('refermsg')
        suffix = ''
        if refer is not None:
            suffix = '\n[引用] ' + (refer.findtext('displayname') or '') + ': ' + (refer.findtext('content') or '')
        return '\n'.join(x for x in (title, desc) if x) + suffix, links
    if root.find('.//img') is not None:
        img = root.find('.//img')
        return '[图片，媒体取得与实读状态见 exports/media/manifest.json；md5=' + img.attrib.get('md5', '') + ']', links
    if root.find('.//voicemsg') is not None:
        return '[语音，原音待解码；未播放]', links
    if root.find('.//videomsg') is not None:
        return '[视频，原件待核验；未播放]', links
    if root.tag == 'sysmsg':
        return root.findtext('.//content') or '[系统消息]', links
    return '[结构化消息，见原始记录]', links


def schema(conn):
    conn.executescript('''
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS messages (
      group_key TEXT, group_id TEXT, shard TEXT, local_id INTEGER, server_id TEXT,
      version_hash TEXT, source_ts INTEGER, sort_seq INTEGER, sender_id TEXT,
      sender_username TEXT, sender_name TEXT, msg_type TEXT, content TEXT,
      raw_json TEXT, links_json TEXT, first_obtained_at TEXT, last_obtained_at TEXT,
      PRIMARY KEY(group_id,shard,local_id,version_hash));
    CREATE INDEX IF NOT EXISTS ix_messages_time ON messages(group_key,source_ts,local_id);
    CREATE TABLE IF NOT EXISTS current_messages (
      group_id TEXT, shard TEXT, local_id INTEGER, version_hash TEXT,
      PRIMARY KEY(group_id,shard,local_id));
    CREATE TABLE IF NOT EXISTS source_coverage (
      group_key TEXT PRIMARY KEY, name TEXT, group_id TEXT, count INTEGER,
      first_ts INTEGER, last_ts INTEGER, captured_at TEXT, snapshot_json TEXT);
    CREATE VIEW IF NOT EXISTS latest_messages AS
      SELECT m.* FROM messages m JOIN current_messages c
      ON m.group_id=c.group_id AND m.shard=c.shard AND m.local_id=c.local_id
      AND m.version_hash=c.version_hash;
    ''')


def verify_physical_coverage(archive, group_id, shard, source_rows):
    """Check preserved native identities, independently of logical deduplication.

    Old rows outside the overlap window may predate source_current_messages.
    Their presence in messages is sufficient for identity coverage, not proof
    that older in-place edits were rechecked in this cycle.
    """
    stored = {row[0] for row in archive.execute(
        'SELECT DISTINCT local_id FROM messages WHERE group_id=? AND shard=?',
        (group_id, shard))}
    checked = 0
    for row in source_rows:
        if row[0] not in stored:
            raise RuntimeError('原始物理消息身份未落盘: '+str(group_id)+'/'+str(shard)+'/'+str(row[0]))
        checked += 1
    return checked


def collect(use_existing=False, full_rescan=False):
    stamp = datetime.now(TZ).strftime('%Y%m%d_%H%M%S')
    run = ROOT / 'runs' / stamp
    run.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=run/'backend.log', level=logging.WARNING,
                        format='%(asctime)s %(levelname)s %(message)s', encoding='utf-8')
    acquired = now()
    monotonic_started = time.monotonic()

    def phase(label, subject):
        with (run/'phases.log').open('a', encoding='utf-8') as log:
            print(f'{now()} +{time.monotonic() - monotonic_started:.2f}s {label} {subject}', file=log)

    phase('start', 'saved-reader')
    reader = connect()
    # 一轮固定一份快照；避免每个群再次重建同一主库而把同轮时间混在一起。
    original_open = reader._open
    original_check = reader._check_merged
    snapshots = {}
    validated = set()
    checked = {}

    def file_identity(path):
        st = Path(path).stat()
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

    def remember_check(path):
        before = file_identity(path)
        ok = original_check(path)
        if ok and before[1] and before == file_identity(path):
            validated.add(before)
        return ok

    reader._check_merged = remember_check

    def frozen_open(rel):
        if rel not in snapshots:
            path = CACHE / rel.replace('\\', '__').replace('/', '__')
            if not use_existing or not path.exists():
                phase('refresh-start', rel)
                first = original_open(rel)
                first.close()
                phase('refresh-end', rel)
                # The reader has already run quick_check on this exact file
                # when a checked temporary DB was renamed into place.
                if file_identity(path) in validated:
                    checked[str(path.resolve())] = ['ok']
            source = Path(reader._db_path(rel))
            snapshots[rel] = {'path': str(path), 'observed_at': now(),
                              'source_db_mtime_ns': source.stat().st_mtime_ns,
                              'source_db_size': source.stat().st_size,
                              'cache_stamp': Path(str(path)+'.stamp').read_text() if Path(str(path)+'.stamp').exists() else '',
                              'used_existing_snapshot': use_existing}
        con = sqlite3.connect(Path(snapshots[rel]['path']).resolve().as_uri()+'?mode=ro', uri=True)
        con.row_factory = sqlite3.Row
        con.text_factory = __import__('wechatauto.db', fromlist=['_sqlite_text_factory'])._sqlite_text_factory
        con.execute('PRAGMA query_only=ON')
        return con

    reader._open = frozen_open
    verified = verify_groups(reader)
    session_conn = frozen_open('session\\session.db')
    session_tails = {r[0]:int(r[1] or 0) for r in session_conn.execute('SELECT username,last_timestamp FROM SessionTable')}
    session_conn.close()
    specs = {g['key']: g for g in json.loads((ROOT/'groups.json').read_text(encoding='utf-8'))['groups']}
    out = sqlite3.connect(ARCHIVE)
    schema(out)
    ensure_identity_schema(out)
    coverage = []
    source_handles = {}
    for group in verified:
        if len(group['matches']) != 1:
            raise RuntimeError('群身份未唯一匹配: '+group['key'])
        target = group['matches'][0]
        uid = target['username']
        phase('group-start', group['key'])
        tables = reader._msg_conns(uid)
        total = 0
        first_ts = last_ts = None
        added = 0
        observed = 0
        physical_rows_verified = 0
        identity_counts = Counter()
        logical_heads = load_heads(out, uid)
        previous_tail = out.execute('SELECT max(source_ts) FROM latest_messages WHERE group_id=?', (uid,)).fetchone()[0]
        types = Counter()
        for conn, table in tables:
            shard = reader._shard_label(conn)
            path = str(Path(conn.execute('PRAGMA database_list').fetchone()[2]).resolve())
            if path not in checked:
                phase('quick-check-start', shard)
                result = conn.execute('PRAGMA quick_check').fetchall()
                checked[path] = [r[0] for r in result]
                phase('quick-check-end', shard)
                if checked[path] != ['ok']:
                    raise RuntimeError('快照数据库校验未通过: '+shard)
            mapping = {r[0]:r[1] for r in conn.execute('SELECT rowid,user_name FROM Name2Id')}
            # 群成员显示名来自当前联系人快照；历史改名不可倒称历史昵称。
            members = reader.get_group_members(uid)
            member_names = {m['username']: m.get('remark') or m.get('nick_name') or m['username']
                            for m in (members if isinstance(members,list) else members.get('members',[]))}
            stats=conn.execute('SELECT count(*),min(create_time),max(create_time),max(local_id) FROM ['+table+']').fetchone()
            total += stats[0]
            if stats[1] is not None:first_ts=stats[1] if first_ts is None else min(first_ts,stats[1])
            if stats[2] is not None:last_ts=stats[2] if last_ts is None else max(last_ts,stats[2])
            for kind,count in conn.execute('SELECT local_type,count(*) FROM ['+table+'] GROUP BY local_type'):
                types[reader._msg_type_name(kind)]+=count
            previous=out.execute('SELECT max(local_id) FROM source_current_messages WHERE group_id=? AND shard=?',(uid,shard)).fetchone()[0]
            if previous is None:
                previous=out.execute('SELECT max(local_id) FROM current_messages WHERE group_id=? AND shard=?',(uid,shard)).fetchone()[0]
            floor=max(0,previous-500) if previous is not None and not full_rescan and (stats[3] or 0)>=previous else 0
            for row in conn.execute('SELECT * FROM ['+table+'] WHERE local_id>=? ORDER BY create_time,local_id',(floor,)):
                raw = dict(row)
                rowdict = dict(raw, shard=shard)
                parsed = reader._msg_row_to_dict(rowdict, {shard:mapping})
                sender = parsed.get('sender_username') or ''
                content, links = readable(parsed.get('content') or '')
                raw_json = json.dumps(raw, ensure_ascii=False, sort_keys=True, default=jsonable)
                stable = {k:raw[k] for k in raw if k not in ('status','upload_status','download_status')}
                digest = hashlib.sha256(json.dumps(stable,ensure_ascii=False,sort_keys=True,default=jsonable).encode()).hexdigest()
                ts = int(parsed['create_time'])
                observed += 1
                identity_result = store_source_message(out,
                    (group['key'],uid,shard,int(raw['local_id']),str(raw.get('server_id') or ''),digest,
                     ts,int(parsed.get('sort_seq') or 0),str(parsed.get('sender_id') or ''),sender,
                     member_names.get(sender,sender),parsed['type'],content,raw_json,json.dumps(links,ensure_ascii=False),acquired,acquired),
                    logical_heads, acquired)
                added += identity_result['new_versions']
                identity_counts.update(identity_result)
                if identity_result['new_logical_messages']:
                    identity_counts['new_logical_after_previous_tail' if previous_tail is None or ts > previous_tail else 'historical_backfill'] += 1
                if observed % 1000 == 0:
                    out.commit()
            physical_rows_verified += verify_physical_coverage(
                out, uid, shard, conn.execute('SELECT local_id FROM ['+table+']'))
            conn.close()
        out.commit()
        archived = out.execute('SELECT count(*) FROM latest_messages WHERE group_key=?',(group['key'],)).fetchone()[0]
        item = {'key':group['key'],'name':target['name'],'group_id':uid,'snapshot_count':total,
                'archive_unique_messages':archived,'new_versions':added,'first_ts':first_ts,'last_ts':last_ts,
                'physical_source_rows_verified':physical_rows_verified,
                'source_identity_coverage':'all snapshot physical identities retained; separate from logical message count',
                'identity_counts':dict(identity_counts),'previous_archive_tail_ts':previous_tail,
                'identity_policy':'physical source versions retained; nonzero group/server_id selects one logical current message',
                'first_time':datetime.fromtimestamp(first_ts,TZ).isoformat() if first_ts else None,
                'last_time':datetime.fromtimestamp(last_ts,TZ).isoformat() if last_ts else None,
                'message_types':dict(types),'learning_status':'UNREAD_PENDING_CODEX',
                'source_rows_rechecked':observed,'recheck_local_id_window':None if full_rescan else 500,
                'older_in_place_edits':'not_guaranteed_without_full_rescan',
                'purpose':specs[group['key']]['purpose'],
                'session_last_ts_at_snapshot':session_tails.get(uid),
                'recent_tail_status':'SESSION_TAIL_AHEAD' if session_tails.get(uid,0)>(last_ts or 0) else 'REACHED_SESSION_SNAPSHOT'}
        coverage.append(item)
        out.execute('INSERT OR REPLACE INTO source_coverage VALUES (?,?,?,?,?,?,?,?)',
                    (group['key'],target['name'],uid,total,first_ts,last_ts,acquired,json.dumps(snapshots,ensure_ascii=False)))
        out.commit()
        rows = out.execute('SELECT source_ts,sender_name,msg_type,content FROM latest_messages WHERE group_key=? ORDER BY source_ts DESC,local_id DESC LIMIT 100',(group['key'],)).fetchall()
        lines = ['# '+target['name'], '', '这里只是最近100条的阅读入口；全部本机现存记录见 data/messages.sqlite。',
                 '当前联系人显示名不证明历史昵称；采集完成不等于实际学习。', '']
        for ts, sender_name, msg_type, content in reversed(rows):
            lines += ['## '+datetime.fromtimestamp(ts,TZ).isoformat()+' '+sender_name+' '+msg_type,'',content,'']
        (ROOT/'exports'/(group['key']+'_recent.md')).write_text('\n'.join(lines),encoding='utf-8')
        print(json.dumps({k:item[k] for k in ('key','snapshot_count','new_versions','first_time','last_time')},ensure_ascii=False),flush=True)
    out.close()
    receipt = {'started_at':acquired,'finished_at':now(),'groups':coverage,'snapshots':snapshots,
               'run_directory':str(run),'receipt_path':str(run/'receipt.json'),
               'integrity_check':checked,'source_scope':'five authorized groups; local history only',
               'warnings':(run/'backend.log').read_text(encoding='utf-8') if (run/'backend.log').exists() else '',
               'source_files_modified':False,'external_llm_calls':0}
    (run/'receipt.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    (ROOT/'latest.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')
    print(str(run/'receipt.json'),flush=True)


if __name__ == '__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--use-existing-snapshot',action='store_true')
    p.add_argument('--full',action='store_true',help='重新核对本机全部历史版本，而非水位后新增与500条重叠窗')
    args=p.parse_args()
    lock=open(ROOT/'collector.lock','a+b')
    if lock.tell()==0:
        lock.write(b'0');lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        print('Another collector owns the lock; skipped.');sys.exit(0)
    try:
        collect(args.use_existing_snapshot,args.full)
    finally:
        lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1);lock.close()
