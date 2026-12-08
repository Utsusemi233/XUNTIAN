"""Cash/inventory/consumer tests with small synthetic tapes, not new exams."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import (TrainingAccount,Parameters,available,reserved_state,
    breakeven_limit,iso,TZ,BOOK,policy29,_size,OriginalTrainingFees,write_report)
from trader.ledger import Ledger,FeeModel
from decimal import Decimal


def bundle():
    days=[d for d in pd.bdate_range('2020-12-21','2021-01-11').strftime('%Y-%m-%d') if d!='2021-01-01']+['2024-01-02']
    n=len(days);symbols=['SH600001','SH600002','SH600003']
    data={k:np.full((n,3),v,dtype=float) for k,v in dict(open=10,close=10,high=11,low=9.5,upper=11,lower=8,factor=1,amount=1e9).items()}
    for day,close in [('2021-01-05',11.),('2021-01-06',10.),('2021-01-07',9.1),('2021-01-08',9.2)]:data['close'][days.index(day),0]=close
    return dict(days=days,symbols=symbols,data=data,topics=['fixture'],volume_ratio=np.ones(n),
        state=np.full((4,n,1),2),theme_share=np.full((n,1),.2),corporate=dict(ex={},records={},events=[],ambiguous_symbols=set()))


class Tape:
    def __init__(self):self.audit=[]
    def read(self,symbol,t):
        b=bundle();day=b['days'][t]
        ranges={'2021-01-05':[(10.99,11,11),(10.98,11,11)],'2021-01-06':[(9.9,10.1,10),(9.9,10.1,10)],
            '2021-01-07':[(9,9.2,9.1),(9,9.2,9.1)],'2021-01-08':[(9,9.2,9.1),(9,9.2,9.2)],
            '2021-01-11':[(9,10.2,10.1),(9,10.2,10.1)]}
        rows=[]
        for minute,(low,high,close) in zip((31,32),ranges[day]):
            end=pd.Timestamp(iso(day,f'09:{minute}'))
            rows.append(dict(timestamp=end,bar_start=end-pd.Timedelta(minutes=1),open=close,low=low,high=high,close=close,
                input_valid=True,can_match=True,volume_native=20000.,volume_shares=2e6,interval_minutes=1))
        f=pd.DataFrame(rows);score=f.assign(volume_native=f.volume_shares)
        self.audit.append(dict(symbol=symbol,day=day,native_rows=len(f),status='synthetic_fixture'))
        return f,dict(buy=score.copy(),sell=score.copy())


class TrainingAccountTests(unittest.TestCase):
    def setUp(self):
        self.tmp=TemporaryDirectory();self.root=Path(self.tmp.name);self.b=bundle()
        self.p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original p00 fixture',reversal_sessions=2,arbitrage_deadline='10:00')
    def tearDown(self):self.tmp.cleanup()

    def test_last_exam_day_order_uses_next_calendar_date_without_future_bars(self):
        b=self.b;stop=b['days'].index('2021-01-08')+1
        b['execution_calendar']=b['days'][:stop+1];b['days']=b['days'][:stop]
        b['data']={k:v[:stop] for k,v in b['data'].items()}
        t=b['days'].index('2021-01-04')
        plan=dict(plan_id='last-day-board',card_id='board_relay',symbol='SH600001',tag='fixture',signal_day=b['days'][t],
            entry_day=b['days'][t+1],active_after=iso(b['days'][t+1],'09:15'),signal_index=t,entry_index=t+1,
            signal_mainline_state='主升',financial_pass=True,signal_label_usable=True,fixed_existing_exclusion=False,
            listing_age_at_signal=0,pooling=False,signal_high_raw=11.,signal_close_raw=10.,eligible_signal_close_plan=True)
        account=TrainingAccount(b,self.p,self.root,datetime.now(TZ));result=account.run([plan],Tape())
        self.assertEqual(result['end'],'2021-01-08')
        self.assertEqual(account.trades[-1]['day'],'2021-01-08')
        self.assertEqual(result['sell_fills'],1)

    def test_unexported_prefix_recovers_paid_dividend_without_changing_cash(self):
        b=self.b;t=b['days'].index('2021-01-04');record=t+1;ex=t+2
        event=dict(id=0,j=0,record=record,ex=ex,pay=ex,listing=ex,cash=.1,bonus=0.)
        b['corporate']=dict(records={record:[event]},ex={ex:[event]},events=[event],ambiguous_symbols=set())
        plan=dict(plan_id='dividend-board',card_id='board_relay',symbol='SH600001',tag='fixture',signal_day=b['days'][t],
            entry_day=b['days'][t+1],active_after=iso(b['days'][t+1],'09:15'),signal_index=t,entry_index=t+1,
            signal_mainline_state='主升',financial_pass=True,signal_label_usable=True,fixed_existing_exclusion=False,
            listing_age_at_signal=0,pooling=False,signal_high_raw=11.,signal_close_raw=10.,eligible_signal_close_plan=True)
        source=self.root/'original';source.mkdir()
        first=TrainingAccount(b,self.p,source,datetime.now(TZ));original=first.run([dict(plan)],Tape())
        (source/'orders.json').unlink()  # Model the pre-export interruption using the immutable DB.
        target=self.root/'resumed';target.mkdir();reader=Tape()
        resumed=TrainingAccount(b,self.p,target,datetime.now(TZ))
        resumed.reuse_prefix(source,'2021-01-07',[plan],reader)
        result=resumed.run([plan],reader)
        self.assertGreater(original['gross_dividend_claims'],0)
        self.assertEqual(result['gross_dividend_claims'],original['gross_dividend_claims'])
        self.assertAlmostEqual(result['terminal_equity'],original['terminal_equity'])
        self.assertEqual([r['equity'] for r in resumed.equity],[r['equity'] for r in first.equity])

    def test_parameter_change_keeps_existing_inventory_and_cash(self):
        b=self.b;t=b['days'].index('2021-01-04')
        plan=dict(plan_id='schedule-board',card_id='board_relay',symbol='SH600001',tag='fixture',signal_day=b['days'][t],
            entry_day=b['days'][t+1],active_after=iso(b['days'][t+1],'09:15'),signal_index=t,entry_index=t+1,
            signal_mainline_state='主升',financial_pass=True,signal_label_usable=True,fixed_existing_exclusion=False,
            listing_age_at_signal=0,pooling=False,signal_high_raw=11.,signal_close_raw=10.,eligible_signal_close_plan=True)
        second=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='original p01 fixture',
            reversal_sessions=2,arbitrage_deadline='10:30')
        def pick(day):return ('p00',self.p) if day<'2021-01-07' else ('p01',second)
        account=TrainingAccount(b,self.p,self.root,datetime.now(TZ))
        try:stats=account.run([plan],Tape(),parameters_by_day=pick)
        finally:
            if account.cm is not None:account.cm.__exit__(None,None,None)
        self.assertEqual([r['parameter_id'] for r in stats['parameter_schedule']],['p00','p01'])
        self.assertEqual(stats['parameter_schedule'][1]['from_day'],'2021-01-07')
        self.assertEqual((stats['buy_fills'],stats['sell_fills']),(1,1))
        before=next(r for r in account.equity if r['day']=='2021-01-06')
        after=next(r for r in account.equity if r['day']=='2021-01-07')
        self.assertEqual(before['cash'],after['cash'])
        self.assertEqual(next(r for r in account.positions if r['day']=='2021-01-06')['quantity'],
            next(r for r in account.positions if r['day']=='2021-01-07')['quantity'])

    def test_actual_consumers_pending_exit_and_continuous_account(self):
        b=self.b;t=b['days'].index('2021-01-04')
        plan=dict(plan_id='fixture-board',card_id='board_relay',symbol='SH600001',tag='fixture',signal_day=b['days'][t],
            entry_day=b['days'][t+1],active_after=iso(b['days'][t+1],'09:15'),signal_index=t,entry_index=t+1,
            signal_mainline_state='主升',financial_pass=True,signal_label_usable=True,fixed_existing_exclusion=False,
            listing_age_at_signal=0,pooling=False,signal_high_raw=11.,signal_close_raw=10.,eligible_signal_close_plan=True)
        account=TrainingAccount(b,self.p,self.root,datetime.now(TZ));stats=account.run([plan],Tape())
        self.assertEqual((stats['buy_fills'],stats['sell_fills']),(1,1))
        self.assertEqual(account.trades[0]['recorded_at'][:16],'2021-01-05T09:32')
        self.assertEqual(account.trades[1]['day'],'2021-01-08')
        self.assertTrue(any(o['execute_day']=='2021-01-07' and o['action']=='sell' and o['status']=='expired' and o['source_bars_attempted']==2 for o in account.orders))
        self.assertTrue(any(p['day']=='2021-01-07' and p['quantity']>0 for p in account.positions))
        self.assertEqual(stats['ending_positions'],[])
        self.assertLess(stats['net_return'],0)
        self.assertEqual(stats['T1_violations'],0)
        self.assertEqual(stats['price_or_clock_violations'],0)
        for name in ('production.enrich','bridge.trader_candidates','rule_trader.propose_actions','RevisionPolicy.entry_rows','RevisionPolicy.sell_decision','Ledger._fill'):
            self.assertGreater(stats['consumer_calls'][name],0)
        self.assertAlmostEqual(stats['fees'],sum(t['fee'] for t in account.trades))
        report=write_report(self.root)
        self.assertTrue(report['account_reconciliation']['trade_export_matches_actual_DB'])
        self.assertLess(abs(report['account_reconciliation']['cash_difference']),.001)

    def test_earlier_bar_reserves_cash_without_seeing_its_later_cross(self):
        ledger=Ledger(self.root/'reserve.sqlite',self.b['days'],mode='rehearsal',account_directory=self.root/'lock')
        ledger.init(BOOK,iso('2021-01-04','09:00'))
        with ledger.write() as db:s=ledger._get(db,BOOK)
        origin=dict(id='held',theme_id='other')
        s.update(cash=1.5e6,lots=[dict(symbol='SH600002',sleeve='short',quantity=850000,cost=8.5e6,buy_day='2021-01-04',origin=origin)],
            marks={'SH600002':dict(price=10)},permissions=dict(policy_version=policy29.VERSION,stock_liquidity={'SH600003':dict(amount5_mean_yuan=1e9)}))
        a=dict(symbol='SH600001',sleeve='short',theme_id='first',id='pending',action='buy')
        attempt=dict(side='buy',quantity=100000.,price=10.,fee=1310.,day='2021-01-05',order=a)
        next_order=dict(symbol='SH600003',sleeve='short',theme_id='second',action='buy',target_weight=.12,budget_equity=1e7)
        q_reserved,_=_size(ledger,reserved_state(s,{'pending':attempt}),next_order,10.,'2021-01-05')
        q_unreserved,_=_size(ledger,s,next_order,10.,'2021-01-05')
        self.assertLess(q_reserved,q_unreserved)
        self.assertLessEqual(q_reserved*10*1.00181,1.5e6-1e6-1310)
        self.assertEqual(s['cash'],1.5e6)

    def test_real_ledger_rejects_whole_T1_sell_before_any_mutation(self):
        ledger=Ledger(self.root/'t1.sqlite',self.b['days'],mode='rehearsal',account_directory=self.root/'lock')
        ledger.init(BOOK,iso('2021-01-04','09:00'))
        with ledger.write() as db:
            s=ledger._get(db,BOOK);s['lots']=[dict(symbol='SH600001',sleeve='short',quantity=100,cost=1000,buy_day=d,origin={'id':d}) for d in ['2021-01-04','2021-01-05']]
            order=dict(id='whole-sell',symbol='SH600001',sleeve='short')
            result=ledger._fill(db,s,order,'sell',200,10.,'2021-01-05',iso('2021-01-05','10:00'),{})
            self.assertIsNone(result);self.assertEqual(order['status'],'void')
            self.assertEqual(s['cash'],1e7);self.assertEqual(sum(l['quantity'] for l in s['lots']),200)

    def test_bonus_stock_cannot_sell_before_listing(self):
        lots=[dict(quantity=100,buy_day='2021-01-04'),dict(quantity=20,buy_day='2021-01-04',available_day='2021-01-08')]
        self.assertEqual(available(lots,'2021-01-05'),100)
        self.assertEqual(available(lots,'2021-01-08'),120)
        self.assertEqual(available(lots,'2021-01-04'),0)

    def test_breakeven_covers_both_buy_basis_and_actual_sell_cost(self):
        q=1000;basis=10013.1;day='2021-01-05';price=breakeven_limit([dict(quantity=q,cost=basis)],day)
        def net(p):return q*p-sum(OriginalTrainingFees().calculate(day,'SELL',p,Decimal(q)).values())-round(q*p*.001,2)
        self.assertGreaterEqual(net(price)+1e-8,basis)
        self.assertLess(net(price-.01),basis)

    def test_run_mixed_intervals_never_spends_a_later_sale_at_an_earlier_buy_start(self):
        b=bundle();days=b['days'];n=len(days);symbols=[f'SH{600001+i}' for i in range(10)]
        b.update(symbols=symbols,topics=[f'theme-{i}' for i in range(10)],theme_share=np.full((n,10),.05),state=np.full((4,n,10),2))
        b['data']={k:np.repeat(v[:,:1],10,axis=1) for k,v in b['data'].items()}
        D=b['data'];D['close'][:,:]=10.;D['upper'][:,:]=10.-1e-7;D['open'][:,:]=10.
        D['close'][days.index('2021-01-04'),0]=9.5
        D['close'][:,9]=4900.;D['close'][days.index('2020-12-31'),9]=5000.
        D['close'][days.index('2021-01-04'):,9]=4990.;D['open'][:,9]=4990.
        D['low'][:,9]=4900.;D['high'][:,9]=5000.;D['upper'][:,9]=5500.;D['lower'][:,9]=4000.
        plans=[]
        for i in range(10):
            signal='2020-12-31' if i<9 else '2021-01-04';entry='2021-01-04' if i<9 else '2021-01-05'
            plans.append(dict(plan_id=f'mixed-{i}',card_id='board_relay' if i<9 else 'divergence_dip',symbol=symbols[i],tag=b['topics'][i],
                signal_day=signal,entry_day=entry,active_after=iso(entry,'09:15'),signal_index=days.index(signal),entry_index=days.index(entry),
                signal_mainline_state='主升',financial_pass=True,signal_label_usable=True,fixed_existing_exclusion=False,
                signal_or_listing_height=1,listing_age_at_signal=0,pooling=False,signal_high_raw=10. if i<9 else 5000.,
                signal_close_raw=10. if i<9 else 4990.,eligible_signal_close_plan=True))
        class MixedTape:
            def __init__(self):self.audit=[]
            def read(self,symbol,t):
                day=days[t];i=symbols.index(symbol);rows=[]
                if day=='2021-01-04':spec=[('09:31',1,9.99,10.,10.),('09:32',1,9.98,10.,10.)]
                elif i==0:spec=[('09:34',1,9.49,9.51,9.5)]
                elif i==9:spec=[('09:35',5,4989.,4991.,4990.),('09:40',5,4989.,4991.,4990.)]
                else:spec=[('09:35',5,9.99,10.,10.)]
                for clock,interval,low,high,close in spec:
                    end=pd.Timestamp(iso(day,clock));rows.append(dict(timestamp=end,bar_start=end-pd.Timedelta(minutes=interval),
                        open=close,low=low,high=high,close=close,input_valid=True,can_match=True,volume_native=20000.,volume_shares=2e6,interval_minutes=interval))
                f=pd.DataFrame(rows);score=f.assign(volume_native=f.volume_shares)
                self.audit.append(dict(symbol=symbol,day=day,native_rows=len(f),status='synthetic_mixed_fixture'))
                return f,dict(buy=score.copy(),sell=score.copy())
        account=TrainingAccount(b,self.p,self.root,datetime.now(TZ));stats=account.run(plans,MixedTape())
        sale=next(t for t in account.trades if t['side']=='sell' and t['symbol']==symbols[0])
        buy=next(t for t in account.trades if t['side']=='buy' and t['symbol']==symbols[9])
        self.assertEqual(sale['recorded_at'][:16],'2021-01-05T09:34')
        self.assertEqual(buy['recorded_at'][:16],'2021-01-05T09:40')
        self.assertEqual(buy['quantity'],200)
        self.assertEqual(buy['bar_start'][:16],'2021-01-05T09:35')
        order=next(o for o in account.orders if o['id']==buy['order_id'])
        self.assertEqual(order['source_bars_attempted'],2)
        self.assertGreater(stats['failure_observations']['no_budget_or_lot'],0)
        self.assertTrue(all(r['cash']>=0 for r in account.equity))
        # The original, already-held board gets a fresh next-day decision.
        self.assertEqual(sale['reason'],'broken_board')

    def test_missing_previous_close_keeps_finite_pending_limit(self):
        b=self.b;t=b['days'].index('2021-01-04');b['data']['close'][b['days'].index('2021-01-07'),0]=np.nan
        plan=dict(plan_id='missing-close',card_id='board_relay',symbol='SH600001',tag='fixture',signal_day=b['days'][t],entry_day=b['days'][t+1],
            active_after=iso(b['days'][t+1],'09:15'),signal_index=t,entry_index=t+1,signal_mainline_state='主升',financial_pass=True,
            signal_label_usable=True,fixed_existing_exclusion=False,listing_age_at_signal=0,pooling=False,signal_high_raw=11.,signal_close_raw=10.,eligible_signal_close_plan=True)
        account=TrainingAccount(b,self.p,self.root,datetime.now(TZ));stats=account.run([plan],Tape())
        self.assertGreaterEqual(stats['missing_daily_price_observations'],2)
        self.assertEqual(next(t for t in account.trades if t['side']=='sell')['day'],'2021-01-11')
        self.assertTrue(all(np.isfinite(o['execution']['limit_price']) for o in account.orders))

    def test_saved_nan_band_shapes_wait_with_missing_limit_reason(self):
        # Symbols, dates and limits reproduce the frozen input failures. Bars
        # are synthetic crossing examples: missing bounds must still block.
        for symbol,day,limit in [('SH600320','2021-01-07',3.69),('SZ300505','2021-07-14',34.63)]:
            with self.subTest(symbol=symbol,day=day):
                b=dict(days=['2021-01-04',day,'2024-01-02'],symbols=[symbol],data=dict(
                    factor=np.ones((3,1)),upper=np.full((3,1),np.nan),lower=np.full((3,1),np.nan)))
                account=TrainingAccount(b,self.p,self.root/symbol,datetime.now(TZ));account.open()
                order=dict(id='nan-band-case',symbol=symbol,sleeve='short',action='sell',status='pending',
                    decided_at=iso(day,'09:15'),execution=dict(limit_price=limit,start='09:15',end='15:00'))
                account.s['orders'].append(order)
                start=pd.Timestamp(iso(day,'09:30'));end=start+pd.Timedelta(minutes=1)
                bar=dict(timestamp=end,bar_start=start,low=limit-.01,high=limit+.02,can_match=True,volume_native=1000.,interval_minutes=1)
                account.attempts[order['id']]=dict(order=order,order_id=order['id'],side='sell',quantity=100,
                    price=limit,fee=5.,day=day,bar=bar,start=start.isoformat())
                account.end_bar(1,'sell',symbol,bar,[])
                self.assertEqual(order['status'],'pending')
                self.assertEqual(order['last_wait_reason'],'missing_price_limit')
                self.assertEqual(account.s['cash'],1e7)
                self.assertEqual(account.s['lots'],[])
                self.assertEqual(account.db.execute('select count(*) from trades').fetchone()[0],0)
                self.assertEqual(account.calls['intraday.match_price'],0)
                account.flush(end.isoformat(),'SYNTHETIC_MISSING_BOUND_CHECK')


if __name__=='__main__':unittest.main()
