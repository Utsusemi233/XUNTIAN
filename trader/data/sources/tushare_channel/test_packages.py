"""Local archive occurrence semantics and historical decision boundaries."""
import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

import pandas as pd

from .packages import import_archive, read_dragon_history


class PackageSemantics(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)

    def tearDown(self):self.tmp.cleanup()

    def archive(self,api,rows):
        folder=self.root/api;folder.mkdir()
        path=folder/(api+'.tar.gz')
        payload=pd.DataFrame(rows).to_parquet(index=False)
        with tarfile.open(path,'w:gz') as bundle:
            info=tarfile.TarInfo(api+'/part.parquet');info.size=len(payload)
            bundle.addfile(info,io.BytesIO(payload))
        path.with_name(path.name+'.sha256').write_text(hashlib.sha256(path.read_bytes()).hexdigest())

    def test_same_institution_label_preserves_seats_and_both_rank_sides(self):
        base=dict(trade_date='20260105',ts_code='000001.SZ',reason='日涨幅',exalter='机构专用',side='0',buy=100.,sell=10.,net_buy=90.)
        self.archive('top_inst',[base,base,dict(base,buy=200.),dict(base,side='1')])
        out=self.root/'out';meta=import_archive('top_inst',root=self.root,out=out)
        frame,_=read_dragon_history('top_inst','2026-01-06T09:15:00+08:00',out=out)
        self.assertEqual(len(frame),4)
        self.assertEqual(meta['same_display_label_rows'],3)
        self.assertEqual(frame['_archive_row'].nunique(),4)
        self.assertEqual(frame['_amounts_consistent'].sum(),3)
        empty,_=read_dragon_history('top_inst','2026-01-06T09:15:00+08:00',symbols=[],out=out)
        self.assertTrue(empty.empty)

    def test_reasons_kept_conflicting_values_separated_and_today_excluded(self):
        base=dict(trade_date='20260105',ts_code='000001.SZ',reason='日涨幅',close=10.)
        rows=[base,base,dict(base,reason='三日涨幅'),dict(base,reason='换手率',close=11.),
              dict(base,reason='换手率',close=12.),dict(base,trade_date='20260106')]
        self.archive('top_list',rows);out=self.root/'out'
        meta=import_archive('top_list',root=self.root,out=out)
        self.assertEqual(meta['identical_duplicate_rows'],1)
        self.assertEqual(meta['ambiguous_version_rows'],2)
        for at in ('2026-01-06T09:15:00+08:00','2026-01-06T21:05:00+08:00','2026-01-06T01:15:00+00:00'):
            frame,_=read_dragon_history('top_list',at,start_day='2026-01-05',symbols=['000001.SZ'],out=out)
            self.assertEqual(set(frame.reason),{'日涨幅','三日涨幅'})
            self.assertEqual(set(frame.trade_date),{'20260105'})
        self.assertTrue(import_archive('top_list',root=self.root,out=out)['reused'])
        with self.assertRaises(ValueError):read_dragon_history('top_list','2026-01-06T09:15:00',out=out)


if __name__=='__main__':unittest.main()
