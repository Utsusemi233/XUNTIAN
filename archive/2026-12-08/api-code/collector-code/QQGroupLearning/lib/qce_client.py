from pathlib import Path
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import json
BASE='http://127.0.0.1:40653'
SECURITY=Path.home()/'.qq-chat-exporter/security.json'
GROUPS={'146329994':'J神专享辅导班','860316836':'J神10月高冲vip'}
def call(route,body=None,timeout=40):
 token=json.loads(SECURITY.read_text(encoding='utf-8-sig'))['accessToken']
 headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'}
 request=Request(BASE+route,headers=headers,data=json.dumps(body).encode() if body is not None else None,method='POST' if body is not None else 'GET')
 try:
  with urlopen(request,timeout=timeout) as f:result=json.load(f)
 except HTTPError as e:
  raise RuntimeError('HTTP '+str(e.code)+' '+e.read().decode('utf-8','replace')[:1800]) from None
 if not result.get('success'):raise RuntimeError(json.dumps(result.get('error'),ensure_ascii=False))
 return result
if __name__=='__main__':
 R=Path(__file__).parents[1]
 for route in ['/api/system/info','/api/groups/146329994','/api/groups/860316836','/api/scheduled-exports']:
  x=call(route);(R/'工程'/(route.replace('/','_')+'.json')).write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding='utf-8')
  if route=='/api/system/info':print(json.dumps({'route':route,'response':x},ensure_ascii=False))
  else:print(json.dumps({'route':route,'success':x['success'],'keys':list((x.get('data') or {}).keys())},ensure_ascii=False))
