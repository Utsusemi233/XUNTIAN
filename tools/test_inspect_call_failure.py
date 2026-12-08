"""Read saved failures without importing the provider client or disabling validation."""
import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

WORKSPACE=next(p for p in Path(__file__).resolve().parents if (p/'tools/inspect_quote_receipt.py').is_file())
TARGET=WORKSPACE/'tools/inspect_quote_receipt.py'
SPEC=importlib.util.spec_from_file_location('_failure_reader',TARGET)
M=importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(M)
PREFIX="McpError: MCP error -32602: Structured content does not match the tool's output schema: "


class SavedFailureTests(unittest.TestCase):
    def record(self):
        return dict(command='call',provider='fuyao-a-share-index',tool='get_a_share_index_prices_historical',
            accessPhase=dict(operation='callTool',state='ENTERED'),error=PREFIX+'data/data/adjust must be string',
            assessment=dict(transport='FAILED',protocol='NOT_APPLICABLE',business='NOT_EVALUATED'),
            completedAt='2026-10-25T01:28:00Z')

    def inspect(self,value):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'saved.json'; raw=json.dumps(value).encode(); path.write_bytes(raw)
            result=M.inspect_call_failure(path)
            self.assertEqual(path.read_bytes(),raw)
            return result

    def test_sdk_output_rejection_is_not_transport_or_empty_data_proof(self):
        result=self.inspect(self.record())
        self.assertEqual(result['diagnostic'],'SDK_OUTPUT_SCHEMA_REJECTION_RECORDED')
        self.assertEqual(result['recordedAssessment']['transport'],'FAILED')
        self.assertEqual(result['failedSchemaPath'],'data/data/adjust')
        self.assertEqual(result['expectedSchemaType'],'string')
        self.assertFalse(result['upstreamTransportDetermined']); self.assertFalse(result['upstreamBusinessDetermined'])
        self.assertFalse(result['automaticRetry']); self.assertFalse(result['scoringOrExecutionEligibilityDetermined'])

    def test_code_alone_or_network_error_does_not_locate_output_validation(self):
        for error in ('McpError: MCP error -32602: Invalid arguments', 'TypeError: fetch failed', 'ECONNRESET'):
            value=self.record(); value['error']=error
            with self.subTest(error=error):
                result=self.inspect(value)
                self.assertEqual(result['diagnostic'],'FAILED_CALL_LAYER_NOT_LOCALIZED')
                self.assertIsNone(result['failedSchemaPath'])

    def test_phase_and_absence_of_result_are_required(self):
        for change in ({'accessPhase':None},{'accessPhase':{'operation':'callTool','state':'RETURNED'}},
                       {'accessPhase':{'operation':'listTools','state':'ENTERED'}},{'result':None},{'result':{}}):
            value=self.record(); value.update(change)
            with self.subTest(change=change):
                self.assertEqual(self.inspect(value)['diagnostic'],'FAILED_CALL_LAYER_NOT_LOCALIZED')

    def test_error_and_private_context_are_not_copied(self):
        marker='PRIVATE_VALUE_NOT_FOR_OUTPUT'
        value=self.record(); value['error']=PREFIX+marker; value['arguments']={'credential':marker}
        value['catalog']={'private':marker}; value['endpoint']='https://example.invalid/'+marker
        result=self.inspect(value)
        self.assertEqual(result['diagnostic'],'SDK_OUTPUT_SCHEMA_REJECTION_RECORDED')
        self.assertNotIn(marker,json.dumps(result)); self.assertNotIn('https://',json.dumps(result))
        self.assertIsNone(result['failedSchemaPath']); self.assertFalse(result['rawErrorTextCopied'])

    def test_only_explicit_failed_calls_are_supported(self):
        for value in ({}, {'command':'call','result':{}}, dict(self.record(),command='catalog')):
            with self.subTest(value=value), self.assertRaises(ValueError): self.inspect(value)

    def test_cli_is_explicit_and_preserves_original_assessment(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'saved.json'; raw=json.dumps(self.record()).encode(); path.write_bytes(raw)
            cmd=[sys.executable,'-I','-B','-X','utf8',str(TARGET),str(path)]
            result=subprocess.run(cmd+['--call-failure'],capture_output=True,text=True,encoding='utf-8')
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertEqual(json.loads(result.stdout)['diagnostic'],'SDK_OUTPUT_SCHEMA_REJECTION_RECORDED')
            self.assertEqual(path.read_bytes(),raw)
            self.assertEqual(json.loads(raw)['assessment']['transport'],'FAILED')


if __name__=='__main__': unittest.main(verbosity=2)
