import copy
from pathlib import Path
import sys
import unittest

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from policy import load_catalog, first_usable_date, regime_rows, attach_regimes, REGIME_COLUMNS


class PolicyDates(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog()
        self.events = {r['event_id']: r for r in self.catalog['events']}

    def test_announced_rules_wait_for_actual_effective_date(self):
        self.assertEqual(first_usable_date(self.events['trading-rules-2026']), '2026-07-06')
        self.assertEqual(first_usable_date(self.events['programmatic-csrc-2024']), '2024-10-08')
        self.assertEqual(first_usable_date(self.events['illegal-transfer-penalties-2026']), '2026-12-01')
        f = regime_rows(['2026-04-27', '2026-07-03', '2026-07-06', '2026-11-06'],
                        ['2026-01-19', '2026-04-27', '2026-07-03', '2026-07-06', '2026-11-06'], self.catalog)
        self.assertEqual(f.regime_id.tolist(), ['CN-A-20260119', 'CN-A-20260119', 'CN-A-20260706', 'CN-A-20260706'])

    def test_date_only_and_after_close_cannot_leak_into_same_session(self):
        e = self.events['reduction-2024']
        f = regime_rows(['2024-05-24', '2024-05-27'], ['2024-05-24', '2024-05-27'],
                        dict(self.catalog, events=[e]))
        self.assertNotIn(e['event_id'], f.regime_event_ids.iloc[0])
        self.assertIn(e['event_id'], f.regime_event_ids.iloc[1])
        e = self.events['financing-margin-2023']
        self.assertEqual(e['effective_date'], '2023-09-08')
        f = regime_rows(['2023-09-08', '2023-09-11'], ['2023-09-08', '2023-09-11'],
                        dict(self.catalog, events=[e]))
        self.assertNotIn(e['event_id'], f.regime_event_ids.iloc[0])
        self.assertIn(e['event_id'], f.regime_event_ids.iloc[1])

    def test_unknown_effective_dates_stay_unknown_and_same_day_is_one_phase(self):
        for key in ['national-nine-2024', 'september-package-2024', 'repurchase-proposal-2026']:
            self.assertIsNone(first_usable_date(self.events[key]))
        events = [self.events[k] for k in ['handling-fee-2023', 'stamp-tax-2023']]
        f = regime_rows(['2023-08-25', '2023-08-28'], ['2023-08-25', '2023-08-28'], dict(self.catalog, events=events))
        self.assertEqual(f.regime_id.iloc[-1], 'CN-A-20230828')
        self.assertIn('handling-fee-2023', f.regime_event_ids.iloc[-1])
        self.assertIn('stamp-tax-2023', f.regime_event_ids.iloc[-1])

    def test_future_policy_and_extra_future_sessions_do_not_rewrite_past(self):
        past = ['2024-07-11', '2024-07-22', '2024-09-30', '2024-10-08']
        old = copy.deepcopy(self.catalog)
        old['events'] = [e for e in old['events'] if e['evidence_available_date'] < '2025-01-01']
        pd.testing.assert_frame_equal(regime_rows(past, past, old),
                                      regime_rows(past, past + ['2026-07-06', '2026-12-01'], self.catalog))

    def test_environment_consumer_only_adds_descriptive_columns(self):
        raw = pd.DataFrame(dict(day=['2026-07-03', '2026-07-06'], cell=['修复|线下|无主线'] * 2,
                                source_observed_at=[None, '2026-07-06T20:11:00+08:00']))
        result = attach_regimes(raw, ['2026-01-19', '2026-07-03', '2026-07-06'], self.catalog)
        pd.testing.assert_frame_equal(raw, result.drop(columns=REGIME_COLUMNS))
        self.assertEqual(result.regime_id.tolist(), ['CN-A-20260119', 'CN-A-20260706'])


if __name__ == '__main__':
    unittest.main()
