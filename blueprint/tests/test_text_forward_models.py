"""B31 synthetic-only gates, byte bindings, blinding and complete denominators."""
from contextlib import contextmanager
from pathlib import Path
import json,sys,tempfile,unittest
from unittest.mock import patch
from xuntian.contracts import ContractError
from xuntian import text_forward_models as model
ROOT=Path('E:/XUNTIAN/workspace/private/research/blueprint-20261105/text-forward-model-entry')
sys.path.insert(0,str(ROOT))
from synthetic_fixtures import make_fixture,exercise,CannedTransport,CLOCK,PRIVATE_MARKER

@contextmanager
def fixture(*,empty=False):
    with tempfile.TemporaryDirectory(prefix='B31-test-',dir=ROOT) as folder:
        if not Path(folder).resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('test path outside owned root')
        yield make_fixture(Path(folder)/'fixture',empty=empty)

def prepare(root):return model.prepare_run(root/'authorization.json',model.file_sha(root/'authorization.json'),root/'run',_clock=CLOCK)
def write(path,value):path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')
def ready_arms(root):
    prepared=prepare(root)
    for arm in model.ARMS:model.run_arm(prepared['job_path'],prepared['job_sha256'],arm,_transport=CannedTransport(arm),_clock=CLOCK)
    return prepared

class ForwardModelTests(unittest.TestCase):
    def test_synthetic_end_to_end_full_denominators_and_no_database_or_torch(self):
        with fixture() as root,patch('sqlite3.connect',side_effect=AssertionError('No database allowed')):
            prepared,report,transports,blind=exercise(root)
            self.assertEqual(report['export_denominator'],6);self.assertEqual(report['frozen_score_denominator'],4)
            self.assertEqual(report['arms']['base']['strict_eight_correct'],1)
            self.assertEqual(report['arms']['base']['strict_eight_rate'],.25)
            self.assertEqual(report['arms']['base']['strict_correct_yield_per_export'],1/6)
            self.assertEqual(report['arms']['base']['operational_dispositions']['refused'],1)
            self.assertEqual(report['arms']['adapter']['operational_dispositions']['abstained'],1)
            self.assertEqual(report['arms']['base']['operational_dispositions']['overlength'],1)
            self.assertEqual(sum(len(t.requests) for t in transports.values()),6)
            job=json.loads(Path(prepared['job_path']).read_text(encoding='utf-8'))
            self.assertNotIn(PRIVATE_MARKER,json.dumps(job));self.assertNotIn('private-gold',json.dumps(job))
            for transport in transports.values():
                self.assertNotIn(PRIVATE_MARKER,json.dumps(transport.requests))
                self.assertTrue(all(set(r)=={'prompt','case_alias','ordinal','runtime_directory','parameters'} for r in transport.requests))
            for path in Path(blind['blind_directory']).glob('output-*.json'):
                value=json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(set(value),{'blind_id','case_alias','completion_status','text'})
            self.assertNotIn('torch',sys.modules)

    def test_early_gate_precedes_export_qualification_and_output_creation(self):
        with fixture() as root,patch.object(model,'ref_read',side_effect=AssertionError('materials must not open')):
            with self.assertRaisesRegex(ContractError,'EARLY_RUN'):
                model.prepare_run(root/'authorization.json',model.file_sha(root/'authorization.json'),root/'run',_clock='2026-11-05T13:59:00+08:00')
            self.assertFalse((root/'run').exists())

    def test_real_authorization_has_no_clock_override_or_synthetic_gpu_path(self):
        with fixture() as root:
            auth=json.loads((root/'authorization.json').read_text(encoding='utf-8'));auth['classification']='REAL_ROOT_FROZEN_WINDOW';write(root/'authorization.json',auth)
            with self.assertRaisesRegex(ContractError,'no clock override'):
                model.gate_authorization(root/'authorization.json',model.file_sha(root/'authorization.json'),_clock=CLOCK)
        with fixture() as root:
            job=prepare(root)
            with patch.object(model,'B23Generator',side_effect=AssertionError('No real model initialization')):
                with self.assertRaisesRegex(ContractError,'Synthetic fixture cannot load real weights'):
                    model.run_arm(job['job_path'],job['job_sha256'],'base',_clock=CLOCK)
            self.assertFalse((root/'run/private-raw/base/arm_claim.json').exists())

    def test_windows_raw_prompt_hash_and_lf_model_hash_both_preserved(self):
        with fixture() as root:
            job=prepare(root);value=json.loads(Path(job['job_path']).read_text(encoding='utf-8'));case=value['cases'][0]
            raw,text=model.read_prompt(case)
            self.assertIn(b'\r\n',raw);self.assertNotEqual(case['prompt_file_sha256'],case['prompt_sha256'])
            self.assertEqual(model.digest(raw),case['prompt_file_sha256']);self.assertEqual(model.digest(text.encode()),case['prompt_sha256'])

    def test_material_byte_change_rejected(self):
        with fixture() as root:
            path=root/'export/cases/01/prompt.txt';path.write_bytes(path.read_bytes()+b'x')
            with self.assertRaisesRegex(ContractError,'Root-frozen material changed'):prepare(root)

    def test_semantic_target_in_sample_rejected_even_with_updated_file_binding(self):
        with fixture() as root:
            path=root/'export/cases/01/sample.json';value=json.loads(path.read_text(encoding='utf-8'));value['target']={'secret':PRIVATE_MARKER};write(path,value)
            qpath=root/'qualification.json';q=json.loads(qpath.read_text(encoding='utf-8'));q['cases'][0]['files']['sample.json']=model.file_sha(path);write(qpath,q)
            apath=root/'authorization.json';a=json.loads(apath.read_text(encoding='utf-8'));a['qualification']['sha256']=model.file_sha(qpath);write(apath,a)
            with self.assertRaisesRegex(ContractError,'Label-bearing'):prepare(root)

    def test_arm_output_once_no_repeated_calls(self):
        with fixture() as root:
            job=prepare(root);transport=CannedTransport('base')
            model.run_arm(job['job_path'],job['job_sha256'],'base',_transport=transport,_clock=CLOCK)
            self.assertEqual(len(transport.requests),3)
            with self.assertRaises(FileExistsError):model.run_arm(job['job_path'],job['job_sha256'],'base',_transport=transport,_clock=CLOCK)
            self.assertEqual(len(transport.requests),3)

    def test_missing_receipt_stays_in_full_score_denominator(self):
        with fixture() as root:
            job=ready_arms(root);public=json.loads(Path(job['job_path']).read_text(encoding='utf-8'));case=public['cases'][0]
            path=root/f"run/private-raw/base/{case['case_alias']}.json"
            self.assertTrue(path.resolve().is_relative_to(ROOT.resolve()));path.unlink()
            report=model.score_run(job['job_path'],job['job_sha256'],root/'private-gold/gold.json',model.file_sha(root/'private-gold/gold.json'),_clock=CLOCK)
            self.assertEqual(report['arms']['base']['frozen_score_denominator'],4)
            self.assertEqual(report['arms']['base']['strict_eight_correct'],0)
            self.assertEqual(report['arms']['base']['operational_dispositions']['generation_completion_unknown'],1)

    def test_private_gold_not_opened_before_both_terminal_records(self):
        with fixture() as root:
            job=prepare(root)
            with self.assertRaisesRegex(ContractError,'before private gold is opened'):
                model.score_run(job['job_path'],job['job_sha256'],root/'does-not-exist-private-gold.json','0'*64,_clock=CLOCK)

    def test_gold_commitment_cannot_change_after_outputs(self):
        with fixture() as root:
            job=ready_arms(root)
            with self.assertRaisesRegex(ContractError,'pre-generation commitment'):
                model.score_run(job['job_path'],job['job_sha256'],root/'does-not-exist-private-gold.json','0'*64,_clock=CLOCK)

    def test_no_event_zero_denominator_is_not_perfect_accuracy(self):
        with fixture(empty=True) as root:
            _,report,transports,_=exercise(root)
            self.assertEqual(report['window_status'],'NO_VALID_EVENT');self.assertEqual(report['export_denominator'],0)
            self.assertIsNone(report['arms']['base']['strict_eight_rate'])
            self.assertIsNone(report['arms']['adapter']['span_metrics']['conditions']['macro_f1_positive'])
            self.assertEqual(sum(len(t.requests) for t in transports.values()),0)

    def test_all_rejected_is_not_reported_as_no_event(self):
        with fixture() as root:
            qpath=root/'qualification.json';q=json.loads(qpath.read_text(encoding='utf-8'))
            for row in q['cases']:row.update(decision='reject',independent=False)
            q['score_case_ids']=[];write(qpath,q)
            gpath=root/'private-gold/gold.json';g=json.loads(gpath.read_text(encoding='utf-8'));g['cases']=[];write(gpath,g)
            apath=root/'authorization.json';auth=json.loads(apath.read_text(encoding='utf-8'))
            auth['qualification']['sha256']=model.file_sha(qpath);auth['gold_sha256']=model.file_sha(gpath);write(apath,auth)
            _,report,transports,_=exercise(root)
            self.assertEqual(report['window_status'],'NO_INDEPENDENT_QUALIFIED_CASE')
            self.assertEqual(report['export_denominator'],6);self.assertEqual(report['frozen_score_denominator'],0)
            self.assertEqual(sum(len(t.requests) for t in transports.values()),0)

if __name__=='__main__':unittest.main()
