"""Exercise the actual dispatch -> Flash adapter without a paid API request."""
from datetime import datetime, timedelta
import json
import sqlite3
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import p1_llm
import tournament


class FlashBatchTests(unittest.TestCase):
    def test_instructions_and_json_reach_flash_with_original_system(self):
        now = datetime(2026, 11, 10, 20, 20, tzinfo=p1_llm.TZ)
        day = now.date().isoformat()
        rows = [dict(qid=f'q{i}', subject='market', family='state') for i in range(80)]
        content = json.dumps({'rows': [[i, 'state', 'market', .5, {}] for i in range(80)]})
        system = '原样系统提示\r\n保留原文'
        api = Mock(return_value=({'answers': [[i, 60] for i in range(80)], 'rejects': []},
                                 {'total_tokens': 0}))
        with sqlite3.connect(':memory:') as db:
            db.executescript(tournament.SCHEMA + p1_llm.SCHEMA + ';')
            db.executemany('INSERT INTO questions(mode,qid,day,created_at,status) VALUES(?,?,?,?,?)',
                           [('forward', r['qid'], day, now.isoformat(), 'open') for r in rows])
            db.commit()
            with patch.dict(sys.modules, {'model_io': SimpleNamespace(call=api)}):
                status = p1_llm.dispatch(db, day, 'llm-generic', system, rows, content,
                                         now + timedelta(hours=1), clock=lambda: now)
                repeated = p1_llm.dispatch(db, day, 'llm-generic', system, rows, content,
                                           now + timedelta(hours=1), clock=lambda: now)
            self.assertEqual(status, 'complete')
            self.assertEqual(repeated, 'already_attempted')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM forecasts').fetchone()[0], 80)
        api.assert_called_once_with(system, p1_llm.TASK + '\n' + content,
                                    max_tokens=1120, model_id='mimo-v2.6-flash')


if __name__ == '__main__':
    unittest.main()
