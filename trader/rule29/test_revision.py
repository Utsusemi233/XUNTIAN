"""New authorized conditions and their real account-policy adapter."""
from types import SimpleNamespace
import unittest
import numpy as np
import pandas as pd

from engine import Parameters,holding_evidence,crossed_limit,floor_queue_sensitivity,exit_intent,entry_candidates,BUY_TYPES
from production import enrich
from rolling import parameter_grid
from revised_exam import GRID,RevisionPolicy


class RevisionContracts(unittest.TestCase):
    def p(self):return Parameters(startup_confirmation=2,retreat_share_drop=.2,mainline_top_n=3,grid_source='appendix IV')

    def test_only_authorized_grid_expansion(self):
        old,_=parameter_grid();new,_=parameter_grid(GRID)
        self.assertEqual((len(old),len(new)),(32,64))
        self.assertEqual({r['mainline_top_n'] for r in new},{3,5})
        self.assertTrue(all(r['mainline_top_n'] is None for r in old))

    def test_holding_state_requires_three_conditions(self):
        f=dict(mainline_rank=3,leader_above_ma10=True,stock_above_ma10=True,share_retreat=False)
        self.assertEqual(holding_evidence(f,self.p())['state'],'主升')
        f['stock_above_ma10']=False
        self.assertEqual(holding_evidence(f,self.p())['state'],'分歧')
        f['leader_above_ma10']=False
        self.assertEqual(holding_evidence(f,self.p())['state'],'退潮')
        f.update(leader_above_ma10=True,stock_above_ma10=True,share_retreat=True)
        self.assertEqual(holding_evidence(f,self.p())['state'],'退潮')
        f.update(share_retreat=False,leader_above_ma10=None)
        self.assertIsNone(holding_evidence(f,self.p())['state'])

    def test_divergence_half_once_and_three_session_clock(self):
        n=6;policy=RevisionPolicy()
        b=dict(data={'close':np.full((n,1),9.)},ma10=np.full((n,1),10.),ma5=np.full((n,1),10.),
            theme_share=np.full((n,1),.1),theme_rank=np.ones((n,1)),theme_leader=np.zeros((n,1),int))
        # Leader and holding can be distinct. Keep the leader known above MA10.
        b['data']['close']=np.array([[9.,11.]]*n);b['ma10']=np.array([[10.,10.]]*n)
        b['ma5']=np.array([[10.,10.]]*n);b['theme_leader'][:]=1
        p=dict(theme=0,signal_high=12.,kind=2)
        policy.initialize_position(b,p,0,0,self.p())
        first=policy.sell_decision(b,p,0,1,0.,'hold',0)
        self.assertEqual(first[:2],(.5,'evidence_mainline_divergence_once'))
        policy.after_sell(p,first[1])
        self.assertEqual(policy.sell_decision(b,p,0,2,0.,'hold',0)[:2],(0.,'hold'))
        self.assertEqual(policy.sell_decision(b,p,0,4,0.,'hold',0)[:2],(1.,'divergence_three_sessions_without_reversal'))

    def test_no_state_change_entry_and_price_gate_kept(self):
        policy=RevisionPolicy(stage=1)
        b={'height':np.zeros((1,1))}
        auto=(0,0,2,False,10.,10.,'2026-11-06',0.,0.,1.)
        self.assertEqual(policy.entry_rows(b,0,0,self.p(),[auto]),[])
        self.assertFalse(crossed_limit('buy',40.93,36.84,36.84,.01))
        self.assertFalse(crossed_limit('sell',10.86,11.22,12.,.01))

    def test_three_trend_conditions_do_not_override_other_buy_type_exits(self):
        policy=RevisionPolicy()
        for kind in (0,1,3,4,5):
            with self.subTest(kind=kind):
                original=(1.,'own_buy_type_exit',7)
                self.assertEqual(policy.sell_decision({},dict(kind=kind),0,4,*original),original)
                self.assertEqual(policy.sell_decision({},dict(kind=kind),0,4,0.,'hold',7),(0.,'hold',7))

    def test_current_dip_is_not_given_a_universal_top_N_entry_gate(self):
        s='SH600001';days=[f'2026-10-{d:02}' for d in range(1,10)]
        market=SimpleNamespace(days=days,symbols=[s],_dates={d:i for i,d in enumerate(days)},data={'close':np.full((9,1),9.)})
        frame=pd.DataFrame([dict(close=9.8,prev_close=10.,low=8.9,high=10.,factor=1.)],index=[s])
        pool=dict(name='x',native_strength_ranking=None,observed_subset_metrics={'share':.01},
            recognized_symbols=[],state_inputs={'previous_leader_symbol':s},state='分歧',directional_inputs={'share_rising':False},
            state_scenarios=[{'startup_confirmation':2,'retreat_share_drop':.2,'share_peak':.01}])
        other=[dict(pool,name=f'other{i}',observed_subset_metrics={'share':.1}) for i in range(5)]
        stock=dict(symbol=s,selected_tag='x',signal_label_usable=True,membership_day_daily_board_height=1,
            financial={'not_dragging':True},ready=False,eligible=False,watch_only=True)
        selection={'parameter_id':'p00','parameters':dict(startup_confirmation=2,retreat_share_drop=.2,mainline_top_n=3,grid_source='appendix IV')}
        result=enrich([stock],[pool,*other],market,frame,'2026-11-06',selection,{'turnover_ratio60':1.})[0]
        self.assertGreater(result['holding_facts']['mainline_rank'],3)
        self.assertTrue(result['ready']);self.assertEqual(result['buy_type'],BUY_TYPES[1])
        self.assertTrue(result['prior_leader_entry_watch'])

    def test_revised_mechanical_entry_does_not_use_N_as_a_universal_gate(self):
        row=(0,0,1,False,10.,10.,'2026-11-06',0.,0.,1.)
        b={'revision_candidates':[[[row]]],'theme_rank':np.array([[99]])}
        self.assertEqual(RevisionPolicy(stage=4).entry_rows(b,0,0,self.p(),[]),[row])

    def test_small_half_exits_whole_and_floor_sensitivity_is_separate(self):
        position=dict(buy_type=BUY_TYPES[2],quantity=100,sellable_quantity=100,entry_day='2026-11-05')
        event=dict(day='2026-11-06',timestamp='2026-11-06T15:00:00+08:00',holding_session=1,
            holding_facts=dict(mainline_rank=4,leader_above_ma10=True,stock_above_ma10=True,share_retreat=False),
            divergence_episode='d1',exit_limit=10.)
        self.assertEqual(exit_intent(position,event,self.p())['requested_quantity'],100)
        self.assertTrue(floor_queue_sensitivity('buy',9.,9.,9.,100.))
        self.assertFalse(floor_queue_sensitivity('buy',9.,9.,9.,0.))
        self.assertFalse(crossed_limit('buy',9.,9.,9.,.01,sealed=True))

    def test_allowed_opening_types_require_real_setup_facts(self):
        leader=dict(symbol='SH600001',candidate_status='eligible',mainline_state='启动',missing=[])
        base=dict(trigger_met=True,source_evidence='dated original plan',entry_limit=10.)
        for kind in (BUY_TYPES[0],BUY_TYPES[1],BUY_TYPES[3],BUY_TYPES[4],BUY_TYPES[5]):
            setup=dict(base,buy_type=kind,board_trigger_observed=True,prior_ice_point_observed=True,
                repair_first_board_observed=True,good_price_basis='dated price in the original plan',
                long_trend_basis='dated structural trend in the original plan',
                long_trend_condition=dict(field='price',op='lt',value=9.),
                ice_point_at='2021-01-04T14:00:00+08:00',statement_at='2021-01-04T14:30:00+08:00',
                repair_at='2021-01-05T09:45:00+08:00',trigger_at='2021-01-05T10:00:00+08:00')
            row=entry_candidates([leader],{'turnover_ratio60':1.},{leader['symbol']:setup},self.p())[0]
            self.assertTrue(row['ready'],(kind,row['missing']))
        row=entry_candidates([leader],{'turnover_ratio60':1.},{leader['symbol']:dict(base,buy_type=BUY_TYPES[2])},self.p())[0]
        self.assertFalse(row['ready']);self.assertIn('mainrise_is_holding_state_not_new_entry',row['missing'])
        ice=dict(base,buy_type=BUY_TYPES[5])
        row=entry_candidates([leader],{'turnover_ratio60':1.},{leader['symbol']:ice},self.p())[0]
        self.assertFalse(row['ready']);self.assertIn('dated_prior_ice_point',row['missing'])


if __name__=='__main__':unittest.main()
