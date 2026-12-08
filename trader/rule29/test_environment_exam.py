from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch
from model_environment_exam import officer,COMMON_PRO,digest,ROOT


class OfficerTests(TestCase):
    def test_visible_waits_for_single_producer_instead_of_duplicating_call(self):
        import json
        with TemporaryDirectory() as tmp:
            root=Path(tmp);shared=root/'shared';(shared/'environment').mkdir(parents=True);(root/'hidden').mkdir()
            (root/'hidden/worker-status.json').write_text(json.dumps(dict(status='running')),encoding='utf8')
            def complete(_):(shared/'environment/2026-01-05.json').write_text(json.dumps(dict(body='original')),encoding='utf8')
            with patch('model_environment_exam.time.sleep',side_effect=complete),patch('model_environment_exam.paid') as invoke:
                result=officer(shared,'2026-01-05',{},self.phase(),wait_for_producer=True)
            self.assertEqual(result['body'],'original');invoke.assert_not_called()
    def test_supplement_ten_records_unbounded_pro_input_without_old_cap(self):
        import json
        from model_real_exam import paid
        with TemporaryDirectory() as tmp,patch('model_io.call',return_value=('fixture',dict(prompt_tokens=1,completion_tokens=1,total_tokens=2))):
            root=Path(tmp);(root/'run-config.json').write_text(json.dumps(dict(input_policy='v31-supp10-unbounded')),encoding='utf8')
            answer,record=paid(root,'long','fixture',dict(market='x'*20000),prose=True)
            self.assertGreater(record['input_bytes'],15000);self.assertEqual(answer,'fixture')
    def phase(self):return dict(day='2026-01-02',phase_label='修复',max_consecutive=5,first_board=40,ge2_count=15,ge3_count=5,ge5_count=1,promo_pool=20,promo_rate=.2,seal_rate=.7,ladder_completeness=.75)
    def test_one_pro_json_call_four_fields_and_no_account_information(self):
        raw=dict(phase=dict(label='错标签',reason='修复但不空仓'),alignment=dict(label='背离',reason='指数弱而梯队修复'),playbooks=['分歧低吸','做T'],turn=['沪深300站上4000再转主升'])
        with TemporaryDirectory() as tmp,patch('model_environment_exam.paid',return_value=(raw,dict(call_identity='fixture'))) as invoke:
            result=officer(Path(tmp),'2026-01-05',dict(持仓成本='private',昨日对账='private',交易日='2026-01-05'),self.phase())
            self.assertEqual(invoke.call_count,1);self.assertEqual(invoke.call_args.kwargs['model_id'],'mimo-v2.6-pro')
            self.assertNotIn('持仓成本',invoke.call_args.args[3]);self.assertLessEqual(result['output_bytes'],1024)
            self.assertEqual(result['body']['phase']['label'],'修复');self.assertEqual(set(result['body']),{'phase','alignment','playbooks','turn'})
            officer(Path(tmp),'2026-01-05',{},self.phase());self.assertEqual(invoke.call_count,1)
    def test_officer_may_not_order_cash_exit(self):
        raw=dict(phase=dict(reason='建议空仓'),playbooks=['分歧低吸'])
        with TemporaryDirectory() as tmp,patch('model_environment_exam.paid',return_value=(raw,{})):
            with self.assertRaisesRegex(ValueError,'越权'):officer(Path(tmp),'2026-01-05',{},self.phase())

    def test_cautious_gain_uses_actual_feasible_control_fills_only(self):
        import numpy as np
        from model_environment_report import exposure_attribution
        bundle=dict(symbols=['SZ000001'],days=['2026-01-05'],data=dict(close=np.array([[9.]]),factor=np.ones((1,1))))
        hidden=[dict(equity=dict(day='2026-01-05'),trades=[dict(side='buy',symbol='SZ000001',quantity=100,price=10,order_id='actual')],positions=[dict(symbol='SZ000001',quantity=100)])]
        visible=[dict(positions=[],trades=[])]
        result=exposure_attribution(hidden,visible,bundle);self.assertEqual(result['prudence_gain_yuan'],100.);self.assertEqual(result['missed_gain_yuan'],0.)
        hidden[0]['trades']=[];self.assertEqual(exposure_attribution(hidden,visible,bundle)['prudence_gain_yuan'],0.)

    def test_future_raw_perturbation_keeps_available_quote_identical(self):
        from datetime import datetime
        from model_environment_followup import raw_variant
        point=datetime.fromisoformat('2026-11-10T10:00:00+08:00')
        rows=[dict(received_at='2026-11-10T09:59:00+08:00',close=10),dict(received_at='2026-11-10T10:01:00+08:00',close=11)]
        changed=raw_variant(rows,point,'perturb');self.assertEqual(changed[0],rows[0]);self.assertNotEqual(changed[1]['close'],rows[1]['close']);self.assertEqual(rows[1]['close'],11)
        self.assertEqual(len(raw_variant(rows,point,'truncate')),1)

if __name__=='__main__':main()
