"""MiMo Flash transport; keep credentials out of payloads and files."""
import json
import os
import re
import urllib.request
import urllib.error


class InsufficientBalanceError(RuntimeError):
    pass

MODEL = 'mimo-v2.6-flash'
ENDPOINT = 'https://api.xiaomimimo.com/v1/chat/completions'


def credential():
    value = os.environ.get('MIMO_API_KEY')
    if not value:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as root:
            value = winreg.QueryValueEx(root, 'MIMO_API_KEY')[0]
    return value


def call(system, content, max_tokens=14000, model_id=MODEL):
    body = dict(model=model_id, messages=[dict(role='system', content=system), dict(role='user', content=content)],
                thinking={'type':'disabled'}, temperature=0, max_tokens=max_tokens)
    if model_id.startswith('mimo-v2.6-pro'):
        body['thinking']={'type':'enabled'}
        body.pop('temperature')
        body['max_tokens']=max(max_tokens,48000)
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
            text=choice['message']['content'].strip()
            usage=response.get('usage',{})
            finish=choice.get('finish_reason')
        else:
            chunks=[];usage={};finish=None;done=False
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
                    content=choice.get('delta',{}).get('content')
                    if content:
                        chunks.append(content)
                    if choice.get('finish_reason'):
                        finish=choice['finish_reason']
            if not done and not finish:
                raise RuntimeError('provider_stream_incomplete')
            text=''.join(chunks).strip()
    text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text, flags=re.I)
    if finish == 'length':
        raise RuntimeError('model_output_truncated')
    try:
        parsed=json.loads(text,strict=False)
    except json.JSONDecodeError:
        # Accept only a complete JSON object surrounded by a model's prose/fence.
        start,end=text.find('{'),text.rfind('}')
        if start<0 or end<start:
            raise RuntimeError('model_json_invalid') from None
        try:
            parsed=json.loads(text[start:end+1],strict=False)
        except json.JSONDecodeError as e:
            raise RuntimeError('model_json_invalid') from e
    return parsed,usage
