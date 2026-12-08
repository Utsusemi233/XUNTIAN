"""Native Alpha158 for the #P1 stock, event, market and CSRC-industry questions."""
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import sqlite3

import numpy as np
import pandas as pd

from long_inputs import DATA, HERE, PROVIDER
from promote_alpha158 import extract, init_worker

ROOT = DATA/"lgbm_v1"
STOCK_ADD = ROOT/"stock_extra.parquet"
BASKETS = ROOT/"basket_bars.parquet"
BASKET_ALPHA = ROOT/"basket_alpha.parquet"
RAW = ["open","high","low","close","volume","vwap"]
CURRENT = ["OPEN0","HIGH0","LOW0","VWAP0"]


def prepare_stocks():
    """Use the previous promotion extraction, requesting only the missing (issue-day, stock) pairs."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    ROOT.mkdir(exist_ok=True)
    with sqlite3.connect(f"file:{(HERE/'tournament.sqlite').as_posix()}?mode=ro",uri=True) as db:
        pairs = pd.read_sql_query("""SELECT DISTINCT day,subject FROM questions WHERE mode='replay'
                                  AND family IN ('stock','event') ORDER BY subject,day""",db)
    existing = pd.read_parquet(DATA/"promote_alpha158.parquet",columns=["day","subject"])
    missing = pairs.merge(existing,how="left",indicator=True).query("_merge=='left_only'")
    items = list(missing.groupby("subject").day.agg(list).items())
    jobs = [items[i:i+32] for i in range(0,len(items),32)]
    tmp = STOCK_ADD.with_suffix(".tmp")
    writer = None
    try:
        with ProcessPoolExecutor(max_workers=6,initializer=init_worker) as pool:
            for i,frame in enumerate(pool.map(extract,jobs)):
                if frame.empty:
                    continue
                batch = pa.Table.from_pandas(frame,preserve_index=False)
                if writer is None:
                    writer = pq.ParquetWriter(tmp,batch.schema,compression="zstd")
                writer.write_table(batch)
                if i%40==0:
                    print(f"additional Alpha158 {i+1}/{len(jobs)}",flush=True)
    finally:
        if writer:
            writer.close()
    tmp.replace(STOCK_ADD)


def raw_stocks(frame):
    """Match the actual Qlib provider: normalized price, adjusted lots, normalized VWAP."""
    values = frame.reindex(columns=["open","high","low","close","factor","volume","amount"])
    bar = values[["open","high","low","close"]].copy()
    factor = values.factor.where(values.factor>0)
    shares = values.volume.where(values.volume>0)
    bar["volume"] = shares/(100*factor)
    bar["vwap"] = (values.amount/shares)*factor
    return bar[RAW].replace([np.inf,-np.inf],np.nan)


def basket_bar(day,frame):
    """Daily equal-weight OHLC/VWAP relatives of active names; chain-linked below.
    Volume is actual shares traded. The notional basket high/low averages constituent extremes.
    """
    bar = raw_stocks(frame)
    use = (bar>0).all(axis=1) & frame.prev_close.gt(0)
    fields = ["open","high","low","close","vwap"]
    relatives = bar.loc[use,fields].div(frame.prev_close[use],axis=0)
    relatives["volume"] = frame.loc[use,"volume"]
    relatives["industry"] = frame.loc[use,"industry"]
    group = relatives.groupby("industry")[fields+["volume"]].agg({**dict.fromkeys(fields,"mean"),"volume":"sum"})
    if len(relatives):
        group.loc["market",fields] = relatives[fields].mean()
        group.loc["market","volume"] = relatives.volume.sum()
    group.index.name = "subject"
    group["day"] = day
    return group.reset_index()[["day","subject",*RAW]]


class FrameSource:
    """Qlib raw-field adapter local to the predictor process, indexed by trading session."""
    def __init__(self, frame):
        self.frame = frame.reset_index(drop=True).astype("float32")

    def feature(self, instrument, field, start_index, end_index, freq):
        return self.frame[str(field)[1:]].iloc[max(0,start_index):end_index+1]


def expressions(frame, *, last_only=False):
    from qlib.contrib.data.loader import Alpha158DL
    from qlib.data.cache import H
    from qlib.data.data import ExpressionD, FeatureD
    fields,names = Alpha158DL.get_feature_config()
    original = FeatureD._provider
    FeatureD.register(FrameSource(frame))
    # Each raw frame owns its native expression cache, including on same-day retries.
    H["f"].clear()
    try:
        values = [ExpressionD.get_expression_instance(f).load("p1-frame",0,len(frame)-1,"day") for f in fields]
        result = pd.concat(values,axis=1).reindex(range(len(frame)))
        result.columns = names
        result.index = frame.index
        result = result.replace([np.inf,-np.inf],np.nan)
        valid = (frame[RAW]>0).all(axis=1) & np.isfinite(frame[RAW]).all(axis=1)
        result = result.loc[valid]
        return result.loc[result.index==frame.index[-1]] if last_only else result
    finally:
        FeatureD.register(original)
        H["f"].clear()


def basket_features(raw, days, *, last_only=False):
    parts = []
    for subject, g in raw.groupby("subject"):
        if last_only and days[-1] not in set(g.day):
            continue
        frame = g.set_index("day").reindex(days)[RAW].copy()
        # Equal-weight daily price relatives; each day uses its own dated industry membership.
        cols = ["open","high","low","close","vwap"]
        previous = frame.close.fillna(1).cumprod().shift(1,fill_value=1)
        frame[cols] = frame[cols].mul(previous,axis=0)
        x = expressions(frame,last_only=last_only)
        x.insert(0,"subject",subject)
        x.index.name="day"
        parts.append(x.reset_index())
    return pd.concat(parts,ignore_index=True) if parts else pd.DataFrame(columns=["day","subject"])


def prepare_baskets():
    from market import Market
    market = Market("replay")
    days = [d for d in market.days if d<="2026-10-30"]
    ROOT.mkdir(exist_ok=True)
    if BASKETS.exists():
        raw = pd.read_parquet(BASKETS)
    else:
        rows = [basket_bar(d,market.frame(d)) for d in days]
        raw = pd.concat(rows,ignore_index=True)
        raw.to_parquet(BASKETS,index=False)
    init_worker()
    result = basket_features(raw,days)
    result.to_parquet(BASKET_ALPHA,index=False)
    print(f"market/industry feature rows {len(result)}",flush=True)


def historical_features():
    frames = [pd.read_parquet(p) for p in [DATA/"promote_alpha158.parquet",STOCK_ADD,BASKET_ALPHA]]
    x = pd.concat(frames,ignore_index=True)
    return x.loc[(x[CURRENT]>0).all(axis=1)].set_index(["day","subject"],verify_integrity=True)


def live_features(market,day,stocks,groups):
    """Evaluate the same expressions through the requested close, including the actual bar on that session."""
    init_worker()
    pos = market.calendar.index(day)
    # Alpha158's maximum raw lookback is 60 previous trading sessions.
    days = market.calendar[max(0,pos-60):pos+1]
    if not market.ready(day):
        return pd.DataFrame()
    raw_baskets = pd.read_parquet(BASKETS,filters=[("day",">=",days[0]),("day","<=",day)])
    known = set(raw_baskets.day)
    group_parts = [raw_baskets]
    symbols = sorted(set(stocks))
    stock_parts = []
    for d in days:
        if not market.ready(d):
            continue
        f = market.frame(d)
        if d in market._obs:
            stamps = f.get("source_time",pd.Series("",index=f.index)).astype(str)
            f = f.loc[stamps.str.fullmatch(d.replace("-","")+r"\d{6}") & stamps.str.slice(8,10).ge("15")]
        if d not in known and groups:
            group_parts.append(basket_bar(d,f))
        if symbols:
            b = raw_stocks(f.reindex(symbols))
            b["day"] = d
            stock_parts.append(b.rename_axis("subject").reset_index())
    parts = []
    if groups:
        b = pd.concat(group_parts,ignore_index=True)
        b = b.loc[b.subject.isin(groups)]
        if len(b):
            parts.append(basket_features(b,days,last_only=True))
    if stock_parts:
        for s,b in pd.concat(stock_parts,ignore_index=True).groupby("subject"):
            frame = b.set_index("day").reindex(days)[RAW]
            if not (frame.iloc[-1]>0).all():
                continue
            x = expressions(frame,last_only=True)
            x.insert(0,"subject",s)
            x.index.name="day"
            parts.append(x.reset_index())
    return pd.concat(parts,ignore_index=True).set_index(["day","subject"]) if parts else pd.DataFrame()


if __name__=="__main__":
    import sys
    if sys.argv[1:] == ["stocks"]:
        prepare_stocks()
    elif sys.argv[1:] == ["baskets"]:
        prepare_baskets()
    else:
        raise SystemExit("p1_alpha.py stocks | baskets")
