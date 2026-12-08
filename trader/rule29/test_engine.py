"""Contract checks for state transitions and the five distinct exit types."""
import unittest
import tempfile
from pathlib import Path
import pandas as pd

from engine import BUY_TYPES, Parameters, mainline_step, rank_leaders, exit_intent, crossed_limit, volume_regime, financial_gate
from rolling import parameter_grid, select_training_result
from daily import state_history


class Contracts(unittest.TestCase):
    def facts(self, day='2026-11-06', **kw):
        return dict(day=day, previous_session_day='2026-11-05', sector_id='x',
            strength_rising=True, share_rising=True, limit_concentration_rising=True,
            diffusion_rising=True, relative_strength_rising=True, leading_relative_strength=True,
            leader_divergence=False, sector_intact=True, diffusion_reversing=False,
            share_retreat=False, leader_structure_broken=False, **kw)

    def position(self, kind, **kw):
        return dict(buy_type=kind, entry_day='2026-11-05', quantity=1000, sellable_quantity=1000, **kw)

    def event(self, **kw):
        return dict(day='2026-11-06', timestamp='2026-11-06T10:30:00+08:00', holding_session=1, exit_limit=10., **kw)

    def test_missing_table_does_not_manufacture_startup(self):
        r=mainline_step(self.facts())
        self.assertEqual(r['state'], '观察')
        self.assertIn('startup_confirmation_grid', r['missing'])

    def test_startup_and_session_gap(self):
        p=Parameters(2,.2,'test_fixture_not_adopted_grid')
        prior=mainline_step(self.facts('2026-11-05'), parameters=p)
        self.assertEqual(mainline_step(self.facts(), prior, p)['state'], '启动')
        gap=dict(self.facts(), previous_session_day='2026-11-04')
        self.assertEqual(mainline_step(gap, prior, p)['state'], '观察')

    def test_retreat_and_mainrise(self):
        prior=dict(day='2026-11-05', sector_id='x', state='主升', strengthening_streak=4)
        r=mainline_step(dict(self.facts(), diffusion_reversing=True, share_retreat=True, leader_structure_broken=True), prior)
        self.assertEqual(r['state'], '退潮')
        r=mainline_step(self.facts(), prior)
        self.assertEqual(r['state'], '主升')

    def test_missing_earnings_stays_watch(self):
        s=dict(sector_id='x', state='主升', confirmation='observed')
        r=rank_leaders([dict(symbol='SH600000',day_return=.1, relative_strength=.1,
            amount=1e9, first_limit_time=None, financial_not_dragging=None, membership_day='2026-11-05')],s)
        self.assertEqual(r[0]['candidate_status'],'watch')

    def test_all_five_exit_contracts(self):
        events=[self.event(breakeven_limit=10.), self.event(reversal=True),
                self.event(mainline_state='退潮'), self.event(broken_board=True),
                self.event(long_trend_destroyed=True, long_trend_basis='dated_condition')]
        for kind, event in zip(BUY_TYPES, events):
            with self.subTest(kind=kind):
                self.assertEqual(exit_intent(self.position(kind),event)['status'],'sell_proposal')

    def test_whole_order_t_plus_one(self):
        p=dict(self.position(BUY_TYPES[2]), sellable_quantity=400)
        r=exit_intent(p,self.event(mainline_state='退潮'))
        self.assertEqual(r['status'],'void_t_plus_one')
        self.assertEqual(r['requested_quantity'],1000)
        p['entry_day']='2026-11-06';p['sellable_quantity']=1000
        self.assertEqual(exit_intent(p,self.event(mainline_state='退潮'))['status'],'void_t_plus_one')

    def test_divergence_once_per_episode(self):
        e=self.event(mainline_state='分歧',divergence_episode='x-20261106')
        p=self.position(BUY_TYPES[2])
        self.assertEqual(exit_intent(p,e)['requested_quantity'],500)
        p['reduced_divergence_episodes']=['x-20261106']
        self.assertEqual(exit_intent(p,e)['requested_quantity'],0)

    def test_timeout_is_limit_attempt_not_fake_fill(self):
        r=exit_intent(self.position(BUY_TYPES[0]),self.event())
        self.assertEqual(r['status'],'awaiting_execution_price')
        self.assertFalse(r['fill'])

    def test_one_tick_crossing_and_sealed_board(self):
        self.assertFalse(crossed_limit('buy',10.,10.,10.2,.01))
        self.assertTrue(crossed_limit('buy',10.,9.99,10.2,.01))
        self.assertFalse(crossed_limit('sell',10.,9.8,10.,.01))
        self.assertTrue(crossed_limit('sell',10.,9.8,10.01,.01))
        self.assertFalse(crossed_limit('buy',10.,9.99,10.2,.01,sealed=True))

    def test_limit_must_be_inside_the_observed_price_range(self):
        # Old one-sided crossing wrongly accepted both impossible prices.
        self.assertTrue(9.5<=10.-.01)
        self.assertFalse(crossed_limit('buy',10.,9.5,9.8,.01))
        self.assertTrue(10.5>=10.+.01)
        self.assertFalse(crossed_limit('sell',10.,10.2,10.5,.01))

    def test_approved_grid_and_volume_alternatives(self):
        grid,_=parameter_grid()
        self.assertEqual(len(grid),32)
        p=Parameters(volume_low=.85,volume_high=1.2)
        self.assertEqual(volume_regime({'turnover_ratio60':.82},p),'地量')
        self.assertEqual(volume_regime({'turnover_ratio60':.82},Parameters()),'常态')
        with self.assertRaises(ValueError):
            Parameters(startup_confirmation=4,grid_source='unapproved')

    def test_reversal_and_arbitrage_parameter_clocks(self):
        p=Parameters(reversal_sessions=2,arbitrage_deadline='10:00')
        e=dict(self.event(),holding_session=2,session_complete=True,reversal=False)
        self.assertEqual(exit_intent(self.position(BUY_TYPES[1]),e,p)['status'],'sell_proposal')
        self.assertEqual(exit_intent(self.position(BUY_TYPES[1]),e)['status'],'wait')
        e=dict(self.event(),timestamp='2026-11-06T10:01:00+08:00',breakeven_limit=10.)
        self.assertEqual(exit_intent(self.position(BUY_TYPES[0]),e,p)['status'],'sell_proposal')
        self.assertEqual(exit_intent(self.position(BUY_TYPES[0]),e)['status'],'wait')

    def test_training_selector_excludes_unverified_and_future(self):
        r=dict(parameter_id='p00',start='2021-01-01',end='2023-12-29',last_fill_day='2023-12-29',
            annual_return=.1,maximum_drawdown=.2,all_inputs_verified=False)
        self.assertIsNone(select_training_result([r],'2021-01-01','2024-01-01'))
        r['all_inputs_verified']=True
        self.assertEqual(select_training_result([r],'2021-01-01','2024-01-01')['parameter_id'],'p00')
        r['last_fill_day']='2024-01-02'
        with self.assertRaises(ValueError):
            select_training_result([r],'2021-01-01','2024-01-01')

    def test_financial_comparison_and_missing_values(self):
        self.assertTrue(financial_gate(100,0))
        self.assertFalse(financial_gate(100,-1))
        self.assertFalse(financial_gate(-100,10))
        self.assertIsNone(financial_gate(100,None))

    def test_prior_leader_is_not_replaced_by_todays_winner(self):
        class Market:
            days=['2026-11-05','2026-11-06']
            calendar=days
            _dates={d:i for i,d in enumerate(days)}
            def _historical_frame(self,day):
                second=day==self.days[1]
                return pd.DataFrame(dict(close=[9.,12.] if second else [11.,10.],
                    prev_close=[10.,10.],amount=[200.,100.] if second else [100.,100.],
                    industry=['x','x'],factor=[1.,1.],upper=[20.,20.]),index=['SH600000','BJ920001'])
        with tempfile.TemporaryDirectory() as tmp:
            facts,_=state_history(Market(),'2026-11-06',Path(tmp)/'facts.parquet')
            r=facts.loc[facts.day.eq('2026-11-06')].iloc[0]
            self.assertEqual(r.prior_leader,'SH600000')
            self.assertTrue(r.leader_divergence)
            self.assertEqual(r.members,2)

    def test_future_cached_observations_are_not_returned(self):
        class Market:
            days=['2026-11-05','2026-11-06']
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'facts.parquet'
            pd.DataFrame({'day':Market.days}).to_parquet(p,index=False)
            pd.DataFrame({'day':Market.days}).to_parquet(p.with_name('daily-states-allstocks.parquet'),index=False)
            f,s=state_history(Market(),'2026-11-05',p)
            self.assertEqual(f.day.tolist(),['2026-11-05'])
            self.assertEqual(s.day.tolist(),['2026-11-05'])
            self.assertEqual(len(pd.read_parquet(p)),2)


if __name__=='__main__':
    unittest.main()
