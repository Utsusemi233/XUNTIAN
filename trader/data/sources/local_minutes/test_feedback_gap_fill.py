"""Prepared local remainder keeps fixed keys, native values and real clocks."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import pandas as pd

from . import feedback_gap_fill as fill


class FeedbackGapFill(unittest.TestCase):
    def fixture(self,root):
        path=root/'native.parquet'
        pd.DataFrame(dict(timestamp=[pd.Timestamp('2026-01-05T09:31:00+08:00')],
            code=['SH600355'],open=[2.25],high=[2.26],low=[2.24],close=[2.25],
            volume_native=[100.],volume_shares=[100.],amount_native=[225.],amount_yuan=[225.],
            source_file=['original.parquet'],input_valid=[True])).to_parquet(path,index=False)
        manifest=root/'plan.json'
        manifest.write_text(json.dumps(dict(windows=[dict(symbol='SH600355',day='2026-01-05',
            local_attempt=dict(status='comparable_raw_window',observed_at='2026-11-07T05:41:00+08:00',
                window_file=str(path),window_sha256=sha256(path.read_bytes()).hexdigest()))])),encoding='utf8')
        return path,manifest

    def test_actual_clock_and_exact_requested_key(self):
        with TemporaryDirectory() as tmp:
            path,manifest=self.fixture(Path(tmp))
            with patch.object(fill,'PLAN',manifest):
                early=fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05',as_of='2026-11-07T05:40:59+08:00')
                ready=fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05',as_of='2026-11-07T05:41:00+08:00')
                other=fill.read_gap_fill_window('SH600355','2026-01-06','2026-01-06')
        self.assertTrue(early['frame'].empty and not early['sources'])
        self.assertEqual(len(ready['frame']),1)
        self.assertEqual(ready['frame'].volume_shares.iloc[0],100.)
        self.assertEqual(ready['frame'].open.iloc[0],2.25)
        self.assertTrue(other['frame'].empty)

    def test_changed_prepared_bytes_rejected(self):
        with TemporaryDirectory() as tmp:
            path,manifest=self.fixture(Path(tmp));path.write_bytes(b'changed source')
            with patch.object(fill,'PLAN',manifest),self.assertRaisesRegex(ValueError,'Prepared feedback source changed'):
                fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05')

    def test_explicit_training_plan_does_not_leak_into_default_cohort(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);path,manifest=self.fixture(root)
            data=json.loads(manifest.read_text('utf8'))
            data['windows'][0]['local_attempt']['source_family']='annual_parquet'
            manifest.write_text(json.dumps(data),encoding='utf8')
            with patch.object(fill,'PLAN',root/'absent-default.json'):
                default=fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05')
                early=fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05',as_of='2026-11-07T05:40:59+08:00',plan_path=manifest)
                ready=fill.read_gap_fill_window('SH600355','2026-01-05','2026-01-05',plan_path=manifest)
        self.assertTrue(default['frame'].empty and early['frame'].empty)
        self.assertEqual(len(ready['frame']),1)
        self.assertEqual(ready['sources'][0]['family'],'annual_parquet')


if __name__=='__main__':unittest.main()
