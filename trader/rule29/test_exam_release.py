from copy import deepcopy
from datetime import datetime,timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json,subprocess,sys
from model_exam_release import verify


class ExamReleaseTests(TestCase):
    def test_frozen_modules_ignore_changed_live_source_and_keep_resource_paths(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);frozen=root/'snapshot';live=root/'live';frozen.mkdir();live.mkdir()
            sources={'execution_compiler.py':b'def version(): return {"id":"wrong-live-id"}\n',
                'entry_pricing.py':b'PREMIUM=.01\n', 'sell_by_entry.py':b'FIRST_SESSION="2026-11-13"\n'}
            for name,content in sources.items():
                (frozen/name).write_bytes(content);(live/name).write_text('raise RuntimeError("must not import modified A source")\n')
            files={name:sha256(data).hexdigest() for name,data in sources.items()}
            (frozen/'manifest.json').write_text(json.dumps(dict(files=files,compiler=dict(id='A-live-signed'),original_root=str(live))))
            release=dict(root=str(frozen),snapshot_sha256=sha256(json.dumps(files,sort_keys=True).encode()).hexdigest())
            (root/'live-config.json').write_text(json.dumps(dict(compiler_version=dict(id='A-live-signed'),exam_release=release)))
            code='import sys;sys.path[:0]='+repr(sys.path)+';from model_exam_release import install;install('+repr(str(root))+');from trader import execution_compiler,entry_pricing,sell_by_entry;assert execution_compiler.version()["id"]=="A-live-signed";assert entry_pricing.PREMIUM==.01;assert sell_by_entry.FIRST_SESSION=="2026-11-13";assert entry_pricing.__file__=='+repr(str(live/'entry_pricing.py'))
            result=subprocess.run([sys.executable,'-X','utf8','-c',code],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stderr)
            settings=dict(active_id='A-live-signed',exam_release=release)
            verify(settings);(frozen/'entry_pricing.py').write_text('PREMIUM=0\n')
            with self.assertRaisesRegex(ValueError,'snapshot changed'):verify(settings)

    def test_balance_rejection_is_retained_and_can_resume_with_new_identity(self):
        from model_replay_worker import recover_calls
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir()
            record=dict(status='failed',error_type='InsufficientBalanceError',message='HTTP 402',usage=None)
            (root/'calls/x.json').write_text(json.dumps(record))
            recover_calls(root,'balance')
            self.assertEqual(json.loads((root/'checks/unresolved-before-balance.json').read_text())[0]['original'],record)
            new=json.loads((root/'calls/x.json').read_text());self.assertEqual(new['status'],'interrupted');self.assertIsNone(new['usage'])

    def test_resource_wait_keeps_book_and_does_not_restart_during_cooldown(self):
        from model_replay_supervisor import tick
        with TemporaryDirectory() as tmp:
            root=Path(tmp);worker=root/'worker';worker.mkdir();now=datetime.now().astimezone()
            (worker/'resource-pause.json').write_text(json.dumps(dict(reason='HTTP 402',retry_after=(now+timedelta(minutes=15)).isoformat())))
            (worker/'progress.json').write_text(json.dumps(dict(sessions=2,through='2026-01-06')))
            (root/'config.json').write_text(json.dumps(dict(tasks=[dict(name='x',root=str(worker),kind='original')])))
            with patch('model_replay_supervisor.alive',return_value=False),patch('model_supp11_reports.refresh'),patch('model_replay_supervisor.subprocess.Popen') as spawn:
                result=tick(root)
            spawn.assert_not_called();self.assertEqual(result[0]['status'],'waiting_resource')
            self.assertEqual(json.loads((worker/'progress.json').read_text())['sessions'],2)
