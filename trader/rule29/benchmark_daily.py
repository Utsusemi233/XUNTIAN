"""Read-only small-cap benchmark source; cached raw provider response retained."""
from pathlib import Path
from datetime import datetime
import json,sys,time,socket
if sys.platform=='win32':
    import platform
    platform._wmi=None
import pandas as pd
from observation import atomic_json
from model_six_sources import DAILY


def collect(root,symbol='SH512100'):
    import baostock as bs
    root=Path(root);root.mkdir(parents=True,exist_ok=True);raw=root/(symbol+'-raw.json')
    if raw.exists():r=json.loads(raw.read_text('utf8'))
    else:
        socket.setdefaulttimeout(25);attempts=[]
        for attempt in range(5):
            rows=[]
            try:
                login=bs.login()
                if login.error_code!='0':raise RuntimeError('login '+login.error_code+' '+login.error_msg)
                q=bs.query_history_k_data_plus(symbol[:2].lower()+'.'+symbol[2:],'date,code,close,preclose,volume,amount,pctChg',start_date='2025-12-31',end_date='2026-11-06',frequency='d',adjustflag='3')
                while q.error_code=='0' and q.next():rows.append(q.get_row_data())
                if q.error_code!='0' or not rows:raise RuntimeError('query '+q.error_code+' '+q.error_msg+' rows='+str(len(rows)))
                r=dict(provider='BaoStock',symbol=symbol,fields=q.fields,rows=rows,received_at=datetime.now().astimezone().isoformat(),adjustflag='3',attempts=attempts);atomic_json(raw,r);break
            except Exception as exc:
                attempts.append(dict(at=datetime.now().astimezone().isoformat(),error=repr(exc)));atomic_json(root/(symbol+'-source-errors.json'),dict(attempts=attempts))
                if attempt==4:raise
                time.sleep(2**(attempt+1))
            finally:
                try:bs.logout()
                except Exception:pass
    f=pd.DataFrame(r['rows'],columns=r['fields']).rename(columns={'date':'day','preclose':'prev_close'})
    for c in ('close','prev_close','volume','amount','pctChg'):f[c]=pd.to_numeric(f[c],errors='coerce')
    f['symbol']=symbol;f=f.sort_values('day');expected=pd.read_parquet(DAILY);days=set(expected.loc[expected.symbol.eq('SH510300')&expected.day.between('2026-01-05','2026-11-06'),'day'])
    missing=sorted(days-set(f.loc[f.close.gt(0)&f.prev_close.gt(0),'day']))
    if f.day.duplicated().any() or missing:raise ValueError('Benchmark incomplete; no fabricated return: '+str(missing))
    f.to_parquet(root/(symbol+'.parquet'),index=False)
    result=dict(symbol=symbol,covered_sessions=len(days),missing=missing,source=str(raw),scope='同期未复权收盘价格收益；与510300同口径，非含分红总回报或实际交易净收益')
    atomic_json(root/(symbol+'-coverage.json'),result);return result


if __name__=='__main__':print(json.dumps(collect(Path(__file__).resolve().parent/'daily_exam_v2/model-v31-supervision-supp11/benchmarks'),ensure_ascii=False))
