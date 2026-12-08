from unittest import TestCase
from executable_style_feedback import attach_feedback,mark_feedback,entry_problem


class ExecutableFeedbackTests(TestCase):
    def test_sealed_board_is_not_an_executable_entry(self):
        trade=dict(quantity=100,bar_low=11.,bar_high=11.,interval_minutes=1,entry_type='打板/接力')
        self.assertIsNotNone(entry_problem(trade,11.))
        self.assertIsNone(entry_problem(dict(trade,bar_low=10.98),11.))

    def test_next_close_includes_entry_fee_and_real_corporate_entitlement(self):
        trade=dict(quantity=100,notional=1000.,fee=1.)
        self.assertAlmostEqual(mark_feedback(trade,5.5,[dict(cash=.1,bonus=1.)]),1110/1001-1)

    def test_yesterday_entrys_unmatured_today_result_is_not_visible(self):
        days=['2026-01-02','2026-01-05','2026-01-06','2026-01-07']
        common=dict(source_account='x',style='打板/接力')
        rows=[dict(common,entry_day=days[0],outcome_day=days[1],next_mark_net_return=-.1),dict(common,entry_day=days[1],outcome_day=days[2],next_mark_net_return=.99),dict(common,entry_day=days[2],outcome_day=days[3],next_mark_net_return=.1)]
        attach_feedback(rows,days)
        self.assertEqual(rows[2]['prior_style_feedback'],-.1)
        self.assertEqual(rows[2]['prior_feedback_state'],'昨日未赚钱')
