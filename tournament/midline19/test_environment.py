import sys,unittest
from pathlib import Path
import pandas as pd
sys.path.insert(0,str(Path(__file__).resolve().parent))
from environment import fit_thresholds,emotion_labels,industry_history
from inputs import attach_prev_close


class EnvironmentTests(unittest.TestCase):
    def test_exam_data_cannot_change_thresholds_or_development_labels(self):
        f=pd.DataFrame([dict(date=d,up_count=n,down_count=10-n,max_height=n+1,yesterday_limit_mean_return=n/100)
            for n,d in enumerate(pd.bdate_range('2023-12-01',periods=10).strftime('%Y-%m-%d'))])
        poisoned=pd.concat([f,pd.DataFrame([dict(date='2024-01-02',up_count=1e9,down_count=1e9,max_height=1e9,yesterday_limit_mean_return=1e9)])])
        self.assertEqual(fit_thresholds(f),fit_thresholds(poisoned))
        fit=fit_thresholds(f)
        pd.testing.assert_frame_equal(emotion_labels(f,fit),emotion_labels(poisoned,fit).iloc[:len(f)].reset_index(drop=True))
    def test_mainline_requires_three_real_sessions_and_rising_share(self):
        days=pd.bdate_range('2020-08-03',periods=5).strftime('%Y-%m-%d').tolist()
        class Toy:
            calendar=days;_industry_days=[days[0]]
            def ready(self,d):return d!=days[3]
            def frame(self,d):
                n=days.index(d)
                return pd.DataFrame([dict(symbol=f'SH60000{i}',industry=industry,open=109.,high=110.,low=108.,close=110.,volume=100.,upper=110.,factor=1.,amount=100.*(n+1) if industry=='A' else 100.)
                    for i,industry in enumerate('ABCD')]).set_index('symbol')
        f=industry_history(Toy(),days);a=f.loc[f.industry.eq('A')]
        self.assertEqual(a.mainline.tolist(),[False,False,True,False])
        self.assertEqual(a.top3_streak.tolist(),[1,2,3,1])
    def test_previous_close_cannot_skip_a_missing_exchange_session(self):
        calendar=['2026-11-03','2026-11-04','2026-11-05']
        f=pd.DataFrame([dict(symbol='SH510300',day='2026-11-03',close=4.),dict(symbol='SH510300',day='2026-11-05',close=5.)])
        self.assertTrue(attach_prev_close(f,calendar).prev_close.isna().all())
    def test_incremental_emotion_uses_prior_day_score(self):
        fit={'thresholds':{c:dict(low=0.,high=10.) for c in ('up_count','down_count','max_height','yesterday_limit_mean_return')}}
        row=pd.DataFrame([dict(date='2026-11-06',up_count=5.,down_count=5.,max_height=5.,yesterday_limit_mean_return=5.)])
        self.assertEqual(emotion_labels(row,fit,previous_score=1).emotion.iloc[0],'退潮')
        self.assertEqual(emotion_labels(row,fit,previous_score=-1).emotion.iloc[0],'修复')
    def test_missing_core_environment_never_starts_source_collection(self):
        from unittest.mock import patch
        import daily_support
        empty=pd.DataFrame(columns=['date','source_observed_at'])
        with patch('daily_support.pd.read_parquet',return_value=empty),patch('daily_support.prices',side_effect=AssertionError('must not collect before core')):
            self.assertEqual(daily_support.update('2026-11-06')['status'],'core_environment_not_ready')


if __name__=='__main__':unittest.main()
