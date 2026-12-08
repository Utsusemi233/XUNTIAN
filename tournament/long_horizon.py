"""#11-III historical questions. No database or schedule writes. Run with Qlib's Python."""
from collections import defaultdict
import json

import numpy as np
import pandas as pd

from long_inputs import DATA, INDEX, PROVIDER, RESEARCH, WORK, fundamentals, membership, sector_snapshots

START, END = "2020-08-03", "2026-10-30"
HORIZONS = (20, 60)
RULES = ("rule-quality","rule-value","rule-trend")
FEE = .002


def size_peers(cap, known, targets, symbols):
    """Nearest log-cap 50, from the whole known A-share cross section, fixed at issue."""
    ids = np.flatnonzero(known)
    pool = ids[np.lexsort((symbols[ids],cap[ids]))]
    if not len(targets):
        return np.empty((0,50),int)
    if len(pool) < 51:
        raise ValueError("fewer than 50 available peers")
    ranks = np.empty(len(cap),int)
    ranks[pool] = np.arange(len(pool))
    offset = np.arange(-50,51)
    pos = ranks[targets,None] + offset
    valid = (pos >= 0) & (pos < len(pool)) & (offset != 0)
    candidate = pool[np.clip(pos,0,len(pool)-1)]
    distance = np.where(valid, np.abs(np.log(cap[candidate].astype(float) / cap[targets,None])), np.inf)
    order = np.lexsort((candidate,distance),axis=1)[:,:50]  # input columns are in symbol order
    return np.take_along_axis(candidate,order,axis=1)


def buckets(values):
    """Low/middle/high cross-sectional thirds. A missing signal uses the base rate."""
    result = np.full(len(values),-1,dtype="i1")
    mask = np.isfinite(values)
    if mask.sum() >= 3:
        cuts = np.quantile(values[mask],[1/3,2/3])
        result[mask] = np.searchsorted(cuts,values[mask])
    return result


def signal_buckets(pe, pb, known, stocks, industry, trend, index_trend):
    with np.errstate(divide="ignore",invalid="ignore"):
        value = np.where((pe>0) & known,1/pe,np.nan)
        quality = np.where((pb>0) & np.isfinite(value),pb*value,np.nan)
    def sector_medians(v):
        return np.array([np.median(v[mask]) if mask.sum()>=3 else np.nan
                         for i in range(len(INDEX)) for mask in [(industry==i)&known&np.isfinite(v)]])
    stock = np.column_stack([buckets(v[stocks]) for v in (quality,value,trend)])
    sector = np.column_stack([buckets(v) for v in (sector_medians(quality),sector_medians(value),index_trend)])
    return stock, sector


def stock_returns(opening, upper, closing, ids, peers):
    # A blocked peer's original weight stays in cash. Missing quotes never replace peers.
    valid = np.isfinite(opening) & (opening > 0) & np.isfinite(upper) & (upper > 0)
    blocked = valid & ((opening >= upper) | np.isclose(opening,upper,rtol=1e-7,atol=1e-9))
    purchased = valid & ~blocked & np.isfinite(closing) & (closing > 0)
    net = np.full(len(opening),np.nan)
    net[blocked] = 0
    net[purchased] = closing[purchased].astype(float) / opening[purchased] - 1 - FEE
    benchmark = net[peers].mean(axis=1)
    excess = np.where(purchased[ids],net[ids]-benchmark,np.nan)
    return excess, blocked[ids]


class History:
    def __init__(self):
        self.n = 0
        self.wins = 0
        self.cell = np.zeros((3,3,2),dtype=np.int64)

    def observe(self, signals, outcomes):
        ok = np.isfinite(outcomes)
        y = outcomes[ok]
        self.n += len(y)
        self.wins += int(y.sum())
        for i, signal in enumerate(signals.T):
            x = signal[ok]
            use = x >= 0
            self.cell[i,:,0] += np.bincount(x[use],minlength=3)
            self.cell[i,:,1] += np.bincount(x[use],weights=y[use],minlength=3).astype(int)

    def predict(self, signals):
        base = (self.wins+1)/(self.n+2)
        pred = np.full((len(signals),4),base)
        for i, signal in enumerate(signals.T):
            use = signal >= 0
            n, wins = self.cell[i,signal[use]].T
            pred[use,i+1] = (wins + 20*base)/(n+20)
        return np.clip(pred,.02,.98)


def summarize(source):
    cols = ["day","resolve_date","template","outcome","baseline",*RULES]
    frame = pd.read_parquet(source,columns=cols).dropna(subset=["outcome"])
    for name in ["baseline",*RULES]:
        frame[name] = (frame[name]-frame.outcome)**2
    results = []
    for scope, cut in [("full",""),("last40",sorted(frame.resolve_date.unique())[-40])]:
        for template,g in frame.loc[frame.resolve_date.ge(cut)].groupby("template",observed=True):
            monthly = g.groupby(g.resolve_date.str[:7])[[ "baseline", *RULES]].sum()
            losses = monthly.sum()
            # Preserve all cross-section observations and all days in a sampled month.
            rng = np.random.default_rng(1105)
            idx = rng.integers(len(monthly),size=(2000,len(monthly)))
            draws = monthly.to_numpy()[idx].sum(axis=1)
            for i,name in enumerate(RULES,1):
                ci = np.quantile(1-draws[:,i]/draws[:,0],[.025,.975]) if len(monthly)>=3 else [np.nan]*2
                results.append(dict(scope=scope,template=template,rule=name,n=len(g),months=len(monthly),
                                    skill=1-losses[name]/losses["baseline"],low=ci[0],high=ci[1]))
    return pd.DataFrame(results)


def replay():
    import pyarrow as pa
    import pyarrow.parquet as pq
    archive = np.load(WORK / "handoff/claude/daily_ohlc.npz")
    days, symbols = archive["days"], archive["symbols"]
    if not np.all(symbols[:-1] < symbols[1:]):
        raise ValueError("symbol ordering required for deterministic ties")
    opening, close, upper, volume = (archive[k] for k in ("open","close","upper","volume"))
    caps = np.load(RESEARCH / "grid/inputs/total_mv.npz")
    cap = pd.DataFrame(caps["total_mv"],index=caps["dates"],columns=caps["symbols"]).reindex(
        index=days,columns=symbols).to_numpy()
    pe, pb = fundamentals(days,symbols)
    members = membership(days,symbols)
    snapshots = sector_snapshots(symbols)
    sector_dates = np.array(sorted(snapshots))
    bars = pd.read_csv(DATA / "index_daily.csv")
    idx_symbols = np.array([*INDEX,"SH000300"])
    idx_open, idx_close = (bars.pivot(index="day",columns="symbol",values=f).reindex(
        index=days,columns=idx_symbols).to_numpy() for f in ("open","close"))
    histories = defaultdict(History)
    path = DATA / "long_replay.parquet"
    w = None
    counts = defaultdict(int)
    queue = defaultdict(list)
    buffers = []
    first, last = days.searchsorted(START), days.searchsorted(END,side="right")-1
    calendar = (PROVIDER/"calendars/day_future.txt").read_text().splitlines()
    pos = {day:i for i,day in enumerate(calendar)}
    try:
        for t in range(first,last+1):
            for key,signals,y in queue.pop(t,[]):
                histories[key].observe(signals,y)
            known = np.isfinite(cap[t]) & (cap[t]>0) & np.isfinite(close[t]) & (close[t]>0) & (volume[t]>0)
            stocks = np.flatnonzero(members[t] & known)
            peers = size_peers(cap[t],known,stocks,symbols)
            with np.errstate(divide="ignore",invalid="ignore"):
                trend = close[t]/close[t-20]-1
                idx_trend = (idx_close[t]/idx_close[t-20]-1)[:-1]
            industry = snapshots[sector_dates[sector_dates.searchsorted(days[t],side="right")-1]]
            stock_sig,sector_sig = signal_buckets(pe[t],pb[t],known,stocks,industry,trend,idx_trend)
            for h in HORIZONS:
                for family,subject,signals,base_t in [
                    ("sector",idx_symbols[:-1],sector_sig,"index_beats_hs300"),
                    ("stock",symbols[stocks],stock_sig,"beats_size50")]:
                    template = f"{base_t}_{h}d"
                    pred = histories[template].predict(signals)
                    excess = np.full(len(subject),np.nan)
                    status = np.full(len(subject),"open",dtype=object)
                    if t+h<=last:
                        if family=="stock":
                            excess, blocked = stock_returns(opening[t+1],upper[t+1],close[t+h],stocks,peers)
                        else:
                            rets = idx_close[t+h]/idx_open[t+1]-1-FEE
                            excess, blocked = rets[:-1]-rets[-1], np.zeros(len(subject),bool)
                        status[:] = "missing_quote"
                        status[blocked] = "void"
                        status[np.isfinite(excess)] = "resolved"
                    outcome = np.where(np.isfinite(excess),(excess>0).astype(float),np.nan)
                    if t+h+1 <= last:
                        queue[t+h+1].append((template,signals,outcome))
                    for label,n in zip(*np.unique(status,return_counts=True)):
                        counts[template,label] += int(n)
                    df = pd.DataFrame(dict(day=str(days[t]),family=family,template=template,subject=subject,
                        horizon_days=h,resolve_date=calendar[pos[days[t]]+h],
                        status=status,excess=excess,outcome=outcome))
                    for i,k in enumerate(["baseline",*RULES]):
                        df[k] = pred[:,i]
                    for i,k in enumerate(RULES):
                        df[k+"_bin"] = signals[:,i]
                    buffers.append(df)
            if (t-first+1)%25==0 or t==last:
                table = pa.Table.from_pandas(pd.concat(buffers,ignore_index=True),preserve_index=False)
                if w is None:
                    w = pq.ParquetWriter(path.with_suffix(".tmp"),table.schema,compression="zstd")
                w.write_table(table)
                buffers.clear()
    finally:
        if w:
            w.close()
    path.with_suffix(".tmp").replace(path)
    data = summarize(path)
    data.to_csv(DATA / "long_scores.csv",index=False)
    pd.DataFrame([(t,s,n) for (t,s),n in counts.items()],columns=["template","status","n"]).to_csv(
        DATA / "long_counts.csv",index=False)
    print(data.loc[data.scope=="full"].round(5).to_string(index=False),flush=True)


if __name__ == "__main__":
    replay()
