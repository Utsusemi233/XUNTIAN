"""Importable #11-III drafts, three probabilities and settlement. No publishing side effects."""
from bisect import bisect_left
from collections import defaultdict

import numpy as np

from event_questions import _frame
from long_horizon import FEE, HORIZONS, RULES, History, signal_buckets, size_peers, stock_returns
from long_inputs import CSRC_TO_INDEX, DATA, INDEX


def history_before(day):
    """Load mature replay cells once for a publication. Append later mature live rows via History.observe."""
    import pyarrow.dataset as ds
    bins = [r+"_bin" for r in RULES]
    table = ds.dataset(DATA/"long_replay.parquet")
    filt = (ds.field("status")=="resolved") & (ds.field("resolve_date")<day)
    result = defaultdict(History)
    for batch in table.to_batches(columns=["template","outcome",*bins],filter=filt):
        for template,rows in batch.to_pandas().groupby("template"):
            result[template].observe(rows[bins].to_numpy(),rows.outcome.to_numpy())
    return result


def generate_long(day, market, members, membership_day, index_closes, daily_valuation, histories):
    """Yield (tournament draft, probabilities) using issue-day data only.
    members: CSI300∪CSI500 as of day (no stale snapshot); index_closes: dates × symbols.
    daily_valuation: MultiIndex(day,symbol), columns pe_ttm, pb; missing observations get baseline.
    """
    pos = bisect_left(market.calendar,day)
    if pos < 20 or pos>=len(market.calendar) or market.calendar[pos]!=day:
        raise ValueError("missing signal session or 20-day history")
    frame = market.frame(day).sort_index()
    ids = frame.index.to_numpy(dtype=str)
    cap = frame.cap_yi.to_numpy(dtype=float)
    known = (cap>0) & np.isfinite(cap) & (frame.close.to_numpy()>0) & (frame.volume.to_numpy()>0)
    current_members = set(members) if membership_day==day else set()
    stocks = np.flatnonzero(known & np.isin(ids,list(current_members))) if known.sum()>=51 else np.array([],int)
    peers = size_peers(cap,known,stocks,ids)
    prior = market.calendar[pos-20]
    trend = (frame.close / market.frame(prior).close.reindex(ids) - 1).to_numpy()
    px = index_closes.reindex(index=[prior,day],columns=list(INDEX))
    index_trend = (px.iloc[1]/px.iloc[0]-1).to_numpy()
    map_id = {s:i for i,s in enumerate(INDEX)}
    industry = np.array([map_id.get(CSRC_TO_INDEX.get(str(v)[:3]),-1) for v in frame.industry])
    val = daily_valuation.reindex([(day,s) for s in ids])
    stock_sig, sector_sig = signal_buckets(val.pe_ttm.to_numpy(),val.pb.to_numpy(),known,stocks,
                                           industry,trend,index_trend)
    for h in HORIZONS:
        if pos+h>=len(market.calendar):
            continue
        for family, subjects, sig, tag in [("sector",list(INDEX),sector_sig,"index_beats_hs300"),
                                          ("stock",ids[stocks],stock_sig,"beats_size50")]:
            template = f"{tag}_{h}d"
            forecast = histories[template].predict(sig)
            for i,subject in enumerate(subjects):
                subject = str(subject)
                rule = dict(_long_question=True,metric=tag,subject=subject,signal_day=day,horizon=h,
                            entry_day=market.calendar[pos+1],resolve_day=market.calendar[pos+h],fee=FEE)
                if family=="stock":
                    rule["peer_symbols"] = ids[peers[i]].tolist()
                name = INDEX.get(subject,subject)
                benchmark = "沪深300" if family=="sector" else "当日同市值50股等权组合"
                draft = dict(family=family,template=template,subject=subject,horizon=h,rule=rule,
                             features={k+"_bin":int(sig[i,j]) for j,k in enumerate(RULES)},
                             text=f"{name}从下个交易日开盘至第{h}个交易日收盘能否跑赢{benchmark}？")
                yield draft,dict(zip(("baseline",*RULES),forecast[i].tolist()))


def resolve_long(market, day, rule, index_bars):
    """index_bars: (day,symbol) indexed DataFrame of actual open and close."""
    if day<rule["resolve_day"]:
        return "pending"
    t0,t1 = rule["entry_day"],rule["resolve_day"]
    subject = rule["subject"]
    if rule["metric"]=="index_beats_hs300":
        names = [subject,"SH000300"]
        a = index_bars.reindex([(t0,s) for s in names]).open.to_numpy()
        b = index_bars.reindex([(t1,s) for s in names]).close.to_numpy()
        if not np.all(np.isfinite(a) & np.isfinite(b) & (a>0) & (b>0)):
            return "pending"
        r = b/a-1-FEE
        return int(r[0]>r[1])
    if rule["metric"]!="beats_size50":
        raise ValueError(rule["metric"])
    peers = rule["peer_symbols"]
    if len(set(peers))!=50 or len(peers)!=50 or subject in peers:
        return "void"
    a,b = _frame(market,t0),_frame(market,t1)
    if a is None or b is None:
        return "pending"
    names = [subject,*peers]
    entry, exit_ = a.reindex(names),b.reindex(names)
    value, blocked = stock_returns(entry.open.to_numpy(),entry.upper.to_numpy(),exit_.close.to_numpy(),
                                   np.array([0]),np.arange(1,51)[None,:])
    if blocked[0]:
        return "void"
    return int(value[0]>0) if np.isfinite(value[0]) else "pending"
