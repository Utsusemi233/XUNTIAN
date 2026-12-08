"""Ordering, cancellation and T+1 for newly defined entry price events."""
import unittest
import pandas as pd

from engine import Parameters,entry_candidates,BUY_TYPES
from entry_events import trigger,contract_t_plus_one_check
from entry_training_audit import raw_event_frame


def rows(values,interval=1):
    result=[]
    for clock,close,high,low in values:
        stamp=pd.Timestamp('2021-01-05T'+clock+':00+08:00')
        result.append(dict(timestamp=stamp,bar_start=stamp-pd.Timedelta(minutes=interval),interval_minutes=interval,
            open=close,close=close,high=high,low=low,volume_native=100.,input_valid=True,can_match=True))
    return pd.DataFrame(result)


class EntryEvents(unittest.TestCase):
    def plan(self,kind):return dict(card_id=kind,symbol='SH600001',signal_day='2021-01-04',
        entry_day='2021-01-05',active_after='2021-01-05T09:15:00+08:00')

    def test_raw_fallback_keeps_native_resolution_and_rejects_bounded_paths(self):
        bound=rows([('09:35',11.,11.,9.)],interval=5).assign(volume_shares=100.)
        empty,name=raw_event_frame(dict(source_frames={'jq_training_bounded':bound},frame=bound))
        self.assertTrue(empty.empty);self.assertIsNone(name)
        raw=bound.copy();raw['low']=10.8
        native,name=raw_event_frame(dict(source_frames={'jq_training_bounded':bound,'baostock_5m_0':raw},frame=bound))
        self.assertEqual(name,'baostock_5m_0');self.assertEqual(native.iloc[0].low,10.8)
        result=trigger(self.plan('board_relay'),native,native,11.,9.)
        self.assertEqual(result['trigger_at'],'2021-01-05T09:35:00+08:00')
        self.assertIsNone(result['first_cross_at'])
        checked=raw.assign(interval_minutes=1)
        native,name=raw_event_frame(dict(source_frames={'jq_checked':checked},frame=bound))
        self.assertEqual(name,'jq_checked');self.assertEqual(native.iloc[0].interval_minutes,1)

    def test_trigger_bar_earlier_low_never_fills_board_order(self):
        native=rows([('09:31',11.,11.,10.),('09:32',11.,11.,11.),('09:33',10.99,11.,10.98)])
        result=trigger(self.plan('board_relay'),native,native,11.,9.)
        self.assertEqual(result['trigger_at'],'2021-01-05T09:31:00+08:00')
        self.assertEqual(result['first_cross_at'],'2021-01-05T09:33:00+08:00')
        self.assertIsNone(trigger(self.plan('board_relay'),native.iloc[:1],native.iloc[:1],11.,9.)['first_cross_at'])

    def test_adverse_high_alone_does_not_confirm_native_board(self):
        native=rows([('09:31',10.8,10.9,10.5),('09:32',10.9,10.95,10.8)])
        bounds=native.copy();bounds['high']=11.
        self.assertIsNone(trigger(self.plan('board_relay'),native,bounds,11.,9.)['trigger_at'])

    def test_reseal_requires_three_completed_closes_and_a_subsequent_cross(self):
        plan=dict(self.plan('board_relay'),board_trigger_mode='reseal',board_context_class='主升|事前核心')
        native=rows([('09:31',11.,11.,10.8),('09:32',10.98,11.,10.97),
                     ('09:33',11.,11.,10.96),('09:34',10.99,11.,10.98)])
        result=trigger(plan,native,native,11.,9.)
        self.assertEqual(result['trigger_at'],'2021-01-05T09:33:00+08:00')
        self.assertEqual(result['first_cross_at'],'2021-01-05T09:34:00+08:00')
        self.assertEqual(result['board_class'],'主升|事前核心|换手回封')
        self.assertIsNone(trigger(plan,native.iloc[[0,2]],native,11.,9.)['trigger_at'])

    def test_board_class_uses_only_prefix_and_selected_classes_can_wait(self):
        plan=dict(self.plan('board_relay'),board_trigger_mode='selected',board_context_class='主升|事前核心',
                  allowed_board_classes=['主升|事前核心|换手回封'])
        native=rows([('09:31',11.,11.,11.),('09:32',10.99,11.,10.98),('09:33',11.,11.,11.)])
        self.assertIsNone(trigger(plan,native.iloc[:1],native,11.,9.)['trigger_at'])
        result=trigger(plan,native,native,11.,9.)
        self.assertEqual(result['trigger_at'],'2021-01-05T09:33:00+08:00')
        self.assertIsNone(result['first_cross_at'])

    def test_known_distribution_overrides_a_profitable_selected_board_class(self):
        native=rows([('09:31',11.,11.,11.),('09:32',10.99,11.,10.98)])
        plan=dict(self.plan('board_relay'),board_trigger_mode='selected',board_context_class='启动|事前核心',
                  allowed_board_classes=['启动|事前核心|封板至当前'])
        self.assertIsNotNone(trigger(plan,native,native,11.,9.)['first_cross_at'])
        for warning in ({'distribution_warning':True},{'distribution_warning':'出货板'},
                        {'distribution_label':'出货板'}):
            with self.subTest(warning=warning):
                result=trigger(dict(plan,**warning),native,native,11.,9.)
                self.assertIsNone(result['trigger_at'])
                self.assertIsNone(result['first_cross_at'])
                self.assertEqual(result['status'],'excluded_known_distribution_board')
        result=trigger(dict(plan,distribution_warning='unknown'),native,native,11.,9.)
        self.assertIsNotNone(result['first_cross_at'])

    def test_same_bar_floor_return_after_a_cross_cannot_erase_the_entry(self):
        native=rows([('09:31',9.,9.,9.),('09:32',9.1,9.1,9.),('09:33',9.,9.1,9.)])
        result=trigger(self.plan('floor_rebound_arbitrage'),native,native,11.,9.)
        self.assertEqual(result['first_cross_at'],'2021-01-05T09:33:00+08:00')
        self.assertTrue(result['return_to_floor_observed_after_cross'])
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original appendix')
        self.assertEqual(contract_t_plus_one_check(result,p)['same_day_sell_status'],'void_t_plus_one')

    def test_observed_cancellation_before_the_next_bar_blocks_fill(self):
        native=rows([('09:31',9.,9.,9.),('09:32',9.1,9.1,9.),('09:33',9.,9.1,9.)])
        later=rows([('09:34',9.05,9.1,9.)])
        result=trigger(self.plan('floor_rebound_arbitrage'),native,later,11.,9.)
        self.assertIsNone(result['first_cross_at'])
        self.assertEqual(result['status'],'unfilled_order_cancelled_after_observed_floor_return')

    def test_original_five_parameter_grid_still_enforces_new_buy_type_facts(self):
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original appendix')
        leader=dict(symbol='SH600001',candidate_status='eligible',mainline_state='启动',missing=[])
        common=dict(trigger_met=True,source_evidence='dated original',entry_limit=10.)
        for kind,missing in [(BUY_TYPES[2],'mainrise_is_holding_state_not_new_entry'),
                             (BUY_TYPES[3],'timestamped_board_trigger'),(BUY_TYPES[5],'dated_prior_ice_point'),
                             (BUY_TYPES[4],'dated_good_price_basis')]:
            candidate=entry_candidates([leader],{'turnover_ratio60':1.},{leader['symbol']:dict(common,buy_type=kind)},p)[0]
            self.assertFalse(candidate['ready']);self.assertIn(missing,candidate['missing'])


if __name__=='__main__':unittest.main()
