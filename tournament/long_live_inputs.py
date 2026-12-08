"""P1 long-horizon input adapter. Returns data only; never creates or publishes a question."""
import io
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from long_inputs import DATA, INDEX

LOG = logging.getLogger(__name__)
LOCAL = DATA / "live_inputs"
CN = timezone(timedelta(hours=8))
INDEX_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
CONS_URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons"
QUOTE_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
PRICES = [*INDEX,"SH000300"]


def _constituents(day):
    cache = LOCAL / f"members-{day}.json"
    if cache.exists():
        payload = json.loads(cache.read_bytes())
        return set(payload["members"]), payload["day"]
    try:
        try:
            import xlrd
        except ImportError:
            # Pure-Python legacy XLS reader shared by the two local Python runtimes.
            path = Path("E:/Xuntian-Compute/cache/tournament-p1-public/python-libs")
            if str(path) not in sys.path:
                sys.path.append(str(path))
            import xlrd
        def one(pair):
            code, n = pair
            r = requests.get(f"{CONS_URL}/{code}cons.xls",timeout=(4,10))
            r.raise_for_status()
            sheet = xlrd.open_workbook(file_contents=r.content).sheet_by_index(0)
            rows = [sheet.row_values(i) for i in range(1,sheet.nrows)]
            if len(rows)!=n or any(str(v[0])!=day.replace("-","") or str(v[1])!=code for v in rows):
                return set()
            exchanges = {"上海证券交易所":"SH","深圳证券交易所":"SZ"}
            return {exchanges[v[7]]+str(v[4]).zfill(6) for v in rows}
        with ThreadPoolExecutor(max_workers=2) as pool:
            hs,zz = pool.map(one,[("000300",300),("000905",500)])
    except (requests.RequestException,ImportError,ValueError,KeyError,IndexError) as exc:
        LOG.warning("当日中证成分不可用 %s: %s",day,exc)
        return set(),None
    except xlrd.XLRDError as exc:
        LOG.warning("中证成分文件无法读取 %s: %s",day,exc)
        return set(),None
    merged = hs|zz
    if len(hs)!=300 or len(zz)!=500 or len(merged)!=800:
        return set(),None
    cache.write_text(json.dumps(dict(day=day,members=sorted(merged))),encoding="utf8")
    return merged,day


def load_index_bars(day):
    """Actual ten sector index + CSI300 opens and closes, MultiIndex (day,symbol), through day."""
    day = pd.Timestamp(day).date().isoformat()
    now = datetime.now(CN)
    limit = (now.date() if now.hour>=15 else now.date()-timedelta(days=1)).isoformat()
    day = min(day,limit)
    LOCAL.mkdir(parents=True,exist_ok=True)
    base = pd.read_csv(DATA/"index_daily.csv")
    base = base[base.symbol.isin(PRICES) & base.day.le(day)].copy()
    cache = LOCAL/"index_bars.csv"
    cached = pd.read_csv(cache) if cache.exists() else base.iloc[:0].copy()
    loaded = pd.concat([base,cached[cached.day.le(day)]],ignore_index=True)
    last = loaded.groupby("symbol").day.max().to_dict()

    def fetch(symbol):
        first = pd.Timestamp(last.get(symbol,"2019-12-31"))+pd.Timedelta(days=1)
        new_rows = []
        if first.date().isoformat()>day:
            return []
        for year in range(first.year,int(day[:4])+1):
            lo,hi = max(first.date().isoformat(),f"{year}-01-01"),min(day,f"{year}-12-31")
            try:
                raw = requests.get(INDEX_URL,params=dict(indexCode=symbol[2:],startDate=lo.replace("-",""),
                                   endDate=hi.replace("-","")),timeout=(4,10))
                raw.raise_for_status()
                for r in raw.json()["data"]:
                    date = pd.Timestamp(r["tradeDate"]).date().isoformat()
                    o,c = float(r["open"]),float(r["close"])
                    if r["indexCode"]==symbol[2:] and lo<=date<=hi and o>0 and c>0:
                        new_rows.append((date,symbol,float(o),float(c)))
            except (requests.RequestException,ValueError,KeyError,TypeError) as exc:
                LOG.warning("指数日线缺失 %s %s至%s: %s",symbol,lo,hi,exc)
        return new_rows
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = [row for part in pool.map(fetch,PRICES) for row in part]
    if rows:
        fresh = pd.DataFrame(rows,columns=["day","symbol","open","close"])
        pd.concat([cached,fresh],ignore_index=True).drop_duplicates(["day","symbol"],keep="last").to_csv(cache,index=False)
        loaded = pd.concat([loaded,fresh],ignore_index=True)
    return loaded.drop_duplicates(["day","symbol"],keep="last").set_index(["day","symbol"]).sort_index()


def _valuation(day, ids):
    cache = LOCAL / f"valuation-{day}.csv"
    if cache.exists():
        rows = pd.read_csv(cache).set_index("symbol").reindex(ids)
    else:
        rows = pd.DataFrame(index=pd.Index(ids,name="symbol"),columns=["pe_ttm","pb"],dtype=float)
    if day==datetime.now(CN).date().isoformat():
        missing = rows.index[rows.isna().all(axis=1)].tolist()
        def fetch(batch):
            lookup = {("1" if s.startswith("SH") else "0",s[2:]):s for s in batch}
            params = dict(fltt=2,invt=2,fields="f12,f13,f23,f115,f124",
                          secids=",".join(".".join(k) for k in lookup))
            found = []
            try:
                r = requests.get(QUOTE_URL,params=params,timeout=(4,10))
                r.raise_for_status()
                packet = (r.json().get("data") or {}).get("diff",[])
                for v in (packet.values() if isinstance(packet,dict) else packet):
                    key = (str(v.get("f13")),v.get("f12"))
                    ts = pd.to_numeric(v.get("f124"),errors="coerce")
                    if key not in lookup or not pd.notna(ts):
                        continue
                    stamp = datetime.fromtimestamp(ts,CN)
                    if stamp.date().isoformat()!=day or stamp.hour<15:
                        continue
                    found.append((lookup[key],v.get("f115"),v.get("f23")))
            except (requests.RequestException,ValueError,TypeError) as exc:
                LOG.warning("日估值缺失 %s %s: %s",day,batch[0],exc)
            return found
        with ThreadPoolExecutor(max_workers=4) as pool:
            parts = pool.map(fetch,[missing[i:i+80] for i in range(0,len(missing),80)])
            records = [r for part in parts for r in part]
        if records:
            new = pd.DataFrame(records,columns=["symbol","pe_ttm","pb"]).set_index("symbol").apply(pd.to_numeric,errors="coerce")
            new = new.replace([0,np.inf,-np.inf],np.nan)
            rows.update(new)
            rows.dropna(how="all").to_csv(cache)
    rows["day"] = day
    return rows.reset_index().set_index(["day","symbol"])[["pe_ttm","pb"]]


def get_live_inputs(day, market):
    """Return (members, membership_day, index_closes, daily_valuation). Missing quotes stay missing."""
    day = pd.Timestamp(day).date().isoformat()
    if not market.ready(day):
        raise ValueError(f"{day} 收盘输入未到")
    LOCAL.mkdir(parents=True,exist_ok=True)
    names, effective = _constituents(day)
    bars = load_index_bars(day)
    closes = bars.close.unstack("symbol").reindex(columns=PRICES)
    ids = sorted(market.frame(day).index.astype(str))
    return names,effective,closes,_valuation(day,ids)
