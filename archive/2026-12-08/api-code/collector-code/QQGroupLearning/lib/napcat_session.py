from pathlib import Path
from urllib.request import Request,urlopen
from datetime import datetime,timezone
import hashlib,json
INSTALL=Path('C:/Users/17835/AppData/Local/QQChatExporter')
ACCOUNT='1783507499'
class Session:
 def __init__(self):
  config=json.loads((INSTALL/'config/webui.json').read_text(encoding='utf-8-sig'))
  assert config['host'] in ['127.0.0.1','localhost','::1']
  self.base='http://127.0.0.1:'+str(config['port']);self.auth=None
  response=self.call('/api/auth/login',{'hash':hashlib.sha256((config['token']+'.napcat').encode()).hexdigest()})
  if response.get('data',{}).get('require2FA'):raise RuntimeError('USER_2FA_REQUIRED')
  self.auth=response.get('data',{}).get('Credential')
  if not self.auth:raise RuntimeError('LOCAL_WEBUI_AUTH_FAILED')
 def call(self,path,body):
  headers={'Content-Type':'application/json'}
  if self.auth:headers['Authorization']='Bearer '+self.auth
  with urlopen(Request(self.base+path,data=json.dumps(body).encode(),headers=headers,method='POST'),timeout=20) as f:return json.load(f)
 def status(self):
  x=self.call('/api/QQLogin/CheckLoginStatus',{});d=x.get('data') or {}
  return {'isLogin':d.get('isLogin'),'isOffline':d.get('isOffline'),'loginError':d.get('loginError'),'code':x.get('code')}
if __name__=='__main__':
 s=Session();out={'at':datetime.now(timezone.utc).isoformat(),'before':s.status()}
 if not out['before']['isLogin']:
  x=s.call('/api/QQLogin/SetQuickLoginQQ',{'uin':ACCOUNT});out['configuredSavedAccountAutoLogin']={'code':x.get('code'),'message':x.get('message')}
  x=s.call('/api/QQLogin/SetQuickLogin',{'uin':ACCOUNT});out['quickLoginRequest']={'code':x.get('code'),'message':x.get('message')}
 out['after']=s.status()
 path=Path(__file__).parent/'实际本地登录回执.json';path.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(out,ensure_ascii=False))
