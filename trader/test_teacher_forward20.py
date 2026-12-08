"""Only the timing and score/settlement boundaries of the new teacher bridge."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd
import teacher_forward20 as module
from tournament import SCHEMA


class TeacherForwardTests(unittest.TestCase):
    def test_evening_context_keeps_existing_j_and_does_not_move_forecast_cutoff(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'day.json'
            row=dict(day='2026-11-06',available_at='2026-11-06T20:21:00+08:00',
                source_cutoff='2026-11-06T20:20:00+08:00',sanitized_summaries=[dict(speaker='J')],
                forecasts=[dict(qid='fixture')])
            path.write_text(json.dumps(row),encoding='utf8')
            module.save_packet(dict(day=row['day'],available_at='2026-11-06T21:01:00+08:00',
                source_cutoff='2026-11-06T21:01:00+08:00',public_summaries=[dict(speaker='李大霄')]),path)
            actual=json.loads(path.read_text('utf8'))
            self.assertEqual(actual['sanitized_summaries'],row['sanitized_summaries'])
            self.assertEqual(actual['forecasts'],row['forecasts'])
            self.assertEqual(actual['missing'],['靳卫萍'])

    def test_real_new_caption_only_enters_its_publication_window(self):
        calendar = module._calendar()
        real = next(json.loads(line) for line in module.INBOX.read_text('utf8').splitlines()
                    if json.loads(line)['id'] == 'BV1AD4v6gE5M')
        late = dict(real, observed_at='2026-11-06T20:11:00+08:00')
        private = dict(real, visibility='member_group')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'inbox.jsonl'
            path.write_text(json.dumps(real), encoding='utf8')
            self.assertEqual([r['id'] for r in module.materials_for('2026-11-06', calendar, path)], [real['id']])
            self.assertEqual(module.materials_for('2026-11-09', calendar, path), [])
            path.write_text('\n'.join(json.dumps(r) for r in [late, private]), encoding='utf8')
            self.assertEqual(module.materials_for('2026-11-06', calendar, path), [])
            self.assertEqual(len(module.materials_for('2026-11-06', calendar, path,
                cutoff=module.instant('2026-11-06T21:00:00+08:00'))),1)

    def test_under_30_stays_baseline_and_direction_uses_only_prior_pairs(self):
        self.assertEqual(module.mapped_probability([(1, 0)]*29, 2, .4)[0], .4)
        prior = [(-1, 1), (1, 0)]*15
        p, name = module.mapped_probability(prior, 1, .4)
        self.assertEqual(name, 'isotonic_descending')
        self.assertAlmostEqual(p, .02)

    def test_publish_uses_literal_is_idempotent_and_missing_price_waits(self):
        with tempfile.TemporaryDirectory() as folder, sqlite3.connect(':memory:') as db:
            root = Path(folder)
            (root/'signals').mkdir()
            day = '2026-11-06'
            at = module.instant(day+'T20:30:00+08:00')
            material = dict(id='fixture',speaker='李大霄',published_at=day+'T13:37:26+08:00',
                            observed_at=day+'T15:37:33+08:00',url='https://www.bilibili.com/video/BV1AD4v6gE5M/',visibility='public')
            (root/'signals/fixture.json').write_text(json.dumps(dict(available_at=at.isoformat(),summary='fixture',
                signals=[dict(applicable=True,question_id='hs300_positive_5d',literal_score=-1,score=2)])),encoding='utf8')
            db.executescript(SCHEMA)
            calendar = module._calendar()
            with patch.object(module, 'OUT', root):
                n, f, packet = module.publish(db,day,at,[material],pd.DataFrame(),calendar)
                self.assertEqual((n,f),(1,2))
                note=json.loads(db.execute("SELECT note FROM forecasts WHERE forecaster_id='human-li'").fetchone()[0])
                self.assertEqual(note['literal_score'],-1)
                self.assertEqual(note['context_score'],2)
                self.assertEqual(module.publish(db,day,at,[material],pd.DataFrame(),calendar)[:2],(0,0))
                due=db.execute('SELECT resolve_date FROM questions').fetchone()[0]
                self.assertEqual(module.settle(db,due,at,pd.DataFrame(),calendar),0)
                dates=calendar[calendar.index(day)+1:calendar.index(due)+1]
                bars=pd.DataFrame([dict(symbol='SH000300',day=d,open=100.,close=101.) for d in dates]).set_index(['symbol','day'])
                # A later read uses the original next-open/end dates, not its read day.
                late=module.instant('2026-11-20T20:30:00+08:00')
                self.assertEqual(module.settle(db,'2026-11-20',late,bars,calendar),1)
                self.assertEqual(db.execute('SELECT outcome FROM questions').fetchone()[0],1)
                self.assertEqual(module.settle(db,'2026-11-20',late,bars,calendar),0)


if __name__ == '__main__':
    unittest.main()
