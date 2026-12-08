import json
import sqlite3
import unittest
from datetime import date, timedelta

from scoreboard import render, score


SCHEMA = """
CREATE TABLE questions(mode TEXT,qid TEXT,day TEXT,created_at TEXT,family TEXT,
 template TEXT,subject TEXT,text TEXT,rule TEXT,features TEXT,horizon_days INTEGER,
 resolve_date TEXT,base_rate REAL,status TEXT,outcome INTEGER,resolved_at TEXT,
 PRIMARY KEY(mode,qid));
CREATE TABLE forecasts(mode TEXT,qid TEXT,forecaster_id TEXT,prob REAL,made_at TEXT,
 note TEXT,tokens INTEGER,PRIMARY KEY(mode,qid,forecaster_id)) WITHOUT ROWID;
"""


class ScoreboardTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(SCHEMA)
        # The supplied synthetic trading calendar, including a deliberate gap.
        start = date(2026, 7, 1)
        self.calendar = [(start + timedelta(days=i)).isoformat() for i in range(180)
                         if (start + timedelta(days=i)).weekday() < 5
                         and (start + timedelta(days=i)).isoformat() != "2026-09-17"]
        self.serial = 0

    def tearDown(self):
        self.db.close()

    def add(self, index=50, y=1, p=.8, baseline=.5, mode="replay", qid=None,
            family="stock", template="promotion", status="resolved", made=None,
            baseline_made=None, resolved_at=None, created_at=None, horizon=1,
            forecaster="candidate"):
        self.serial += 1
        qid = qid or str(self.serial)
        day, end = self.calendar[index], self.calendar[index + horizon]
        at = day + "T20:11:00+08:00"
        self.db.execute("INSERT INTO questions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (mode,qid,day,created_at or day+"T20:10:00+08:00",family,template,"market",
                         "test question","{}","{}",horizon,end,.5,status,y,
                         resolved_at or end+"T20:10:00+08:00"))
        if baseline is not None:
            self.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)",
                            (mode,qid,"baseline",baseline,baseline_made or at,"",0))
        if p is not None:
            self.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)",
                            (mode,qid,forecaster,p,made or at,"",0))
        return qid

    def row(self, report, name="candidate", family="stock", template="promotion"):
        return next(r for r in report["rows"] if
                    (r["forecaster_id"],r["family"],r["template"]) == (name,family,template))

    def test_paired_baseline_not_unpaired_population(self):
        self.add(index=50, y=1, p=.8, baseline=.5)
        self.add(index=51, y=1, p=None, baseline=.98)
        self.add(index=52, y=0, p=.8, baseline=None)
        self.add(index=53, status="void")
        self.add(index=54, status="open", y=None)
        report = score(self.db,"replay",self.calendar[55],self.calendar)
        r = self.row(report)
        self.assertEqual((r["n"],r["n_cumulative"]),(1,1))
        self.assertAlmostEqual(r["brier"],.04)
        self.assertAlmostEqual(r["baseline_brier"],.25)
        self.assertAlmostEqual(r["skill"],.84)
        self.assertEqual(self.row(report,"baseline")["n"],2)
        self.assertIsNone(r["skill_ci95"])
        self.assertEqual(report["cumulative"]["n_resolved_questions"],3)

    def test_forty_actual_sessions_use_settlement_not_issue_dates(self):
        for i in range(65):
            self.add(index=i)
        # Issued before the window, but settles on its first session.
        self.add(index=21,horizon=5)
        report = score(self.db,"replay",self.calendar[65],self.calendar)
        r = self.row(report)
        self.assertEqual(report["window"]["start"],self.calendar[26])
        self.assertEqual(report["window"]["end"],self.calendar[65])
        self.assertEqual(report["window"]["session_count"],40)
        self.assertEqual((r["n"],r["n_cumulative"]),(41,66))
        self.assertEqual(r["n_settlement_days"],40)

    def test_cumulative_samples_do_not_satisfy_rolling_gate(self):
        for _ in range(200):
            self.add(index=1,p=.98)
        self.add(index=63,p=.98)
        self.add(index=64,p=.98)
        report = score(self.db,"replay",self.calendar[65],self.calendar)
        r = self.row(report)
        self.assertEqual((r["n"],r["n_cumulative"]),(2,202))
        self.assertGreater(r["skill_ci95"][0],0)
        self.assertFalse(r["stable"])
        self.assertFalse(report["gate"]["passed"])

    def test_two_hundred_matched_cases_and_positive_interval_pass(self):
        for i in [50,51]:
            for _ in range(100):
                self.add(index=i,p=.98)
        report = score(self.db,"replay",self.calendar[55],self.calendar)
        r = self.row(report)
        self.assertEqual(r["n"],200)
        self.assertAlmostEqual(r["skill"],.9984)
        self.assertTrue(r["stable"])
        self.assertTrue(report["gate"]["passed"])
        self.assertEqual(report["gate"]["stable_groups"],1)
        self.assertTrue(r["calibrated"])
        self.assertFalse(self.row(report,"baseline")["stable"])

    def test_one_settlement_day_cannot_estimate_day_interval(self):
        for _ in range(200):
            self.add(index=50,p=.98)
        r = self.row(score(self.db,"replay",self.calendar[55],self.calendar))
        self.assertEqual(r["n_settlement_days"],1)
        self.assertIsNone(r["skill_ci95"])
        self.assertFalse(r["stable"])

    def test_cluster_bootstrap_keeps_day_sizes_and_paired_losses(self):
        for _ in range(300):
            self.add(index=50,p=.98)
        for _ in range(100):
            self.add(index=51,p=.02)
        report = score(self.db,"replay",self.calendar[55],self.calendar)
        r = self.row(report)
        # Equal-day weighting would give a different point skill. IID sampling
        # would miss the whole-good-day/whole-bad-day uncertainty.
        self.assertAlmostEqual(r["skill"],.0384)
        self.assertAlmostEqual(r["skill_ci95"][0],-2.8416)
        self.assertAlmostEqual(r["skill_ci95"][1],.9984)
        self.assertFalse(r["stable"])
        self.assertEqual(report,score(self.db,"replay",self.calendar[55],self.calendar))

    def test_modes_family_and_template_remain_separate(self):
        self.add(index=50,qid="same",mode="replay",y=1,p=.98)
        self.add(index=50,qid="same",mode="forward",y=0,p=.98)
        self.add(index=51,family="state",template="promotion",p=.2,y=0)
        self.add(index=51,template="different",p=.7)
        replay = score(self.db,"replay",self.calendar[55],self.calendar)
        forward = score(self.db,"forward",self.calendar[55],self.calendar)
        self.assertAlmostEqual(self.row(replay)["skill"],.9984)
        self.assertAlmostEqual(self.row(forward)["skill"],-2.8416)
        self.assertEqual(self.row(replay)["n"],1)
        self.assertEqual(self.row(replay,family="state")["n"],1)
        self.assertEqual(self.row(replay,template="different")["n"],1)
        self.assertEqual(forward["cumulative"]["n_resolved_questions"],1)

    def test_as_of_clocks_and_exact_forecast_deadline(self):
        index=50
        end=self.calendar[index+1]
        before = end+"T01:14:59Z"  # 09:14:59 UTC+8.
        late = end+"T01:15:00Z"
        self.add(index=index,made=before)
        self.add(index=index,made=late)
        self.add(index=index,baseline_made=late)
        self.add(index=index,resolved_at=self.calendar[55]+"T23:00:00Z")
        self.add(index=index,created_at=self.calendar[56]+"T20:00:00+08:00")
        self.add(index=index,p=float("inf"))
        r = self.row(score(self.db,"replay",self.calendar[55],self.calendar))
        self.assertEqual(r["n"],1)

    def test_zero_baseline_and_json_safety(self):
        self.add(index=50,y=0,p=.2,baseline=0)
        self.add(index=51,y=0,p=.2,baseline=0)
        report = score(self.db,"replay",self.calendar[55],self.calendar)
        r = self.row(report)
        self.assertEqual(r["baseline_brier"],0)
        self.assertIsNone(r["skill"])
        self.assertIsNone(r["skill_ci95"])
        self.assertFalse(r["stable"])
        json.dumps(report,allow_nan=False)

    def test_ten_calibration_bins_ece_and_endpoints(self):
        self.add(index=50,y=0,p=0)
        self.add(index=51,y=1,p=1)
        self.add(index=52,y=0,p=.2)
        self.add(index=53,y=1,p=.8)
        r=self.row(score(self.db,"replay",self.calendar[55],self.calendar))
        self.assertEqual(len(r["calibration"]),10)
        self.assertEqual(sum(x["n"] for x in r["calibration"]),4)
        self.assertEqual(r["calibration"][0]["n"],1)
        self.assertEqual(r["calibration"][9]["n"],1)
        self.assertIsNone(r["calibration"][1]["mean_probability"])
        self.assertAlmostEqual(r["ece"],.1)
        self.assertFalse(r["calibrated"])

    def test_week_activity_is_not_template_registration_change(self):
        # Pick a Tuesday; retain an old template with no current-week event.
        index=next(i for i in range(50,80) if date.fromisoformat(self.calendar[i]).weekday()==1)
        as_of=self.calendar[index]
        self.add(index=index-5,template="old-event")
        self.add(index=index-1,template="active")
        self.add(index=index,template="newly-active",status="open",y=None)
        report=score(self.db,"replay",as_of,self.calendar)
        week=report["week"]
        self.assertEqual(week["template_changes"]["status"],"unchanged")
        self.assertEqual(week["template_changes"]["added"],[])
        self.assertEqual(week["template_changes"]["removed"],[])
        self.assertEqual(week["issued_questions"],2)
        self.assertNotIn("old-event",[x["template"] for x in week["template_activity"]])
        text=render(report)
        self.assertIn("无变化",text)
        self.assertIn("全累计配对N",text)
        self.assertIn("技能95%区间",text)
        self.assertIn("ECE",text)

    def test_read_only_connection_and_empty_report(self):
        self.db.row_factory=sqlite3.Row
        before=self.db.total_changes
        report=score(self.db,"forward",self.calendar[55],self.calendar)
        self.assertEqual(self.db.total_changes,before)
        self.assertIs(self.db.row_factory,sqlite3.Row)
        self.assertEqual(report["rows"],[])
        self.assertIn("暂无",render(report))
        json.dumps(report,allow_nan=False)

    def test_first_publication_uses_same_mode_full_history_and_family(self):
        index=next(i for i in range(80,100) if date.fromisoformat(self.calendar[i]).weekday()==1)
        as_of=self.calendar[index]
        self.add(index=1,mode="replay",template="launch")
        self.add(index=1,mode="forward",template="old")
        self.add(index=index-1,mode="forward",template="old")
        # First publication does not require a forecast or a mature outcome.
        self.add(index=index-1,mode="forward",template="launch",status="open",y=None,p=None,baseline=None)
        self.add(index=index,mode="forward",family="state",template="launch",status="void",p=None,baseline=None)
        report=score(self.db,"forward",as_of,self.calendar)
        first=report["week"]["first_published_templates"]
        self.assertEqual(first,[
            dict(family="state",template="launch",first_day=self.calendar[index]),
            dict(family="stock",template="launch",first_day=self.calendar[index-1])])
        self.assertEqual(report["week"]["template_changes"]["removed"],[])
        text=render(report)
        self.assertIn("本周首次发布：state/launch",text)
        self.assertIn("stock/launch",text)
        self.assertNotIn("stock/old（",text)

    def test_first_publication_is_asof_and_not_reannounced_next_week(self):
        index=next(i for i in range(60,80) if date.fromisoformat(self.calendar[i]).weekday()==1)
        self.add(index=index-1,mode="forward",template="launched",status="open",y=None,p=None,baseline=None)
        self.add(index=index-1,mode="forward",template="not-yet-published",p=None,baseline=None,
                 created_at=self.calendar[index+10]+"T20:10:00+08:00")
        now=score(self.db,"forward",self.calendar[index],self.calendar)
        self.assertEqual([r["template"] for r in now["week"]["first_published_templates"]],["launched"])
        next_week=score(self.db,"forward",self.calendar[index+5],self.calendar)
        self.assertEqual(next_week["week"]["first_published_templates"],[])
        self.assertIn("本周首次发布：无。",render(next_week))


if __name__ == "__main__":
    unittest.main()
