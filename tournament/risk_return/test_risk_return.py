"""Only the new execution semantics and chronological label boundary."""
import sys
from pathlib import Path
import unittest
import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from risk_return import (settlement_detail,frequency_forecasts,_amplitude,IndexData,
    _forward_transaction,SCHEMA,QUESTION_COLUMNS,RISK_TEMPLATES,RETURN_TEMPLATES,daily)
from rule_state import Environment


class ToyMarket:
    mode='replay'
    calendar=['2026-01-05','2026-01-06','2026-01-07','2026-01-08','2026-01-09','2026-01-12']
    def __init__(self):
        self.frames={d:pd.DataFrame([dict(open=100.,high=108.,low=99.,close=101.,prev_close=100.,
            upper=110.,factor=1.,volume=100.)],index=['SH600000']) for d in self.calendar}
    def ready(self,day):return day in self.frames
    def frame(self,day):return self.frames[day]


class ToyIndices:
    def __init__(self,market):
        self.rows={(d,s):dict(open=100.,high=110.,low=98.,close=100.)
            for d in market.calendar for s in ('SH000300','SH000852')}
    def bar(self,market,day,symbol):return self.rows.get((day,symbol))


class RiskReturnTests(unittest.TestCase):
    def setUp(self):self.m=ToyMarket();self.i=ToyIndices(self.m);self.signal=self.m.calendar[0]
    def rule(self,metric,horizon=5,**extra):
        return dict(signal_day=self.signal,horizon=horizon,subject='SH000300',metric=metric,threshold=-.03,**extra)
    def resolve(self,rule,asof=None):return settlement_detail(self.m,asof or self.m.calendar[-1],rule,indices=self.i)
    def test_entry_adverse_is_not_peak_to_trough(self):
        # 110->98 is >3%, but entry 100->98 is only 2%.
        r=self.rule('entry_adverse');self.assertEqual(self.resolve(r)['outcome'],0)
        self.i.rows[self.m.calendar[3],'SH000300']['low']=96.
        self.assertEqual(self.resolve(r)['outcome'],1)
        self.i.rows[self.m.calendar[3],'SH000300']['low']=97.
        self.assertEqual(self.resolve(r)['outcome'],0)
        self.assertEqual(self.resolve(r,self.m.calendar[4])['status'],'pending')
    def test_fixed_endpoint_no_late_shift(self):
        r=self.rule('index_return_below',fee=0.)
        self.i.rows[self.m.calendar[-1],'SH000300']['close']=96.
        result=self.resolve(r,'2026-02-01')
        self.assertEqual(result['resolve_date'],self.m.calendar[5]);self.assertEqual(result['outcome'],1)
        del self.i.rows[self.m.calendar[2],'SH000300']
        self.assertEqual(self.resolve(self.rule('entry_adverse'))['status'],'pending')
    def test_amplitude_uses_exact_previous_close(self):
        self.i.rows[self.signal,'SH000300']['close']=80.
        self.assertAlmostEqual(_amplitude(self.m,self.m.calendar[1],self.i),12./80)
        r=self.rule('amplitude',horizon=1);r['threshold']=12./80
        self.assertEqual(self.resolve(r)['outcome'],0)
    def test_stock_execution_and_fee(self):
        for horizon in (1,2):
            r=self.rule('stock_net_positive',horizon=horizon,fee=.002,paper_eligible=horizon==2)
            r['subject']='SH600000';d=self.resolve(r)
            self.assertEqual(d['outcome'],1);self.assertAlmostEqual(d['net_return'],.008)
            self.assertEqual(d['paper_eligible'],horizon==2)
        self.m.frames[self.m.calendar[2]].loc['SH600000','close']=100.2
        self.assertEqual(self.resolve(r)['outcome'],0)
        self.m.frames[self.m.calendar[2]].loc['SH600000','close']=101.
        self.m.frames[self.m.calendar[1]].loc['SH600000','open']=110.
        self.assertEqual(self.resolve(r)['resolution_note'],'opening_limit')
        end_frame=self.m.frames.pop(self.m.calendar[2])
        self.assertEqual(self.resolve(r)['resolution_note'],'opening_limit')
        self.m.frames[self.m.calendar[2]]=end_frame
        self.m.frames[self.m.calendar[1]].loc['SH600000','open']=100.
        self.m.frames[self.m.calendar[1]].loc['SH600000','upper']=np.nan
        self.assertEqual(self.resolve(r)['status'],'pending')
        self.m.frames[self.m.calendar[1]].loc['SH600000','volume']=0.
        self.assertEqual(self.resolve(r)['resolution_note'],'entry_nontrading')
    def test_mature_labels_only_and_own_return_template(self):
        days=self.m.calendar[:3];template='net_return_positive_2d'
        q=[dict(qid=str(n),mode='replay',day=d,created_at=d+'T20:10:01+08:00',family='stock',
            template=template,features={'height':1,'band':10},status='resolved',outcome=1-n%2,
            resolved_at=self.m.calendar[n+1]+'T20:10:00+08:00') for n,d in enumerate(days)]
        predictions=frequency_forecasts(q,Environment([]))
        self.assertIsNone(q[0]['base_rate']);self.assertEqual(q[1]['base_rate'],1.)
        self.assertEqual(q[2]['base_rate'],.5)
        self.assertFalse(any(p['qid']=='0' for p in predictions))
    def test_csv_fields_merge_without_losing_ohlc(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            a=Path(folder)/'a.csv';b=Path(folder)/'b.csv'
            pd.DataFrame([dict(timestamp=self.signal,symbol='SH000300',open=100,high=105,low=98,close=101)]).to_csv(a,index=False)
            pd.DataFrame([dict(day=self.signal,symbol='SH000300',open=100,close=101)]).to_csv(b,index=False)
            row=IndexData(a,b).bar(self.m,self.signal,'SH000300')
            self.assertEqual(row['low'],98);self.assertEqual(row['high'],105)
    def test_forward_owns_probabilities_and_is_idempotent(self):
        import sqlite3,json
        from datetime import datetime,timedelta
        from unittest.mock import patch
        db=sqlite3.connect(':memory:');db.executescript(SCHEMA)
        db.execute('CREATE TABLE daily_runs(mode TEXT,day TEXT,published_at TEXT,issued INT,forecasts INT,resolved INT,void INT,cold_start INT)')
        for day in self.m.calendar[:2]:db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)',('forward',day,day+'T20:10:00+08:00',0,0,0,0,0))
        oldday='2025-12-31';templates=RISK_TEMPLATES+RETURN_TEMPLATES
        env=Environment([dict(date=d,data_source='daily_ohlc',available_at=d+'T15:00:00+08:00',
            breadth=.5,yesterday_limit_mean_return=.01,max_height=2,turnover_change_5d=.1)
            for d in [oldday,*self.m.calendar]])
        for template in templates:
            family='state' if template in RISK_TEMPLATES else 'stock'
            for n in range(16):
                features=dict(height=1 if n<8 else 2,band=10,cap_bin='<50亿',state='普通')
                row=dict(mode='replay',qid=f'{template}:{n}',day=oldday,created_at=oldday+'T20:10:01+08:00',
                    family=family,template=template,subject='SH600000',text='',rule='{}',features=json.dumps(features),
                    horizon_days=1,resolve_date='2026-01-02',base_rate=None,status='resolved',outcome=int(n<8),
                    resolved_at='2026-01-02T20:10:00+08:00',resolution_note=None)
                db.execute('INSERT INTO questions VALUES('+','.join('?' for _ in QUESTION_COLUMNS)+')',[row[c] for c in QUESTION_COLUMNS])
        db.commit();drafts=[]
        for template in templates:
            risk=template in RISK_TEMPLATES;horizon=1 if template==RISK_TEMPLATES[1] or template==RETURN_TEMPLATES[0] else 2 if not risk else 5
            metric='amplitude' if template==RISK_TEMPLATES[1] else 'entry_adverse' if risk else 'stock_net_positive'
            rule=self.rule(metric,horizon=horizon,fee=.002,paper_eligible=horizon==2);rule['_risk_return']=True
            if not risk:rule['subject']='SH600000'
            drafts.append(dict(family='state' if risk else 'stock',template=template,subject=rule['subject'],text='',
                rule=rule,horizon=horizon,features=dict(height=1,band=10,cap_bin='<50亿',state='普通')))
        at=datetime.fromisoformat(self.signal+'T20:11:00+08:00')
        def clock():
            nonlocal at
            at+=timedelta(microseconds=1);return at
        ml={t:('ml-lgbm',.6,'test fixed model') for t in RISK_TEMPLATES}
        with patch('risk_return.risk_return_questions',return_value=drafts):
            first=_forward_transaction(db,self.m,self.signal,self.i,env,ml,clock)
            second=_forward_transaction(db,self.m,self.signal,self.i,env,ml,clock)
        self.assertEqual((first['issued'],first['forecasts']),(5,15));self.assertEqual(second['forecasts'],0)
        rows=db.execute("SELECT q.family,f.forecaster_id,f.prob FROM questions q JOIN forecasts f USING(mode,qid)").fetchall()
        self.assertEqual({r['forecaster_id'] for r in rows if r['family']=='state'},{'baseline','rule-state','ml-lgbm'})
        probs={r['forecaster_id']:r['prob'] for r in rows if r['family']=='stock'}
        self.assertGreater(probs['rule-promote'],probs['baseline'])
        run=db.execute('SELECT issued,forecasts FROM daily_runs WHERE day=?',(self.signal,)).fetchone()
        self.assertEqual(tuple(run),(5,15))
        # Late settlement keeps its original endpoint and does not create questions.
        late=lambda:datetime.fromisoformat('2026-01-08T10:00:00+08:00')
        result=_forward_transaction(db,self.m,self.m.calendar[1],self.i,env,ml,late)
        self.assertEqual(result['issued'],0);self.assertEqual(result['resolved'],2)
        self.assertEqual(_forward_transaction(db,self.m,self.m.calendar[1],self.i,env,ml,late)['resolved'],0)
    def test_daily_disabled_and_before_start_do_not_open_database(self):
        from unittest.mock import patch
        with patch('risk_return.sqlite3.connect',side_effect=AssertionError('must not open DB')):
            self.assertEqual(daily()['status'],'p1_disabled')
            # Run date for this assignment is 2026-11-06; actual clock, no backfill.
            from datetime import datetime
            if datetime.now().date().isoformat()<'2026-11-10':
                self.assertEqual(daily(enabled=True)['status'],'before_p1_start')


if __name__=='__main__':unittest.main()
