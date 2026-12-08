"""Existing local NapCat status only. No native QQ login or process control."""
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler
import hashlib
import json
import os

CONFIG = json.loads(Path(os.environ['XUNTIAN_QQ_RUN_CONFIG']).read_text(encoding='utf-8'))
INSTALL = Path(CONFIG['qceInstall'])
ACCOUNT = None  # The target never reuses a source account auto-login directive.


class Session:
    def __init__(self):
        cfg = json.loads((INSTALL / 'config/webui.json').read_text(encoding='utf-8-sig'))
        assert cfg['host'] in ('127.0.0.1', 'localhost', '::1')
        self.base = 'http://127.0.0.1:' + str(int(cfg['port']))
        self.http = build_opener(ProxyHandler({}))
        self.credential = None
        auth = self._request('/api/auth/login', {'hash': hashlib.sha256((cfg['token'] + '.napcat').encode()).hexdigest()})
        if auth.get('data', {}).get('require2FA'):
            raise RuntimeError('LOCAL_SERVICE_AUTH_2FA_REQUIRED_NO_QQ_LOGIN_ATTEMPTED')
        self.credential = auth.get('data', {}).get('Credential')
        if not self.credential:
            raise RuntimeError('LOCAL_WEBUI_AUTH_FAILED')

    def _request(self, path, body):
        assert path in ('/api/auth/login', '/api/QQLogin/CheckLoginStatus')
        headers = {'Content-Type': 'application/json'}
        if self.credential:
            headers['Authorization'] = 'Bearer ' + self.credential
        req = Request(self.base + path, data=json.dumps(body).encode('utf-8'), headers=headers, method='POST')
        with self.http.open(req, timeout=20) as response:
            return json.load(response)

    def status(self):
        response = self._request('/api/QQLogin/CheckLoginStatus', {})
        data = response.get('data') or {}
        return {k: data.get(k) for k in ('isLogin', 'isOffline', 'loginError', 'coreReady', 'loginPhase')} | {'code': response.get('code')}
