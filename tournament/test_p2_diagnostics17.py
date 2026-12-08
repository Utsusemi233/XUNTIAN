import unittest
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from p2_cash17 import CashIncome
from p2_diagnostics17 import attach_paths,family_unique,quintiles
from p2_replay import etf_book,StockQuotes,stock_book


class Diagnostics(unittest.TestCase):
    def fixture(self,missing=False):
        key=dict(book='B_promote_risk',signal_day='2021-01-04',entry_day='2021-01-05',symbol='A')
        trades=pd.DataFrame([dict(**key,side='buy',quantity=1.,price=11.,notional=11.,fee=.011,day='2021-01-05',reason='next_open_top5'),
            dict(**key,side='sell',quantity=.5,price=12.,notional=6.,fee=.006,day='2021-01-06',reason='A_cap_T1_open_cut'),
            dict(**key,side='sell',quantity=.5,price=13.,notional=6.5,fee=.0065,day='2021-01-07',reason='delayed_missing_quote')])
        orders=pd.DataFrame([dict(**key,p=.8,exit_day='2021-01-06',status='filled')])
        class Quotes:
            def quote(self,day,symbol,kind):
                if missing and day=='2021-01-06':return None
                return {'2021-01-04':10.,'2021-01-05':12.,'2021-01-06':13.}[day]
        return attach_paths(trades,orders,Quotes())

    def test_compounded_path_and_actual_partial_exits_remain_different(self):
        r=self.fixture().iloc[0]
        self.assertAlmostEqual(r.gap,.1)
        self.assertAlmostEqual(r.planned_gross,13/11-1)
        self.assertAlmostEqual(r.actual_gross,12.5/11-1)
        self.assertAlmostEqual(r.actual_fee,.0235/11)
        self.assertTrue(r.early_cut and r.delayed_exit and r.complete_exit)

    def test_missing_planned_segment_does_not_drop_actual_delayed_exit(self):
        r=self.fixture(missing=True).iloc[0]
        self.assertTrue(pd.isna(r.second_leg))
        self.assertTrue(pd.isna(r.planned_net))
        self.assertTrue(np.isfinite(r.actual_net))

    def test_family_dedup_counts_four_cap_versions_once(self):
        first=self.fixture();copies=[]
        for i in range(4):
            f=first.copy();f['book']='B_promote_'+str(i);copies.append(f)
        unique=family_unique(pd.concat(copies,ignore_index=True))
        self.assertEqual(len(unique),1)
        self.assertEqual(unique.iloc[0].n_cap_versions,4)
        table,assigned,cuts=quintiles(unique)
        self.assertEqual(len(table),5)
        self.assertEqual(table.n.sum(),1)
        self.assertEqual(table.raw_cap_entries.sum(),4)


class Cash(unittest.TestCase):
    def rates(self):
        return pd.DataFrame([dict(date=d,cash_return=r,cash_return_available_by_date=a,
            cash_rate_known_at_open=9.) for d,r,a in [('2021-01-08',.0003,'2021-01-09'),
                ('2021-01-11',.0001,'2021-01-12'),('2021-01-12',.0001,'2021-01-13'),
                ('2021-01-13',.0001,'2021-01-14')]])

    def test_holiday_income_posts_once_only_after_publication_to_original_basis(self):
        m=CashIncome(self.rates());m.closing('2021-01-08',100.)
        self.assertEqual(m.opening('2021-01-09'),0.)
        self.assertAlmostEqual(m.opening('2021-01-11'),.03)
        self.assertEqual(m.opening('2021-01-12'),0.)
        m.closing('2021-01-11',50.)
        self.assertAlmostEqual(m.opening('2021-01-13'),.005)
        self.assertEqual(len(m.events),2)
        self.assertNotEqual(m.events[0]['actual_cash_return'],9.)  # never treat known old return as daily rate

    def test_future_unpublished_nav_cannot_change_earlier_nav_or_dd(self):
        days=['2021-01-08','2021-01-11','2021-01-12','2021-01-13']
        prices=pd.DataFrame(dict(date=days,open_cny=10.,close_cny=10.)).set_index('date')
        div=pd.DataFrame(columns=['record_date','ex_date','payment_date','cash_dividend_cny_per_share'])
        a,_=etf_book(prices,{},div,'cash',days,benchmark=True,cash_model=CashIncome(self.rates()))
        bad=self.rates();bad.loc[bad.date.eq('2021-01-11'),'cash_return']=1.
        b,_=etf_book(prices,{},div,'cash',days,benchmark=True,cash_model=CashIncome(bad))
        np.testing.assert_allclose(a.nav.iloc[:3],b.nav.iloc[:3])
        self.assertNotEqual(a.nav.iloc[-1],b.nav.iloc[-1])


class Auction(unittest.TestCase):
    def test_current_high_low_close_volume_never_change_0925_top5(self):
        days=['2021-01-01','2021-01-04','2021-01-05'];symbols=[f'A{i}' for i in range(7)]
        shape=(3,7);source=dict(days=np.array(days),symbols=np.array(symbols),open=np.full(shape,10.),
            high=np.full(shape,10.5),low=np.full(shape,9.5),close=np.full(shape,10.1),
            volume=np.full(shape,100.),upper=np.full(shape,11.),factor=np.ones(shape))
        source['upper'][1,0]=10. # Highest p is already known unbuyable at 09:25.
        probabilities=pd.DataFrame([dict(day=days[0],decision_day=days[1],created_at=days[1]+'T09:25:01+08:00',
            template='auction',subject=s,best_single=.95-i*.01) for i,s in enumerate(symbols)])
        with tempfile.TemporaryDirectory() as directory:
            first=Path(directory)/'first.npz';second=Path(directory)/'second.npz'
            np.savez(first,**source)
            for k in ('high','low','close','volume'):source[k][1]=0. if k=='volume' else 999.
            np.savez(second,**source)
            results=[]
            for p in (first,second):
                _,trades,orders=stock_book(probabilities,StockQuotes(p),{d:1. for d in days},'auction',days,
                    template='auction',decision='auction')
                results.append(orders.symbol.tolist())
                self.assertTrue((trades.loc[trades.side.eq('buy'),'decision_at']==days[1]+'T09:25:01+08:00').all())
            self.assertEqual(results[0],['A1','A2','A3','A4','A5'])
            self.assertEqual(results[0],results[1])


if __name__=='__main__':unittest.main()
