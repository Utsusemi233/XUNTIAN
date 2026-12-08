from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from .ledger import Ledger,execution_permissions
from .test_ledger23 import CAL,BOOK
from .test_policy29 import context
from .test_intraday import minute

class TOrders(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory();p=Path(self.temp.name)
        self.ledger=Ledger(p/'book.sqlite',CAL,mode='rehearsal',account_directory=p/'locks');self.ledger.init(BOOK,'2024-01-02T15:30:00+08:00')
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK);self.ledger._set_permissions(s,execution_permissions(context()))
            origin=dict(id='old',decision_id='old',rules_version='fixture',references=[],target_weight=.01,theme_id='金融',entry_type='主升趋势',exit_plan='按原买点')
            s['lots']=[dict(symbol='SZ000001',sleeve='core',quantity=1000.,cost=10000.,buy_day='2024-01-02',origin=origin)];s['cash']-=10000
            s['marks']['SZ000001']=dict(price=10,known_at='2024-01-02T15:30:00+08:00',day='2024-01-02',phase='close',source='test fixture')
            self.ledger._save(db,s,'2024-01-02T15:31:00+08:00','FIXTURE')
    def tearDown(self):self.temp.cleanup()
    def request(self,sequence='buy_sell',quantity=100):
        ex=lambda price:dict(type='limit',start='09:30',end='14:55',limit_price=price,when=[],basis='原生后续栏越一分钱')
        return dict(action='做T',symbol='SZ000001',sleeve='core',sequence=sequence,quantity=quantity,reason='旧仓日内回补测试',execution=dict(buy=ex(10),sell=ex(10.2)))
    def queue(self,request=None,identity='T1'):
        return self.ledger.queue_t(BOOK,identity,'2024-01-02T20:00:00+08:00','2024-01-03',request or self.request())
    def match(self,*events):return self.ledger.settle_intraday(list(events),max(e['end_at'] for e in events),replay=True,portfolio_id=BOOK)
    def test_buy_first_sells_old_stock_and_keeps_new_stock_locked(self):
        self.queue();first=self.match(minute());self.assertEqual(len(first['trades']),1)
        self.assertEqual(self.match(minute())['trades'],[])
        second=self.match(minute('2024-01-03T10:02:00+08:00',high=10.3,close=10.2))
        self.assertEqual(len(second['trades']),1);self.assertEqual(second['trades'][0]['sellable_before'],1000)
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK)
            self.assertEqual(s['t_plans']['T1']['status'],'completed');self.assertEqual(sum(l['quantity'] for l in s['lots']),1000)
            self.assertEqual(sum(l['quantity'] for l in s['lots'] if l['buy_day']=='2024-01-03'),100)
            self.assertGreater(s['fees'],0)
    def test_model_decision_action_reaches_the_same_two_leg_controller(self):
        request=self.request('sell_buy')
        self.ledger.queue_decision(BOOK,'model-T','2024-01-02T20:00:00+08:00',[request],'v31-supp7-next',
            signal_day='2024-01-02',execute_day='2024-01-03')
        self.match(minute(high=10.3,close=10.2));self.match(minute('2024-01-03T10:02:00+08:00'))
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK)
            self.assertEqual(s['t_plans']['model-T:T:0']['status'],'completed')
            self.assertEqual(len(s['t_plans']['model-T:T:0']['fills']),2)
    def test_sell_first_and_unfilled_second_leg_is_partial_not_completed(self):
        self.queue(self.request('sell_buy'));self.match(minute(high=10.3,close=10.2))
        clock=dict(symbol='SZ000001',day='2024-01-03',kind='clock',end_at='2024-01-03T15:00:00+08:00')
        self.match(clock)
        with self.ledger.write() as db:self.assertEqual(self.ledger._get(db,BOOK)['t_plans']['T1']['status'],'partial_expired')
    def test_new_inventory_and_duplicate_old_inventory_reservations_are_rejected(self):
        self.queue(self.request(quantity=800))
        with self.assertRaisesRegex(ValueError,'可卖仓'):self.queue(self.request(quantity=300),'T2')
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK);s['lots'][0]['buy_day']='2024-01-03';self.ledger._save(db,s,'2024-01-02T20:01:00+08:00','FIXTURE_NEW')
        with self.assertRaisesRegex(ValueError,'可卖仓'):self.ledger.queue_t(BOOK,'T3','2024-01-02T20:02:00+08:00','2024-01-03',self.request())
