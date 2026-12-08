import gzip
import json
import sqlite3
import tempfile
import types
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import forward_ops as ops
import tournament as t
from predictors import Frequencies


class ForwardOperations(unittest.TestCase):
    def test_recovery_collector_uses_signal_date_and_core_settles_star50(self):
        import importlib.util
        path = t.ROOT.parent/'private/research/market-patterns-20261105/forward/paper_daily.py'
        spec = importlib.util.spec_from_file_location('recovery_collector_test',path)
        collector = importlib.util.module_from_spec(spec);spec.loader.exec_module(collector)
        at = datetime.fromisoformat('2026-11-07T08:00:00+08:00')
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return at
        with patch.object(collector,'datetime',Clock), \
             patch.object(collector,'market',return_value=({'SH000688':{'open':100.,'close':102.}},{})) as market, \
             patch.object(collector,'announcements',return_value=[]) as announcements:
            batch = collector.capture(recover=True)
            self.assertEqual(batch['day'],'2026-11-06')
            self.assertEqual(batch['observed_at'],at.isoformat())
            self.assertEqual(market.call_args.args[0],batch['day'])
            self.assertEqual(announcements.call_args.args[0].isoformat(),batch['day'])
            self.assertIn('SH000688',batch['indices'])
        sessions = ['2026-11-06','2026-11-09','2026-11-10','2026-11-11','2026-11-12','2026-11-13']
        actual = types.SimpleNamespace(calendar=sessions,ready=lambda d:True,
            index_bar=lambda d,s:{'open':100.,'close':102.} if s=='SH000688' else None)
        rule = dict(metric='index_return',subject='SH000688',signal_day=sessions[0],horizon=5,
                    price_source='p1_kronos/index_ohlcva.csv',fee=.002,threshold=0)
        with tempfile.TemporaryDirectory() as temp, closing(t.connect(Path(temp)/'star.sqlite')) as db:
            db.execute("INSERT INTO questions(mode,qid,day,family,template,rule,features,status,resolve_date) VALUES('forward','star',?,'state','star50_positive_5d',?,'{}','open',?)",(sessions[0],json.dumps(rule),sessions[-1]))
            settled=t._settle(db,actual,'forward',sessions[-1],sessions[-1]+'T20:10:00+08:00',Frequencies())
            self.assertEqual(settled,(1,0))
            self.assertEqual(db.execute("SELECT outcome FROM questions WHERE qid='star'").fetchone()[0],1)

    def test_midnight_actual_clock_and_deadline_during_preparation(self):
        calendar = ['2026-11-05', '2026-11-06', '2026-11-09', '2026-11-10']
        market = types.SimpleNamespace(calendar=calendar)
        history = Frequencies(); history.observe('stock', 'promotion', {}, 1)
        def make(*args):
            return [dict(family='stock', template='promotion', subject='SZ300001', horizon=1,
                         text='晋级', rule={'metric':'promote'}, features={})]
        at = datetime.fromisoformat('2026-11-07T08:59:00+08:00')
        with tempfile.TemporaryDirectory() as temp, closing(t.connect(Path(temp)/'test.sqlite')) as db:
            result = t.publish(db, market, 'forward', '2026-11-06', history, make=make, clock=lambda:at)
            self.assertEqual(result['forecasts'], 3)
            self.assertEqual(result['published_at'], t._stamp(at))
            self.assertEqual(db.execute('SELECT resolve_date FROM questions').fetchone()[0], '2026-11-09')
            clocks = iter([at, at.replace(hour=9, minute=0)])
            db.execute('DELETE FROM daily_runs'); db.execute('DELETE FROM questions'); db.execute('DELETE FROM forecasts'); db.commit()
            with self.assertRaises(ValueError):
                t.publish(db, market, 'forward', '2026-11-06', history, make=make, clock=lambda:next(clocks))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0], 0)
            with self.assertRaises(ValueError):
                t.publish(db, market, 'forward', '2026-11-06', history, make=make,
                          clock=lambda:datetime.fromisoformat('2026-11-09T08:00:00+08:00'))

    def test_recovery_once_then_missed_and_completed_backup_retry(self):
        calendar = ['2026-10-30', '2026-11-05', '2026-11-06', '2026-11-09', '2026-11-10']
        now = datetime.fromisoformat('2026-11-06T20:40:00+08:00')
        market = types.SimpleNamespace(ready=lambda day:True)
        with tempfile.TemporaryDirectory() as temp, closing(t.connect(Path(temp)/'test.sqlite')) as db, \
             patch.object(t, '_calendar', return_value=calendar), patch('market.Market', return_value=market), \
             patch.object(t, '_daily', side_effect=RuntimeError('source unavailable')) as daily, \
             patch.object(t, 'running_daily', return_value=None) as active:
            self.assertEqual(t.recover_daily(db, now-timedelta(minutes=1))['status'], '未到补跑窗口')
            active.return_value = 12345
            self.assertEqual(t.recover_daily(db, now)['pid'],12345)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM daily_recovery').fetchone()[0],0)
            active.return_value = None
            with self.assertRaises(RuntimeError):t.recover_daily(db, now)
            self.assertEqual(t.recover_daily(db, now+timedelta(hours=10))['status'], '已补跑一次')
            self.assertEqual(daily.call_count, 1)
            expired = t.recover_daily(db, now.replace(hour=9)+timedelta(days=1))
            self.assertEqual(expired['missed'], ['2026-11-06'])
            self.assertEqual(db.execute('SELECT status FROM daily_recovery').fetchone()[0], 'missed')
            db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)', ('forward','2026-11-06',t._stamp(now),0,0,0,0,0)); db.commit()
            with patch.object(t, 'backup_forward', return_value={'rows':{}}) as backup:
                t.recover_daily(db, now+timedelta(hours=1))
                backup.assert_called_once()
            self.assertEqual(daily.call_count, 1)

    def test_two_backups_include_persona_context_and_rotate_after_both_succeed(self):
        with tempfile.TemporaryDirectory() as temp, closing(t.connect(Path(temp)/'source.sqlite')) as db:
            roots = [Path(temp)/'primary', Path(temp)/'mirror']
            with db:
                for mode in ('forward','replay'):
                    db.execute('INSERT INTO questions(mode,qid,day) VALUES(?,?,?)',(mode,'q','2026-11-06'))
                    db.execute('INSERT INTO forecasts VALUES(?,?,?,?,?,?,?)',(mode,'q','baseline',.6,'2026-11-06T20:12:00+08:00','',0))
                    db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)',(mode,'2026-11-06','now',1,1,0,0,0))
                db.execute('CREATE TABLE p1_model_calls(day TEXT,batch_at TEXT,model TEXT,prompt_version TEXT)')
                db.executemany('INSERT INTO p1_model_calls VALUES(?,?,?,?)', [('2026-11-06','batch','mimo','version'),('2026-10-01','old','mimo','old')])
            for root in roots:
                root.mkdir()
                for n in range(31):
                    day = (datetime(2026,10,1)+timedelta(days=n)).strftime('%Y%m%d')
                    (root/f'forward-{day}.sqlite').write_text('previous')
            result = ops.backup_forward(db, '2026-11-06', roots)
            dumps = []
            for root in roots:
                self.assertEqual(len(list(root.glob('forward-*.sqlite'))),30)
            for path in result['paths']:
                with closing(sqlite3.connect(path)) as backup:
                    self.assertEqual(backup.execute('SELECT mode FROM questions').fetchall(), [('forward',)])
                    self.assertEqual(backup.execute('SELECT prompt_version FROM p1_model_calls').fetchall(), [('version',)])
                    dumps.append(list(backup.iterdump()))
            self.assertEqual(*dumps)
            broken = Path(temp)/'blocked'; broken.write_text('file instead of directory')
            with self.assertRaises(OSError):ops.backup_forward(db,'2026-11-09',[roots[0],broken])
            self.assertEqual(len(list(roots[0].glob('forward-*.sqlite'))),31)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM forecasts WHERE mode='forward'").fetchone()[0],1)
            ops.backup_forward(db,'2026-11-09',roots)
            self.assertEqual(len(list(roots[0].glob('forward-*.sqlite'))),30)


if __name__ == '__main__':unittest.main()
