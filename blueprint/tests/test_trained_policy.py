"""B30 contracts and actual cross-interpreter native consumer, no fitting."""
from copy import deepcopy
from pathlib import Path
import tempfile,unittest
from xuntian.trained_policy import action_request,state_problem,LAYOUT,FEATURE_NAMES,NativeClient

ROOT=Path('E:/XUNTIAN/workspace/private/research/blueprint-20261105/trained-policy')

class TrainedPolicyTests(unittest.TestCase):
    def state(self):
        return {'cutoff':'2027-01-01T16:00:00+08:00','observation_layout':LAYOUT,'observation_vector':[0.]*16,
                'features':{'names':FEATURE_NAMES,'missing_mask':{k:k=='event_score' for k in FEATURE_NAMES}},
                'classification':'SYNTHETIC_MECHANISM_ONLY'}
    def test_absolute_targets_are_not_legacy_increments(self):
        self.assertEqual(action_request(0),{'kind':'WAIT'})
        self.assertEqual(action_request(1),{'kind':'TARGET','target_quantity':0})
        self.assertEqual(action_request(2),{'kind':'TARGET','target_quantity':1000})
        for action in (-1,3,1.2,True):
            with self.assertRaises(ValueError):action_request(action)
    def test_weights_cannot_rewrite_older_frozen_research(self):
        state=self.state();state['cutoff']='2026-11-05T12:32:00+08:00'
        self.assertEqual(state_problem(state,{'weights_available_at':'2026-11-05T13:00:00+08:00'}),'weights_after_research_cutoff')
    def test_schema_unknown_and_nonpromotion_gate(self):
        descriptor={'weights_available_at':'2026-11-05T13:00:00+08:00'};state=self.state()
        self.assertIsNone(state_problem(state,descriptor))
        state['features']['missing_mask']['momentum_20']=True
        self.assertEqual(state_problem(state,descriptor),'required_market_feature_missing')
        state=self.state();state['observation_layout']=LAYOUT[:12]
        self.assertEqual(state_problem(state,descriptor),'observation_schema_not_trained_16_layout')
        state=self.state();state['classification']='REAL_RESEARCH'
        self.assertEqual(state_problem(state,descriptor),'candidate_not_promoted_for_real_execution')
    def test_actual_native_worker_preserves_masks_fees_tplus_and_holdout_boundary(self):
        with tempfile.TemporaryDirectory(prefix='B30-test-',dir=ROOT) as folder:
            if not Path(folder).resolve().is_relative_to(ROOT.resolve()):raise RuntimeError('bad test path')
            client=NativeClient('E:/Xuntian-Compute/paperlab-rqalpha642-20261023/Scripts/python.exe',
                Path(__file__).resolve().parents[1]/'scripts/trained_policy_native_worker.py',ROOT/'cases.json',Path(folder)/'worker.log')
            try:
                client.call('phase',value='train')
                with self.assertRaisesRegex(RuntimeError,'HOLDOUT_FORBIDDEN'):client.call('reset',case_id='H0')
                first=client.call('reset',case_id='T0')
                self.assertEqual(len(first['observation']),16)
                self.assertTrue(first['state']['features']['missing_mask']['event_score'])
                self.assertEqual(first['observation'][4],0.);self.assertEqual(first['observation'][9],1.)
                self.assertNotIn('execution',first['state'])
                buy=client.call('step',action=2);transition=buy['info']['transition']
                self.assertEqual(transition['intent']['target_quantity'],1000)
                self.assertEqual(transition['account_after']['engineVersion'],'6.4.2')
                self.assertEqual(transition['execution']['results'][0]['filled_quantity'],1000)
                self.assertGreater(transition['account_after']['execution_fees'],0.)
                self.assertAlmostEqual(buy['reward'],(transition['account_after']['totalValue']-transition['account_before']['totalValue'])*.0001)
                sell=client.call('step',action=1)['info']['transition']
                self.assertEqual(sell['account_after']['positions'],[])
                self.assertEqual(sell['execution']['results'][0]['filled_quantity'],1000)
            finally:client.close()
            self.assertEqual(client.process.returncode,0)

if __name__=='__main__':unittest.main()
