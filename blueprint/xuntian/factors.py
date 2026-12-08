"""Three predeclared factors; no fitting, mining or missing-price filling."""
from __future__ import annotations

from copy import deepcopy
import math
import statistics

from .market import index_rows, price_problem, timestamp, validate_calendar


FACTOR_CONTRACT = {
    "version": "three-factor-v1",
    "price_basis": "adjusted_research",
    "momentum_20": "C[t]/C[t-20]-1",
    "reversal_5": "-(C[t]/C[t-5]-1)",
    "volatility_20": "sample_std(C[j]/C[j-1]-1, j=t-19..t), ddof=1",
    "directions": {"momentum_20": 1, "reversal_5": 1, "volatility_20": -1},
    "standardization": "population z-score on the common complete eligible cross-section",
    "zero_variance": "z=0 for every member, including a singleton",
    "score": "(z_momentum_20+z_reversal_5-z_volatility_20)/3",
    "missing": "no fill; require every planned session in each window",
}
FACTOR_NAMES = tuple(FACTOR_CONTRACT["directions"])


def compute_factors(snapshot: dict) -> dict:
    """Return raw factors, common-set z-scores and a fixed equal-weight score."""
    days = validate_calendar(snapshot["calendar"])
    end = days.index(snapshot["session"])
    indexed = index_rows(snapshot["rows"], days)
    eligible = {r["symbol"]: r["research_eligible"] for r in snapshot["eligibility"]}
    output = []
    for symbol in snapshot["universe"]:
        raw, problems, all_used = {}, {}, []
        for name, width in (("momentum_20", 20), ("reversal_5", 5), ("volatility_20", 20)):
            used = [indexed.get((symbol, d)) for d in days[max(0, end - width):end + 1]]
            invalid = [{"session": d, "reason": price_problem(row)}
                       for d, row in zip(days[max(0, end - width):end + 1], used)
                       if price_problem(row) is not None]
            if end < width:
                invalid.insert(0, {"reason": "insufficient_calendar_history"})
            bases = {r["price_basis"] for r in used if r is not None}
            if len(bases) != 1:
                invalid.append({"reason": "mixed_price_basis"})
            elif bases != {"adjusted_research"}:
                invalid.append({"reason": "factor_requires_adjusted_research"})
            if invalid:
                raw[name], problems[name] = None, invalid
                continue
            closes = [r["close"] for r in used]
            if name == "volatility_20":
                raw[name] = statistics.stdev([b / a - 1 for a, b in zip(closes, closes[1:])])
            else:
                raw[name] = (closes[-1] / closes[0] - 1) * (-1 if name == "reversal_5" else 1)
            all_used.extend(used)
        complete = eligible[symbol] and all(raw[n] is not None for n in FACTOR_NAMES)
        times = [r["available_at"] for r in all_used if r.get("available_at")]
        output.append({"symbol": symbol, "raw": raw, "problems": problems,
                       "status": "complete" if complete else "incomplete",
                       "available_at": max(times, key=timestamp) if complete and times else None,
                       "z": {n: None for n in FACTOR_NAMES}, "factor_score": None})
    common = [r for r in output if r["status"] == "complete"]
    cross_section = {}
    for name in FACTOR_NAMES:
        values = [r["raw"][name] for r in common]
        mean = statistics.fmean(values) if values else None
        std = statistics.pstdev(values) if values else None
        cross_section[name] = {"count": len(values), "mean": mean, "std": std,
                               "zero_variance": std == 0 if std is not None else None}
        for row in common:
            row["z"][name] = (row["raw"][name] - mean) / std if std else 0.0
    for row in common:
        row["factor_score"] = math.fsum(row["z"][n] * FACTOR_CONTRACT["directions"][n]
                                        for n in FACTOR_NAMES) / 3
    return {"snapshot_id": snapshot["id"], "cutoff": snapshot["cutoff"],
            "session": snapshot["session"], "contract": deepcopy(FACTOR_CONTRACT),
            "common_universe": [r["symbol"] for r in common],
            "cross_section": cross_section, "rows": output}
