from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from model_exam_support import ModelLedger,position_stage,staged_size


AT='2024-01-04T10:00:00+08:00'


class StageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();root=Path(self.tmp.name)
        self.ledger=ModelLedger(root/'book.sqlite',['2024-01-02','2024-01-03','2024-01-04','2024-01-05'],mode='rehearsal',account_directory=root/'locks')
        self.ledger.init('trader-xuntian-v1','2024-01-02T09:00:00+08:00')
        with self.ledger.write() as db:self.s=self.ledger._get(db,'trader-xuntian-v1')
        self.o=dict(symbol='SH600001',sleeve='short',action='add',target_weight=.15,theme_id='fixture',
            decided_at=AT,screenplay_branch='branch',validation=dict(basis='已观测匹配',known_at=AT))
        self.s.update(lots=[dict(symbol='SH600001',sleeve='short',quantity=50000,cost=450000,buy_day='2024-01-02',origin=dict(theme_id='fixture'))],
            cash=9500000,marks={'SH600001':dict(price=10,known_at=AT)},screenplay_branch_state={'branch':dict(matched=True)},
            permissions=dict(stock_liquidity={'SH600001':dict(amount5_mean_yuan=1e9)}))
    def tearDown(self):self.tmp.cleanup()

    def test_fifteen_requires_real_profit_and_earlier_observation(self):
        self.assertEqual(position_stage(self.s,self.o)[0],.15)
        self.s['marks']['SH600001']['price']=8
        self.assertEqual(position_stage(self.s,self.o)[0],0)
        self.s['marks']['SH600001'].update(price=10,known_at='2024-01-04T10:01:00+08:00')
        self.assertEqual(position_stage(self.s,self.o)[0],0)

    def test_thirty_requires_two_distinct_script_sessions_and_core_observations(self):
        self.o['target_weight']=.30
        core=[dict(day=d,known_at=d+'T15:00:00+08:00',core=True,state='主升') for d in ['2024-01-02','2024-01-03']]
        self.s['exam_core_evidence']={'SH600001':core}
        self.assertEqual(position_stage(self.s,self.o)[0],0)
        self.s['exam_script_confirmations']={'SH600001':[dict(day=r['day'],known_at=r['known_at']) for r in core]}
        self.assertEqual(position_stage(self.s,self.o)[0],.30)
        core[-1]['state']='分歧'
        self.assertEqual(position_stage(self.s,self.o)[0],0)

    def test_actual_sizing_obeys_five_percent_and_liquidity(self):
        self.s.update(lots=[],marks={},cash=10000000)
        self.o.update(action='buy',target_weight=.05)
        q,reason=staged_size(self.ledger,self.s,self.o,10,'2024-01-04')
        self.assertIsNone(reason);self.assertLessEqual(q*10,500000);self.assertGreater(q*10,490000)
        self.s['permissions']['stock_liquidity']['SH600001']['amount5_mean_yuan']=1000000
        q,reason=staged_size(self.ledger,self.s,self.o,10,'2024-01-04')
        self.assertLessEqual(q*10,20000)

    def test_unfilled_add_retains_its_original_observed_profit_proof(self):
        q,reason=staged_size(self.ledger,self.s,self.o,10,'2024-01-04')
        self.assertGreater(q,0);self.assertIsNone(reason)
        self.s['marks']['SH600001'].update(price=11,known_at='2024-01-04T10:02:00+08:00')
        self.assertEqual(position_stage(self.s,self.o)[0],.15)
        self.assertEqual(self.o['exam_position_proof']['known_at'],AT)


if __name__=='__main__':unittest.main()
