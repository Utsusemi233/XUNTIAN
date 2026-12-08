import json
import tempfile
import types
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from predictors import Frequencies
from rule_state import BINS, Environment, StateHistory, append_replay, skill_table
from tournament import connect, publish


def environment(days, **changes):
    return Environment([dict(date=d, available_at=d+"T15:00:00+08:00", breadth=.5,
        yesterday_limit_mean_return=.01, max_height=4, turnover_change_5d=.1, **changes) for d in days])


def question(db, qid, day, resolved=None, y=1, mode="replay", template="breadth_over_half"):
    db.execute("""INSERT INTO questions(mode,qid,day,created_at,family,template,subject,features,
        status,outcome,resolved_at,resolve_date) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (mode,qid,day,day+"T20:10:01+08:00","state",template,"market","{}",
         "resolved" if resolved else "open",y if resolved else None,resolved,
         resolved[:10] if resolved else "2026-11-09"))


class TestRuleState(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = connect(Path(self.temp.name)/"test.sqlite")
        self.days = ["2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06", "2026-11-09"]
        self.env = environment(self.days)

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    def test_four_fixed_bins_and_availability(self):
        self.assertEqual(len(BINS), 4)
        at = "2026-11-05T20:10:01+08:00"
        self.assertEqual(self.env.cell("2026-11-05",at),(1,1,1,1))
        self.assertIsNone(self.env.cell("2026-11-05","2026-11-05T14:59:59+08:00"))
        self.assertIsNone(self.env.cell("2026-11-05","2026-11-05T15:00:00+08:00"))
        self.assertIsNone(self.env.cell("2026-11-10",at))
        self.env.data["2026-11-05"].update(breadth=.4, max_height=3,
            yesterday_limit_mean_return=float("nan"),turnover_change_5d=0)
        self.assertEqual(self.env.cell("2026-11-05",at),(0,"missing",0,0))

    def test_strict_cutoff_mode_and_pending_labels(self):
        question(self.db,"early",self.days[0],self.days[1]+"T20:10:00+08:00",0)
        question(self.db,"equal",self.days[1],self.days[2]+"T20:10:01+08:00",1)
        question(self.db,"future",self.days[1],self.days[3]+"T20:10:00+08:00",1)
        question(self.db,"pending",self.days[1])
        question(self.db,"other-mode",self.days[0],self.days[1]+"T20:10:00+08:00",1,"forward")
        cutoff = self.days[2]+"T20:10:01+08:00"
        history = StateHistory.before(self.db,"replay",cutoff,self.env)
        _, p, note = history.predict("breadth_over_half", self.days[2], cutoff)
        self.assertEqual(p,.02)
        self.assertEqual(json.loads(note)["n"],1)
        live = StateHistory.before(self.db,"forward",cutoff,self.env)
        self.assertEqual(live.predict("breadth_over_half",self.days[2],cutoff)[1],.5)
        # Settlements exactly at the cutoff and every later outcome cannot change p.
        self.db.execute("UPDATE questions SET outcome=0 WHERE qid IN ('equal','future')")
        again=StateHistory.before(self.db,"replay",cutoff,self.env)
        self.assertEqual(again.predict("breadth_over_half",self.days[2],cutoff)[1],p)

    def test_historical_close_assumption_is_replay_only_but_trains_forward(self):
        for d in self.days:
            self.env.data[d].update(available_at=None,data_source="daily_ohlc")
        at=self.days[2]+"T20:10:01+08:00"
        self.assertIsNotNone(self.env.cell(self.days[2],at,"replay"))
        self.assertIsNone(self.env.cell(self.days[2],at,"forward"))
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",1)
        question(self.db,"not-receipted-forward",self.days[0],self.days[1]+"T20:10:00+08:00",0,"forward")
        live=StateHistory.before(self.db,"forward",at,self.env)
        self.assertIsNone(live.predict("breadth_over_half",self.days[2],at))
        self.env.data[self.days[2]].update(available_at=self.days[2]+"T20:00:00+08:00",
                                          data_source="forward_observation")
        prediction=live.predict("breadth_over_half",self.days[2],at)
        self.assertEqual(prediction[1],.98)
        self.assertEqual(json.loads(prediction[2])["n"],1)
        self.assertIsNone(self.env.data[self.days[0]]["available_at"])

    def test_replay_walk_idempotence_and_original_forecasts_preserved(self):
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",0)
        question(self.db,"target",self.days[1],self.days[2]+"T20:10:00+08:00",1)
        question(self.db,"next",self.days[2])
        original=("replay","target","baseline",.31,self.days[1]+"T20:10:01+08:00","old",0)
        self.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)",original)
        result=append_replay(self.db,self.env)
        self.assertEqual((result["forecasts"],result["cold_start"],result["added"]),(2,1,2))
        values=dict(self.db.execute("SELECT qid,prob FROM forecasts WHERE forecaster_id='rule-state'"))
        self.assertEqual(values,{"target":.02,"next":.5})
        self.assertEqual(tuple(self.db.execute("SELECT * FROM forecasts WHERE forecaster_id='baseline'").fetchone()),original)
        self.assertEqual(append_replay(self.db,self.env)["added"],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM questions").fetchone()[0],3)

    def test_joint_cell_empty_falls_back_without_other_template_or_future_features(self):
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",1)
        self.env.data[self.days[2]]["breadth"] = .7
        at=self.days[2]+"T20:10:01+08:00"
        h=StateHistory.before(self.db,"replay",at,self.env)
        result=h.predict("breadth_over_half",self.days[2],at)
        self.assertEqual(json.loads(result[2])["level"],"template")
        self.assertIsNone(h.predict("hs300_positive_5d",self.days[2],at))
        self.env.data[self.days[0]]["available_at"] = self.days[3]+"T15:00:00+08:00"
        h=StateHistory.before(self.db,"replay",at,self.env)
        self.assertIsNone(h.predict("breadth_over_half",self.days[2],at))

    def test_live_publication_adds_state_and_keeps_original_three(self):
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",1)
        self.db.commit()
        market=types.SimpleNamespace(calendar=self.days)
        make=lambda *args:[dict(family="state",template="breadth_over_half",subject="market",
            text="test",rule={},features={},horizon=1)]
        now=lambda:datetime.fromisoformat(self.days[3]+"T20:10:05+08:00")
        modules=dict(market=types.SimpleNamespace(resolve_market=lambda *args:1),
                     event_questions=types.SimpleNamespace(resolve_event=lambda *args:1))
        with patch.dict("sys.modules",modules), patch("tournament.ENV_PATH",Path(__file__)), \
                patch("tournament.Environment.read",return_value=self.env):
            run=publish(self.db,market,"forward",self.days[3],
                Frequencies.before(self.db,"forward",now().isoformat()),make=make,clock=now)
            self.assertEqual(run["forecasts"],4)
            self.assertEqual(publish(self.db,market,"forward",self.days[3],Frequencies(),make=make,clock=now),run)
        forecasts=list(self.db.execute("SELECT forecaster_id,made_at,prob FROM forecasts WHERE mode='forward'"))
        self.assertEqual({r[0] for r in forecasts},{"baseline","rule-promote","rule-event","rule-state"})
        self.assertTrue(all(r[1]==now().isoformat(timespec="microseconds") and r[2]==.98 for r in forecasts))

    def test_actual_report_pairs_existing_baseline_and_separates_history(self):
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",0)
        question(self.db,"target",self.days[1],self.days[2]+"T20:10:00+08:00",1)
        self.db.execute("INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)",
            ("replay","target","baseline",.5,self.days[1]+"T20:10:01+08:00","prior",0))
        append_replay(self.db,self.env)
        path=Path(self.temp.name)/"skill.md"
        result=skill_table(self.db,self.days,self.days[3],path)
        self.assertEqual(result["current"][0]["n"],1)
        self.assertAlmostEqual(result["current"][0]["skill"],1-(.98**2)/.25)
        self.assertFalse(result["current"][0]["stable"])
        self.assertEqual(result["whole_history"][0]["n"],1)
        self.assertIn("不替代40日关口",path.read_text("utf8"))
        self.assertEqual(json.loads(path.with_suffix(".json").read_text("utf8"))["as_of"],self.days[3])

    def test_optional_environment_failure_does_not_block_original_publication(self):
        import io
        question(self.db,"seed",self.days[0],self.days[1]+"T20:10:00+08:00",1)
        self.db.commit()
        market=types.SimpleNamespace(calendar=self.days)
        make=lambda *args:[dict(family="state",template="breadth_over_half",subject="market",
            text="test",rule={},features={},horizon=1)]
        modules=dict(market=types.SimpleNamespace(resolve_market=lambda *args:1),
                     event_questions=types.SimpleNamespace(resolve_event=lambda *args:1))
        errors=io.StringIO()
        with patch.dict("sys.modules",modules), patch("tournament.ENV_PATH",Path(__file__)), \
                patch("tournament.Environment.read",side_effect=RuntimeError("Parquet bridge failed")), \
                patch("sys.stderr",errors):
            run=publish(self.db,market,"forward",self.days[3],
                Frequencies.before(self.db,"forward",self.days[3]+"T20:10:00+08:00"),
                make=make,clock=lambda:datetime.fromisoformat(self.days[3]+"T20:10:05+08:00"))
        self.assertEqual(run["forecasts"],3)
        self.assertEqual(json.loads(errors.getvalue())["forecaster"],"rule-state")
        self.assertIn("Parquet bridge failed",errors.getvalue())


if __name__ == "__main__":
    unittest.main()
