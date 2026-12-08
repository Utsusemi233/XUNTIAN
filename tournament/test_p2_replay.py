import unittest
from datetime import datetime,timedelta

import numpy as np
import pandas as pd

from p2_aggregate import replay
from p2_replay import etf_book,stock_book,risk_cap,state_signals
from p2_aggregate import STATES


class CausalAggregation(unittest.TestCase):
    def test_future_outcomes_and_exact_cutoff_do_not_change_current_weights(self):
        calendar=[f'2021-01-{i:02}' for i in range(1,9)]
        def q(i,y,resolved):
            return dict(qid=str(i),day=calendar[i],created=datetime.fromisoformat(calendar[i]+'T20:10:01+08:00'),
                created_at=calendar[i]+'T20:10:01+08:00',family='stock',template='promote',subject='A',
                resolve_date=calendar[i+1],outcome=y,resolved=datetime.fromisoformat(resolved),
                p={'baseline':.5,'ml-lgbm':.8,'rule-promote':.2})
        questions=[q(0,1,calendar[1]+'T20:10:00+08:00'),
                   q(1,0,calendar[2]+'T20:10:01+08:00'),q(2,1,calendar[3]+'T20:10:00+08:00')]
        a,w=replay(questions,calendar)
        self.assertEqual(a.iloc[1].best_id,'ml-lgbm')
        self.assertEqual(a.iloc[2].best_id,'ml-lgbm')  # equal-time second label remains hidden
        questions[1]['outcome']=1;questions[2]['outcome']=0
        b,_=replay(questions,calendar)
        np.testing.assert_allclose(a['aggregate'],b['aggregate'])
        self.assertEqual(a.iloc[1].weights,b.iloc[1].weights)

    def test_no_positive_skill_falls_back_to_baseline(self):
        calendar=['2021-01-01','2021-01-04','2021-01-05']
        q=dict(qid='1',day=calendar[0],created=datetime.fromisoformat(calendar[0]+'T20:10:00+08:00'),
            created_at=calendar[0]+'T20:10:00+08:00',family='state',template='x',subject='market',
            resolve_date=calendar[1],outcome=1,resolved=None,p={'baseline':.4,'ml-lgbm':.8})
        a,_=replay([q],calendar)
        self.assertEqual(a.iloc[0]['aggregate'],.4)
        self.assertEqual(a.iloc[0].best_id,'baseline')
        self.assertFalse(a.iloc[0].positive)


class Execution(unittest.TestCase):
    def test_limit_down_is_complemented_in_all_three_cash_inputs_only(self):
        rows=[dict(day='2021-01-01',template=t,baseline=.9 if t=='limit_down_over_30' else .5,
                   aggregate=.8 if t=='limit_down_over_30' else .5,positive=t=='limit_down_over_30') for t in STATES]
        frame=pd.DataFrame(rows);before=frame.copy(deep=True)
        signal,_=state_signals(frame)
        self.assertAlmostEqual(signal['2021-01-01']['baseline'],.45)
        self.assertAlmostEqual(signal['2021-01-01']['positive'],.2)
        self.assertAlmostEqual(signal['2021-01-01']['all_state'],.4625)
        pd.testing.assert_frame_equal(frame,before)

    def test_etf_exdiv_claim_is_not_cash_available_at_payment_open(self):
        days=['2021-01-01','2021-01-04','2021-01-05','2021-01-06']
        prices=pd.DataFrame(dict(date=days,open_cny=[10,9,9,9],close_cny=[10,9,9,9])).set_index('date')
        div=pd.DataFrame([dict(record_date=days[0],ex_date=days[1],payment_date=days[2],cash_dividend_cny_per_share=1.)])
        daily,trades=etf_book(prices,{},div,'full',days,benchmark=True)
        self.assertGreater(daily.iloc[1].receivable,0)
        self.assertAlmostEqual(daily.iloc[1].nav,daily.iloc[0].nav)
        self.assertEqual(daily.iloc[1].cash,0)
        self.assertGreater(daily.iloc[2].cash,0)
        self.assertFalse(((trades.side=='buy')&(trades.day==days[2])).any())
        self.assertEqual(trades.iloc[-1].reason,'terminal_close_T1')

    def test_cap_rules_are_fixed_before_execution(self):
        self.assertEqual(risk_cap(.8,.09,0),.5)
        self.assertEqual(risk_cap(.8,.16,0),.1)
        self.assertEqual(risk_cap(.8,0,4),.6)
        self.assertEqual(risk_cap(.5,0,4),0.)

    def test_buys_next_open_sells_only_t1_and_cap_cut_counts_old_lots(self):
        days=['2021-01-01','2021-01-04','2021-01-05','2021-01-06']
        class Quotes:
            def quote(self,day,symbol,kind):return 10. if kind=='open' else 12.
            def buy_status(self,*args):return 'filled'
        q=pd.DataFrame([dict(day=days[0],template='promote',subject='A',best_single=.9),
                        dict(day=days[1],template='promote',subject='B',best_single=.8)])
        daily,trades,orders=stock_book(q,Quotes(),dict(zip(days,[1,1,0,0])),'test',days)
        self.assertEqual(trades.iloc[0].day,days[1])
        self.assertEqual(trades.iloc[0].price,10.)
        self.assertEqual(trades.iloc[1].day,days[2])
        self.assertEqual(trades.iloc[1].reason,'A_cap_T1_open_cut')
        self.assertEqual(trades.iloc[1].price,10.)
        self.assertTrue((daily.cap_overhang<1e-9).all())
        self.assertLessEqual(trades.iloc[0].notional,.1)

    def test_opening_limit_candidate_stays_cash_without_sixth_name_replacement(self):
        days=['2021-01-01','2021-01-04','2021-01-05']
        class Quotes:
            def quote(self,*args):return 10.
            def buy_status(self,*args):return 'opening_limit_void'
        q=pd.DataFrame([dict(day=days[0],template='promote',subject=f'A{i}',best_single=.9-i*.01) for i in range(6)])
        daily,trades,orders=stock_book(q,Quotes(),{d:1 for d in days},'test',days)
        self.assertEqual(len(orders),5)
        self.assertTrue(trades.empty)
        self.assertTrue((daily.nav==1).all())

    def test_cap_cut_uses_sellable_old_lots_instead_of_leaving_avoidable_overhang(self):
        days=['2021-01-01','2021-01-04','2021-01-05']
        class Quotes:
            def quote(self,day,symbol,kind):return None if day==days[2] and symbol=='A0' else 10.
            def buy_status(self,*args):return 'filled'
        q=pd.DataFrame([dict(day=days[0],template='promote',subject=f'A{i}',best_single=.9-i*.01) for i in range(5)])
        daily,trades,orders=stock_book(q,Quotes(),dict(zip(days,[1.,1.,.3])),'test',days)
        self.assertLess(daily.iloc[-1].cap_overhang,1e-9)


if __name__=='__main__':unittest.main()
