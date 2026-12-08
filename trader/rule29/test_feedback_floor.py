"""Reaction price-proxy losses, exit clocks, and mature ladder conditions."""
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest

import pandas as pd

from feedback import TZ
from feedback_floor import scan_group,morning_exit
from feedback_ladder import build as ladder


def native(day,closes):
    times=pd.DatetimeIndex([pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
        for a,b in ((570,690),(780,900)) for m in range(a+5,b+1,5)])
    f=pd.DataFrame(dict(timestamp=times,close=closes,open=closes,high=[x+.1 for x in closes],low=[x-.1 for x in closes],
        volume_shares=100.,volume_native=100.,input_valid=True,can_match=True,bounded_estimate=False,
        source_price_basis='native_raw_yuan',interval_minutes=5,source_file='unit-source'))
    f['bar_start']=f.timestamp-pd.Timedelta(minutes=5)
    return f


class FloorFeedback(unittest.TestCase):
    def test_failed_rebound_and_unfilled_morning_exit_still_have_negative_close_feedback(self):
        first=native('2021-01-04',[9.,10.,9.9]+[9.8]*44+[9.])
        after=native('2021-01-05',[9.5]*48)
        frames={'2021-01-04':first,'2021-01-05':after}
        class Reader:
            def __init__(self,*a,**kw):pass
            def read(self,symbol,day,expected):return frames[day].copy(),dict(status='research_raw_price_window')
        r=dict(symbol='SH600001',day='2021-01-04',year='2021',band='10%',next_day='2021-01-05',
            open=10.,high=10.1,low=9.,close=9.,upper=11.,lower=9.,factor=1.,
            next_open=9.5,next_high=9.6,next_low=9.4,next_close=9.5,next_upper=9.9,next_lower=8.1,next_factor=1.)
        with patch('feedback_floor.LocalResearchMinutes',Reader):rows,_,_=scan_group([r],datetime.now(TZ),set())
        result=rows[0]
        self.assertEqual(result['path_status'],'observed_failure')
        self.assertIsNotNone(result['first_buy_price_cross_at'])
        self.assertEqual(result['exit_status'],'morning_contract_limit_not_observed_crossing')
        self.assertAlmostEqual(result['floor_rebound_t1_price_return'],-.05)

    def test_sell_signal_cannot_use_earlier_high_inside_its_own_quote_bar(self):
        f=native('2021-01-05',[10.1,10.05,10.12]+[10.]*45)
        f.loc[0,'high']=10.5;f.loc[1,'high']=10.09
        r=dict(day='2021-01-04',next_day='2021-01-05',factor=1.,next_factor=1.,next_lower=9.)
        result=morning_exit(f,f,r,10.)
        self.assertEqual(result['exit_signal_at'],'2021-01-05T09:35:00+08:00')
        self.assertEqual(result['exit_first_cross_at'],'2021-01-05T09:45:00+08:00')

    def test_ladder_outcome_belongs_to_signal_after_condition_close(self):
        days=['2021-01-04','2021-01-05','2021-01-06','2021-01-07','2021-01-08']
        f=pd.DataFrame(dict(day=days,floor_rebound_t1_price_return=[None,.02,None,None,None],
            floor_rebound_t1_price_return__cohort_day=[None,*days[:-1]]))
        for key in ('strong_ma5_next_return','tail_next_high_amplitude','first_board_next_premium','yesterday_limit_premium'):
            f[key]=[None,0.,.99,-.03,.01];f[key+'__cohort_day']=[None,*days[:-1]]
        with TemporaryDirectory(prefix='rule29-floor-clock-') as folder:
            root=Path(folder);f.to_parquet(root/'by_day.parquet',index=False)
            with redirect_stdout(StringIO()):result=ladder(out=root)
            table=pd.read_csv(root/'反馈阶梯.csv')
            row=table.loc[table.event.eq('反核挣钱')&table.horizon_sessions.eq(1)].iloc[0]
            self.assertEqual(row.event_rows,1)
            self.assertAlmostEqual(row.strong_ma5_next_return,-.03)
            self.assertTrue(result['three_state_price_proxy_table_computed'])


if __name__=='__main__':unittest.main()
