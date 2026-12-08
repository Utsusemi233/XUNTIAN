from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import pandas as pd
from model_seven_next_exam import NextAccount
from model_exam import ModelAccount
from test_model_exam import bundle,Input,call
from training_account import TZ
from trader import screenplay
from model_real_checks import t_action_errors
from model_exam_input import restore_and_validate


class NextTests(unittest.TestCase):
    def request(self):
        leg=lambda side,price:dict(type='limit',start='10:00',end='14:50',limit_price=price,when=[],basis=side+'限价'+str(price)+'，10:00-14:50')
        return dict(symbol='SH600001',sleeve='core',action='做T',sequence='sell_buy',quantity=100,
            reason='已有可卖仓做价差',execution=dict(buy=leg('买',10.),sell=leg('卖',10.2)))
    def test_t_source_does_not_allow_the_transcriber_to_swap_prices(self):
        a=self.request();quote='SH600001做T，旧可卖1000股，本次100股，先卖后买；'+a['execution']['sell']['basis']+'；'+a['execution']['buy']['basis']
        self.assertFalse(t_action_errors(a,quote,quote))
        a['execution']['buy']['limit_price']=10.2
        self.assertTrue(t_action_errors(a,quote,quote))
    def test_model_restore_accepts_old_inventory_t_and_rejects_today_inventory(self):
        symbols=['SH600001','SH600002','SH600003'];condition=[dict(at='10:00',until='14:50',symbol=symbols[0],conditions=[dict(field='price',op='gt',value=9)])]
        branch=lambda actions:dict(recognition=deepcopy(condition),actions=actions)
        body=dict(story=[dict(fact='旧仓',inference='价差预案')],bullish=['甲','乙'],bearish=['甲','乙'],stance='条件决定',revision_reason='下一轮',
            scenarios=[dict(id='S1',probability=60,premise='强',candidates=symbols,recognition=deepcopy(condition),invalidations=[],actions=[]),dict(id='S2',probability=40,premise='弱',candidates=symbols,recognition=deepcopy(condition),invalidations=[],actions=[])],
            holding_branches=[dict(symbol=symbols[0],sleeve='core',expected=branch([self.request()]),better=branch([]),worse=branch([]))],unmatched=dict(plan='等',buy_when='认法'))
        state=dict(lots=[dict(symbol=symbols[0],sleeve='core',quantity=1000.,buy_day='2024-01-02',origin=dict(id='old'))])
        key=dict(assets={s:s for s in symbols},candidate_symbols=symbols,themes={},scales={s:1. for s in symbols},next_day='2024-01-03')
        result=restore_and_validate(body,key,state,'2024-01-02T21:05:00+08:00',candidate_types=False,partial_conditions=True)
        self.assertEqual(result['holding_branches'][0]['expected']['actions'][0]['action'],'做T')
        state['lots'][0]['buy_day']='2024-01-03'
        with self.assertRaisesRegex(ValueError,'可卖仓'):
            restore_and_validate(body,key,state,'2024-01-03T10:00:00+08:00',candidate_types=False,partial_conditions=True)
    def test_next_replay_uses_subsequent_bars_and_registers_locked_new_lots(self):
        with TemporaryDirectory() as folder:
            b=bundle();account=NextAccount.__new__(NextAccount)
            ModelAccount.__init__(account,b,Path(folder),datetime.now(TZ),start='2024-01-02',end='2024-01-03',call=call,input_factory=Input)
            account.market=SimpleNamespace(events=lambda t,at:[])
            account.session_context={'themes':{}}
            t=b['days'].index('2024-01-03');account.day_open(t)
            try:
                origin=dict(id='old',target_weight=.01,entry_type='分歧低吸',theme_id='fixture',exit_plan='原持仓卖法')
                account.s['lots']=[dict(symbol='SH600001',sleeve='core',quantity=1000.,cost=10000.,buy_day='2024-01-02',origin=origin)]
                account.s['cash']-=10000
                account.s['permissions']=account.permissions(t,[dict(symbol='SH600001')])
                account.s['training_positions']['old']=dict(kind=0,buy_index=t-1,signal_high_raw=10.02,gross_entry_raw=10.,exit_intent_reason='原持仓退出')
                plan=dict(scenarios=[dict(id='S1',probability=100,premise='旧仓价差',recognition=[dict(at='10:00',until='14:50',symbol='SH600001',conditions=[dict(field='price',op='gt',value=9)])],invalidations=[],actions=[self.request()])],holding_branches=[])
                screenplay.install_state(account.s,plan,'2024-01-03','2024-01-02T21:05:00+08:00','T-next',{})
                for minute in (1,2,3):
                    end=pd.Timestamp(f'2024-01-03T10:0{minute}:00+08:00');row=dict(bar_start=end-pd.Timedelta(minutes=1),open=10.,close=10.2 if minute<3 else 10.,high=10.3 if minute<3 else 10.02,low=9.98,
                        input_valid=True,can_match=True,volume_native=20000.,volume_shares=20000.,amount_yuan=200000.,interval_minutes=1)
                    account.observe(t,end.isoformat(),[('SH600001',row)])
                    self.assertEqual(len(account.trades),max(0,minute-1),[(p['status'],p.get('wait_reason')) for p in account.s.get('t_plans',{}).values()])
                parent=next(iter(account.s['t_plans'].values()));self.assertEqual(parent['status'],'completed')
                self.assertEqual(sum(l['quantity'] for l in account.s['lots']),1000)
                new=next(l for l in account.s['lots'] if l['buy_day']=='2024-01-03')
                self.assertIn(new['origin']['id'],account.s['training_positions'])
                self.assertEqual(account.trades[0]['sellable_before'],1000)
            finally:
                account.cm.__exit__(None,None,None);account.cm=None
