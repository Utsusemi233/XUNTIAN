"""AKShare 东方财富概念快照、日线；逐板块落盘后可接续。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import argparse
import json
import time

import akshare as ak
import pandas as pd
import requests
from data_pipeline import HERE, TZ, read, write, trading_calendar, closed_days

OUT=HERE/'data/concepts'
ALIASES={
    '应用':['AI应用','人工智能','AIGC概念'], '云':['云计算'], '机器人':['机器人概念','人形机器人'],
    '光':['CPO概念','光通信模块','光纤概念'], 'PCB':['PCB概念','PCB'], 'PTFE':['氟化工概念','PVDF概念'],
    '液冷':['液冷服务器','液冷概念'], '传媒':['文化传媒','短剧互动游戏','影视概念','IP经济'],
    '医药':['创新药','生物医药','CRO概念','CRO'], '九阳抱团':[],
}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--limit',type=int)
    args=parser.parse_args()
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/'history').mkdir(exist_ok=True)
    (OUT/'members').mkdir(exist_ok=True)
    # Keep every network request bounded, including AKShare's pagination helper.
    original=requests.sessions.Session.request
    def bounded(self,method,url,**kwargs):
        kwargs.setdefault('timeout',12)
        return original(self,method,url,**kwargs)
    requests.sessions.Session.request=bounded
    today=datetime.now(TZ).date().isoformat()
    target=closed_days(trading_calendar())[-1]
    prior=read(OUT/'coverage.json') if (OUT/'coverage.json').exists() else {}
    listing=OUT/'boards.parquet'
    if listing.exists() and prior.get('list_snapshot_date',prior.get('snapshot_date'))==today:
        boards=pd.read_parquet(listing)
    else:
        try:
            boards=ak.stock_board_concept_name_em()
            boards.to_parquet(listing,index=False)
        except Exception as e:
            write(OUT/'coverage.json',dict(status='list_failed',error_type=type(e).__name__,rows=0))
            print(json.dumps(dict(status='list_failed',error_type=type(e).__name__)),flush=True)
            return
    mapping={}
    for name,candidates in ALIASES.items():
        matched=boards.loc[boards['板块名称'].isin(candidates),['板块名称','板块代码']]
        mapping[name]=dict(boards=matched.to_dict('records'),
                           interpretation='动态抱团，按J当日提及个股另行识别' if name=='九阳抱团' else '题材近似映射；PTFE使用氟材料上位板块' if name=='PTFE' else '按概念名称匹配')
    write(OUT/'j_aliases.json',mapping)
    def fetch(row):
        code,name=row['板块代码'],row['板块名称']
        errors=[]
        hp=OUT/'history'/f'{code}.parquet'
        old=pd.read_parquet(hp) if hp.exists() else None
        last=str(old.date.max()) if old is not None and len(old) else ''
        if last<target:
            try:
                start=(pd.Timestamp(last)+pd.Timedelta(days=1)).strftime('%Y%m%d') if last else '20200701'
                df=ak.stock_board_concept_hist_em(symbol=code,start_date=start,end_date=target.replace('-',''))
                df=df.rename(columns={'日期':'date','涨跌幅':'change_pct','开盘':'open','收盘':'close','最高':'high','最低':'low'})
                df['date']=df.date.astype(str)
                df['code']=code;df['name']=name
                if old is not None:
                    df=pd.concat([old,df],ignore_index=True).drop_duplicates('date',keep='last').sort_values('date')
                df.to_parquet(hp,index=False)
            except Exception as e:
                errors.append(dict(kind='history',error_type=type(e).__name__))
        mp=OUT/'members'/f'{code}.parquet'
        if not mp.exists():
            try:
                df=ak.stock_board_concept_cons_em(symbol=code)
                df['snapshot_date']=today;df['board_code']=code;df['membership_lookahead']=True
                df.to_parquet(mp,index=False)
            except Exception as e:
                errors.append(dict(kind='members',error_type=type(e).__name__))
        time.sleep(.2)
        return dict(code=code,name=name,errors=errors)
    records=boards.to_dict('records')
    if args.limit:
        records=records[:args.limit]
    errors=[]
    with ThreadPoolExecutor(max_workers=3) as pool:
        for n,future in enumerate(as_completed([pool.submit(fetch,r) for r in records]),1):
            r=future.result()
            if r['errors']:
                errors.append(r)
            if n%25==0 or n==len(records):
                print(json.dumps(dict(completed=n,total=len(records),failed_boards=len(errors))),flush=True)
    files=sorted((OUT/'history').glob('*.parquet'))
    df=pd.concat([pd.read_parquet(p) for p in files],ignore_index=True) if files else pd.DataFrame()
    if len(df):
        df.to_parquet(OUT/'history.parquet',index=False)
    write(OUT/'coverage.json',dict(status='completed' if not errors else 'partial',boards=len(boards),
          history_boards=len(files),history_rows=len(df),member_boards=len(list((OUT/'members').glob('*.parquet'))),
          snapshot_date=prior.get('snapshot_date',today),list_snapshot_date=today,membership_lookahead=True,errors=errors,
          source='https://github.com/akfamily/akshare/blob/main/akshare/stock/board/stock_board_concept_em.py'))


if __name__=='__main__':
    main()
