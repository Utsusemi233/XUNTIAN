"""MiMo Flash transport; keep credentials out of payloads and files."""
import json
import os
import re
import urllib.request
import urllib.error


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


def call(system, content, max_tokens=14000, model_id=MODEL):
    if model_id not in ALLOWED_MODELS:
        raise ValueError('Owner 仅允许 MiMo Pro 和 Flash，已在发送前停止。')
    body = dict(model=model_id, messages=[dict(role='system', content=system), dict(role='user', content=content)],
                thinking={'type':'disabled'}, temperature=0, max_completion_tokens=max_tokens)
    if model_id.startswith('mimo-v2.6-pro'):
        body['thinking']={'type':'enabled'}
        body.pop('temperature')
        body['max_completion_tokens']=max(max_tokens,48000)
    body['stream']=True
    body['response_format']={'type':'json_object'}
    req = urllib.request.Request(ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode('utf8'),
                                 headers={'Content-Type':'application/json', 'api-key':credential()})
    try:
        response_stream=urllib.request.urlopen(req,timeout=180)
    except urllib.error.HTTPError as e:
        if e.code==402:
            raise InsufficientBalanceError('MiMo账户余额不足（HTTP 402）') from None
        raise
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
    if finish == 'length':
        raise invalid('model_output_truncated')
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
