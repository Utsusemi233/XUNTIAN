"""Local receiver for KPL's published LoginCode / Login.Polling QR flow.

Protocol sources: https://kaipanla.com/js/main/login_index.js and /js/com.js.
Credentials stay in Windows DPAPI storage; stdout and the page expose status only.
"""
from __future__ import annotations

import ctypes
import gzip
from ctypes import wintypes
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

HERE = Path(__file__).resolve().parent
TZ = timezone(timedelta(hours=8))
PRIVATE = HERE.parents[2] / 'private/runtime/kpl-auth'
SECRET = PRIVATE / 'session.dpapi'
QR_API = 'https://pcarticle.kaipanla.com/w1/api/index.php'
LOGIN_API = 'https://login.kaipanla.com/w1/api/index.php'
HOT_API = 'https://apphwhq.longhuvip.com/w1/api/index.php?apiv=w47&PhoneOSNew=1&VerSion=6.2.20.2'
MOBILE_HEADERS = {
    'User-Agent': 'Dalvik/2.1.0 (Linux; U; Android 12; ALN-AL00 Build/W528JS)',
    'Origin': 'https://apppage.longhuvip.com',
    'Referer': 'https://apppage.longhuvip.com/',
    'Connection': 'Keep-Alive',
}


class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]


def protected(data, decrypt=False):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte)))
    destination = Blob()
    function = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(destination)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(destination.data, destination.size)
    finally:
        ctypes.windll.kernel32.LocalFree(destination.data)


def read_credentials():
    return json.loads(protected(SECRET.read_bytes(), decrypt=True)) if SECRET.exists() else None


def post(url, parameters, headers=None):
    request_headers = {
        'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
        'Origin': 'https://kaipanla.com', 'Referer': 'https://kaipanla.com/omain/',
        'User-Agent': 'Mozilla/5.0',
    }
    request_headers.update(headers or {})
    request = Request(url, data=urlencode(parameters).encode(), headers=request_headers)
    with urlopen(request, timeout=20) as response:
        body = response.read()
    # Some official mobile responses omit Content-Encoding despite gzip bytes.
    if body.startswith(b'\x1f\x8b'):
        body = gzip.decompress(body)
    return json.loads(body.decode('utf-8-sig'))


def authorized_post(url, parameters):
    """Use the Owner-approved session without exposing it to callers or archives."""
    target = urlparse(url)
    if target.scheme != 'https' or not target.hostname or not (
            target.hostname in ('kaipanla.com', 'longhuvip.com') or
            target.hostname.endswith(('.kaipanla.com', '.longhuvip.com'))):
        raise ValueError('Session credentials may only be sent to KPL official servers')
    credentials = read_credentials()
    if not credentials:
        return {'errcode': '1001', 'errmsg': '需要Owner扫码登录'}
    parameters = dict(parameters)
    parameters.update(UserID=credentials['UserID'], Token=credentials['Token'])
    # Mobile APIs can report errcode=0 yet return an empty List to a web client.
    # Verified with the same authorized session; QR/web requests keep web headers.
    mobile = target.hostname.startswith('app') and target.hostname.endswith('.longhuvip.com')
    response = post(url, parameters, headers=MOBILE_HEADERS if mobile else None)
    if credentials['Token'] in json.dumps(response, ensure_ascii=False):
        raise ValueError('Response contained authentication material; discarded')
    return response


def fetch_hot_topics(parameters=None):
    parameters = dict(parameters or {}, c='StockFengKData', a='GetFengKListBest')
    parameters.setdefault('Time', '')
    return authorized_post(HOT_API, parameters)


def verify_hot_topics(credentials):
    response = fetch_hot_topics()
    code = response.get('errcode')
    if str(code) != '0':
        return {'status': 'interface_not_authorized', 'errcode': code}
    # Auth responses never enter the market-data archive. Reject credential echoes.
    encoded = json.dumps(response, ensure_ascii=False)
    if credentials['Token'] in encoded:
        return {'status': 'response_contains_authentication_material'}
    now = datetime.now(TZ)
    run = HERE.parent / 'daily_snapshots' / now.date().isoformat() / 'kpl' / now.strftime('%Y%m%dT%H%M%S%f%z')
    run.mkdir(parents=True, exist_ok=False)
    (run / 'hot_topics_000.json').write_text(encoded, encoding='utf-8')
    count = len(response.get('list') or response.get('List') or [])
    manifest = {'requested_day': now.date().isoformat(), 'captured_at': now.isoformat(),
        'source': '开盘啦，Owner扫码授权的只读会话', 'entries': [{
            'kind': 'hot_topics', 'offset': 0, 'source_url': HOT_API,
            'request_params': {'a': 'GetFengKListBest', 'c': 'StockFengKData', 'Time': ''},
            'observed_at': now.isoformat(), 'raw_file': 'hot_topics_000.json',
            'errcode': code, 'status': 'ok' if count else 'empty', 'row_count': count}]}
    (run / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'status': 'interface_read_ok' if count else 'authenticated_empty', 'rows': count,
            'source_path': str(run), 'response_keys': list(response)}


PAGE = '''<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>开盘啦 · 巡天采集登录</title>
<style>body{font:18px system-ui;background:#f5f6f8;color:#18212f;margin:40px auto;max-width:640px;padding:20px}main{background:white;padding:28px;border-radius:16px}h1{font-size:26px}img{display:block;width:280px;height:280px;margin:24px auto}button{font:inherit;padding:10px 18px;border:0;border-radius:8px;background:#c32e29;color:white}small{color:#586373}</style>
<main><h1>开盘啦采集程序登录</h1><p>用手机<strong>开盘啦 App → 扫一扫</strong>扫描，并在手机上确认登录。</p>
<img id="qr" alt="等待生成官方登录二维码"><p id="status">正在连接官方登录服务…</p>
<button onclick="start()">重新生成二维码</button><p><small>二维码由开盘啦官方生成。本机接收登录结果并试读“最强风口”；是否可用以实际返回为准。</small></p></main>
<script>
let qrVersion='';
async function start(){await fetch('/start',{method:'POST'});await update();}
async function update(){let s=await (await fetch('/status')).json();document.querySelector('#status').textContent=s.message;if(s.qr_version&&s.qr_version!==qrVersion){qrVersion=s.qr_version;document.querySelector('#qr').src='/qr.png?v='+qrVersion;}}
start();setInterval(update,1500);
</script>'''


class Login:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = False
        self.qr = b''
        self.public = {'state': 'idle', 'message': '等待开始'}

    def start(self):
        with self.lock:
            if self.active or self.public['state'] == 'complete':
                return
            self.active = True
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            self.public = {'state': 'creating', 'message': '正在向开盘啦申请二维码…'}
            result = post(QR_API, {'a': 'LoginCode', 'c': 'QrCode', 'UserID': '', 'Token': ''})
            if str(result.get('errcode')) != '0' or not result.get('Url') or not result.get('Unid'):
                self.public = {'state': 'failed', 'message': '官方二维码申请未成功', 'errcode': result.get('errcode')}
                return
            url = 'https:' + result['Url'] if result['Url'].startswith('//') else result['Url']
            parsed = urlparse(url)
            if parsed.scheme != 'https' or not (parsed.hostname == 'kaipanla.com' or parsed.hostname.endswith('.kaipanla.com') or parsed.hostname.endswith('.longhuvip.com')):
                self.public = {'state': 'failed', 'message': '官方返回了未识别的二维码图片域名，已停止'}
                return
            with urlopen(url, timeout=20) as response:
                self.qr = response.read()
            self.public = {'state': 'waiting_scan', 'message': '请用开盘啦 App 扫描二维码并在手机上确认。', 'qr_version': str(time.time_ns())}
            deadline = time.monotonic() + 100
            scanned = False
            while time.monotonic() < deadline:
                time.sleep(1.5)
                response = post(LOGIN_API, {'Mark': result['Unid'], 'c': 'Login', 'a': 'Polling', 'UserID': '', 'Token': ''})
                state = response.get('IsLog')
                if state == 0 and not scanned:
                    scanned = True
                    deadline = time.monotonic() + 100
                    self.public.update(state='waiting_confirmation', message='已扫描，请在手机上确认登录。')
                if state == 1:
                    credentials = {'UserID': str(response['UserID']), 'Token': response['token'], 'saved_at': datetime.now(TZ).isoformat()}
                    PRIVATE.mkdir(parents=True, exist_ok=True)
                    SECRET.write_bytes(protected(json.dumps(credentials).encode()))
                    self.public.update(state='verifying', message='手机已授权，正在试读“最强风口”…')
                    verified = verify_hot_topics(credentials)
                    message = {'interface_read_ok': '登录完成，最强风口已读取成功。',
                               'authenticated_empty': '登录认证通过，本次最强风口返回空榜（0条）。'}.get(verified['status'],
                               '登录完成，但这套凭据尚未通过最强风口接口验证。')
                    self.public.update(state='complete', message=message, verification=verified)
                    print(json.dumps({'event': 'login_completed', **verified}, ensure_ascii=False), flush=True)
                    return
            self.public.update(state='expired', message='二维码已过期，请点击“重新生成二维码”。')
        except Exception as error:
            # Never print exception payloads that might carry authentication material.
            self.public.update(state='failed', message='登录服务暂未完成，请重新生成二维码。', error_type=type(error).__name__)
        finally:
            self.active = False


def serve():
    login = Login()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def reply(self, data, kind):
            self.send_response(200)
            self.send_header('Content-Type', kind)
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(data)
        def do_GET(self):
            path = urlparse(self.path).path
            if path == '/': self.reply(PAGE.encode(), 'text/html; charset=utf-8')
            elif path == '/status': self.reply(json.dumps(login.public, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
            elif path == '/qr.png': self.reply(login.qr, 'image/png')
            else: self.send_error(404)
        def do_POST(self):
            if self.path == '/start':
                login.start()
                self.reply(b'{}', 'application/json')
            else: self.send_error(404)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    print(json.dumps({'url': f'http://127.0.0.1:{server.server_port}', 'credential_storage': 'Windows DPAPI, current user'}), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    serve()
