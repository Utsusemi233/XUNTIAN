from datetime import datetime
from tempfile import TemporaryDirectory
from pathlib import Path
from types import SimpleNamespace
import json
import unittest

from trader import intraday, stance_positions as positions


class StancePositions(unittest.TestCase):
    def holding(self,point='13:30',price=11.):
        day='2026-11-10';symbol='SH601595'
        at=datetime.fromisoformat(day+'T'+point+':00+08:00')
        origin=dict(position_level=2,theme_id='AI应用',entry_type='主升趋势',references=[],execution={})
        branch=dict(id='S1',actions=[dict(symbol=symbol,action='buy')])
        plan=dict(id='test',day=day,scenarios=[branch],stance='谨慎偏多')
        positions.setup(plan,{'前三题材':[dict(core=[dict(symbol=symbol)])]})
        s=dict(portfolio_id='trader-xuntian-v1',screenplay_plan=plan,marks={symbol:dict(price=price)},
               lots=[dict(quantity=20000,cost=200000,sleeve='trial',symbol=symbol,origin=origin)],
               cash=800000,orders=[],screenplay_observations={symbol:dict(end_at=at.isoformat(),facts=dict(price=price))},
               screenplay_branch_state={'S1':dict(activated=True,validity_status='valid')},
               core_validation_days={symbol:{'2026-11-09':{},day:{}}},
               permissions=dict(stock_liquidity={symbol:dict(amount5_mean_yuan=1e9)}))
        ledger=SimpleNamespace(calendar=['2026-11-06','2026-11-09',day],
            _view=lambda book,_:dict(known_equity=book['cash']+sum(l['quantity']*book['marks'][l['symbol']]['price'] for l in book['lots'])))
        return ledger,s,at,symbol

    def test_core_needs_two_consecutive_sessions_and_live_profit(self):
        for reason in ('loss','expired','invalid','missing_day','stale_quote','qualified'):
            ledger,s,at,symbol=self.holding(price=9 if reason=='loss' else 11)
            if reason=='expired':at=at.replace(minute=31)
            if reason=='invalid':s['screenplay_branch_state']['S1']['invalid']=True
            if reason=='missing_day':s['core_validation_days'][symbol].pop('2026-11-09')
            if reason=='stale_quote':s['screenplay_observations'][symbol]['end_at']=at.replace(minute=29).isoformat()
            positions.checkpoint(ledger,s,at)
            if reason=='qualified':
                order,=s['orders']
                self.assertEqual((order['position_level'],order['target_weight']),(3,.30))
                self.assertIn('2026-11-09',order['position_basis'])
                positions.checkpoint(ledger,s,at)
                self.assertEqual(len(s['orders']),1)
            else:self.assertFalse(s['orders'],reason)

    def test_room_applies_to_whole_book_at_fill_not_just_ticket(self):
        ledger,s,at,symbol=self.holding()
        s['lots'].append(dict(symbol='SH600207',sleeve='trial',quantity=27000,cost=270000,origin=dict(theme_id='光伏')))
        s['marks']['SH600207']=dict(price=10.)
        s['cash']=510000
        order=dict(symbol=symbol,sleeve='trial',action='add',target_weight=.30,theme_id='AI应用')
        qty,reason=intraday._size(ledger,s,order,11.,at.date().isoformat())
        self.assertIsNone(reason)
        self.assertTrue(0<qty*11<=10000)
        s['cash']=490000
        self.assertEqual(intraday._size(ledger,s,order,11.,at.date().isoformat())[0],0)

    def test_five_sessions_preserve_missing_and_only_count_missed_shares(self):
        day='2026-11-13';days=['2026-11-09','2026-11-10','2026-11-11','2026-11-12',day]
        order=dict(id='C',execute_day=day,screenplay_branch='S2')
        trade=dict(order_id='C',side='buy',symbol='SH603381',quantity=100,notional=2000,fee=5)
        simulated=dict(trade,quantity=300,notional=6000,fee=15)
        marks={'SH603381':dict(day=day,phase='close',price=21)}
        cost,_=positions.missed_buys({'S2'},[order],[order],[trade],[simulated],marks,day)
        self.assertEqual(cost,190.)
        marks['SH603381']['price']=19.
        cost_loss,misses=positions.missed_buys({'S2'},[order],[order],[trade],[simulated],marks,day)
        self.assertEqual((cost_loss,misses['C']['prudence_benefit']),(0.,210.))
        with TemporaryDirectory() as folder:
            for prior in days[:3]:
                (Path(folder)/(prior+'-screenplay-reconciliation.json')).write_text(json.dumps(dict(cowardice_cost=10)),'utf8')
            self.assertIsNone(positions.cost_window(dict(cowardice_cost=cost),folder,days,day)['five_day_total'])
            (Path(folder)/(days[3]+'-screenplay-reconciliation.json')).write_text('{"cowardice_cost":0}','utf8')
            self.assertEqual(positions.cost_window(dict(cowardice_cost=cost),folder,days,day)['five_day_total'],220.)
