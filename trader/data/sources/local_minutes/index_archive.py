"""Read Owner-supplied index archives without changing their price units."""
from functools import lru_cache
from pathlib import Path
import io,json,zipfile
import pandas as pd

ROOT=Path('D:/ADownload/baidu')
HERE=Path(__file__).resolve().parent
CODES={'000001.SH','000002.SH','000300.SH','000688.SH','399006.SZ','399102.SZ','399107.SZ'}

def _daily(source):
    f=pd.read_csv(source,encoding='utf-8-sig',dtype={'TS指数代码':str,'交易日':str})
    f=f[f['TS指数代码'].isin(CODES)].copy()
    f=f.rename(columns={'开盘点位':'open','最高点位':'high','最低点位':'low','收盘点位':'close','昨日收盘点':'previous_close'})
    f['symbol']=f['TS指数代码'].str[-2:]+f['TS指数代码'].str[:6]
    f['day']=pd.to_datetime(f['交易日'],format='%Y%m%d').dt.strftime('%Y-%m-%d')
    f['amount']=pd.to_numeric(f['成交额（千元）'],errors='coerce')*1000
    return f[['symbol','day','open','high','low','close','previous_close','amount']]

@lru_cache(maxsize=1)
def daily():
    folder=ROOT/'价格指数';files=sorted((folder/'2026').glob('*.csv'))
    archives=[next(folder.glob(str(y)+'*.zip')) for y in (2024,2025)]
    identity=[[str(p),p.stat().st_size,p.stat().st_mtime_ns] for p in archives+files]
    cache=HERE/'index-daily-owner-20261108.parquet';meta=cache.with_suffix('.json')
    if cache.exists() and meta.exists() and json.loads(meta.read_text('utf8'))['inputs']==identity:return pd.read_parquet(cache)
    frames=[]
    for path in archives:
        with zipfile.ZipFile(path) as z:
            members=[n for n in z.namelist() if n.endswith('.csv')]
            if path.name.startswith('2024'):members=members[-32:]
            for member in members:
                with z.open(member) as stream:frames.append(_daily(stream))
    frames.extend(_daily(path) for path in files)
    result=pd.concat(frames,ignore_index=True).sort_values(['symbol','day'])
    if result.duplicated(['symbol','day']).any():raise ValueError('Duplicate index native daily rows')
    result.to_parquet(cache,index=False);meta.write_text(json.dumps(dict(inputs=identity,rows=len(result),price_basis='native_index_points',amount_units='yuan'),ensure_ascii=False,indent=2),'utf8')
    return result

def minutes(symbol,day,interval=1):
    folder=ROOT/'沪深北证价格指数'/(str(interval)+'min')/day[:4]
    files=list(folder.glob('*_'+day.replace('-','')+'@*.csv'))
    if len(files)!=1:return pd.DataFrame()
    code=symbol[2:]+'.'+symbol[:2];f=pd.read_csv(files[0],encoding='utf-8-sig')
    f=f[f['指数代码'].eq(code)].rename(columns={'交易时间':'timestamp','开盘价':'open','最高价':'high','最低价':'low','收盘价':'close','成交量(股)':'volume_shares','成交金额（元）':'amount_yuan'})
    f['timestamp']=pd.to_datetime(f.timestamp).dt.tz_localize('Asia/Shanghai');f['source']=str(files[0]);f['interval_minutes']=interval
    return f.sort_values('timestamp').reset_index(drop=True)
