import json,unittest
from datetime import datetime
from pathlib import Path
from trader import conditions
from model_six_exam import context,transform,execution_summary,OLD,ROOT
from model_market_minutes import MarketMinutes
from model_exam_minutes import named_bundle

class SixTests(unittest.TestCase):
    def test_expired_before_recognition_and_manual_orders_are_not_activated(self):
        def order(start,end):return dict(symbol='SZ000001',sleeve='trial',action='buy',entry_type='分歧低吸',target_weight=.05,execution=dict(start=start,end=end,limit_price=10.,when=[]))
        late=order('09:31','09:45');manual=order('09:30','15:00');active=order('13:00','14:30')
        manual['execution']['unresolved_text']='原跨单互斥硬条件待人工'
        plan=dict(scenarios=[dict(id='S1',actions=[late,manual,active])],holding_branches=[])
        rows=[dict(a,screenplay_branch='S1',status='expired',decided_at='2026-01-06T13:30:00+08:00',exam_validity_ready=True,exam_wait_reasons=reasons) for a,reasons in ((late,['outside_order_window']),(manual,['unresolved_text_condition']),(active,['one_tick_not_crossed','outside_order_window']))]
        result=execution_summary(plan,rows);self.assertEqual(result['triggered_buys'],1)
        self.assertEqual([r['triggered'] for r in result['details']],[False,False,True])
        rows[-1].update(execute_day='2026-01-06',decided_at='2026-01-05T21:05:00+08:00')
        self.assertEqual(execution_summary(plan,rows)['triggered_buys'],1)
    def test_distinct_morning_and_afternoon_orders_are_not_one_plan(self):
        def order(start,end,price,entry):return dict(symbol='SZ000001',sleeve='trial',action='buy',entry_type=entry,target_weight=.05,execution=dict(start=start,end=end,limit_price=price,when=[]))
        first=order('09:35','10:30',10.,'分歧低吸');second=order('13:00','14:30',11.,'打板/接力')
        plan=dict(scenarios=[dict(id='S1',actions=[first,second])],holding_branches=[])
        result=execution_summary(plan,[dict(second,screenplay_branch='S1',status='expired',triggered_at='2026-01-06T13:35:00+08:00',last_wait_reason='sealed_upper_limit')])
        self.assertEqual(result['planned_buys'],2);self.assertEqual(result['triggered_buys'],1)
        self.assertEqual(result['unfilled']['条件未到'],1);self.assertEqual(result['unfilled']['封死'],1)
    def test_comparisons_use_known_constant_not_missing_or_literal_field_name(self):
        p=dict(field='price',op='gte',value_field='ma5');conditions.predicate(p)
        self.assertTrue(conditions.compare(p,dict(price=10,ma5=9.6)))
        self.assertIsNone(conditions.compare(p,dict(price=10,ma5=None)))
        self.assertFalse(conditions.compare(p,dict(price=9,ma5=9.6)))
        self.assertTrue(conditions.compare(dict(field='high',op='gte',value_field='upper_limit'),dict(high=11,upper_limit=11,price=10)))
        self.assertTrue(conditions.compare(dict(field='price',op='gt',value_field='open'),dict(price=10.1,open=10)))
    def test_index_points_become_etf_return_threshold_and_keep_proxy_label(self):
        f=json.loads((OLD/'inputs/2026-01-05.json').read_text('utf8'));p=f['payload'];p['执行字段就绪']['指数']=['SH000300','SZ399006'];ref=context(p)['index_previous']['SH000300']
        raw=dict(scenarios=[dict(id='S1',recognition=[dict(at='09:35',until='15:00',symbol='SH000300',conditions=[dict(field='price',op='gte',value=ref*1.01)])],invalidations=[],actions=[])])
        result=transform(raw,'沪深300计划涨1%',f['sources']['facts'],f['key'],p);c=result['scenarios'][0]['recognition'][0]
        self.assertAlmostEqual(c['conditions'][0]['value'],.01);self.assertEqual(c['conditions'][0]['field'],'gap_pct');self.assertIn('ETF代理',c['proxy_note'])
        self.assertEqual(raw['scenarios'][0]['recognition'][0]['conditions'][0]['field'],'price')
        predicates=raw['scenarios'][0]['recognition'][0]['conditions']
        predicates[:]=[dict(field='high',op='lte',value=ref*1.01),dict(field='low',op='gte',value=ref*.99)]
        c=transform(raw,'沪深300高低点',f['sources']['facts'],f['key'],p)['scenarios'][0]['recognition'][0]
        facts=conditions.facts(dict(price=4.01,previous_close=4,high=4.03,low=3.97))
        self.assertEqual([x['field'] for x in c['conditions']],['high_gap_pct','low_gap_pct'])
        self.assertTrue(conditions.matched(c['conditions'],facts))
        self.assertFalse(conditions.matched(c['conditions'],conditions.facts(dict(price=4.01,previous_close=4,high=4.1,low=3.97))))
    def test_etf_observation_does_not_include_future_bars(self):
        b=named_bundle();t=b['days'].index('2026-01-05');m=MarketMinutes(b,ROOT/'market');at='2026-01-05T09:35:00+08:00';events=m.events(t,at)
        self.assertEqual(len(events),2)
        for e in events:
            f=m.indices[e['symbol']];seen=f[f.timestamp<=datetime.fromisoformat(at)]
            self.assertEqual(e['high'],float(seen.high.max()));self.assertEqual(e['end_at'],at)

if __name__=='__main__':unittest.main()
