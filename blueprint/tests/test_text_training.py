"""B23 preparation checks; reuse B07 cases, never construct a training corpus."""
from copy import deepcopy
from datetime import datetime,timezone
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

from xuntian.contracts import ContractError
from xuntian.text_tasks import encode_sample
from xuntian.text_training import (TRAINING_PROMPT_VERSION,REVISION,REPOSITORY,TOKENIZER_SHA256,
    training_prompt,prompt_sample,validate_partitions,validate_protocol,validate_adapter_identity,
    checked_json,digest,audit_encoding,causal_masked_loss,run_lock,load_corpus,require_development_prompts,
    project_context,project_transport_text,PROJECTION_RULE,require_full_coverage,score_strict_output)
from xuntian.text_inference import score_response

P=Path(__file__).resolve().parents[2]/'private/research/blueprint-20261105'
ROOT=P/'text-training'
HAS_TORCH=importlib.util.find_spec('torch') is not None


def existing_samples():
    return [json.loads(x) for x in (P/'text-tasks/encoding_run/samples.jsonl').read_text(encoding='utf-8').splitlines() if x]


def existing_partitions():
    split=json.loads((P/'text-tasks/encoding_run/split.json').read_text(encoding='utf-8'))
    groups=split['components']
    return {'train':groups[0]['sample_ids'], 'development':[i for g in groups[1:] for i in g['sample_ids']]}


class FakeTokenizer:
    eos_token_id=151645
    pad_token_id=151643
    truncation=None
    padding=None
    def encode(self,text,add_special_tokens=False):return [10+ord(c) for c in text]


def projection_fixture():
    # Input-only unit fixture, never a labelled sample or training corpus.
    def row(name,time,refs=(),group='g',platform='qq'):
        return {'id':platform+':'+group+':'+name,'kind':'chat_message','author_id':'author:'+name,
                'author_name':name,'group_id':group,'event_at':'2026-11-01T'+time+':00+08:00',
                'acquired_at':'2026-11-01T11:00:00+08:00','generated_at':None,'text':'literal '+name,
                'references':[{'source_id':'qq:g:'+parent,'available_at':'2026-11-01T11:01:00+08:00'} for parent in refs]}
    rows=[row('a','08:00'),row('b','09:00',['a']),row('c','08:10'),row('old','09:59'),
          row('boundary','10:00'),row('n1','10:05'),row('n2','10:10'),row('n3','10:20',['c']),
          row('other-group','10:28',group='h'),row('other-platform','10:29',platform='wechat'),
          row('tie-before','10:30'),row('focus','10:30',['b']),row('tie-after','10:30'),row('future','10:31')]
    return {'input_cutoff':'2026-11-01T12:00:00+08:00','focus_source_id':'qq:g:focus','sources':rows}


class TrainingPreparationTests(unittest.TestCase):
    def test_shared_prompt_contains_schema_and_semantics_without_label_or_metadata(self):
        sample=existing_samples()[0];original=deepcopy(sample)
        prompt=training_prompt(sample)
        self.assertIn('execution_verified',prompt);self.assertIn('schema=',prompt)
        self.assertNotIn('新造的合成',prompt)
        sample['target']={'marker':'DO_NOT_LEAK_TARGET_XYZ'}
        sample['input']['annotation_reason']='DO_NOT_LEAK_REVIEW_XYZ'
        sample['partition']='DO_NOT_LEAK_PARTITION_XYZ'
        sample['event_family']='DO_NOT_LEAK_EVENT_XYZ'
        sample['rationale']='DO_NOT_LEAK_RATIONALE_XYZ'
        self.assertEqual(training_prompt(sample),prompt)
        self.assertNotIn('DO_NOT_LEAK',training_prompt(sample))
        self.assertEqual(original['instruction'],sample['instruction'])

    def test_fixed_native_chains_four_preceding_and_tie_order(self):
        material=projection_fixture();original=deepcopy(material)
        value,audit=project_context(material)
        self.assertEqual(audit['preceding_source_ids'],['qq:g:n1','qq:g:n2','qq:g:n3','qq:g:tie-before'])
        self.assertEqual([r['id'] for r in value['sources']],
                         ['qq:g:a','qq:g:c','qq:g:b','qq:g:n1','qq:g:n2','qq:g:n3','qq:g:tie-before','qq:g:focus'])
        self.assertEqual(material,original)
        self.assertEqual(audit['original_input_sha256'],digest(original))
        self.assertEqual(audit['projected_input_sha256'],digest(value))

    def test_thirty_minute_boundary_and_unknown_native_reference(self):
        material=projection_fixture()
        keep={'qq:g:old','qq:g:boundary','qq:g:focus','qq:h:other-group'}
        material['sources']=[r for r in material['sources'] if r['id'] in keep]
        focus=next(r for r in material['sources'] if r['id']=='qq:g:focus')
        focus['references']=[{'source_id':'qq:g:missing','status':'UNAVAILABLE','native_message_id':'missing'},
                             {'source_id':'qq:h:other-group'}, {'native_message_id':'bare-id'}]
        focus['reference_observations']=[{'status':'UNAVAILABLE','available_at':'2026-11-01T11:01:00+08:00'}]
        value,audit=project_context(material)
        self.assertEqual([r['id'] for r in value['sources']],['qq:g:boundary','qq:g:focus'])
        self.assertEqual(value['sources'][-1]['reference_observations'],focus['reference_observations'])
        self.assertEqual([x['resolution_status'] for x in value['sources'][-1]['references']],
                         ['native_reference_unavailable','different_group_or_platform','native_source_id_unknown'])
        self.assertEqual(len(audit['unresolved_references']),3)

    def test_transport_xml_preserves_literal_body_quote_and_unknown_without_blob(self):
        raw='原文  不删\n[引用] 名称: <?xml version="1.0"?><msg><appmsg><title>引语 &amp; 条件</title><type>6</type><appattach><aeskey>FIXTURE_SECRET_NOT_PROMPT</aeskey></appattach></appmsg></msg>'
        body,quote,audit=project_transport_text(raw)
        self.assertEqual(body,'原文  不删');self.assertEqual(quote['title'],'引语 & 条件')
        self.assertEqual(quote['quoted_author_label'],'名称');self.assertEqual(quote['type'],'6')
        self.assertNotIn('FIXTURE_SECRET',json.dumps(quote));self.assertTrue(audit['literal_body_preserved'])
        self.assertEqual(project_transport_text('原句\n[引用] 名称: UNAVAILABLE'),('原句\n[引用] 名称: UNAVAILABLE',None,None))
        self.assertEqual(project_transport_text('<msg><appmsg><type>57</type></appmsg></msg>')[1]['text_status'],'UNAVAILABLE')
        bad='原句\n[引用] 名称: <msg><appmsg>unfinished'
        self.assertEqual(project_transport_text(bad)[0],bad)

    def test_transport_fields_omitted_without_erasing_native_quote_or_reference_clock(self):
        material=projection_fixture();focus=next(r for r in material['sources'] if r['id']=='qq:g:focus')
        focus['references'][0]['raw']={'content':'被引原话','messageId':'b',
            'referencedMessageId':'b','originUrl':'TRANSPORT_ONLY','export_blob':'TRANSPORT_ONLY'}
        projected,_=project_context(material);ref=next(r for r in projected['sources'] if r['id']=='qq:g:focus')['references'][0]
        self.assertEqual(ref['source_id'],'qq:g:b');self.assertEqual(ref['native_quote']['content'],'被引原话')
        self.assertEqual(ref['native_quote']['messageId'],'b');self.assertEqual(ref['available_at'],'2026-11-01T11:01:00+08:00')
        self.assertNotIn('TRANSPORT_ONLY',json.dumps(projected))

    def test_full_target_eos_prompt_padding_mask_and_complete_length_rejection(self):
        sample=existing_samples()[0];copy=prompt_sample(sample);copy['target']=sample['target']
        row=encode_sample(copy,FakeTokenizer(),max_length=100000,eos_token_id=151645,pad_token_id=151643)
        padded=encode_sample(copy,FakeTokenizer(),max_length=100000,pad_to=row['required_tokens']+4,
                             eos_token_id=151645,pad_token_id=151643)
        self.assertTrue(audit_encoding(padded)['eos_supervised'])
        rejected=encode_sample(copy,FakeTokenizer(),max_length=row['required_tokens']-1,
                               eos_token_id=151645,pad_token_id=151643)
        self.assertEqual(rejected['status'],'rejected_length');self.assertNotIn('input_ids',rejected)
        padded['labels'][0]=10
        with self.assertRaises(ContractError):audit_encoding(padded)

    def test_existing_connected_groups_can_be_historical_partitions(self):
        result=validate_partitions(existing_samples(),existing_partitions(),frozen_at='2026-11-05T02:00:00+00:00')
        self.assertFalse(result['independent_future_evaluation'])
        self.assertEqual(result['evaluation_scope'],'historical_development_only')

    def test_source_connected_overlap_and_future_label_are_rejected(self):
        samples=existing_samples();parts=existing_partitions()
        moved=parts['train'][0];parts['train']=parts['train'][1:];parts['development'].append(moved)
        with self.assertRaisesRegex(ContractError,'component crosses partitions'):
            validate_partitions(samples,parts,frozen_at='2026-11-05T02:00:00+00:00')
        with self.assertRaisesRegex(ContractError,'not yet available'):
            validate_partitions(samples,existing_partitions(),frozen_at='2026-10-21T00:00:00+00:00')

    def test_protocol_is_fixed_schema_revision_and_one_bounded_candidate(self):
        protocol=json.loads((ROOT/'protocol-candidate.json').read_text(encoding='utf-8'))
        self.assertEqual(validate_protocol(protocol)['comparison']['max_new_tokens'],512)
        expanded=deepcopy(protocol);expanded['max_length']=5120;expanded['comparison']['max_input_tokens']=4608
        self.assertEqual(validate_protocol(expanded)['max_length'],5120)
        for key,value in [('revision','wrong'),('max_optimizer_steps',65),('epochs',2),('training_prompt_version','old')]:
            bad=deepcopy(protocol);bad[key]=value
            with self.assertRaises(ContractError):validate_protocol(bad)

    def test_no_complete_development_input_stops_before_training(self):
        samples=existing_samples()[:1]
        with self.assertRaisesRegex(ContractError,'BEFORE_TRAINING'):
            require_development_prompts(samples,FakeTokenizer(),{'comparison':{'max_input_tokens':1}})
        result=require_development_prompts(samples,FakeTokenizer(),{'comparison':{'max_input_tokens':100000}})
        self.assertTrue(result[0]['eligible'])

    def test_all_42_train_and_14_development_required_without_partial_or_step_cap_drop(self):
        protocol=json.loads((ROOT/'protocol-candidate.json').read_text(encoding='utf-8'))
        parts={'train':['train:'+str(i) for i in range(42)],'development':['dev:'+str(i) for i in range(14)]}
        rows=[{'id':i,'status':'encoded','prompt_tokens':1000,'required_tokens':1100} for ids in parts.values() for i in ids]
        self.assertEqual(require_full_coverage(rows,parts,protocol)['required_optimizer_steps'],11)
        bad=deepcopy(rows);bad[0].update(status='rejected_length',required_tokens=5000)
        with self.assertRaisesRegex(ContractError,'PARTIAL_B23_BATCH_FORBIDDEN'):require_full_coverage(bad,parts,protocol)
        bad=deepcopy(rows);bad[-1]['prompt_tokens']=3585
        with self.assertRaisesRegex(ContractError,'PARTIAL_B23_BATCH_FORBIDDEN'):require_full_coverage(bad,parts,protocol)
        bad_protocol=deepcopy(protocol);bad_protocol['max_optimizer_steps']=10
        with self.assertRaisesRegex(ContractError,'omit frozen training'):require_full_coverage(rows,parts,bad_protocol)

    def test_root_span_strict_exact_is_separate_from_wide_containment(self):
        body='若上破就买，已经买甲。'
        target={'author_id':'author:fixture','quoted_source_id':None,'quoted_author_id':None,
                'reference_status':'not_confirmed','claim_type':'condition','conditions':['若上破就买'],
                'reported_action':'已经买甲','execution_verified':None,'unknowns':[]}
        sample={'target':target,'input':{'focus_source_id':'qq:g:fixture','sources':[{'id':'qq:g:fixture','text':body}]}}
        review={'accepted_target':target,'spans':{f:[{'text':v,'start':body.index(v),'end':body.index(v)+len(v)}]
                 for f,v in [('conditions','若上破就买'),('reported_action','已经买甲')]}}
        validation={'valid_json':True,'required_fields_and_types':True,'valid_source_association':True,
                    'accepted_output':True,'parsed':deepcopy(target)}
        self.assertTrue(score_strict_output(validation,sample,review)['eight_fields_and_structure'])
        validation['parsed']['conditions']=[body]
        self.assertTrue(score_response(validation,target)['all_critical_correct'])
        strict=score_strict_output(validation,sample,review)
        self.assertFalse(strict['eight_fields_and_structure'])
        self.assertAlmostEqual(strict['spans']['conditions']['character_f1'],2*5/(len(body)+5))
        validation['required_fields_and_types']=False
        invalid=score_strict_output(validation,sample,review)
        self.assertFalse(any(invalid['field_exact'].values()));self.assertEqual(invalid['spans']['reported_action']['character_f1'],0)

    def test_adapter_identity_rejects_wrong_base_or_prompt_before_load(self):
        base={'repository':REPOSITORY,'revision':REVISION,'tokenizer':TOKENIZER_SHA256}
        record={'base_identity':base,'protocol_sha256':'a'*64,'training_prompt_version':TRAINING_PROMPT_VERSION}
        validate_adapter_identity(record,base,'a'*64)
        with self.assertRaises(ContractError):validate_adapter_identity(record,{**base,'revision':'wrong'},'a'*64)
        with self.assertRaises(ContractError):validate_adapter_identity(record,base,'b'*64)

    def test_frozen_file_hash_is_not_a_boolean_approval_flag(self):
        with tempfile.TemporaryDirectory(prefix='B23-test-',dir=ROOT) as folder:
            if not Path(folder).resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('bad test path')
            path=Path(folder)/'input.json';raw=b'{"approved":true}';path.write_bytes(raw)
            self.assertEqual(checked_json(path,digest(raw)),{'approved':True})
            with self.assertRaises(ContractError):checked_json(path,'a'*64)
            with self.assertRaises(ContractError):checked_json(path,None)

    def test_frozen_reader_accepts_actual_holdout_name_and_enforces_group_manifest(self):
        with tempfile.TemporaryDirectory(prefix='B23-test-',dir=ROOT) as folder:
            if not Path(folder).resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('bad test path')
            parts=existing_partitions();source=P/'text-tasks/encoding_run/samples.jsonl'
            group=Path(folder)/'groups.json';manifest=Path(folder)/'manifest.json'
            group.write_text(json.dumps({'components':[{'sample_ids':ids} for ids in parts.values()]}),encoding='utf-8')
            value={'frozen_at':'2026-11-05T02:00:00+00:00',
                   'sample_files':[{'path':str(source),'sha256':digest(source.read_bytes())}],
                   'partitions':{'train':parts['train'],'historical_development_holdout':parts['development'],
                                 'future_evaluation':[]},
                   'group_manifest':{'path':str(group),'sha256':digest(group.read_bytes())}}
            manifest.write_text(json.dumps(value),encoding='utf-8')
            samples,loaded,audit=load_corpus(manifest,digest(manifest.read_bytes()))
            self.assertEqual(loaded['partitions'],parts);self.assertEqual(len(samples),8)
            group.write_text(json.dumps({'components':[{'sample_ids':[parts['train'][0],parts['development'][0]]}]}),encoding='utf-8')
            value['group_manifest']['sha256']=digest(group.read_bytes())
            manifest.write_text(json.dumps(value),encoding='utf-8')
            with self.assertRaisesRegex(ContractError,'Frozen B22'):
                load_corpus(manifest,digest(manifest.read_bytes()))

    def test_existing_run_writer_lock_cannot_be_reacquired(self):
        with tempfile.TemporaryDirectory(prefix='B23-test-',dir=ROOT) as folder:
            if not Path(folder).resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('bad test path')
            with run_lock(folder),self.assertRaisesRegex(FileExistsError,'ORIGINAL_TRAINING_RUN'):
                with run_lock(folder):self.fail('duplicate lock')

    @unittest.skipUnless(HAS_TORCH,'requires B23 isolated torch runtime')
    def test_actual_causal_ce_ignores_prompt_padding_and_supervises_target_eos(self):
        import torch
        torch.manual_seed(20261105)
        # Tiny logits are a loss-function fixture, not model/corpus training.
        logits=torch.randn(1,7,16,requires_grad=True)
        labels=torch.tensor([[-100,-100,-100,5,6,2,-100]])
        loss=causal_masked_loss(logits,labels)
        changed=logits.detach().clone();ignored=labels[:,1:]==-100
        changed[:,:-1,:][ignored]=torch.randn_like(changed[:,:-1,:][ignored])*1000
        self.assertTrue(torch.allclose(loss.detach(),causal_masked_loss(changed,labels)))
        loss.backward()
        self.assertTrue(torch.equal(logits.grad[:,:-1,:][ignored],torch.zeros_like(logits.grad[:,:-1,:][ignored])))
        self.assertGreater(logits.grad[0,4,:].abs().sum().item(),0)  # predicts supervised EOS at labels[5]


if __name__=='__main__':unittest.main()
