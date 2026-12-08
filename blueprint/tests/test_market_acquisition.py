"""Synthetic originals exercise the normal acquire -> evaluate -> purge consumer."""
import argparse
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from scripts import three_way_forward as forward
from xuntian.market_acquisition import acquire_daily, load_acquired_daily


SYMBOLS=['SZ000001','SH600001']
DAYS=['2026-01-05','2026-01-06','2026-01-07','2026-01-08','2026-01-09',
      '2026-01-12','2026-01-13','2026-01-14']
TIMELY='2026-01-12T18:00:00+08:00'
BEFORE='2026-01-13T14:00:00+08:00'
AFTER='2026-01-14T18:00:00+08:00'


def provider(root,days=DAYS[:6],revision=0):
    (root/'calendars').mkdir(parents=True,exist_ok=True)
    (root/'calendars/day.txt').write_text('\n'.join(days)+'\n',encoding='utf-8')
    for n,symbol in enumerate(SYMBOLS):
        directory=root/'features'/symbol.lower();directory.mkdir(parents=True,exist_ok=True)
        for field,offset in [('open',0),('high',4),('low',-2),('close',1),('volume',1000)]:
            values=[100+i*(n+1)+offset for i in range(len(days))]
            if field=='close' and n==0:values[5]+=revision
            (directory/(field+'.day.bin')).write_bytes(struct.pack('<'+'f'*(len(values)+1),0,*values))


def frozen():
    assumptions=dict(round_trip_cost_bps=10,single_name_cap=.2,gross_long_budget=1)
    common=dict(snapshot_id='synthetic-originals',cutoff='2026-01-05T16:00:00+08:00',
        universe=SYMBOLS,risk_budget=assumptions,decision_ready_at='2026-01-05T16:00:00+08:00')
    branches={b:dict(deepcopy(common),name=b,rows=[dict(symbol=s,score=score,status='scored',
        event_ids=[],source_group_ids=[]) for s,score in zip(SYMBOLS,(.7,.4))])
        for b in ('factor_only','event_only','combined')}
    return dict(id='controlled:synthetic',snapshot=dict(universe=SYMBOLS,calendar=DAYS),
        research=dict(signals=dict(common=common,branches=branches)),
        benchmark_spec=dict(name='synthetic-two-equal-entry',symbols=SYMBOLS),assumptions=assumptions,
        entry_session=DAYS[1],endpoint_session=DAYS[5],evaluation_split_end='2026-01-13T15:00:00+08:00')


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory();self.addCleanup(self.temporary.cleanup)
        self.root=Path(self.temporary.name);self.provider=self.root/'provider';provider(self.provider)
        self.store=self.root/'acquisitions';self.frozen=self.root/'frozen';self.frozen.mkdir()
        (self.frozen/'forward-inputs.json').write_text(json.dumps(frozen()),encoding='utf-8')

    def capture(self,at,store=None):
        with patch('xuntian.market_acquisition._now',return_value=at):
            return acquire_daily(self.provider,SYMBOLS,start=DAYS[1],end=DAYS[5],store=store or self.store)

    def replay(self,reference,at,name):
        args=argparse.Namespace(frozen=self.frozen,output=self.root/name,acquisition=reference,
            provider=None if reference else self.provider)
        with patch.object(forward,'now',return_value=at),redirect_stdout(io.StringIO()):
            result=forward.evaluate(args)
        return result,json.loads((args.output/'market_rows.json').read_text('utf-8'))

    def test_normal_replay_preserves_members_and_values_across_boundary(self):
        ref=self.capture(TIMELY)
        before,rows_before=self.replay(ref,BEFORE,'before')
        # Mutable source can change; replay consumes the captured originals.
        provider(self.provider,DAYS,revision=2)
        after,rows_after=self.replay(ref,AFTER,'after')
        self.assertEqual(before['strict_common_count'],2)
        self.assertEqual(after['strict_common_count'],2)
        self.assertEqual(before['records'],after['records'])
        self.assertEqual(before['strict_metrics'],after['strict_metrics'])
        self.assertEqual(rows_before,rows_after)
        self.assertEqual({r['available_at'] for r in rows_after},{TIMELY})
        self.assertNotEqual(before['as_of'],after['as_of'])
        self.assertEqual(after['clock_audit']['evaluation_split_end'],frozen()['evaluation_split_end'])

    def test_appended_originals_keep_first_version_but_revision_is_late(self):
        original=self.capture(TIMELY)
        provider(self.provider,DAYS)
        appended=self.capture(AFTER)
        result,rows=self.replay(appended,AFTER,'appended')
        self.assertEqual(result['strict_common_count'],2)
        self.assertEqual({r['available_at'] for r in rows},{TIMELY})
        provider(self.provider,DAYS,revision=2)
        revised=self.capture(AFTER)
        result,rows=self.replay(revised,AFTER,'revised')
        changed=next(r for r in rows if r['symbol']==SYMBOLS[0] and r['session']==DAYS[5])
        self.assertEqual(changed['available_at'],AFTER)
        self.assertEqual(result['strict_common_count'],0)
        self.assertEqual({x['reason'] for x in result['actual_clock_purge']['excluded']},{'label_crosses_split_boundary'})
        self.assertEqual(len(result['raw_label_actual_clock_purge']['splits']['forward']),1)
        unchanged,_=self.replay(original,AFTER,'old-original')
        self.assertEqual(unchanged['strict_common_count'],2)

    def test_genuinely_late_and_unknown_legacy_remain_separate(self):
        late=self.capture(AFTER)
        late_result,_=self.replay(late,AFTER,'late')
        self.assertEqual({r['label']['status'] for r in late_result['records']},{'matured'})
        self.assertEqual({x['reason'] for x in late_result['actual_clock_purge']['excluded']},{'label_crosses_split_boundary'})
        # Backdated filesystem mtimes do not establish price availability.
        for file in self.provider.rglob('*'):
            if file.is_file():os.utime(file,(1,1))
        unknown,rows=self.replay(None,AFTER,'unknown')
        self.assertEqual({r['label']['status'] for r in unknown['records']},{'unknown_availability'})
        self.assertEqual({r['available_at'] for r in rows},{None})
        self.assertEqual({x['reason'] for x in unknown['actual_clock_purge']['excluded']},{'unmatured_or_unavailable_label'})
        self.assertEqual(late_result['strict_common_count'],0);self.assertEqual(unknown['strict_common_count'],0)

    def test_changed_original_bytes_fail_without_restamping(self):
        ref=self.capture(TIMELY);reference=json.loads(ref.read_text('utf-8'))
        receipt_path=Path(reference['store'])/reference['receipt']['path']
        raw=receipt_path.parent/'raw/features/sz000001/close.day.bin'
        raw.write_bytes(raw.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'original bytes changed'):
            self.replay(ref,AFTER,'tampered')

    def test_frozen_clock_references_survive_index_change_and_detect_tampering(self):
        ref=self.capture(TIMELY)
        with self.assertRaisesRegex(ValueError,'scope differs'):
            load_acquired_daily(ref,symbols=SYMBOLS[::-1],start=DAYS[1],end=DAYS[5])
        row=load_acquired_daily(ref,symbols=SYMBOLS,start=DAYS[1],end=DAYS[5])['rows'][0]
        pointer=self.store/'first-seen'/(row['row_version_sha256']+'.json')
        # Replay uses its frozen references, independent of the mutable registrar.
        altered=json.loads(pointer.read_text('utf-8'));altered['receipt']['sha256']='0'*64
        pointer.write_text(json.dumps(altered),encoding='utf-8')
        replay=load_acquired_daily(ref,symbols=SYMBOLS,start=DAYS[1],end=DAYS[5])
        self.assertEqual({r['available_at'] for r in replay['rows']},{TIMELY})
        reference=json.loads(ref.read_text('utf-8'))
        manifest=self.store/reference['availability']['path']
        manifest.write_bytes(manifest.read_bytes()+b'changed')
        with self.assertRaisesRegex(ValueError,'availability manifest SHA mismatch'):
            load_acquired_daily(ref,symbols=SYMBOLS,start=DAYS[1],end=DAYS[5])

    def test_unclosed_source_calendar_is_not_acquired(self):
        with self.assertRaisesRegex(ValueError,'unclosed/future'):
            self.capture('2026-01-12T14:59:00+08:00')
        self.assertFalse((self.store/'captures').exists())


if __name__=='__main__':unittest.main()
