"""Clock, price-scale, dated-membership and fixed-endpoint cases for market.py."""
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
from market import Market, market_questions, resolve_market, market_state, _basket


class LocalMarket(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.days=pd.bdate_range('2026-01-05',periods=90).strftime('%Y-%m-%d').tolist()
        self.syms=['SH600001','SZ300001','SH600002','SZ000002']
        shape=(80,4)
        close=np.full(shape,10.,np.float32)
        self.arrays=dict(days=np.array(self.days[:80]),symbols=np.array(self.syms),
            open=close.copy(),high=close+.2,low=close-.2,close=close.copy(),
            upper=np.full(shape,11.,np.float32),lower=np.full(shape,9.,np.float32),
            factor=np.full(shape,2.,np.float32),volume=np.full(shape,100.,np.float32),
            amount=np.full(shape,1000.,np.float32))
        self.arrays['close'][70,1]=12.;self.arrays['upper'][70,1]=12.
        self.arrays['high'][70,1]=12.;self.arrays['low'][70,1]=10.
        self.arrays['close'][71,1]=14.4;self.arrays['upper'][71,1]=14.4
        self.arrays['high'][71,1]=14.4;self.arrays['low'][71,1]=12.
        self.daily=self.root/'daily.npz';np.savez(self.daily,**self.arrays)
        self.calendar=self.root/'calendar.txt';self.calendar.write_text('\n'.join(self.days),encoding='utf8')
        self.industry=self.root/'industry.json'
        self.industry.write_text(json.dumps({'industry':[
            {'as_of':self.days[0],'symbol':s,'industry':'旧行业','vendor_date':self.days[0]} for s in self.syms]+[
            {'as_of':self.days[72],'symbol':s,'industry':'新行业','vendor_date':self.days[72]} for s in self.syms]}),encoding='utf8')
        self.cap=self.root/'cap.npz'
        np.savez(self.cap,dates=np.array(self.days[:79]),symbols=np.array(self.syms),total_mv=np.full((79,4),3000000.,np.float32))
        self.st=self.root/'st.txt';self.st.write_text('',encoding='utf8')
        self.obs=self.root/'observations';self.obs.mkdir()
        self.index=self.root/'index.json';self.index.write_text(json.dumps([
            {'symbol':s,'session':day,'open':100.,'close':100.+t,'observed':True}
            for t,day in enumerate(self.days[:80]) for s in ['SH000300','SZ399006']]),encoding='utf8')

    def tearDown(self):self.tmp.cleanup()

    def market(self,mode='replay'):
        return Market(mode,daily_path=self.daily,calendar_path=self.calendar,industry_path=self.industry,
            cap_path=self.cap,observation_dir=self.obs,index_paths=[self.index],st_path=self.st)

    def observation(self,t,observed_hour=20):
        day=self.days[t]
        q=dict(open=5.,high=5.5,low=4.9,close=5.2,prev_close=5.,upper=5.5,lower=4.5,
               cap_yi=301.,volume=25.,amount_yuan=12345.,band=10,seasoned=True)
        b=dict(day=day,session=True,observed_at=day+f'T{observed_hour:02}:10:00+08:00',calendar=self.days,
               quotes={'SH600001':q,'SH000300':dict(open=100.,close=101.)},indices={'SZ399006':dict(open=50.,close=52.)})
        with gzip.open(self.obs/(day+'T201000.json.gz'),'wt',encoding='utf8') as f:json.dump(b,f)
        return b

    def test_dated_industry_and_exact_day_cap(self):
        m=self.market()
        self.assertEqual(m.frame(self.days[71]).loc['SH600001','industry'],'旧行业')
        self.assertEqual(m.frame(self.days[72]).loc['SH600001','industry'],'新行业')
        self.assertEqual(m.frame(self.days[71]).loc['SH600001','cap_yi'],300.)
        self.assertTrue(np.isnan(m.frame(self.days[79]).loc['SH600001','cap_yi']))

    def test_all_states_promotion_and_paper_feature(self):
        m=self.market();drafts=list(market_questions(m,self.days[70]))
        self.assertEqual(sum(d['family']=='state' for d in drafts),8)
        q=next(d for d in drafts if d['family']=='stock')
        self.assertEqual(q['subject'],'SZ300001');self.assertEqual(q['features']['height'],1)
        self.assertEqual(q['features']['band'],20)
        self.assertEqual(q['features']['paper_rules'],['large_first_board_3d'])
        json.dumps(drafts,allow_nan=False)
        q2=next(d for d in market_questions(m,self.days[71]) if d['family']=='stock')
        self.assertEqual(q2['features']['height'],2);self.assertEqual(q2['features']['paper_rules'],[])

    def test_forward_actual_clock_and_scale(self):
        m=self.market('forward');day=self.days[80]
        self.assertFalse(m.ready(day))
        with self.assertRaises(KeyError):m.frame(day)
        self.observation(80)
        self.assertTrue(m.ready(day));f=m.frame(day)
        self.assertNotIn('SH000300',f.index)
        self.assertAlmostEqual(f.loc['SH600001','prev_close'],10.)
        self.assertAlmostEqual(f.loc['SH600001','upper'],11.)
        self.assertAlmostEqual(f.loc['SH600001','close'],10.4)
        self.assertEqual(f.loc['SH600001','amount'],12345.)
        self.assertEqual(f.loc['SH600001','volume'],2500.)
        self.assertEqual(m.index_bar(day,'SZ399006')['close'],52.)
        self.assertFalse(m.ready(self.days[81]))

    def test_preclose_observation_not_ready(self):
        self.observation(80,14)
        self.assertFalse(self.market('forward').ready(self.days[80]))

    def test_recovered_close_uses_actual_morning_observation(self):
        batch=self.observation(80);day=self.days[80]
        observed=(pd.Timestamp(day)+pd.Timedelta(days=1,hours=8)).isoformat()+'+08:00'
        batch['observed_at']=observed
        batch['indices']['SH000688']={'open':100.,'close':103.}
        with gzip.open(self.obs/(day+'T080000.json.gz'),'wt',encoding='utf8') as f:json.dump(batch,f)
        with patch('market._now',return_value=datetime.fromisoformat(observed)):
            market=self.market('forward')
            self.assertEqual(market.index_bar(day,'SH000688')['close'],103.)
        batch['observed_at']=observed.replace('T08:','T09:')
        with gzip.open(self.obs/(day+'T080000.json.gz'),'wt',encoding='utf8') as f:json.dump(batch,f)
        self.assertIsNone(self.market('forward').index_bar(day,'SH000688'))

    def test_fixed_end_even_when_settled_late(self):
        m=self.market()
        q=next(d for d in market_questions(m,self.days[70]) if d['family']=='stock')
        self.assertEqual(resolve_market(m,self.days[70],q['rule']),'pending')
        self.assertEqual(resolve_market(m,self.days[71],q['rule']),1)
        self.assertEqual(resolve_market(m,self.days[79],q['rule']),1)

    def test_index_five_day_uses_next_open(self):
        m=self.market()
        q=next(d for d in market_questions(m,self.days[70]) if d['template']=='hs300_positive_5d')
        self.assertEqual(resolve_market(m,self.days[74],q['rule']),'pending')
        self.assertEqual(resolve_market(m,self.days[75],q['rule']),1)
        self.assertEqual(resolve_market(m,self.days[79],q['rule']),1)

    def test_future_prices_do_not_change_features(self):
        m=self.market();before=list(market_questions(m,self.days[70]));state=market_state(m,self.days[70])
        changed={k:v.copy() for k,v in self.arrays.items()}
        for k in ('open','high','low','close','upper','lower','volume','amount'):changed[k][71:]=777.
        path=self.root/'poison.npz';np.savez(path,**changed);self.daily=path
        m2=self.market()
        self.assertEqual(before,list(market_questions(m2,self.days[70])))
        self.assertEqual(state,market_state(m2,self.days[70]))

    def test_missing_session_not_bridged(self):
        changed={k:(np.delete(v,70,axis=0) if k!='symbols' else v) for k,v in self.arrays.items()}
        path=self.root/'missing.npz';np.savez(path,**changed);self.daily=path
        m=self.market();f=m.frame(self.days[71])
        self.assertTrue(f['prev_close'].isna().all())
        self.assertEqual(f.loc['SZ300001','board_height'],-1)

    def test_missing_index_remains_pending(self):
        self.index.write_text('[]',encoding='utf8');m=self.market()
        q=next(d for d in market_questions(m,self.days[70]) if d['template']=='chinext_beats_hs300_5d')
        self.assertEqual(resolve_market(m,self.days[75],q['rule']),'pending')

    def test_market_turnover_excludes_beijing(self):
        self.observation(80)
        p=self.obs/(self.days[80]+'T201000.json.gz')
        with gzip.open(p,'rt',encoding='utf8') as f:b=json.load(f)
        b['quotes']['BJ920000']=dict(b['quotes']['SH600001'],amount_yuan=999999.)
        with gzip.open(p,'wt',encoding='utf8') as f:json.dump(b,f)
        self.assertEqual(self.market('forward').stats(self.days[80])['turnover'],12345.)

    def test_basket_unknown_entry_stays_cash_with_fixed_weight(self):
        m=self.market();day=self.days[71];frame=m.frame(day)
        frame.loc['SH600001','upper']=np.nan
        frame.loc['SH600002','open']=np.nan
        frame.loc['SZ000002','close']=11.
        # Three signal-day weights stay present: two cash, one earns 10% minus fee.
        self.assertAlmostEqual(_basket(m,day,day,['SH600001','SH600002','SZ000002'],.002),.098/3)
        self.assertEqual(_basket(m,day,day,['SH600001','SH600002'],.002),0.)

    def test_forward_selects_only_already_observed_package(self):
        day=self.days[80];self.observation(80)
        with patch('market._now',return_value=datetime.fromisoformat(day+'T20:05:00+08:00')):
            m=self.market('forward');self.assertFalse(m.ready(day))
        # No directory mutation: the delayed package becomes available by clock alone.
        with patch('market._now',return_value=datetime.fromisoformat(day+'T20:11:00+08:00')):
            self.assertTrue(m.ready(day))
        earlier=self.obs/(day+'T190000.json.gz')
        with gzip.open(self.obs/(day+'T201000.json.gz'),'rt',encoding='utf8') as f:b=json.load(f)
        b['observed_at']=day+'T19:00:00+08:00';b['quotes']['SH600001']['close']=5.1
        with gzip.open(earlier,'wt',encoding='utf8') as f:json.dump(b,f)
        with patch('market._now',return_value=datetime.fromisoformat(day+'T20:05:00+08:00')):
            early=self.market('forward')
            self.assertAlmostEqual(early.frame(day).loc['SH600001','close'],10.2)


if __name__=='__main__':unittest.main()
