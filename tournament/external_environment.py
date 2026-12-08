"""Free, release-day-aligned external inputs for #11-II; no writes to the shared table."""
import calendar
import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from long_inputs import DATA, WORK

CACHE = Path("E:/Xuntian-Compute/cache/tournament-p1-public")
CUTOFF = "2026-10-30"
YEARS = range(2020,2027)
MONTHS = [m for m in pd.period_range("2020-06","2026-10",freq="M")]


def fetch(key, url, params=None, kind=None, headers=None):
    CACHE.mkdir(parents=True,exist_ok=True)
    p = CACHE / key
    if p.exists():
        return p.read_bytes()
    r = requests.get(url,params=params,headers=headers,timeout=(5,20))
    r.raise_for_status()
    raw = r.content
    if kind=="zip" and not zipfile.is_zipfile(io.BytesIO(raw)):
        raise ValueError(f"{key}: source returned no archive")
    if kind=="json":
        r.json()
    p.write_bytes(raw)
    return raw


def batches(fn, jobs):
    out = []
    def one(job):
        try:
            return fn(job)
        except (requests.RequestException,ValueError,KeyError,TypeError) as exc:
            print(f"missing {fn.__name__} {job}: {str(exc)[:120]}",flush=True)
            return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for rows in pool.map(one,jobs):
            out.extend(rows)
    return out


def bond(year, fetcher=fetch):
    url = "https://yield.chinabond.com.cn/cbweb-mn/yc/downYearBzqx"
    raw = fetcher(f"gov-{year}.xlsx",url,dict(year=year,wrjxCBFlag=0,zblx="txy",ycDefId="2c9081e50a2f9606010a3068cae70001"),"zip")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        rows = []
        for row in sheet.findall(".//{*}row")[1:]:
            vals = ["".join(c.itertext()).strip() for c in row.findall("{*}c")]
            if len(vals)>=4 and float(vals[2])==10:
                rows.append((vals[0].replace("/","-"),float(vals[3])))
        return rows


def fx(month, fetcher=fetch):
    import json
    n = calendar.monthrange(month.year,month.month)[1]
    url = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-ccpr/CcprHisNew"
    params = dict(startDate=f"{month}-01",endDate=f"{month}-{n}",currency="USD/CNY",pageSize=30,pageNum=1)
    data = json.loads(fetcher(f"fix-{month}.json",url,params,"json"))
    if data["data"]["searchlist"] != ["USD/CNY"]:
        raise ValueError("unexpected rate")
    return [(r["date"],float(r["values"][0])) for r in data["records"]]


def futures(month):
    ym = month.strftime("%Y%m")
    url = f"http://www.cffex.com.cn/sj/historysj/{ym}/zip/{ym}.zip"
    z = zipfile.ZipFile(io.BytesIO(fetch(f"cffex-{ym}.zip",url,kind="zip")))
    result = []
    for f in z.namelist():
        if not re.fullmatch(r"\d{8}_1\.csv",f):
            continue
        rows = list(csv.DictReader(z.read(f).decode("gb18030").splitlines()))
        for product in ("IF","IM"):
            chain = sorted((r["合约代码"].strip(),r) for r in rows if re.fullmatch(product+r"\d{4}",r["合约代码"].strip())
                           and float(r["成交量"] or 0)>0)
            if chain:
                code,row = chain[0]
                result.append((f"{f[:4]}-{f[4:6]}-{f[6:8]}",product,code,float(row["今收盘"])))
    return result


def financing(year, fetcher=fetch):
    import json
    url = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    params = dict(reportName="RPTA_WEB_RZRQ_LSSH",columns="DIM_DATE,SCDM,RZYE",
                  filter=f"(DIM_DATE>='{year}-01-01')(DIM_DATE<='{year}-12-31')",
                  pageSize=1000,pageNumber=1,sortColumns="DIM_DATE",sortTypes=-1)
    data = json.loads(fetcher(f"margin-{year}.json",url,params,"json"))["result"]
    rows = list(data["data"])
    for page in range(2,data["pages"]+1):
        params["pageNumber"] = page
        obj = json.loads(fetcher(f"margin-{year}-p{page}.json",url,params,"json"))
        rows.extend(obj["result"]["data"])
    return [(r["DIM_DATE"][:10],r["SCDM"],r["RZYE"]) for r in rows if r["SCDM"] in ("001","007")]


def csi_pe(year, fetcher=fetch):
    import json
    url = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
    data = json.loads(fetcher(f"csi-300-{year}.json",url,
                      dict(indexCode="000300",startDate=f"{year}0101",endDate=f"{year}1231"),"json"))
    return [(pd.to_datetime(r["tradeDate"]),float(r["peg"]),float(r["close"])) for r in data["data"]
            if r.get("indexCode")=="000300" and r.get("peg") and float(r["peg"])>0]


def etf_assets(fetcher=fetch, with_dates=False):
    """Quarter-end NAV in CNY 100m, usable only after that quarter's report publication."""
    data_url = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx"
    raw = fetcher("510300-assets.html",data_url,dict(type="gmbd",mode=0,code="510300"),
                headers={"Referer":"https://fundf10.eastmoney.com/"})
    asset = {}
    for row in re.findall(rb"<tr>(.*?)</tr>",raw,re.S):
        cells = re.findall(rb"<td[^>]*>(.*?)</td>",row,re.S)
        if len(cells)==6 and re.fullmatch(rb"[\d,.]+",cells[4]):
            asset[cells[0].decode("ascii")] = float(cells[4].replace(b",",b""))
    url = "https://api.fund.eastmoney.com/f10/JJGG"
    import json
    reports = json.loads(fetcher("510300-reports.json",url,params=dict(fundCode="510300",pageIndex=1,pageSize=100,type=3),
                           headers={"Referer":"https://fundf10.eastmoney.com/"},kind="json"))["Data"]
    end = ["03-31","06-30","09-30","12-31"]
    result = []
    for item in reports:
        m = re.fullmatch(r"华泰柏瑞沪深300交易型开放式指数证券投资基金(\d{4})年第([1-4一二三四])季度报告",item["TITLE"])
        if not m:
            continue
        q = int(m[2]) if m[2].isascii() else "一二三四".index(m[2])+1
        date = f"{m[1]}-{end[q-1]}"
        if date in asset:
            published=pd.Timestamp(item["PUBLISHDATEDesc"])
            result.append((published+pd.Timedelta(days=1),asset[date],date,published))
    return result if with_dates else pd.Series({r[0]:r[1] for r in result}).sort_index()


def us_data(fetcher=fetch):
    vix = pd.read_csv(io.BytesIO(fetcher("cboe-vix.csv","https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv")))
    sp = pd.read_csv(io.BytesIO(fetcher("fred-sp500.csv","https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500")))
    v = pd.Series(vix.CLOSE.to_numpy(),index=pd.to_datetime(vix.DATE),name="vix_close")
    p = pd.Series(sp.SP500.to_numpy(),index=pd.to_datetime(sp.observation_date),name="sp500_return").dropna().pct_change()
    # Each US closing market price is public by the following Beijing calendar day, even in winter.
    return pd.concat([v,p],axis=1).sort_index().shift(freq="1D")


def main():
    days = pd.to_datetime(np.load(WORK / "handoff/claude/daily_ohlc.npz")["days"])
    days = days[(days >= "2020-07-01") & (days <= CUTOFF)]
    result = pd.DataFrame(index=days)
    bond_rows = batches(bond,YEARS)
    fx_rows = batches(fx,MONTHS)
    def dated(rows):
        s = pd.Series(dict(rows),dtype=float)
        s.index = pd.to_datetime(s.index)
        return s.sort_index()
    bond_end_of_day = dated(bond_rows).reindex(days)
    result["cn10y_pct"] = bond_end_of_day.shift(1)
    result["usdcny_fix"] = dated(fx_rows).reindex(days)
    chart = pd.read_csv(io.BytesIO(fetch("dr007-chart.csv","https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/currency/prr-chrt.csv")),header=None)
    # The middle of the final three series is DR007; all three equal the official DR001/007/014 close snapshot.
    dr = pd.Series(chart.iloc[:,-2].to_numpy(),index=pd.to_datetime(chart.iloc[:,0]))
    result["dr007_pct"] = dr.reindex(days).shift(1)
    aum = etf_assets()
    result["hs300_etf_510300_nav_yi"] = aum.reindex(days,method="ffill",tolerance=pd.Timedelta(days=125))
    pe = pd.DataFrame(batches(csi_pe,YEARS),columns=["day","pe","official_close"]).set_index("day")
    spot = pd.read_csv(DATA / "index_daily.csv").pivot(index="day",columns="symbol",values="close")
    if not pe.empty:
        benchmark = spot.SH000300.copy()
        benchmark.index = pd.to_datetime(benchmark.index)
        pe = pe[~pe.index.duplicated(keep="last")].reindex(days)
        matched = (pe.official_close - benchmark.reindex(days)).abs() <= .02
        # CSI daily 'peg' is the rolling PE (12.61 in the 2026-10-30 official factsheet).
        # Use yesterday's published pair together, including its same-date bond yield.
        result["hs300_equity_bond_spread_pp"] = (100/pe.pe.where(matched)-bond_end_of_day).shift(1)
    u = us_data()
    for k in u:
        s = u[k].dropna()
        result[k] = s.reindex(days,method="ffill",tolerance=pd.Timedelta("5d"))
    balances = pd.DataFrame(batches(financing,YEARS),columns=["day","market","balance"])
    if len(balances):
        m = balances.pivot(index="day",columns="market",values="balance").reindex(columns=["001","007"]).sum(axis=1,min_count=2)
        m.index = pd.to_datetime(m.index)
        result["shsz_margin_change"] = m.reindex(days).pct_change(fill_method=None).shift(1)
    fr = pd.DataFrame(batches(futures,MONTHS),columns=["day","product","contract","future_close"])
    if len(fr):
        for product,underlying in [("IF","SH000300"),("IM","SH000852")]:
            f = fr.loc[fr["product"].eq(product)].set_index("day").future_close
            basis = f/spot[underlying]-1
            basis.index = pd.to_datetime(basis.index)
            # Exchange monthly file carries daily traded closes; use the already public closing price.
            result[product.lower()+"_front_basis"] = basis.reindex(days)
    result = result.loc["2020-08-03":]
    result.dropna(axis=1,how="all",inplace=True)
    result.index = result.index.strftime("%Y-%m-%d")
    result.rename_axis("day").to_parquet(DATA / "external_asof.parquet")
    print(result.count().to_string(),flush=True)


if __name__=="__main__":
    main()
