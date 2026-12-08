import unittest
from datetime import datetime
from . import recognition,screenplay_conditions

def event(clock,*,low=11,price=11,amount=100):
    minute=int(clock[-2:]);start=clock[:3]+f'{minute-5:02d}'
    return dict(symbol='SZ000001',kind='minute',day='2026-01-05',start_at='2026-01-05T'+start+':00+08:00',
        end_at='2026-01-05T'+clock+':00+08:00',observed_at='2026-01-05T'+clock+':00+08:00',source='native5m',
        price=price,open=10,previous_close=10,high=11,low=low,bar_low=low,bar_high=11,upper_limit=11,
        at_limit_up=price==11,touched_limit_up=True,amount_yuan=amount,bar_amount_yuan=100,
        interval_minutes=5,amount_is_cumulative=True)

class RecognitionTests(unittest.TestCase):
    def gate(self,obs,at='09:40',**extra):
        c=dict(at='09:30',until='10:00',symbol='SZ000001',conditions=[dict(field='price',op='gte',value=10)],**extra)
        return screenplay_conditions.match([c],{'SZ000001':obs},'2026-01-05',datetime.fromisoformat('2026-01-05T'+at+':00+08:00'))
    def test_duration_requires_whole_contiguous_completed_bars(self):
        a=recognition.observe(None,event('09:35'))
        self.assertIsNone(self.gate(a,duration_minutes=10,at='09:35'))
        b=recognition.observe(a,event('09:40'))
        self.assertTrue(self.gate(b,duration_minutes=10))
        b=recognition.observe(a,event('09:40',low=9.9))
        self.assertFalse(self.gate(b,duration_minutes=10))
        b=recognition.observe(a,event('09:45'))
        self.assertIsNone(self.gate(b,duration_minutes=10,at='09:45'))
    def test_window_ever_does_not_require_mutually_impossible_current_prices(self):
        a=recognition.observe(None,event('09:35'));b=recognition.observe(a,event('09:40',low=9,price=9))
        self.assertTrue(self.gate(b,mode='ever'));self.assertFalse(self.gate(b))
        self.assertIsNone(self.gate(b,at='09:25',mode='ever'))
    def test_open_proxy_and_amount_progress_use_matching_completed_clocks(self):
        const=dict(previous_amount_curve={'09:35':50},previous_auction=dict(clock='09:35',interval_minutes=5,amount_yuan=50))
        a=recognition.observe(None,event('09:35'),const)
        self.assertEqual(a['facts']['auction_amount_ratio'],2)
        self.assertEqual(a['facts']['amount_progress_ratio'],2)
        self.assertIsNone(self.gate(a,at='09:25'))
        b=recognition.observe(a,event('09:40'),const)
        self.assertNotIn('amount_progress_ratio',b['facts'])
        self.assertEqual(b['facts']['auction_amount_ratio'],2)
        const['previous_auction']['interval_minutes']=1
        self.assertIsNone(recognition.observe(None,event('09:35'),const)['facts']['auction_amount_ratio'])
    def test_break_and_reseal_require_an_observed_break(self):
        a=recognition.observe(None,event('09:35'))
        self.assertFalse(a['facts']['resealed'])
        b=recognition.observe(a,event('09:40',price=10.8,low=10.8))
        self.assertTrue(b['facts']['broken_board'])
        c=recognition.observe(b,event('09:45'))
        self.assertTrue(c['facts']['resealed'])
        self.assertEqual(c['facts']['limit_up_minutes'],5)

