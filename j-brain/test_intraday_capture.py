"""Calendar/session and existing-cursor checks. Never calls the QQ export API."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import intraday_capture as live
from data_pipeline import stamp

CALENDAR={'2026-11-06','2026-11-09','2026-11-11'}


def at(text):return stamp('2026-11-09T'+text+'+08:00')


class IntradayCaptureTests(unittest.TestCase):
    def test_weekend_and_closed_weekday_skip(self):
        self.assertFalse(live.eligible(stamp('2026-11-07T10:00:00+08:00'),CALENDAR))
        self.assertFalse(live.eligible(stamp('2026-11-10T10:00:00+08:00'),CALENDAR))

    def test_auction_lunch_and_close_boundaries(self):
        for time,expected in [('09:14:59',False),('09:15:00',True),('11:30:59',True),('11:31:00',False),
                              ('12:59:59',False),('13:00:00',True),('15:00:59',True),('15:01:00',False)]:
            self.assertEqual(live.eligible(at(time),CALENDAR),expected,time)

    def test_next_slot_has_nineteen_trading_ticks(self):
        self.assertEqual(len(live.SLOTS),19)
        self.assertEqual(live.next_slot(stamp('2026-11-06T22:00:00+08:00'),CALENDAR),'2026-11-09T09:15:00+08:00')
        self.assertEqual(live.next_slot(at('11:30:10'),CALENDAR),'2026-11-09T13:00:00+08:00')

    def test_completed_cursor_uses_later_watermark_and_small_overlap(self):
        latest={'g':at('09:10:00')}
        state={'g':dict(status='completed',end=at('09:30:00').isoformat(),audio_gaps=False)}
        windows=live.capture.incremental_windows(latest,state,{'g'},at('09:45:00'))
        self.assertEqual(windows['g'],(at('09:20:00'),at('09:45:00')))
        latest['g']=at('09:40:00')
        self.assertEqual(live.capture.incremental_windows(latest,state,{'g'},at('09:45:00'))['g'][0],at('09:30:00'))

    def test_running_export_keeps_original_window_and_handle(self):
        state={'g':dict(status='running',task_id='original-task',start=at('09:00:00').isoformat(),end=at('09:15:00').isoformat())}
        before=deepcopy(state)
        windows=live.capture.incremental_windows({'g':at('09:20:00')},state,{'g'},at('09:30:00'))
        self.assertEqual(windows['g'],(at('09:00:00'),at('09:15:00')))
        self.assertEqual(state,before)

    def test_reuse_upstream_scope_but_resume_its_already_started_export(self):
        first,second,*_=sorted(live.GROUPS)
        state={first:dict(status='running',task_id='original-task')}
        self.assertEqual(live.export_groups({first,second},state),(live.GROUPS-{first,second})|{first})

    def test_read_only_and_outside_session_never_start_collection(self):
        gid=sorted(live.GROUPS)[0]
        with TemporaryDirectory() as folder,patch.object(live,'HERE',Path(folder)),\
             patch.object(live,'trading_calendar',return_value=sorted(CALENDAR)),\
             patch.object(live,'upstream_groups',return_value=set()),\
             patch.object(live,'jsonl',return_value=[dict(gid=gid,time=at('09:00:00').isoformat())]),\
             patch.object(live.capture,'run',side_effect=AssertionError('no real capture')):
            plan=live.run(check=True,at=at('09:15:00'))
            self.assertEqual(plan['status'],'read_only_plan')
            self.assertEqual(list(plan['windows']),[gid])
            self.assertEqual(live.run(check=False,at=at('12:00:00'))['status'],'outside_trading_session')
            self.assertEqual(list(Path(folder).iterdir()),[])


if __name__=='__main__':unittest.main()
