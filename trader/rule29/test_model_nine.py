from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import json,unittest
from datetime import datetime
from unittest.mock import patch
import numpy as np
from model_exam_support import position_stage,staged_size
from model_nine_exam import NineAccount,stance_policy
from model_nine_comparison import cowardice,compare
from model_exam_input import restore_and_validate
from test_model_exam_support import StageTests,AT
from test_model_exam import bundle,Input,Tape,call,TZ
from model_exam import ModelAccount
import training_account

class RuntimeBold(NineAccount):
    def __init__(self,b,root):
        def fixture_call(*args,**kwargs):
            answer,record=call(*args,**kwargs);answer['risk_policy']=dict(version='v31-supp9',stance='中性',total=.5)
            for branch in answer['scenarios']:
                for a in branch['actions']:a[4]=.1
            return answer,record
        ModelAccount.__init__(self,b,root,datetime.now(TZ),end='2024-01-03',call=fixture_call,input_factory=Input)
    def plan(self,s,day,**kwargs):
        ModelAccount.plan(self,s,day,**kwargs);self.open();self.s['exam_risk_policy']=dict(version='v31-supp9',total=.5);self.flush(day+'T09:00:00+08:00')
    def before_session(self,t):pass
    def market_events(self,t,at):return []
    def market_points(self,t):return []
    def revision(self,t,at):pass
    def _record_close(self,t):return ModelAccount._record_close(self,t)

class BoldStages(StageTests):
    # Inherited tests continue to exercise the unchanged original policy.
    def test_bold_ten_twenty_core_forty_require_observed_evidence(self):
        self.s['exam_risk_policy']=dict(version='v31-supp9',total=1.)
        self.o.update(target_weight=.4,execute_day='2024-01-04')
        self.assertEqual(position_stage(self.s,self.o)[0],.2)
        self.s['marks']['SH600001']['price']=8
        self.assertEqual(position_stage(self.s,self.o)[0],.1)
        self.s['marks']['SH600001'].update(price=10,market_at=AT)
        core=[dict(day=d,known_at=d+'T15:00:00+08:00',core=True,state='主升') for d in ['2024-01-02','2024-01-03']]
        self.s['exam_core_evidence']={'SH600001':core}
        self.s['exam_script_confirmations']={'SH600001':[dict(day=r['day'],known_at=r['known_at']) for r in core]}
        self.assertEqual(position_stage(self.s,self.o)[0],.4)
    def test_bold_actual_size_obeys_stance_theme_and_same_liquidity(self):
        self.s.update(lots=[],marks={},cash=10000000,exam_risk_policy=dict(version='v31-supp9',total=.3))
        self.o.update(action='buy',target_weight=.1)
        q,reason=staged_size(self.ledger,self.s,self.o,10,'2024-01-04')
        self.assertIsNone(reason);self.assertGreater(q*10,990000);self.assertLessEqual(q*10,1000000)
        self.s['permissions']['stock_liquidity']['SH600001']['amount5_mean_yuan']=1000000
        q,_=staged_size(self.ledger,self.s,self.o,10,'2024-01-04');self.assertLessEqual(q*10,20000)
        self.s['lots']=[dict(symbol='SH600002',sleeve='short',quantity=300000,cost=3000000,buy_day='2024-01-02',origin=dict(theme_id='other'))]
        self.s['marks']={'SH600002':dict(price=10,known_at=AT)};self.s['cash']=7000000
        q,_=staged_size(self.ledger,self.s,self.o,10,'2024-01-04');self.assertEqual(q,0)

class BoldPlans(unittest.TestCase):
    def test_independent_progress_and_then_matched_twenty_day_checkpoints(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);original=root/'original';bold=root/'bold';out=root/'paired'
            days=[f'2026-01-{n:02}' for n in range(1,21)]
            b=dict(days=days,symbols=[],data=dict(close=np.empty((20,0)),factor=np.empty((20,0))))
            cost=dict(sessions=20,through=days[-1],cost=dict(CNY=1.25),unknown_usage_calls=0,performance=dict(benchmark_510300=.03))
            for folder in (original,bold):
                (folder/'days').mkdir(parents=True);(folder/'plans').mkdir()
                for day in days:
                    (folder/'days'/f'{day}.json').write_text(json.dumps(dict(equity=dict(equity=1e7,market_value=2e6),positions=[],orders=[],trades=[],matching_history=[],review={})),encoding='utf8')
                    (folder/'plans'/f'{day}.json').write_text(json.dumps(dict(answer=dict(scenarios=[]))),encoding='utf8')
            config=root/'comparison.json';config.write_text(json.dumps(dict(original=str(original),bold=str(bold),out=str(out))),encoding='utf8')
            (original/'20日调用成本.json').write_text(json.dumps(cost),encoding='utf8')
            with patch('model_nine_comparison.market_bundle',return_value=b),patch('builtins.print'):
                self.assertEqual(len(compare(config)),1)
                (bold/'20日调用成本.json').write_text(json.dumps(cost),encoding='utf8')
                self.assertEqual(len(compare(config)),2)
                self.assertEqual(compare(config),[])
            result=json.loads((out/'20日并排对照.json').read_text('utf8'))
            self.assertEqual(result['原版']['average_exposure'],.2)
            self.assertEqual(result['胆大版']['mimo_cny'],1.25)
    def test_ten_percent_survives_actual_restore_and_same_native_matcher(self):
        old=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                b=bundle();account=RuntimeBold(b,Path(tmp))
                try:account.run_exam(Tape(b),until='2024-01-02')
                finally:
                    if account.cm is not None:account.cm.__exit__(None,None,None);account.cm=None
                self.assertEqual(len(account.trades),3)
                self.assertTrue(all(t['price']==10.01 for t in account.trades))
                self.assertGreater(account.equity[-1]['market_value']/account.equity[-1]['equity'],.29)
        finally:training_account.BOOK=old
    def test_all_stance_caps_and_two_orders_per_conditional_branch(self):
        for stance,cap in [('谨慎',.3),('中性',.5),('偏多',.8),('强多',1.),('谨慎偏多',.5)]:
            self.assertEqual(stance_policy(stance)['total'],cap)
            obj=NineAccount.__new__(NineAccount);symbols=['SZ000001','SZ000002','SZ000003']
            raw=dict(stance=stance,scenarios=[dict(id='S1',probability=60,premise='fixture',candidates=symbols[:2],recognition=[],invalidations=[],actions=[]),dict(id='S2',probability=40,premise='fixture',candidates=symbols[:2],recognition=[],invalidations=[],actions=[])])
            result=obj.complete_orders(raw,{a:dict(previous_close=10.,upper_limit=11.) for a in symbols},1e7,set())
            self.assertTrue(all(len(b['actions'])>=2 for b in result['scenarios']))
            self.assertTrue(all(abs(a['target_weight']-.1)<1e-10 for b in result['scenarios'] for a in b['actions']))
            self.assertTrue(all(sum(a['target_weight'] for a in b['actions'])<=cap+1e-10 for b in result['scenarios']))
    def test_explicit_no_buy_branch_keeps_zero(self):
        obj=NineAccount.__new__(NineAccount)
        raw=dict(stance='谨慎',scenarios=[dict(id='S1',probability=100,premise='fixture',source_text='动作：不买。',candidates=['SZ000001'],recognition=[],invalidations=[],actions=[])])
        answer=obj.complete_orders(raw,dict(SZ000001=dict(previous_close=10.,upper_limit=11.)),1e7,set())
        self.assertEqual(answer['scenarios'][0]['actions'],[])
    def test_cowardice_requires_matched_not_invalid_and_does_not_double_count_stock(self):
        action=dict(symbol='SZ000001',action='buy',target_weight=.1,execution=dict(limit_price=10.))
        plan=dict(answer=dict(scenarios=[dict(id='S1',actions=[action]),dict(id='S2',actions=[deepcopy(action)])]))
        closed=dict(trades=[],positions=[],orders=[],matching_history=[dict(branch='S1'),dict(branch='S2')],review={})
        b=dict(days=['2026-01-05'],symbols=['SZ000001'],data=dict(close=np.array([[11.]]),factor=np.array([[1.]])))
        self.assertEqual(cowardice(plan,closed,b,0,1e7)['opportunity_yuan'],100000.)
        closed['review']['recognition']=[dict(branch='S1',invalid=True),dict(branch='S2',invalid=True)]
        self.assertEqual(cowardice(plan,closed,b,0,1e7)['opportunity_yuan'],0.)

if __name__=='__main__':unittest.main()
