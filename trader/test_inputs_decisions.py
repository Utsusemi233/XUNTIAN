from datetime import datetime
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from trader import inputs,decisions,rules
from tournament import SCHEMA


class DecisionInputs(unittest.TestCase):
    def test_future_forecasts_and_labels_do_not_enter_context(self):
        db=sqlite3.connect(':memory:');db.executescript(SCHEMA)
        cutoff=datetime.fromisoformat('2026-11-05T20:30:00+08:00')
        calendar=['2026-10-30','2026-11-02','2026-11-03','2026-11-04','2026-11-05','2026-11-06']
        for qid,day,due,settled,y in [
            ('old','2026-11-02','2026-11-03','2026-11-03T20:10:00+08:00',1),
            ('late','2026-11-04','2026-11-05','2026-11-05T21:00:00+08:00',0)]:
            made=day+'T20:10:00+08:00'
            db.execute("INSERT INTO questions(mode,qid,day,created_at,family,template,subject,resolve_date,status,resolved_at,outcome) VALUES('forward',?,?,?,'state','test','market',?,'resolved',?,?)",
                (qid,day,made,due,settled,y))
            for name,p in [('baseline',.5),('rule-example',.7)]:
                db.execute("INSERT INTO forecasts VALUES('forward',?,?,?,?,?,0)",(qid,name,p,made,'{}'))
        original=inputs.recent_scores(db,cutoff,calendar)
        db.execute("UPDATE questions SET outcome=1 WHERE qid='late'")
        db.execute("UPDATE forecasts SET prob=.99 WHERE qid='late'")
        self.assertEqual(inputs.recent_scores(db,cutoff,calendar),original)
        db.execute("INSERT INTO questions(mode,qid,day,created_at,family,template,subject) VALUES('forward','today','2026-11-05','2026-11-05T20:10:00+08:00','state','test','market')")
        db.execute("INSERT INTO forecasts VALUES('forward','today','baseline',.5,'2026-11-05T20:11:00+08:00','private text never exported',0)")
        db.execute("INSERT INTO forecasts VALUES('forward','today','future-model',.9,'2026-11-05T20:31:00+08:00','',0)")
        row=inputs.today_questions(db,'2026-11-05',cutoff)[0]
        self.assertEqual(row['probabilities'],{'baseline':.5})
        self.assertNotIn('private text',str(row))

    def context(self):
        return dict(day='2026-11-05',questions=[dict(qid='real-qid',probabilities={'baseline':.5})],
            universe=[dict(symbol='SH510300',kind='etf')],candidates=[],active_cards=[],
            restrictions=dict(excluded_stocks=[]))

    def response(self):
        return dict(actions=[dict(symbol='SH510300',sleeve='core',action='buy',target_weight=.3,
            reason='指数环境支持小仓位',stop_loss='成本回撤5%',take_profit='收益10%',waiting_for='趋势确认',
            stop_loss_pct=-.05,take_profit_pct=.1,max_holding_sessions=20,
            references=[dict(qid='real-qid',forecaster_id='baseline',prob=.5)])],
            diary=['第一句。','第二句。','第三句。'],yesterday_reflection='首次彩排，没有昨日决定。')

    def test_one_paid_call_and_reference_rejection(self):
        db=sqlite3.connect(':memory:');calls=[]
        def call(a,b):calls.append(1);return self.response(),{'total_tokens':20}
        rule=dict(version='v1',body='test')
        first=decisions.decide(db,self.context(),rule,call=call)
        second=decisions.decide(db,self.context(),rule,call=call)
        self.assertEqual((first['status'],second['reused'],len(calls)),('complete',True,1))
        body=self.response();body['actions'][0]['references'][0]['qid']='invented'
        with self.assertRaises(ValueError):decisions.validate(body,self.context())
        body=self.response();body['actions'][0]['sleeve']='short'
        with self.assertRaises(ValueError):decisions.validate(body,self.context())

    def test_failed_response_is_preserved_without_second_call(self):
        db=sqlite3.connect(':memory:');calls=[]
        def call(a,b):calls.append(1);return {'actions':[]},{'total_tokens':20}
        result=decisions.decide(db,self.context(),dict(version='v1'),call=call)
        self.assertEqual(result['status'],'failed')
        decisions.decide(db,self.context(),dict(version='v1'),call=call)
        self.assertEqual(len(calls),1)
        self.assertIn('actions',db.execute('SELECT response_json FROM trader_model_calls').fetchone()[0])

    def test_rule_edit_only_reaches_next_weeks_new_decisions(self):
        db=sqlite3.connect(':memory:')
        now=datetime.fromisoformat('2026-11-10T20:30:00+08:00')
        with patch.object(rules,'DIRECTIVES',Path('fixture-no-directive.md')), patch.object(rules,'text',return_value=('first','Claude file')):
            first=rules.version(db,'2026-11-10',now=now)
        with patch.object(rules,'DIRECTIVES',Path('fixture-no-directive.md')), patch.object(rules,'text',return_value=('second','Claude file')):
            same=rules.version(db,'2026-11-11',now=now)
            later=rules.version(db,'2026-11-16',now=now)
        self.assertEqual(same['version'],first['version'])
        self.assertEqual(later['body'],'second')
        self.assertEqual(later['effective_from'],'2026-11-16')

    def test_model_failure_does_not_stop_control_books(self):
        from contextlib import closing
        from trader import run
        with tempfile.TemporaryDirectory(prefix='controls-') as folder:
            ledger=run.ledger_for(Path(folder)/'books.sqlite',True)
            at=datetime.now(run.TZ);run.initialize(ledger,at)
            context=self.context();context.update(account=ledger.snapshot(run.MODEL_BOOK),short_ready=False,missing=[])
            run.queue_comparators(ledger,context,dict(version='test-v1'),at.isoformat())
            def failed(system,prompt):raise RuntimeError('接口故障样例')
            with closing(sqlite3.connect(ledger.path)) as db:
                result=decisions.decide(db,context,dict(version='test-v1'),call=failed)
                books={r[0] for r in db.execute('SELECT book FROM decisions')}
            self.assertEqual(result['status'],'failed')
            self.assertEqual(books,{run.RULE_BOOK,*run.PORTFOLIOS[2:]})
            self.assertFalse(ledger.snapshot(run.MODEL_BOOK)['orders'])


if __name__=='__main__':unittest.main()
