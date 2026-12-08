"""Focused checks for published snapshots and bounded cache maintenance."""
import hashlib
import base64
import json
from pathlib import Path
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(ROOT/'deployment'))
import snapshot_storage as storage
from run_native_cycle import publication_outcome, record_publication
import run_native_cycle as cycle_runner
from export_clean_feed import native_reference


class MaintenanceLifecycle(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=ROOT/'deployment')
        self.feed=Path(self.temp.name)
        self.store=self.feed/'.snapshot-block-store'
        self.roots=[]
        for i in range(5):
            root=self.feed/('wechat-%04d'%i);root.mkdir();self.roots.append(root)
            entries=[]
            for name,content in [('messages.sqlite',b'message '+bytes([i])),('media/image.bin',b'asset '+bytes([i]))]:
                path=root/name;path.parent.mkdir(exist_ok=True);path.write_bytes(content)
                entries.append({'path':name,'bytes':len(content),'sha256':hashlib.sha256(content).hexdigest()})
            (root/'manifest.json').write_text(json.dumps({'snapshot':root.name,'files':entries}),encoding='utf-8')
            storage.seal_snapshot(root,self.store)
        (self.feed/'current.json').write_text(json.dumps({'snapshot':self.roots[-1].name}),encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def test_no_cache_skips_expensive_reconstruction(self):
        root=self.roots[0];(root/'messages.sqlite').unlink()
        with patch.object(storage,'verify_recipe',side_effect=AssertionError('unexpected reconstruction')), \
             patch.object(storage,'load_recipe',side_effect=AssertionError('unexpected recipe parse')):
            result=storage.evict_snapshot(root,self.store)
        self.assertEqual(result['reason'],'NO_EVICTABLE_CACHE')
        self.assertTrue((root/'media/image.bin').exists())

    def test_native_quote_identity_and_missing_data(self):
        import zstandard
        xml=('sender:\n<msg><appmsg><title>question</title><refermsg><svrid>1234567890123456789</svrid>'
             '<fromusr>group@chatroom</fromusr><chatusr>person</chatusr><displayname>name</displayname>'
             '<content>quoted words</content><createtime>12345</createtime></refermsg></appmsg></msg>')
        raw=json.dumps({'message_content':{'base64':base64.b64encode(zstandard.ZstdCompressor().compress(xml.encode())).decode()}})
        ref=native_reference(raw)
        self.assertEqual(ref['status'],'EXTRACTED')
        self.assertEqual((ref['server_id'],ref['group_id'],ref['sender_username'],ref['source_ts']),
                         ('1234567890123456789','group@chatroom','person',12345))
        self.assertEqual(native_reference(json.dumps({'message_content':'plain text'}))['status'],'UNAVAILABLE')

    def test_verified_eviction_and_restoration(self):
        root=self.roots[0];original=(root/'messages.sqlite').read_bytes()
        result=storage.evict_snapshot(root,self.store)
        self.assertEqual(result['evicted_files'],1)
        self.assertTrue((root/'media/image.bin').exists())
        storage.ensure_materialized(root,self.store,lease=False)
        self.assertEqual((root/'messages.sqlite').read_bytes(),original)

    def test_corrupt_blocks_never_evict_cache(self):
        root=self.roots[0];recipe=storage.load_recipe(root)
        key=next(row['chunks'][0] for row in recipe['files'] if row['path']=='messages.sqlite')
        storage.BlockStore(self.store).path(key).write_bytes(b'corrupt')
        with self.assertRaises((storage.StorageError,ValueError)):
            storage.evict_snapshot(root,self.store)
        self.assertTrue((root/'messages.sqlite').exists())

    def test_budget_and_batch_are_reported_incomplete(self):
        root=self.roots[0]
        timed=storage.evict_snapshot(root,self.store,deadline=time.monotonic()-1)
        self.assertEqual(timed['reason'],'MAINTENANCE_BUDGET_EXCEEDED')
        self.assertTrue((root/'messages.sqlite').exists())
        result=storage.maintain_snapshots(self.feed,{'enabled':True,'legacy_full_snapshots':[]},self.store,max_snapshots=1)
        self.assertEqual(result['status'],'INCOMPLETE_BOUNDED')
        self.assertGreater(result['snapshots_not_examined'],0)
        self.assertFalse((root/'messages.sqlite').exists())
        self.assertTrue((self.roots[1]/'messages.sqlite').exists())

    def test_maintenance_skips_already_evicted_snapshots(self):
        (self.roots[0]/'messages.sqlite').unlink()
        with patch.object(storage,'evict_snapshot',wraps=storage.evict_snapshot) as evict:
            storage.maintain_snapshots(self.feed,{'enabled':True,'legacy_full_snapshots':[]},
                                       self.store,max_snapshots=1)
        self.assertEqual([call.args[0] for call in evict.call_args_list],[self.roots[1]])

    def test_recent_witnesses_do_not_unprotect_latest_snapshots(self):
        witnesses=self.roots[-2:]
        for root in witnesses:
            result=storage.evict_snapshot(root,self.store,recent_witnesses=witnesses)
            self.assertEqual(result['reason'],'CURRENT_OR_RECENT_SNAPSHOT')
            self.assertTrue((root/'messages.sqlite').is_file())

    def test_cycle_classifies_completion_pending_and_failure(self):
        pairs=[('NATIVE_COLLECTION_CLEAN_PUBLISHED','COMPLETED',0,'NATIVE_CYCLE_COLLECTED_VERIFIED_PUBLISHED',0),
               ('SNAPSHOT_PUBLISHED_MAINTENANCE_INCOMPLETE','INCOMPLETE_BOUNDED',1,'NATIVE_CYCLE_PUBLISHED_MAINTENANCE_INCOMPLETE',1),
               ('SNAPSHOT_PUBLISHED_MAINTENANCE_FAILED','FAILED',1,'NATIVE_CYCLE_PUBLISHED_MAINTENANCE_FAILED',1)]
        for status,maintenance,exit_code,expected,rc in pairs:
            publication={'status':status,'storage_maintenance':{'status':maintenance}}
            self.assertEqual(publication_outcome(publication,exit_code),(expected,rc))
        with self.assertRaises(ValueError):
            publication_outcome({'status':'NATIVE_COLLECTION_CLEAN_PUBLISHED','storage_maintenance':{'status':'FAILED'}},0)

    def test_checkpoint_records_publication_without_claiming_completion(self):
        collection=self.feed/'collection.json'
        publication={'pointer_published':True,'duplicate_logical_server_ids':0,'collection_receipt':str(collection),
                     'snapshot':'wechat-0004','snapshot_root':str(self.roots[4]),'counts':{},'actual_queries':[],
                     'storage_maintenance':{'status':'PENDING'},'status':'SNAPSHOT_PUBLISHED_MAINTENANCE_PENDING'}
        result={};record_publication(result,publication,collection)
        self.assertEqual(result['publication_status'],'SNAPSHOT_PUBLISHED_MAINTENANCE_PENDING')
        self.assertEqual(result['snapshot'],'wechat-0004')

    def test_cycle_timeout_after_checkpoint_retains_published_fact(self):
        root=self.feed/'runtime';(root/'deployment/cycles').mkdir(parents=True);(root/'runs').mkdir()
        collection=root/'runs/collection.json';collection.write_text('{}',encoding='utf-8')
        groups=[{'key':str(i),'new_versions':0,'identity_counts':{'new_logical_messages':0},
                 'source_rows_rechecked':0} for i in range(5)]
        (root/'latest.json').write_text(json.dumps({'started_at':'2099-01-01T00:00:00+00:00',
             'finished_at':'2099-01-01T00:00:01+00:00','groups':groups,'receipt_path':str(collection)}),encoding='utf-8')
        (root/'groups.json').write_text('{"groups":[]}',encoding='utf-8')
        state={'versions':0,'logical_current':0,'watermarks':{}}
        def run(command,**kwargs):
            if str(command[2]).endswith('run_native_once.py'):
                return types.SimpleNamespace(returncode=0)
            checkpoint=Path(command[command.index('--checkpoint')+1])
            checkpoint.write_text(json.dumps({'pointer_published':True,'duplicate_logical_server_ids':0,
                'collection_receipt':str(collection),'snapshot':'wechat-0004','snapshot_root':str(self.roots[4]),
                'counts':{},'actual_queries':[],'storage_maintenance':{'status':'PENDING'},
                'status':'SNAPSHOT_PUBLISHED_MAINTENANCE_PENDING'}),encoding='utf-8')
            raise cycle_runner.subprocess.TimeoutExpired(command,300)
        media=types.SimpleNamespace(saved_reader=lambda:None,capture=lambda *args:[])
        with patch.object(cycle_runner,'ROOT',root),patch.object(cycle_runner,'state',return_value=state), \
             patch.object(cycle_runner.subprocess,'run',side_effect=run),patch.dict(sys.modules,{'media_capture':media}), \
             patch.object(sys,'argv',['run_native_cycle.py']):
            self.assertEqual(cycle_runner.main(),1)
        result=json.loads(next((root/'deployment/cycles').glob('*/receipt.json')).read_text(encoding='utf-8'))
        self.assertEqual(result['status'],'NATIVE_CYCLE_PUBLISHED_FOLLOWUP_FAILED')
        self.assertEqual(result['snapshot'],'wechat-0004')
        self.assertEqual(result['storage_maintenance']['status'],'PENDING')
        self.assertEqual(result['error_type'],'TimeoutExpired')


if __name__=='__main__':
    unittest.main()
