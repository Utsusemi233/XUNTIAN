"""MiMo Flash transport; keep credentials out of payloads and files."""
import json
import os
import re
import urllib.request
import urllib.error
import hashlib
import secrets
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

PRO_OUTPUT_LIMIT = 65536
JOURNAL = Path(__file__).resolve().parents[1] / 'trader' / 'journal'


def application_error(message):
    if sys.platform != 'win32':
        return
    import ctypes
    from ctypes import wintypes
    api = ctypes.WinDLL('advapi32', use_last_error=True)
    api.RegisterEventSourceW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    api.RegisterEventSourceW.restype = wintypes.HANDLE
    api.ReportEventW.argtypes = [wintypes.HANDLE, wintypes.WORD, wintypes.WORD, wintypes.DWORD,
                                 wintypes.LPVOID, wintypes.WORD, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.LPCWSTR), wintypes.LPVOID]
    api.DeregisterEventSource.argtypes = [wintypes.HANDLE]
    handle = api.RegisterEventSourceW(None, 'Xuntian-MiMo')
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not api.ReportEventW(handle, 1, 0, 402, None, 1, 0, (wintypes.LPCWSTR * 1)(message), None):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        api.DeregisterEventSource(handle)


def balance_alert(identity):
    now = datetime.now(timezone(timedelta(hours=8)))
    line = f'{now.isoformat(timespec="seconds")} {identity} MiMo 余额不足（HTTP 402）'
    JOURNAL.mkdir(parents=True, exist_ok=True)
    with (JOURNAL / f'ALERT-{now.date()}.md').open('ab', buffering=0) as log:
        log.write((line+'\n').encode('utf8'))
    application_error(line)


class InsufficientBalanceError(RuntimeError):
    pass


class ModelOutputError(RuntimeError):
    def __init__(self, reason, usage, finish, output_chars, reasoning_chars):
        self.details = dict(reason=reason, usage=usage, finish_reason=finish,
                            output_chars=output_chars, reasoning_chars=reasoning_chars)
        super().__init__(json.dumps(self.details, ensure_ascii=False))

MODEL = 'mimo-v2.6-flash'
PRO_MODEL = 'mimo-v2.6-pro'
ALLOWED_MODELS = (MODEL, PRO_MODEL)
ENDPOINT = 'https://api.xiaomimimo.com/v1/chat/completions'


def credential():
    value = os.environ.get('MIMO_API_KEY')
    if not value:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as root:
            value = winreg.QueryValueEx(root, 'MIMO_API_KEY')[0]
    return value


def call(system, content, max_tokens=None, model_id=MODEL, *, thinking=None, timeout=180, json_output=True, identity=None):
    identity = identity or f'{Path(sys.argv[0]).name}/{model_id}/{hashlib.sha256((system+content).encode()).hexdigest()[:12]}'
    first = None
    for seed in (None, secrets.randbelow(2**31-1)+1):
        try:
            answer, usage = _request(system, content, max_tokens, model_id, thinking=thinking, timeout=timeout,
                                     json_output=json_output, seed=seed)
        except urllib.error.HTTPError as exc:
            if exc.code != 402:
                if first:
                    failure=ModelOutputError('runaway_retry_failed',{},None,0,0)
                    failure.details.update(first_runaway=first,retry_seed=seed,retry_error=f'HTTP {exc.code}')
                    failure.partial_text=''
                    raise failure from exc
                raise
            exc.close()
            balance_alert(identity)
            error=InsufficientBalanceError(f'MiMo账户余额不足（HTTP 402）：{identity}')
            error.first_runaway=first
            raise error from None
        except ModelOutputError as exc:
            if first:
                exc.details.update(first_runaway=first, retry_seed=seed)
            if first or exc.details['reason'] != 'runaway_output':
                raise
            first = exc.details
        except Exception as exc:
            if not first:raise
            failure=ModelOutputError('runaway_retry_failed',{},None,0,0)
            failure.details.update(first_runaway=first,retry_seed=seed,retry_error=type(exc).__name__)
            failure.partial_text=''
            raise failure from exc
        else:
            if first:
                usage = dict(usage, first_runaway=first, retry_seed=seed)
            return answer, usage


def _request(system, content, max_tokens, model_id, *, thinking, timeout, json_output, seed):
    if model_id not in ALLOWED_MODELS:
        raise ValueError('Owner 仅允许 MiMo Pro 和 Flash，已在发送前停止。')
    thinking = thinking or ('enabled' if model_id.startswith('mimo-v2.6-pro') else 'disabled')
    if thinking not in ('enabled','disabled'):
        raise ValueError('thinking must be enabled or disabled')
    body = dict(model=model_id, messages=[dict(role='system', content=system), dict(role='user', content=content)],
                thinking={'type':thinking}, temperature=0)
    if max_tokens is not None:body['max_completion_tokens']=max_tokens
    elif model_id==MODEL:body['max_completion_tokens']=14000
    if thinking=='enabled':
        body.pop('temperature')
    if model_id==PRO_MODEL:body['max_completion_tokens']=PRO_OUTPUT_LIMIT
    if seed is not None:body['seed']=seed
    body['stream']=True
    if json_output:body['response_format']={'type':'json_object'}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode('utf8'),
                                 headers={'Content-Type':'application/json', 'api-key':credential()})
    response_stream=urllib.request.urlopen(req,timeout=timeout)
    with response_stream as f:
        if 'text/event-stream' not in f.headers.get('Content-Type',''):
            try:
                response=json.load(f)
            except json.JSONDecodeError as e:
                raise RuntimeError('provider_json_invalid') from e
            choice=response['choices'][0]
            text=(choice['message'].get('content') or '').strip()
            reasoning_chars=len(choice['message'].get('reasoning_content') or '')
            usage=response.get('usage',{})
            finish=choice.get('finish_reason')
        else:
            chunks=[];usage={};finish=None;done=False;reasoning_chars=0
            for line in f:
                line=line.decode('utf8').strip()
                if not line.startswith('data:'):
                    continue
                payload=line[5:].strip()
                if payload=='[DONE]':
                    done=True
                    break
                packet=json.loads(payload)
                if packet.get('error'):
                    error=packet['error']
                    if isinstance(error,dict) and str(error.get('status',error.get('code')))=='402':
                        raise urllib.error.HTTPError(ENDPOINT,402,'Insufficient balance',None,None)
                    raise RuntimeError('provider_stream_error')
                if packet.get('usage'):
                    usage=packet['usage']
                for choice in packet.get('choices',[]):
                    reasoning_chars+=len(choice.get('delta',{}).get('reasoning_content') or '')
                    content=choice.get('delta',{}).get('content')
                    if content:
                        chunks.append(content)
                    if choice.get('finish_reason'):
                        finish=choice['finish_reason']
            if not done and not finish:
                raise RuntimeError('provider_stream_incomplete')
            text=''.join(chunks).strip()
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text, flags=re.I)
    def invalid(reason):
        error=ModelOutputError(reason, usage, finish, len(text), reasoning_chars)
        # Callers may preserve an incomplete paid answer privately without
        # putting source material or model reasoning in exception logs.
        error.partial_text=text
        return error
    if finish == 'content_filter':
        raise invalid('provider_content_filter')
    if model_id==PRO_MODEL and len(text)<1000 and (finish=='length' or (usage.get('completion_tokens') or 0)>=PRO_OUTPUT_LIMIT):
        raise invalid('runaway_output')
    if finish == 'length':
        raise invalid('model_output_truncated')
    if not json_output:
        if not text:raise invalid('model_text_empty')
        return text,usage
    try:
        parsed=json.loads(text,strict=False)
    except json.JSONDecodeError:
        # Accept only a complete JSON object surrounded by a model's prose/fence.
        start,end=text.find('{'),text.rfind('}')
        if start<0 or end<start:
            raise invalid('model_json_invalid') from None
        try:
            parsed=json.loads(text[start:end+1],strict=False)
        except json.JSONDecodeError:
            raise invalid('model_json_invalid') from None
    return parsed,usage


def production_pro(system, content, *, identity=None):
    body, usage = call(system, content, max_tokens=None, model_id=PRO_MODEL,
                       thinking='enabled', timeout=300, identity=identity)
    return body, dict(usage, thinking='enabled', max_completion_tokens=PRO_OUTPUT_LIMIT, input_bytes=len((system+content).encode()), timeout_seconds=300,
                      reasoning_tokens=(usage.get('completion_tokens_details') or {}).get('reasoning_tokens'))
