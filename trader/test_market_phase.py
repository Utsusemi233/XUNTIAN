from unittest import TestCase,main
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import numpy as np
import pandas as pd
from trader.market_phase import causal_ema,classify,calibrate,DEFAULTS
from trader.rule29.market_phase_backfill import daily_row,compare_j


def frame(n=30):
    return pd.DataFrame([dict(day=(pd.Timestamp('2021-01-01')+pd.Timedelta(days=i)).date().isoformat(),max_consecutive=3+i%10,first_board=20+i*5,ge2_count=3+i,promo_rate=.1+i*.01,seal_rate=.5+i*.01,height_complete=True) for i in range(n)])


class PhaseTests(TestCase):
    def test_initial_missing_ema_never_uses_future(self):
        self.assertEqual(causal_ema([None,None,3,6]),[None,None,3,4])
        self.assertEqual(causal_ema([None,None]),[None,None])
    def test_two_confirmations_and_complete_future_invariance(self):
        f=frame();f.loc[:2,['max_consecutive','first_board','ge2_count']]=[1,1,1]
        f.loc[3:,['max_consecutive','first_board','ge2_count']]=[20,1000,100]
        full=classify(f,DEFAULTS)
        self.assertEqual(full.phase.iloc[0],'ice');self.assertEqual(full.phase.iloc[3],'ice');self.assertEqual(full.phase.iloc[4],'climax')
        for stop in [3,5,12,25]:
            pd.testing.assert_series_equal(full.phase.iloc[:stop].reset_index(drop=True),classify(f.iloc[:stop],DEFAULTS).phase)
            perturbed=f.copy();perturbed.loc[stop:,'first_board']=99999
            pd.testing.assert_series_equal(full.phase.iloc[:stop],classify(perturbed,DEFAULTS).phase.iloc[:stop])
    def test_training_cut_does_not_tune_on_exam_period(self):
        f=frame();original=calibrate(f);later=f.copy();later['day']='2026-01-02';later['first_board']=999999
        self.assertEqual(original,calibrate(pd.concat([f,later],ignore_index=True)))
    def test_minimum_promotion_pool_and_ladder(self):
        for n,expected in [(9,None),(10,1.)]:
            row,_=daily_row('2026-01-02',list(range(n)),np.ones(n,bool),np.ones(n,bool),np.ones(n,dtype=int),np.ones(n,bool),'fixture','fixture')
            self.assertEqual(row['promo_rate'],expected);self.assertEqual(row['ge2_count'],n)
    def test_j_quotes_are_deduplicated_per_session(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);p=root/'source.jsonl';p.write_text(json.dumps({'J的剧本原话':[dict(消息键=str(i),时间='2026-01-02T15:10:00+08:00',原话='今天情绪冰点') for i in range(2)]},ensure_ascii=False),encoding='utf8')
            with patch('trader.rule29.market_phase_backfill.WORK',root):compare_j(pd.DataFrame([dict(day='2026-01-02',phase_label='冰点')]),p,root)
            table=pd.read_csv(root/'J吻合率.csv');self.assertEqual(table.iloc[0]['天数'],1);self.assertEqual(table.iloc[0]['同日吻合率'],1.)

if __name__=='__main__':main()
