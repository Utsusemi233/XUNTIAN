"""Execution/accounting checks for #23; all books use temporary rehearsal stores."""
import copy
from pathlib import Path
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from trader.ledger import Ledger,PORTFOLIOS,exclusive,execution_permissions,now,stamp
from trader.rule_trader import propose_actions,benchmark_actions

BOOK='trader-xuntian-v1'
CAL=['2024-01-02','2024-01-03','2024-01-04','2024-01-05','2024-01-08','2024-01-09',
     '2026-11-05','2026-11-06','2026-11-09']
REF=[dict(qid='real-fixture-q',forecaster_id='baseline',prob=.5)]


def action(asset='SH510300',sleeve='core',weight=.5,kind='buy',**extra):
    return dict(symbol=asset,sleeve=sleeve,action=kind,target_weight=weight,reason='fixture decision',references=REF,**extra)


def quote(day,asset='SH510300',price=10.,phase='open',**extra):
    return {asset:dict(day=day,observed_at=day+('T09:25:01+08:00' if phase=='open' else 'T15:00:01+08:00'),
        **{phase:price},upper=20.,lower=1.,prev_close=10.,source='test fixture raw quote',**extra)}


class Execution(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        (self.root/'lock').mkdir()
        self.ledger=Ledger(self.root/'books.sqlite',CAL,mode='rehearsal',account_directory=self.root/'lock')
        self.ledger.init(BOOK,'2024-01-02T15:30:00+08:00')

    def tearDown(self):self.temp.cleanup()

    def queue(self,actions=None,day='2024-01-02',identity='d1',permissions=None):
        return self.ledger.queue_decision(BOOK,identity,day+'T20:30:00+08:00',actions or [action()],
            'rules-fixture-v1',permissions=permissions)

    def opening(self,day='2024-01-03',quotes=None,**kw):
        return self.ledger.settle_open(day,quotes if quotes is not None else quote(day),day+'T10:00:00+08:00',**kw)

    def close(self,day='2024-01-03',quotes=None,**kw):
        return self.ledger.mark_close(day,quotes if quotes is not None else quote(day,phase='close'),
            day+'T15:30:00+08:00',**kw)

    def test_t1_public_open_voids_whole_same_day_order_and_never_retries_it(self):
        self.queue();self.opening()
        before=self.ledger.snapshot(BOOK)
        self.ledger.queue_decision(BOOK,'intraday-sell','2024-01-03T10:01:00+08:00',
            [action(weight=0.,kind='sell')],'t1-fixture',signal_day='2024-01-02')
        out=self.ledger.settle_open('2024-01-03',quote('2024-01-03'),'2024-01-03T10:02:00+08:00')
        self.assertFalse(out['trades'])
        state=out['portfolios'][BOOK];order=next(o for o in state['orders'] if o['id']=='intraday-sell:0')
        self.assertEqual(order['status'],'void')
        self.assertEqual(order['reason'],'T1_sellable_quantity_exceeded')
        self.assertEqual(order['sellable_quantity'],0.)
        for key in ('cash','lots','fees'):self.assertEqual(state[key],before[key])
        self.opening('2024-01-04',quote('2024-01-04'))
        self.assertEqual(len(self.ledger.trades(BOOK)),1)
        self.queue([action(weight=0.,kind='sell')],day='2024-01-04',identity='fresh-next-day-sell')
        self.opening('2024-01-05',quote('2024-01-05'))
        self.assertEqual([t['side'] for t in self.ledger.trades(BOOK)],['buy','sell'])

    def test_t1_mixed_lots_reject_whole_order_before_inventory_mutation(self):
        for asset in ('SZ000001','SH510300'):
            with self.subTest(asset=asset),self.ledger.write() as db:
                s=self.ledger._get(db,BOOK)
                def order(identity):
                    return dict(action(asset,'trial',.01),id=asset+identity,
                        decision_id=identity,rules_version='t1-fixture',status='pending')
                for day,identity in [('2024-01-02','old'),('2024-01-03','new')]:
                    self.ledger._fill(db,s,order(identity),'buy',100,10.,day,
                        day+'T10:00:00+08:00',quote(day,asset)[asset])
                before=copy.deepcopy(s)
                rejected=order('oversell')
                trade=self.ledger._fill(db,s,rejected,'sell',200,10.,'2024-01-03',
                    '2024-01-03T10:01:00+08:00',quote('2024-01-03',asset)[asset])
                self.assertIsNone(trade)
                for key in ('cash','lots','fees','loss_streak'):self.assertEqual(s[key],before[key])
                self.assertEqual(rejected['requested_sell_quantity'],200)
                self.assertEqual(rejected['sellable_quantity'],100)
                self.assertEqual(rejected['status'],'void')
                valid=self.ledger._fill(db,s,order('sell-old'),'sell',100,10.,'2024-01-03',
                    '2024-01-03T10:02:00+08:00',quote('2024-01-03',asset)[asset])
                self.assertEqual(valid['sellable_before'],100)
                remaining=[l for l in s['lots'] if l['symbol']==asset]
                self.assertEqual([(l['buy_day'],l['quantity']) for l in remaining],[('2024-01-03',100)])
                self.ledger._save(db,s,'2024-01-03T10:02:00+08:00','OPEN')

    def test_one_shared_capital_parallel_controls_and_immutable_idempotence(self):
        for book in PORTFOLIOS:
            self.ledger.init(book,'2024-01-02T15:30:00+08:00')
            self.assertEqual(self.ledger.snapshot(book)['cash'],10_000_000)
        first=self.queue();self.assertEqual(first,self.queue())
        with self.assertRaises(ValueError):self.queue([action(weight=.4)])
        self.opening();a=self.ledger.snapshot(BOOK)
        self.opening();b=self.ledger.snapshot(BOOK)
        self.assertEqual(len(self.ledger.trades(BOOK)),1)
        self.assertEqual(a['cash'],b['cash'])
        self.assertAlmostEqual(b['known_equity'],10_000_000-b['fees'])
        intraday=self.ledger.snapshot(BOOK,'2024-01-03T10:00:00+08:00')
        self.assertEqual(intraday['positions'][0]['sellable'],0)
        self.assertGreater(self.ledger.snapshot(BOOK,'2024-01-04T08:00:00+08:00')['positions'][0]['sellable'],0)
        before=self.ledger.snapshot(BOOK,'2024-01-02T20:00:00+08:00')
        self.assertFalse(before['orders'])

    def test_uses_existing_exclusive_lock_and_future_open_never_fills(self):
        self.queue()
        with exclusive(self.root/'lock'):
            with self.assertRaises(FileExistsError):self.opening()
        with patch('trader.ledger.now',return_value=datetime.fromisoformat('2026-11-06T16:00:00+08:00')):
            out=self.ledger.settle_open('2026-11-09',quote('2026-11-09'),'2026-11-09T10:00:00+08:00')
        self.assertEqual(out['status'],'pending_future_open');self.assertFalse(self.ledger.trades(BOOK))

    def test_rehearsal_logical_time_and_non_qid_basis_are_preserved(self):
        a=action();a.update(references=[],pattern_id='visible-pattern',basis='pattern:visible-pattern')
        body=self.ledger.queue_decision(BOOK,'logical','2024-01-02T20:30:00+08:00',[a],'v1',
            input_ref=dict(mode='logical_rehearsal',model_made_at='2026-11-06T12:00:00+08:00'))
        self.assertEqual(body['decided_at'],'2024-01-02T20:30:00.000000+08:00')
        self.assertEqual(body['input_ref']['model_made_at'],'2026-11-06T12:00:00+08:00')
        self.opening();self.assertFalse(self.ledger.trades(BOOK)[0]['references'])
        cash=self.ledger.snapshot(BOOK)['cash'];count=len(self.ledger.trades(BOOK))
        self.opening('2024-01-04',quote('2024-01-04'))
        self.assertEqual(self.ledger.snapshot(BOOK)['cash'],cash)
        self.assertEqual(len(self.ledger.trades(BOOK)),count)

    def test_after_midnight_recovery_uses_signal_day_and_0900_deadline(self):
        body=self.ledger.queue_decision(BOOK,'recovered','2024-01-03T08:00:00+08:00',[action()],
            'v1',signal_day='2024-01-02')
        self.assertEqual(body['execute_day'],'2024-01-03')
        self.assertEqual(body['decided_at'],'2024-01-03T08:00:00.000000+08:00')
        paper=Ledger(self.root/'paper-deadline.sqlite',CAL,mode='paper')
        paper.init(BOOK,'2024-01-02T15:30:00+08:00')
        with self.assertRaisesRegex(ValueError,'Missed decision deadline'):
            paper.queue_decision(BOOK,'late','2024-01-03T09:00:00+08:00',[action()],
                'v1',signal_day='2024-01-02')
        self.opening();self.assertEqual(len(self.ledger.trades(BOOK)),1)

    def test_historical_rehearsal_preserves_actual_decision_and_receipt_clocks(self):
        made=now().isoformat()
        body=self.ledger.queue_decision(BOOK,'retrospective',made,[action()],
            'v1',signal_day='2024-01-02')
        self.assertEqual(body['execute_day'],'2024-01-03')
        self.assertEqual(body['decided_at'],stamp(made))
        q=quote('2024-01-03');observed=now().isoformat();q['SH510300']['observed_at']=observed
        self.ledger.settle_open('2024-01-03',q,now().isoformat())
        trade=self.ledger.trades(BOOK)[0]
        self.assertEqual(trade['day'],'2024-01-03')
        self.assertEqual(trade['observed_at'],stamp(observed))
        self.assertGreaterEqual(trade['recorded_at'],stamp(made))

    def test_four_sleeves_share_total_and_fee_aware_caps(self):
        candidates=[dict(symbol='SZ000001',pattern_id='short-1',sleeve='short',usable=True,env_cell='E1')]
        context=dict(candidates=candidates,environment_cell='E1',active_cards=[
            dict(card_id='C1',status='参与',symbols=['SH512000']),dict(card_id='C2',status='参与',symbols=['SH512880'])])
        actions=[action(weight=.9),action('SH512000','medium',.5,card_id='C1'),
            action('SH512880','medium',.5,card_id='C2'),action('SZ000001','short',.5,pattern_id='short-1'),
            action('SZ000002','trial',.5)]
        self.queue(actions,permissions=execution_permissions(context,short_ready=True))
        quotes={}
        for a in actions:quotes.update(quote('2024-01-03',a['symbol']))
        out=self.opening(quotes=quotes)['portfolios'][BOOK];nav=out['known_equity']
        self.assertGreaterEqual(out['cash'],0)
        self.assertLessEqual(sum(out['sleeve_values'].values()),nav+1e-6)
        for sl,cap in dict(core=.6,medium=.5,short=.2,trial=.05).items():
            self.assertLessEqual(out['sleeve_values'][sl]/nav,cap+1e-8)
        for p in out['positions']:
            if p['sleeve']=='short':self.assertLessEqual(p['market_value']/nav,.05+1e-8)

    def test_no_short_without_scores_medium_card_or_stock_core(self):
        self.queue([action('SZ000001','short',.05,pattern_id='s',usable=True,env_cell='E'),
            action('SH512000','medium',.2,card_id='missing'),action('SZ000002','core',.6)])
        quotes={}
        for a in ('SZ000001','SH512000','SZ000002'):quotes.update(quote('2024-01-03',a))
        self.opening(quotes=quotes)
        self.assertFalse(self.ledger.trades(BOOK))

    def test_theme_cap_and_goodprice_gate(self):
        cards=[dict(card_id='C',status='等好价格',symbols=['SH512000','SH512880'])]
        candidates=[dict(symbol=s,pattern_id='g',sleeve='medium',setup='goodprice') for s in cards[0]['symbols']]
        self.queue([action(s,'medium',.25,card_id='C',pattern_id='g') for s in cards[0]['symbols']],
            permissions=execution_permissions(dict(active_cards=cards,candidates=candidates)))
        quotes={}
        for s in cards[0]['symbols']:quotes.update(quote('2024-01-03',s))
        state=self.opening(quotes=quotes)['portfolios'][BOOK]
        self.assertLessEqual(state['sleeve_values']['medium']/state['known_equity'],.25+1e-8)

    def test_drawdown_threshold_latch_half_recovery_and_loss_grade(self):
        s=self.ledger.snapshot(BOOK);s.update(peak_equity=100.,loss_streak=4)
        s['permissions']['short_ready']=True
        self.assertEqual(self.ledger._limits(s,92.)['core'],.3)
        self.assertEqual(self.ledger._limits(s,92.)['trial'],.025)
        self.assertEqual(self.ledger._limits(s,92.)['short_single'],.025)
        self.ledger._risk_state(s,85.)
        self.assertTrue(s['risk_latched']);self.assertEqual(self.ledger._limits(s,90.)['medium'],0.)
        self.ledger._risk_state(s,80.);self.ledger._risk_state(s,89.)
        self.assertTrue(s['risk_latched']);self.ledger._risk_state(s,90.)
        self.assertFalse(s['risk_latched'])

    def test_gap_cap_poisoned_daily_fields_and_quote_visibility(self):
        self.queue([action(max_open_gap=.02)])
        q=quote('2024-01-03',price=10.3,high=-9.,low=-8.,close=-7.,volume=-1.)
        self.opening(quotes=q)
        self.assertFalse(self.ledger.trades(BOOK))
        self.assertEqual(self.ledger.snapshot(BOOK)['orders'][0]['reason'],'pattern_gap_cap')
        self.queue([action()],day='2024-01-03',identity='d2')
        q=quote('2024-01-04',high=-9.,low=-8.,close=-7.,volume=-1.)
        q['SH510300']['observed_at']='2024-01-04T10:01:00+08:00'
        self.opening('2024-01-04',q);self.assertFalse(self.ledger.trades(BOOK))
        q['SH510300']['observed_at']='2024-01-04T09:25:01+08:00'
        self.ledger.settle_open('2024-01-04',q,'2024-01-04T10:02:00+08:00')
        self.assertEqual(len(self.ledger.trades(BOOK)),1)

    def test_close_stop_next_open_cannot_be_cancelled_and_T1(self):
        self.queue([action('SZ000001','trial',.05,stop_loss_pct=-.05)])
        self.opening(quotes=quote('2024-01-03','SZ000001'))
        self.close(quotes=quote('2024-01-03','SZ000001',9.,'close'))
        self.assertEqual(len(self.ledger.trades(BOOK)),1)
        state=self.ledger.snapshot(BOOK);stop=[o for o in state['orders'] if o.get('mandatory')][0]
        self.assertEqual(stop['execute_day'],'2024-01-04')
        self.queue([action('SZ000001','trial',.05)],day='2024-01-03',identity='d2')
        self.opening('2024-01-04',quote('2024-01-04','SZ000001',8.))
        trades=self.ledger.trades(BOOK)
        self.assertEqual([t['side'] for t in trades],['buy','sell'])
        self.assertEqual(trades[-1]['price'],8.);self.assertFalse(self.ledger.snapshot(BOOK)['positions'])

    def test_pending_exit_survives_missing_open_and_delayed_close(self):
        self.queue([action('SZ000001','trial',.05,max_holding_sessions=1)])
        self.opening(quotes=quote('2024-01-03','SZ000001'));self.close(quotes=quote('2024-01-03','SZ000001',phase='close'))
        self.opening('2024-01-04',{});self.close('2024-01-04',{})
        pending=[o for o in self.ledger.snapshot(BOOK)['orders'] if o.get('mandatory') and o['status']=='pending']
        self.assertEqual(len(pending),1);self.assertEqual(pending[0]['execute_day'],'2024-01-05')
        self.opening('2024-01-05',quote('2024-01-05','SZ000001'))
        self.assertEqual(len(self.ledger.trades(BOOK)),2)

    def test_cash_posted_after_publication_uses_cash_after_retry_once(self):
        self.queue();self.opening(quotes={})
        self.ledger.settle_open('2024-01-03',quote('2024-01-03'),'2024-01-03T10:01:00+08:00')
        state=self.ledger.snapshot(BOOK);basis=state['cash']
        rate=dict(date='2024-01-03',cash_return=.001,cash_return_available_by_date='2024-01-04',known_at='2024-01-04T12:00:00+08:00')
        self.opening('2024-01-04',quote('2024-01-04'),cash_returns=[rate])
        self.assertEqual(self.ledger.snapshot(BOOK)['cash'],basis)
        self.opening('2024-01-05',quote('2024-01-05'),cash_returns=[rate])
        state=self.ledger.snapshot(BOOK);self.assertAlmostEqual(state['cash'],basis*1.001)
        self.opening('2024-01-05',quote('2024-01-05'),cash_returns=[rate])
        self.assertAlmostEqual(self.ledger.snapshot(BOOK)['cash'],basis*1.001)

    def test_dividend_receivable_payment_and_split_exactly_once(self):
        self.queue();self.opening();qty=self.ledger.snapshot(BOOK)['positions'][0]['quantity']
        div=dict(event_id='div1',symbol='SH510300',type='cash_dividend',known_at='2024-01-02T10:00:00+08:00',
            record_date='2024-01-03',ex_date='2024-01-04',payment_date='2024-01-05',cash_per_share=.1)
        self.close(corporate_actions=[div]);cash=self.ledger.snapshot(BOOK)['cash']
        self.opening('2024-01-04',quote('2024-01-04',price=9.9))
        self.assertAlmostEqual(self.ledger.snapshot(BOOK)['receivable'],qty*.1)
        self.close('2024-01-04',quote('2024-01-04',price=9.9,phase='close'))
        self.opening('2024-01-05',quote('2024-01-05',price=9.9))
        self.close('2024-01-05',quote('2024-01-05',price=9.9,phase='close'))
        self.assertAlmostEqual(self.ledger.snapshot(BOOK)['cash'],cash+qty*.1)
        split=dict(event_id='split1',symbol='SH510300',type='split',known_at='2024-01-05T16:00:00+08:00',effective_date='2024-01-08',ratio=2.)
        self.opening('2024-01-08',quote('2024-01-08',price=4.95),corporate_actions=[split])
        self.opening('2024-01-08',quote('2024-01-08',price=4.95),corporate_actions=[split])
        self.assertEqual(self.ledger.snapshot(BOOK)['positions'][0]['quantity'],qty*2)

    def test_passive_control_and_rule_selection_use_same_engine(self):
        book='benchmark-510300';self.ledger.init(book,'2024-01-02T15:30:00+08:00')
        self.ledger.queue_decision(book,'control','2024-01-02T20:30:00+08:00',benchmark_actions(book),'benchmark-v1')
        self.opening();state=self.ledger.snapshot(book)
        self.assertGreater(state['sleeve_values']['core']/state['known_equity'],.99)
        context=dict(account=self.ledger.snapshot(BOOK),environment_cell='E',active_cards=[],
            questions=[dict(qid='q',subject='SZ000001',probabilities={'baseline':.1})],
            candidates=[dict(symbol='SZ000001',pattern_id='B',sleeve='short',env_cell='E',usable=True),
                        dict(symbol='SZ000001',pattern_id='A',sleeve='short',env_cell='E',usable=True)])
        self.assertFalse(propose_actions(context))
        picked=propose_actions(context,short_ready=True)
        self.assertEqual(picked[0]['pattern_id'],'A');self.assertEqual(picked[0]['target_weight'],.05)
        context['questions'][0]['probabilities']['baseline']=.99
        self.assertEqual(propose_actions(context,short_ready=True)[0]['target_weight'],.05)

    def test_core_allocation_setup_reduces_existing_holding_without_qid(self):
        self.queue([action(weight=.6)]);self.opening()
        context=dict(account=self.ledger.snapshot(BOOK),environment_cell='E',active_cards=[],questions=[],
            candidates=[dict(symbol='SH510300',pattern_id='A-index-gate',sleeve='core',action='reduce',target_weight=.3),
                        dict(symbol='SH510300',pattern_id='B-allocation',sleeve='core',action='buy',target_weight=.6)])
        actions=propose_actions(context)
        self.assertEqual(len(actions),1);self.assertEqual(actions[0]['action'],'reduce')
        self.assertEqual(actions[0]['target_weight'],.3);self.assertEqual(actions[0]['references'],[])
        self.queue(actions,day='2024-01-03',identity='core-reduction')
        state=self.opening('2024-01-04',quote('2024-01-04'))['portfolios'][BOOK]
        self.assertEqual([t['side'] for t in self.ledger.trades(BOOK)],['buy','sell'])
        self.assertLessEqual(state['sleeve_values']['core']/state['known_equity'],.3)
        context['candidates']=[]
        self.assertEqual(propose_actions(context)[0]['action'],'hold')
        for kind in ('hold','sell'):
            context['candidates']=[dict(symbol='SH510300',pattern_id='index-gate',sleeve='core',action=kind,target_weight=.3)]
            actual=propose_actions(context)[0]
            self.assertEqual(actual['action'],kind)
            self.assertEqual(actual['target_weight'],0. if kind=='sell' else .3)
        context['candidates'][0]['eligible']=False
        self.assertEqual(propose_actions(context)[0]['action'],'hold')

    def test_rehearsal_historical_dividend_keeps_actual_source_receipt(self):
        self.queue();self.opening();qty=self.ledger.snapshot(BOOK)['positions'][0]['quantity']
        received=now().isoformat()
        div=dict(event_id='retrospective-dividend',symbol='SH510300',type='cash_dividend',known_at=received,
            record_date='2024-01-03',ex_date='2024-01-04',payment_date='2024-01-05',cash_per_share=.1)
        self.ledger.mark_close('2024-01-03',quote('2024-01-03',phase='close'),now().isoformat(),corporate_actions=[div])
        self.ledger.settle_open('2024-01-04',quote('2024-01-04',price=9.9),now().isoformat())
        self.assertAlmostEqual(self.ledger.snapshot(BOOK)['receivable'],qty*.1)
        with self.ledger.write() as db:
            import json
            actual=json.loads(db.execute('SELECT body FROM actions').fetchone()[0])
        self.assertEqual(actual['known_at'],received)

    def test_etf_tick_near_upper_and_lower_remains_tradable(self):
        self.queue()
        q=quote('2024-01-03',price=10.002,tick=.001);q['SH510300']['upper']=10.005
        self.opening(quotes=q)
        self.assertEqual([t['side'] for t in self.ledger.trades(BOOK)],['buy'])
        self.queue([action(weight=0.,kind='sell')],day='2024-01-03',identity='sell-near-limit')
        q=quote('2024-01-04',price=10.001,tick=.001);q['SH510300']['lower']=9.998
        self.opening('2024-01-04',q)
        self.assertEqual([t['side'] for t in self.ledger.trades(BOOK)],['buy','sell'])
        self.assertFalse(self.ledger.snapshot(BOOK)['positions'])

    def test_null_candidate_numeric_conditions_remain_unset(self):
        fields=dict(stop_loss_pct=None,take_profit_pct=None,max_holding_sessions=None,max_open_gap=None,gap_cap=None)
        candidate=dict(symbol='SH510300',sleeve='core',pattern_id='P',**fields)
        a=action(pattern_id='P',exit_rules={'stop_loss_pct':None},**fields)
        body=self.queue([a],permissions=execution_permissions(dict(candidates=[candidate])))
        for key in fields:self.assertNotIn(key,body['actions'][0])
        self.assertEqual(body['actions'][0]['exit_rules'],{})
        self.opening();self.assertEqual(len(self.ledger.trades(BOOK)),1)
        with self.assertRaisesRegex(ValueError,'Numeric exit_rules'):
            self.queue([action(exit_rules=['close below MA10'])],day='2024-01-03',identity='text-is-not-code')

    def test_abstract_targets_and_persistent_index_cap_cover_dividend_core(self):
        self.queue([action('SH515080',weight=.6)]);self.opening(quotes=quote('2024-01-03','SH515080'))
        context=dict(account=self.ledger.snapshot(BOOK),active_cards=[],questions=[],environment_cell='E',
            candidates=[dict(symbol='SH510300',sleeve='core',pattern_id='index-gates',role='allocation_overlay',
                action='reduce_core_cap',target_weight=.3)],index_context=dict(break_prior60=True,restore_ma20=False))
        actions=propose_actions(context)
        self.assertEqual(actions[0]['action'],'hold');self.assertEqual(actions[0]['symbol'],'SH515080')
        before=self.ledger.snapshot(BOOK)
        updated=self.ledger.update_permissions(BOOK,'2024-01-03T20:00:00+08:00',execution_permissions(context))
        self.assertEqual(updated['orders'],before['orders']);self.assertEqual(updated['last_decision'],before['last_decision'])
        self.assertEqual(updated['cash'],before['cash']);self.assertEqual(updated['risk_limits']['core'],.3)
        self.assertTrue(self.ledger.snapshot(BOOK)['core_index_reduced'])
        state=self.opening('2024-01-04',quote('2024-01-04','SH515080'))['portfolios'][BOOK]
        self.assertLessEqual(state['sleeve_values']['core']/state['known_equity'],.3)
        unknown=execution_permissions(dict(index_context=dict(break_prior60=None,restore_ma20=None)))
        self.queue([action('SH515080',weight=.3,kind='hold')],day='2024-01-04',identity='unknown-index',permissions=unknown)
        self.assertTrue(self.ledger.snapshot(BOOK)['core_index_reduced'])
        context.update(account=self.ledger.snapshot(BOOK),index_context=dict(break_prior60=False,restore_ma20=True))
        context['candidates'][0].update(action='restore_core_cap',target_weight=.6)
        actions=propose_actions(context)
        self.assertEqual(actions[0]['symbol'],'SH515080');self.assertEqual(actions[0]['action'],'add')
        self.queue(actions,day='2024-01-04',identity='index-restore',permissions=execution_permissions(context))
        self.assertFalse(self.ledger.snapshot(BOOK)['core_index_reduced'])
        self.assertEqual(self.ledger.snapshot(BOOK)['risk_limits']['core'],.6)
        context['candidates']=[dict(symbol='SH510300',sleeve='core',pattern_id='switch',role='allocation_switch',action='set_target',target_weight=.6)]
        switch=propose_actions(context)
        self.assertEqual({a['symbol']:a['action'] for a in switch},{'SH515080':'sell','SH510300':'buy'})
        context['candidates']=[dict(symbol='SH515080',sleeve='core',pattern_id='target',action='set_target',target_weight=.1)]
        self.assertEqual(propose_actions(context)[0]['action'],'reduce')
        benchmark=dict(state,portfolio_id='benchmark-515080',core_index_reduced=True)
        self.assertEqual(self.ledger._limits(benchmark,state['known_equity'])['core'],1.)

    def test_etf_exact_limits_block_and_missing_tick_retains_stock_default(self):
        self.queue()
        q=quote('2024-01-03',price=10.005,tick=.001);q['SH510300']['upper']=10.005
        self.opening(quotes=q)
        self.assertEqual(self.ledger.snapshot(BOOK)['orders'][0]['reason'],'opening_limit')
        self.queue([action(),action('SZ000001','trial',.05)],day='2024-01-03',identity='default-stock-tick')
        q=quote('2024-01-04',tick=.001);q.update(quote('2024-01-04','SZ000001',10.002))
        q['SZ000001']['upper']=10.005
        self.opening('2024-01-04',q)
        self.assertEqual(len(self.ledger.trades(BOOK)),1)
        self.assertEqual(self.ledger.trades(BOOK)[0]['symbol'],'SH510300')
        self.queue([action(weight=0.,kind='sell')],day='2024-01-04',identity='exact-lower-limit')
        q=quote('2024-01-05',tick=.001);q['SH510300']['lower']=10.
        self.opening('2024-01-05',q)
        order=self.ledger.snapshot(BOOK)['orders'][-1]
        self.assertEqual(order['status'],'pending');self.assertEqual(order['reason_pending'],'opening_lower_limit')
        self.assertEqual(len(self.ledger.trades(BOOK)),1)


if __name__=='__main__':unittest.main()
