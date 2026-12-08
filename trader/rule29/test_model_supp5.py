import unittest
from datetime import datetime
from unittest.mock import Mock
from trader import screenplay,conditions
from model_prose_guards import t1_errors,feedback_errors


class SupplementFiveTests(unittest.TestCase):
    def setUp(self):
        self.at=datetime.fromisoformat('2026-01-05T10:00:00+08:00')
        self.members=[dict(symbol=s,conditions=[dict(field='price',op='gte',value=10)]) for s in ('SZ000001','SZ000002','SZ000003')]
        self.clause=dict(at='09:30',until='10:30',count_at_least=2,members=self.members)
    def observation(self,price,at='10:00'):
        return dict(end_at='2026-01-05T'+at+':00+08:00',facts=dict(price=price))

    def test_at_least_n_uses_proved_count_and_keeps_missing_members_unknown(self):
        screenplay._clauses([self.clause],{m['symbol'] for m in self.members},required=True)
        obs={'SZ000001':self.observation(11),'SZ000002':self.observation(12)}
        self.assertTrue(screenplay._matches([self.clause],obs,'2026-01-05',self.at))
        obs['SZ000002']=self.observation(9)
        self.assertIsNone(screenplay._matches([self.clause],obs,'2026-01-05',self.at))
        obs['SZ000003']=self.observation(8)
        self.assertFalse(screenplay._matches([self.clause],obs,'2026-01-05',self.at))

    def test_future_index_quote_cannot_match_or_enter_the_member_count(self):
        clause=dict(at='09:30',until='10:30',symbol='SH000300',conditions=[dict(field='gap_pct',op='gte',value=.01)])
        screenplay._clauses([clause],set(),required=True)
        obs={'SH000300':dict(end_at='2026-01-05T10:05:00+08:00',facts=dict(gap_pct=.02))}
        self.assertIsNone(screenplay._matches([clause],obs,'2026-01-05',self.at))
        obs['SH000300']['end_at']='2026-01-05T10:00:00+08:00'
        self.assertTrue(screenplay._matches([clause],obs,'2026-01-05',self.at))

    def test_market_count_scope_and_duplicate_members_are_validated(self):
        row=dict(at='09:30',until='10:30',symbol='$market',conditions=[dict(field='limit_up_count',op='gte',value=20)])
        screenplay._clauses([row],set(),required=True)
        self.clause['members'].append(self.members[0])
        with self.assertRaisesRegex(ValueError,'重复'):screenplay._clauses([self.clause],{m['symbol'] for m in self.members},required=True)
        row['symbol']='SZ000001'
        with self.assertRaisesRegex(ValueError,'市场计数'):screenplay._clauses([row],{'SZ000001'},required=True)

    def test_incomplete_market_counts_do_not_turn_missing_stocks_into_zero(self):
        facts=dict(limit_up_count=24,limit_count_missing=10)
        self.assertIsNone(conditions.compare(dict(field='limit_up_count',op='gte',value=30),facts))
        self.assertTrue(conditions.compare(dict(field='limit_up_count',op='gte',value=20),facts))
        self.assertFalse(conditions.compare(dict(field='limit_up_count',op='lte',value=20),facts))

    def test_manual_reference_does_not_disable_supported_group_recognition(self):
        from test_model_exam import bundle,Input,call
        from model_exam_input import restore_and_validate
        b=bundle();state=dict(cash=1e7,lots=[],marks={},claims={});i=Input(b,'fixture');payload,key=i.build(len(b['days'])-2,state,'2024-01-02',{})
        raw,_=call(None,'2024-01-02-night-0','fixture',payload)
        raw['scenarios'][0]['recognition']=[dict(at='09:31',until='15:00',count_at_least=1,members=[dict(symbol='ASSET_0001',conditions=[dict(field='price',op='gte',value=90)])])]
        raw['scenarios'][0]['invalidations']=[];raw['scenarios'][0]['manual_reference']=['盘口承接仅人工参考']
        answer=restore_and_validate(raw,key,state,'2024-01-01T21:05:00+08:00',partial_conditions=True)
        self.assertEqual(answer['scenarios'][0]['recognition'][0]['members'][0]['conditions'][0]['value'],9)
        self.assertTrue(answer['scenarios'][0]['actions'])

    def test_batch_matching_does_not_activate_from_old_same_minute_member_values(self):
        state=dict(orders=[],screenplay_plan=dict(id='x',day='2026-01-05',holding_branches=[],scenarios=[dict(id='S1',recognition=[self.clause],invalidations=[],actions=[])]))
        state['screenplay_observations']={'SZ000002':self.observation(12,'09:59')}
        events=[dict(symbol=s,day='2026-01-05',kind='minute',end_at=self.at.isoformat(),observed_at=self.at.isoformat(),source='fixture',price=p) for s,p in [('SZ000001',11),('SZ000002',9),('SZ000003',8)]]
        screenplay.observe(Mock(),state,events[-1],self.at,batch=events)
        self.assertFalse(state['screenplay_branch_state']['S1'].get('matched'))

    def test_new_buy_same_day_sale_is_rejected_but_next_day_and_old_inventory_are_allowed(self):
        self.assertTrue(t1_errors('买入后不及预期，当日了结。',dict(lots=[])))
        self.assertTrue(t1_errors('卖法：当日不封板则尾盘14:45减半。',dict(lots=[])))
        self.assertFalse(t1_errors('新买股票当日不卖，最早下一交易日卖出。',dict(lots=[])))
        self.assertFalse(t1_errors('01-07当日买入不可当日卖出。',dict(lots=[])))
        self.assertFalse(t1_errors('新仓不能在当日卖出。',dict(lots=[])))
        self.assertTrue(t1_errors('新仓可以当日卖出。',dict(lots=[])))
        self.assertFalse(t1_errors('买入后走坏，次日开盘卖出。',dict(lots=[])))
        self.assertFalse(t1_errors('仅卖昨日旧仓，当日尾盘减半；不卖新买仓。',dict(lots=[{}])))
        self.assertTrue(t1_errors('新仓走坏当天退出。',dict(lots=[])))
        self.assertFalse(t1_errors('当日只撤单不卖，走坏也最早下一交易日离场。',dict(lots=[])))
        self.assertTrue(t1_errors('甲股买5%试错，不及预期当日退出。',dict(lots=[dict(symbol='SZ000002')])))
        self.assertFalse(t1_errors('旧稿当日了结的表述错误，新买最早下一交易日卖。',dict(lots=[])))
        self.assertFalse(t1_errors('锋龙当日仅0.16亿成交，几乎一字，买不进也卖不动。',dict(lots=[])))
        self.assertTrue(t1_errors('甲股SZ000001，断板当日尾盘减半；旧仓乙股SZ000002另管。',dict(lots=[dict(symbol='SZ000002')])))
        self.assertFalse(t1_errors('乙股SZ000002旧仓，不及预期当日尾盘减半。',dict(lots=[dict(symbol='SZ000002')])))
        self.assertFalse(t1_errors('乙股SZ000002加仓，新买部分最早下一交易日卖，原底仓部分可当日卖。',dict(lots=[dict(symbol='SZ000002')])))
        self.assertTrue(t1_errors('乙股SZ000002加仓，新买部分当日卖，原底仓部分可当日卖。',dict(lots=[dict(symbol='SZ000002')])))

    def test_feedback_signs_cannot_be_reversed_by_the_conclusion(self):
        self.assertFalse(t1_errors('01-07当日只认信号、记账、撤单，不产生卖出动作。',dict(lots=[]),'2026-01-07'))
        self.assertFalse(t1_errors('断板信号当日只记录，01-08开盘/冲高了结（当日不可卖）。',dict(lots=[]),'2026-01-07'))
        self.assertFalse(t1_errors('不回封当日只记录，01-08了结。',dict(lots=[]),'2026-01-07'))
        self.assertTrue(t1_errors('断板信号当日只记录，01-07开盘/冲高了结。',dict(lots=[]),'2026-01-07'))
        self.assertTrue(t1_errors('当日先卖出，01-08再复盘。',dict(lots=[]),'2026-01-07'))
        positioning={'打法反馈':{'values':dict(yesterday_limit_premium=.057359)}}
        self.assertFalse(feedback_errors('若第二梯队无接力 → 全天 ≤5% 或空仓；同受T+1约束。',positioning))
        self.assertTrue(feedback_errors('反馈：接力收益-5%，全天≤5%仓位。',positioning))
        self.assertFalse(t1_errors('当日封住13.62至收盘→01-06断板即卖',dict(lots=[]),'2026-01-05'))
        self.assertFalse(t1_errors('旧仓（现无）本可当日卖。',dict(lots=[]),'2026-01-05'))
        self.assertFalse(t1_errors('当前无旧仓、不存在当日可卖。',dict(lots=[]),'2026-01-05'))
        self.assertTrue(t1_errors('当日封住13.62至收盘→01-05断板即卖',dict(lots=[]),'2026-01-05'))
        self.assertTrue(t1_errors('新买部分当日卖',dict(lots=[]),'2026-01-05'))
        rounded={'打法反馈':{'values':dict(tail_next_high_amplitude=.018147)}}
        self.assertFalse(feedback_errors('打法反馈：尾盘次日冲高1.8%，是冲高机会。',rounded))
        self.assertTrue(feedback_errors('打法反馈：尾盘次日冲高1.9%。',rounded))
        self.assertTrue(feedback_errors('打法反馈：尾盘次日冲高-1.8%。',rounded))
        payload={'打法反馈':{'values':dict(yesterday_limit_premium=.0136,first_board_next_premium=.0059,floor_rebound_t1_price_return=-.0179,tail_next_high_amplitude=.0207)}}
        self.assertTrue(feedback_errors('接力、打板、反核全亏。',payload))
        self.assertTrue(feedback_errors('除尾盘外所有打法次日收益为负。',payload))
        self.assertTrue(feedback_errors('全部赚钱。',payload))
        self.assertFalse(feedback_errors('首板次日+0.59%，反核为负，尾盘冲高是机会而非净收益。',payload))
        self.assertFalse(feedback_errors('昨日涨停溢价+1.36%（打板/接力口径）、首板次日溢价+0.59%。',payload))
        self.assertTrue(feedback_errors('昨日涨停溢价-1.36%（打板/接力口径）、首板次日溢价+0.59%。',payload))
        self.assertTrue(feedback_errors('首板次日-0.59%，反核次日+1.79%。',payload))
        self.assertFalse(feedback_errors('反核成功率80%，收益未知。',{'打法反馈':{'values':{'floor_rebound_t1_price_return':None}}}))
        self.assertFalse(feedback_errors('尾盘买5%仓位，次日冲高2%走。',payload))
        self.assertFalse(feedback_errors('并非全亏，首板溢价为正，反核为负。',payload))
        self.assertFalse(feedback_errors('看空：高位接力亏钱效应存在。',payload))
        payload['打法反馈']['values']['floor_rebound_success_rate']=0.
        self.assertFalse(feedback_errors('地板反核0%且T+1 −1.79%；地板反核0%成功率不接。',payload))
        self.assertTrue(feedback_errors('地板反核0%且T+1 +1.79%。',payload))


if __name__=='__main__':unittest.main()
