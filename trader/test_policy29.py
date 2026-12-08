"""New-policy execution tests, using isolated books and explicit fixture quotes."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import copy
import json
import sqlite3
import tempfile
import unittest

from trader import decisions, policy29, rules
from trader.ledger import Ledger, execution_permissions
from trader.test_ledger23 import CAL, BOOK, action, quote


def context():
    names=['SZ000001','SH600000','SH600036','SZ000002']
    return dict(day='2024-01-02',policy_version=policy29.VERSION,questions=[],candidates=[],active_cards=[],
        account=dict(positions=[],lots=[]),restrictions=policy29.restrictions([]),materials={},
        universe=[dict(symbol=s,kind='stock',source_id='close:'+s,amount5_mean_yuan=1e9,execution_supported=True) for s in names],
        stock_liquidity={s:dict(amount5_mean_yuan=1e9) for s in names})


def stock(asset='SZ000001',sleeve='core',weight=.12,**extra):
    row=action(asset,sleeve,weight,entry_type='主升趋势',theme_id='金融',
        source_refs=['close:'+asset],deviation_reason='真实行情观察池中的自主机会',
        stop_loss='主线退潮退出',take_profit='分歧减半',waiting_for='等待开盘',**extra)
    row['references']=[]
    return row


class StockPolicy(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();folder=Path(self.temp.name);(folder/'lock').mkdir()
        self.ledger=Ledger(folder/'books.sqlite',CAL,mode='rehearsal',account_directory=folder/'lock')
        self.ledger.init(BOOK,'2024-01-02T15:30:00+08:00')
        self.context=context();self.permissions=execution_permissions(self.context)

    def tearDown(self):self.temp.cleanup()

    def queue(self,rows,identity='d1',at='2024-01-02T20:30:00+08:00'):
        return self.ledger.queue_decision(BOOK,identity,at,rows,policy29.VERSION,
            permissions=self.permissions,signal_day='2024-01-02')

    def test_stocks_across_sleeves_caps_costs_and_no_drawdown_pause(self):
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK);s.update(peak_equity=20e6,risk_latched=True,core_index_reduced=True)
            self.ledger._save(db,s,'2024-01-02T15:31:00+08:00','FIXTURE_DRAWDOWN')
        self.queue([stock(s,sl,.2) for s,sl in zip(['SZ000001','SH600000','SH600036','SZ000002'],['core','medium','short','trial'])])
        quotes={}
        for r in self.context['universe']:quotes.update(quote('2024-01-03',r['symbol']))
        out=self.ledger.settle_open('2024-01-03',quotes,'2024-01-03T10:00:00+08:00')
        self.assertEqual(len(out['trades']),4)
        s=out['portfolios'][BOOK]
        self.assertEqual(s['risk_limits']['total'],1.)
        self.assertAlmostEqual(s['risk_limits']['core'],1.)
        self.assertLessEqual(sum(p['market_value'] for p in s['positions'])/s['known_equity'],.30)
        self.assertTrue(all(p['market_value']/s['known_equity']<=.12 for p in s['positions']))
        for t in out['trades']:
            self.assertAlmostEqual(t['costs']['slippage'],round(t['notional']*.001,2))
            self.assertEqual(t['costs']['stamp_tax'],0.)
            self.assertEqual(t['fee'],round(sum(t['costs'].values()),2))
        before=copy.deepcopy(s)
        self.queue([action('SZ000001','core',0.,'sell')],'same-day-sell','2024-01-03T10:01:00+08:00')
        out=self.ledger.settle_open('2024-01-03',quotes,'2024-01-03T10:02:00+08:00')
        self.assertEqual(out['trades'],[])
        s=out['portfolios'][BOOK]
        for k in ('cash','fees','lots'):self.assertEqual(s[k],before[k])
        self.assertEqual(s['orders'][-1]['reason'],'T1_sellable_quantity_exceeded')

    def test_liquidity_capacity_and_unavailable_data(self):
        self.permissions['stock_liquidity']['SZ000001']['amount5_mean_yuan']=1e6
        self.permissions['stock_liquidity']['SH600000']['amount5_mean_yuan']=None
        self.queue([stock(),stock('SH600000')])
        out=self.ledger.settle_open('2024-01-03',{**quote('2024-01-03','SZ000001'),**quote('2024-01-03','SH600000')},'2024-01-03T10:00:00+08:00')
        self.assertEqual(len(out['trades']),1)
        self.assertLessEqual(out['trades'][0]['notional'],20000)

    def test_idle_cash_does_not_earn_money_etf_proxy_returns(self):
        from trader.ledger import packed,instant
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK);self.ledger._set_permissions(s,self.permissions)
            s['cash_basis']['2024-01-02']=s['cash']
            db.execute('INSERT INTO cash_rates VALUES(?,?)',('2024-01-02',packed(dict(date='2024-01-02',cash_return=.001,
                known_at='2024-01-03T08:00:00+08:00',cash_return_available_by_date='2024-01-03'))))
            before=s['cash']
            self.assertEqual(self.ledger._cash_open(db,s,'2024-01-03',instant('2024-01-03T09:30:00+08:00')),0.)
            self.assertEqual(s['cash'],before)

    def test_intraday_plan_never_fills_at_open(self):
        self.queue([stock(execution_window='14:50',condition='尾盘回踩后买入')])
        out=self.ledger.settle_open('2024-01-03',quote('2024-01-03','SZ000001'),'2024-01-03T10:00:00+08:00')
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'awaiting_intraday_engine_29_6')

    def test_opening_condition_is_not_silently_treated_as_market(self):
        self.queue([stock(condition='价格突破昨日高点才买')])
        out=self.ledger.settle_open('2024-01-03',quote('2024-01-03','SZ000001'),'2024-01-03T10:00:00+08:00')
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'awaiting_conditional_engine_29_6')

    def test_next_day_sell_reports_tax_and_original_deviation_pnl(self):
        self.queue([stock()])
        self.ledger.settle_open('2024-01-03',quote('2024-01-03','SZ000001'),'2024-01-03T10:00:00+08:00')
        self.ledger.queue_decision(BOOK,'exit','2024-01-03T20:00:00+08:00',[action('SZ000001','core',0.,'sell')],
            policy29.VERSION,permissions=self.permissions,signal_day='2024-01-03')
        out=self.ledger.settle_open('2024-01-04',quote('2024-01-04','SZ000001',price=11.),'2024-01-04T10:00:00+08:00')
        trade=out['trades'][0]
        self.assertAlmostEqual(trade['costs']['stamp_tax'],round(trade['notional']*.0005,2))
        self.assertAlmostEqual(trade['deviation_realized_pnl'],trade['pnl'])
        self.assertAlmostEqual(self.ledger.deviation_results(BOOK)['realized_pnl'],trade['pnl'])

    def test_visible_off_rule_stock_is_allowed_but_missing_basis_is_not(self):
        body=dict(actions=[stock()],diary=['一句','二句','三句'],yesterday_reflection='无旧预案。')
        result=decisions.validate(body,self.context)
        self.assertEqual(result['actions'][0]['entry_type'],'主升趋势')
        self.assertEqual(result['actions'][0]['exit_rules'],{})
        body['actions'][0]['source_refs']=['made-up-source']
        with self.assertRaisesRegex(ValueError,'来源'):decisions.validate(body,self.context)

    def test_revision_keeps_original_call_and_reuses_its_own_result(self):
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute(decisions.SCHEMA)
            old='{"untouched":true}'
            db.execute('INSERT INTO trader_model_calls(purpose,day,status,response_json) VALUES(?,?,?,?)',('daily',self.context['day'],'complete',old))
            calls=[];c=dict(self.context,revision='v2')
            from trader import screenplay
            c['screenplay_input']={k:None for k in screenplay.KEYS}
            front=c['universe'][:3]
            c['screenplay_input'].update({'持仓成本':dict(positions=[],monitors=['SZ000001']),'前三题材':[dict(name='测试',core=[],front=front)],
                '指数量能护盘银行':dict(turnover={}), '打法反馈':{},'条件模板':dict(templates=[])})
            def call(system,payload):
                calls.append(1)
                return dict(story=[dict(fact='合成事实',inference='未知')],bullish=['一','二'],bearish=['一','二'],stance='等待认法',revision_reason='初版',
                    scenarios=[dict(id=sid,probability=50,premise='测试前提',recognition=[dict(at='10:00',until='11:00',symbol='SZ000001',conditions=[dict(field='price',op=op,value=10)])],invalidations=[dict(at='10:00',until='11:00',symbol='SZ000001',conditions=[dict(field='price',op='lte',value=0)])],actions=[stock(r['symbol'],weight=.10) for r in front]) for sid,op in [('S1','gt'),('S2','lte')]],
                    holding_branches=[],unmatched=dict(plan='等待',buy_when='测试认法成立')),{}
            first=decisions.decide(db,c,dict(version=policy29.VERSION),call=call)
            again=decisions.decide(db,c,dict(version=policy29.VERSION),call=call)
            self.assertEqual(first['status'],'complete');self.assertTrue(again['reused']);self.assertEqual(len(calls),1)
            self.assertEqual(db.execute("SELECT response_json FROM trader_model_calls WHERE purpose='daily'").fetchone()[0],old)

    def test_revision_finish_queues_new_controls_once(self):
        from trader import run
        from trader.ledger import now,INDUSTRY_BOOK
        run.initialize(self.ledger,now())
        c=dict(self.context,day='2026-11-06',revision='v2',missing=[],industry_benchmark_actions=[])
        c['account']=self.ledger.update_permissions(BOOK,now().isoformat(),execution_permissions(c))
        answer=decisions.validate(dict(actions=[stock()],diary=['一句','二句','三句'],yesterday_reflection='旧版保留。'),c)
        answer.update(made_at=now().isoformat(),rules_version=policy29.VERSION)
        journal=Path(self.temp.name)/'journal/v2'
        first=run.finish(self.ledger,c,answer,dict(version=policy29.VERSION),journal)
        second=run.finish(self.ledger,c,answer,dict(version=policy29.VERSION),journal)
        self.assertTrue(first['daily_plan']['markdown'].endswith('2026-11-06-v2.md'))
        self.assertEqual(first['daily_plan'],second['daily_plan'])
        self.assertTrue(self.ledger.snapshot('benchmark-515080')['retired'])
        self.assertEqual(self.ledger.snapshot(INDUSTRY_BOOK)['orders'],[])
        with closing(sqlite3.connect(self.ledger.path)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM decisions').fetchone()[0],3)

    def test_approved_rule_starts_on_november_nine(self):
        with closing(sqlite3.connect(':memory:')) as db:
            first=rules.version(db,'2026-11-06')
            later=rules.version(db,'2026-11-09')
            self.assertNotEqual(first['version'],policy29.VERSION)
            self.assertEqual(later['version'],'screenplay-v2-20261109')
            self.assertEqual(later['effective_from'],'2026-11-09')
            self.assertIn('剧本必须有明确前提',later['body'])


if __name__=='__main__':unittest.main()
