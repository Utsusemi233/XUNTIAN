"""Local-only checks for recovery from QCE's observed expired-token failure."""
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from urllib.error import HTTPError

import capture


def denied(code='TOKEN_EXPIRED'):
    return HTTPError('http://127.0.0.1:40653/api/messages/export',403,'Forbidden',{},
                     BytesIO(json.dumps({'error':{'code':code}}).encode()))


class AuthRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.directory=TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path=Path(self.directory.name)/'security.json'
        self.config={'accessToken':'old-test-value','secretKey':'test-secret',
                     'allowedIPs':['127.0.0.1'],'disableIpWhitelist':False,
                     'tokenExpired':'2020-01-01T00:00:00Z'}
        self.path.write_text(json.dumps(self.config),encoding='utf8')

    def rotate(self,*_):
        updated=dict(self.config,accessToken='new-test-value')
        self.path.write_text(json.dumps(updated),encoding='utf8')

    def test_expired_request_retries_same_export_once_with_new_token(self):
        opener=Mock()
        opener.open.side_effect=[denied(),BytesIO(b'{"success":true,"data":{"taskId":"one-export"}}')]
        body={'peer':{'peerUid':'example-group'},'filter':{'startTime':1,'endTime':2}}
        with patch.object(capture,'_reload_expired_token',side_effect=self.rotate) as renew:
            self.assertEqual(capture._qce_call(opener,self.path,'/api/messages/export',body),{'taskId':'one-export'})
        self.assertEqual(opener.open.call_count,2);renew.assert_called_once()
        requests=[call.args[0] for call in opener.open.call_args_list]
        self.assertEqual(requests[0].data,requests[1].data)
        self.assertEqual(requests[0].headers['Authorization'],'Bearer old-test-value')
        self.assertEqual(requests[1].headers['Authorization'],'Bearer new-test-value')

    def test_other_auth_failures_do_not_rotate_or_retry(self):
        for code in ('INVALID_TOKEN','IP_NOT_ALLOWED'):
            with self.subTest(code=code):
                opener=Mock();opener.open.side_effect=denied(code)
                with patch.object(capture,'_reload_expired_token') as renew:
                    with self.assertRaises(HTTPError):capture._qce_call(opener,self.path,'/api/tasks/example')
                self.assertEqual(opener.open.call_count,1);renew.assert_not_called()

    def test_second_expiry_fails_without_loop(self):
        opener=Mock();opener.open.side_effect=[denied(),denied()]
        with patch.object(capture,'_reload_expired_token',side_effect=self.rotate) as renew:
            with self.assertRaises(HTTPError):capture._qce_call(opener,self.path,'/api/messages/export',{})
        self.assertEqual(opener.open.call_count,2);renew.assert_called_once()

    def test_ambiguous_network_failure_does_not_repeat_export(self):
        opener=Mock();opener.open.side_effect=TimeoutError('unknown delivery state')
        with patch.object(capture,'_reload_expired_token') as renew:
            with self.assertRaises(TimeoutError):capture._qce_call(opener,self.path,'/api/messages/export',{})
        self.assertEqual(opener.open.call_count,1);renew.assert_not_called()

    def test_service_rotation_uses_only_mtime_then_reads_credential(self):
        before=self.path.read_bytes()
        def service_tick(_):
            self.assertEqual(self.path.read_bytes(),before)
            self.rotate()
        with patch.object(capture.time,'sleep',side_effect=service_tick):
            capture._reload_expired_token(self.path,'old-test-value')
        after=json.loads(self.path.read_text('utf8'))
        self.assertEqual({k:v for k,v in after.items() if k!='accessToken'},
                         {k:v for k,v in self.config.items() if k!='accessToken'})

    def test_existing_rotation_is_reused_without_touch(self):
        self.rotate()
        with patch.object(capture.os,'utime') as touch:
            capture._reload_expired_token(self.path,'old-test-value')
        touch.assert_not_called()


if __name__=='__main__':unittest.main()
