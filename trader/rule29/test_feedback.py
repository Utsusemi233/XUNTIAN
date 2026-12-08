"""Feedback maturity and real-event boundaries, without strategy accounts."""
import unittest
import json
from datetime import datetime,timedelta
from contextlib import redirect_stdout
from io import StringIO
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch
import pandas as pd

from feedback import build,compute,source_floor_event,summarize_floor_cohort,compact,read_scoring_input,TZ,_update_daily_history


def bar(close,previous,upper,lower,high=None,low=None,height=0):
    return pd.DataFrame([dict(open=previous,close=close,prev_close=previous,upper=upper,lower=lower,
        high=high if high is not None else max(previous,close)+.1,
        low=low if low is not None else min(previous,close)-.1,
        factor=1.,amount=1000.,volume=100.,board_height=height)],index=['SH600001'])


class FeedbackClock(unittest.TestCase):
    def test_scoring_reads_the_supplied_prior_session_slice(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            pd.DataFrame([dict(trade_day='2021-01-04',feedback_day='2020-12-31',
                yesterday_limit_premium=.03,yesterday_limit_premium__n=17)]).to_csv(root/'评分逐日输入.csv',index=False)
            packet=read_scoring_input('2021-01-04',as_of=datetime.now(TZ)+timedelta(seconds=1),out=root)
            self.assertEqual(packet['feedback_day'],'2020-12-31')
            self.assertEqual(packet['values']['yesterday_limit_premium'],.03)
            self.assertEqual(packet['n']['yesterday_limit_premium'],17)
            self.assertIsNone(packet['values']['broken_board_rate'])

    def test_normal_daily_build_updates_the_shared_history(self):
        class Market:
            days=['2026-11-05','2026-11-06'];_obs={};_dates=set()
            def __init__(self,**kwargs):pass
            def ready(self,day):return True
            def frame(self,day):return bar(10.,10.,11.,9.)
        with TemporaryDirectory() as folder, patch('feedback.Market',Market), \
             patch('feedback.read_breaks',return_value=({},{})), patch('feedback.market_sources',return_value={}), \
             redirect_stdout(StringIO()):
            root=Path(folder)
            build(day='2026-11-05',out=root)
            (root/'history.json').write_text(json.dumps({'sources':{}}),encoding='utf8')
            build(day='2026-11-06',out=root)
            table=pd.read_parquet(root/'by_day.parquet')
            self.assertEqual(table.day.tolist(),['2026-11-05','2026-11-06'])
            self.assertTrue((root/'latest.json').exists() and (root/'by_day.csv').exists())
            history=json.loads((root/'history.json').read_text('utf8'))
            self.assertEqual(history['rows'],2);self.assertEqual(history['last_day'],'2026-11-06')

    def test_daily_update_appends_and_refreshes_without_rewinding(self):
        def row(day,value):
            return dict(day=day,market_closed_at=day+'T15:00:00+08:00',cells={
                'floor_rebound_success_rate':dict(value=value,sample_count=1 if value is not None else 0,
                    status='observed' if value is not None else 'missing',cohort_day=day)})
        with TemporaryDirectory() as folder:
            root=Path(folder);cutoff=datetime.fromisoformat('2026-11-07T10:00:00+08:00')
            _update_daily_history(root,row('2026-11-05',0.),'2026-11-07T09:00:00+08:00','v1',cutoff)
            table=_update_daily_history(root,row('2026-11-06',None),'2026-11-07T09:01:00+08:00','v1',cutoff)
            self.assertEqual(table.day.tolist(),['2026-11-05','2026-11-06'])
            self.assertEqual(table.floor_rebound_success_rate.iloc[0],0.)
            self.assertTrue(pd.isna(table.floor_rebound_success_rate.iloc[1]))
            table=_update_daily_history(root,row('2026-11-06',.25),'2026-11-07T09:02:00+08:00','v1',cutoff)
            self.assertEqual(len(table),2);self.assertEqual(table.floor_rebound_success_rate.iloc[-1],.25)
            early=datetime.fromisoformat('2026-11-07T09:01:30+08:00')
            self.assertIsNone(_update_daily_history(root,row('2026-11-06',.5),'2026-11-07T09:03:00+08:00','v1',early))
            self.assertIsNone(_update_daily_history(root,row('2026-11-05',.5),'2026-11-07T09:03:00+08:00','v1',cutoff))
            self.assertEqual(pd.read_parquet(root/'by_day.parquet').floor_rebound_success_rate.iloc[-1],.25)

    def test_next_day_MA5_feedback_is_not_visible_on_signal_night(self):
        days=[f'2026-01-{i:02}' for i in range(2,9)]
        frames={d:bar(10.,10.,11.,9.) for d in days}
        frames[days[4]]=bar(11.,10.,11.,9.,high=11.,low=10.,height=1)
        frames[days[5]]=bar(10.5,11.,12.1,10.1,high=11.,low=10.1)
        frames[days[6]]=bar(10.71,10.5,11.55,9.45,high=10.9,low=10.4)
        early,_=compute(frames.__getitem__,days[:-1])
        full,details=compute(frames.__getitem__,days)
        self.assertEqual(early,full[:-1])
        self.assertIsNone(early[-1]['cells']['strong_ma5_next_return']['value'])
        result=full[-1]['cells']['strong_ma5_next_return']
        self.assertAlmostEqual(result['value'],.05,places=10)
        self.assertEqual(result['cohort_day'],days[-2]);self.assertEqual(result['sample_count'],1)
        self.assertEqual(details[days[-2]]['ma5_candidates'][0]['reference_raw'],10.2)

    def test_close_and_daily_floor_touch_do_not_create_intraday_events(self):
        f={'2026-11-05':bar(10.,9.,11.,9.,low=9.,high=10.1),
           '2026-11-06':bar(10.1,10.,11.,9.,low=9.,high=10.5)}
        rows,_=compute(f.__getitem__,list(f))
        for row in rows:
            self.assertIsNone(row['cells']['floor_rebound_success_rate']['value'])
            self.assertIsNone(row['cells']['broken_board_rate']['value'])

    def test_existing_multiboard_cohort_and_measured_zero_are_preserved(self):
        f={'2026-11-05':bar(11.,10.,11.,9.,height=2),
           '2026-11-06':bar(12.1,11.,12.1,9.9,height=3)}
        rows,_=compute(f.__getitem__,list(f),{'2026-11-06':dict(value=.3,broken_count=3,source='reported')})
        self.assertEqual(rows[-1]['cells']['multiboard_promotion_rate']['value'],1.)
        self.assertEqual(rows[-1]['cells']['first_board_count']['value'],0)
        self.assertEqual(rows[-1]['cells']['broken_board_rate']['value'],.3)
        self.assertIsNone(rows[-1]['cells']['broken_board_rate']['sample_count'])
        self.assertEqual(rows[-1]['cells']['broken_board_rate']['broken_count'],3)
        self.assertIsNone(rows[-1]['cells']['first_board_next_premium']['value'])
        small=compact(dict(rows[-1],signal_day='2026-11-05',available_at='2026-11-07T01:00:00+08:00'))
        self.assertIsNone(small['n']['broken_board_rate']);self.assertEqual(small['signal_day'],'2026-11-05')
        self.assertIn('opportunity',small['metric_kind']['tail_next_high_amplitude'])

    def test_floor_event_uses_native_grain_and_rejects_adverse_bounds(self):
        day='2026-11-06'
        times=pd.DatetimeIndex([pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
            for a,b in ((570,690),(780,900)) for m in range(a+5,b+1,5)])
        f=pd.DataFrame(dict(timestamp=times,close=[9.]+[10.]*47,volume_shares=100.,input_valid=True,
            bounded_estimate=False,source_price_basis='native_raw_yuan',interval_minutes=5))
        result=source_floor_event(f,day,9.)
        self.assertEqual(result['status'],'observed_success');self.assertEqual(result['interval_minutes'],5)
        f.loc[0,'input_valid']=False
        self.assertEqual(source_floor_event(f,day,9.)['status'],'incomplete_source_path')
        f['source_price_basis']='side_specific_adverse_raw_yuan_scoring_bound'
        self.assertEqual(source_floor_event(f,day,9.)['status'],'bounded_or_non_native_path_excluded')

    def test_observed_zero_trade_quote_is_not_a_missing_slot_or_a_floor_trade(self):
        day='2026-11-06'
        times=pd.DatetimeIndex([pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
            for a,b in ((570,690),(780,900)) for m in range(a+5,b+1,5)])
        f=pd.DataFrame(dict(timestamp=times,open=10.,high=10.,low=10.,close=10.,volume_shares=100.,
            input_valid=True,bounded_estimate=False,source_price_basis='native_raw_yuan',interval_minutes=5))
        f.loc[0,['open','high','low','close']]=9.;f.loc[0,'volume_shares']=0.;f.loc[0,'input_valid']=False
        result=source_floor_event(f,day,9.)
        self.assertEqual(result['status'],'observed_no_closed_bar_floor_event')
        self.assertEqual(result['known_zero_trade_quote_slots'],1)
        f.loc[1,['open','high','low','close']]=9.
        self.assertEqual(source_floor_event(f,day,9.)['status'],'observed_success')
        self.assertEqual(source_floor_event(f.iloc[1:],day,9.)['status'],'incomplete_source_path')

    def test_rate_distinguishes_observed_events_from_unknown_daily_touches(self):
        one=dict(source_events={'raw':dict(status='observed_success',interval_minutes=5)})
        absent=dict(source_events={'raw':dict(status='observed_no_closed_bar_floor_event',interval_minutes=5)})
        result=summarize_floor_cohort([one,absent])
        self.assertEqual(result['floor_market_success_rate'],1.)
        self.assertEqual(result['floor_closed_event_count'],1)
        partial=summarize_floor_cohort([one,dict(source_events={})])
        self.assertIsNone(partial['floor_market_success_rate'])
        self.assertEqual(partial['floor_observed_source_success_rate'],1.)


if __name__=='__main__':unittest.main()
