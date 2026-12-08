import sys,json,tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import pandas as pd
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from auction17 import (auction_observation,label_outcome,AuctionFrequencies,frequency_forecasts,
    design,ml_forecasts,G_LABELS,eligible_pairs)


class AuctionTests(unittest.TestCase):
    def observation(self,opening,**extra):
        return auction_observation(dict(open=opening,prev_close=100.,upper=110.,factor=1.,**extra))
    def question(self,n=0,**extra):
        q=dict(qid=str(n),mode='replay',day='2020-12-29',signal_day='2020-12-29',
            decision_day='2020-12-30',subject='SH600000',created_at='2020-12-30T09:25:01+08:00',
            resolved_at='2020-12-31T20:10:00+08:00',status='resolved',outcome=1,
            band=10,actual_height=1,g=.01,g_bin='[0,3%)',
            features=dict(cap_bin='<50亿',state='普通'))
        q.update(extra);return q
    def test_fixed_boundaries_and_all_opening_limits_void(self):
        for price,cell in [(96.,0),(97.,1),(99.,1),(100.,2),(103.,3),(106.,4),(110.,5)]:
            self.assertEqual(self.observation(price)['g_bin'],G_LABELS[cell])
        # Later opens in either direction cannot turn the known opening limit into a buy.
        a=self.observation(110.,high=110.,low=110.,close=110.,volume=100.)
        b=self.observation(110.,high=115.,low=90.,close=95.,volume=99999999.)
        self.assertEqual(a,b)
    def test_unknown_auction_inputs_abstain(self):
        self.assertIsNone(auction_observation(dict(open=np.nan,prev_close=100,upper=110))['g'])
        row=auction_observation(dict(open=106.,prev_close=100.,upper=np.nan))
        self.assertIsNone(row['g_bin'])
        history=AuctionFrequencies();q=self.question(g_bin=None)
        self.assertEqual(history.predict(q),(None,[]))
    def test_fee_and_strict_zero(self):
        self.assertEqual(label_outcome(100.,100.2)[0],0)
        self.assertEqual(label_outcome(100.,100.3)[0],1)
        self.assertAlmostEqual(label_outcome(100.,101.)[1],.008)
    def test_baseline_uses_actual_height_band_and_gap(self):
        history=AuctionFrequencies()
        a=self.question(actual_height=5);b=self.question(actual_height=6,outcome=0)
        history.observe(a);history.observe(b)
        self.assertEqual(history.predict(a)[0],1.);self.assertEqual(history.predict(b)[0],0.)
        self.assertEqual(history.predict(self.question(band=20,actual_height=5)),(None,[]))
        self.assertEqual(history.predict(self.question(actual_height=5,g_bin='[3%,6%)')),(None,[]))
    def test_0925_cannot_use_today_afternoon_label(self):
        a=self.question(0)
        b=self.question(1,day='2020-12-30',signal_day='2020-12-30',decision_day='2020-12-31',
            created_at='2020-12-31T09:25:01+08:00',resolved_at='2021-01-04T20:10:00+08:00',outcome=0)
        c=self.question(2,day='2020-12-31',signal_day='2020-12-31',decision_day='2021-01-04',
            created_at='2021-01-04T09:25:01+08:00',resolved_at='2021-01-05T20:10:00+08:00')
        p=frequency_forecasts([a,b,c])
        self.assertIsNone(a['base_rate']);self.assertIsNone(b['base_rate'])
        self.assertEqual(c['base_rate'],1.)
        self.assertEqual({r['qid'] for r in p},{'2'})
    def test_alpha_is_signal_day_only_plus_gap(self):
        alpha=pd.DataFrame([dict(day='2020-12-29',subject='SH600000',feature=1.),
            dict(day='2020-12-30',subject='SH600000',feature=999.)]).set_index(['day','subject'])
        x=design(pd.DataFrame([self.question()]),alpha)
        self.assertEqual(x.feature.iloc[0],1.);self.assertEqual(list(x.columns),['feature','g'])
    def test_quarter_fit_excludes_not_yet_mature_december_entry(self):
        a=self.question(0)
        b=self.question(1,day='2020-12-30',signal_day='2020-12-30',decision_day='2020-12-31',
            created_at='2020-12-31T09:25:01+08:00',resolved_at='2021-01-04T20:10:00+08:00',outcome=0)
        c=self.question(2,day='2020-12-31',signal_day='2020-12-31',decision_day='2021-01-04',
            created_at='2021-01-04T09:25:01+08:00',resolved_at='2021-01-05T20:10:00+08:00')
        alpha=pd.DataFrame([dict(day=q['signal_day'],subject=q['subject'],feature=1.) for q in [a,b,c]]).set_index(['day','subject'])
        with tempfile.TemporaryDirectory() as folder,patch('auction17.stock_alpha',return_value=alpha),patch('auction17.train',return_value=None) as fitted:
            ml_forecasts([a,b,c],['2020-12-29','2020-12-30','2020-12-31','2021-01-04','2021-01-05'],Path(folder))
            self.assertEqual(len(fitted.call_args.args[1]),1)
            fit=json.loads((Path(folder)/'training.json').read_text())[0]
            self.assertEqual(fit['max_resolved_at'],a['resolved_at'])
    def test_auction_0930_deadline_and_open_labels(self):
        q=dict(status='resolved',prob=.5,baseline_prob=.5,outcome=1,
            created_at='2021-01-04T09:25:01+08:00',forecast_deadline='2021-01-04T09:30:00+08:00',
            resolved_at='2021-01-05T20:10:00+08:00')
        rows=[dict(q,made_at='2021-01-04T'+at+'+08:00') for at in ('09:25:01','09:29:59','09:30:00','09:24:59')]
        rows.append(dict(q,status='open',resolved_at=None,made_at='2021-01-04T09:25:01+08:00'))
        self.assertEqual(eligible_pairs(pd.DataFrame(rows)).index.tolist(),[0,1])


if __name__=='__main__':unittest.main()
