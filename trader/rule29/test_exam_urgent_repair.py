"""Owner 11/9 regressions: warnings never skip the trading day."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import json,unittest
from datetime import datetime
import training_account
from test_model_exam import bundle,Input,Tape,call,TZ
from model_exam_repair import fit_input,JSONConversionFailure
from model_real_exam import RealAccount
from model_eight_exam import EightAccount
from model_exam import ModelAccount


class Accepted(Exception):pass


class UrgentRepairTests(unittest.TestCase):
    def test_order_range_normalization_keeps_real_limits_and_predicates(self):
        from model_conversion_shape import normalize
        from trader.conditions import normalize as executable
        guard=dict(field='price',op='gte',value=9.5)
        actions=[dict(action=side,symbol='SZ000001',execution=dict(type='limit',start='09:30',end='14:50',limit_price=price,limit_range=[9.8,10.2],when=[guard])) for side,price in [('buy',None),('reduce',None),('sell',10.1)]]
        raw=dict(scenarios=[dict(id='S1',probability=100,actions=actions)])
        result=normalize(raw,'')
        converted=result['scenarios'][0]['actions']
        self.assertEqual([a['execution']['limit_price'] for a in converted],[10.2,9.8,10.1])
        for action in converted:
            self.assertNotIn('limit_range',action['execution'])
            self.assertEqual(executable(action)['execution']['when'],[guard])
        self.assertEqual(raw['scenarios'][0]['actions'][0]['execution']['limit_range'],[9.8,10.2])

    def test_two_leg_ranges_keep_buy_sell_direction(self):
        from model_conversion_shape import normalize
        action=dict(action='做T',symbol='SZ000001',execution=dict(buy=dict(limit_range=[9.5,9.8]),sell=dict(limit_range=[10.2,10.5])))
        result=normalize(dict(scenarios=[dict(id='S1',actions=[action])]),'')
        legs=result['scenarios'][0]['actions'][0]['execution']
        self.assertEqual(legs['buy'],dict(limit_price=9.8));self.assertEqual(legs['sell'],dict(limit_price=10.2))

    def test_missing_reasons_recover_only_from_original_labeled_lists(self):
        from model_conversion_shape import normalize
        text='## 六、多空\n**看多≥2条**：\n1. 原看多甲\n2. 原看多乙\n\n**看空≥2条**：\n1. 原看空甲\n2. 原看空乙\n## 七、剧本\n1. 不是理由'
        result=normalize({},text)
        self.assertEqual(result['bullish'],['1. 原看多甲','2. 原看多乙'])
        self.assertEqual(result['bearish'],['1. 原看空甲','2. 原看空乙'])
        split=normalize(dict(bullish=['①甲；②乙；③丙'],bearish=[]),'无多空原句')
        self.assertEqual(len(split['bullish']),3);self.assertEqual(split['bearish'],[])
        self.assertEqual(normalize({},'## 看多：\n1. 只有一条')['bullish'],[])

    def test_mapped_bundle_preserves_numpy_values_layout_and_shared_arrays(self):
        import numpy as np,pickle
        from model_bundle_cache import prepare,load
        with TemporaryDirectory() as tmp:
            root=Path(tmp);a=np.arange(120,dtype='float64').reshape(10,12)
            original=dict(c=a,f=np.asfortranarray(a),nested=dict(mask=a>30),alias=a)
            source=root/'bundle.pkl';source.write_bytes(pickle.dumps(original,protocol=5));prepare(source,root/'mapped');loaded=load(root/'mapped')
            for name in ['c','f']:np.testing.assert_array_equal(original[name],loaded[name]);self.assertFalse(loaded[name].flags.writeable)
            np.testing.assert_array_equal(original['nested']['mask'],loaded['nested']['mask']);self.assertIs(loaded['c'],loaded['alias'])
            del loaded
            import gc
            gc.collect()
    def test_native_matcher_voids_only_illegal_orders(self):
        saved=training_account.BOOK
        try:
            with TemporaryDirectory() as tmp:
                b=bundle();a=ModelAccount(b,Path(tmp),datetime.now(TZ),end='2024-01-03',call=call,input_factory=Input)
                try:
                    a.run_exam(Tape(b),until='2024-01-02');a.open()
                    a.__class__=EightAccount
                    t=b['days'].index('2024-01-02');symbol=a.trades[0]['symbol']
                    filled=next(o for o in a.orders if o['symbol']==symbol and o['status']=='filled')
                    invalid=deepcopy(filled);invalid.update(id='bad-band',status='pending');invalid['execution']['limit_price']=999.
                    sell=deepcopy(filled);sell.update(id='bad-t1',status='pending',action='sell',target_weight=0.)
                    good=deepcopy(filled);good.update(id='good',status='pending',exam_validity_ready=False)
                    a.s['orders'].extend([invalid,sell,good]);a.void_order=lambda o,at,reason:EightAccount.void_order(a,o,at,reason)
                    row=Tape(b).read(symbol,t)[1]['sell'].iloc[0].to_dict()
                    EightAccount.start_bar(a,t,'sell',symbol,row)
                    self.assertEqual(invalid['status'],'void');self.assertEqual(sell['status'],'void');self.assertEqual(good['status'],'pending')
                    self.assertEqual(sell['reason'],'T1_or_bonus_not_sellable');self.assertTrue(a.s['lots'])
                    self.assertEqual(len((a.out/'order-rejections.jsonl').read_text('utf8').splitlines()),2)
                finally:
                    if a.cm is not None:a.cm.__exit__(None,None,None);a.cm=None
        finally:training_account.BOOK=saved
    def test_prose_warnings_and_conflicts_do_not_rewrite_or_skip(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'checks').mkdir()
            a=EightAccount.__new__(EightAccount);a.out=root;a.s=dict(lots=[]);a.input=SimpleNamespace(fact_registry={})
            payload=dict(交易日='2026-01-05',执行字段就绪=dict(指数=[],市场计数=False))
            a.prepare_input=lambda *x:(payload,dict(decision_at='2026-01-04T21:05:00+08:00'))
            a.compile_context=lambda *x:{};a.compilation_payload=lambda cp,text:cp
            a.compile_answer=lambda raw,*x:raw;a.conversion_checks=lambda *x:(['限价与原句不一致'],[dict(symbol='SZ000001',reason='看空却买')])
            a._register_call=lambda *x:None;a.flush=lambda *x:(_ for _ in ()).throw(Accepted())
            paid=lambda *x,**kw:('当日卖出；MA5写错',dict(model='fixture')) if kw.get('prose') else ({},dict(model='fixture'))
            valid=dict(scenarios=[dict(recognition=[dict(clock_only=True)],invalidations=[])])
            with patch('model_real_exam.paid',side_effect=paid) as calls,patch('model_real_exam.fact_errors',return_value=['MA5错']),patch('model_real_exam.prose_errors',return_value=['当日卖']),patch.object(a,'contract_errors',return_value=[]),patch('model_real_exam.restore_and_validate',return_value=valid),patch('model_real_exam.screenplay.clause_members',return_value=[]):
                with self.assertRaises(Accepted):RealAccount.plan(a,0,'2026-01-05')
                self.assertEqual(calls.call_count,2)
            self.assertEqual(len(a.daily_warnings['2026-01-05']),4)

    def test_json_conversion_uses_two_flash_then_one_pro(self):
        with TemporaryDirectory() as tmp:
            a=EightAccount.__new__(EightAccount);a.out=Path(tmp);(a.out/'checks').mkdir();a.s=dict(lots=[]);a.input=SimpleNamespace(fact_registry={})
            a.prepare_input=lambda *x:(dict(执行字段就绪={}),dict(decision_at='2026-01-04T21:05:00+08:00'))
            a.compile_context=lambda *x:{};a.compilation_payload=lambda cp,text:cp;a._register_call=lambda *x:None
            a.compile_answer=lambda *x:(_ for _ in ()).throw(ValueError('bad JSON schema'))
            with patch('model_real_exam.paid',return_value=({},dict(model='fixture'))) as calls,patch('model_real_exam.fact_errors',return_value=[]),patch('model_real_exam.prose_errors',return_value=[]),patch.object(a,'contract_errors',return_value=[]):
                with self.assertRaises(JSONConversionFailure):RealAccount.plan(a,0,'2026-01-05')
            self.assertEqual(calls.call_count,4)
            self.assertEqual(calls.call_args_list[-1].kwargs['model_id'],'mimo-v2.6-pro')

    def test_pro_json_fallback_thinks_and_keeps_output_budget(self):
        from model_real_exam import paid
        with TemporaryDirectory() as tmp,patch('model_io.call',return_value=({},dict(prompt_tokens=2,completion_tokens=3,total_tokens=5))) as invoke:
            answer,record=paid(Path(tmp),'final','fixture',{},model_id='mimo-v2.6-pro')
            self.assertEqual(record['thinking'],'enabled');self.assertEqual(record['max_completion_tokens'],131072)
            self.assertTrue(invoke.call_args.kwargs['json_output'])

    def test_shape_normalization_keeps_text_extracts_prose_and_clamps_weight(self):
        from model_conversion_shape import normalize
        warnings=[]
        raw=dict(story=['事实'],action_sources=[dict(branch=0,index=0,quote='fixture'),dict(branch=3,index=0,quote='越界')],scenarios={'S1':dict(probability='60%',recognition='站稳后买',actions=[dict(symbol='SZ000001',action='buy',target_weight=1.2,validation='仅据原文')]),'S2':dict(probability=40,actions=[])})
        text='立场：谨慎\nS1（60%）\n前提：fixture\nS2（40%）\n前提：fixture\n对不上号：观望，出现确认再买。'
        result=normalize(raw,text,warn=warnings.extend)
        self.assertEqual(result['stance'],'谨慎');self.assertTrue(result['unmatched']['buy_when']);self.assertEqual(result['story'][0]['fact'],'事实')
        self.assertEqual(result['scenarios'][0]['recognition'],[dict(text='站稳后买')]);self.assertEqual(result['scenarios'][0]['actions'][0]['target_weight'],.3);self.assertTrue(warnings)
        self.assertEqual([r['branch'] for r in result['action_sources']],['S1'])

    def test_trimmed_three_column_seat_summary_compacts_without_index_error(self):
        from model_real_exam import compact_input_labels
        original={'龙虎榜':{'列':['代码','前日记录','覆盖完整'],'行':[['SZ000001',True,True]]}}
        self.assertEqual(compact_input_labels(original),original)

    def test_peer_failure_flag_does_not_stop_a_healthy_version(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);shared=root/'shared';shared.mkdir();(shared/'failure-threshold.json').write_text('{}',encoding='utf8')
            account=ModelAccount.__new__(ModelAccount);account.out=root;account.warnings_only=True;account.unattended=True;account.reviews=[];account.reused_sources=[];account.resume_from=None;account.equity=[];account.b=dict(days=['2026-01-05']);account.period=('2026-01-05','2026-11-06')
            (root/'comparison-config.json').write_text(json.dumps(dict(out=str(shared))),encoding='utf8')
            account.run_session=lambda *x:(_ for _ in ()).throw(Accepted())
            with self.assertRaises(Accepted):account.run_exam(SimpleNamespace(audit=[]))

    def test_input_trimming_priority_preserves_inventory_and_numeric_facts(self):
        symbols=['SZ000001','SZ000002','SZ000003'];key=dict(assets={s:s for s in symbols},scales={s:1 for s in symbols},candidate_symbols=symbols)
        p=dict(历史对标='x'*3000,做T可卖旧仓='t'*3000,龙虎榜='l'*3000,个股事实=dict(行=[[s,10.12,9.56] for s in symbols]),持仓成本=dict(positions=[dict(symbol=symbols[-1],quantity=100,average_cost=9.56)]))
        packed,k=fit_input(p,key,dict(lots=[dict(symbol=symbols[-1])]),'',500)
        self.assertEqual(packed['输入裁剪'][:3],['历史对标','做T可卖旧仓','龙虎榜明细'])
        self.assertEqual(packed['持仓成本'],p['持仓成本']);self.assertEqual(packed['个股事实'],p['个股事实'])
        self.assertEqual(len(k['assets']),3);self.assertIn('历史对标',p)

    def test_failure_rate_stops_at_twenty_and_warn_only_days_do_not_count(self):
        for failures,stops in [(2,False),(3,True)]:
            with self.subTest(failures=failures),TemporaryDirectory() as tmp:
                a=ModelAccount.__new__(ModelAccount);a.out=Path(tmp);a.warnings_only=True;a.unattended=True;a.version='fixture';a.resume_from=None
                days=[f'2026-01-{i:02}' for i in range(1,22)];a.b=dict(days=days);a.period=(days[0],days[-1]);a.equity=[];a.reviews=[];a.reused_sources=[];a.trades=[];a.model_calls=[];a.report=lambda *x:(_ for _ in ()).throw(Accepted())
                a.checkpoint_performance=lambda:{}
                def session(t,day,reader,review):
                    if t==20:raise Accepted()
                    row=dict(day=day,equity=1e7);a.equity.append(row)
                    a.reviews.append(dict(day=day,warnings_count=9,**(dict(session_error='bad JSON') if t<failures else {})))
                    return {}
                a.run_session=session
                with patch('model_exam_usage.write',return_value={}):
                    if stops:self.assertEqual(a.run_exam(SimpleNamespace(audit=[]))['status'],'stopped_attention')
                    else:
                        with self.assertRaises(Accepted):a.run_exam(SimpleNamespace(audit=[]))
                self.assertEqual((a.out/'failure-threshold.json').exists(),stops)

if __name__=='__main__':unittest.main()
