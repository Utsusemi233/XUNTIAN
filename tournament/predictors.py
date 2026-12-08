"""Strictly pre-publication empirical frequencies for the three P0 forecasters."""
import csv
import gzip
import json
from bisect import bisect_left
from collections import defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

IDS = ("baseline", "rule-promote", "rule-event")
WEIGHT = 20


@lru_cache(maxsize=1)
def _earnings_history():
    path = (Path(__file__).resolve().parent.parent / "private/research/market-patterns-20261105/"
            "research-ABCD/B/v2/pit-feature-coverage.csv.gz")
    rows = defaultdict(list)
    latest = ""
    with gzip.open(path, "rt", encoding="utf-8-sig") as src:
        for r in csv.DictReader(src):
            day = max(r["first_disclosure_date"], r["current_version_available"], r["max_input_version_date"])
            if not day or day.lower() == "nan":
                continue
            eligible = r["state"] == "eligible"
            surprise = float(r["score_percentage_points"]) if eligible else None
            rows[r["symbol"]].append((day,r["period"],surprise))
            latest = max(latest, day)
    for records in rows.values():
        records.sort(key=lambda row: row[:2])
    return rows, latest


@lru_cache(maxsize=1)
def _forward_reports():
    path = (Path(__file__).resolve().parent.parent / "private/research/market-patterns-20261105/"
            "research-ABCD/B/v2/disclosure_alignment.csv")
    reports = {}
    with path.open(encoding="utf-8-sig") as src:
        for r in csv.DictReader(src):
            if r["alignment_state"] != "eligible" or r["state"] != "eligible" or not r["id"]:
                continue
            available = max(r["original_disclosure_date"],r["current_version_available"],
                            r["vendor_ingestion_time"][:10],*r["prior_four_version_dates"].split("|"))
            key = (r["symbol"],r["period"])
            reports[key] = (available,float(r["score_percentage_points"]),r["id"])
    return reports


def event_conditions(day, subject, features, mode="replay"):
    """#7-B uses the disclosed version, #7-D uses issuer notices available at publication."""
    history, last_day = _earnings_history()
    rows = history.get(subject, ())
    idx = bisect_left(rows, (day,)) - 1  # Date-only disclosure becomes usable the following day.
    if mode == "forward":
        current = date.fromisoformat(day)
        quarter_start = date(current.year, 1+3*((current.month-1)//3), 1)
        period = (quarter_start-timedelta(days=1)).isoformat()
        report = _forward_reports().get((subject,period))
        if report and report[0] < day:
            available, surprise, source_id = report
            features.update(profit_surprise="positive" if surprise>0 else "nonpositive",
                            profit_source_day=available,profit_period=period,profit_source_id=source_id)
    elif idx >= 0 and day <= last_day:
        available, period, surprise = rows[idx]
        if surprise is not None:
            features["profit_surprise"] = "positive" if surprise > 0 else "nonpositive"
            features["profit_source_day"] = available
            features["profit_period"] = period
    if "回购" in features.get("categories", ()):
        holder = False
        for announcement in features.get("events", ()):
            source = announcement.get("source")
            title = source.get("title", "") if isinstance(source,dict) else ""
            if announcement.get("category") == "增持" and ("控股股东" in title or "实际控制人" in title):
                holder = True
        features["holder_increase_notice"] = holder


def _cells(family, template, features):
    """Use a coarse cell and then a finer cell; all cells stay inside a single template."""
    promote, event = [], []
    height = features.get("height")
    band = features.get("band")
    cap = features.get("cap_bin")
    state = features.get("state")
    category = features.get("category")
    if family == "stock" and height is not None:
        h = min(int(height), 4)
        promote.append(("height", h))
        if band is not None:
            promote.append(("height-band", h, band))
            if cap is not None and state is not None:
                promote.append(("full", h, band, cap, state))
        if h == 1:
            event.append(("first-board",))
            if cap is not None and band is not None:
                event.append(("first-board-size", cap, band))
            if "large_first_board_3d" in features.get("paper_rules", ()):
                event.append(("large-first-board-nonflat",))
    if category is not None:
        if isinstance(category, (set, list, tuple)):
            category = "+".join(sorted(str(x) for x in category))
        event.append(("category", category))
        if cap is not None:
            event.append(("category-size", category, cap))
        if features.get("profit_surprise") is not None:
            event.append(("category-profit",category,features["profit_surprise"]))
        if "holder_increase_notice" in features:
            event.append(("buyback-holder-notice",features["holder_increase_notice"]))
    return promote, event


class Frequencies:
    def __init__(self):
        self.counts = defaultdict(lambda: [0, 0])

    def observe(self, family, template, features, outcome):
        promote, event = _cells(family, template, features)
        for cell in [(), *promote, *event]:
            value = self.counts[(family, template, cell)]
            value[0] += 1
            value[1] += outcome

    @classmethod
    def before(cls, db, mode, cutoff):
        obj = cls()
        modes = ("replay", "forward") if mode == "forward" else ("replay",)
        placeholders = ",".join("?" for _ in modes)
        for family, template, features, outcome in db.execute(
                f"SELECT family,template,features,outcome FROM questions WHERE mode IN ({placeholders}) "
                "AND status='resolved' AND resolved_at<?", (*modes, cutoff)):
            obj.observe(family, template, json.loads(features), outcome)
        return obj

    def predict(self, family, template, features):
        n, hits = self.counts.get((family, template, ()), (0, 0))
        if not n:
            return None, []  # Cold-start questions still settle and seed later questions.
        base = hits / n
        promote, event = _cells(family, template, features)
        result = []
        for name, cells in zip(IDS, ([], promote, event)):
            p = base
            support = n
            for cell in cells:
                size, yes = self.counts.get((family, template, cell), (0, 0))
                if size:
                    p = (yes + WEIGHT * p) / (size + WEIGHT)
                    support = size
            result.append((name, max(0.02, min(0.98, p)), f"n={support}"))
        return base, result
