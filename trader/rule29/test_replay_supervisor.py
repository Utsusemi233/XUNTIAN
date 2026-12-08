from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from datetime import datetime,timedelta
import json,os,sqlite3,unittest,warnings
from contextlib import closing
from model_exam_support import compact
from model_real_exam import paid
from model_replay_worker import recover_prefix
from model_replay_supervisor import tick
from model_conversion_shape import normalize


class SupervisionTests(unittest.TestCase):
    def test_ledger_flush_cleans_observation_nan_but_does_not_relax_cash_validation(self):
        from model_exam import ModelAccount
        from trader.ledger import packed
        account=ModelAccount.__new__(ModelAccount)
        account.s=dict(cash=float('nan'),screenplay_observations={'SZ300986':dict(facts=dict(auction_gap_pct=float('nan')),history=[dict(facts=dict(previous_close=float('inf')))])})
        with patch('training_account.TrainingAccount.flush'),warnings.catch_warnings(record=True) as caught:
            account.flush('2026-01-16T15:00:00+08:00')
        self.assertIsNone(account.s['screenplay_observations']['SZ300986']['facts']['auction_gap_pct'])
        self.assertTrue(caught)
        with self.assertRaises(ValueError):packed(account.s)
        account.s['cash']=100.;self.assertIsNone(json.loads(packed(account.s))['screenplay_observations']['SZ300986']['history'][0]['facts']['previous_close'])

    def test_minute_source_retries_login_and_read_timeout_without_combining_partial_rows(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from model_exam_minutes import fetch_baostock
        query=SimpleNamespace(error_code='0',error_msg='',fields=['date'],next=Mock(side_effect=[True,False]),get_row_data=lambda:['2026-06-01'])
        source=SimpleNamespace(login=Mock(side_effect=[SimpleNamespace(error_code='10002007',error_msg='network receive'),SimpleNamespace(error_code='0'),SimpleNamespace(error_code='0')]),logout=Mock(),query_history_k_data_plus=Mock(side_effect=[TimeoutError('read timed out'),query]))
        with TemporaryDirectory() as tmp,patch.dict('sys.modules',{'baostock':source}),patch('time.sleep') as sleep:
            path=fetch_baostock('SZ000001',Path(tmp),start='2026-06-01',end='2026-06-30');r=json.loads(path.read_text('utf8'))
            self.assertEqual(r['error_code'],'0');self.assertEqual(r['rows'],[['2026-06-01']]);self.assertEqual(len(r['network_attempts']),3)
            self.assertEqual([c.args[0] for c in sleep.call_args_list],[2,4]);before=path.read_bytes()
            self.assertEqual(fetch_baostock('SZ000001',Path(tmp),start='2026-06-01',end='2026-06-30'),path);self.assertEqual(path.read_bytes(),before)
    def test_shared_started_request_recovers_only_after_recorded_owner_ends(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir();record=dict(status='started',system='s',payload={},model='mimo-v2.6-flash',thinking='disabled',worker_pid=999999,reasoning_tokens=None)
            (root/'calls/x.json').write_text(json.dumps(record),'utf8')
            with patch('model_replay_supervisor.alive',return_value=True),patch('model_io.call') as api:
                with self.assertRaisesRegex(RuntimeError,'unresolved'):paid(root,'x','s',{})
                api.assert_not_called()
            with patch('model_replay_supervisor.alive',return_value=False),patch('model_io.call',return_value=({'ok':1},{})) as api:
                self.assertEqual(paid(root,'x','s',{})[0],{'ok':1});self.assertEqual(api.call_count,1)
            self.assertEqual(json.loads((root/'checks/x-unresolved-original.json').read_text('utf8')),record)

    def test_confirmed_ended_recovery_preserves_unresolved_request_and_unknown_cost(self):
        from model_replay_worker import recover_calls
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir()
            record=dict(status='started',system='system',payload={},model='mimo-v2.6-flash',thinking='disabled',reasoning_tokens=None)
            (root/'calls/x.json').write_text(json.dumps(record),'utf8');recover_calls(root,'ended')
            archive=json.loads((root/'checks/unresolved-before-ended.json').read_text('utf8'))
            self.assertEqual(archive[0]['original'],record)
            with patch('model_io.call',return_value=({'ok':True},{'total_tokens':5})) as api:
                response,accepted=paid(root,'x','system',{})
                self.assertEqual(response,{'ok':True});self.assertEqual(api.call_count,1)
                self.assertEqual(accepted['call_identity'],'x-worker-repair-retry-1')
            self.assertIsNone(json.loads((root/'calls/x.json').read_text('utf8'))['reasoning_tokens'])

    def test_buy_type_profit_attributes_realized_and_open_costs_without_double_counting(self):
        from model_supp11_reports import attribution
        buy=dict(side='buy',symbol='SZ000001',sleeve='trial',quantity=100,notional=1000,fee=1,entry_type='分歧低吸',reason='')
        sell=dict(buy,side='sell',quantity=50,notional=550)
        result=attribution([dict(trades=[buy]),dict(trades=[sell],positions=[dict(symbol='SZ000001',mark=11.5)],equity=dict(equity=10000123))])
        self.assertAlmostEqual(result['allocated_total'],123)
        self.assertAlmostEqual(result['classes']['分歧低吸']['economic_pnl_by_origin_buy_type'],123)
        self.assertAlmostEqual(result['classes']['持仓卖出']['sale_realized_net_pnl'],48.5)

    def test_phase_feedback_join_uses_signal_cohort_and_separates_mature_training(self):
        import pandas as pd
        from model_supp11_reports import phase_style
        phase=pd.DataFrame([dict(day='2023-01-03',phase_label='冰点'),dict(day='2023-12-29',phase_label='冰点'),dict(day='2024-01-02',phase_label='主升'),dict(day='2024-01-03',phase_label='修复')])
        metrics=['yesterday_limit_premium','first_board_next_premium','strong_ma5_next_return','tail_next_high_amplitude','floor_rebound_t1_price_return'];rows=[]
        for day,signal,value in [('2023-01-04','2023-01-03',.1),('2024-01-02','2023-12-29',99),('2024-01-03','2024-01-02',-.2)]:
            row=dict(day=day)
            for metric in metrics:row.update({metric:value,metric+'__n':10,metric+'__cohort_day':signal})
            rows.append(row)
        with TemporaryDirectory() as tmp,patch('pandas.read_csv',return_value=phase),patch('pandas.read_parquet',return_value=pd.DataFrame(rows)):
            phase_style(tmp);result=json.loads((Path(tmp)/'情绪周期×打法.json').read_text('utf8'))
        training=next(r for r in result['cells'] if r['phase']=='冰点' and r['style']=='首板次日收盘' and r['period']=='2021–2023训练期')
        later=next(r for r in result['cells'] if r['phase']=='主升' and r['style']=='首板次日收盘' and r['period']=='2024年以后')
        self.assertEqual(training['mean_next_return'],.1);self.assertEqual(training['session_samples'],1)
        self.assertEqual(later['mean_next_return'],-.2);self.assertEqual(later['win_rate_day_feedback_positive'],0)
    def test_explicit_reduce_quantity_converts_to_target_without_inventing_missing_size(self):
        from model_eight_exam import reduce_target
        state=dict(lots=[dict(symbol='SZ000001',sleeve='trial',quantity=1000)])
        facts={'SZ000001':dict(close=10)};action=dict(symbol='SZ000001',sleeve='trial',reason='兑现1/3')
        self.assertAlmostEqual(reduce_target(action,'',state,facts,100000),2/3*.1)
        self.assertEqual(reduce_target(dict(action,reason='减200股'),'',state,facts,100000),.08)
        self.assertIsNone(reduce_target(dict(action,reason='分批卖出'),'',state,facts,100000))
    def test_nonfinite_serialization_records_warning_and_null_without_mutating_source(self):
        with TemporaryDirectory() as tmp,patch.dict(os.environ,{'XUNTIAN_REPLAY_ROOT':tmp}):
            source=dict(x=float('nan'),nested=[float('inf'),-float('inf'),2.])
            with warnings.catch_warnings(record=True) as found:
                result=json.loads(compact(source))
            self.assertEqual(result,dict(x=None,nested=[None,None,2.]));self.assertEqual(len(found),1)
            self.assertEqual(json.loads((Path(tmp)/'runtime-warnings.jsonl').read_text('utf8'))['count'],3)

    def test_network_retries_are_five_attempts_with_saved_failures_and_backoff(self):
        with TemporaryDirectory() as tmp,patch('model_io.call',side_effect=TimeoutError('read timeout')) as api,patch('model_replay_runtime.time.sleep') as sleep,patch.dict(os.environ,{},clear=True):
            with self.assertRaisesRegex(RuntimeError,'5 attempts'):paid(Path(tmp),'x','system',{})
            self.assertEqual(api.call_count,5);self.assertEqual([v.args[0] for v in sleep.call_args_list],[2,4,8,16])
            records=[json.loads(p.read_text('utf8')) for p in (Path(tmp)/'calls').glob('*.json')]
            self.assertEqual(len(records),5);self.assertTrue(all(r['status']=='failed' and r['retryable'] for r in records))
            self.assertTrue(all(r['reasoning_tokens'] is None for r in records))

    def test_restart_recovers_only_unsettled_rows_and_keeps_archive_and_closed_prefix(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);state=json.dumps(dict(close_days=['2026-01-05'],cash=1234))
            with closing(sqlite3.connect(root/'training.sqlite')) as db,db:
                db.executescript('CREATE TABLE history(seq INTEGER PRIMARY KEY,id TEXT,at TEXT,kind TEXT,state TEXT); CREATE TABLE books(id TEXT PRIMARY KEY,state TEXT); CREATE TABLE trades(seq INTEGER PRIMARY KEY,book TEXT,day TEXT,body TEXT); CREATE TABLE decisions(book TEXT,id TEXT,body TEXT);')
                db.execute('INSERT INTO books VALUES(?,?)',('b','draft'))
                db.executemany('INSERT INTO history VALUES(?,?,?,?,?)',[(1,'b','x','CLOSE',state),(2,'b','y','FILL','draft')])
                db.executemany('INSERT INTO trades VALUES(?,?,?,?)',[(1,'b','2026-01-05','closed fill'),(2,'b','2026-01-06','draft fill')])
                db.execute('INSERT INTO decisions VALUES(?,?,?)',('b','d',json.dumps(dict(execute_day='2026-01-06'))))
            self.assertTrue(recover_prefix(root,'test'))
            with closing(sqlite3.connect(root/'training.sqlite')) as db:
                self.assertEqual(db.execute('SELECT state FROM books').fetchone()[0],state)
                self.assertEqual(db.execute('SELECT seq,body FROM trades').fetchall(),[(1,'closed fill')])
                self.assertEqual(db.execute('SELECT seq FROM history').fetchall(),[(1,)])
            archive=json.loads((root/'checks/unsettled-before-test.json').read_text('utf8'))
            self.assertEqual(archive['trades'][0][-1],'draft fill');self.assertEqual(len(archive['decisions']),1)
            self.assertTrue(recover_prefix(root,'again'));self.assertFalse((root/'checks/unsettled-before-again.json').exists())

    def test_stale_heartbeat_marks_progress_without_duplicate_worker(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);worker=root/'worker';worker.mkdir();now=datetime.now().astimezone()
            for name,value in [('worker-status.json',dict(status='running',pid=123,updated_at=now.isoformat())),('worker-heartbeat.json',dict(at=(now-timedelta(hours=3)).isoformat()))]:
                (worker/name).write_text(json.dumps(value),'utf8')
            (root/'config.json').write_text(json.dumps(dict(tasks=[dict(name='fixture',root=str(worker),kind='original')])),'utf8')
            with patch('model_replay_supervisor.alive',return_value=True),patch('model_supp11_reports.refresh'),patch('model_replay_supervisor.subprocess.Popen') as spawn:tick(root)
            spawn.assert_not_called();self.assertEqual(json.loads((worker/'progress.json').read_text('utf8'))['supervision']['status'],'停滞')

    def test_unknown_execution_and_T_fields_become_warnings_not_executable_fields(self):
        messages=[];raw=dict(scenarios=[dict(id='S1',actions=[dict(symbol='SZ000001',action='buy',target_weight=200,execution=dict(limit_price=10,alien='note')),dict(symbol='SZ000001',action='做T',sequence='sell_buy',quantity=100,unexpected='x',execution=dict(buy=dict(limit_price=9,unused=1),sell=dict(limit_price=10)))])])
        result=normalize(raw,'',bold=True,warn=messages.extend);actions=result['scenarios'][0]['actions']
        self.assertNotIn('alien',actions[0]['execution']);self.assertEqual(actions[0]['target_weight'],.4)
        self.assertNotIn('unexpected',actions[1]);self.assertNotIn('unused',actions[1]['execution']['buy']);self.assertTrue(messages)

if __name__=='__main__':unittest.main()
