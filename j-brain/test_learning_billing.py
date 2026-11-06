"""Do not charge twice for a cached day or an already-submitted failure."""
from pathlib import Path
import json
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import daily_learning as learning


class LearningBillingTests(unittest.TestCase):
    def test_empty_day_does_not_send_teaching_context_or_call_model(self):
        with TemporaryDirectory() as folder,patch.object(learning,'OUT',Path(folder)),\
             patch.object(learning,'prepare',return_value=dict(items=[])),\
             patch.object(learning,'read_teaching_context',side_effect=AssertionError('no source')),\
             patch.object(learning,'call',side_effect=AssertionError('no empty paid request')):
            learning.learn('2026-08-22')
            result=json.loads((Path(folder)/'2026-08-22.json').read_text('utf8'))
            self.assertIsNone(result['model'])
            self.assertEqual(result['usage'],{})

    def test_existing_paid_day_never_calls_again(self):
        with TemporaryDirectory() as folder,patch.object(learning,'OUT',Path(folder)),\
             patch.object(learning,'call',side_effect=AssertionError('no repeated payment')):
            (Path(folder)/'2026-08-08.json').write_text('{}','utf8')
            learning.learn('2026-08-08')

    def test_submitted_failure_cannot_use_dns_resume(self):
        with TemporaryDirectory() as folder,patch.object(learning,'OUT',Path(folder)),\
             patch.object(learning,'call',side_effect=AssertionError('no repeated payment')):
            path=Path(folder)/'2026-08-09-failure.json'
            path.write_text(json.dumps(dict(details=dict(finish_reason='length'),partial_text='paid answer')),'utf8')
            with self.assertRaises(RuntimeError):learning.learn('2026-08-09',resume_unsent=True)
            self.assertEqual(json.loads(path.read_text('utf8'))['partial_text'],'paid answer')

    def test_unsent_dns_requires_explicit_resume_then_cache_stops_further_calls(self):
        with TemporaryDirectory() as folder,patch.object(learning,'OUT',Path(folder)),\
             patch.object(learning,'prepare',return_value=dict(j_input_messages=1,discussion_input_messages=0,items=[{}])),\
             patch.object(learning,'read_teaching_context',return_value={'body':'local teaching'}),\
             patch.object(learning,'format_input',return_value='new source'),\
             patch.object(learning,'call',return_value=({'summary':'review'},{'total_tokens':1})) as model:
            path=Path(folder)/'2026-08-09-failure.json'
            path.write_text(json.dumps(dict(details=dict(errno=11001,request_sent=False),partial_text='')),'utf8')
            with self.assertRaises(RuntimeError):learning.learn('2026-08-09')
            learning.learn('2026-08-09',resume_unsent=True)
            learning.learn('2026-08-09',resume_unsent=True)
            self.assertEqual(model.call_count,1)
            self.assertTrue(path.exists())


if __name__=='__main__':unittest.main()
