"""Prefix boundaries, raw path probabilities, fixed settlement and P1 gating."""
import contextlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import tempfile
import sqlite3
import json
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
import p1_kronos as k


class KronosAdapter(unittest.TestCase):
    def setUp(self):
        self.days=pd.bdate_range('2025-01-02',periods=130).strftime('%Y-%m-%d').tolist()
        self.frame=pd.DataFrame([dict(symbol=s,timestamp=d,open=100.,high=102.,low=99.,close=101.,volume=1000.,amount=100000.)
            for s in k.SYMBOLS for d in self.days])

    def paths(self):
        a=np.zeros((3,32,5,6),np.float32)
        a[:,:,:,0]=100.;a[:,:,:,1]=120.;a[:,:,:,2]=80.;a[:,:,:,3]=100.;a[:,:,:,4:]=1000.
        a[0,:,-1,3]=105.;a[1,:16,-1,3]=110.;a[1,16:,-1,3]=90.
        return a

    def test_future_prices_cannot_enter_prefix(self):
        day=self.days[119]
        a,future=k.prepare_prefix(self.frame,day,self.days)
        changed=self.frame.copy();changed.loc[changed['timestamp']>day,'close']=777.
        b,future2=k.prepare_prefix(changed,day,self.days)
        pd.testing.assert_frame_equal(a,b)
        self.assertEqual(future,self.days[120:125]);self.assertEqual(future,future2)
        self.assertEqual(len(a),360)

    def test_missing_session_not_replaced_by_older_bar(self):
        frame=self.frame.loc[~((self.frame['symbol']=='SH000300')&(self.frame['timestamp']==self.days[110]))]
        with self.assertRaises(ValueError):k.prepare_prefix(frame,self.days[120],self.days)

    def test_raw_path_event_probability_and_independent_excess(self):
        p,n=k.path_probabilities(self.paths())
        self.assertEqual(n,{s:32 for s in k.SYMBOLS})
        self.assertEqual(p[k.TEMPLATES[0]],.98)
        self.assertEqual(p[k.TEMPLATES[1]],.5)
        self.assertEqual(p[k.TEMPLATES[2]],.02)  # flat price loses the 0.2% fee

    def test_invalid_paths_retained_without_resampling(self):
        paths=self.paths();paths[0,:17,:,0]=-1.;original=paths.copy()
        p,n=k.path_probabilities(paths)
        self.assertEqual(n['SH000300'],15)
        self.assertIsNone(p[k.TEMPLATES[0]]);self.assertIsNone(p[k.TEMPLATES[1]])
        np.testing.assert_array_equal(paths,original)

    def test_sampler_retains_distinct_samples(self):
        def prepare(frame,calendar,day,lookback,missing):
            groups=[frame.loc[frame.symbol==s,k.FIELDS] for s in k.SYMBOLS]
            timestamps=[pd.Series(pd.to_datetime(frame.loc[frame.symbol==s,'timestamp'])) for s in k.SYMBOLS]
            return list(k.SYMBOLS),groups,timestamps,pd.Series(pd.to_datetime(calendar.timestamp)),[]
        def predict(frames,times,future,**kwargs):
            self.assertEqual(kwargs['sample_count'],1);self.assertEqual(len(frames),96)
            return [pd.DataFrame(dict(open=[100.]*5,high=[300.]*5,low=[1.]*5,close=[100.+i]*5,volume=[100.]*5,amount=[10000.]*5)) for i in range(96)]
        torch=SimpleNamespace(manual_seed=lambda seed:None,inference_mode=contextlib.nullcontext,cuda=SimpleNamespace(synchronize=lambda:None))
        s=object.__new__(k.Sampler);s.torch=torch;s.consumer=SimpleNamespace(prepare=prepare);s.predictor=SimpleNamespace(predict_batch=predict)
        paths,_,_=s.predict(self.frame,self.days[119],self.days)
        self.assertEqual(paths.shape,(3,32,5,6))
        np.testing.assert_array_equal(paths[0,:,-1,3],np.arange(100.,132.))
        np.testing.assert_array_equal(paths[1,:,-1,3],np.arange(132.,164.))

    def test_star50_settlement_does_not_move_when_late(self):
        m=SimpleNamespace(calendar=self.days)
        rule=next(k.p1_questions(m,self.days[119]))['rule']
        self.assertEqual(k.resolve_p1(m,self.days[123],rule,self.frame),'pending')
        self.assertEqual(k.resolve_p1(m,self.days[124],rule,self.frame),1)
        self.assertEqual(k.resolve_p1(m,self.days[129],rule,self.frame),1)

    def test_formal_forward_closed_until_p1(self):
        with self.assertRaises(ValueError):k.forward('2026-11-06',[])
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime.fromisoformat('2026-11-10T20:12:00+08:00')
        with patch.object(k,'datetime',Clock),patch.object(k,'_phase_released',return_value=False),patch.object(k,'refresh_inputs') as refresh:
            with self.assertRaises(ValueError):k.forward('2026-11-10',[])
            refresh.assert_not_called()

    def test_daily_disabled_and_real_date_gate_do_not_open_db(self):
        self.assertEqual(k.daily()['status'],'p1_disabled')
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime.fromisoformat('2026-11-06T20:12:00+08:00')
        with patch.object(k,'datetime',Clock):
            self.assertEqual(k.daily(enabled=True,db_path=Path('does-not-exist.sqlite'))['status'],'before_p1_start')

    def test_daily_settles_after_refresh_and_deduplicates_counts(self):
        from tournament import SCHEMA
        sessions=pd.bdate_range('2026-10-26',periods=20).strftime('%Y-%m-%d').tolist()
        day='2026-11-10';i=sessions.index(day)
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime.fromisoformat(day+'T20:12:00+08:00')
        frame=pd.DataFrame([dict(symbol=s,timestamp=d,open=100.,high=102.,low=99.,close=101.,volume=1000.,amount=100000.)
            for s in k.SYMBOLS for d in sessions])
        info=dict(day=day,generated_at=day+'T20:12:00+08:00',probabilities=dict(zip(k.TEMPLATES,[.6,.4,.7])),valid_paths={s:32 for s in k.SYMBOLS})
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'test.sqlite';db=sqlite3.connect(path);db.executescript(SCHEMA)
            db.execute('INSERT INTO daily_runs VALUES(?,?,?,?,?,?,?,?)',('forward',day,day+'T20:10:00+08:00',3,0,0,0,0))
            for j,template in enumerate(k.TEMPLATES):
                db.execute('INSERT INTO questions(mode,qid,day,created_at,family,template,subject,rule,status,resolve_date) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    ('forward',f'new{j}',day,day+'T20:10:00+08:00','state',template,k.SYMBOLS[j],'{}','open',sessions[i+5]))
            old=sessions[i-5];rule=next(k.p1_questions(SimpleNamespace(calendar=sessions),old))['rule']
            db.execute('INSERT INTO questions(mode,qid,day,created_at,family,template,subject,rule,status,resolve_date) VALUES(?,?,?,?,?,?,?,?,?,?)',
                ('forward','due-star',old,old+'T20:10:00+08:00','state',k.TEMPLATES[2],'SH000688',json.dumps(rule),'open',day))
            db.commit();db.close()
            with patch.object(k,'datetime',Clock),patch.object(k,'calendar',return_value=sessions),patch.object(k,'_phase_released',return_value=True),patch.object(k,'_input_available_at',return_value=datetime.fromisoformat(day+'T20:09:00+08:00')),patch.object(k,'refresh_inputs',return_value=frame) as refresh,patch.object(k,'_sample_live',return_value=info) as sample:
                first=k.daily(enabled=True,db_path=path);second=k.daily(enabled=True,db_path=path)
                self.assertEqual(refresh.call_count,2);self.assertEqual(sample.call_count,1)
            self.assertEqual(first['resolved'],1);self.assertEqual(first['forecasts'],3)
            self.assertEqual(second['forecasts'],0);self.assertEqual(second['resolved'],0)
            db=sqlite3.connect(path)
            self.assertEqual(db.execute("SELECT forecasts,resolved,void FROM daily_runs").fetchone(),(3,1,0))
            self.assertEqual(db.execute("SELECT status,outcome FROM questions WHERE qid='due-star'").fetchone(),('resolved',1))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0],3)
            db.close()
            # The same official questions with later receipts are for settlement,
            # never retroactive model forecasts.
            db=sqlite3.connect(path);db.execute('DELETE FROM forecasts');db.execute('UPDATE daily_runs SET forecasts=0');db.commit();db.close()
            with patch.object(k,'datetime',Clock),patch.object(k,'calendar',return_value=sessions),patch.object(k,'_phase_released',return_value=True),patch.object(k,'_input_available_at',return_value=datetime.fromisoformat(day+'T20:11:00+08:00')),patch.object(k,'refresh_inputs',return_value=frame),patch.object(k,'_sample_live') as sample:
                late=k.daily(enabled=True,db_path=path)
                self.assertEqual(late['forecasts'],0);sample.assert_not_called()


if __name__=='__main__':unittest.main()
