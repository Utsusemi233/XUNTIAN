"""The installed evening entry routes Sunday's v4 using Friday's close."""
from datetime import datetime
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import sqlite3
import json
import sys
import unittest
from unittest.mock import patch

from trader import evening


class WeekendRevision(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();self.here=Path(self.temp.name)/'trader';self.here.mkdir()

    def tearDown(self):self.temp.cleanup()

    def invoke(self, at, latest='2026-11-06', existing=None, background=None, archive_only=False):
        clock=datetime.fromisoformat(at)
        def run(script,*args,**kwargs):
            if script=='-m':return background or {'exit':0,'result':{'status':'ok'}}
            return {'exit':0,'result':{'status':'complete','reused':True}}
        with patch.object(evening, 'datetime', wraps=datetime) as time, \
                patch.object(evening, 'current_day', return_value=latest), \
                patch.object(evening, 'HERE',self.here), \
                patch.object(evening, 'model_state',return_value=existing), \
                patch.object(evening.sys, 'argv',['evening.py']+(['--public-archives-only'] if archive_only else [])), \
                patch.object(evening, 'step', side_effect=run) as step:
            time.now.return_value=clock
            result=evening.main()
            return result,step.call_args_list

    def test_sunday_and_monday_recovery_use_frozen_input_and_same_revision(self):
        for at in ('2026-11-08T21:05:00+08:00','2026-11-09T08:59:59+08:00'):
            for state in (None,'started','failed','complete'):
                with self.subTest(at=at,state=state):
                    result,calls=self.invoke(at,existing=state)
                    self.assertEqual(result['revision'],'v4')
                    self.assertEqual(result['previous'],state)
                    self.assertEqual(len(calls),1)
                    self.assertEqual(calls[0].args,(self.here/'run.py','daily','--day','2026-11-06','--revision','v4'))
                    self.assertEqual(calls[0].kwargs,{'python':evening.PAPER})

    def test_archive_only_flag_is_preserved(self):
        _,calls=self.invoke('2026-11-08T21:05:00+08:00',archive_only=True)
        self.assertEqual(calls[0].args[-1],'--public-archives-only')

    def test_model_state_uses_revision_key(self):
        with closing(sqlite3.connect(self.here/'books.sqlite')) as db,db:
            db.execute('CREATE TABLE trader_model_calls(purpose TEXT,day TEXT,status TEXT)')
            db.executemany('INSERT INTO trader_model_calls VALUES(?,?,?)',[
                ('daily','2026-11-06','complete'),('daily-v2','2026-11-06','failed')])
        with patch.object(evening,'HERE',self.here):
            self.assertEqual(evening.model_state('2026-11-06'),'complete')
            self.assertEqual(evening.model_state('2026-11-06','daily-v2'),'failed')

    def test_production_request_and_review_are_recorded_once(self):
        from trader import decisions,screenplay
        with patch.object(sys,'path',[str(evening.WORK/'j-brain'),*sys.path]):
            import model_io
        ledger=SimpleNamespace(path=self.here/'books.sqlite')
        plan=dict(scenarios=[dict(id='A',premise='承接',probability=100)])
        with closing(sqlite3.connect(ledger.path)) as db,db:
            db.execute('CREATE TABLE books(id TEXT,state TEXT)')
            db.execute('INSERT INTO books VALUES(?,?)',(screenplay.BOOK,json.dumps(dict(screenplay_plan=plan))))
        report=dict(day='2026-11-09',plan_id='daily:test',execution={},matched=[])
        at=datetime.fromisoformat('2026-11-09T21:05:00+08:00')
        usage={'completion_tokens_details':{'reasoning_tokens':123}}
        with patch.object(model_io,'call',return_value=({'summary':'缺观测，继续等成交确认。'},usage)) as transport:
            first=screenplay.evening_review(ledger,report,at,call=decisions.pro)
            second=screenplay.evening_review(ledger,report,at,call=decisions.pro)
        self.assertEqual(first,second)
        self.assertEqual(first['status'],'complete')
        transport.assert_called_once()
        self.assertEqual(transport.call_args.kwargs,dict(model_id='mimo-v2.6-pro',max_tokens=None,thinking='enabled',timeout=300))
        with closing(sqlite3.connect(ledger.path)) as db:
            record=json.loads(db.execute("SELECT usage_json FROM trader_model_calls WHERE purpose='evening-review'").fetchone()[0])
        self.assertEqual(record['reasoning_tokens'],123)

    def test_module_step_has_explicit_workspace(self):
        with patch.object(evening.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout='{"status":"ok"}\n',stderr='')) as run:
            result=evening.step('-m','trader.data.sources.market_background.daily','--day','2026-11-06',python=evening.SOURCES,cwd=evening.WORK)
        self.assertEqual(run.call_args.args[0],[evening.SOURCES,'-B','-X','utf8','-m','trader.data.sources.market_background.daily','--day','2026-11-06'])
        self.assertEqual(run.call_args.kwargs['cwd'],evening.WORK);self.assertEqual(result['result']['status'],'ok')

    def test_v31_manual_release_and_unchanged_automatic_sunday_window(self):
        from trader import run
        self.assertEqual(run.decision_window('2026-11-06','v2')[0],datetime.fromisoformat('2026-11-07T14:20:00+08:00'))
        for at in ('2026-11-07T21:05:00+08:00','2026-11-08T08:59:59+08:00','2026-11-08T21:04:59+08:00','2026-11-09T09:00:00+08:00'):
            with self.subTest(at=at):
                result,calls=self.invoke(at)
                self.assertEqual(calls,[])
                self.assertNotIn('revision',result)

    def test_missing_friday_core_does_not_issue_revision(self):
        result,calls=self.invoke('2026-11-08T21:05:00+08:00',latest='2026-11-05')
        self.assertEqual(result['status'],'revision_core_not_published')
        self.assertEqual(calls,[])

    def test_missing_monday_core_still_runs_that_days_settlement(self):
        result,calls=self.invoke('2026-11-09T21:05:00+08:00',latest='2026-11-06')
        self.assertEqual(result['status'],'current_core_not_published')
        self.assertEqual([c.args for c in calls],[(self.here/'run.py','settle','--day','2026-11-09')])


if __name__=='__main__':
    unittest.main()
