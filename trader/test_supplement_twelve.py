from datetime import datetime
from copy import deepcopy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from trader import bellwether, environment_officer as env, named_screenplay, order_review, screenplay, stance_positions
from trader import test_screenplay
from trader.test_ledger23 import BOOK


DAY='2026-11-12'
def clock(t):return datetime.fromisoformat(DAY+'T'+t+':00+08:00')


class SupplementTwelve(TestCase):
    def test_first_open_with_peers_only_after_verified_seal(self):
        state={};watch=dict(day=DAY,heights={'A':4,'B':3,'C':3})
        def poll(t,a,b,ask=0):
            stamp=clock(t).isoformat()
            quotes=[dict(kind='quote',symbol=s,upper=10.,end_at=stamp,observed_at=stamp,price=p,
                         source='test-book',bid_price1=p,bid_quantity1=200,ask_quantity1=qty)
                    for s,p,qty in [('A',a,ask),('B',b,2)]]
            bellwether.observe(watch,state,quotes,clock(t))
        poll('09:31',10.,8.,5)
        poll('09:32',9.,8.,2)
        self.assertNotIn('event',state)
        poll('09:33',10.,8.5)
        poll('09:34',9.8,8.,2)
        first=state['event']
        self.assertEqual((first['height'],first['peers']['B']['status'],first['peers']['C']['status']),(5,'走弱','缺同时点行情'))
        poll('09:35',10.,8.2);poll('09:36',9.,8.,2)
        self.assertEqual(state['event']['opened']['stamp'],clock('09:34').isoformat())

    def test_event_revises_matched_plan_once_outside_fixed_checkpoints(self):
        h=test_screenplay.ScriptRuntime();h.setUp()
        try:
            h.install()
            with h.ledger.write() as db:
                state=h.ledger._get(db,BOOK);state['screenplay_plan']['narrative']='实际作者文本'
                state['screenplay_branch_state']['S1']=dict(matched=True,activated=True)
                h.ledger._save(db,state,'2024-01-03T10:01:00+08:00','TEST')
            at=datetime.fromisoformat('2024-01-03T10:04:00+08:00')
            event=dict(symbol='A',height=5,peers={'B':{'status':'走弱'}})
            def transport(root,identity,system,payload,**kw):
                if kw.get('prose'):
                    self.assertIn('模板23',payload);return '已核同梯队，原案继续。',{}
                return dict(updates=[],revision_reason='同步走弱，维持原案。'),{}
            original=named_screenplay.revise_market
            with patch.object(named_screenplay,'revise_market',side_effect=lambda *a:original(*a,invoke=transport)) as calls,patch.object(screenplay,'datetime',wraps=datetime) as now:
                now.now.return_value=at
                result=screenplay.revise(h.ledger,'2024-01-03',at,call=None,event=event)
                self.assertEqual(result['status'],'complete',result)
                self.assertTrue(screenplay.revise(h.ledger,'2024-01-03',at,call=None,event=event)['reused'])
                self.assertEqual(calls.call_count,1)
        finally:h.tearDown()

    def test_officer_receipt_and_calendar_horizons(self):
        days=[DAY,'2026-11-13','2026-11-16','2026-11-17','2026-11-18','2026-11-19']
        watch={'盯谁':'SH600001','判断':'核心能守住','改判条件':'收盘<=','价位':9,'改判后':'主线转弱'}
        opinion=dict(阶段理由='未知，数据未齐',指数与赚钱效应='同步向上',开放打法=['核心低吸'],转向条件='核心收盘低于9元',次日验证=watch,五日观察=watch)
        def model(root,identity,system,payload,**kwargs):
            self.assertEqual(kwargs['model_id'],'mimo-v2.6-pro')
            self.assertEqual(payload['观察股'],{'SH600001':10})
            return opinion,dict(input_bytes=named_screenplay.wire_bytes(system,payload),finished_at=clock('21:06').isoformat())
        with TemporaryDirectory() as d:
            root=Path(d)
            result=env.advise(root,dict(day=DAY,information_cutoff=clock('21:05').isoformat()),
                {'今日事实':{},'指数量能护盘银行':{},'前三题材':[{'front':[{'symbol':'SH600001','close':10}]}]},model)
            self.assertEqual(result['status'],'complete',result)
            for day,p in zip(days[1:],[10,10,8.9,9,10]):
                with gzip.open(root/(day+'T160000.json.gz'),'wt',encoding='utf8') as f:
                    json.dump(dict(session=True,day=day,observed_at=day+'T16:00:00+08:00',quotes={'SH600001':dict(volume=100,close=p)}),f)
            def review(day,t='18:00',orders=()):
                return env.reconcile(day,datetime.fromisoformat(day+'T'+t+':00+08:00'),days,root,orders,root)
            self.assertIn('缺收盘',review(days[1],'15:05')[0]['结论'])
            orders=[dict(order_id='B',side='buy',tactic='核心低吸',quantity=100,pnl=24)]
            one=review(days[1],orders=orders)[0]
            self.assertEqual(one['打法对账']['核心低吸']['逐单盈亏'],[('B',24)])
            self.assertFalse(review(days[4]))
            five=review(days[5])[0]
            self.assertEqual((five['尺度'],five['首次可证实改判日'],five['结论']),('五日观察',days[3],'主线转弱'))

    def test_event_can_add_a_future_guard_without_rearming_an_active_branch(self):
        plan=dict(id='p',scenarios=[dict(id='S1')])
        request=dict(branches=[dict(index=0,activated=True,candidates=['SZ000001'],monitors=[])],模板23={})
        guard=test_screenplay.clause()
        guard.update(at='10:07',until='10:30')
        body=dict(updates=[dict(index=0,invalidations=[guard])],revision_reason='核心失守停止追入')
        answer=screenplay.market_revision_answer(body,request,plan,'10:06')
        self.assertEqual((answer['market_changes'],answer['active_guards']),({},{'S1':[guard]}))
        with self.assertRaises(ValueError):screenplay.market_revision_answer(body,request,plan,'10:08')

    def test_two_orders_same_stock_do_not_offset_or_share_buy_reasons(self):
        orders=[dict(id=k,execute_day=DAY,symbol='A',screenplay_branch='S1',action='buy',status='expired',buy_reason=k) for k in ('early','late')]
        def trade(k,price):
            return dict(day=DAY,order_id=k,side='buy',symbol='A',quantity=100,notional=100*price,price=price,fee=1)
        marks={'A':dict(day=DAY,phase='close',price=10)}
        cost,missed=stance_positions.missed_buys({'S1'},orders,orders,[trade('late',12)],[trade('early',8),trade('late',12)],marks,DAY)
        self.assertEqual((cost,list(missed)),(199.,['early']))
        plan=dict(id='p',scenarios=[{'id':'S1'}],narrative='放弃单 S1 SH600003')
        state=dict(orders=orders,lots=[],screenplay_plan=plan)
        report=dict(day=DAY,matched=['S1'],missed_buys=missed,cowardice_cost=cost)
        order_review.attribute(state,report,[trade('late',12)],marks)
        self.assertEqual([(r['order_id'],r.get('pnl')) for r in report['order_review'][:2]],[('early',None),('late',-201.)])
        self.assertEqual(report['unpriced_cowardice_orders'],['p:S1:skip:0'])
        self.assertEqual(report['priced_cowardice_cost'],199.)
        self.assertIsNone(report['cowardice_cost'])

    def test_flat_without_a_reason_is_unpriced(self):
        plan=dict(id='p',scenarios=[dict(id='S1')],narrative='')
        report=dict(day=DAY,matched=[],recognition_assessment={'S1':'not_matched'},cowardice_cost=0.)
        state=dict(orders=[],lots=[],screenplay_plan=plan)
        order_review.attribute(state,report,[],{})
        self.assertEqual(report['unpriced_cowardice_orders'],['p:cash'])
        plan['narrative']='未匹配卡点｜判断出节点｜核心未过前高，S1未触发。'
        order_review.attribute(state,report,[],{})
        self.assertEqual(report['order_review'][0]['obstacle']['step'],1)

    def test_formation_supplement_survives_real_author_serialization(self):
        trader=Path(__file__).resolve().parent
        data={key:None for key in screenplay.KEYS}
        data.update({'隔夜外围':{},'指数量能护盘银行':{'turnover':{}},'持仓成本':{'positions':[]},
                     '前三题材':[],'打法反馈':{},'条件模板':{'templates':[]}})
        source=(trader/'带教/剧本形成法.md').read_text('utf8')
        original=screenplay.formation_page(source,'2026-11-11')
        data['形成法一页版']=screenplay.formation_page(source,DAY)
        field=named_screenplay.production_payload(data,{})['形成法一页版']
        self.assertTrue(field.startswith(original))
        for n in range(21,25):self.assertIn(f'| {n} |',field)
        self.assertIn('现象 → 推测 → 验证',field)

    def test_sale_keeps_each_original_lot_and_short_thesis(self):
        from trader import ledger
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(':memory:')) as db:
            db.executescript(ledger.SCHEMA)
            state=dict(lots=[],cash=10000.,fees=0.,loss_streak=0,orders=[],portfolio_id=BOOK)
            quote=dict(source='test-book',observed_at=clock('10:04').isoformat())
            def fill(key,side,qty,price,day):
                order=dict(id=key,symbol='SZ000001',sleeve='trial',action=side,reason=key+'依据',
                    rules_version='test',decision_id='p',references=[])
                return ledger.Ledger._fill(None,db,state,order,side,qty,price,day,day+'T10:04:00+08:00',quote)
            for key,price in [('early',10),('late',12)]:fill(key,'buy',100,price,DAY)
            state['screenplay_start']=dict(lots=deepcopy(state['lots']),marks={'SZ000001':dict(phase='close',price=11)})
            sale=fill('exit','sell',150,13,'2026-11-13')
            self.assertEqual([(r['order_id'],r['quantity'],r['buy_reason']) for r in sale['sold_lots']],
                             [('early',100,'early依据'),('late',50,'late依据')])
            rows=order_review.positions_at_close(state,[sale],{'SZ000001':dict(day='2026-11-13',phase='close',price=12)},'2026-11-13')
            self.assertEqual([(r['order_id'],r['remaining_quantity'],r['holding_cycle']) for r in rows],[('early',0,'短线'),('late',50,'短线')])
            self.assertAlmostEqual(sum(r['day_pnl'] for r in rows),350-sale['fee'],places=2)
            with self.assertRaises(ValueError):order_review.short_cycle(dict(action='hold',reason='浮亏后转为中线'))
