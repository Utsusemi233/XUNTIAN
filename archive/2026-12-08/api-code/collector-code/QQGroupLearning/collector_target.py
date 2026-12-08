"""Target finite capture adapter; original collector.py remains frozen. No login/bootstrap/learning dispatcher."""
"""Finite, read-only QQ ingestion. This program never calls a language model or sends messages."""
from pathlib import Path
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
import json, os, sys, time, hashlib, sqlite3, subprocess, msvcrt, shutil, uuid
ROOT = Path(os.environ['XUNTIAN_QQ_RUN_ROOT']).resolve()
SOURCE = Path('E:/XUNTIAN/workspace/private/notebook_working/E_Xuntian/Research/2026-10-17_QQ双群自动接入与认知笔记')
NOTE = ROOT / 'capture_notes'
sys.path.insert(0, str(Path(__file__).resolve().parent / 'target_lib'))
from qce_client import call, GROUPS
from napcat_session import Session, INSTALL, ACCOUNT
TZ = timezone(timedelta(hours=8))
OUT = ROOT / 'qce_exports'

def now():
    return datetime.now(TZ).isoformat()

def write(p, x):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + '.tmp')
    tmp.write_text(json.dumps(x, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, p)

def rpc(method, params):
    if method not in ['MsgApi.getMsgsBySeqAndCount', 'MsgApi.getAioFirstViewLatestMsgs']:
        raise RuntimeError('READ_API_ALLOWLIST')
    peer = params[0]
    if peer.get('chatType') != 2 or peer.get('peerUid') not in GROUPS:
        raise RuntimeError('GROUP_ALLOWLIST')
    b = {'method': method, 'params': params}
    with urlopen(Request('http://127.0.0.1:40654/rpc', data=json.dumps(b).encode(), headers={'Content-Type': 'application/json'}), timeout=20) as f:
        x = json.load(f)
    if not x.get('ok') or x.get('result', {}).get('result') != 0:
        raise RuntimeError('QQ_READ_FAILED')
    return x

def connection(state, receipt):
    status = Session().status()
    receipt['loginBefore'] = status
    if not status.get('isLogin') or status.get('isOffline'):
        raise RuntimeError('EXISTING_QQ_NOT_LOGGED_IN_NO_AUTOMATIC_LOGIN_OR_SWITCH')
    if status.get('coreReady') is False:
        raise RuntimeError('EXISTING_QQ_CORE_NOT_READY')
    receipt['loginAfter'] = status
    receipt['nativeQQLoginOrProcessAction'] = False

def database():
    db = sqlite3.connect(ROOT / 'messages.sqlite', timeout=10)
    db.execute('CREATE TABLE IF NOT EXISTS versions(gid TEXT,id TEXT,hash TEXT,seq INTEGER,sourceTime TEXT,firstCollectedAt TEXT,payload TEXT, PRIMARY KEY(gid,id,hash))')
    db.execute('CREATE TABLE IF NOT EXISTS learning_note_outbox(path TEXT PRIMARY KEY,content TEXT NOT NULL,sha256 TEXT NOT NULL,publishedAt TEXT)')
    db.execute('CREATE INDEX IF NOT EXISTS learning_note_pending ON learning_note_outbox(path) WHERE publishedAt IS NULL')
    return db

def _publish_learning_note(path, content, expected_hash):
    p = Path(path).resolve()
    if not p.is_relative_to(NOTE.resolve()):
        raise RuntimeError('LEARNING_NOTE_PATH_ESCAPE')
    data = content.encode('utf-8')
    if hashlib.sha256(data).hexdigest() != expected_hash:
        raise RuntimeError('LEARNING_NOTE_CONTENT_MISMATCH')
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError('LEARNING_NOTE_EXISTING_CONTENT_CONFLICT')
        return
    tmp = p.with_name(p.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with tmp.open('xb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # The existing collector lock provides one producer; never replace a
        # different existing note, including one created since the first check.
        if p.exists():
            if p.read_bytes() != data:
                raise RuntimeError('LEARNING_NOTE_EXISTING_CONTENT_CONFLICT')
            return
        # This adapter is Windows-only (msvcrt); rename refuses an existing
        # destination even if another writer races the second check.
        os.rename(tmp, p)
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass

def publish_learning_notes(db):
    published = 0
    for path, content, digest in db.execute('SELECT path,content,sha256 FROM learning_note_outbox WHERE publishedAt IS NULL ORDER BY path').fetchall():
        _publish_learning_note(path, content, digest)
        db.execute('UPDATE learning_note_outbox SET publishedAt=? WHERE path=? AND publishedAt IS NULL', (now(), path))
        db.commit()
        published += 1
    return published

def ingest(db, gid, data, collected, origin, queue=True):
    new = []
    for m in data['messages']:
        body = json.dumps(m, ensure_ascii=False, sort_keys=True)
        h = hashlib.sha256(body.encode()).hexdigest()
        result = db.execute('INSERT OR IGNORE INTO versions VALUES(?,?,?,?,?,?,?)', (gid, str(m['id']), h, int(m['seq']), m['time'], collected, body))
        if result.rowcount:
            new.append(m)
    if new and queue:
        stamp = datetime.now(TZ).strftime('%Y%m%dT%H%M%S')
        for i in range(0, len(new), 100):
            p = NOTE / '收件箱/增量' / f'{stamp}_{gid}_{i // 100 + 1:03d}_{uuid.uuid4().hex}.md'
            text = f'# {GROUPS[gid]} 增量\n\n状态：UNREAD_PENDING_CODEX。自动整理不是学习。\n\n实际取得：{collected}\n原件：{origin}\n\n'
            for m in new[i:i + 100]:
                sender = m.get('sender', {})
                c = m.get('content', {})
                text += f"## {datetime.fromtimestamp(m['timestamp'] / 1000, TZ).isoformat()} seq={m['seq']} id={m['id']}\n\n作者：{sender.get('name')} uid={sender.get('uid')}；撤回={m.get('recalled')}\n\n{c.get('text', '')}\n\n"
                if c.get('resources'):
                    text += '资源：`' + json.dumps(c['resources'], ensure_ascii=False) + '`\n\n'
                if m.get('type') == 'reply':
                    text += '回复原元素：`' + json.dumps(c.get('elements'), ensure_ascii=False) + '`\n\n'
            digest = hashlib.sha256(text.encode('utf-8')).hexdigest()
            db.execute('INSERT INTO learning_note_outbox(path,content,sha256) VALUES(?,?,?)', (str(p), text, digest))
    # Message versions and pending reading entries are durable together. A
    # publication failure can then be recovered without another chat export.
    db.commit()
    if queue:
        publish_learning_notes(db)
    return len(new)

def run():
    ROOT.mkdir(parents=True, exist_ok=True)
    lock = open(ROOT / 'collector.lock', 'a+b')
    lock.seek(0)
    lock.write(b'0')
    lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return {'status': 'SKIPPED_ALREADY_RUNNING', 'at': now()}
    receipt = {'startedAt': now(), 'status': 'RUNNING', 'scope': list(GROUPS), 'groups': [], 'semanticLearning': 'UNREAD_PENDING_CODEX'}
    state = json.loads((ROOT / 'state.json').read_text(encoding='utf-8'))
    db = None
    try:
        connection(state, receipt)
        db = database()
        receipt['learningQueueRecoveredNotes'] = publish_learning_notes(db)
        calls = 0
        for gid, name in GROUPS.items():
            st = state['groups'][gid]
            peer = {'chatType': 2, 'peerUid': gid, 'guildId': ''}
            head = rpc('MsgApi.getAioFirstViewLatestMsgs', [peer, 1])
            ms = head['result']['msgList']
            tail = max([int(m['msgSeq']) for m in ms] + [st['cursorSeq']])
            begin = st['cursorSeq'] + 1
            seen = set()
            pagefiles = []
            group = {'gid': gid, 'oldCursor': st['cursorSeq'], 'observedTail': tail, 'newVersions': 0}
            if st.get('gapFailures', 0) >= 3:
                group['gap'] = 'REPEATED_GAP_NEEDS_MANUAL_REVIEW_NO_AUTO_RETRY'
                receipt['groups'].append(group)
                continue
            groupCalls = 0
            sdkRows = 0
            for lower in range(begin, tail + 1, 80):
                if calls >= 20 or groupCalls >= 10:
                    break
                upper = min(lower + 79, tail)
                x = rpc('MsgApi.getMsgsBySeqAndCount', [peer, str(upper), 100, True, True])
                calls += 1
                groupCalls += 1
                sdkRows += len(x['result']['msgList'])
                seen.update((int(m['msgSeq']) for m in x['result']['msgList']))
                p = ROOT / 'raw' / datetime.now(TZ).strftime('%Y-%m-%d') / f'{gid}_{upper}_{time.time_ns()}.json'
                write(p, x)
                pagefiles.append(str(p))
                time.sleep(0.3)
            if tail > st['cursorSeq']:
                contiguous = st['cursorSeq']
                while contiguous < tail and contiguous + 1 in seen:
                    contiguous += 1
                sdkUniqueSeqCount = len(seen)
                end = int(time.time())
                body = {'peer': dict(peer, peerUin=gid), 'sessionName': name, 'format': 'JSON', 'filter': {'startTime': st['exportThroughEpoch'] - 300, 'endTime': end, 'includeRecalled': True}, 'options': {'batchSize': 5000, 'includeResourceLinks': True, 'includeSystemMessages': True, 'filterPureImageMessages': False, 'prettyFormat': True, 'preferGroupMemberName': True, 'skipDownloadResourceTypes': ['video', 'file'], 'outputDir': str(OUT)}}
                response = call('/api/messages/export', body)
                task = response['data']['taskId']
                status = {}
                for attempt in range(20):
                    status = call('/api/tasks/' + task)['data']
                    if status['status'] in ['completed', 'failed', 'cancelled']:
                        break
                    time.sleep(2)
                if status.get('status') != 'completed':
                    raise RuntimeError('EXPORT_NOT_COMPLETED_' + gid)
                src = OUT / response['data']['fileName']
                dst = ROOT / 'exports' / src.name
                dst.parent.mkdir(exist_ok=True)
                shutil.copy2(src, dst)
                data = json.loads(dst.read_text(encoding='utf-8'))
                if data.get('chatInfo', {}).get('peerUid') != gid:
                    raise RuntimeError('EXPORT_GROUP_IDENTITY_MISMATCH')
                exportSeq = {int(m['seq']) for m in data['messages'] if str(m.get('seq', '')).isdigit()}
                seen.update(exportSeq)
                contiguous = st['cursorSeq']
                while contiguous < tail and contiguous + 1 in seen:
                    contiguous += 1
                for message in data['messages']:
                    for resource in message.get('content', {}).get('resources', []):
                        url = resource.get('url', '')
                        if not url.startswith('resources/'):
                            continue
                        source = (OUT / url).resolve()
                        if not source.is_relative_to(OUT.resolve()):
                            raise RuntimeError('RESOURCE_PATH_ESCAPE')
                        if source.is_file():
                            target = ROOT / 'exports' / url
                            target.parent.mkdir(parents=True, exist_ok=True)
                            if not target.exists():
                                shutil.copy2(source, target)
                beforeIds = db.execute('SELECT COUNT(DISTINCT id) FROM versions WHERE gid=?', (gid,)).fetchone()[0]
                group['newVersions'] = ingest(db, gid, data, now(), str(dst))
                afterIds = db.execute('SELECT COUNT(DISTINCT id) FROM versions WHERE gid=?', (gid,)).fetchone()[0]
                group['newMessageIds'] = afterIds - beforeIds
                group['existingMessageVersionChanges'] = group['newVersions'] - group['newMessageIds']
                group['sdkReturnedRecords'] = sdkRows
                group['sdkUniqueSeqCount'] = sdkUniqueSeqCount
                group['coveredSeqCountBySDKOrVerifiedExport'] = len(seen)
                group['export'] = {'taskId': task, 'messages': len(data['messages']), 'resourceSummary': status.get('resourceSummary'), 'path': str(dst)}
                st['gapFailures'] = st.get('gapFailures', 0) + 1 if contiguous == st['cursorSeq'] and contiguous < tail else 0
                st['cursorSeq'] = contiguous
                if contiguous >= tail:
                    st['exportThroughEpoch'] = end
                else:
                    group['gap'] = 'BOUNDED_BACKFILL_PENDING_NO_WATERMARK_SKIP'
            group['cursorAfter'] = st['cursorSeq']
            receipt['groups'].append(group)
        receipt['status'] = 'PARTIAL_BACKFILL_PENDING' if any((g.get('gap') for g in receipt['groups'])) else 'READY'
        receipt['sdkHistoryCalls'] = calls
    except Exception as e:
        receipt['status'] = 'NEEDS_ATTENTION'
        receipt['errorType'] = str(e).split('\n')[0][:350]
    finally:
        if db is not None:
            db.close()
        receipt['jLearningDetection'] = {'status': 'DISABLED_TARGET_FINITE_CAPTURE', 'dispatcherInvoked': False, 'learningInferred': False}
        receipt['finishedAt'] = now()
        write(ROOT / 'state.json', state)
        write(ROOT / 'latest.json', receipt)
        file = ROOT / 'runs' / datetime.now(TZ).strftime('%Y-%m-%d') / (datetime.now(TZ).strftime('%H%M%S') + '.json')
        write(file, receipt)
        pending = sorted((NOTE / '收件箱/增量').glob('*.md')) if (NOTE / '收件箱/增量').exists() else []
        p = NOTE / '99_接续/采集状态.md'
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text('# 双群采集状态\n\n最后运行：' + receipt['finishedAt'] + '\n\n状态：' + receipt['status'] + '\n\n增量队列文件数（不等于未读数）：' + str(len(pending)) + '\n\n先读 `阅读登记.md` 去重；采集器不判断内容，也不产生交易。\n\n' + '\n'.join(('- ' + x.relative_to(NOTE).as_posix() for x in pending[-20:])) + '\n', encoding='utf-8')
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        lock.close()
    return receipt
if __name__ == '__main__':
    if '--seed' in sys.argv:
        raise RuntimeError('TARGET_SEED_AND_CURSOR_RESET_DISABLED')
    result = run()
    if sys.stdout:
        print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result['status'] in ['READY', 'SKIPPED_ALREADY_RUNNING'] else 2)
