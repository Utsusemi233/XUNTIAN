import json,sqlite3,unittest
import numpy as np
import pandas as pd

from p1_rejected import CallsPending,rejected_questions,resolve_rejected
from p1_llm import parse_answer

class Market:
    def __init__(self):
        self.calendar=['2024-01-02','2024-01-03','2024-01-04','2024-01-05','2024-01-08']
        source=pd.DataFrame({'open':[10.,10.],'close':[10.,10.],'upper':[11.,11.],
                             'lower':[9.,9.],'volume':[100.,100.],'factor':[1.,1.]},
                            index=['SZ000001','SZ000002'])
        self.frames={d:source.copy() for d in self.calendar}
        self.indices={d:{'open':100.,'close':100.} for d in self.calendar}
    def ready(self,day):return day in self.frames
    def frame(self,day):return self.frames[day]
    def index_bar(self,day,symbol):return self.indices.get(day)

class RejectedTests(unittest.TestCase):
    def setUp(self):
        self.m=Market();self.db=sqlite3.connect(':memory:');self.day='2024-01-02';self.at=self.day+'T20:20:00+08:00'
        self.db.execute('create table questions(mode,qid,day,subject,family,created_at)')
        self.db.execute('create table p1_model_calls(day,forecaster_id,finished_at,status,rejected_json)')
        self.db.executemany('insert into questions values(?,?,?,?,?,?)',[
            ('demo','q1',self.day,'SZ000001','stock',self.day+'T20:10:00+08:00'),
            ('demo','q2',self.day,'SZ000001','event',self.day+'T20:10:00+08:00'),
            ('demo','q3',self.day,'SZ000002','stock',self.day+'T20:10:00+08:00'),
            ('demo','late',self.day,'SZ000002','stock',self.day+'T20:18:00+08:00')])
        self.call('llm-generic','complete',[{'qid':'q1','symbol':'SZ000001'},
                                          {'qid':'q2','symbol':'SZ000001'},
                                          {'qid':'late','symbol':'SZ000002'},
                                          {'qid':'q3','symbol':'SZ000001'}])
        self.call('llm-calm','partial',[{'qid':'q1','symbol':'SZ000001'}])
    def tearDown(self):self.db.close()
    def call(self,who,status,items,at='2024-01-02T20:15:00+08:00'):
        self.db.execute('insert into p1_model_calls values(?,?,?,?,?)',(self.day,who,at,status,json.dumps(items)))
    def drafts(self,at=None,expected=('llm-generic','llm-calm')):
        return rejected_questions(self.db,self.m,self.day,at or self.at,expected,source_mode='demo')

    def test_explicit_ids_deduplicate_and_retain_provenance(self):
        drafts=self.drafts();self.assertEqual(len(drafts),1)
        q=drafts[0];self.assertEqual(q['subject'],'SZ000001');self.assertEqual(q['horizon'],3)
        self.assertEqual(q['rule']['entry_day'],'2024-01-03');self.assertEqual(q['rule']['resolve_day'],'2024-01-05')
        self.assertEqual(q['features']['model_count'],2)
        self.assertEqual(len(q['features']['explicit_rejections']),3)
        self.assertEqual({x['call_status'] for x in q['features']['explicit_rejections']},{'complete','partial'})
        json.dumps(q,allow_nan=False)

    def test_waits_for_every_persona_and_ignores_future_calls(self):
        with self.assertRaises(CallsPending):self.drafts(expected=('llm-generic','llm-calm','llm-stress'))
        self.call('llm-stress','complete',[],at='2024-01-02T20:21:00+08:00')
        with self.assertRaises(CallsPending):self.drafts(expected=('llm-generic','llm-calm','llm-stress'))
        self.assertEqual(len(self.drafts(at='2024-01-02T20:22:00+08:00',expected=('llm-generic','llm-calm','llm-stress'))),1)

    def test_failed_terminal_call_completes_without_creating_rejections(self):
        self.call('llm-stress','failed',[{'qid':'q3','symbol':'SZ000002'}])
        qs=self.drafts(expected=('llm-generic','llm-calm','llm-stress'))
        self.assertEqual([q['subject'] for q in qs],['SZ000001'])

    def test_model_batch_contract_requires_explicit_reject_index(self):
        rows=[{'qid':'q3','subject':'SZ000002','family':'stock'}]
        _,rejected=parse_answer({'answers':[[0,2]],'rejects':[]},rows)
        self.assertEqual(rejected,[])
        _,rejected=parse_answer({'answers':[[0,98]],'rejects':[0]},rows)
        self.assertEqual(rejected,[{'qid':'q3','symbol':'SZ000002'}])
        self.call('llm-stress','complete',rejected)
        qs=self.drafts(expected=('llm-generic','llm-calm','llm-stress'))
        self.assertEqual([q['subject'] for q in qs],['SZ000001','SZ000002'])

    def test_issuance_time_and_input_validation(self):
        for at in ('2024-01-02T20:20:00','2024-01-02T14:00:00+08:00','2024-01-03T09:15:00+08:00'):
            with self.assertRaises(ValueError):self.drafts(at=at)
        self.call('llm-stress','complete',[{'qid':'q3','symbol':'bad'}])
        with self.assertRaises(ValueError):self.drafts(expected=('llm-generic','llm-calm','llm-stress'))

    def test_three_day_net_comparison_and_asof(self):
        rule=self.drafts()[0]['rule'];entry=self.m.frames['2024-01-03'];end=self.m.frames['2024-01-05']
        end.loc['SZ000001','close']=10.03
        self.m.indices['2024-01-05']['close']=100.2
        self.assertEqual(resolve_rejected(self.m,'2024-01-04',rule),'pending')
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),0)
        end.loc['SZ000001','close']=10.05
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),1)
        entry.loc['SZ000001','open']=11.
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'void')

    def test_unsellable_close_and_missing_quotes(self):
        rule=self.drafts()[0]['rule'];end=self.m.frames['2024-01-05']
        end.loc['SZ000001','close']=9.
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'void')
        end.loc['SZ000001','close']=10.;end.loc['SZ000001','lower']=np.nan
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'pending')
        end.loc['SZ000001','lower']=9.;self.m.indices['2024-01-05']['close']=np.nan
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'pending')

    def test_missing_vs_zero_volume(self):
        rule=self.drafts()[0]['rule'];start=self.m.frames['2024-01-03']
        start.loc['SZ000001','volume']=np.nan
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'pending')
        start.loc['SZ000001','volume']=0
        self.assertEqual(resolve_rejected(self.m,'2024-01-05',rule),'void')

if __name__=='__main__':unittest.main()
