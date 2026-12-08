import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from external_live import FIELDS,apply_receipts,merge_history,prepare,update,save_receipts,read_receipts
from env_features import COLUMNS,read_env_features,_write
import test_env_features as fixture


def event(feature='vix_close',value=17.,day='2026-11-05',observed='2026-11-06T08:00:00+08:00',
          usable='2026-11-06T07:00:00+08:00',published=None):
    return dict(feature=feature,value=value,value_date=day,observed_at=observed,
                usable_from=usable,published_at=published,source='fixture')


class ExternalTests(unittest.TestCase):
    def test_publication_receipt_future_and_expiry_are_independent(self):
        frame=pd.DataFrame(dict(date=['2026-11-06']))
        records=[event(),event(value=99.,observed='2026-11-06T21:00:00+08:00'),
                 event(feature='usdcny_fix',value=7.,published='2026-11-07T09:15:00+08:00'),
                 event(feature='dr007_pct',value=1.3,usable='2026-11-09T00:00:00+08:00'),
                 event(feature='if_front_basis',value=-.01,day='2026-11-05'),
                 event(feature='sp500_return',value=.01,day='2026-10-20')]
        out=apply_receipts(frame,'2026-11-06','2026-11-06T20:10:00+08:00',records).iloc[0]
        self.assertEqual(out.vix_close,17.)
        self.assertEqual(out.vix_close__available_at,'2026-11-06T08:00:00.000000+08:00')
        for k in ('usdcny_fix','dr007_pct','if_front_basis','sp500_return'):
            self.assertTrue(pd.isna(out[k]))
        equal=apply_receipts(frame,'2026-11-06','2026-11-06T08:00:00+08:00',[event()])
        self.assertTrue(pd.isna(equal.iloc[0].vix_close))

    def test_history_and_actual_receipts_do_not_backdate(self):
        frame=pd.DataFrame(dict(date=['2026-10-30','2026-11-05']))
        history=pd.DataFrame([dict(day='2026-10-30',**{k:1. for k in FIELDS})])
        out=merge_history(frame,history)
        self.assertEqual(out.loc[0,'external_alignment'],'legacy_release_day_alignment')
        self.assertTrue(pd.isna(out.loc[0,'vix_close__available_at']))
        out=apply_receipts(out,'2026-11-05','2026-11-05T23:59:59+08:00',[event()])
        self.assertTrue(pd.isna(out.loc[1,'vix_close']))
        self.assertEqual(out.loc[0,'vix_close'],1.)

    def test_pre_p1_update_exits_before_sources_or_shared_writes(self):
        with (patch('external_live.collect',side_effect=AssertionError('must not fetch')),
                patch('external_live._write',side_effect=AssertionError('must not write'))):
            result=update('2026-11-06')
        self.assertEqual(result['status'],'not_released')

    def test_prepare_refuses_shared_destination(self):
        from env_features import DEFAULT
        with self.assertRaises(ValueError):prepare(path=DEFAULT)

    def test_unchanged_value_keeps_first_receipt_and_changed_value_keeps_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'receipts.jsonl'
            first=event();later=event(observed='2026-11-06T09:00:00+08:00')
            revision=event(value=18.,observed='2026-11-06T10:00:00+08:00')
            save_receipts([first,later,revision],path)
            loaded=read_receipts(path)
            self.assertEqual(len(loaded),2)
            self.assertEqual(loaded[0]['observed_at'],first['observed_at'])
            frame=pd.DataFrame(dict(date=['2026-11-06']))
            early=apply_receipts(frame,'2026-11-06','2026-11-06T09:30:00+08:00',loaded)
            late=apply_receipts(frame,'2026-11-06','2026-11-06T10:30:00+08:00',loaded)
            self.assertEqual(early.iloc[0].vix_close,17.)
            self.assertEqual(late.iloc[0].vix_close,18.)


class ExtraColumnsSurviveDailyUpdate(unittest.TestCase):
    setUp=fixture.Environment.setUp
    tearDown=fixture.Environment.tearDown
    market=fixture.Environment.market
    options=fixture.Environment.options

    def test_actual_parquet_bridge_and_core_refresh_preserve_external_columns(self):
        from env_features import build_env_features,update_env_features
        base=build_env_features(self.market(),start=self.days[60],end=self.days[70],**self.options())
        base['vix_close']=17.
        base['vix_close__available_at']='2020-01-01T07:00:00+08:00'
        path=self.root/'merged.parquet'
        _write(base,path)
        before=read_env_features(path)
        out=update_env_features(self.days[71],self.market(),path,**self.options())
        actual=read_env_features(path)
        self.assertEqual(actual.iloc[-2].vix_close,17.)
        self.assertEqual(actual.iloc[-2].vix_close__available_at,'2020-01-01T07:00:00+08:00')
        self.assertTrue(pd.isna(actual.iloc[-1].vix_close))
        pd.testing.assert_frame_equal(before[list(COLUMNS)],actual.iloc[:-1][list(COLUMNS)].reset_index(drop=True))


if __name__=='__main__':unittest.main()
