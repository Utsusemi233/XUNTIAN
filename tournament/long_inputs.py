"""Price-index bars, historical membership and dated fundamentals used by #11."""
import json
import re
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
DATA = HERE / "p1_history"
RESEARCH = WORK / "private/research/market-patterns-20261105"
PROVIDER = Path(json.loads((RESEARCH / "market-cache.json").read_bytes())["provider"])
INDEX = {f"SH{i:06}": name for i, name in enumerate(
    "全指能源 全指材料 全指工业 全指可选 全指消费 全指医药 全指金融 全指信息 全指通信 全指公用".split(), 986)}
# CSRC issuer industry -> signal proxy only. Unassigned and mixed groups stay out.
CSRC = dict(zip(INDEX, [
    "B06 B07 C25", "B08 B09 B10 C22 C26 C28 C29 C30 C31 C32",
    "C33 C34 C35 C37 C38 C40 C43 E47 E48 E49 E50 G53 G54 G55 G56 G57 G58 G59 G60",
    "C17 C18 C19 C21 C24 C36 H61 H62", "A01 A02 A03 A04 A05 C13 C14 C15",
    "C27 Q84", "J66 J67 J68 J69", "C39 I65", "I63", "D44 D45 D46"]))
CSRC_TO_INDEX = {code: index for index, group in CSRC.items() for code in group.split()}


def price_indices(start_year=2020, end_year=2026, through="2026-11-04"):
    """Native index OHLC by session. No return-based choice of sector proxies."""
    path = DATA / "index_daily.csv"
    old = pd.read_csv(path, dtype={"day": str}) if path.exists() else pd.DataFrame()
    names = {**INDEX, "SH000852": "中证1000"}
    jobs = [(s, y) for s in names for y in range(start_year, end_year+1)]
    if not old.empty:
        jobs = [(s, y) for s, y in jobs if old.loc[old.symbol.eq(s), "day"].max() <
                min(f"{y}-12-31", through) or not (old.symbol.eq(s) & old.day.str.startswith(str(y))).any()]

    def fetch(job):
        symbol, year = job
        lo, hi = f"{year}-01-01", min(f"{year}-12-31", through)
        key = symbol.lower()
        url = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
        r = requests.get(url, params={"param": f"{key},day,{lo},{hi},320,qfq"}, timeout=18)
        r.raise_for_status()
        packet = r.json()["data"][key]
        identity = packet["qt"][key]
        if identity[1:3] != [names[symbol], symbol[2:]]:
            raise ValueError((symbol, identity[1:3]))
        return [(d,symbol,float(o),float(c)) for d,o,c,*_ in packet["day"] if lo <= d <= hi]

    with ThreadPoolExecutor(max_workers=5) as pool:
        parts = list(pool.map(fetch, jobs))
    benchmark = json.loads((RESEARCH / "grid/inputs/hs300-daily.json").read_bytes())
    parts.append([(r["session"],"SH000300",r["open"],r["close"]) for r in benchmark if r["session"] <= through])
    fresh = pd.DataFrame([row for part in parts for row in part], columns=["day","symbol","open","close"])
    result = pd.concat([old, fresh], ignore_index=True).drop_duplicates(["day","symbol"], keep="last")
    DATA.mkdir(exist_ok=True)
    result.sort_values(["day","symbol"]).to_csv(path, index=False)
    return result


def fundamentals(days, symbols):
    path = DATA / "daily_valuation.npz"
    if path.exists():
        with np.load(path) as a:
            if np.array_equal(a["days"], days) and np.array_equal(a["symbols"], symbols):
                return a["pe_ttm"], a["pb"]
    calendar = (PROVIDER / "calendars/day.txt").read_text().splitlines()
    calendar_idx = pd.Index(calendar).get_indexer(days)
    cols = {s: i for i, s in enumerate(symbols)}
    out = {f: np.full((len(days),len(cols)), np.nan, np.float32) for f in ("pe_ttm","pb")}
    pattern = re.compile(r"daily_basic/features/([a-z]+\d+)/(pe_ttm|pb)\.day\.bin")
    with tarfile.open(RESEARCH / "inputs/daily_basic_qlib_features.tar.gz","r|gz") as archive:
        for member in archive:
            m = pattern.fullmatch(member.name)
            if not m or m[1].upper() not in cols:
                continue
            vals = np.frombuffer(archive.extractfile(member).read(), dtype="<f4")
            pos = calendar_idx - int(vals[0]) + 1
            use = (pos >= 1) & (pos < len(vals)) & (calendar_idx >= 0)
            out[m[2]][use,cols[m[1].upper()]] = vals[pos[use]]
    DATA.mkdir(exist_ok=True)
    np.savez_compressed(path, days=days, symbols=symbols, **out)
    return out["pe_ttm"], out["pb"]


def membership(days, symbols):
    member = np.zeros((len(days),len(symbols)), dtype=bool)
    lookup = {s:i for i,s in enumerate(symbols)}
    for universe in ("csi300","csi500"):
        for line in (PROVIDER / f"instruments/{universe}.txt").read_text().splitlines():
            symbol, start, end = line.split()
            if symbol in lookup:
                lo, hi = days.searchsorted(start), days.searchsorted(end, side="right")
                member[lo:hi,lookup[symbol]] = True
    return member


def sector_snapshots(symbols):
    lookup = {s:i for i,s in enumerate(symbols)}
    idx = {s:i for i,s in enumerate(INDEX)}
    snapshots = {}
    path = WORK / "handoff/claude/industry_by_date.json"
    for row in json.loads(path.read_bytes())["industry"]:
        day, symbol, code = row["as_of"], row["symbol"], (row["industry"] or "")[:3]
        if day not in snapshots:
            snapshots[day] = np.full(len(symbols), -1, dtype="i1")
        if row.get("vendor_date","") <= day and symbol in lookup and code in CSRC_TO_INDEX:
            snapshots[day][lookup[symbol]] = idx[CSRC_TO_INDEX[code]]
    return snapshots


if __name__ == "__main__":
    bars = price_indices()
    print(bars.groupby("symbol").day.agg(["min","max","size"]).to_string())
