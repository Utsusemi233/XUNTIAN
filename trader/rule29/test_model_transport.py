import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from model_real_exam import paid,cached_repair_payload,preserved_repair


class TransportTests(unittest.TestCase):
    def test_selected_execution_repair_also_preserves_its_completed_original_request(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'calls').mkdir()
            first=dict(status='complete',system='s',payload=dict(原稿='另一经济输入',必须修复=['other']),model='mimo-v2.6-pro',thinking='enabled',response='旧根答卷',usage={})
            selected=dict(first,payload=dict(原稿='本轮原稿',必须修复=['real','false-positive']),response='本轮完整修稿')
            (root/'calls/r.json').write_text(json.dumps(first),'utf8');path=root/'calls/r-execution-repair.json';path.write_text(json.dumps(selected),'utf8');before=path.read_bytes()
            identity,payload=preserved_repair(root,'r','s',dict(原稿='本轮原稿',必须修复=['real']))
            self.assertEqual(identity,'r-execution-repair');self.assertEqual(payload,selected['payload'])
            with patch('model_io.call') as api:
                answer,_=paid(root,identity,'s',payload,prose=True);api.assert_not_called();self.assertEqual(answer,'本轮完整修稿')
            self.assertEqual(path.read_bytes(),before)
    def test_readonly_source_only_reuses_identical_economic_request(self):
        with TemporaryDirectory() as folder:
            old=Path(folder)/'old';new=Path(folder)/'new'
            (old/'calls').mkdir(parents=True);new.mkdir()
            source=old/'calls/2026-01-05-x.json'
            record=dict(status='complete',system='s',payload={'cash':100},model='mimo-v2.6-flash',thinking='disabled',response={'ok':True},usage={})
            source.write_text(json.dumps(record),'utf8');original=source.read_bytes()
            (new/'reuse-source.json').write_text(json.dumps({'root':str(old)}),'utf8')
            with patch('model_io.call',return_value=({'new':True},{})) as api:
                answer,r=paid(new,'2026-01-05-x','s',{'cash':100});api.assert_not_called()
                self.assertEqual(answer,{'ok':True});self.assertEqual(r['reused_from'],str(source.resolve()))
            self.assertEqual(source.read_bytes(),original)
    def test_corrected_checker_reuses_completed_rewrite_without_another_pro_call(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'calls').mkdir()
            payload=dict(原稿='原计划',原始个股事实={'甲':10},必须修复=['real','false-positive'])
            prior=dict(status='complete',system='s',payload=payload,model='mimo-v2.6-pro',thinking='enabled',response='原完整改写',usage={})
            path=root/'calls/r.json';path.write_text(json.dumps(prior),'utf8');original=path.read_bytes()
            corrected=dict(payload,必须修复=['real'])
            with patch('model_io.call') as api:
                answer,_=paid(root,'r','s',cached_repair_payload(prior,'s',corrected),prose=True)
                self.assertEqual(answer,'原完整改写');api.assert_not_called()
            self.assertEqual(path.read_bytes(),original)
            changed=dict(corrected,原始个股事实={'甲':11})
            self.assertEqual(cached_repair_payload(prior,'s',changed),changed)
            with self.assertRaisesRegex(ValueError,'causal input'):paid(root,'r','s',changed,prose=True)
    def test_confirmed_timeout_preserves_record_and_reuses_one_identical_retry(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'calls').mkdir()
            path=root/'calls/x.json'
            failed=dict(status='failed',error_type='TimeoutError',system='s',payload={'p':1},
                        model='mimo-v2.6-flash',thinking='disabled',reasoning_tokens=None)
            path.write_text(json.dumps(failed),'utf8');original=path.read_bytes()
            with patch('model_io.call',return_value=({'ok':True},{'total_tokens':10})) as api:
                answer,record=paid(root,'x','s',{'p':1})
                self.assertEqual(answer,{'ok':True})
                self.assertEqual(record['call_identity'],'x-transport-retry-1')
                paid(root,'x','s',{'p':1})
                self.assertEqual(api.call_count,1)
            self.assertEqual(path.read_bytes(),original)
            with self.assertRaisesRegex(ValueError,'causal input'):
                paid(root,'x','s',{'p':2})

    def test_unresolved_request_is_never_repeated(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'calls').mkdir()
            (root/'calls/x.json').write_text(json.dumps(dict(status='started',system='s',payload={},
                model='mimo-v2.6-flash',thinking='disabled')),'utf8')
            with patch('model_io.call') as api:
                with self.assertRaisesRegex(RuntimeError,'unresolved'):paid(root,'x','s',{})
                api.assert_not_called()
