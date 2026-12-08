from pathlib import Path
import runpy,json
m=runpy.run_path('E:/XUNTIAN/workspace/notes/长线研究/卡2_估值定投/研究.py')
ts=m['ts']; out=Path('E:/XUNTIAN/workspace/notes/长线研究/卡6_近期信息')
jobs=[('index_daily',dict(ts_code=s,start_date='20261109',end_date='20261120')) for s in ['000001.SH','399001.SZ','399006.SZ','000688.SH','000300.SH','000852.SH','000922.CSI','H00922.CSI']]
jobs += [('daily_info',dict(start_date='20261109',end_date='20261120')),('margin',dict(start_date='20261109',end_date='20261120')),('limit_list_d',dict(start_date='20261110',end_date='20261120',limit=2000)),('index_classify',dict(level='L1',src='SW2021')),('sw_daily',dict(start_date='20261109',end_date='20261120',limit=2000))]
for api,p in jobs:
 tag=api+'_'+p.get('ts_code','all')
 try:
  f=ts(api,'',**p);f.to_csv(out/(tag+'.csv'),index=False,encoding='utf-8-sig');print(tag,f.shape,','.join(f.columns),flush=True)
 except Exception as e: print(tag,type(e).__name__,str(e)[:180],flush=True)
for offset in [2000,4000,6000]:
 f=ts('sw_daily','',start_date='20261109',end_date='20261120',limit=2000,offset=offset)
 f.to_csv(out/f'sw_daily_{offset}.csv',index=False)
 if len(f)<2000: break
