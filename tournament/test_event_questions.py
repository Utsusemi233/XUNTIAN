import json
import math
import unittest

import numpy as np
import pandas as pd

from event_questions import event_questions, resolve_event


class Market:
    def __init__(self, n=80):
        self.calendar = ['2026-01-02', '2026-01-05', '2026-01-06', '2026-01-07',
                         '2026-01-08', '2026-01-09', '2026-01-12', '2026-01-13']
        symbols = [f'SZ{i:06d}' for i in range(n)]
        original = pd.DataFrame({'open': 10., 'high': 10.5, 'low': 9.5, 'close': 10.,
                                 'prev_close': 10., 'upper': 11., 'cap_yi': np.arange(1, n + 1.),
                                 'volume': 100., 'industry': '行业', 'band': 10, 'board_height': 0},
                                index=symbols)
        self.frames = {day: original.copy() for day in self.calendar}
        self.calls = []

    def frame(self, day):
        self.calls.append(day)
        return self.frames.get(day)


class EventQuestionTests(unittest.TestCase):
    def setUp(self):
        self.market = Market()
        self.day = '2026-01-05'
        self.events = [
            {'symbol': 'SZ000030', 'category': '回购', 'id': 'a',
             'visible_at': '2026-01-03T10:00:00+08:00', 'source': 'public'},
            {'symbol': 'SZ000030', 'category': '增持', 'id': 'b',
             'visible_at': '2026-01-05T12:10:00+00:00', 'source': {'url': 'https://example.test/b'}},
            {'symbol': 'SZ000031', 'category': '其他', 'id': 'c',
             'visible_at': '2026-01-05T12:00:00+08:00', 'source': 'public'},
            {'symbol': 'SZ000032', 'category': '回购', 'id': 'd',
             'visible_at': '2026-01-05T20:11:00+08:00',
             'source': {'disclosure_at': '2026-01-05T20:05:00+08:00'}},
            {'symbol': 'SZ000033', 'category': '回购', 'id': 'e',
             'visible_at': None, 'source': 'public'},
        ]

    def questions(self):
        return list(event_questions(self.market, self.day, self.events))

    def subject_questions(self):
        return [q for q in self.questions() if q['subject'] == 'SZ000030']

    def test_visibility_dedup_and_deterministic_controls(self):
        questions = self.questions()
        events = [q for q in questions if not q['features']['control']]
        controls = [q for q in questions if q['features']['control']]
        self.assertEqual(len(events), 2)
        self.assertEqual(len(controls), 50)
        self.assertEqual({q['subject'] for q in events}, {'SZ000030'})
        self.assertEqual(events[0]['features']['category'], '多事件')
        self.assertEqual(events[0]['features']['event_ids'], ['a', 'b'])
        self.assertEqual(events[0]['features']['events'][1]['source'], {'url': 'https://example.test/b'})
        self.assertNotIn('SZ000031', {q['subject'] for q in controls})
        self.assertEqual(len({q['subject'] for q in controls}), 50)
        self.assertEqual(questions, self.questions())
        json.dumps(questions, ensure_ascii=False, allow_nan=False)

    def test_buyback_paper_rule_tag_on_both_horizons_only(self):
        events = self.events + [{'symbol': 'SZ000034', 'category': '中标', 'id': 'f',
                                 'visible_at': '2026-01-05T10:00:00+08:00', 'source': 'public'}]
        questions = list(event_questions(self.market, self.day, events))
        buyback = [q for q in questions if q['subject'] == 'SZ000030']
        self.assertEqual({q['horizon'] for q in buyback}, {1, 5})
        self.assertTrue(all(q['features'].get('paper_rules') == ['buyback_20d'] for q in buyback))
        self.assertTrue(all('paper_rules' not in q['features'] for q in questions if q['subject'] != 'SZ000030'))

    def test_missing_features_and_source_are_json_serializable(self):
        self.market.frames[self.day].loc['SZ000030', 'industry'] = pd.NA
        self.events[0]['source'] = {'url': 'https://example.test/a', 'optional': np.nan}
        q = self.subject_questions()[0]
        self.assertIsNone(q['features']['industry'])
        self.assertIsNone(q['features']['events'][0]['source']['optional'])
        json.dumps(q, allow_nan=False)

    def test_actual_publication_cutoff_includes_later_visible_event(self):
        questions = list(event_questions(self.market, self.day, self.events,
                                         cutoff='2026-01-05T20:15:00+08:00'))
        subjects = {q['subject'] for q in questions if not q['features']['control']}
        self.assertEqual(subjects, {'SZ000030', 'SZ000032'})
        details = next(q for q in questions if q['subject'] == 'SZ000032')['features']['events']
        self.assertEqual(details[0]['visible_at'], '2026-01-05T20:11:00+08:00')
        with self.assertRaises(ValueError):
            list(event_questions(self.market, self.day, self.events, cutoff='2026-01-06T20:15:00+08:00'))
        next_morning=list(event_questions(self.market, self.day, self.events, cutoff='2026-01-06T08:00:00+08:00'))
        self.assertEqual(questions,next_morning)

    def test_disclosure_window_stays_fixed_when_actual_cutoff_is_later(self):
        def record(n, disclosed, visible):
            return {'symbol': f'SZ{n:06d}', 'category': '回购', 'id': str(n),
                    'visible_at': visible, 'source': {'disclosure_at': disclosed}}
        records = [
            record(10, '2026-01-02T20:10:00+08:00', '2026-01-05T20:11:00+08:00'),
            record(11, '2026-01-02T20:11:00+08:00', '2026-01-05T20:11:00+08:00'),
            record(12, '2026-01-05T20:10:00+08:00', '2026-01-05T20:15:00+08:00'),
            record(13, '2026-01-05T20:10:01+08:00', '2026-01-05T20:15:00+08:00'),
            record(14, '2026-01-05T20:00:00+08:00', '2026-01-05T20:16:00+08:00'),
            record(15, '2026-01-05T20:12:00+08:00', '2026-01-05T20:10:00+08:00'),
            record(16, 'invalid', '2026-01-05T20:00:00+08:00'),
        ]
        questions = list(event_questions(self.market, self.day, records, cutoff='2026-01-05T20:15:00+08:00'))
        subjects = {q['subject'] for q in questions if not q['features']['control']}
        self.assertEqual(subjects, {'SZ000011', 'SZ000012'})
        for q in questions:
            if q['subject'] == 'SZ000012' and not q['features']['control']:
                self.assertEqual(q['features']['events'][0]['visible_at'], '2026-01-05T20:15:00+08:00')
                self.assertEqual(q['features']['events'][0]['source']['disclosure_at'], '2026-01-05T20:10:00+08:00')

    def test_fixed_nearest_cap_peers(self):
        question = next(q for q in self.subject_questions() if q['horizon'] == 5)
        peers = question['rule']['peer_symbols']
        frame = self.market.frames[self.day]
        cap = frame.loc['SZ000030', 'cap_yi']
        expected = sorted((abs(math.log(row.cap_yi / cap)), symbol)
                          for symbol, row in frame.iterrows() if symbol != 'SZ000030')[:50]
        self.assertEqual(peers, [symbol for _, symbol in expected])
        self.assertEqual(question['rule']['entry_day'], '2026-01-06')
        self.assertEqual(question['rule']['resolve_day'], '2026-01-12')
        self.assertEqual(question['features']['cap_bin'], '<50亿')

    def test_fewer_than_50_peers_only_emits_open_question(self):
        market = Market(n=30)
        events = [{**self.events[0], 'symbol': 'SZ000010'}]
        questions = list(event_questions(market, self.day, events))
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0]['horizon'], 1)

    def test_open_is_a_quote_observation_not_a_trade(self):
        question = next(q for q in self.subject_questions() if q['horizon'] == 1)
        entry = self.market.frames['2026-01-06']
        entry.loc['SZ000030', ['open', 'upper']] = [10.2, 10.2]
        self.assertEqual(resolve_event(self.market, '2026-01-05', question['rule']), 'pending')
        self.assertEqual(resolve_event(self.market, '2026-01-06', question['rule']), 0)
        entry.loc['SZ000030', ['open', 'upper']] = [10.21, 10.21]
        self.assertEqual(resolve_event(self.market, '2026-01-06', question['rule']), 1)
        entry.loc['SZ000030', 'prev_close'] = np.nan
        self.assertEqual(resolve_event(self.market, '2026-01-06', question['rule']), 'pending')

    def test_5d_fee_control_and_limit_void(self):
        question = next(q for q in self.subject_questions() if q['horizon'] == 5)
        rule = question['rule']
        entry = self.market.frames['2026-01-06']
        end = self.market.frames['2026-01-12']
        peers = rule['peer_symbols']
        end.loc[peers, 'close'] = 10.085
        end.loc['SZ000030', 'close'] = 10.08
        self.assertEqual(resolve_event(self.market, '2026-01-09', rule), 'pending')
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 0)
        end.loc['SZ000030', 'close'] = 10.09
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 1)
        entry.loc['SZ000030', 'open'] = entry.loc['SZ000030', 'upper']
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 'void')

    def test_limit_up_peer_is_cash_without_fee_or_exit_quote(self):
        rule = next(q['rule'] for q in self.subject_questions() if q['horizon'] == 5)
        entry = self.market.frames['2026-01-06']; end = self.market.frames['2026-01-12']
        peers = rule['peer_symbols']; blocked = peers[0]
        end.loc[peers, 'close'] = 10.01
        end.loc['SZ000030', 'close'] = 10.0101
        entry.loc[blocked, 'upper'] = entry.loc[blocked, 'open']
        end.loc[blocked, 'close'] = np.nan
        # Subject net=-0.00099; benchmark includes 49 * -0.001 and one cash zero.
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 0)

    def test_missing_quote_stays_pending_without_changing_peers(self):
        question = next(q for q in self.subject_questions() if q['horizon'] == 5)
        rule = question['rule']
        peer = rule['peer_symbols'][0]
        self.market.frames['2026-01-12'].loc[peer, 'close'] = np.nan
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 'pending')
        self.assertEqual(rule['peer_symbols'][0], peer)
        self.market.frames['2026-01-12'].loc[peer, 'close'] = 10.
        self.market.frames['2026-01-06'].loc['SZ000030', 'upper'] = np.nan
        self.assertEqual(resolve_event(self.market, '2026-01-12', rule), 'pending')
        self.assertEqual(resolve_event(self.market, '2026-01-12', {**rule, 'peer_symbols': []}), 'pending')
        self.market.frames['2026-01-06'].loc['SZ000030', 'upper'] = 11.
        self.assertEqual(resolve_event(self.market, '2026-01-12', {**rule, 'peer_symbols': []}), 'void')

    def test_many_resolutions_reuse_daily_frames(self):
        questions = self.questions()
        rules = [q['rule'] for q in questions if q['horizon'] == 5]
        for rule in rules:
            self.assertIn(resolve_event(self.market, '2026-01-12', rule), (0, 1, 'void', 'pending'))
        self.assertEqual(self.market.calls.count('2026-01-06'), 1)
        self.assertEqual(self.market.calls.count('2026-01-12'), 1)


if __name__ == '__main__':
    unittest.main()
