from pathlib import Path
import json,pandas as pd
b=Path(__file__).resolve().parent
names={'000001.SH':'上证','399001.SZ':'深成','399006.SZ':'创业板','000688.SH':'科创50','000300.SH':'沪深300','000852.SH':'中证1000','H00922.CSI':'中证红利全收益'}
frames=[]
for code,name in names.items():
 f=pd.read_csv(b/f'index_daily_{code}.csv');f['name']=name;frames.append(f)
f=pd.concat(frames);f[f.trade_date>=20261110].sort_values(['trade_date','ts_code']).to_csv(b/'指数逐日.csv',index=False,encoding='utf-8-sig')
controls=[('399006.SZ',20261113,2426.08),('399006.SZ',20261116,2320.02),('399006.SZ',20261120,2212.13),('000001.SH',20261116,3602.57),('000001.SH',20261120,3533.79),('000300.SH',20261113,4016.29),('000922.CSI',20261113,5510.92)]
for code,date,expected in controls:
 z=pd.read_csv(b/f'index_daily_{code}.csv').set_index('trade_date');assert abs(z.at[date,'close']-expected)<.005,(code,date)
assert len(f[f.trade_date>=20261110])==63
s=pd.concat(pd.read_csv(p) for p in b.glob('sw_daily*.csv')).drop_duplicates(['ts_code','trade_date']);c=pd.read_csv(b/'index_classify_all.csv');s=s[s.ts_code.isin(c.index_code)]
assert (s.groupby('trade_date').size()==31).all()
s.to_csv(b/'申万一级逐日.csv',index=False,encoding='utf-8-sig')
for start,end in [(20261109,20261113),(20261113,20261120)]:
 a=s[s.trade_date==start].set_index('ts_code');z=s[s.trade_date==end].set_index('ts_code');v=pd.DataFrame({'行业':z.name,'涨跌%':(z.close/a.close-1)*100}).sort_values('涨跌%',ascending=False);v.to_csv(b/f'行业_{start}_{end}.csv',index=False,encoding='utf-8-sig')
d=pd.read_csv(b/'daily_info_all.csv');a=d[d.ts_code.isin(['SH_MARKET','SZ_MARKET'])].groupby('trade_date').amount.sum(min_count=2)
m=pd.read_csv(b/'margin_all.csv');m=m[m.exchange_id.isin(['SSE','SZSE'])].groupby('trade_date').rzye.sum(min_count=2)/1e8
l=pd.read_csv(b/'limit_list_d_all.csv');l=l[l.ts_code.str.endswith(('.SH','.SZ'))].drop_duplicates(['trade_date','ts_code','limit']).groupby(['trade_date','limit']).size().unstack(fill_value=0)
r=pd.DataFrame({'沪深成交额_亿元':a,'涨停_非ST':l.U,'跌停_非ST':l.D,'沪深融资余额_亿元':m,'融资日变化_亿元':m.diff()}).sort_index();r.index.name='trade_date';r.loc[20261110:20261120].to_csv(b/'市场逐日.csv',encoding='utf-8-sig')
base=Path('E:/XUNTIAN/workspace/private/data_feeds/wechat/wechat-20261120T221206405497+0800/jsonl')
ranges=[('2026-11-10T11:55:11','2026-11-10T11:55:47'),('2026-11-12T11:22:55','2026-11-12T11:23:10'),('2026-11-12T13:06:42','2026-11-12T13:06:53'),('2026-11-13T09:53:38','2026-11-13T09:53:46'),('2026-11-16T11:20:52','2026-11-16T11:20:59'),('2026-11-16T13:27:55','2026-11-16T13:28:24'),('2026-11-17T12:13:04','2026-11-17T12:13:26'),('2026-11-17T23:39:29','2026-11-17T23:40:09'),('2026-11-18T15:28:41','2026-11-18T15:28:45'),('2026-11-18T15:30:36','2026-11-18T15:31:17'),('2026-11-19T08:28:21','2026-11-19T08:28:21'),('2026-11-20T09:13:24','2026-11-20T09:14:41'),('2026-11-20T15:13:43','2026-11-20T15:13:51')]
evidence=[]
for line in (base/'yangshen.jsonl').open(encoding='utf8'):
 r=json.loads(line);t=r['source_time_local'][:19]
 if r['sender_username']=='wxid_nf5k2dvy7boh12' and any(a<=t<=z for a,z in ranges):
  evidence.append({k:r[k] for k in ['source_time_local','server_id','sender_name','sender_username','content']})
(b/'阿洋摘录定位.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding='utf8')
print('通过：7个对照收盘数；7指数×9日；申万一级31行业×10日。融资末日：',m.index[-1])
