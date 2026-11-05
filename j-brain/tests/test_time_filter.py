"""只检验指南的时点底线；不检验非关键实现细节。"""
import json
from pathlib import Path
import sys
import unittest
from datetime import datetime,timezone
from unittest.mock import patch
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import label_days
from data_pipeline import UID,closed_days


def row(mid,time,text,uid=UID,gid='1',**extra):
    return dict(id=mid,time=time,text=text,sender_uid=uid,gid=gid,**extra)


class TimeFilterTests(unittest.TestCase):
    def build(self,rows,part=None):
        states={'2026-08-03':{'date':'2026-08-03'},'2026-08-04':{'date':'2026-08-04'},
                '2026-08-05':{'date':'2026-08-05','secret':'未来行情'}}
        with patch.object(label_days,'jsonl',return_value=[]), patch.object(label_days,'trading_calendar',return_value=sorted(states)):
            return label_days.build_input('2026-08-04',rows,states,part)

    def test_next_day_messages_and_market_never_enter(self):
        text,allowed=self.build([row('1','2026-08-04T01:30:00Z','今天买'),row('2','2026-08-05T01:30:00Z','次日结果')])
        self.assertNotIn('次日结果',text)
        self.assertNotIn('未来行情',text)
        self.assertEqual({r['id'] for r in allowed.values()},{'1'})
        self.assertEqual(json.loads(text.splitlines()[0])['state_prev']['date'],'2026-08-03')

    def test_peer_context_is_earlier_same_group_three_minutes(self):
        rows=[row('a','2026-08-04T01:26:59Z','太早',uid='peer'),
              row('b','2026-08-04T01:27:00Z','前话',uid='peer'),
              row('c','2026-08-04T01:29:00Z','其他群',uid='peer',gid='2'),
              row('j','2026-08-04T01:30:00Z','买入'),
              row('d','2026-08-04T01:30:01Z','未来群友',uid='peer')]
        text,allowed=self.build(rows)
        self.assertIn('前话',text)
        for value in ('太早','其他群','未来群友'):
            self.assertNotIn(value,text)
        self.assertEqual({r['id'] for r in allowed.values()},{'j'})

    def test_midnight_uses_beijing_date(self):
        text,allowed=self.build([row('1','2026-08-03T16:01:00Z','北京时间零点'),row('2','2026-08-04T16:01:00Z','次日零点')])
        self.assertIn('北京时间零点',text)
        self.assertNotIn('次日零点',text)
        self.assertEqual({r['id'] for r in allowed.values()},{'1'})

    def test_forwarded_and_recalled_messages_not_attributed(self):
        text,allowed=self.build([row('1','2026-08-04T01:30:00Z','转发他人观点',forwarded=True),
                                 row('2','2026-08-04T01:31:00Z','已撤回',recalled=True),
                                 row('3','2026-08-04T01:32:00Z','本人发言')])
        self.assertNotIn('转发他人观点',text)
        self.assertNotIn('已撤回',text)
        self.assertEqual({r['id'] for r in allowed.values()},{'3'})

    def test_current_session_not_closed_before_1500(self):
        dates=['2026-11-04','2026-11-05']
        self.assertEqual(closed_days(dates,datetime(2026,11,5,6,59,tzinfo=timezone.utc)),['2026-11-04'])

    def test_future_observation_file_cannot_enter_state(self):
        dates=['2026-11-04','2026-11-05','2026-11-06']
        self.assertEqual(closed_days(dates,datetime(2026,11,5,7,0,tzinfo=timezone.utc)),['2026-11-04','2026-11-05'])

    def test_input_cutoff_includes_market_observation_and_j_time(self):
        header={'state':{'source_observed_at':'2026-11-10T20:05:00+08:00'},
                'state_prev':{'source_observed_at':'2026-11-09T18:00:00+08:00'}}
        allowed={'J1':row('1','2026-11-10T11:55:00Z','本人发言')}
        self.assertEqual(label_days.input_cutoff(json.dumps(header),allowed),'2026-11-10T20:05:00+08:00')
        header['state']['source_observed_at']='2026-11-10T19:50:00+08:00'
        self.assertEqual(label_days.input_cutoff(json.dumps(header),allowed),'2026-11-10T19:55:00+08:00')

    def test_missing_or_invalid_market_observation_stays_unknown(self):
        allowed={'J1':row('1','2026-11-10T11:55:00Z','本人发言')}
        for value in (None,'unknown','2026-11-10T20:00:00'):
            header={'state':{'source_observed_at':value}}
            self.assertIsNone(label_days.input_cutoff(json.dumps(header),allowed))

    def test_reused_segment_without_clock_is_not_backdated(self):
        early={'input_cutoff':'2026-11-10T20:00:00+08:00','input_snapshot_at':'2026-11-10T20:08:00+08:00'}
        late={'input_cutoff':'2026-11-10T20:05:00+08:00','input_snapshot_at':'2026-11-10T20:20:00+08:00'}
        self.assertEqual(label_days.input_provenance([early,late]),late)
        self.assertEqual(label_days.input_provenance([early,{}]),{'input_cutoff':None,'input_snapshot_at':None})

    def test_human_consumer_only_runs_for_today_after_p1_release(self):
        spec=SimpleNamespace(loader=SimpleNamespace(exec_module=lambda module:None))
        phase=SimpleNamespace(released=Mock(return_value=False))
        with patch.object(label_days,'datetime') as clock, \
             patch.object(label_days.importlib.util,'spec_from_file_location',return_value=spec), \
             patch.object(label_days.importlib.util,'module_from_spec',return_value=phase), \
             patch.object(label_days.subprocess,'run') as run:
            clock.now.return_value=datetime(2026,11,10,12,20,tzinfo=timezone.utc).astimezone(label_days.TZ)
            label_days.forward_today('2026-11-09')
            phase.released.assert_not_called()
            label_days.forward_today('2026-11-10')
            run.assert_not_called()
            phase.released.return_value=True
            label_days.forward_today('2026-11-10')
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0][-3:],['forward','--day','2026-11-10'])


if __name__=='__main__':
    unittest.main()
