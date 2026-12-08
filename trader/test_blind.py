import json
import unittest

from trader.blind import project, restore_decision
from trader.decisions import validate


class BlindBoundary(unittest.TestCase):
    def test_identifiers_and_source_text_stay_local_and_order_round_trips(self):
        context = dict(day='2023-06-09', information_cutoff='2023-06-09T20:00:00+08:00',
            universe=[dict(symbol='SH510300', name='沪深300ETF', close=4.,
                kind='etf', history=[dict(offset=-1, close=3.9), dict(offset=0, close=4.)])],
            account=dict(cash=100., known_equity=100., positions=[],
                last_decision={'decision_id': '2023-06-08', 'diary': 'IDENTITY_SENTINEL'}),
            questions=[dict(qid='2023-06-09:SH510300', family='state', template='hs300_positive_5d',
                subject='SH510300', horizon_days=5, baseline=.5, probabilities={'teacher-v2023': .6})],
            candidates=[dict(symbol='SH510300', pattern_id='index-gates', sleeve='core', eligible=True,
                exit_rules={'close_below': 3.8}, max_open_gap=.03)], active_cards=[],
            materials={'summary': 'IDENTITY_SENTINEL', 'url': 'https://example.com/2023-06-09'},
            rules={'version': '2023-06-09', 'text': 'SH510300'},
            restrictions={'excluded_stocks': [], 'new_position_sleeves': ['core']})
        payload, key = project(context)
        text = json.dumps(payload, ensure_ascii=False)
        for secret in ('2023-06-09', '2023-06-08', 'SH510300', '沪深300', 'IDENTITY_SENTINEL', 'https://'):
            self.assertNotIn(secret, text)
        self.assertEqual(payload['universe'][0]['close'], 100.)
        self.assertEqual(payload['universe'][0]['history'][0]['close'], 97.5)
        q = payload['questions'][0]; f, p = next(iter(q['probabilities'].items()))
        answer = dict(actions=[dict(symbol=payload['universe'][0]['symbol'], sleeve='core', action='buy',
            target_weight=.3, pattern_id='index-gates', card_id=None, reason='相对价格满足条件',
            stop_loss='跌破阈值退出', take_profit='未设固定止盈', waiting_for='下一开盘',
            exit_rules={'close_below': 95.}, references=[dict(qid=q['qid'], forecaster_id=f, prob=p)])],
            diary=['观察条件。', '控制仓位。', '等待开盘。'], yesterday_reflection='此前空仓。')
        restored = restore_decision(answer, key)
        self.assertEqual(restored['actions'][0]['exit_rules']['close_below'], 3.8)
        self.assertEqual(validate(restored, context)['actions'][0]['symbol'], 'SH510300')

    def test_future_history_rejected_and_unknown_cash_preserved(self):
        context = dict(universe=[dict(symbol='A', close=10., history=[dict(offset=1, close=12.)])], account={})
        with self.assertRaises(ValueError):
            project(context)
        context['universe'][0]['history'] = []
        payload, _ = project(context)
        self.assertIsNone(payload['account']['cash_weight'])


if __name__ == '__main__':
    unittest.main()
