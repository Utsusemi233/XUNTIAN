import tempfile
import types
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from predictors import Frequencies, IDS
from tournament import connect, publish, _settle, TZ


class TestLifecycle(unittest.TestCase):
    def test_specialist_questions_keep_their_own_settler(self):
        from unittest.mock import Mock
        resolve = Mock(return_value=1)
        modules = dict(market=types.SimpleNamespace(resolve_market=resolve),
                       event_questions=types.SimpleNamespace(resolve_event=resolve))
        with closing(connect(':memory:')) as db, patch.dict('sys.modules', modules):
            db.executemany('''INSERT INTO questions
                (mode,qid,day,family,template,rule,features,status,resolve_date)
                VALUES('forward',?,'2026-11-10','state','test',?,'{}','open','2026-11-11')''',
                [('risk','{"_risk_return":true}'), ('core','{}')])
            result = _settle(db, object(), 'forward', '2026-11-11',
                             '2026-11-11T20:10:00+08:00', Frequencies())
            self.assertEqual(result, (1, 0))
            resolve.assert_called_once()
            self.assertEqual(db.execute("SELECT status FROM questions WHERE qid='risk'").fetchone()[0], 'open')

    def test_cold_start_truth_then_predictions_idempotent_and_separated(self):
        market = types.SimpleNamespace(calendar=["2026-11-05", "2026-11-06", "2026-11-09", "2026-11-10"])
        def draft(m, day, cutoff, mode):
            return [dict(family="stock", template="promotion", subject="SZ300001", horizon=1,
                         text="明日能否晋级？",rule={"metric":"promotion"},
                         features={"height":1,"band":20,"cap_bin":"大","state":"普通"})]
        def resolve(m, as_of_day, rule):
            self.assertLess(rule["signal_day"], as_of_day)
            return 1
        modules = dict(market=types.SimpleNamespace(resolve_market=resolve),
                       event_questions=types.SimpleNamespace(resolve_event=resolve))
        with tempfile.TemporaryDirectory() as td, closing(connect(Path(td)/"test.sqlite")) as db, patch.dict("sys.modules",modules):
            prior = Frequencies()
            first = publish(db,market,"replay","2026-11-05",prior,make=draft)
            self.assertEqual((first["issued"],first["forecasts"],first["cold_start"]),(1,0,1))
            second = publish(db,market,"replay","2026-11-06",prior,make=draft)
            self.assertEqual((second["resolved"],second["forecasts"]),(1,3))
            self.assertEqual(publish(db,market,"replay","2026-11-06",prior,make=draft),second)
            self.assertEqual(db.execute("SELECT count(*) FROM forecasts").fetchone()[0],3)
            self.assertTrue(all(r[0]==0.98 for r in db.execute("SELECT prob FROM forecasts")))
            # Re-using the actual forward entry point with a future issue date must fail.
            now = lambda: datetime(2026,11,5,20,10,tzinfo=TZ)
            with self.assertRaises(ValueError):
                publish(db,market,"forward","2026-11-06",prior,make=draft,clock=now)
            self.assertEqual(db.execute("SELECT count(*) FROM questions WHERE mode='forward'").fetchone()[0],0)
            at = Frequencies.before(db,"replay","2026-11-06T20:10:00.000000+08:00")
            self.assertEqual(at.predict("stock","promotion",{})[1],[])

    def test_only_mature_labels_change_conditional_probability(self):
        h = Frequencies()
        low = dict(height=1,band=10,cap_bin="小",state="普通")
        high = dict(height=3,band=10,cap_bin="小",state="普通")
        for _ in range(12):
            h.observe("stock","promotion",low,0)
            h.observe("stock","promotion",high,1)
        p = dict((f,v) for f,v,_ in h.predict("stock","promotion",high)[1])
        self.assertEqual(set(p),set(IDS))
        self.assertEqual(p["baseline"],.5)
        self.assertGreater(p["rule-promote"],p["baseline"])
        self.assertEqual(p["rule-event"],p["baseline"])


if __name__ == "__main__":
    unittest.main()
