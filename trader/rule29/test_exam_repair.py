"""Regression cases taken from the two failed unattended workers."""
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
import training_account
from types import SimpleNamespace
from unittest.mock import patch
import json
from model_real_checks import prose_scenarios
from model_prose_guards import feedback_errors
from model_exam import ModelAccount
from test_model_exam import bundle,Input,Tape,call,TZ

class RepairTests(unittest.TestCase):
    def test_costs_follow_all_archive_levels_and_deduplicate_reused_http(self):
        from model_exam_usage import write
        with TemporaryDirectory() as tmp:
            old=Path(tmp)/'old';middle=Path(tmp)/'middle';new=Path(tmp)/'new'
            for root in [old,middle,new]:(root/'calls').mkdir(parents=True)
            original=old/'calls/2026-01-05-original.json'
            record=dict(status='complete',model='mimo-v2.6-pro',usage=dict(prompt_tokens=100,completion_tokens=100,total_tokens=200))
            original.write_text(json.dumps(record),encoding='utf8')
            (old/'calls/2026-01-06-original.json').write_text(json.dumps(record),encoding='utf8')
            for root,source in [(middle,old),(new,middle)]:
                (root/'reuse-source.json').write_text(json.dumps(dict(root=str(source))),encoding='utf8')
                (root/'calls/2026-01-05-reused.json').write_text(json.dumps(dict(record,reused_from=str(original))),encoding='utf8')
            write(new,'2026-01-06',2)
            self.assertEqual(json.loads((new/'2日调用成本.json').read_text('utf8'))['calls'],2)
    def test_repeated_order_section_headers_do_not_create_six_scenarios(self):
        from model_real_checks import quote_scope_ok
        text='**S1 · 费半传导延续（55%）**\n前提：fixture\n**S2 · 高开兑现（28%）**\n前提：fixture\n**S3 · 银行切换（17%）**\n前提：fixture\n**S1（55%）：**\n订单一\n**S2（28%）：**\n订单二\n**S3（17%）：本支明确不买。**'
        self.assertEqual([r['probability'] for r in prose_scenarios(text)],[55,28,17])
        self.assertTrue(quote_scope_ok('订单一',text,'S1'));self.assertFalse(quote_scope_ok('订单一',text,'S2'))
        with self.assertRaises(ValueError):prose_scenarios(text.replace('**S1（55%）：**','**S1（65%）：**'))
    def test_intraday_probability_comes_from_current_prose_not_night_flash(self):
        from model_real_checks import probability_units
        rows=[dict(id='S1',probability=55),dict(id='S2',probability=30),dict(id='S3',probability=15)]
        text='S1（60%）\n前提：fixture\nS2（25%）\n前提：fixture\nS3（15%）\n前提：fixture'
        probability_units(rows,text,source_authoritative=True)
        self.assertEqual([r['probability'] for r in rows],[60,25,15]);self.assertTrue(rows[0]['compiler_notes'])
    def test_compaction_preserves_full_seat_names_and_does_not_add_absent_fields(self):
        from model_real_exam import compact_input_labels
        names=['国泰海通证券股份有限公司'+city+'证券营业部' for city in ['北京知春路','武汉紫阳东路','广州珠江新城','杭州西湖']]
        p={'龙虎榜':{'行':[['SZ000001',True,True,[[name,'?',1,['0']] for name in names]]]},'资料范围':'无未来'}
        packed=compact_input_labels(p);self.assertNotIn('执行可观察范围',packed);self.assertEqual(packed['资料范围'],'无未来')
        seats=packed['龙虎榜'];decoded=[]
        for row in seats['行'][0][3]:
            name=row[0]
            for token,full in seats['席位名替换表'].items():name=name.replace(token,full)
            decoded.append(name)
        self.assertEqual(decoded,names);self.assertEqual(compact_input_labels(packed),packed)
    def test_final_execution_fields_reduce_candidates_without_exceeding_limit(self):
        from model_real_exam import RealAccount
        class CandidateInput:
            input_budget=15000;evidence={}
            def build(self,*args):
                n=15100 if self.input_budget==15000 else 14000
                return dict(持仓成本=dict(positions=[]),body='x'*n),dict(decision_at='2026-01-01T20:00:00+08:00')
        with TemporaryDirectory() as tmp:
            a=RealAccount.__new__(RealAccount);a.out=Path(tmp);a.s={};a.input=CandidateInput();a.pro_system='fixture';a.configure_payload=lambda p,*args:p
            p,key=a.prepare_input(0,'2026-01-02',{},freeze=False)
            self.assertEqual(len(p['body']),14000);self.assertEqual(a.input.input_budget,15000)
    def test_confirmed_worker_repair_interruption_retries_once_and_keeps_original(self):
        from model_real_exam import paid
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'calls').mkdir();path=root/'calls/fixture.json'
            original=dict(status='interrupted',error_type='WorkerRepairRestart',system='fixture',payload={},model='mimo-v2.6-flash',thinking='disabled')
            path.write_text(json.dumps(original),encoding='utf8')
            with patch('model_io.call',return_value=({},dict(prompt_tokens=1,completion_tokens=1,total_tokens=2))) as call_model:paid(root,'fixture','fixture',{})
            self.assertEqual(call_model.call_count,1);self.assertEqual(json.loads(path.read_text('utf8'))['status'],'interrupted')
            from model_replay_runtime import call_path
            self.assertEqual(json.loads(call_path(root,'fixture-worker-repair-retry-1').read_text('utf8'))['status'],'complete')
    def test_inline_zero_position_declaration_is_not_defaulted_into_buy(self):
        from trader.plan_defaults import no_buy
        self.assertTrue(no_buy(dict(source_text='**S3 跳水破线 15%**｜认法：指数破线。动作：撤全部买单，空仓，仓位0%。失效：收复压力。')))
    def test_actual_bold_inline_titles_ignore_later_position_percentages(self):
        text='**S1 抢筹共振 55%**｜前提：已换手。动作：试错10%、尾盘加至20%；仓位≤45%。\n**S2 高开兑现 30%**｜认法：量比<0.9；仓位≤20%，尾盘单撤销。\n**S3 跳水破线 15%**｜认法：跌停>20；仓位0%。'
        self.assertEqual([r['probability'] for r in prose_scenarios(text)],[55,30,15])
    def test_actual_unbold_titles_ignore_later_gap_percentages(self):
        text='S1 主升加速 45%：前提=竞价gap≤8%。\nS2 高开兑现 35%：前提=高开≥5%。\nS3 系统退潮 20%：仓位5%。'
        self.assertEqual([r['probability'] for r in prose_scenarios(text)],[45,35,20])
    def test_rebound_win_rate_is_not_rebound_price_return(self):
        p=dict(打法反馈=dict(values=dict(floor_rebound_t1_price_return=.009081,floor_rebound_success_rate=.333)))
        self.assertEqual(feedback_errors('地板反核胜率仅33.3%。',p),[])
        self.assertTrue(feedback_errors('地板反核次日收益-0.91%。',p))
    def test_real_final_report_accepts_exam_rows_metadata(self):
        class ExamTape(Tape):
            def read(self,*args):
                result=super().read(*args);self.audit[-1]['rows']=self.audit[-1].pop('native_rows');return result
        original=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                b=bundle();a=ModelAccount(b,Path(tmp),datetime.now(TZ),end='2024-01-03',call=call,input_factory=Input)
                try:result=a.run_exam(ExamTape(b))
                finally:
                    if a.cm is not None:a.cm.__exit__(None,None,None);a.cm=None
                self.assertEqual(result['sessions'],2);self.assertEqual(result['successful_sessions'],2);self.assertEqual(result['status'],'complete')
        finally:training_account.BOOK=original

if __name__=='__main__':unittest.main()
