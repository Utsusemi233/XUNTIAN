from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest
from model_exam_usage import write


class UsageTests(unittest.TestCase):
    def test_checkpoint_rebuilds_stale_trigger_counts_without_touching_trade_evidence(self):
        with TemporaryDirectory() as folder:
            root=Path(folder)
            for name in ('calls','days','plans'):(root/name).mkdir()
            def action(start,end):return dict(symbol='SZ000001',sleeve='trial',action='buy',entry_type='分歧低吸',target_weight=.05,execution=dict(start=start,end=end,limit_price=10.,when=[]))
            actions=[action('09:31','09:45'),action('13:00','14:30')]
            orders=[dict(a,screenplay_branch='S1',status='expired',execute_day='2026-01-05',decided_at='2026-01-05T13:30:00+08:00',exam_validity_ready=True,exam_wait_reasons=reasons) for a,reasons in zip(actions,[['outside_order_window'],['one_tick_not_crossed','outside_order_window']])]
            day=root/'days/2026-01-05.json';day.write_text(json.dumps(dict(orders=orders,trades=[],execution_summary={'triggered_buys':2})),'utf8')
            (root/'plans/2026-01-05.json').write_text(json.dumps(dict(answer=dict(scenarios=[dict(id='S1',actions=actions)],holding_branches=[]))),'utf8')
            ledger=root/'training.sqlite';ledger.write_bytes(b'ledger must not be opened by derived statistics')
            write(root,'2026-01-05',1,performance=dict(net_return=0.,max_drawdown=0.,trades=0,trigger_rate=1.,benchmark_510300=.01))
            result=json.loads((root/'1日调用成本.json').read_text('utf8'))
            self.assertEqual(result['performance']['trigger_rate'],.5);self.assertEqual(result['performance']['benchmark_510300'],.01)
            self.assertEqual(json.loads(day.read_text('utf8'))['orders'],orders)
            self.assertEqual(ledger.read_bytes(),b'ledger must not be opened by derived statistics')
    def test_imported_answer_is_not_billed_twice_but_original_failed_attempt_is_retained(self):
        with TemporaryDirectory() as folder:
            old=Path(folder)/'old';root=Path(folder)/'new'
            for p in (old,root):(p/'calls').mkdir(parents=True)
            record=dict(status='complete',usage=dict(prompt_tokens=100,completion_tokens=200,total_tokens=300))
            source=old/'calls/2026-01-05-a.json';source.write_text(json.dumps(record),'utf8')
            (old/'calls/2026-01-05-failed.json').write_text(json.dumps(dict(status='failed')),'utf8')
            (root/'reuse-source.json').write_text(json.dumps(dict(root=str(old))),'utf8')
            (root/'calls/2026-01-05-a.json').write_text(json.dumps(dict(record,reused_from=str(source.resolve()))),'utf8')
            write(root,'2026-01-05',1);result=json.loads((root/'1日调用成本.json').read_text('utf8'))
            self.assertEqual(result['calls'],2);self.assertEqual(result['total_tokens'],300);self.assertEqual(result['unknown_usage_calls'],1)
    def test_null_details_are_preserved_as_unknown_with_uncached_price_estimate(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir()
            usage=dict(prompt_tokens=1000000,completion_tokens=2000000,total_tokens=3000000,prompt_tokens_details=None,completion_tokens_details=None)
            (root/'calls/2026-01-05-night.json').write_text(json.dumps(dict(status='complete',usage=usage)),'utf8')
            write(root,'2026-01-05',1);data=json.loads((root/'1日调用成本.json').read_text('utf8'))
            self.assertEqual(data['cost']['CNY'],15.)
            self.assertEqual(data['unknown_cache_calls'],1);self.assertEqual(data['unknown_reasoning_calls'],1)

    def test_flash_uses_its_own_price_and_forty_day_report_has_performance(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir()
            usage=dict(prompt_tokens=1000000,completion_tokens=2000000,total_tokens=3000000,completion_tokens_details=dict(reasoning_tokens=0))
            (root/'calls/2026-01-05-convert.json').write_text(json.dumps(dict(status='complete',model='mimo-v2.6-flash',usage=usage)),'utf8')
            result=write(root,'2026-03-06',40,performance=dict(net_return=.02,max_drawdown=.01,trades=7))
            data=json.loads((root/'40日调用成本.json').read_text('utf8'))
            self.assertEqual(data['cost']['CNY'],5.)
            self.assertIn('成交7笔',result['conclusion'])

    def test_retries_cache_and_reasoning_are_priced_once_and_unknowns_remain_unknown(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir()
            usage=dict(prompt_tokens=1000000,completion_tokens=2000000,total_tokens=3000000,
                prompt_tokens_details=dict(cached_tokens=400000),completion_tokens_details=dict(reasoning_tokens=1500000))
            records={'2024-01-02-night-0':dict(status='complete',usage=usage),
                '2024-01-02-night-1':dict(status='failed',details=dict(usage=usage)),
                '2024-01-02-night-2':dict(status='failed'),
                '2024-01-02-night-0-schema':dict(error='format'),
                '2024-02-01-night-0':dict(status='complete',usage=usage)}
            for name,r in records.items():(root/'calls'/f'{name}.json').write_text(json.dumps(r),'utf8')
            write(root,'2024-01-29',20);r=json.loads((root/'20日调用成本.json').read_text('utf8'))
            self.assertEqual(r['calls'],3);self.assertEqual(r['unknown_usage_calls'],1)
            self.assertEqual(r['reasoning_tokens'],3000000);self.assertEqual(r['total_tokens'],6000000)
            self.assertAlmostEqual(r['cost']['CNY'],27.62);self.assertAlmostEqual(r['cost_per_day']['CNY'],1.381)


if __name__=='__main__':unittest.main()
