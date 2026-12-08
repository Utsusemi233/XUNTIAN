from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import io,json
from model_real_exam import paid
from model_replay_runtime import call_path
from model_billing_summary import estimate


class Response(io.StringIO):
    headers={'Content-Type':'application/json'}


def response(content,finish='stop',completion=10):
    return Response(json.dumps(dict(choices=[dict(message=dict(content=content),finish_reason=finish)],usage=dict(prompt_tokens=100,completion_tokens=completion,total_tokens=100+completion))))


class CompactReplayTests(TestCase):
    def test_retry_filename_stays_short_and_original_is_linked(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir();identity='2026-01-07-night'
            original=dict(status='interrupted',error_type='WorkerRepairRestart',model='mimo-v2.6-flash',thinking='disabled',system='system',payload={})
            path=root/'calls'/(identity+'.json');path.write_text(json.dumps(original))
            with patch('model_io.call',return_value=({'ok':True},{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2})) as api:
                _,record=paid(root,identity,'system',{});paid(root,identity,'system',{})
                self.assertEqual(api.call_count,1)
            retry=call_path(root,record['call_identity']);self.assertLess(len(retry.name),40)
            saved=json.loads(retry.read_text());self.assertEqual(saved['original_call_path'],str(path.resolve()));self.assertEqual(saved['retry_of'],str(path.resolve()))
            self.assertEqual(json.loads(path.read_text()),original)
            self.assertLess(len(call_path(root,identity+'-worker-repair-retry-1'*100).name),40)

    def test_complete_legacy_retry_is_reused_without_calling_or_renaming_original(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir();identity='2026-01-06-worker-repair-retry-1'
            old=root/'calls'/(identity+'.json');old.write_text(json.dumps(dict(status='complete',model='mimo-v2.6-flash',thinking='disabled',system='s',payload={},response={'saved':True},usage={})));before=old.read_bytes()
            with patch('model_io.call') as api:answer,_=paid(root,identity,'s',{})
            api.assert_not_called();self.assertEqual(answer,{'saved':True});self.assertEqual(old.read_bytes(),before)
            self.assertEqual(json.loads(call_path(root,identity).read_text())['original_call_path'],str(old.resolve()))

    def test_pro_uses_shared_64k_guard_and_one_seed_retry_with_both_usages(self):
        with TemporaryDirectory() as tmp,patch('model_io.credential',return_value='test'),patch('model_io.urllib.request.urlopen',side_effect=[response('', 'length',65536),response('完整答案')]) as http:
            _,record=paid(Path(tmp),'2026-01-05-test','s',{},prose=True)
            bodies=[json.loads(c.args[0].data) for c in http.call_args_list]
            self.assertEqual(len(bodies),2);self.assertTrue(all(b['max_completion_tokens']==65536 for b in bodies))
            self.assertNotIn('seed',bodies[0]);self.assertIsInstance(bodies[1]['seed'],int)
            self.assertEqual(record['usage']['first_runaway']['usage']['completion_tokens'],65536)

    def test_second_runaway_is_not_retried_again_or_resubmitted_on_restart(self):
        from model_io import ModelOutputError
        with TemporaryDirectory() as tmp,patch('model_io.credential',return_value='test'),patch('model_io.urllib.request.urlopen',side_effect=[response('', 'length',65536),response('', 'length',65536)]) as http:
            with self.assertRaises(ModelOutputError):paid(Path(tmp),'2026-01-05-test','s',{},prose=True)
            with self.assertRaisesRegex(RuntimeError,'unresolved'):paid(Path(tmp),'2026-01-05-test','s',{},prose=True)
            self.assertEqual(http.call_count,2)

    def test_truncation_with_1000_visible_characters_is_not_a_runaway_retry(self):
        from model_io import ModelOutputError
        with TemporaryDirectory() as tmp,patch('model_io.credential',return_value='test'),patch('model_io.urllib.request.urlopen',return_value=response('字'*1000,'length',65536)) as http:
            with self.assertRaises(ModelOutputError) as error:paid(Path(tmp),'2026-01-05-test','s',{},prose=True)
            self.assertEqual(error.exception.details['reason'],'model_output_truncated');self.assertEqual(http.call_count,1)

    def test_first_runaway_usage_survives_balance_rejection_of_seed_retry(self):
        import urllib.error
        from model_io import InsufficientBalanceError
        with TemporaryDirectory() as tmp,patch('model_io.credential',return_value='test'),patch('model_io.balance_alert'),patch('model_io.urllib.request.urlopen',side_effect=[response('','length',65536),urllib.error.HTTPError('test',402,'balance',None,None)]) as http:
            with self.assertRaises(InsufficientBalanceError):paid(Path(tmp),'2026-01-05-test','s',{},prose=True)
            record=json.loads((Path(tmp)/'calls/2026-01-05-test.json').read_text())
            self.assertEqual(record['details']['first_runaway']['usage']['completion_tokens'],65536)
            self.assertEqual(http.call_count,2)

    def test_checkpoint_cost_includes_hashed_retry_and_its_first_runaway(self):
        from model_exam_usage import write
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir();identity='2026-01-05-worker-repair-retry-1'
            usage=dict(prompt_tokens=100,completion_tokens=200,total_tokens=300,first_runaway=dict(usage=dict(prompt_tokens=100,completion_tokens=65536,total_tokens=65636)))
            call_path(root,identity).write_text(json.dumps(dict(logical_identity=identity,status='complete',model='mimo-v2.6-pro',usage=usage)))
            write(root,'2026-01-05',1)
            report=json.loads((root/'1日调用成本.json').read_text());self.assertEqual(report['calls'],2)
            self.assertAlmostEqual(report['cost']['CNY'],(200*3+(65536+200)*6)/1e6)

    def test_billing_counts_runaway_cost_deduplicates_and_keeps_unknown_separate(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);base=root/'a.json';copy=root/'copy.json'
            usage=dict(prompt_tokens=100,completion_tokens=200,first_runaway=dict(usage=dict(prompt_tokens=100,completion_tokens=65536)))
            record=dict(model='mimo-v2.6-pro',started_at='2026-11-13T16:01:00Z',status='complete',usage=usage)
            records={str(base):record,str(copy):dict(record,reused_from=str(base)),str(root/'u.json'):dict(record,status='failed',usage={},error_type='TimeoutError'),str(root/'402.json'):dict(record,status='failed',usage={},error_type='InsufficientBalanceError')}
            result=estimate(records,'2026-11-14')['today_estimate']
            self.assertEqual(result['known_usage_requests'],2);self.assertEqual(result['unknown_usage_requests'],1);self.assertEqual(result['balance_rejections'],1)
            self.assertAlmostEqual(result['cost_cny'],(200*3+(65536+200)*6)/1e6)

    def test_unknown_first_runaway_usage_is_not_hidden_by_successful_second_call(self):
        record=dict(model='mimo-v2.6-pro',started_at='2026-11-14T00:00:00+08:00',status='complete',usage=dict(prompt_tokens=1,completion_tokens=1,first_runaway=dict(reason='runaway_output',usage={})))
        self.assertEqual(estimate({'a.json':record},'2026-11-14')['today_estimate']['unknown_usage_requests'],1)
