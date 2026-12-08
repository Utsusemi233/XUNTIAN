"""Changed decisions only: timed premises, real bridge and RevisionPolicy exits."""
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import sys
from tempfile import TemporaryDirectory
import unittest

import pandas as pd

sys.path[:0]=[str(Path(__file__).resolve().parent),str(Path(__file__).resolve().parents[2])]
from engine import Parameters,BUY_TYPES
from revised_exam import RevisionPolicy
from production import enrich
from trader.rule29.bridge import trader_candidates
from trader.rule_trader import propose_actions
from trader import policy29
from trader.conditions import normalize
from trader.ledger import Ledger,execution_permissions
from trader.intraday import _exit_orders
from test_training_account import bundle


class DatedSetupConsumers(unittest.TestCase):
    def setUp(self):
        self.p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original p00',arbitrage_deadline='10:00',reversal_sessions=2)
        self.policy=RevisionPolicy();self.b=bundle()

    def plan(self,card):
        return dict(card_id=card,symbol='SH600001',formed_at='2021-01-05T14:40:00+08:00',
            active_after='2021-01-05T14:40:00+08:00',valid_until='2021-01-05T15:00:00+08:00',entry_limit=11.,
            signal_mainline_state='分歧',source_evidence='explicit research premise; not a historical J call',context={})

    def observed(self,**values):
        return dict(symbol='SH600001',timestamp='2021-01-05T14:50:00+08:00',price=10.,upper=11.,prior_board_height=0,**values)

    def setup(self,plan,event=None):
        return self.policy.entry_rows(self.b,0,0,self.p,[plan],event=event or self.observed())[0]

    def consume(self,setup):
        day='2021-01-04';t=self.b['days'].index(day);data=self.b['data']
        frame=pd.DataFrame({k:data[k][t] for k in ('open','high','low','close','factor')},index=self.b['symbols'])
        frame['prev_close']=10.
        market=SimpleNamespace(days=self.b['days'],symbols=self.b['symbols'],data=data,_dates={d:i for i,d in enumerate(self.b['days'])})
        stock=dict(symbol='SH600001',selected_tag='fixture',signal_label_usable=True,
                   financial=dict(not_dragging=True),membership_day_daily_board_height=0)
        topic=dict(name='fixture',state='分歧',state_inputs=dict(previous_leader_symbol='SH600002'),
                   observed_subset_metrics=dict(share=.2),state_scenarios=[],directional_inputs=dict(share_rising=False))
        enrich([stock],[topic],market,frame,day,dict(parameters=asdict(self.p),parameter_id='p00'),
               dict(turnover_ratio60=1.),intraday_setups={stock['symbol']:setup})
        rows=trader_candidates([stock],self.p,selected_parameter_id='p00',mode='paper')
        actions=propose_actions(dict(policy_version=policy29.VERSION,candidates=rows,
                                    account=dict(known_equity=1e7,positions=[],lots=[])))
        return stock,[normalize(a) for a in actions if a['action'] in ('buy','add')]

    def test_tail_valid_window_retreat_and_original_deadline(self):
        plan=self.plan('ordinary_tail');plan['context']=dict(established_mainline=True,next_morning_repair_basis='J 8/6 semantic; explicit dated scenario')
        setup=self.setup(plan);stock,orders=self.consume(setup)
        self.assertTrue(stock['ready']);self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['execution']['start'],'14:40:00')
        self.assertEqual(orders[0]['exit_conditions']['morning_rise']['value'],0)
        event=self.observed();event['mainline_state']='退潮'
        self.assertFalse(self.setup(plan,event)['trigger_met'])
        event=self.observed();event['timestamp']='2021-01-05T15:01:00+08:00'
        self.assertFalse(self.setup(plan,event)['trigger_met'])
        p=dict(kind=0,buy=self.b['days'].index('2021-01-04'),quantity=100,sellable_quantity=100,selected_parameters=self.p)
        for clock,status in [('09:59','wait'),('10:00','sell_proposal')]:
            self.policy.sell_decision(self.b,p,0,0,0.,'hold',None,event=dict(day='2021-01-05',timestamp=f'2021-01-05T{clock}:00+08:00',holding_session=1,morning_rise=False,breakeven_limit=10.1))
            self.assertEqual(p['last_exit_intent']['status'],status)

    def test_ice_requires_early_statement_and_a_true_first_board(self):
        plan=self.plan('ice_repair_first_board')
        plan['context']=dict(ice_point_at='2021-01-04T14:00:00+08:00',statement_at='2021-01-05T09:35:00+08:00',
                             repair_at='2021-01-05T10:00:00+08:00',node_basis='explicit research node annotation')
        event=self.observed();event['price']=11.
        stock,orders=self.consume(self.setup(plan,event));self.assertTrue(stock['ready']);self.assertEqual(len(orders),1)
        self.assertEqual(orders[0]['entry_type'],'打板/接力')
        self.assertEqual(orders[0]['rule29_setup']['premise_basis']['statement_at'],'2021-01-05T09:35:00+08:00')
        late=deepcopy(plan);late['context']['statement_at']='2021-01-05T10:01:00+08:00'
        self.assertIn('ice_statement_before_repair',self.setup(late,event)['missing'])
        event['prior_board_height']=1
        self.assertIn('prior_session_not_a_board',self.setup(plan,event)['missing'])

    def test_tail_rotation_has_a_dated_source_and_a_distinct_target(self):
        plan=self.plan('ordinary_tail');plan['context']=dict(tail_premise='rotation_followthrough',
            rotation_source_at='2021-01-05T11:00:00+08:00',source_direction='source',target_direction='target',
            rotation_basis='J1094025868:7678255899076030844 semantic; explicit research example')
        event=self.observed();event['mainline_state']='启动'
        stock,orders=self.consume(self.setup(plan,event))
        self.assertTrue(stock['ready']);self.assertEqual(len(orders),1)
        plan['context']['target_direction']='source'
        self.assertIn('distinct_dated_rotation_target',self.setup(plan,event)['missing'])

    def test_midline_structural_predicate_reaches_actual_bridge_and_exit(self):
        plan=self.plan('midline_good_price')
        plan['context']=dict(good_price_basis='dated plan reference, no fixed MA or PE',long_trend_basis='dated structural floor',
                             long_trend_condition=dict(field='price',op='lt',value=9.5))
        stock,orders=self.consume(self.setup(plan));self.assertTrue(stock['ready'])
        details=orders[0]['exit_conditions'];self.assertEqual(details['long_trend_destroyed']['value'],9.5)
        self.assertIsNone(orders[0]['exit_rules']['close_below_field'])
        with TemporaryDirectory() as temporary:
            root=Path(temporary);ledger=Ledger(root/'test.sqlite',self.b['days'],mode='rehearsal',account_directory=root/'lock')
            ledger.init('trader-rule-v1','2021-01-04T09:00:00+08:00')
            body=ledger.queue_decision('trader-rule-v1','dated-midline','2021-01-05T14:50:00+08:00',orders,
                'condition-example',permissions=execution_permissions(dict(policy_version=policy29.VERSION),short_ready=True),
                signal_day='2021-01-04',execute_day='2021-01-05')
            self.assertNotIn('close_below_field',body['actions'][0]['exit_rules'])
            self.assertEqual(body['actions'][0]['exit_conditions']['long_trend_destroyed']['value'],9.5)
        p=dict(kind=4,buy=self.b['days'].index('2021-01-04'),quantity=100,sellable_quantity=100,
               selected_parameters=self.p,exit_conditions=details)
        event=dict(day='2021-01-05',timestamp='2021-01-05T10:00:00+08:00',holding_session=1,price=9.6)
        self.policy.sell_decision(self.b,p,0,0,0.,'hold',None,event=event)
        self.assertEqual(p['last_exit_intent']['status'],'wait')
        event['price']=9.4
        self.policy.sell_decision(self.b,p,0,0,0.,'hold',None,event=event)
        self.assertEqual(p['last_exit_intent']['reason'],'long_trend_destroyed')
        self.assertEqual(p['last_exit_intent']['limit'],9.4)
        p['buy']=self.b['days'].index('2021-01-05');p['sellable_quantity']=0
        self.policy.sell_decision(self.b,p,0,0,0.,'hold',None,event=event)
        self.assertEqual(p['last_exit_intent']['status'],'void_t_plus_one')

    def test_future_plan_or_missing_semantics_stays_a_watch(self):
        plan=self.plan('ordinary_tail');plan['formed_at']='2021-01-05T14:51:00+08:00'
        setup=self.setup(plan);stock,orders=self.consume(setup)
        self.assertFalse(stock['ready']);self.assertEqual(orders,[])
        self.assertIn('plan_known_before_observation',stock['missing'])
        event=self.observed();event['symbol']='SH600002'
        self.assertIn('observation_symbol_matches_plan',self.setup(plan,event)['missing'])
        plan=self.plan('ordinary_tail');plan['context']=dict(established_mainline=True,next_morning_repair_basis='dated scenario')
        plan.update(formed_at='2021-01-05T06:40:00+00:00',active_after='2021-01-05T06:40:00+00:00',valid_until='2021-01-05T07:00:00+00:00')
        self.assertEqual(self.setup(plan)['execution']['start'],'14:40:00')

    def test_shared_intraday_consumer_builds_explicit_quote_limits(self):
        for card,price,context,reason in [
            ('ordinary_tail',10.1,dict(established_mainline=True,next_morning_repair_basis='dated next-morning scenario'),'next_morning_rise'),
            ('midline_good_price',9.4,dict(good_price_basis='dated acceptable price',long_trend_basis='dated structure',
                long_trend_condition=dict(field='price',op='lt',value=9.5)),'long_trend_destroyed')]:
            plan=self.plan(card)
            for key in ('formed_at','active_after','valid_until'):plan[key]=plan[key].replace('2021-01-05','2021-01-04')
            plan['context']=context
            event=self.observed();event['timestamp']=event['timestamp'].replace('2021-01-05','2021-01-04')
            _,orders=self.consume(self.setup(plan,event));origin=dict(orders[0],id='prior-entry')
            state=dict(portfolio_id='trader-rule-v1',orders=[],lots=[dict(symbol=plan['symbol'],sleeve=origin['sleeve'],
                quantity=100,cost=1000.,buy_day='2021-01-04',origin=origin)])
            quote=dict(symbol=plan['symbol'],day='2021-01-05',kind='quote',price=price,
                end_at='2021-01-05T09:35:00+08:00')
            created=_exit_orders(SimpleNamespace(calendar=self.b['days']),state,quote,datetime.fromisoformat(quote['end_at']))
            self.assertEqual(len(created),1);self.assertEqual(created[0]['reason'],reason)
            self.assertEqual(created[0]['execution']['limit_price'],price)
            self.assertEqual(created[0]['status'],'pending')


if __name__=='__main__':unittest.main()
