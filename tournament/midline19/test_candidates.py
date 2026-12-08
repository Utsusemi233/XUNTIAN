import sys,sqlite3,json,tempfile,unittest
from pathlib import Path
import pandas as pd
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parent))
from candidates import held_symbols,indicator_row


class CandidateTests(unittest.TestCase):
    def test_union_of_live_lots_across_four_comparison_books(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'books.sqlite'
            with sqlite3.connect(p) as db:
                db.execute('CREATE TABLE books(id TEXT,state TEXT)')
                for i,lots in enumerate([[dict(symbol='SH600000',quantity=100)],[dict(symbol='SH600000',quantity=200)],
                    [dict(symbol='SH510300',quantity=0)],[dict(symbol='SH515080',quantity=100)]]):
                    db.execute('INSERT INTO books VALUES (?,?)',(str(i),json.dumps(dict(lots=lots))))
            db.close()
            self.assertEqual(held_symbols(p),{'SH600000','SH515080'})
    def test_held_etf_indicator_does_not_require_triggered_candidate(self):
        days=pd.bdate_range('2026-01-01',periods=60).strftime('%Y-%m-%d').tolist()
        f=pd.DataFrame([dict(symbol='SH510300',day=d,close=4.,close_adj=2.,low=3.9,observed_at='2026-04-01T15:01:00+08:00') for d in days]).set_index(['symbol','day'])
        class Toy:_symbols={}
        r=indicator_row(days[-1],'SH510300',Toy(),f)
        self.assertEqual(r['ma10'],4.);self.assertEqual(r['ma60'],4.)
    def test_stock_ma_is_raw_cny_not_native_normalized_price(self):
        class Toy:
            _symbols={'SH600000':0};_dates={'2026-11-06':59};_obs={}
            data={'close':np.ones((60,1))}
            def ready(self,d):return True
            def frame(self,d):return pd.DataFrame([dict(factor=.2,low=.9)],index=['SH600000'])
        r=indicator_row('2026-11-06','SH600000',Toy(),pd.DataFrame())
        self.assertEqual(r['ma10'],5.);self.assertEqual(r['ma60'],5.)


if __name__=='__main__':unittest.main()
