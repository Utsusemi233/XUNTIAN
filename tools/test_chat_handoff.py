"""Cross-export handoff on isolated synthetic records; no live services."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import prepare_chat_read as tool


class ChatHandoffTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='chat-handoff-');self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.old=self.root/'old.json';self.new=self.root/'new.json'
        self.coverage=self.root/'coverage.json';self.output=self.root/'handoff.json'
        self.a=[self.message(i) for i in range(10,13)]
        self.z=[copy.deepcopy(self.a[-1]),self.message(13),self.message(14)]
        self.old_export=dict(chatInfo=dict(type='group',peerUid='fixture-peer',name='old name'),messages=self.a)
        self.new_export=dict(chatInfo=dict(type='group',peerUid='fixture-peer',name='new name'),messages=self.z)
        self.write(self.old,self.old_export);self.write(self.new,self.new_export)
        raw=self.old.read_bytes()
        self.value=dict(source=dict(path=str(self.old),sha256=tool.fingerprint(raw),bytes=len(raw),parents=3),
            actualParentContexts=[dict(ordinal=i,id=m['id'],seq=m['seq'],
                fullOriginalMessageSHA256=tool.fingerprint(m)) for i,m in enumerate(self.a)],
            nextUnread=dict(ordinal=3,id=None),sourceEOF=True,priorCoverage=None,media=[])
        self.write(self.coverage,self.value)

    def message(self,i):
        return dict(id=str(i),seq=str(i),time=f'2026-09-17T00:00:{i:02d}Z',
            sender=dict(name='fixture'),system=False,content=dict(text=f'message {i}',resources=[],elements=[]))

    def write(self,p,v):p.write_text(json.dumps(v),encoding='utf-8')
    def refresh(self):self.write(self.new,self.new_export);self.write(self.coverage,self.value)
    def handoff(self,allow_gap=False):
        self.refresh();return tool.handoff_source(self.new,self.coverage,self.output,allow_gap)

    def test_exact_suffix_prefix_inherits_without_new_learning(self):
        original=[p.read_bytes() for p in (self.old,self.new,self.coverage)]
        r=self.handoff();v=json.loads(self.output.read_bytes())
        self.assertEqual(r['inheritedParents'],1);self.assertEqual(r['newSemanticParentsRead'],0)
        self.assertEqual(v['nextUnread']['ordinal'],1);self.assertEqual(v['nextUnread']['id'],'13')
        self.assertEqual(v['crossSourceInheritance']['boundary']['status'],'EXACT_SUFFIX_PREFIX')
        self.assertEqual([p.read_bytes() for p in (self.old,self.new,self.coverage)],original)
        start,chain,_=tool.verified_prefix(self.z,v['source'],self.output,{})
        self.assertEqual(start,1);self.assertEqual(len(chain),1)

    def test_disjoint_export_requires_explicit_gap_and_never_inherits_text(self):
        self.new_export['messages']=self.z[1:]
        with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_GAP_ACK_REQUIRED'):self.handoff()
        self.assertFalse(self.output.exists())
        r=self.handoff(True);v=json.loads(self.output.read_bytes())
        self.assertEqual(r['inheritedParents'],0);self.assertEqual(v['actualParentContexts'],[])
        self.assertEqual(v['nextUnread']['ordinal'],0)
        self.assertEqual(v['crossSourceInheritance']['boundary']['status'],'DISJOINT_FORWARD_EXPORT_GAP_UNKNOWN')
        self.assertFalse(v['globalProjectUniqueClaimed'])

    def test_disjoint_sequence_slots_are_not_missing_message_count(self):
        self.new_export['messages']=[self.message(18)]
        self.handoff(True);b=json.loads(self.output.read_bytes())['crossSourceInheritance']['boundary']
        self.assertEqual(b['sequenceSlotsBetween'],5);self.assertEqual(b['elapsedSeconds'],6)
        self.assertIsNone(b['missingMessageCount'])

    def test_old_source_change_refuses_before_publication(self):
        self.old.write_bytes(self.old.read_bytes()+b' ')
        with self.assertRaisesRegex(ValueError,'OLD_SOURCE_CHANGED'):self.handoff()
        self.assertFalse(self.output.exists())

    def test_incomplete_or_non_eof_previous_is_rejected(self):
        self.value.update(actualParentContexts=self.value['actualParentContexts'][:2],nextUnread=dict(ordinal=2,id='12'))
        with self.assertRaisesRegex(ValueError,'OLD_SOURCE_NOT_FULLY_READ'):self.handoff()
        self.value['sourceEOF']=False
        with self.assertRaisesRegex(ValueError,'OLD_SOURCE_NOT_FULLY_READ'):self.handoff()

    def test_existing_coverage_hash_validation_remains_required(self):
        self.value['actualParentContexts'][0]['fullOriginalMessageSHA256']='bad'
        with self.assertRaisesRegex(ValueError,'COVERAGE_MESSAGE_HASH_MISMATCH'):self.handoff()

    def test_cross_chat_and_missing_identity_are_rejected(self):
        for info in [dict(type='group',peerUid='other'),dict(type='private',peerUid='fixture-peer'),dict(type='group')]:
            with self.subTest(info=info):
                self.new_export['chatInfo']=info
                with self.assertRaisesRegex(ValueError,'CHAT_IDENTITY'):self.handoff(True)
        self.assertFalse(self.output.exists())

    def test_same_id_with_different_raw_message_is_not_inherited(self):
        self.z[0]['content']['text']='changed'
        with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_MESSAGE_CHANGED'):self.handoff(True)

    def test_non_suffix_overlap_is_rejected(self):
        self.new_export['messages']=[copy.deepcopy(self.a[0]),self.message(13)]
        with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_OVERLAP_NOT_SUFFIX'):self.handoff(True)

    def test_old_id_after_new_messages_is_rejected(self):
        self.new_export['messages']=[self.message(13),copy.deepcopy(self.a[-1])]
        with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_NON_PREFIX_OVERLAP'):self.handoff(True)

    def test_duplicate_source_ids_are_rejected(self):
        self.z.append(copy.deepcopy(self.z[-1]))
        with self.assertRaisesRegex(ValueError,'SOURCE_MESSAGE_IDS_NOT_UNIQUE'):self.handoff(True)

    def test_backwards_time_or_sequence_rejected_even_with_gap_ack(self):
        for m in [self.message(9),dict(self.message(13),time='2026-09-16T00:00:13Z'),
                  dict(self.message(13),seq='12')]:
            with self.subTest(message=m):
                self.new_export['messages']=[m]
                with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_NOT_FORWARD'):self.handoff(True)

    def test_exact_overlap_allows_distinct_unread_id_with_same_sequence(self):
        self.z[1].update(seq=self.a[-1]['seq'],system=True)
        self.refresh();original=[p.read_bytes() for p in (self.old,self.new,self.coverage)]
        result=self.handoff();value=json.loads(self.output.read_bytes())
        boundary=value['crossSourceInheritance']['boundary']
        self.assertEqual(result['inheritedParents'],1)
        self.assertEqual(result['newSemanticParentsRead'],0)
        self.assertEqual(value['nextUnread']['id'],'13')
        self.assertEqual(value['nextUnread']['ordinal'],1)
        self.assertEqual(boundary['sequenceSlotsBetween'],0)
        self.assertEqual(boundary['sequenceRelation'],'EQUAL_WITH_EXACT_OVERLAP')
        self.assertEqual([p.read_bytes() for p in (self.old,self.new,self.coverage)],original)

    def test_exact_overlap_allows_same_sequence_and_timestamp(self):
        self.z[1].update(seq=self.a[-1]['seq'],time=self.a[-1]['time'],system=True)
        self.handoff();value=json.loads(self.output.read_bytes())
        boundary=value['crossSourceInheritance']['boundary']
        self.assertEqual(boundary['elapsedSeconds'],0)
        self.assertEqual(boundary['sequenceSlotsBetween'],0)
        self.assertEqual(value['nextUnread']['id'],'13')

    def test_exact_overlap_still_rejects_backwards_sequence_or_time(self):
        for message in [dict(self.message(13),seq='11'),
                        dict(self.message(13),seq='12',time=self.a[-2]['time'])]:
            with self.subTest(message=message):
                self.new_export['messages']=[copy.deepcopy(self.a[-1]),message]
                with self.assertRaisesRegex(ValueError,'CROSS_SOURCE_NOT_FORWARD'):self.handoff()
                self.assertFalse(self.output.exists())

    def test_same_sequence_handoff_then_prepare_keeps_every_unread_parent(self):
        self.new_export['messages']=[copy.deepcopy(self.a[-1]),
            dict(self.message(13),seq='12',system=True),
            dict(self.message(14),seq='12',system=True),self.message(15)]
        self.handoff();resources=self.root/'resources';resources.mkdir()
        batch=self.root/'batch.json'
        result=tool.prepare_read_batch(self.new,self.output,resources,batch,3)
        payload=tool.load_read_batch(batch)
        self.assertEqual(result['range'],[1,4])
        self.assertEqual([r['id'] for r in payload['rows']],['13','14','15'])
        self.assertEqual([r['seq'] for r in payload['rows']],['12','12','15'])
        self.assertTrue(payload['preparedNotActuallyReadYet'])
        self.assertFalse(payload['producerCursorTouched'])

    def test_naive_or_malformed_boundary_fields_are_rejected(self):
        for m in [dict(self.message(13),time='2026-09-17T00:00:13'),dict(self.message(13),seq='unknown')]:
            with self.subTest(message=m):
                self.new_export['messages']=[m]
                with self.assertRaisesRegex(ValueError,'BOUNDARY_FIELDS_UNSUPPORTED'):self.handoff(True)

    def test_empty_or_identical_source_is_rejected(self):
        self.new_export['messages']=[]
        with self.assertRaisesRegex(ValueError,'NONEMPTY_MESSAGES_ARRAY_REQUIRED'):self.handoff(True)
        self.new_export=copy.deepcopy(self.old_export)
        with self.assertRaisesRegex(ValueError,'DIFFERENT_SOURCE_REQUIRED'):self.handoff(True)

    def test_valid_media_reuse_is_hash_bound_without_claiming_new_view(self):
        leaf=self.root/'view.json';self.write(leaf,dict(media=[dict(sha256='a'*64,actuallyViewed=True,scope='FIRST_FRAME_ONLY')]))
        self.value['media']=[dict(sha256='a'*64,actuallyViewed=False,reuse=dict(coverage=str(leaf),coverageSHA256=tool.fingerprint(leaf.read_bytes())))]
        r=self.handoff();v=json.loads(self.output.read_bytes())
        self.assertEqual(r['inheritedMediaCatalogEntries'],1);self.assertFalse(v['media'][0]['actuallyViewed'])
        self.assertEqual(v['media'][0]['reuse']['scope'],'FIRST_FRAME_ONLY')
        self.assertEqual(v['media'][0]['reuse']['coverageSHA256'],tool.fingerprint(leaf.read_bytes()))

    def test_changed_media_coverage_is_not_skipped_by_handoff(self):
        leaf=self.root/'view.json';self.write(leaf,dict(media=[dict(sha256='a'*64,actuallyViewed=True)]))
        self.value['media']=[dict(sha256='a'*64,reuse=dict(coverage=str(leaf),coverageSHA256='b'*64))]
        with self.assertRaisesRegex(ValueError,'MEDIA_COVERAGE_LINK_HASH_MISMATCH'):self.handoff()
        self.assertFalse(self.output.exists())

    def test_referenced_view_does_not_import_unrelated_sibling_media(self):
        leaf=self.root/'view.json'
        self.write(leaf,dict(media=[dict(sha256='a'*64,actuallyViewed=True,scope='STATIC_ORIGINAL'),
            dict(sha256='c'*64,reuse=dict(coverage=str(self.root/'unrelated.json')))]))
        self.value['media']=[dict(sha256='a'*64,reuse=dict(coverage=str(leaf),coverageSHA256=tool.fingerprint(leaf.read_bytes())))]
        r=self.handoff();v=json.loads(self.output.read_bytes())
        self.assertEqual(r['inheritedMediaCatalogEntries'],1)
        self.assertEqual([m['sha256'] for m in v['media']],['a'*64])

    def test_handoff_then_prepare_starts_after_inherited_prefix(self):
        self.handoff();resources=self.root/'resources';resources.mkdir()
        batch=self.root/'batch.json'
        r=tool.prepare_read_batch(self.new,self.output,resources,batch,2)
        self.assertEqual(r['range'],[1,3]);self.assertEqual(r['parents'],2)
        self.assertTrue(tool.load_read_batch(batch)['preparedNotActuallyReadYet'])

    def test_existing_output_is_preserved(self):
        self.output.write_bytes(b'KEEP')
        with self.assertRaises(FileExistsError):self.handoff()
        self.assertEqual(self.output.read_bytes(),b'KEEP')

    def test_cli_requires_gap_flag_and_emits_receipt(self):
        self.new_export['messages']=self.z[1:];self.refresh()
        command=[sys.executable,'-I','-B','-X','utf8',str(Path(tool.__file__)),'handoff',
            '--source',str(self.new),'--previous',str(self.coverage),'--out',str(self.output)]
        no=subprocess.run(command,capture_output=True,encoding='utf-8',timeout=10)
        self.assertEqual(no.returncode,2);self.assertFalse(self.output.exists())
        yes=subprocess.run(command+['--allow-gap'],capture_output=True,encoding='utf-8',timeout=10)
        self.assertEqual(yes.returncode,0,yes.stderr+yes.stdout)
        self.assertEqual(json.loads(yes.stdout)['newSemanticParentsRead'],0)


if __name__=='__main__':unittest.main()
