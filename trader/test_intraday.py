"""Isolated #29-6 execution mechanics; synthetic quotes are not performance data."""
from datetime import datetime,timedelta
from pathlib import Path
from contextlib import closing
import copy
import json
import sqlite3
import tempfile
import unittest

from trader import conditions,policy29
from trader.ledger import Ledger,execution_permissions,now
from trader.test_ledger23 import CAL,BOOK,action
from trader.test_policy29 import context,stock


def minute(end='2024-01-03T10:01:00+08:00',symbol='SZ000001',**changes):
    at=datetime.fromisoformat(end)
    row=dict(symbol=symbol,day=at.date().isoformat(),kind='minute',start_at=(at-timedelta(minutes=1)).isoformat(),end_at=end,
        observed_at=end,source='explicit synthetic test fixture',price_basis='unadjusted',interval_minutes=1,
        can_match=True,open=10.,high=10.2,low=9.98,close=10.,volume_shares=500000,amount_yuan=5e6,
        upper=11.,lower=9.,tick=.01)
    row.update(changes);return row


def limit(price=10.,**extra):
    row=stock(weight=.01,execution=dict(type='limit',start='09:15',end='15:00',phase='any',limit_price=price,when=[]))
    row.update(extra);return row


class Intraday(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();folder=Path(self.temp.name);(folder/'lock').mkdir()
        self.ledger=Ledger(folder/'books.sqlite',CAL,mode='rehearsal',account_directory=folder/'lock')
        self.ledger.init(BOOK,'2024-01-02T15:30:00+08:00')
        self.permissions=execution_permissions(context())

    def tearDown(self):self.temp.cleanup()

    def queue(self,rows=None,at='2024-01-02T20:30:00+08:00',day='2024-01-03',identity='d1'):
        return self.ledger.queue_decision(BOOK,identity,at,rows or [limit()],policy29.VERSION,permissions=self.permissions,
            signal_day=at[:10],execute_day=day)

    def match(self,*events):
        return self.ledger.settle_intraday(list(events),max(e['end_at'] for e in events),replay=True)

    def test_one_tick_crossing_fills_at_limit_and_repeated_event_is_idempotent(self):
        self.queue()
        first=self.match(minute(low=9.995))
        self.assertEqual(first['trades'],[])
        self.assertEqual(first['portfolios'][BOOK]['orders'][0]['reason_pending'],'one_tick_not_crossed')
        event=minute('2024-01-03T10:02:00+08:00',low=9.99)
        out=self.match(event);self.assertEqual(len(out['trades']),1)
        self.assertEqual(out['trades'][0]['price'],10.)
        self.assertEqual(out['trades'][0]['costs']['slippage'],round(out['trades'][0]['notional']*.001,2))
        self.assertEqual(self.match(event)['trades'],[])

    def test_owner_default_1445_price_waits_then_fills_on_later_native_bar(self):
        row=limit();row['execution'].update(start='14:45',end='14:50',limit_price=None,limit_price_ref=dict(field='price',at='14:45'),basis='Owner补充八尾盘默认')
        self.queue([row]);self.assertEqual(self.match(minute())['trades'],[])
        self.assertEqual(self.match(minute('2024-01-03T14:45:00+08:00',open=10.35,close=10.4,high=10.4,low=10.3))['trades'],[])
        result=self.match(minute('2024-01-03T14:46:00+08:00',open=10.35,close=10.35,high=10.4,low=10.3))
        self.assertEqual(len(result['trades']),1);self.assertEqual(result['trades'][0]['price'],10.4)

    def test_bar_started_before_decision_and_same_bar_trigger_cannot_fill(self):
        self.queue(at='2024-01-03T10:00:30+08:00')
        self.assertEqual(self.match(minute())['trades'],[])
        self.assertEqual(len(self.match(minute('2024-01-03T10:02:00+08:00'))['trades']),1)

    def test_condition_triggers_only_after_it_is_visible_then_uses_later_bar(self):
        row=limit(10.2)
        row['execution']['type']='conditional';row['execution']['when']=[dict(field='price',op='gte',value=10.1)]
        self.queue([row])
        first=self.match(minute(close=10.1))
        self.assertEqual(first['trades'],[])
        self.assertEqual(first['portfolios'][BOOK]['orders'][0]['triggered_at'],'2024-01-03T10:01:00.000000+08:00')
        self.assertEqual(len(self.match(minute('2024-01-03T10:02:00+08:00',low=10.1,open=10.1,close=10.1))['trades']),1)

    def test_wrapped_trigger_latches_and_wrapped_cancellation_voids_pending_order(self):
        row=limit(10.2);row['execution']['basis']='明确站上10.1才挂；跌破9.9撤'
        row['execution']['when']=[dict(at='09:30',until='15:00',symbol='SZ000001',conditions=[dict(field='price',op='gte',value=10.1)])]
        row['execution']['void_when']=[dict(at='09:30',until='15:00',symbol='SZ000001',conditions=[dict(field='price',op='lt',value=9.9)],mode='ever')]
        self.queue([row]);self.assertEqual(self.match(minute(close=10.1))['trades'],[])
        # Trigger stays latched after the next quote moves below its threshold.
        self.assertEqual(len(self.match(minute('2024-01-03T10:02:00+08:00',close=10.,low=9.99))['trades']),1)
        self.queue([row],at='2024-01-03T10:02:30+08:00',identity='second')
        result=self.match(minute('2024-01-03T10:04:00+08:00',close=9.8,low=9.7))
        self.assertEqual(result['trades'],[]);self.assertEqual(result['portfolios'][BOOK]['orders'][-1]['status'],'void')

    def test_same_stock_alternative_windows_use_or_and_keep_unknown_until_evidence(self):
        row=limit(10.2);row['execution']['basis']='早盘站上10.5或10点后站上10.1才挂'
        row['execution']['when']=[dict(any_of=[dict(at='09:25',until='09:30',symbol='SZ000001',conditions=[dict(field='price',op='gt',value=10.5)]),dict(at='10:00',until='10:30',symbol='SZ000001',conditions=[dict(field='price',op='gte',value=10.1)])])]
        self.queue([row]);self.assertEqual(self.match(minute(close=10.1))['trades'],[])
        self.assertEqual(len(self.match(minute('2024-01-03T10:02:00+08:00',close=10.,low=9.99))['trades']),1)

    def test_whole_same_day_sell_is_void_even_when_observed_volume_is_small(self):
        self.queue();buy=self.match(minute())['trades'][0]
        before=self.ledger.snapshot(BOOK)
        sell=limit(10.,action='sell',target_weight=0.,requested_quantity=buy['quantity'])
        self.queue([sell],at='2024-01-03T10:01:30+08:00',identity='illegal-sell')
        out=self.match(minute('2024-01-03T10:03:00+08:00',volume_shares=1))
        self.assertEqual(out['trades'],[]);s=out['portfolios'][BOOK]
        self.assertEqual(s['orders'][-1]['status'],'void')
        self.assertEqual(s['orders'][-1]['reason'],'T1_sellable_quantity_exceeded')
        for k in ('cash','fees'):self.assertEqual(before[k],s[k])
        self.assertEqual([(l['quantity'],l['cost']) for l in before['lots']],[(l['quantity'],l['cost']) for l in s['lots']])

    def test_legal_next_session_sell_keeps_origin_pnl_and_tax(self):
        self.queue();buy=self.match(minute())['trades'][0]
        sell=limit(10.1,action='sell',target_weight=0.,requested_quantity=buy['quantity'])
        self.queue([sell],at='2024-01-03T20:00:00+08:00',day='2024-01-04',identity='exit')
        out=self.match(minute('2024-01-04T10:01:00+08:00',high=10.11))
        trade=out['trades'][0]
        self.assertEqual(trade['price'],10.1)
        self.assertGreater(trade['costs']['stamp_tax'],0)
        self.assertAlmostEqual(trade['deviation_realized_pnl'],trade['pnl'])

    def test_auction_order_waits_for_verified_matching_and_lunch_is_not_continuous(self):
        self.queue([stock(weight=.01,execution=dict(type='market',start='09:15',end='09:25',phase='opening_auction',when=[]))])
        event=minute('2024-01-03T09:20:00+08:00',kind='quote',price=9.98,ask_price1=9.98,ask_quantity1=500000)
        self.assertEqual(self.match(event)['trades'],[])
        auction=minute('2024-01-03T09:25:00+08:00',kind='auction_result',price=9.98,auction_price_verified=True)
        out=self.match(auction)
        self.assertEqual(out['trades'][0]['price'],9.98)
        self.assertEqual(out['trades'][0]['execution_phase'],'opening_auction')
        self.assertEqual(self.match(minute('2024-01-03T11:31:00+08:00'))['checks'][0]['status'],'minute_crosses_auction_or_break')

    def test_sealed_limit_missing_data_and_text_conditions_do_not_fill(self):
        self.queue()
        out=self.match(minute(open=11.,high=11.,low=11.,close=11.))
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'sealed_upper_limit')
        out=self.match(minute('2024-01-03T10:02:00+08:00',can_match=False,match_exclusion='source_quality_gap'))
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'source_quality_gap')
        self.queue([stock(weight=.01,condition='等盘面好转',execution_window='any')],at='2024-01-03T10:03:00+08:00',identity='text')
        out=self.match(minute('2024-01-03T10:05:00+08:00'))
        self.assertEqual(out['trades'],[])
        self.assertEqual(out['portfolios'][BOOK]['orders'][-1]['reason_pending'],'unresolved_text_condition')

    def test_structured_late_market_order_cannot_escape_through_old_opening(self):
        row=stock(weight=.01,execution=dict(type='market',start='14:50',end='15:00',when=[]))
        self.queue([row])
        from trader.test_ledger23 import quote
        out=self.ledger.settle_open('2024-01-03',quote('2024-01-03','SZ000001'),'2024-01-03T09:30:00+08:00')
        self.assertEqual(out['trades'],[])

    def test_mainline_divergence_reduces_once_then_retreat_sells_remaining(self):
        row=limit(exit_conditions=dict(exit_limit=10.1))
        self.queue([row]);self.match(minute())
        first=self.match(minute('2024-01-04T10:01:00+08:00',mainline_state='分歧',divergence_episode='e1'))
        self.assertEqual(first['trades'],[])
        sold=self.match(minute('2024-01-04T10:02:00+08:00',mainline_state='分歧',divergence_episode='e1'))
        self.assertEqual(len(sold['trades']),1)
        self.assertEqual(sold['trades'][0]['side'],'sell')
        same=self.match(minute('2024-01-04T10:03:00+08:00',mainline_state='分歧',divergence_episode='e1'))
        self.assertEqual(same['trades'],[])
        self.assertFalse(any(o['status']=='pending' and o.get('origin_order_id') for o in same['portfolios'][BOOK]['orders']))
        self.match(minute('2024-01-04T10:04:00+08:00',mainline_state='退潮'))
        final=self.match(minute('2024-01-04T10:05:00+08:00',mainline_state='退潮'))
        self.assertEqual(len(final['trades']),1)
        self.assertEqual(final['portfolios'][BOOK]['lots'],[])

    def test_exit_selects_the_triggered_buy_type_lot_instead_of_an_older_lot(self):
        self.queue();self.match(minute())
        second=limit(target_weight=.02,entry_type='分歧低吸',exit_conditions=dict(exit_limit=10.1,
            reversal=dict(field='price',op='gte',value=10.1)))
        self.queue([second],at='2024-01-03T20:00:00+08:00',day='2024-01-04',identity='second-buy-type')
        self.match(minute('2024-01-04T10:01:00+08:00'))
        self.match(minute('2024-01-05T10:01:00+08:00',close=10.2))
        final=self.match(minute('2024-01-05T10:02:00+08:00'))
        self.assertEqual(len(final['trades']),1)
        self.assertEqual([l['origin']['id'] for l in final['portfolios'][BOOK]['lots']],['d1:0'])

    def test_next_day_deadline_creates_dated_breakeven_order_without_faking_a_quote(self):
        row=limit(entry_type='尾盘买/低吸套利',exit_conditions=dict(breakeven_limit=10.1))
        self.queue([row]);self.match(minute())
        clock=dict(symbol='SZ000001',day='2024-01-04',kind='clock',end_at='2024-01-04T10:30:00+08:00')
        waiting=self.match(clock)
        self.assertEqual(waiting['trades'],[])
        exits=[o for o in waiting['portfolios'][BOOK]['orders'] if o.get('origin_order_id')]
        self.assertEqual(len(exits),1)
        self.assertEqual(exits[0]['execution']['limit_price'],10.1)
        self.assertEqual(len(self.match(minute('2024-01-04T10:31:00+08:00'))['trades']),1)

    def test_normalized_contract_matches_selected_deadline_at_actual_exit_consumer(self):
        original=limit(entry_type='尾盘买/低吸套利',exit_conditions=dict(
            parameters=dict(arbitrage_deadline='10:00'),breakeven_limit=10.1))
        before=copy.deepcopy(original);row=conditions.normalize(original)
        self.assertEqual(original,before)
        self.assertEqual(row['exit_contract']['deadline'],'next_session_10:00')
        legacy=conditions.normalize(limit(entry_type='尾盘买/低吸套利'))
        self.assertEqual(legacy['exit_contract']['deadline'],'next_session_10:30')
        self.queue([row]);self.match(minute())
        clock=dict(symbol='SZ000001',day='2024-01-04',kind='clock',end_at='2024-01-04T09:59:00+08:00')
        early=self.match(clock)
        self.assertFalse(any(o.get('origin_order_id') for o in early['portfolios'][BOOK]['orders']))
        clock['end_at']='2024-01-04T10:00:00+08:00';due=self.match(clock)
        exits=[o for o in due['portfolios'][BOOK]['orders'] if o.get('origin_order_id')]
        self.assertEqual(due['trades'],[]);self.assertEqual(len(exits),1)
        self.assertEqual(exits[0]['reason'],'morning_deadline_breakeven_attempt')
        self.assertEqual(exits[0]['exit_contract']['deadline'],'next_session_10:00')

    def test_condition_cannot_latch_before_its_window_and_prose_is_retained(self):
        row=limit(10.2)
        row['execution'].update(type='conditional',start='14:50',when=[dict(field='price',op='gte',value=10.1)])
        self.queue([row]);early=self.match(minute(close=10.1))
        self.assertNotIn('triggered_at',early['portfolios'][BOOK]['orders'][0])
        later=self.match(minute('2024-01-03T14:51:00+08:00',close=10.))
        self.assertEqual(later['trades'],[])
        self.assertEqual(later['portfolios'][BOOK]['orders'][0]['reason_pending'],'condition_not_met')
        self.assertEqual(conditions.normalize(limit(condition='等主线确认'))['execution']['unresolved_text'],'等主线确认')
        future=conditions.normalize(stock(execution=dict(type='market',start='09:15',end='15:00',valid_from='2024-01-03T10:00:00+08:00')))
        self.assertFalse(conditions.opening_compatible(dict(future,execute_day='2024-01-03')))

    def test_repeated_market_event_does_not_reuse_volume_across_sleeves(self):
        self.queue([limit(),limit(sleeve='trial')])
        event=minute(volume_shares=10000)
        self.assertEqual(len(self.match(event)['trades']),1)
        self.assertEqual(self.match(event)['trades'],[])

    def test_relay_and_long_trend_use_their_explicit_exit_facts(self):
        for entry,details,trigger in [
            ('打板/接力',dict(exit_limit=10.1),dict(broken_board=True)),
            ('中线好价格',dict(exit_limit=10.1,long_trend_destroyed=dict(field='price',op='lte',value=10.05),long_trend_basis='买入前已明确的测试趋势阈值'),{})]:
            with self.subTest(entry=entry):
                if self.ledger.snapshot(BOOK)['orders']:self.tearDown();self.setUp()
                self.queue([limit(entry_type=entry,exit_conditions=details)])
                self.match(minute())
                self.assertEqual(self.match(minute('2024-01-04T10:01:00+08:00',**trigger))['trades'],[])
                out=self.match(minute('2024-01-04T10:02:00+08:00',**trigger))
                self.assertEqual(len(out['trades']),1)
                self.assertEqual(out['portfolios'][BOOK]['lots'],[])

    def test_etf_tick_closing_auction_and_unavailable_future_event(self):
        self.permissions['instruments']['SH512880']=dict(etf_eligible=True)
        row=limit(symbol='SH512880',price=10.,etf_reason='测试行业ETF补位')
        self.queue([row])
        self.assertEqual(len(self.match(minute(symbol='SH512880',low=9.999,tick=.001))['trades']),1)
        row=stock('SH512880',kind='sell',weight=0.,execution=dict(type='market',start='14:57',end='15:00',phase='closing_auction'))
        self.queue([row],at='2024-01-03T20:00:00+08:00',day='2024-01-04',identity='close-exit')
        auction=minute('2024-01-04T15:00:00+08:00',symbol='SH512880',kind='auction_result',price=10.1,auction_price_verified=True,tick=.001)
        future=copy.deepcopy(auction);future['observed_at']=(now()+timedelta(days=1)).isoformat()
        self.assertEqual(self.match(future)['checks'][0]['status'],'event_not_yet_visible')
        out=self.match(auction)
        self.assertEqual(len(out['trades']),1)
        self.assertEqual(out['trades'][0]['costs']['stamp_tax'],0.)
        self.assertEqual(out['trades'][0]['execution_phase'],'closing_auction')

    def test_cli_saved_event_list_and_missing_market_feedback(self):
        from unittest.mock import patch
        from trader.run import main
        self.queue()
        out=self.ledger.settle_intraday([],'2024-01-03T10:00:00+08:00',replay=True)
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'missing_intraday_market_data')
        path=Path(self.temp.name)/'events.json';path.write_text(json.dumps([minute()]),encoding='utf8')
        with patch('trader.run.ledger_for',return_value=self.ledger):
            result=main(['intraday','--rehearsal','--books',str(self.ledger.path),'--day','2024-01-03',
                '--cutoff','2024-01-03T10:01:00+08:00','--events',str(path)])
        self.assertEqual(result['trades'],1)
        self.assertTrue((Path(self.temp.name)/'journal/2024-01-03-intraday.json').exists())

    def test_validity_is_rechecked_after_trigger_and_unknown_rank_waits(self):
        row=limit(10.2)
        row['execution'].update(type='conditional',basis='synthetic original plan with explicit N=3',
            when=[dict(field='price',op='gte',value=10.1)],
            valid_when=[dict(field='mainline_strength_rank',op='lte',value=3)],
            void_when=[dict(field='mainline_strength_rank',op='gt',value=3)])
        self.queue([row]);out=self.match(minute(close=10.1))
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['reason_pending'],'validity_data_missing')
        self.assertNotIn('triggered_at',out['portfolios'][BOOK]['orders'][0])
        self.match(minute('2024-01-03T10:02:00+08:00',close=10.1,mainline_strength_rank=2))
        out=self.match(minute('2024-01-03T10:03:00+08:00',close=10.1,mainline_strength_rank=4))
        self.assertEqual(out['trades'],[]);order=out['portfolios'][BOOK]['orders'][0]
        self.assertIn('triggered_at',order);self.assertEqual(order['status'],'void')
        self.assertEqual(order['reason'],'planned_invalidation_met')

    def test_point_fallback_uses_actual_price_and_cannot_use_daily_high_low(self):
        from trader.intraday_feed import price_points
        self.queue()
        quotes={'SZ000001':dict(day='2024-01-03',open=10.03,high=11.,low=9.,prev_close=10.,
            observed_at='2024-01-03T09:30:00+08:00',source='explicit synthetic opening snapshot',upper=11.,lower=9.)}
        events=price_points('2024-01-03',datetime.fromisoformat('2024-01-03T09:30:00+08:00'),quotes,'open')
        self.assertNotIn('high',events[0]);self.assertNotIn('low',events[0])
        self.assertEqual(self.match(*events)['trades'],[])
        quotes['SZ000001'].update(close=9.98,observed_at='2024-01-03T15:00:00+08:00')
        events=price_points('2024-01-03',datetime.fromisoformat('2024-01-03T15:00:00+08:00'),quotes,'close')
        self.assertEqual(self.match(*events)['trades'][0]['price'],9.98)
        self.assertEqual(price_points('2024-01-03',datetime.fromisoformat('2024-01-03T21:00:00+08:00'),quotes,'close'),[])

    def test_quote_ticks_after_open_keep_native_open_and_receipt_clock(self):
        from unittest.mock import patch
        from trader.intraday_feed import archived_live_events
        day='2024-01-03';cutoff=day+'T09:30:12+08:00'
        row=dict(symbol='sh510300',supplier_time=day+'T09:30:08+08:00',received_at=cutoff,
            open=3.801,last_price=3.805,previous_close=3.8,high=3.805,low=3.801,
            bid_price1=3.804,ask_price1=3.805,trade_state_raw='00')
        packet=dict(rows=[row],source_path='fixture/manifest.json',metadata={})
        with patch('trader.data.sources.live_market.read',side_effect=[packet,None,None]):
            events=archived_live_events(day,cutoff,['SH510300'])['events']
        point,=[e for e in events if e['kind']=='price_point']
        self.assertEqual((point['price'],point['tick'],point['observed_at']),(3.801,.001,cutoff))

    def test_order_validity_end_expires_without_price(self):
        row=limit();row['execution']['valid_until']='2024-01-03T10:00:00+08:00'
        self.queue([row])
        out=self.match(dict(symbol='SZ000001',day='2024-01-03',kind='clock',end_at='2024-01-03T10:01:00+08:00'))
        self.assertEqual(out['portfolios'][BOOK]['orders'][0]['status'],'expired')

    def test_open_entry_uses_shared_conditional_runtime(self):
        from unittest.mock import patch
        from trader.test_ledger23 import quote
        row=limit(10.);row['execution'].update(basis='synthetic pre-open plan: gap at most 3 percent',
            valid_when=[dict(field='gap_pct',op='lte',value=.03)],
            void_when=[dict(field='gap_pct',op='gt',value=.03)])
        self.queue([row],at='2026-11-06T21:00:00+08:00',day='2026-11-09')
        at=datetime.fromisoformat('2026-11-09T09:30:00+08:00')
        with patch('trader.ledger.now',return_value=at):
            out=self.ledger.settle_open('2026-11-09',quote('2026-11-09','SZ000001',price=9.98),at.isoformat())
        self.assertEqual(len(out['trades']),1);self.assertEqual(out['trades'][0]['price'],9.98)
        self.assertEqual(out['trades'][0]['market_event'],'price_point')

    def test_verified_auction_limit_uses_actual_matched_price(self):
        row=limit(10.);row['execution'].update(end='09:25',phase='opening_auction')
        self.queue([row])
        event=minute('2024-01-03T09:25:00+08:00',kind='auction_result',price=9.98,auction_price_verified=True)
        out=self.match(event)
        self.assertEqual(out['trades'][0]['price'],9.98)

    def test_position_return_condition_uses_existing_lot_cost(self):
        self.queue();self.match(minute())
        row=limit(10.1,action='sell',target_weight=0.)
        row['execution'].update(type='conditional',when=[dict(field='return_from_entry',op='gt',value=.005)])
        self.queue([row],at='2024-01-03T20:00:00+08:00',day='2024-01-04',identity='return-exit')
        self.assertEqual(self.match(minute('2024-01-04T10:01:00+08:00',close=10.1))['trades'],[])
        self.assertEqual(len(self.match(minute('2024-01-04T10:02:00+08:00'))['trades']),1)


if __name__=='__main__':unittest.main()
