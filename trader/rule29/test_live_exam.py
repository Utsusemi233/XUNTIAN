from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import datetime
import json,unittest
from trader import execution_compiler,entry_pricing,stance_positions,sell_by_entry
from model_replay_runtime import failure_window


def fixture():
    action=dict(symbol='SZ000001',action='buy',sleeve='trial',entry_type='分歧低吸',target_weight=.1,theme_id='x',reason='低吸试错',exit_plan='支撑=9，压力=12；支撑不破持有，实际触及压力后受阻回落卖，跌破支撑或主线退潮、原剧本前提失效才卖；新买最早次日卖',execution=dict(type='limit',start='09:35',end='10:30',limit_price=10.,when=[]))
    plan=dict(stance='中性',scenarios=[dict(id='S1',premise='x',source_text='x',recognition=[],invalidations=[],actions=[action])],holding_branches=[])
    data=dict(今日事实=dict(execute_day='2026-01-05'),前三题材=[dict(core=[dict(symbol='SZ000001')])],持仓成本=dict(positions=[]))
    return plan,data


class LiveParityTests(unittest.TestCase):
    def test_live_compiler_change_does_not_retire_or_reopen_exam_cohort(self):
        from model_live_cohorts import reconcile
        from hashlib import sha256
        with TemporaryDirectory() as tmp:
            root=Path(tmp);now=datetime.now().astimezone()
            (root/'manifest.json').write_text(json.dumps(dict(compiler=dict(id='A-live-v1'),files={})),encoding='utf8')
            release=dict(root=str(root),snapshot_sha256=sha256(b'{}').hexdigest())
            config=dict(tasks=[dict(name='kept',compiler_id='A-live-v1'),dict(name='old',retired=True)],live_repeats=dict(active_id='A-live-v1',exam_release=release))
            before=deepcopy(config)
            with patch('trader.execution_compiler.version',return_value=dict(id='A-live-v2',components={})):
                reconcile(config,root,now)
            self.assertEqual(config,before);self.assertFalse((root/'config.json').exists())

    def test_smallcap_benchmark_uses_same_starting_prevclose_and_committed_date(self):
        from model_supp11_reports import benchmark_at
        import pandas as pd
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/'benchmarks';p.mkdir()
            pd.DataFrame([dict(day='2026-01-05',prev_close=10.,close=11.),dict(day='2026-01-06',prev_close=11.,close=9.)]).to_parquet(p/'SH512100.parquet')
            result=benchmark_at(tmp,'2026-01-06','SH512100')
            self.assertAlmostEqual(result['net_return'],-.1);self.assertAlmostEqual(result['max_drawdown'],1-9/11)

    def test_trigger_price_without_at_survives_close_execution_statistics(self):
        from model_execution_stats import execution_summary
        plan,data=fixture();plan['scenarios'][0]['id']='S1';plan['scenarios'][0]['manual_reference']=[]
        plan=execution_compiler.apply(plan,data,rule_day='2026-11-13')
        order=deepcopy(plan['scenarios'][0]['actions'][0]);order.update(screenplay_branch='S1',status='filled')
        result=execution_summary(plan,[order]);self.assertEqual(result['filled_buys'],1)

    def test_revision_accepts_normalized_premise_objects(self):
        from model_seven_exam import SevenAccount
        from types import SimpleNamespace
        account=SimpleNamespace(s=dict(lots=[],screenplay_observations={}),plan_key=dict(candidate_symbols=[]))
        _,payload=SevenAccount.revision_input(account,'',dict(at='2026-07-16T10:00:00+08:00',original=[dict(id='S1',probability=100,premise=dict(text='市场分歧'))]))
        self.assertIn('市场分歧',payload['原剧本摘要'][0]['premise_prefix'])

    def test_same_live_functions_compile_price_position_and_sell_checks(self):
        plan,data=fixture()
        with patch.object(stance_positions,'setup',wraps=stance_positions.setup) as policy,patch.object(sell_by_entry,'compile_buy',wraps=sell_by_entry.compile_buy) as sell:
            result=execution_compiler.apply(plan,data,rule_day='2026-11-13')
        policy.assert_called_once();sell.assert_called_once()
        a=result['scenarios'][0]['actions'][0]
        self.assertEqual(a['execution']['limit_price_ref'],entry_pricing.REFERENCE)
        self.assertEqual(a['original_buy_point'],10.);self.assertEqual(a['chase_entry'],'超预期追入')
        self.assertEqual(a['exit_levels'],dict(support=9.,resistance=12.));self.assertEqual(result['compiler_version']['id'],execution_compiler.version()['id'])
        order=deepcopy(a);entry_pricing.lock_price(order,10.123,11.,.01,datetime.fromisoformat('2026-01-05T09:36:00+08:00'),'超预期追入','fixture')
        self.assertEqual(order['execution']['limit_price'],10.22)

    def test_unsafe_live_exit_is_rejected_without_a_whole_day_conversion_failure(self):
        plan,data=fixture();plan['scenarios'][0]['actions'][0]['exit_plan']='次日10:30未封板即卖'
        with self.assertRaises(ValueError):execution_compiler.apply(deepcopy(plan),data,rule_day='2026-11-13')
        out=execution_compiler.apply(plan,data,rule_day='2026-11-13',strict=False)
        self.assertEqual(out['scenarios'][0]['actions'],[]);self.assertEqual(len(out['execution_rejections']),1)

    def test_old_failures_do_not_stop_zero_failure_repaired_period(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'failure-policy.json').write_text(json.dumps(dict(baseline_sessions=18)),'utf8')
            out=failure_window([dict(session_error='legacy') if i<6 else {} for i in range(40)],root)
            self.assertEqual(out['historical_failed_days'],6);self.assertEqual(out['sample_sessions'],22);self.assertEqual(out['failure_rate'],0.)

    def test_chase_statistics_use_execution_evidence_not_story_words(self):
        from model_supp11_reports import buy_type
        self.assertEqual(buy_type(dict(side='buy',entry_type='分歧低吸',reason='普通订单',price_trigger=dict(reason='超预期追入'))),'超预期追入')

if __name__=='__main__':unittest.main()
