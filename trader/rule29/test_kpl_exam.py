"""Accounting checks on the actual daily replay consumer."""
from dataclasses import asdict
import unittest
import numpy as np

from engine import Parameters
from kpl_exam import simulate


class DailyAccount(unittest.TestCase):
    def sample(self):
        days=['2024-01-02','2024-01-03','2024-01-04','2024-01-05']
        close=np.full((4,1),10.)
        raw=dict(open=close.copy(),close=close.copy(),low=close-.5,high=close+.5,
                 upper=close+1,lower=close-1)
        data=dict(close=close.copy(),factor=np.ones((4,1)))
        state=np.full((4,4,1),2,np.int8)
        candidates=[[[] for _ in days] for _ in range(4)]
        candidates[0][0]=[(0,0,2,True,10.,10.5,days[0],.1,.1,1e9)]
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='synthetic_fixture')
        bundle=dict(days=days,symbols=['SH600000'],raw=raw,data=data,mark=close.copy(),state=state,
            episodes=np.zeros((4,4,1),np.int16),candidates=candidates,volume_ratio=np.ones(4),
            capacity=np.full((4,1),3e6),topics=['机器人'],corporate=dict(ex={},records={},ambiguous_symbols=set()),
            parameter_ids={repr(asdict(p)):'p02'})
        return bundle,p

    def test_real_consumer_sells_only_prior_day_inventory(self):
        b,p=self.sample();b['state'][:,1:]=4
        stats,equity,trades,rejected,gaps=simulate(b,b['days'][1],b['days'][-1],lambda day:p,True)
        self.assertEqual([r['side'] for r in trades],['buy','sell'])
        self.assertEqual(trades[0]['day'],'2024-01-03')
        self.assertEqual(trades[1]['day'],'2024-01-04')
        self.assertLess(trades[1]['buy_day'],trades[1]['day'])
        self.assertLessEqual(trades[1]['quantity'],trades[1]['sellable_before'])
        self.assertEqual(stats['t_plus_zero_fills'],0)

    def test_dividend_receivable_keeps_ex_date_nav_and_pays_later(self):
        b,p=self.sample();b['raw']['close'][2:]=9.;b['raw']['open'][2:]=9.
        b['mark'][2:]=9.;b['data']['factor'][2:]=10/9
        e=dict(id=0,j=0,record=1,ex=2,pay=3,listing=2,cash=1.,bonus=0.)
        b['corporate'].update(records={1:[e]},ex={2:[e]})
        stats,equity,trades,*_=simulate(b,b['days'][1],b['days'][-1],lambda day:p,True)
        self.assertAlmostEqual(equity[0]['equity'],equity[1]['equity'],places=5)
        self.assertAlmostEqual(equity[1]['equity'],equity[2]['equity'],places=5)
        self.assertGreater(equity[1]['receivables'],0)
        self.assertEqual(equity[2]['receivables'],0)
        self.assertGreater(stats['dividends_gross'],0)

    def test_unlisted_bonus_makes_whole_sell_order_void(self):
        b,p=self.sample();b['state'][:,1:]=4
        e=dict(id=0,j=0,record=1,ex=2,pay=2,listing=3,cash=0.,bonus=.5)
        b['corporate'].update(records={1:[e]},ex={2:[e]})
        stats,equity,trades,rejected,*_=simulate(b,b['days'][1],b['days'][-1],lambda day:p,True)
        self.assertTrue(any(r['day']=='2024-01-04' and r['quantity']>r['sellable'] for r in rejected))
        self.assertFalse(any(r['day']=='2024-01-04' and r['side']=='sell' for r in trades))
        self.assertEqual(stats['t_plus_zero_fills'],0)

    def test_real_consumer_rejects_a_buy_above_the_days_high(self):
        b,p=self.sample()
        for field in ('open','high','low','close'):b['raw'][field][1]=9.5
        b['mark'][1]=9.5
        stats,equity,trades,*_=simulate(b,b['days'][1],b['days'][-1],lambda day:p,True)
        self.assertEqual(trades,[])

    def test_real_consumer_rejects_a_sell_below_the_days_low(self):
        b,p=self.sample();b['state'][:,1:]=4
        b['raw']['low'][2]=10.2;b['raw']['high'][2]=10.5
        stats,equity,trades,*_=simulate(b,b['days'][1],b['days'][-1],lambda day:p,True)
        self.assertFalse(any(t['side']=='sell' and t['day']==b['days'][2] for t in trades))


if __name__=='__main__':unittest.main()
