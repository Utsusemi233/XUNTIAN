import unittest
import pandas as pd
from .market_references import profile,time_context

class ReferenceTests(unittest.TestCase):
    def test_future_rows_cannot_change_levels_gaps_or_bands(self):
        f=pd.DataFrame([dict(day='2026-01-05',open=10,high=11,low=9,close=10,amount=100,upper=11,lower=9),
            dict(day='2026-01-06',open=12,high=13,low=12,close=12.5,amount=200,upper=11,lower=9),
            dict(day='2026-01-07',open=12,high=12.5,low=11.5,close=12,amount=100,upper=13.75,lower=11.25)])
        a=profile(f,'2026-01-06',symbol='SZ000001')
        f.loc[2,['high','low','close','amount']]=[100000,1,50000,1e15]
        self.assertEqual(a,profile(f,'2026-01-06',symbol='SZ000001'))
        self.assertEqual(a['gaps'][0][:2],[11,12]);self.assertIsNone(a['constants']['ma250'])
    def test_partial_gap_fill_retains_only_unfilled_band(self):
        f=pd.DataFrame([dict(day='2026-01-05',high=11,low=9,close=10,amount=100),
            dict(day='2026-01-06',high=13,low=12,close=12.5,amount=100),
            dict(day='2026-01-07',high=12,low=11.5,close=11.8,amount=100)])
        self.assertEqual(profile(f,'2026-01-07',symbol='SH000300')['gaps'][0][:2],[11,11.5])
        f.loc[2,'low']=10
        self.assertEqual(profile(f,'2026-01-07',symbol='SH000300')['gaps'],[])
    def test_calendar_does_not_treat_normal_weekend_as_holiday_or_leak_schedule(self):
        cal=['2025-12-31','2026-01-05','2026-01-06','2026-01-07','2026-01-08','2026-01-09','2026-01-12']
        a=time_context('2026-01-05',cal,'2026-01-04T21:05:00+08:00')
        self.assertEqual(a['节后第几交易日'],1)
        a=time_context('2026-01-09',cal,'2026-01-08T21:05:00+08:00')
        self.assertIsNone(a['节前第几交易日']);self.assertTrue(a['未来三天已公开日程'])
        self.assertFalse(time_context('2026-01-09',cal,'2025-12-20T21:05:00+08:00')['未来三天已公开日程'])

