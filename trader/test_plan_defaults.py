import unittest
from copy import deepcopy
from datetime import datetime
from .plan_defaults import complete_plan
from . import conditions,screenplay_conditions

class Defaults(unittest.TestCase):
    def setUp(self):
        self.quotes={f'SZ00000{i}':dict(previous_close=10.,support=9.5,upper_limit=11.) for i in (1,2,3)}
        self.plan=dict(story=[dict(fact='原事实',inference='原推测')],scenarios=[dict(id=f'S{i}',probability=p,candidates=[f'SZ00000{i}'],recognition=[],invalidations=[],actions=[]) for i,p in ((1,60),(2,30),(3,10))])
    def test_six_fields_defaults_caps_and_original_story(self):
        before=deepcopy(self.plan);p=complete_plan(self.plan,quotes=self.quotes,equity=1e7,total_cap=.12)
        self.assertEqual(self.plan,before);self.assertEqual(p['story'],before['story'])
        actions=[b['actions'][0] for b in p['scenarios']]
        self.assertEqual([round(a['target_weight'],6) for a in actions],[.05,.05,.02])
        for a in actions:
            self.assertEqual(a['execution']['limit_price'],9.8)
            self.assertTrue(a['exit_plan']);self.assertEqual(a['default_completion']['label'],'默认补齐')
            conditions.normalize(a)
        self.assertLessEqual(p['default_completion']['nominal_weight'],.12)
    def test_same_stock_preserves_one_lot_in_every_branch_and_explicit_no_buy_is_zero(self):
        for b in self.plan['scenarios']:b['candidates']=['SZ000001']
        self.plan['scenarios'][2]['source_text']='动作：不买，保持空仓。'
        p=complete_plan(self.plan,quotes=self.quotes,equity=1e7,total_cap=.12)
        self.assertEqual(p['scenarios'][2]['actions'],[])
        self.assertTrue(all(b['actions'][0]['target_weight']>0 for b in p['scenarios'][:2]))
        self.assertLessEqual(sum(b['actions'][0]['target_weight'] for b in p['scenarios'][:2]),.05+1e-10)
    def test_unmatched_footer_does_not_cancel_matched_scenario(self):
        from .plan_defaults import no_buy
        self.assertFalse(no_buy(dict(source_text='订单1 SH600802｜10%\n未匹配卡点｜动作=撤销全部买单，空仓。')))
    def test_1445_price_is_not_visible_in_the_morning(self):
        self.plan['scenarios']=self.plan['scenarios'][:1]
        b=self.plan['scenarios'][0];b['actions']=[dict(symbol='SZ000001',action='buy',entry_type='尾盘买/低吸套利')]
        p=complete_plan(self.plan,quotes=self.quotes,equity=1e7);a=conditions.normalize(p['scenarios'][0]['actions'][0]);a['execute_day']='2026-11-09'
        at=datetime.fromisoformat('2026-11-09T10:00:00+08:00')
        self.assertFalse(conditions.resolve_limit(a,dict(end_at=at.isoformat(),close=10.),at))
        self.assertIsNone(a['execution']['limit_price'])
        at=datetime.fromisoformat('2026-11-09T14:45:00+08:00')
        self.assertTrue(conditions.resolve_limit(a,dict(end_at=at.isoformat(),close=10.4),at))
        self.assertEqual(a['execution']['limit_price'],10.4)
    def test_default_clock_rule_waits_for_real_time(self):
        rule=dict(at='09:30',until='14:50',clock_only=True)
        screenplay_conditions.validate([rule],set(),conditions.FIELDS,True)
        self.assertFalse(screenplay_conditions.match([rule],{},'2026-11-09',datetime.fromisoformat('2026-11-09T09:25:00+08:00')))
        self.assertTrue(screenplay_conditions.match([rule],{},'2026-11-09',datetime.fromisoformat('2026-11-09T09:31:00+08:00')))

if __name__=='__main__':unittest.main()
