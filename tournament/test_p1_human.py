import importlib.util
import copy
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

spec=importlib.util.spec_from_file_location('p1_human_tested',Path(__file__).with_name('p1_human.py'))
human=importlib.util.module_from_spec(spec);spec.loader.exec_module(human)


class HumanTest(unittest.TestCase):
    def test_conflicting_direct_and_formal_labels_abstain(self):
        forecasts=[{'qid':'q','forecaster_id':'human-j','prob':.65}];stats={}
        human.merge_label_forecasts(forecasts,[{'qid':'q','forecaster_id':'human-j','prob':.35}],stats)
        self.assertEqual(forecasts,[]);self.assertEqual(stats['conflicting_direct_and_label'],1)
    def test_phase_gate_prevents_forward_preparation(self):
        with patch.object(human.p1_phase,'released',return_value=False):
            result=human.prepare('2026-11-06',mode='forward')
        self.assertEqual(result['status'],'p1_not_released')

    def test_source_seen_is_not_database_folder_timestamp(self):
        candidate={'source_refs':[{'path':'E:/validation-20261022T153728Z/messages.sqlite'},
                                  {'firstCollectedAt':'2026-10-28T11:40:04+08:00'}]}
        self.assertEqual(human._seen(candidate).isoformat(),'2026-10-28T11:40:04+08:00')

    def test_only_matching_unconditional_question(self):
        self.assertEqual(human.predicate('测试股份明天涨停','测试股份'),('next_close_limit',True))
        self.assertEqual(human.predicate('测试股份明天不会涨停','测试股份'),('next_close_limit',False))
        self.assertIsNone(human.predicate('如果明天测试股份涨停','测试股份'))
        self.assertIsNone(human.predicate('测试股份明天不会一字','测试股份'))
        self.assertIsNone(human.predicate('测试股份今天涨停，明天市场低开','测试股份'))
        claim={'symbol':'SZ000001','metric':'next_open_positive','direction':True,
               'at':human.stamp('2026-11-06T11:00:00+08:00'),'seen':human.stamp('2026-11-06T11:01:00+08:00')}
        question={'qid':'q','subject':'SZ000001','created_at':'2026-11-06T20:10:00+08:00',
                  'rule':{'metric':'open_above_prev_close','horizon':1,'signal_day':'2026-11-06','threshold':.02}}
        matching,new=human.match_questions([question],[claim],[],'2026-11-06','2026-11-09')
        self.assertEqual(matching,[])
        self.assertEqual(new[0]['template'],'j_next_open_positive')
        self.assertEqual(new[0]['rule']['threshold'],0)

    def test_forward_only_mature_same_state_calibration(self):
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE questions(mode TEXT,qid TEXT,status TEXT,outcome INT,resolved_at TEXT)')
        mood={'participants':20,'ratios':{k:.02 for k in human.MOODS}}
        previous=[]
        for i,y in enumerate([0,0,0,1,0]):
            qid='p'+str(i);db.execute('INSERT INTO questions VALUES(?,?,?,?,?)',('forward',qid,'resolved',y,'2026-11-04T20:00:00+08:00'))
            previous.append({'day':f'2026-10-{20+i:02}','recorded_at':'2026-10-25T20:11:00+08:00',
                'bins':[1,1,1,1],'questions':[{'qid':qid,'template':'breadth_over_half'}]})
        db.execute('INSERT INTO questions VALUES(?,?,?,?,?)',('replay','history','resolved',1,'2026-11-04T20:00:00+08:00'))
        previous.append({'day':'2026-10-28','recorded_at':'2026-10-28T20:11:00+08:00','bins':[1,1,1,1],
                         'questions':[{'qid':'history','template':'breadth_over_half'}]})
        question={'qid':'current','family':'state','template':'breadth_over_half','created_at':'2026-11-06T20:10:00+08:00'}
        mood['latest_observed_at']='2026-11-06T20:09:00+08:00'
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'state.json';path.write_text(json.dumps(previous),encoding='utf8')
            with patch.object(human,'CROWD_STATE',path):
                out=human.crowd_calibrated(db,'2026-11-06',human.stamp(question['created_at']),[question],mood,human.stamp('2026-11-06T20:11:00+08:00'))
        self.assertEqual(out[0]['mature_N'],5)
        self.assertAlmostEqual(out[0]['prob'],2/7)
        db.close()

    def test_before_question_cutoff_is_strict(self):
        def message(sender,at,text):
            return {'sender':sender,'at':human.stamp(at),'seen':human.stamp(at),'text':text}
        rows=[message('a','2026-11-06T20:00:00+08:00','股票满仓'),
              message('a','2026-11-06T20:01:00+08:00','股票满仓'),
              message('b','2026-11-06T20:11:00+08:00','股票满仓')]
        class Stub:
            def load_messages(self):return rows,[],{}
            def polarity(self,text):return 'positive',1
        with patch.object(human,'_crowd_loader',return_value=Stub()):
            _,_,mood=human.crowd_claims('2026-11-06',human.stamp('2026-11-06T20:10:00+08:00'),{},set())
        self.assertEqual(mood['participants'],1)
        self.assertEqual(mood['counts']['greed'],1)

    def test_publish_uses_mature_baseline_and_updates_counts_once(self):
        now=datetime.now(human.TZ);day=now.date().isoformat();stamp=now.isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            dbpath=Path(tmp)/'tournament.sqlite';db=sqlite3.connect(dbpath)
            db.executescript('''
                CREATE TABLE questions(mode TEXT,qid TEXT,day TEXT,created_at TEXT,family TEXT,template TEXT,subject TEXT,
                    text TEXT,rule TEXT,features TEXT,horizon_days INTEGER,resolve_date TEXT,base_rate REAL,
                    status TEXT,outcome INTEGER,resolved_at TEXT,resolution_note TEXT,PRIMARY KEY(mode,qid));
                CREATE TABLE forecasts(mode TEXT,qid TEXT,forecaster_id TEXT,prob REAL,made_at TEXT,note TEXT,tokens INT,
                    PRIMARY KEY(mode,qid,forecaster_id));
                CREATE TABLE forecasters(forecaster_id TEXT PRIMARY KEY,kind TEXT,version TEXT,notes TEXT);
                CREATE TABLE daily_runs(mode TEXT,day TEXT,published_at TEXT,issued INTEGER,forecasts INTEGER,
                    resolved INTEGER,void INTEGER,cold_start INTEGER,PRIMARY KEY(mode,day));''')
            db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)',('forward',day,stamp,10,40,0,0,0))
            for i,(mode,y,resolved) in enumerate([('replay',1,'2026-01-01T12:00:00+08:00'),
                  ('forward',1,'2026-01-02T12:00:00+08:00'),('forward',0,'2026-01-03T12:00:00+08:00'),
                  ('forward',1,'2099-01-01T12:00:00+08:00'),('easyk-reference',1,'2026-01-01T12:00:00+08:00')]):
                db.execute('INSERT INTO questions(mode,qid,family,template,status,outcome,resolved_at) VALUES(?,?,?,?,?,?,?)',
                           (mode,'old'+str(i),'human','j_next_close_limit','resolved',y,resolved))
            db.execute('INSERT INTO questions(mode,qid,day,created_at,family,template,status) VALUES(?,?,?,?,?,?,?)',
                       ('forward','existing',day,stamp,'stock','promote','open'));db.commit();db.close()
            item={'qid':day+':human:j_next_close_limit:SZ000001','template':'j_next_close_limit','subject':'SZ000001',
                  'rule':{'metric':'promote','subject':'SZ000001','signal_day':day,'horizon':1},
                  'resolve_date':'2099-01-02','made_at':(now-timedelta(hours=1)).isoformat(),
                  'source_observed_at':(now-timedelta(minutes=59)).isoformat(),'prob':.65}
            prepared={'status':'prepared','day':day,'deadline':(now+timedelta(hours=3)).isoformat(),
              'source_cutoff':stamp,'crowd_mood':{'participants':0},'crowd_bins':None,'state_questions':[],
              'new_human_questions':[item],'same_question_forecasts':[{'qid':'existing','forecaster_id':'human-crowd',
                'prob':.6,'made_at':stamp,'mapping':'test'}], 'j_coverage':{},'formal_label_coverage':{},'crowd_coverage':{}}
            with patch.object(human,'DB',dbpath),patch.object(human,'CROWD_STATE',Path(tmp)/'states.json'), \
                 patch.object(human.p1_phase,'released',return_value=True), \
                 patch.object(human,'prepare',side_effect=lambda *a,**k:copy.deepcopy(prepared)):
                first=human.publish_forward(day);second=human.publish_forward(day)
            db=sqlite3.connect(dbpath)
            self.assertEqual(db.execute('SELECT issued,forecasts FROM daily_runs').fetchone(),(11,43))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM questions WHERE qid=?",(item['qid'],)).fetchone()[0],1)
            self.assertAlmostEqual(db.execute("SELECT prob FROM forecasts WHERE qid=? AND forecaster_id='baseline'",(item['qid'],)).fetchone()[0],2/3)
            self.assertEqual((first['new_human_questions'],first['forecasts_written']),(1,2))
            self.assertEqual((second['new_human_questions'],second['forecasts_written']),(0,0));db.close()


if __name__=='__main__':unittest.main()
