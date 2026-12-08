"""Project-only QCE export client. Tokens remain in the existing application store."""
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
import json
import os
import time

CONFIG_PATH = Path(os.environ['XUNTIAN_QQ_RUN_CONFIG'])
CONFIG = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
ROOT = Path(CONFIG['runRoot']).resolve()
FEED = Path(r'E:\XUNTIAN\workspace\private\data_feeds\qq').resolve()
assert ROOT.is_relative_to(FEED) and ROOT != FEED
BASE = 'http://127.0.0.1:40653'
GROUPS = CONFIG['groups']
assert set(GROUPS) == {'146329994', '860316836'}
SECURITY = Path(CONFIG['qceSecurityPath'])
TASKS = set()
HTTP = build_opener(ProxyHandler({}))
DEADLINE = time.monotonic() + int(CONFIG.get('maximumCaptureSeconds', 600))


def call(route, body=None, timeout=40):
    remaining = DEADLINE - time.monotonic()
    if remaining <= 0:
        raise RuntimeError('FINITE_CAPTURE_DEADLINE_REACHED_NO_RETRY')
    timeout = min(timeout, remaining)
    if route == '/api/messages/export':
        assert isinstance(body, dict)
        peer = body['peer']
        assert peer['chatType'] == 2 and str(peer['peerUid']) in GROUPS
        assert body['format'] == 'JSON'
        output = Path(body['options']['outputDir']).resolve()
        assert output == ROOT / 'qce_exports'
    elif route.startswith('/api/tasks/'):
        assert body is None and route[len('/api/tasks/'):] in TASKS
    else:
        raise RuntimeError('QCE_ROUTE_OUTSIDE_THIS_FINITE_EXPORT_ALLOWLIST')
    token = json.loads(SECURITY.read_text(encoding='utf-8-sig'))['accessToken']
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    data = json.dumps(body).encode('utf-8') if body is not None else None
    req = Request(BASE + route, headers=headers, data=data, method='POST' if body is not None else 'GET')
    try:
        with HTTP.open(req, timeout=timeout) as response:
            obj = json.load(response)
    except HTTPError as exc:
        # Neither headers nor untrusted error bodies enter diagnostics.
        raise RuntimeError('LOCAL_QCE_HTTP_' + str(exc.code)) from None
    finally:
        token = None
    if not obj.get('success'):
        error = obj.get('error')
        code = error.get('code') if isinstance(error, dict) else None
        raise RuntimeError('LOCAL_QCE_REQUEST_NOT_SUCCESS' + ('_' + str(code) if code else ''))
    if route == '/api/messages/export':
        task = str(obj['data']['taskId'])
        assert task and '/' not in task and '\\' not in task
        TASKS.add(task)
    return obj
