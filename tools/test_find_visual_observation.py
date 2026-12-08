"""Synthetic observation records; no images, network or live services."""
from pathlib import Path
import importlib.util
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC=importlib.util.spec_from_file_location('_visual_lookup_test',Path(__file__).with_name('find_visual_observation.py'))
M=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(M)


class ObservationLookupTests(unittest.TestCase):
    def setUp(self):
        base=M.WORKSPACE/'private/tmp';base.mkdir(parents=True,exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix='visual-lookup-fixture-',dir=base)
        self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name).resolve()
        self.records=self.root/'supervision';self.records.mkdir();self.sha='a'*64

    def write(self,name,value):
        path=self.records/name;path.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8');return path

    def test_nested_hashes_find_parent_observation_once_and_keep_text_masked(self):
        fake='sk-'+'fixture_only_'+'0'*16
        p=self.write('coverage.json',{'images':[{'file':{'sha256':self.sha,'path':'absent.jpg'},
            'asset':{'sha256':self.sha},'actually_opened':True,'note':'中文'+fake+' 观察'}]})
        result=M.find_receipt_matches(p,self.sha)
        self.assertEqual(len(result),1)
        item=result[0];self.assertEqual(item['observationPointer'],'/images/0')
        self.assertEqual(set(item['matchingFields']),{'/images/0/file/sha256','/images/0/asset/sha256'})
        parent=next(c['fields'] for c in item['contexts'] if c['pointer']=='/images/0')
        self.assertTrue(parent['actually_opened']);self.assertEqual(parent['note'],'中文[认证串已隐藏] 观察')
        self.assertFalse(item['pixelsReadThisRun']);self.assertFalse(item['isReuseCertificate'])

    def test_reference_with_false_or_string_flags_is_not_promoted(self):
        p=self.write('candidate.json',{'images':[{'sha256':self.sha,'pixelsRead':False,'viewed':'true'}]})
        result=M.find_receipt_matches(p,self.sha)
        fields=result[0]['contexts'][0]['fields']
        self.assertIs(fields['pixelsRead'],False);self.assertEqual(fields['viewed'],'true')
        self.assertFalse(result[0]['isReuseCertificate'])

    def test_historical_actual_view_flag_survives_unread_asset_metadata(self):
        # Historical human observations kept this flag on the image entry,
        # while the unchanged exported asset still said target_visual_read=false.
        for recorded in (True, False, 'true'):
            with self.subTest(recorded=recorded):
                p=self.write('historical.json',{'images':[{
                    'asset':{'sha256':self.sha,'target_visual_read':False},
                    'actual_view_in_this_turn':recorded,
                    'scope':'截图局部；没有打开原链接'}]})
                result=M.find_receipt_matches(p,self.sha)
                self.assertEqual(len(result),1)
                parent=next(c['fields'] for c in result[0]['contexts'] if c['pointer']=='/images/0')
                self.assertEqual(parent['actual_view_in_this_turn'],recorded)
                self.assertIs(type(parent['actual_view_in_this_turn']),type(recorded))
                asset=next(c['fields'] for c in result[0]['contexts'] if c['pointer']=='/images/0/asset')
                self.assertIs(asset['target_visual_read'],False)
                self.assertFalse(result[0]['pixelsReadThisRun'])
                self.assertFalse(result[0]['isReuseCertificate'])

    def test_own_lookup_output_is_not_recycled_as_an_observation(self):
        p=self.write('lookup.json',{'schema':M.SCHEMA,'candidates':[{'sha256':self.sha,'actually_opened':True}]})
        self.assertEqual(M.find_receipt_matches(p,self.sha),[])
        with self.assertRaisesRegex(ValueError,'ONE_SHA256'):M.find_receipt_matches(p,'not a hash')

    def test_changed_receipt_is_rejected_before_its_fields_are_used(self):
        p=self.write('changed.json',{'sha256':self.sha,'actually_opened':True})
        with patch.object(M,'signature',side_effect=[(40,1,1),(40,2,1)]):
            with self.assertRaisesRegex(ValueError,'CHANGED'):M.find_receipt_matches(p,self.sha)

    def test_actual_rg_cli_publishes_only_new_output_and_keeps_candidates_bounded(self):
        a=self.write('a.json',{'sha256':self.sha,'actually_opened':True})
        self.write('b.json',{'sha256':self.sha,'pixelsRead':False})
        self.write('c.json',{'sha256':'b'*64,'actually_opened':True})
        before=a.read_bytes();out=self.root/'lookup.json'
        args=['--root',str(self.records),'--sha256',self.sha,'--limit','1','--max-files','1','--out',str(out)]
        with patch.object(M,'LOOKUP_HOME',self.records):
            self.assertEqual(M.main(args),0)
            result=json.loads(out.read_text(encoding='utf-8'))
            self.assertEqual(result['candidateCount'],1)
            self.assertEqual(result['discovery']['omittedFiles'],1)
            self.assertFalse(result['noMatchProvesNeverViewed'])
            with self.assertRaises(FileExistsError):M.main(args)
        self.assertEqual(a.read_bytes(),before)

    def test_discovery_failure_does_not_return_an_empty_history(self):
        with patch.object(M,'LOOKUP_HOME',self.records),patch.object(M.subprocess,'run',return_value=subprocess.CompletedProcess([],2,'','failure')):
            with self.assertRaisesRegex(ValueError,'DISCOVERY_FAILED'):M.lookup(self.records,self.sha)


if __name__=='__main__':unittest.main(verbosity=2)
