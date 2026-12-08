"""Dated feature values, missing sessions, concept leakage and daily upsert."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch
from datetime import datetime

import numpy as np
import pandas as pd

sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_market as market_fixture
from env_features import build_env_features,update_env_features,read_env_features


class Environment(unittest.TestCase):
    setUp=market_fixture.LocalMarket.setUp
    tearDown=market_fixture.LocalMarket.tearDown
    market=market_fixture.LocalMarket.market

    def options(self):
        return dict(index_path=self.index,concept_dir=self.root/'concepts')

    def test_actual_ratios_and_complete_rolling_window(self):
        self.arrays['amount'][70]=[100000000.,1.,1.,1.]
        np.savez(self.daily,**self.arrays)
        f=build_env_features(self.market(),start=self.days[60],end=self.days[70],**self.options())
        r=f.iloc[-1]
        self.assertEqual(r['new_high_20d_count'],1);self.assertEqual(r['new_low_20d_count'],0)
        self.assertEqual(r['ma20_observed_count'],4);self.assertAlmostEqual(r['above_ma20_ratio'],.25)
        self.assertAlmostEqual(r['return_dispersion'],np.std([0,.2,0,0]),places=6)
        self.assertEqual(r['turnover_yuan'],100000003.)
        self.assertAlmostEqual(r['turnover_change_5d'],100000003./4000.-1)
        self.assertEqual(r['industry_top1_streak'],70)
        self.assertTrue(pd.isna(r['star50_vs_ma20']))

    def test_future_data_does_not_change_feature_prefix(self):
        a=build_env_features(self.market(),start=self.days[60],end=self.days[70],**self.options())
        changed={k:v.copy() for k,v in self.arrays.items()}
        for k in ('open','high','low','close','upper','lower','volume','amount'):changed[k][71:]=888.
        self.daily=self.root/'poison.npz';np.savez(self.daily,**changed)
        b=build_env_features(self.market(),start=self.days[60],end=self.days[70],**self.options())
        pd.testing.assert_frame_equal(a,b)

    def test_missing_calendar_session_is_not_filled_or_skipped(self):
        changed={k:(np.delete(v,70,axis=0) if k!='symbols' else v) for k,v in self.arrays.items()}
        self.daily=self.root/'missing.npz';np.savez(self.daily,**changed)
        f=build_env_features(self.market(),start=self.days[69],end=self.days[75],**self.options()).set_index('date')
        self.assertEqual(f.loc[self.days[70],'data_source'],'unavailable')
        self.assertTrue(pd.isna(f.loc[self.days[70],'up_count']))
        self.assertEqual(f.loc[self.days[71],'ma20_observed_count'],0)
        self.assertTrue(pd.isna(f.loc[self.days[71],'above_ma20_ratio']))
        self.assertTrue(pd.isna(f.loc[self.days[75],'turnover_change_5d']))

    def test_current_concept_history_is_isolated(self):
        p=self.root/'concepts';p.mkdir()
        (p/'coverage.json').write_text(json.dumps(dict(membership_lookahead=True,boards=531,history_boards=531)),encoding='utf8')
        # The existing fully populated concept history must not be consulted.
        (p/'history.parquet').write_bytes(b'not a parquet file')
        f=build_env_features(self.market(),start=self.days[69],end=self.days[71],**self.options())
        self.assertTrue(f['concept_top3'].isna().all())
        self.assertTrue(f['concept_membership_lookahead'].all())
        self.assertTrue(f['industry_top3'].notna().all())

    def test_daily_upsert_matches_full_and_preserves_old_rows(self):
        path=self.root/'environment.parquet'
        a=update_env_features(self.days[71],self.market(),path,**self.options())
        b=update_env_features(self.days[73],self.market(),path,**self.options())
        full=build_env_features(self.market(),end=self.days[73],**self.options())
        pd.testing.assert_frame_equal(b,full,check_exact=False,rtol=1e-12,atol=1e-12)
        pd.testing.assert_frame_equal(a.iloc[:-1].reset_index(drop=True),b.iloc[:len(a)-1].reset_index(drop=True),check_exact=False)
        pd.testing.assert_frame_equal(read_env_features(path),b,check_exact=False,rtol=1e-12,atol=1e-12)
        self.assertFalse(b['date'].duplicated().any())

    def test_daily_entry_rejects_unclosed_day(self):
        day=self.days[70]
        with patch('env_features._now',return_value=datetime.fromisoformat(day+'T14:59:00+08:00')):
            with self.assertRaises(ValueError):update_env_features(day,self.market(),self.root/'future.parquet',**self.options())
        self.assertFalse((self.root/'future.parquet').exists())


if __name__=='__main__':unittest.main()
