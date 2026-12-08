"""Shared-core equivalence and the actual published observation contract."""
from datetime import timedelta
from pathlib import Path
import json
import sys
import unittest

import numpy as np

from kpl_exam import tag_tokens,tag_pool_metrics,recognized_members,tag_state_facts
from tag_sources import select_day,reason_tokens,extra_packets,annotate_heights
from observation import OUT,KIND,aware,file_time,read_packet
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from trader.rule29 import Parameters
from trader.rule29.bridge import trader_candidates


class ObservationContract(unittest.TestCase):
    def test_extracted_primitives_preserve_original_interpretation(self):
        self.assertEqual(tag_tokens(' 光伏、光伏、、电力 '),['光伏','电力'])
        ret=np.array([.1,.1,.05]);amount=np.array([1.,2.,3.]);up=np.array([True,False,True])
        got=tag_pool_metrics(ret,amount,up,10.,4,.01)
        self.assertEqual(got,dict(share=float(amount.sum()/10.),diffusion=float(np.mean(ret>0)),
            concentration=float(up.sum()/4),relative=float(ret.mean()-.01)))
        best,recognized=recognized_members(np.array([0,1,2]),ret,amount,['SH600001','SH600002','SH600003'],{0:'09:30:00',2:'09:25:00'})
        self.assertEqual((best,recognized),(1,[1,2]))

    def packet(self):return json.loads((OUT/'2026-11-06.json').read_text('utf8'))

    def test_actual_packet_is_kpl_deduplicated_and_observation_only(self):
        p=self.packet();self.assertEqual(p['kind'],KIND)
        c=p['candidates'];self.assertEqual(len(c),len({r['symbol'] for r in c}))
        self.assertEqual(len(c),p['coverage']['deduplicated_leader_watch_stocks'])
        self.assertTrue(all(r['watch_only']==(not r['ready']) and r['eligible']==r['ready'] for r in c))
        self.assertTrue(all(t['sector_id'].startswith('observed-tag:') for t in p['mainline_facts']))
        selection=p['parameter_grid']['selected'];fit=json.loads(Path(selection['source']).read_text('utf8'))
        self.assertEqual(selection['parameter_id'],fit['selected_parameter_id']);self.assertTrue(p['parameter_grid']['applied'])
        self.assertEqual(p['coverage']['order_qualified_candidates'],sum(r['ready'] for r in c))
        mirror=json.loads((OUT/'proposals.json').read_text('utf8'))
        self.assertEqual(p,mirror)

    def test_reader_never_backdates_the_new_packet(self):
        p=self.packet();ready=max(aware(p['available_at']),file_time(OUT/'2026-11-06.json'))
        self.assertIsNone(read_packet(p['day'],ready-timedelta(microseconds=1)))
        self.assertIsNotNone(read_packet(p['day'],ready))
        self.assertGreaterEqual(ready,aware(p['source_cutoff']))
        for source in p['sources'].values():self.assertLessEqual(aware(source['available_at']),aware(p['source_cutoff']))

    def test_mixed_coverage_and_short_lived_signal_labels(self):
        p=self.packet();tail=p['coverage']['contiguous_reason_days']
        self.assertEqual(p['coverage']['missing_tag_session_dates'],[])
        self.assertEqual(p['coverage']['recent_tag_sessions'],77)
        self.assertEqual(p['coverage']['recent_provider_days'],{'KPL':2,'zt_ladder_EM_pool_THS_reasons':22,'zt_ladder_THS_extra':53})
        self.assertEqual(p['coverage']['kpl_priority_overlap_days'],['2026-11-05','2026-11-06'])
        self.assertTrue(all(r['membership_day'] in tail for r in p['stocks']))
        self.assertTrue(all(r['listing_age_sessions']<=5 and r['signal_label_usable']==(r['listing_age_sessions']<=2) for r in p['stocks']))
        active={r['symbol'] for r in p['stocks'] if r['signal_label_usable']}
        pools=[set(t['observed_members']) for t in p['mainline_facts']]
        self.assertTrue(set().union(*pools)<=active)
        self.assertEqual(sum(map(len,pools)),len(set().union(*pools)))
        self.assertGreater(p['coverage']['computable_scenario_pools'],0)
        self.assertTrue(all(not t['observed_members'] or set(t['observed_members'])<=set(r['symbol'] for r in p['stocks']) for t in p['mainline_facts']))

    def test_source_priority_tokens_and_real_archive_clock(self):
        k,m,e=({'provider':s} for s in ('KPL','main','extra'))
        self.assertIs(select_day(k,m,e),k);self.assertIs(select_day(None,m,e),m)
        self.assertEqual(reason_tokens('创新药+CRO+创新药'),['CRO','创新药'])
        root=Path(__file__).resolve().parents[1]/'data/sources/zt_ladder/extra_history/20261106T164443Z'
        self.assertEqual(extra_packets(root,aware('2026-11-06T23:59:59+08:00'),'2026-11-06'),{})
        p=self.packet()
        unknown=p['unpriced_tag_observations']
        self.assertTrue(all(r['daily_board_height'] is None for r in unknown))
        self.assertTrue(all(r['day']+'T15:00:00+08:00'==r['historical_effective_after_close'] for r in unknown))
        self.assertEqual(sum(r['provider']=='zt_ladder_THS_extra' for r in unknown),24)
        self.assertNotIn('premium',json.dumps(p,ensure_ascii=False))

    def test_shared_state_input_interpretation(self):
        old=dict(share=.1,diffusion=.5,concentration=.2,relative=.01)
        new=dict(share=.12,diffusion=.6,concentration=.3,relative=.02)
        got=tag_state_facts('2026-11-06','2026-11-05','tag',new,old,
            leader_return=-.03,leader_amount=20.,old_leader_amount=10.,leader_was_up=True,leader_is_up=False,pool_return=.04)
        for key in ('share_rising','diffusion_rising','limit_concentration_rising','relative_strength_rising','leading_relative_strength',
                    'leader_divergence','sector_intact','leader_structure_broken'):self.assertIs(got[key],True)
        self.assertIs(got['diffusion_reversing'],False);self.assertIsNone(got['strength_rising'])

    def test_observations_do_not_authorize_bridge_actions(self):
        p=self.packet()
        selection=p['parameter_grid']['selected'];parameters=Parameters(**selection['parameters'])
        rows=trader_candidates(p['candidates'],parameters,selected_parameter_id=selection['parameter_id'],mode='paper')
        self.assertEqual(sum(r['eligible'] and not r['watch_only'] for r in rows),p['coverage']['order_qualified_candidates'])
        self.assertEqual(len({r['symbol'] for r in p['proposals']}),len(p['proposals']))


if __name__=='__main__':unittest.main()
