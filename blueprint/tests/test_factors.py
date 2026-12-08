"""Numerical contracts and the failure paths that previously leaked information."""
from copy import deepcopy
from datetime import date, timedelta
import json
from pathlib import Path
import statistics
import struct
import tempfile
import unittest

from xuntian.experiment import build_labels, purged_time_split, run_three_way
from xuntian.factors import compute_factors
from xuntian.market import build_snapshot, load_qlib_daily, next_planned_session, session_at


def calendar(size=40):
    days, day = [], date(2026, 1, 5)
    while len(days) < size:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    return days


def bars(days, symbols=("A", "B", "C")):
    result = []
    for n, symbol in enumerate(symbols):
        for i, day in enumerate(days):
            close = 100 + (n + 1) * i + (i % (n + 2)) * 0.2
            result.append({"symbol": symbol, "session": day, "open": close - 0.5,
                           "close": close, "observed": True, "tradable": True,
                           "price_basis": "adjusted_research", "volume": 100,
                           "available_at": (session_at(day) + timedelta(minutes=10)).isoformat()})
    return result


class MarketFixture:
    def setUp(self):
        self.days = calendar()
        self.rows = bars(self.days)
        self.session = self.days[22]
        self.cutoff = (session_at(self.session) + timedelta(hours=1)).isoformat()

    def snapshot(self, rows=None, **kwargs):
        return build_snapshot(self.rows if rows is None else rows, self.days,
                              session=self.session, cutoff=self.cutoff,
                              universe=kwargs.pop("universe", ["A", "B", "C"]), **kwargs)


class FactorTests(MarketFixture, unittest.TestCase):
    def test_exact_formulas_sample_std_and_fixed_directions(self):
        result = compute_factors(self.snapshot())
        a = result["rows"][0]
        closes = [r["close"] for r in self.rows if r["symbol"] == "A"]
        self.assertAlmostEqual(a["raw"]["momentum_20"], closes[22] / closes[2] - 1)
        self.assertAlmostEqual(a["raw"]["reversal_5"], -(closes[22] / closes[17] - 1))
        returns = [closes[i] / closes[i - 1] - 1 for i in range(3, 23)]
        self.assertAlmostEqual(a["raw"]["volatility_20"], statistics.stdev(returns))
        self.assertAlmostEqual(a["factor_score"], (a["z"]["momentum_20"] + a["z"]["reversal_5"]
                                                  - a["z"]["volatility_20"]) / 3)
        for name in a["z"]:
            self.assertAlmostEqual(statistics.fmean(r["z"][name] for r in result["rows"]), 0)
            self.assertAlmostEqual(statistics.pstdev(r["z"][name] for r in result["rows"]), 1)

    def test_missing_calendar_session_is_not_compressed_or_filled(self):
        rows = [r for r in self.rows if (r["symbol"], r["session"]) != ("A", self.days[10])]
        result = compute_factors(self.snapshot(rows))
        a = result["rows"][0]
        self.assertIsNone(a["raw"]["momentum_20"])
        self.assertIsNone(a["raw"]["volatility_20"])
        self.assertIsNotNone(a["raw"]["reversal_5"])
        self.assertEqual(result["common_universe"], ["B", "C"])
        self.assertIsNone(a["factor_score"])

    def test_suspension_stale_no_trade_and_zero_remain_distinct(self):
        changes = [{"tradable": False}, {"stale": True}, {"volume": 0}, {"close": 0},
                   {"observed": False, "missing_reason": None}]
        for change in changes:
            with self.subTest(change=change):
                rows = deepcopy(self.rows)
                next(r for r in rows if r["symbol"] == "A" and r["session"] == self.session).update(change)
                snap = self.snapshot(rows)
                self.assertFalse(snap["eligibility"][0]["research_eligible"])
                self.assertIsNone(compute_factors(snap)["rows"][0]["factor_score"])

    def test_unknown_or_late_availability_is_redacted(self):
        for availability in (None, (session_at(self.session) + timedelta(days=1)).isoformat()):
            rows = deepcopy(self.rows)
            next(r for r in rows if r["symbol"] == "A" and r["session"] == self.session)["available_at"] = availability
            snap = self.snapshot(rows)
            row = next(r for r in snap["rows"] if r["symbol"] == "A" and r["session"] == self.session)
            self.assertIsNone(row["close"])
            self.assertIsNone(compute_factors(snap)["rows"][0]["factor_score"])

    def test_insufficient_history_and_zero_variance(self):
        snap = build_snapshot(self.rows, self.days, session=self.days[4],
                              cutoff=session_at(self.days[4]).replace(hour=16).isoformat(), universe=["A"])
        self.assertIsNone(compute_factors(snap)["rows"][0]["factor_score"])
        one = compute_factors(self.snapshot(universe=["A"]))
        self.assertEqual(one["rows"][0]["factor_score"], 0)
        self.assertTrue(all(r["zero_variance"] for r in one["cross_section"].values()))

    def test_research_price_never_grants_execution_eligibility(self):
        self.assertTrue(self.snapshot()["eligibility"][0]["research_eligible"])
        self.assertFalse(self.snapshot()["eligibility"][0]["execution_eligible"])

    def test_raw_cny_does_not_silently_replace_adjusted_factor_prices(self):
        rows = deepcopy(self.rows)
        for row in rows:
            if row["symbol"] == "A":
                row["price_basis"] = "raw_cny"
        result = compute_factors(self.snapshot(rows))
        self.assertEqual(result["common_universe"], ["B", "C"])
        self.assertIsNone(result["rows"][0]["factor_score"])

    def test_deterministic_snapshot_and_json(self):
        first, second = self.snapshot(), self.snapshot()
        self.assertEqual(first["id"], second["id"])
        changed = deepcopy(self.rows)
        changed[22]["close"] += 1
        self.assertNotEqual(first["id"], self.snapshot(changed)["id"])
        json.dumps(compute_factors(first), allow_nan=False)

    def test_snapshot_retains_package_identity_and_detaches_input(self):
        metadata = {"package": "v1", "evidence": ["source1"]}
        first = self.snapshot(source_metadata=metadata)
        metadata["evidence"].append("later")
        self.assertEqual(first["source_metadata"]["evidence"], ["source1"])
        self.assertNotEqual(first["id"], self.snapshot(source_metadata={"package": "v2"})["id"])

    def test_contract_errors_duplicate_calendar_and_naive_time(self):
        for days in (self.days + self.days[-1:], self.days[::-1]):
            with self.assertRaises(ValueError):
                build_snapshot(self.rows, days, session=self.session, cutoff=self.cutoff, universe=["A"])
        with self.assertRaises(ValueError):
            self.snapshot(self.rows + [self.rows[0]])
        with self.assertRaises(ValueError):
            build_snapshot(self.rows, self.days, session=self.session, cutoff="2026-02-10T16:00:00", universe=["A"])


class SignalTests(MarketFixture, unittest.TestCase):
    def events(self):
        return [{"id": "neutral", "symbol": "A", "score": 0, "source_refs": ["s1"],
                 "available_at": self.cutoff, "conditions": ["synthetic explicit neutral"]},
                {"id": "negative", "symbol": "B", "score": -1, "source_refs": ["s2"],
                 "available_at": self.cutoff}]

    def test_three_branches_share_inputs_but_unknown_is_not_neutral(self):
        run = run_three_way(self.snapshot(), self.events(), generated_at=self.cutoff)
        for branch in run["branches"].values():
            for field in ("snapshot_id", "cutoff", "universe", "risk_budget", "decision_ready_at"):
                self.assertEqual(branch[field], run["common"][field])
        event = run["branches"]["event_only"]["rows"]
        self.assertEqual(event[0]["score"], 0)
        self.assertIsNone(event[2]["score"])
        combined = run["branches"]["combined"]["rows"]
        self.assertEqual(combined[0]["score"], run["branches"]["factor_only"]["rows"][0]["score"])
        self.assertEqual(combined[1]["status"], "negative_event_gate")
        self.assertEqual(combined[2]["status"], "unknown_event")
        self.assertNotIn("portfolio_return", run)
        json.dumps(run, allow_nan=False)

    def test_later_annotation_or_event_is_not_visible(self):
        events = self.events()
        events[0]["generated_at"] = (session_at(self.session) + timedelta(days=1)).isoformat()
        events[1]["available_at"] = None
        result = run_three_way(self.snapshot(), events, generated_at=self.cutoff)
        self.assertTrue(all(r["score"] is None for r in result["branches"]["event_only"]["rows"]))
        self.assertEqual(len(result["event_exclusions"]), 2)

    def test_signal_passes_actual_event_and_repost_group_to_split_consumer(self):
        event = {**self.events()[0], "event_id": "same-macro-event", "source_group_ids": ["original-post"]}
        result = run_three_way(self.snapshot(), [event], generated_at=self.cutoff)
        for branch in result["branches"].values():
            self.assertEqual(branch["rows"][0]["event_ids"], ["same-macro-event"])
            self.assertEqual(branch["rows"][0]["source_group_ids"], ["original-post"])

    def test_unprovenanced_event_and_early_generation_rejected(self):
        event = self.events()[0]
        event["source_refs"] = []
        with self.assertRaises(ValueError):
            run_three_way(self.snapshot(), [event], generated_at=self.cutoff)
        with self.assertRaises(ValueError):
            run_three_way(self.snapshot(), generated_at=session_at(self.session).isoformat())


class LabelTests(unittest.TestCase):
    def setUp(self):
        self.days = calendar()
        self.rows = bars(self.days)
        self.ready = session_at(self.days[20]).replace(hour=18).isoformat()
        self.as_of = session_at(self.days[-1]).replace(hour=18).isoformat()

    def labels(self, rows=None, **kwargs):
        return build_labels(self.rows if rows is None else rows, self.days, symbols=["A"],
                            decision_ready_at=kwargs.pop("decision_ready_at", self.ready),
                            as_of=kwargs.pop("as_of", self.as_of), **kwargs)

    def test_fixed_five_session_geometry_and_maturity(self):
        result = self.labels()
        self.assertEqual(result["entry_session"], self.days[21])
        self.assertEqual(result["endpoint_session"], self.days[25])
        label = result["rows"][0]
        entry = next(r for r in self.rows if r["symbol"] == "A" and r["session"] == self.days[21])
        end = next(r for r in self.rows if r["symbol"] == "A" and r["session"] == self.days[25])
        self.assertAlmostEqual(label["value"], end["close"] / entry["open"] - 1)
        self.assertEqual(label["mature_at"], end["available_at"])

    def test_price_not_visible_until_actual_arrival(self):
        rows = deepcopy(self.rows)
        end = next(r for r in rows if r["symbol"] == "A" and r["session"] == self.days[25])
        end["available_at"] = session_at(self.days[27]).replace(hour=20).isoformat()
        label = self.labels(rows, as_of=session_at(self.days[26]).replace(hour=18).isoformat())["rows"][0]
        self.assertEqual(label["status"], "pending")
        self.assertIsNone(label["value"])
        self.assertEqual(label["mature_at"], end["available_at"])
        self.assertEqual(self.labels(rows)["rows"][0]["status"], "matured")

    def test_missing_open_endpoint_suspension_and_unknown_availability_never_shift(self):
        for day, change in ((self.days[21], {"open": None}), (self.days[25], {"close": None}),
                            (self.days[21], {"tradable": False}), (self.days[25], {"available_at": None})):
            rows = deepcopy(self.rows)
            next(r for r in rows if r["symbol"] == "A" and r["session"] == day).update(change)
            label = self.labels(rows)["rows"][0]
            self.assertIsNone(label["value"])
            self.assertEqual(label["entry_session"], self.days[21])
            self.assertEqual(label["endpoint_session"], self.days[25])

    def test_late_preparation_moves_plan_once_not_price_search(self):
        ready = session_at(self.days[21], "open").isoformat()
        self.assertEqual(next_planned_session(self.days, ready), self.days[22])
        self.assertEqual(self.labels(decision_ready_at=ready)["entry_session"], self.days[22])
        before = (session_at(self.days[21], "open") - timedelta(minutes=1)).isoformat()
        self.assertEqual(self.labels(decision_ready_at=before)["entry_session"], self.days[21])

    def test_unmatured_tail_and_calendar_exhaustion(self):
        label = self.labels(as_of=session_at(self.days[24]).replace(hour=20).isoformat())["rows"][0]
        self.assertEqual(label["status"], "pending")
        self.assertIsNone(label["value"])
        ready = session_at(self.days[-2]).replace(hour=18).isoformat()
        self.assertEqual(self.labels(decision_ready_at=ready)["rows"][0]["status"], "calendar_exhausted")

    def test_benchmark_waits_for_its_own_maturity(self):
        rows = deepcopy(self.rows)
        next(r for r in rows if r["symbol"] == "B" and r["session"] == self.days[25])["available_at"] = self.as_of
        result = self.labels(rows, benchmark_symbol="B", as_of=session_at(self.days[26]).replace(hour=18).isoformat())
        self.assertEqual(result["rows"][0]["status"], "matured")
        self.assertIsNone(result["rows"][0]["excess_value"])
        final = self.labels(rows, benchmark_symbol="B")["rows"][0]
        self.assertIsNotNone(final["excess_value"])
        self.assertEqual(final["excess_mature_at"], self.as_of)

    def test_raw_cny_is_not_an_adjusted_research_label(self):
        rows = deepcopy(self.rows)
        for row in rows:
            row["price_basis"] = "raw_cny"
        label = self.labels(rows)["rows"][0]
        self.assertEqual(label["reason"], "label_requires_adjusted_research")
        self.assertIsNone(label["value"])


class SplitTests(unittest.TestCase):
    def test_maturity_boundary_and_same_event_or_repost_purge(self):
        splits = [{"name": "train", "start": "2026-01-01T00:00:00+08:00", "end": "2026-02-01T00:00:00+08:00"},
                  {"name": "test", "start": "2026-02-01T00:00:00+08:00", "end": "2026-03-01T00:00:00+08:00"}]
        def sample(id, decision, maturity, events=(), sources=()):
            return {"id": id, "decision_ready_at": decision, "event_ids": list(events),
                    "source_group_ids": list(sources), "label": {"status": "matured", "value": 0.1,
                                                                 "mature_at": maturity}}
        jan = "2026-01-15T18:00:00+08:00"
        feb = "2026-02-10T18:00:00+08:00"
        samples = [sample("clean", jan, jan), sample("cross", jan, splits[0]["end"]),
                   sample("event-a", jan, jan, ["e"]), sample("event-b", feb, feb, ["e"]),
                   sample("repost-a", jan, jan, sources=["root"]), sample("repost-b", feb, feb, sources=["root"]),
                   sample("late", feb, "2026-02-27T18:00:00+08:00")]
        result = purged_time_split(samples, splits, as_of="2026-02-20T18:00:00+08:00")
        self.assertEqual([r["id"] for r in result["splits"]["train"]], ["clean"])
        self.assertEqual(result["splits"]["test"], [])
        self.assertEqual({r["id"]: r["reason"] for r in result["excluded"]}["cross"], "label_crosses_split_boundary")
        self.assertEqual(len(result["conflicting_groups"]), 2)


class QlibAdapterTests(unittest.TestCase):
    def test_binary_header_alignment_nan_zero_and_invalid_ohlc(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "calendars").mkdir()
            (root / "features/sh600000").mkdir(parents=True)
            days = calendar(5)
            (root / "calendars/day.txt").write_text("\n".join(days), encoding="utf-8")
            for field, values in {"open": [10, 10, 10], "close": [10, float("nan"), 8],
                                  "high": [11, 11, 11], "low": [9, 9, 9], "volume": [0, 20, 20]}.items():
                (root / f"features/sh600000/{field}.day.bin").write_bytes(struct.pack("<4f", 1, *values))
            result = load_qlib_daily(root, ["SH600000"])
            self.assertIsNone(result["rows"][0]["close"])
            self.assertEqual(result["rows"][1]["volume"], 0)
            self.assertFalse(result["rows"][1]["tradable"])
            self.assertIsNone(result["rows"][2]["close"])
            self.assertEqual(result["rows"][3]["quality_issues"], ["invalid_ohlc_bounds"])
            self.assertTrue(all(r["available_at"] is None for r in result["rows"]))
            json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
