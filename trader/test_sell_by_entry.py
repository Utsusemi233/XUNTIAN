from datetime import datetime
from unittest import TestCase

from trader import conditions,entry_pricing,recognition,sell_by_entry as policy
from trader.screenplay_conditions import match
from trader.sell_reconciliation import exposure


DAY='2026-11-13'
SYMBOL='SH605255'


class ExitAndChase(TestCase):
    def test_weekend_t1_and_explicit_pressure_predicate(self):
        from trader import named_screenplay as named
        from trader.rule29.model_real_checks import prose_scenarios
        text=named.dated_exit_text('11-13 新买当日不可卖，11-16 可卖','2026-11-13')
        self.assertFalse(named.t1_errors(text))
        self.assertTrue(named.t1_errors(named.dated_exit_text('11-13 新买11-13卖出','2026-11-13')))
        scenarios=prose_scenarios('【五、S1（概率55%）修复】\n候选\n【六、S2（概率45%）防守】\n候选')
        self.assertEqual([r['probability'] for r in scenarios],[55,45])
        action=dict(entry_type='分歧低吸',exit_plan='支撑6.8不破持有；压力7.9处 session_high>=7.90 且 price<7.90 卖；主线退潮卖')
        policy.compile_buy(action,'')
        action['exit_plan']=action['exit_plan'].replace('session_high>=7.90 且 ','')
        with self.assertRaises(ValueError):policy.compile_buy(action,'')

    def test_flat_day_reports_zero_and_preserves_two_historical_samples(self):
        import json,sqlite3
        from contextlib import closing
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from trader.sell_reconciliation import daily_comparison,BOOK
        with TemporaryDirectory() as tmp:
            folder=Path(tmp);dbpath=folder/'book.db'
            with closing(sqlite3.connect(dbpath)) as db:
                db.execute('CREATE TABLE books (id,state)')
                db.execute('INSERT INTO books VALUES (?,?)',(BOOK,json.dumps(dict(screenplay_plan=dict(day=DAY),screenplay_start=dict(lots=[])))))
                db.commit()
            (folder/'2026-11-12-sell-review.json').write_text(json.dumps(dict(status='complete',sales=[dict(order_id='a'),dict(order_id='b')])))
            ledger=SimpleNamespace(path=dbpath);at=datetime.fromisoformat(DAY+'T15:01:00+08:00')
            first=daily_comparison(ledger,dict(day=DAY),folder,at)
            self.assertEqual(first,daily_comparison(ledger,dict(day=DAY),folder,at))
            self.assertEqual((first['difference'],first['samples'],first['review_due']),(0,2,False))

    def test_old_sell_rule_sends_author_back_for_rewrite_before_flash(self):
        from copy import deepcopy
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from trader import named_screenplay,screenplay
        from trader.test_named_screenplay import fixture
        ctx,data,body,text=fixture()
        data['今日事实']['execute_day']=DAY
        stages=[]
        def model(root,identity,system,request,**kwargs):
            stages.append(identity.rsplit('-named-',1)[-1])
            if kwargs.get('prose'):
                dirty='订单3 SH605255｜主升趋势｜次日10:30前不过67.11即卖'
                return (text+'\n'+dirty if len(stages)==1 else text),{}
            return deepcopy(body),{}
        with TemporaryDirectory() as tmp,patch.object(screenplay,'model_input',return_value={}):
            answer,_=named_screenplay.generate(ctx,data,Path(tmp),invoke=model)
        self.assertEqual(stages,['pro-0','pro-1','flash-1-0'])
        self.assertEqual(answer['narrative'],text)

    def test_only_board_entries_can_exit_on_the_1030_seal_check(self):
        gate=dict(at='09:31',until='10:30',symbol=SYMBOL,conditions=[dict(field='at_limit_up',op='eq',value=False)])
        h=dict(symbol=SYMBOL,expected={'actions':[]},better={'actions':[]},
               worse=dict(actions=[dict(action='sell')],recognition=[gate]))
        with self.assertRaisesRegex(ValueError,'不得提前'):policy.holding_checks(h,[dict(entry_type='打板/接力')])
        gate['at']='10:30'
        policy.holding_checks(h,[dict(entry_type='换手回封')])
        with self.assertRaisesRegex(ValueError,'仅适用'):policy.holding_checks(h,[dict(entry_type='中线好价格')])

    def test_same_words_have_different_consequences_by_entry_type(self):
        text='订单3 SH605255｜主升趋势｜原买点61.27｜次日10:30前不过67.11即卖、破59.17止损'
        self.assertTrue(policy.prose_errors(text,[]))
        self.assertFalse(policy.prose_errors(text.replace('主升趋势','打板/接力'),[]))
        action=dict(entry_type='分歧低吸',exit_plan='次日不封板就卖')
        with self.assertRaises(ValueError):policy.compile_buy(action,'')
        action['exit_plan']='支撑=MA5不破就拿；压力=67.11，实际触及压力后回落才卖；原前提失效卖出'
        policy.compile_buy(action,'')
        self.assertEqual(action['exit_levels'],dict(support='ma5',resistance=67.11))

    def test_holding_compiler_checks_each_or_arm_and_touch_can_precede_rejection(self):
        symbol=SYMBOL
        def gate(*p):return dict(at='09:30',until='15:00',symbol=symbol,conditions=list(p))
        support=gate(dict(field='price',op='lt',value=59.17))
        pressure=gate(dict(field='price',op='lt',value=67.11))
        h=dict(symbol=symbol,expected={'actions':[]},better={'actions':[]},
            worse=dict(actions=[dict(action='sell',reason='压力受阻卖')],recognition=[dict(any_of=[support,pressure])]))
        lots=[dict(entry_type='主升趋势',exit_levels={'support':59.17,'resistance':67.11})]
        with self.assertRaises(ValueError):policy.holding_checks(h,lots)
        pressure['conditions'].append(dict(field='session_high',op='gte',value=67.11))
        policy.holding_checks(h,lots)
        h['worse']['recognition']=[support,pressure]
        with self.assertRaisesRegex(ValueError,'两条卖法'):policy.holding_checks(h,lots)
        h['worse']['recognition']=[dict(any_of=[support,pressure])]
        obs=None
        for point,price,high,should_sell in [('09:31',62.,63.,False),('10:00',68.,68.,False),('10:01',66.,66.5,True)]:
            t=DAY+'T'+point+':00+08:00'
            event=dict(kind='minute',day=DAY,end_at=t,observed_at=t,close=price,bar_high=high,source='test')
            obs=recognition.observe(obs,event)
            self.assertEqual(match(h['worse']['recognition'],{symbol:obs},DAY,datetime.fromisoformat(t)),should_sell)

    def test_static_cap_yields_only_to_live_chase_and_keeps_premise_break(self):
        time=datetime.fromisoformat(DAY+'T09:31:06+08:00')
        cap={'field':'price','op':'gt','value':61.88}
        floor={'field':'price','op':'lt','value':59.17}
        own=dict(at='09:31',until='10:30',symbol=SYMBOL,conditions=[dict(cap,op='lte')])
        order=dict(symbol=SYMBOL,entry_type='主升趋势',action='buy',execute_day=DAY,reason='原买点61.27 超封顶即撤',
            screenplay_branch='S2',status='pending',execution=dict(type='limit',start='09:31',end='10:30',limit_price=61.88,
                gates=[own],when=[dict(cap,op='lte')],valid_when=[dict(cap,op='lte')],void_when=[cap,floor],basis='越过原买点'))
        plan=dict(position_policy={},scenarios=[dict(actions=[order])])
        entry_pricing.compile_plan(plan,execute_day=DAY)
        entry_pricing.compile_plan(plan,execute_day=DAY)
        self.assertEqual(order['original_buy_point'],61.27)
        facts=dict(price=62.29,upper_limit=67.11)
        state=dict(orders=[order],screenplay_branch_state={'S2':dict(activated=True,validity_status='valid')},
                   screenplay_observations={SYMBOL:dict(facts=facts,end_at=time.isoformat())})
        event=dict(symbol=SYMBOL,day=DAY,kind='minute',end_at=time.isoformat(),tick=.01,source='test')
        entry_pricing.trigger(state,[event],time)
        self.assertEqual((order['price_trigger']['reason'],order['limit_price']),('超预期追入',62.91))
        self.assertEqual(conditions.validity(order,{'price':58},state=state,at=time)[0],'void')
        self.assertEqual(conditions.validity(order,{'price':63},state=state,at=time)[0],'valid')

    def test_confirmed_rejection_exits_even_inside_the_normal_hold_range(self):
        from unittest.mock import Mock
        from trader import screenplay
        def clause(*checks):
            return [dict(at='09:31',until='15:00',symbol=SYMBOL,conditions=[
                dict(field=f,op=op,value=v) for f,op,v in checks])]
        sell=dict(action='sell',symbol=SYMBOL,sleeve='short',target_weight=0)
        h=dict(symbol=SYMBOL,sleeve='short',expected=dict(actions=[],recognition=clause(('price','gte',59.17))),
               better=dict(actions=[],recognition=clause(('price','gt',70))),
               worse=dict(actions=[sell],recognition=clause(('session_high','gte',67.11),('price','lt',67.11))))
        state=dict(screenplay_plan=dict(id='plan',day=DAY,holding_branches=[h]),orders=[],screenplay_log=[])
        ledger=Mock()
        ledger._view.return_value={'known_equity':100000.}
        for point,price,high in [('09:31',62.,63.),('10:00',68.,68.),('10:01',66.,66.5)]:
            t=DAY+'T'+point+':00+08:00'
            event=dict(symbol=SYMBOL,kind='minute',day=DAY,end_at=t,observed_at=t,close=price,bar_high=high,source='test')
            screenplay.observe(ledger,state,event,datetime.fromisoformat(t))
        self.assertEqual([(o['action'],o['decided_at'][11:16]) for o in state['orders']],[('sell','10:01')])

    def test_gap_strictly_over_thirty_points_in_either_direction(self):
        state=dict(screenplay_plan=dict(position_policy={'total':.8},stance='偏多',day=DAY),orders=[],
                   lots=[dict(symbol=SYMBOL,quantity=50)])
        r=dict(day=DAY,ending_equity=100.,closing_marks={SYMBOL:dict(price=1.)},matched=['S1'],order_review=[])
        self.assertIsNone(exposure(state,r))
        state['lots']=[]
        self.assertEqual(exposure(state,r)['gap_points'],80.)
        state['screenplay_plan']['position_policy']['total']=.1
        state['lots']=[dict(symbol=SYMBOL,quantity=75)]
        self.assertEqual(exposure(state,r)['gap_points'],-65.)
