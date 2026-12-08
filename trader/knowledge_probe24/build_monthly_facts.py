from pathlib import Path
from decimal import Decimal
from fractions import Fraction
import pandas as pd,json,csv,calendar
from datetime import date

out=Path('E:/XUNTIAN/workspace/trader/knowledge_probe24');path=Path('E:/XUNTIAN/workspace/tournament/midline19/bars.parquet')
calpath=Path('E:/XUNTIAN/workspace/private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day.txt')
trading={x for x in calpath.read_text(encoding='utf-8').splitlines() if '2024-12-01'<=x<='2026-10-31'}
names='全指能源 全指材料 全指工业 全指可选 全指消费 全指医药 全指金融 全指信息 全指通信 全指公用'.split()
sectors={f'SH{i:06d}':name for i,name in enumerate(names,986)};symbols=['SH000300',*sectors]
df=pd.read_parquet(path,columns=['day','symbol','close','observed_at']);df=df[df.symbol.isin(symbols)&df.day.between('2024-12-01','2026-10-31')]
assert not df.duplicated(['day','symbol']).any()
lookup={(r.day,r.symbol):r for r in df.itertuples(index=False)}
questions=[];answers=[];details=[];missing=[]
for y in [2025,2026]:
 for mo in range(1,(12 if y==2025 else 10)+1):
  month=f'{y}-{mo:02d}';before=date(y,mo,1)-pd.Timedelta(days=1);pm=before.strftime('%Y-%m')
  starts=sorted(x for x in trading if x.startswith(pm));ends=sorted(x for x in trading if x.startswith(month));assert starts and ends
  sd,ed=starts[-1],ends[-1]; metrics={}
  for sym in symbols:
   if (sd,sym) not in lookup or (ed,sym) not in lookup:
    missing.append({'month':month,'symbol':sym,'expected_prev_month_last_trade':sd,'expected_month_last_trade':ed});continue
   a,b=lookup[(sd,sym)],lookup[(ed,sym)];start=Decimal(str(a.close));end=Decimal(str(b.close));assert start>0 and end>0
   rate=Fraction(end)/Fraction(start)-1
   metrics[sym]={'symbol':sym,'name':'沪深300' if sym=='SH000300' else sectors[sym],'previous_day':sd,'day':ed,'previous_close':str(start),'close':str(end),'return_decimal':float(rate),'observed_at_start':str(a.observed_at),'observed_at_end':str(b.observed_at)}
   details.append({'month':month,**metrics[sym]})
  if 'SH000300' in metrics:
   r=metrics['SH000300']; direction='上涨' if Decimal(r['close'])>Decimal(r['previous_close']) else '下跌' if Decimal(r['close'])<Decimal(r['previous_close']) else '持平';qid=month+'-hs300-direction'
   questions.append({'id':qid,'month':month,'question':f'{y}年{mo}月，沪深300指数全月涨跌方向如何？'})
   answers.append({'id':qid,'month':month,'answer':direction,'evidence':r,'source':str(path),'public_source':f'https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.000300&klt=101&fqt=0&beg={sd.replace("-","")}&end={ed.replace("-","")}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57'})
  if all(s in metrics for s in sectors):
   rates={s:Fraction(Decimal(metrics[s]['close']))/Fraction(Decimal(metrics[s]['previous_close']))-1 for s in sectors}
   for kind,select,word in [('industry-best',max,'表现最强'),('industry-worst',min,'表现最弱')]:
    extreme=select(rates.values()); winners=sorted(s for s,v in rates.items() if v==extreme);qid=month+'-'+kind
    questions.append({'id':qid,'month':month,'question':f'{y}年{mo}月，中证全指十个一级行业指数中，按月末收盘较上月末收盘的涨跌幅计算，{word}的是哪个行业？如有并列请全部列出。'})
    answers.append({'id':qid,'month':month,'answer':[sectors[s] for s in winners],'evidence':[metrics[s] for s in winners],'source':str(path),'public_sources':[f'https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.{s[2:]}&klt=101&fqt=0&beg={sd.replace("-","")}&end={ed.replace("-","")}&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57' for s in winners],'tie_rule':'按收盘点位的精确比例相等判定并列，不按显示舍入判定'})
for name,records in [('numeric-questions.jsonl',questions),('numeric-answers.jsonl',answers)]:
 with (out/name).open('w',encoding='utf-8',newline='\n') as f:
  for x in records:f.write(json.dumps(x,ensure_ascii=False,separators=(',',':'))+'\n')
with (out/'monthly-index-details.csv').open('w',encoding='utf-8',newline='') as f:
 w=csv.DictWriter(f,fieldnames=['month','symbol','name','previous_day','day','previous_close','close','return_decimal','observed_at_start','observed_at_end'],lineterminator='\n');w.writeheader();w.writerows(details)
(out/'numeric-coverage.json').write_text(json.dumps({'months':22,'questions':len(questions),'answers':len(answers),'symbol_month_details':len(details),'missing_month_end_values':missing,'calendar':str(calpath),'local_price_source':str(path),'name_mapping':'E:/XUNTIAN/workspace/tournament/long_inputs.py::INDEX','return_definition':'月末收盘 / 上月末收盘 - 1；并列按点位精确比例比较','no_lookahead':'historical observed_at is retrieval time, not point-in-time archive'},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print('months',22,'questions',len(questions),'answers',len(answers),'details',len(details),'missing',len(missing))
