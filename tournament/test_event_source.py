import importlib.util
import gzip
import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('event_source_under_test', Path(__file__).with_name('event_source.py'))
source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(source)


def record(ident, category, at, **extra):
    return {'symbol':'SZ002131', 'category':category, 'id':ident, 'visible_at':at,
            'source':{'disclosure_at':at, **extra}}


class EventSourceTest(unittest.TestCase):
    def setUp(self):source._cache.clear()

    def test_disclosure_precision_and_missing_clock(self):
        row = {'display_time':'2024-01-31 19:14:00:380','eiTime':'2024-01-31 19:14:01:110'}
        at, field = source._disclosure(row)
        self.assertEqual(field, 'eiTime')
        self.assertEqual(at.isoformat(), '2024-01-31T19:14:01.110000+08:00')
        self.assertEqual(source._disclosure({'eiTime':'2024-01-31 00:00:00'}), (None, None))

    def test_replay_window_and_multiple_categories(self):
        at = '2026-11-03T20:11:00+08:00'
        values = [record('1','回购',at), record('2','中标',at),record('3','增持','2026-11-04T20:11:00+08:00')]
        with patch.object(source,'_calendar',return_value=['2026-11-03','2026-11-04']), \
             patch.object(source,'_historical',return_value=([r['visible_at'] for r in values],values)):
            rows = source.events_for('2026-11-04','2026-11-04T20:10:00+08:00','replay')
        self.assertEqual({r['category'] for r in rows}, {'回购','中标'})

    def test_first_day_truncation_is_visible(self):
        value = record('1','中标','2020-08-03T19:00:00+08:00')
        with patch.object(source,'_calendar',return_value=['2020-07-31','2020-08-03']), \
             patch.object(source,'_historical',return_value=([value['visible_at']],[value])):
            rows=source.events_for('2020-08-03','2020-08-03T20:10:00+08:00','replay')
        self.assertEqual(rows[0]['source']['window_start_truncated_to'],'2020-08-01')

    def test_prepare_then_cutoff_and_old_disclosure_exclusion(self):
        today=date(2026,11,9); yesterday=date(2026,11,6)
        observed=datetime(2026,11,9,20,18,tzinfo=source.TZ);old=(observed-timedelta(days=4)).isoformat()
        item=record('1','回购',observed.isoformat());item['source']['disclosure_at']=old
        sessions=[str(yesterday),str(today)]
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,11,9,20,19,tzinfo=source.TZ)
        with patch.object(source,'_calendar',return_value=sessions), \
             patch.object(source,'datetime',Clock), \
             patch.object(source,'_fetch_forward',return_value=(observed,[item])):
            prepared=source.prepare_forward(str(today))
            with self.assertRaises(source.SourceUnavailable):
                source.events_for(str(today),(observed-timedelta(seconds=1)).isoformat(),'forward')
            rows=source.events_for(str(today),(observed+timedelta(seconds=1)).isoformat(),'forward')
        self.assertEqual(prepared['cached_events'],1)
        self.assertEqual(rows,[])

    def test_forward_fixed_window_with_delayed_collection(self):
        observed=datetime(2026,11,9,20,18,tzinfo=source.TZ)
        rows=[]
        for ident,disclosure in [('before','2026-11-06T20:10:00+08:00'),
                                 ('friday_late','2026-11-06T20:11:00+08:00'),
                                 ('monday_close','2026-11-09T20:10:00+08:00'),
                                 ('monday_late','2026-11-09T20:11:00+08:00')]:
            item=record(ident,'回购',observed.isoformat());item['source']['disclosure_at']=disclosure;rows.append(item)
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,11,9,20,19,tzinfo=source.TZ)
        with patch.object(source,'_calendar',return_value=['2026-11-06','2026-11-09']), \
             patch.object(source,'datetime',Clock), \
             patch.object(source,'_fetch_forward',return_value=(observed,rows)):
            source.prepare_forward('2026-11-09')
            actual=source.events_for('2026-11-09','2026-11-09T20:18:30+08:00','forward')
            with self.assertRaises(source.SourceUnavailable):
                source.events_for('2026-11-09','2026-11-09T20:09:59+08:00','forward')
        self.assertEqual({r['id'] for r in actual},{'friday_late','monday_close'})
        class EarlyClock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,11,9,20,9,59,tzinfo=source.TZ)
        with patch.object(source,'datetime',EarlyClock):
            with self.assertRaises(source.SourceUnavailable):source.prepare_forward('2026-11-09')

    def test_source_error_is_not_empty(self):
        class Broken:
            def raise_for_status(self):pass
            def json(self):return {}
        with patch.object(source.requests,'get',return_value=Broken()):
            with self.assertRaises(source.SourceUnavailable):
                source._pages('https://example.invalid',{},data_key='data')

    def test_midnight_recovery_keeps_signal_disclosure_window(self):
        observed=datetime.fromisoformat('2026-11-07T08:00:00+08:00')
        item=record('on-time','回购',observed.isoformat())
        item['source']['disclosure_at']='2026-11-06T20:09:00+08:00'
        late=record('late','回购',observed.isoformat())
        late['source']['disclosure_at']='2026-11-07T07:00:00+08:00'
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return observed
        with patch.object(source,'_calendar',return_value=['2026-11-05','2026-11-06','2026-11-09']), \
             patch.object(source,'datetime',Clock), patch.object(source,'_fetch_forward',return_value=(observed,[item,late])):
            source.prepare_forward('2026-11-06')
            actual=source.events_for('2026-11-06',observed.isoformat(),'forward')
            self.assertEqual([r['id'] for r in actual],['on-time'])
            with self.assertRaises(source.SourceUnavailable):
                source.events_for('2026-11-06','2026-11-07T09:00:00+08:00','forward')

    def test_complete_buyback_bundle_and_fallback(self):
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,11,9,20,19,tzinfo=source.TZ)
        def row(ident,at):
            return {'id':ident,'symbol':'SZ002131','title':'关于回购公司股份方案的公告',
                    'day':'2026-11-07' if ident=='friday' else '2026-11-10',
                    'url':'https://example.invalid/'+ident,'visible_at':at}
        batch={'day':'2026-11-09','session':True,'observed_at':'2026-11-09T20:18:00+08:00',
               'buybacks':[row('friday','2026-11-06T20:11:00+08:00'),row('proof','2026-11-09T20:11:00+08:00')]}
        with tempfile.TemporaryDirectory() as tmp, patch.object(source,'datetime',Clock), \
             patch.object(source,'OBSERVATIONS',Path(tmp)):
            path=Path(tmp)/'2026-11-09T201800.json.gz'
            def save():
                with gzip.open(path,'wt',encoding='utf8') as f:json.dump(batch,f)
            save();begin=datetime(2026,11,6,20,10,tzinfo=source.TZ)
            calls=[]
            def fake_pages(url,args,*,data_key):
                calls.append((url,args.get('f_node')));return []
            with patch.object(source,'_pages',side_effect=fake_pages):
                observed,events=source._fetch_forward(date(2026,11,9),begin)
            self.assertNotIn((source.ARCHIVE_URL,6),calls)
            self.assertEqual({e['id'] for e in events},{'friday','proof'})
            self.assertEqual(events[0]['source']['disclosure_at'],'2026-11-06T20:11:00+08:00')
            self.assertEqual(events[0]['source']['notice_date'],'2026-11-07')
            self.assertEqual(events[0]['visible_at'],batch['observed_at'])
            self.assertIsNone(source._buyback_bundle(date(2026,11,9),datetime(2026,10,30,20,10,tzinfo=source.TZ)))
            batch['buybacks'].pop();save()
            self.assertIsNone(source._buyback_bundle(date(2026,11,9),begin))
            batch['buybacks_cutoff_at']='2026-11-09T20:10:10+08:00';save()
            self.assertEqual(len(source._buyback_bundle(date(2026,11,9),begin)),1)

    def test_stock_type_and_unclassified_forecast(self):
        row={'art_code':'AN1','title':'某公司:2024年度业绩预告','notice_date':'2024-01-31 00:00:00',
             'eiTime':'2024-01-30 19:00:00:000'}
        issuer={'stock_code':'300001','ann_type':'A,CYB'}
        self.assertIsNone(source._event(row,issuer))
        seen=datetime(2024,1,31,19,tzinfo=source.TZ)
        result=source._event(row,issuer,actual_seen=seen,forecast_keys={('2024-01-31','300001','2024-12-31')})
        self.assertEqual(result['category'],'业绩预增')
        self.assertEqual(result['visible_at'],seen.isoformat())
        self.assertEqual(result['source']['notice_date'],'2024-01-31')
        self.assertIsNone(source._event(row,{'stock_code':'123001','ann_type':'KZZ,Bond'}))
        hs = {'art_code':'AN2','title':'关于控股股东增持H股股份暨增持股份计划公告',
              'eiTime':'2024-01-30 19:00:00:000'}
        self.assertIsNone(source._event(hs,issuer))

if __name__=='__main__':unittest.main()
