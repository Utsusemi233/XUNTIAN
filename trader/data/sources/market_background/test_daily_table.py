"""Session alignment and availability for the existing background sources."""
from datetime import datetime,timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from . import daily,daily_table,reader
from .history import TZ


class DailyBackground(TestCase):
    def test_existing_daily_collector_publishes_the_session_table(self):
        with TemporaryDirectory() as folder:
            table=dict(path='daily.parquet',available_at='2026-11-07T14:00:00+08:00')
            with patch.object(daily,'ROOT',Path(folder)),patch.object(daily,'_compute',return_value=({},dict(errors=[]))), \
                 patch.object(daily.time,'sleep'),patch.object(daily_table,'build',return_value=table) as build:
                result=daily.collect('2026-11-06')
            build.assert_called_once_with(through_day='2026-11-06')
            self.assertEqual(result['daily_table'],'daily.parquet')

    def test_us_close_prior_session_and_missing_exchange_stays_missing(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);cal=root/'calendar.txt';cal.write_text('2020-12-31\n2021-01-04\n',encoding='utf8')
            available='2026-11-07T01:00:00+08:00';manifest=root/'manifest.json'
            manifest.write_text(json.dumps({'available_at':available}),encoding='utf8')
            frame=pd.DataFrame([dict(day='2020-12-31',close=100.),dict(day='2021-01-04',close=105.)])
            history=dict(manifest_path=str(manifest),available_at=available,
                overseas={'nasdaq':frame,'semiconductor':frame,'kospi':frame},
                etf_flows=pd.DataFrame([dict(ts_code='510300.SH',trade_date='20210104',share_change_units=100.,
                    estimated_net_subscriptions_cny=400.,status='available')]),
                bank_tech=pd.DataFrame([dict(day='2021-01-04',symbol='SZ399986',close=101.,prev_close=100.,return_pct=1.,observed_at=available),
                    dict(day='2021-01-04',symbol='SH000993',close=98.,prev_close=100.,return_pct=-2.,observed_at=available)]),
                margin=pd.DataFrame([dict(trade_date='20210104',exchange_id='SSE',rzrqye=123.,observed_at=available)]))
            cutoff=datetime.now(TZ)
            with patch.object(daily_table,'CAL',cal),patch.object(daily_table,'ROOT',root),patch.object(daily_table,'OUT',root), \
                 patch.object(reader,'OUT',root),patch.object(reader,'read_history',return_value=history),patch.object(daily_table.time,'sleep'):
                meta=daily_table.build(as_of=cutoff,through_day='2021-01-04')
                self.assertIsNone(reader.read_daily(datetime.fromisoformat(meta['available_at'])-timedelta(microseconds=1),'2021-01-04','2021-01-04'))
                row=reader.read_daily(meta['available_at'],'2021-01-04','2021-01-04')['frame'].iloc[0]
            self.assertEqual(row.nasdaq_day,'2020-12-31')
            self.assertEqual(row.nasdaq_same_day_close,105.)
            self.assertEqual(row.kospi_day,'2021-01-04')
            self.assertEqual(row.etf_510300_share_change,100.)
            self.assertEqual(row.margin_sse_yuan,123.)
            self.assertTrue(pd.isna(row.margin_total_yuan))
            self.assertEqual(row.technology_minus_bank_pct_points,-3.)
