"""Native-clock receipt qualification and real ledger execution regressions."""
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json,unittest
from trader.data.sources.live_market.qualification import verified_events
from trader.test_intraday import Intraday,limit
from trader.intraday import event_status,match_price
from trader.recognition import observe

DAY='2024-01-03'
def at(clock):return DAY+'T'+clock+':00+08:00'

class QualificationTests(unittest.TestCase):
    def test_chase_locks_trigger_price_once_and_uses_next_executable_price(self):
        from trader import entry_pricing
        row=limit(10.)
        row.update(symbol='SZ000001',screenplay_branch='S2',execute_day=DAY,status='pending',
                   decided_at=at('10:00'))
        row['execution'].update(start='10:00',end='11:00',basis='synthetic original entry',when=[dict(field='price',op='lt',value=9.)])
        plan=dict(position_policy={},scenarios=[dict(actions=[row])])
        entry_pricing.compile_plan(plan)
        state=dict(orders=[row],screenplay_branch_state={'S2':dict(activated=True,validity_status='valid')},
                   screenplay_observations={'SZ000001':dict(facts=dict(price=10.95,upper_limit=11.))})
        e=dict(kind='minute',symbol='SZ000001',day=DAY,start_at=at('09:59'),end_at=at('10:00'),
               tick=.01,source='synthetic',open=10.9,close=10.95,high=10.96,low=10.89,upper=11.,lower=9.)
        entry_pricing.trigger(state,[e],datetime.fromisoformat(at('10:00')))
        self.assertEqual((row['price_trigger']['reason'],row['limit_price']),('超预期追入',11.))
        self.assertIsNone(match_price(row,e)[0])
        following=dict(e,start_at=at('10:01'),end_at=at('10:02'),open=10.97,high=10.99)
        self.assertEqual(match_price(row,following)[0],10.97)
        self.assertEqual(match_price(row,dict(following,low=11.,high=11.,open=11.))[1],'sealed_upper_limit')

    def setUp(self):
        self.temp=TemporaryDirectory();self.root=Path(self.temp.name);self.cert=self.root/'certificate.json'
        self.cert.write_text(json.dumps(dict(day=DAY,label_basis='end',qualified_at=at('09:40'),symbols={'SZ000001':dict(eligible=True,share_units_checked=True)})),encoding='utf8')
        self.rows={('SZ000001',at('10:00')):[self.row('10:01'),self.row('10:02')],('SZ000001',at('10:01')):[self.row('10:02',label='10:01')]}
        self.bands={'SZ000001':dict(upper=11.,lower=9.,limits_observed_at=at('10:02'))}
    def tearDown(self):self.temp.cleanup()
    def row(self,received,label='10:00',**changes):
        r=dict(symbol='sz000001',supplier_time=at(label),received_at=at(received),available_at=at(received),source_path='explicit synthetic receipt',open=10.,high=10.1,low=9.9,close=10.,volume=500000,amount_raw=5e6)
        r.update(changes);return r
    def events(self):
        with patch('trader.data.sources.live_market.qualification.minute_receipts',return_value=self.rows):
            return verified_events(DAY,datetime.fromisoformat(at('10:02')),['SZ000001'],self.bands,certificate=self.cert)[0]
    def test_verified_end_label_has_original_ohlcv_and_two_actual_receipts(self):
        e=self.events()[0];self.assertEqual((e['start_at'],e['end_at']),(at('09:59'),at('10:00')))
        self.assertEqual(e['volume_shares'],500000);self.assertTrue(e['can_match']);self.assertEqual(len(e['stability_receipts']),2)
        self.assertEqual((e['bar_low'],e['bar_high']),(e['low'],e['high']))
        self.assertIsNone(event_status(e,datetime.fromisoformat(at('10:02')),replay=True))
    def test_owner_end_label_uses_receipt_clock_even_when_read_later(self):
        from trader.data.sources.live_market.native_minutes import native_row
        cutoff=datetime.fromisoformat(at('09:32'))
        early=self.row('09:26','09:31',interval_minutes=1)
        snap=native_row(early,DAY,cutoff,'auction receipt')
        self.assertEqual((snap['kind'],snap['price'],snap['can_match']),('snapshot',10.,False))
        self.assertFalse({'open','high','low','volume_shares','bar_amount_yuan'}.intersection(snap))
        bar=native_row(dict(early,received_at=at('09:31')),DAY,cutoff,'closed receipt')
        self.assertEqual((bar['start_at'],bar['end_at'],bar['can_match']),(at('09:30'),at('09:31'),True))
        opening=dict(bar,kind='price_point',end_at=at('09:30'),point='open',price=10.)
        opening.pop('bar_low');opening.pop('bar_high')
        obs=observe(None,opening)
        sealed=observe(obs,dict(bar,open=10.,close=10.,low=10.,high=10.,bar_low=10.,bar_high=10.,
                                upper=10.,upper_limit=10.,at_limit_up=True))
        self.assertEqual(sealed['facts']['limit_up_minutes'],1)
    def test_end_plus_three_seconds_can_be_confirmed_by_identical_next_minute_receipt(self):
        rows=[self.row('10:00'),self.row('10:01')]
        rows[0].update(received_at=at('10:00').replace('00:00+','00:03+'),available_at=at('10:00').replace('00:00+','00:03+'))
        self.rows[('SZ000001',at('10:00'))]=rows
        self.assertEqual(len(self.events()),1)
    def test_unfinished_changed_single_receipt_and_pre_admission_bars_are_blocked(self):
        original=self.rows[('SZ000001',at('10:00'))]
        for rows in [original[:1],[original[0],dict(original[1],close=10.01)], [self.row('09:59'),self.row('10:00')]]:
            self.rows[('SZ000001',at('10:00'))]=rows;self.assertEqual(self.events(),[])
        self.rows[('SZ000001',at('10:00'))]=original
        c=json.loads(self.cert.read_text('utf8'));c['qualified_at']=at('10:00');self.cert.write_text(json.dumps(c),encoding='utf8');self.assertEqual(self.events(),[])
    def test_index_clock_qualification_never_grants_execution_volume(self):
        c=json.loads(self.cert.read_text('utf8'));c['symbols']['SZ000001']['index_observation_only']=True;self.cert.write_text(json.dumps(c),encoding='utf8')
        self.assertFalse(self.events()[0]['can_match'])
    def test_delayed_qualified_bar_does_not_roll_newer_recognition_backward(self):
        e=self.events()[0];current=dict(e,end_at=at('10:01'),start_at=at('10:00'),close=10.1)
        prior=observe(None,current);self.assertEqual(observe(prior,e),prior)
        e.pop('qualification_ref')
        with self.assertRaisesRegex(ValueError,'moved backward'):observe(prior,e)
    def test_derived_market_counts_keep_the_delayed_receipt_qualification(self):
        from trader.intraday_feed import observed_limit_counts
        event=dict(self.events()[0],can_match=False,traded_bar=True,match_exclusion='completed_bar_observation_only')
        market=observed_limit_counts([event])[0]
        self.assertEqual(market['qualification_ref'],str(self.cert));self.assertIsNone(market['limit_count_missing'])
    def test_known_session_range_can_disprove_missing_past_cancel_point_without_inventing_hit(self):
        from trader.recognition import match_member
        e=self.events()[0];obs=observe(None,e);obs['session_price_bounds']=dict(day=DAY,low=9.9,high=10.1,known_at=at('10:02'),source='synthetic actual session bounds')
        member=dict(conditions=[dict(field='price',op='lt',value=9.8),dict(field='amount_progress_ratio',op='lt',value=.9)])
        point=datetime.fromisoformat(at('09:50'));visible=datetime.fromisoformat(at('10:02'))
        self.assertFalse(match_member(member,obs,point,point,visible,dict(mode='ever')))
        member['conditions'][0]['value']=10.;self.assertIsNone(match_member(member,obs,point,point,visible,dict(mode='ever')))
        member['conditions'][0]['value']=9.8;self.assertIsNone(match_member(member,obs,point,point,point,dict(mode='ever')))
    def test_no_fill_after_actual_receipt_exceeds_order_deadline(self):
        order=limit();order.update(decided_at=at('09:30'));order['execution']['end']='10:01'
        self.assertEqual(match_price(order,self.events()[0],replay=False)[1],'receipt_after_order_window')
    def test_qualified_native_event_fills_the_existing_real_ledger(self):
        fixture=Intraday();fixture.setUp()
        try:
            fixture.queue();event=self.events()[0];out=fixture.match(event)
            self.assertEqual(len(out['trades']),1);self.assertEqual(out['trades'][0]['price'],10.)
            self.assertEqual(fixture.match(event)['trades'],[])
        finally:fixture.tearDown()
    def test_quote_fallback_does_not_hide_actual_native_limit_wait(self):
        fixture=Intraday();fixture.setUp()
        try:
            fixture.queue();e=self.events()[0];e.update(open=10.1,low=10.,close=10.1)
            quote=dict(symbol='SZ000001',day=DAY,kind='quote',end_at=at('10:02'),observed_at=at('10:02'),source='synthetic quote',price_basis='unadjusted',can_match=False,match_exclusion='fallback_auction_open_close_only',price=10.1,upper=11.,lower=9.)
            out=fixture.match(e,quote);order=next(iter(out['portfolios'].values()))['orders'][0]
            self.assertEqual(order['reason_pending'],'one_tick_not_crossed');self.assertEqual(order['last_qualified_native_at'],at('10:00'))
        finally:fixture.tearDown()

if __name__=='__main__':unittest.main()
