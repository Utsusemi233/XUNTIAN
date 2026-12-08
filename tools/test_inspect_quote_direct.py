"""Direct Jin10 receipt clocks use original offsets; never supply trade inputs."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

import inspect_quote_receipt as q


class DirectQuoteReceiptTests(unittest.TestCase):
    def entry(self):
        return dict(provider='jin10',tool='get_quote',arguments=dict(code='XAUUSD'),
            completedAt='2026-10-24T11:05:02.271Z',assessment=dict(business='SUCCESS'),
            result=dict(structuredContent=dict(status=200,data=dict(
                code='XAUUSD',close='3997.82',time='2026-10-24T04:54:59+08:00'))))

    def inspect(self,entry):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'receipt.json'
            raw=json.dumps(entry,ensure_ascii=False).encode('utf-8');path.write_bytes(raw)
            result=q.inspect_quote_receipt(path)
            self.assertEqual(path.read_bytes(),raw)
            return result

    def test_direct_offsets_and_milliseconds_preserved_without_inventing_session(self):
        result=self.inspect(self.entry());row=result['quotes'][0]
        self.assertEqual(result['receiptKind'],'DIRECT_CALL')
        self.assertFalse(result['sessionAgeApplicable'])
        self.assertEqual(result['inputResultEntries'],1)
        self.assertEqual(row['sourceTimeISO'],'2026-10-24T04:54:59+08:00')
        self.assertEqual(row['requestCompletedAtISO'],'2026-10-24T11:05:02.271000+00:00')
        self.assertAlmostEqual(row['ageAtRequestCompletionSeconds'],51003.271)
        self.assertIsNone(result['sessionCompletedAtISO'])
        self.assertIsNone(row['ageAtSessionCompletionSeconds'])
        self.assertNotIn('SESSION_COMPLETION_TIME_UNAVAILABLE',row['diagnostics'])
        self.assertFalse(result['scoringOrExecutionEligibilityDetermined'])

    def test_direct_future_source_clock_remains_negative_and_diagnosed(self):
        value=self.entry();value['result']['structuredContent']['data']['time']='2026-10-24T11:05:03Z'
        row=self.inspect(value)['quotes'][0]
        self.assertAlmostEqual(row['ageAtRequestCompletionSeconds'],-0.729)
        self.assertIn('SOURCE_CLOCK_AFTER_RECORDED_COMPLETION',row['diagnostics'])

    def test_direct_missing_request_completion_is_not_replaced_by_source_or_wall_clock(self):
        value=self.entry();del value['completedAt']
        row=self.inspect(value)['quotes'][0]
        self.assertIsNone(row['ageAtRequestCompletionSeconds'])
        self.assertIn('REQUEST_COMPLETION_TIME_UNAVAILABLE',row['diagnostics'])
        self.assertNotIn('SESSION_COMPLETION_TIME_UNAVAILABLE',row['diagnostics'])

    def test_direct_recorded_error_never_exposes_payload_or_error_text(self):
        value=self.entry();marker='DO_NOT_COPY_PRIVATE_VALUE'
        value.update(error=marker,catalog=dict(secret=marker))
        value['arguments']['credential']=marker
        result=self.inspect(value)
        self.assertIn('RECORDED_CALL_ERROR',result['quotes'][0]['diagnostics'])
        self.assertNotIn(marker,json.dumps(result))

    def test_direct_layout_requires_supported_provider_and_quote_tool(self):
        for field,wrong in (('provider','fuyao-a-share'),('tool','get_kline')):
            with self.subTest(field=field):
                value=self.entry();value[field]=wrong
                with self.assertRaises(ValueError):self.inspect(value)

    def test_malformed_session_results_do_not_fall_back_to_direct_layout(self):
        for wrong in (None,{},'malformed'):
            with self.subTest(results=wrong):
                value=self.entry();value['results']=wrong
                with self.assertRaises(ValueError):self.inspect(value)
        value=self.entry();value['results']=[]
        result=self.inspect(value)
        self.assertEqual(result['receiptKind'],'SHARED_SESSION')
        self.assertEqual(result['quoteOrMalformedRows'],0)

    def test_direct_uses_same_representation_priority_for_structured_text_and_http(self):
        for kind in ('structured','text','http'):
            with self.subTest(kind=kind):
                value=self.entry();body=copy.deepcopy(value['result']['structuredContent'])
                expected='structuredContent'
                if kind=='text':
                    value['result']=dict(content=[dict(type='text',text=json.dumps(body))]);expected='joinedTextJSON'
                elif kind=='http':value['result']=dict(http=200,payload=body);expected='http.payload'
                else:
                    other=copy.deepcopy(body);other['data']['close']='999'
                    value['result']['content']=[dict(type='text',text=json.dumps(other))]
                row=self.inspect(value)['quotes'][0]
                self.assertEqual(row['representation'],expected)
                self.assertEqual(row['displayedValue'],'3997.82')

    def test_direct_attempt_mirrors_are_not_additional_quote_calls(self):
        value=self.entry();value['attempts']=[dict(results=[self.entry(),self.entry()])]
        result=self.inspect(value)
        self.assertEqual(result['inputResultEntries'],1)
        self.assertEqual(result['quoteOrMalformedRows'],1)
        self.assertEqual(result['parsedSourceClocks'],1)
        self.assertIsNone(result['sourceTimeSpreadSeconds'])


if __name__=='__main__':unittest.main(verbosity=2)
