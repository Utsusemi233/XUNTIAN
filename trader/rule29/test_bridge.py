"""Check the actual rule_trader accepts the new candidate contract, no DB."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from trader.rule29 import Parameters,BUY_TYPES
from trader.rule29.bridge import trader_candidates
from trader.rule_trader import propose_actions
from trader import policy29
from trader.conditions import normalize
from trader.rule29 import exit_intent


class ActualConsumer(unittest.TestCase):
    def test_new_stock_rule_reaches_existing_proposer(self):
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='synthetic_contract')
        c=dict(symbol='SH600000',buy_type=BUY_TYPES[2],sector_id='kpl-tag:机器人',
            mainline_state='主升',ready=True,entry_limit=10.,entry_evidence='synthetic_contract')
        candidates=trader_candidates([c],p,selected_parameter_id='p02',mode='paper',policy_version=policy29.VERSION)
        context=dict(policy_version=policy29.VERSION,candidates=candidates,
            account=dict(known_equity=10_000_000.,positions=[],lots=[]))
        actions=propose_actions(context)
        self.assertEqual(len(actions),1)
        self.assertEqual(actions[0]['entry_type'],'主升趋势')
        self.assertEqual(actions[0]['limit_price'],10.)
        self.assertEqual(actions[0]['theme_id'],'kpl-tag:机器人')
        self.assertNotIn('stop_loss_pct',actions[0]['exit_rules'])

    def test_selected_exit_parameters_reach_actual_condition_consumer(self):
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original p00 fixture',
            arbitrage_deadline='10:00',reversal_sessions=2)
        c=dict(symbol='SH600000',buy_type=BUY_TYPES[0],sector_id='dated-tag',mainline_state='分歧',ready=True,entry_limit=10.)
        rows=trader_candidates([c],p,selected_parameter_id='p00',mode='paper')
        actions=propose_actions(dict(policy_version=policy29.VERSION,candidates=rows,
            account=dict(known_equity=1e7,positions=[],lots=[])))
        order=normalize(actions[0]);actual=Parameters(**order['exit_conditions']['parameters'])
        self.assertEqual(actual.arbitrage_deadline,'10:00')
        self.assertEqual(actual.reversal_sessions,2)
        position=dict(buy_type=BUY_TYPES[0],entry_day='2021-01-04',quantity=100,sellable_quantity=100)
        event=dict(day='2021-01-05',timestamp='2021-01-05T10:00:00+08:00',holding_session=1,morning_rise=False,breakeven_limit=10.)
        self.assertEqual(exit_intent(position,event,actual)['status'],'sell_proposal')
        event['timestamp']='2021-01-05T09:59:00+08:00'
        self.assertEqual(exit_intent(position,event,actual)['status'],'wait')


if __name__=='__main__':unittest.main()
