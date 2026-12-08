"""Unattended failure paths use the real continuous ledger, without API calls."""
from pathlib import Path
from datetime import datetime
from tempfile import TemporaryDirectory
from copy import deepcopy
import json,unittest
from types import SimpleNamespace
from unittest.mock import patch
import training_account
from model_exam import ModelAccount
from model_eight_exam import EightAccount
from model_execution_stats import execution_summary
from test_model_exam import bundle,Input,Tape,call,TZ
from model_exam_input import restore_and_validate

class FixtureAccount(ModelAccount):
    unattended=True
    skip_session=EightAccount.skip_session
    def day_open(self,t):
        self.opened_session=t
        return super().day_open(t)
    def _record_close(self,t):
        review=super()._record_close(t)
        error=self.s.pop('exam_session_error',None)
        if error:review['session_error']=error
        path=self.out/'days'/f"{self.b['days'][t]}.json";row=json.loads(path.read_text('utf8'));row['review']=review
        if error:row['session_error']=error
        path.write_text(json.dumps(row),encoding='utf8');return review

class UnattendedTests(unittest.TestCase):
    def test_missing_flash_parameters_complete_and_pass_actual_restore(self):
        account=EightAccount.__new__(EightAccount);account.s=dict(lots=[],last_close_equity=1e7)
        symbols=['SZ000001','SZ000002'];registry={a:dict(name=a,close=10.,previous_close=10.,upper_limit=11.) for a in symbols}
        account.input=SimpleNamespace(fact_registry=registry,constants={})
        raw=dict(story=[dict(fact='fixture',inference='fixture')],bullish=['a','b'],bearish=['a','b'],stance='fixture',unmatched=dict(plan='fixture',buy_when='fixture'),revision_reason='fixture',holding_branches=[],scenarios=[dict(id='S'+str(i+1),probability=60 if i==0 else 40,premise='fixture',candidates=[a],recognition=[],invalidations=[],actions=[dict(symbol=a,action='buy',sleeve=None,entry_type=None,target_weight=None,theme_id=None,reason=None,exit_plan=None,validation=None,execution=dict(start=None,end=None,limit_price=None,basis=None))]) for i,a in enumerate(symbols)])
        text='S1（概率60%）\n动作：等可用信息。\nS2（概率40%）\n动作：等可用信息。'
        key=dict(assets={a:a for a in symbols},candidate_symbols=symbols,scales={a:1. for a in symbols},themes={})
        with patch('model_eight_exam.transform',side_effect=lambda raw,*args,**kw:raw):
            answer=account.compile_answer(raw,text,key,dict(题材=[],执行字段就绪=dict(市场计数=False)))
        self.assertEqual(account.conversion_checks(text,answer),([],[]))
        answer=restore_and_validate(answer,key,account.s,'2026-01-04T20:30:00+08:00',candidate_types=False,allow_uncompiled=True,story_limit=None,partial_conditions=True)
        self.assertTrue(all(len(b['actions'])>=1 for b in answer['scenarios']))
        self.assertEqual(answer['default_completion']['ratio'],1.)
    def run_failure(self,stage):
        original=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                b=bundle();root=Path(tmp);(root/'checks').mkdir()
                account=FixtureAccount(b,root,datetime.now(TZ),end='2024-01-03',call=call,input_factory=Input)
                if stage=='plan':
                    normal=account.plan
                    def fail_plan(s,day,**kw):
                        if day=='2024-01-02':raise TimeoutError('fixture API timeout')
                        return normal(s,day,**kw)
                    account.plan=fail_plan
                else:
                    normal=account.end_bar
                    def fail_after_fill(t,side,asset,row):
                        normal(t,side,asset,row)
                        if b['days'][t]=='2024-01-02' and account.trades:raise RuntimeError('fixture after first real fill')
                    account.end_bar=fail_after_fill
                try:account.run_exam(Tape(b))
                finally:
                    if account.cm is not None:account.cm.__exit__(None,None,None);account.cm=None
                self.assertEqual([r['day'] for r in account.equity],['2024-01-02','2024-01-03'])
                errors=[json.loads(line) for line in (root/'errors.jsonl').read_text('utf8').splitlines()]
                self.assertEqual(len(errors),1);self.assertEqual(errors[0]['day'],'2024-01-02')
                self.assertTrue(json.loads((root/'days/2024-01-02.json').read_text('utf8'))['session_error'])
                self.assertTrue(any(r['day']=='2024-01-03' for r in account.trades))
                if stage!='plan':
                    self.assertTrue(any(r['day']=='2024-01-02' for r in account.trades))
                    self.assertEqual(len(account.ledger.trades('trader-xuntian-v1')),len(account.trades))
        finally:training_account.BOOK=original
    def test_api_failure_skips_day_and_next_day_runs(self):self.run_failure('plan')
    def test_failure_after_fill_keeps_fill_and_same_book_continues(self):self.run_failure('fill')
    def test_resolved_default_price_counts_as_same_planned_contract(self):
        a=dict(symbol='SZ000001',sleeve='trial',action='buy',entry_type='尾盘买/低吸套利',target_weight=.05,execution=dict(start='14:45',end='14:50',limit_price=None,limit_price_ref=dict(field='price',at='14:45')))
        order=deepcopy(a);order.update(status='filled',screenplay_branch='S1',execute_day='2026-01-05');order['execution']['limit_price']=10.4
        stats=execution_summary(dict(scenarios=[dict(id='S1',actions=[a])]),[order])
        self.assertEqual((stats['planned_buys'],stats['triggered_buys'],stats['filled_buys']),(1,1,1))

if __name__=='__main__':unittest.main()
