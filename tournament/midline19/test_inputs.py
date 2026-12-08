import sys,tempfile,json
from pathlib import Path
import unittest
from unittest.mock import patch
import pandas as pd
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))
from features import price_features,parent_profit_asof,align_us10
from dividends import parse_dividends


class MidlineTests(unittest.TestCase):
    def bars(self,n=300):
        dates=pd.bdate_range('2020-01-01',periods=n).strftime('%Y-%m-%d').tolist()
        f=pd.DataFrame(dict(day=dates,symbol='SH000986',open=140.,high=141.,low=139.,close=140.,volume=100.,amount=100.))
        f.loc[n-100,'high']=200.;return dates,f
    def test_price_signal_only_completed_prefix(self):
        dates,f=self.bars();f.loc[295:,'volume']=30.
        first=price_features(f,dates)
        self.assertTrue(first.goodprice.iloc[-1])
        future=f.iloc[-1:].copy();future['day']='2030-01-02';future[['close','high','amount']]=999999.
        grown=price_features(pd.concat([f,future]),dates+['2030-01-02'])
        pd.testing.assert_frame_equal(first,grown.iloc[:len(first)].reset_index(drop=True))
        self.assertTrue(first.goodprice.iloc[:249].isna().all())
    def test_capitulation_after_prior_drawdown_and_not_low_close(self):
        dates,f=self.bars();f.loc[299,['amount','low']]=[250.,135.]
        self.assertTrue(price_features(f,dates).capitulation.iloc[-1])
        f.loc[299,'low']=140.
        self.assertFalse(price_features(f,dates).capitulation.iloc[-1])
    def test_missing_session_is_not_filled(self):
        dates,f=self.bars();f=f.drop(index=290)
        result=price_features(f,dates)
        self.assertTrue(pd.isna(result.goodprice.iloc[-1]));self.assertTrue(pd.isna(result.capitulation.iloc[-1]))
    def test_no_membership_no_prosperity_and_combo(self):
        dates,f=self.bars();f.loc[295:,'volume']=30.
        result=price_features(f,dates)
        self.assertTrue(pd.isna(result.prosperity.iloc[-1]));self.assertTrue(pd.isna(result.combo.iloc[-1]))
    def test_parent_profit_yoy_does_not_use_future_revised_version(self):
        data=pd.DataFrame([
            dict(symbol='SH600000',period='2025-09-30',NOTICE_DATE='2025-10-30',version_available_date='2025-10-30',PARENTNETPROFIT=100.),
            dict(symbol='SH600000',period='2026-09-30',NOTICE_DATE='2026-10-30',version_available_date='2026-10-30',PARENTNETPROFIT=120.),
            dict(symbol='SH600000',period='2026-09-30',NOTICE_DATE='2026-10-30',version_available_date='2026-11-07',PARENTNETPROFIT=900.)])
        with patch('features.pd.read_csv',return_value=data):
            self.assertAlmostEqual(parent_profit_asof('2026-11-05').parent_netprofit_yoy_pct.iloc[0],20.)
    def test_us_release_crosses_us_holiday_and_beijing_date(self):
        with tempfile.TemporaryDirectory() as folder:
            out=Path(folder);(out/'sources').mkdir()
            pd.DataFrame({'observation_date':['2026-07-02'],'DGS10':[4.]}).to_csv(out/'sources/DGS10.csv',index=False)
            result=align_us10(['2026-07-03','2026-07-06','2026-07-07'],out)
            self.assertTrue(result.us10y_pct.iloc[:2].isna().all());self.assertEqual(result.us10y_pct.iloc[2],4.)
    def test_cash_distribution_per_ten_and_share_split(self):
        text='''<table><tr><th>权益登记日</th><th>除息日</th><th>每10份分红</th><th>分红发放日</th></tr>
          <tr><td>2026-06-17</td><td>2026-06-18</td><td>每10份派现金0.2000元</td><td>2026-06-24</td></tr></table>
          <table><tr><th>拆分折算日</th><th>拆分类型</th><th>拆分折算比例</th></tr>
          <tr><td>2026-07-03</td><td>份额分拆</td><td>1:3.0000</td></tr></table>'''
        events,splits,no_cash=parse_dividends(text,'SH588170')
        self.assertAlmostEqual(events[0]['cash_dividend_cny_per_share'],.02)
        self.assertEqual(splits[0]['new_shares_per_old_share'],3.)
        self.assertEqual(splits[0]['effective_date'],'2026-07-03')
    def test_explicit_no_distribution_is_distinct_from_bad_parse(self):
        text='<table><tr><th>除息日</th><th>每10份分红</th></tr><tr><td>暂无分红信息!</td></tr></table>'
        self.assertTrue(parse_dividends(text,'SH588170')[2])
        with self.assertRaises(ValueError):parse_dividends('<html>temporarily unavailable</html>','SH588170')


if __name__=='__main__':unittest.main()
