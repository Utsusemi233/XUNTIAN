from contextlib import closing
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import pandas as pd

import forward
from tournament import connect


class SupplyForward(unittest.TestCase):
    def inputs(self):
        day='2026-11-10'
        rows=[]
        for d,scope in [(day,'market'),(day,'SH000986'),('2026-11-06','market')]:
            rows.append(dict(day=d,scope=scope,variant='with_est',supply_band='low',available_at=d+'T20:15:00+08:00',
                quantified_count=10,missing_amount_count=2,estimated_count=8,window_valid_days=249,scope_kind='observed_plan_index'))
        labels=[]
        for family,template in [('state','hs300_positive_5d'),('sector','index_beats_hs300_20d')]:
            for date,y in [('2026-11-09',1),('2026-11-11',0)]:
                labels.append(dict(family=family,template=template,status='resolved',outcome=y,supply_band='low',resolved_at=date+'T20:10:00+08:00'))
        return day,pd.DataFrame(rows),pd.DataFrame(labels)

    def seed(self,db,day):
        db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)',('forward',day,day+'T20:10:00+08:00',2,0,0,0,0))
        for qid,family,template,subject in [('s','state','hs300_positive_5d','SH000300'),('i','sector','index_beats_hs300_20d','SH000986')]:
            db.execute("INSERT INTO questions(mode,qid,day,created_at,family,template,subject,status) VALUES('forward',?,?,?,?,?,?,'open')",
                (qid,day,day+'T20:10:00+08:00',family,template,subject))
        db.execute("""INSERT INTO questions(mode,qid,day,created_at,family,template,subject,status,outcome,resolved_at)
            VALUES('forward','cold','2026-11-06','2026-11-06T20:10:00+08:00','state','hs300_positive_5d','SH000300','resolved',0,?)""",(day+'T20:00:00+08:00',))
        db.commit()

    def test_mature_replay_and_cold_live_labels_then_idempotent_actual_write(self):
        day,features,labels=self.inputs()
        now=datetime.fromisoformat(day+'T20:20:00+08:00');made=now.replace(minute=25)
        with tempfile.TemporaryDirectory() as directory,closing(connect(Path(directory)/'test.sqlite')) as db:
            self.seed(db,day)
            first=forward.answer(db,day,features,labels,now,clock=lambda:made)
            second=forward.answer(db,day,features,labels,now,clock=lambda:made)
            self.assertEqual((first['forecasts'],second['forecasts']),(2,0))
            probabilities=dict(db.execute('SELECT qid,prob FROM forecasts'))
            self.assertEqual(probabilities,{'s':.5,'i':.98})
            self.assertEqual(db.execute('SELECT DISTINCT made_at FROM forecasts').fetchone()[0],made.isoformat(timespec='microseconds'))
            self.assertEqual(db.execute('SELECT forecasts FROM daily_runs').fetchone()[0],2)

    def test_crossing_deadline_does_not_commit_probabilities(self):
        day,features,labels=self.inputs()
        now=datetime.fromisoformat('2026-11-11T08:59:59+08:00')
        with tempfile.TemporaryDirectory() as directory,closing(connect(Path(directory)/'test.sqlite')) as db:
            self.seed(db,day)
            with self.assertRaises(ValueError):
                forward.answer(db,day,features,labels,now,clock=lambda:now.replace(hour=9,minute=0,second=0))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0],0)

    def test_entry_uses_published_signal_day_after_midnight(self):
        day,features,labels=self.inputs()
        now=datetime.fromisoformat('2026-11-11T08:00:00+08:00')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'test.sqlite'
            with closing(connect(path)) as db:self.seed(db,day)
            with patch.object(forward,'DB',path),patch.object(forward,'released',return_value=True),\
                 patch.object(forward,'prepare',return_value=features) as prepare,\
                 patch.object(forward,'replay_labels',return_value=labels),patch('market.Market'):
                result=forward.main(clock=lambda:now)
            self.assertEqual(result['day'],day)
            self.assertEqual(result['forecasts'],2)
            self.assertEqual(prepare.call_args.args[0],day)


if __name__=='__main__':unittest.main()
