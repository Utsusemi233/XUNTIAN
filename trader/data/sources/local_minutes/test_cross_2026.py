"""2026 member-prefix, raw-unit, anomaly and observation-clock regressions."""
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

import pandas as pd

from .adapter import _cross_member
from .catalog import TZ
from . import cross_2026_view as cross
from . import scoring_view as scoring
from . import adapter


def sample(unit=100):
    day='2026-01-07'
    stamps=[pd.Timestamp(day+'T09:30:00+08:00')]+[
        pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
        for start,end in [(570,690),(780,900)] for m in range(start+1,end+1)]
    volume=1000/unit
    f=pd.DataFrame(dict(timestamp=stamps,code='SH600599',open=10.,high=10.,low=10.,close=10.,
        volume_native=volume,amount_native=10000.,source_file='fixture!1min/sh600599.csv',source_family='cross_2026'))
    reference=dict(open=10.,high=10.,low=10.,close=10.,volume=241000.,amount=2410000.)
    return f,reference


class Cross2026(unittest.TestCase):
    def test_early_dated_prefix_and_later_flat_prefix(self):
        self.assertEqual(_cross_member('SH600599',['20260107/1min/sh600599.csv','20260107/5min/sh600599.csv']),
                         '20260107/1min/sh600599.csv')
        self.assertEqual(_cross_member('SH600599',['1min/sh600599.csv']),'1min/sh600599.csv')
        self.assertIsNone(_cross_member('SH600599',['1min/sz600599.csv','5min/sh600599.csv']))

    def test_archive_listing_decodes_native_member_names(self):
        adapter._cross_archive_members.cache_clear()
        with patch.object(adapter.subprocess,'run',return_value=SimpleNamespace(returncode=0,stdout=b'20260107/1min/sh600599.csv\n')):
            self.assertEqual(adapter._cross_archive_members('fixture.7z',1),['20260107/1min/sh600599.csv'])

    def test_each_window_establishes_lots_or_shares(self):
        for unit in (1,100):
            with self.subTest(unit=unit):
                f,r=sample(unit);m=cross.assess(f,r)
                self.assertEqual(m['status'],'comparable_raw_window')
                self.assertEqual(m['shares_per_native_unit'],unit)
                self.assertEqual(m['usable_regular_rows'],240)

    def test_bad_bar_isolated_without_whole_source_rejection(self):
        f,r=sample();f.loc[10,'high']=30.
        m=cross.assess(f,r);checked=cross.valid_bars(f,r,m['shares_per_native_unit'])
        self.assertEqual(m['status'],'comparable_raw_window')
        self.assertEqual(m['usable_regular_rows'],239)
        self.assertIn('outside_independent_raw_daily_price_envelope',checked.loc[10,'match_exclusion'])
        self.assertEqual(checked.loc[10,'high'],30.)

    def test_unknown_adjustment_not_repaired_by_closing_ratio(self):
        f,r=sample();f.loc[:,list(cross.PRICES)]=5.
        m=cross.assess(f,r)
        self.assertEqual(m['status'],'raw_price_basis_unresolved')
        self.assertTrue(m['no_price_rescaling'])

    def test_auction_open_difference_keeps_independently_supported_regular_bars(self):
        f,r=sample();f.loc[0,'open']=9.98
        m=cross.assess(f,r);checked=cross.valid_bars(f,r,m['shares_per_native_unit'])
        self.assertEqual(m['status'],'comparable_raw_window')
        self.assertFalse(m['raw_daily_price_anchors']['open'])
        self.assertTrue(all(m['raw_daily_price_anchors'][k] for k in ('high','low','close')))
        self.assertEqual(m['usable_regular_rows'],240)
        self.assertEqual(checked.loc[0,'open'],9.98)
        self.assertFalse(checked.loc[0,'input_valid'])
        f.loc[10,'high']=10.2
        self.assertEqual(cross.assess(f,r)['status'],'raw_price_basis_unresolved')

    def test_zero_volume_and_auction_label_stay_native(self):
        f,r=sample();f.loc[8,['volume_native','amount_native']]=0
        checked=cross.valid_bars(f,r,100)
        self.assertEqual(len(checked),241)
        self.assertFalse(checked.loc[0,'input_valid'])
        self.assertFalse(checked.loc[8,'input_valid'])
        self.assertEqual(checked.loc[0,'timestamp'].strftime('%H:%M'),'09:30')

    def test_cache_extraction_and_price_check_have_separate_clocks(self):
        f,r=sample();assessment=cross.assess(f,r)
        with TemporaryDirectory() as tmp:
            root=Path(tmp);native=root/'sh600599.csv'
            pd.DataFrame({'日期':f.timestamp.dt.strftime('%Y-%m-%d'),'时间':f.timestamp.dt.strftime('%H:%M'),
                '开盘':f.open,'最高':f.high,'最低':f.low,'收盘':f.close,'成交量':f.volume_native,'成交额':f.amount_native}).to_csv(native,index=False)
            entry=dict(**assessment,symbol='SH600599',day='2026-01-07',material_status='available_native_unverified',
                source_archive='fixture.7z',source_member='20260107/1min/sh600599.csv',member_path=str(native),
                member_sha256=sha256(native.read_bytes()).hexdigest(),extracted_at='2026-11-06T21:40:00+08:00',
                validated_at='2026-11-06T23:00:00+08:00')
            manifest=root/'price-basis.json';manifest.write_text(json.dumps(dict(windows=[entry])),encoding='utf8')
            with patch.object(cross,'VALIDATION',manifest):
                early=cross.read_cross_scoring_window('SH600599','2026-01-07','2026-01-07',as_of='2026-11-06T21:00:00+08:00')
                native_only=cross.read_cross_scoring_window('SH600599','2026-01-07','2026-01-07',as_of='2026-11-06T22:00:00+08:00')
                ready=cross.read_cross_scoring_window('SH600599','2026-01-07','2026-01-07',as_of='2026-11-06T23:00:00+08:00')
            catalog=dict(archives=[],first_observed_by_adapter_at='2026-11-06T20:00:00+08:00',
                cross_daily_archives=[dict(path='fixture.7z',declared_date='2026-01-07',bytes=1),
                                      dict(path='next-day.7z',declared_date='2026-01-08',bytes=1)])
            material=dict(entry,status='available_native_unverified')
            with patch.object(adapter,'_catalog',return_value=catalog),patch.object(cross,'material_entries',return_value=[material]),patch.object(adapter,'_cross_archive_members',side_effect=AssertionError('cached day must not extract another archive')):
                native_early=adapter.read_window('SH600599','2026-01-07','2026-01-07','cross_2026',as_of='2026-11-06T21:00:00+08:00')
                native_ready=adapter.read_window('SH600599','2026-01-07','2026-01-07','cross_2026',as_of='2026-11-06T22:00:00+08:00')
        self.assertTrue(early['frame'].empty and early['unconverted'].empty)
        self.assertTrue(native_only['frame'].empty)
        self.assertEqual(len(native_only['unconverted']),241)
        self.assertNotIn('reference',native_only['sources'][0])
        self.assertEqual(len(ready['frame']),241)
        self.assertEqual(native_early['status'],'not_available_at_cutoff')
        self.assertEqual(len(native_ready['frame']),241)

    def test_calendar_extends_from_received_sessions_without_future_dates(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for day,clock in [('2026-11-05','2026-11-05T17:20:00+08:00'),('2026-11-06','2026-11-06T20:10:00+08:00')]:
                with gzip.open(root/(day+'.json.gz'),'wt',encoding='utf8') as handle:
                    json.dump(dict(day=day,observed_at=clock,session=True),handle)
            with patch.object(scoring,'FORWARD',root):
                early,_=scoring._scoring_calendar(['2026-11-04'],{},pd.Timestamp('2026-11-06T12:00:00+08:00'))
                ready,_=scoring._scoring_calendar(['2026-11-04'],{},pd.Timestamp('2026-11-07T00:00:00+08:00'))
        self.assertIn('2026-11-05',early)
        self.assertNotIn('2026-11-06',early)
        self.assertIn('2026-11-06',ready)
        self.assertNotIn('2026-11-09',ready)


if __name__=='__main__':unittest.main()
