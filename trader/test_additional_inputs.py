import unittest
import pandas as pd
from .additional_inputs import disclosed_financial,seats,analogues,futures_basis,known_j_cases,analogue_input

class AdditionalTests(unittest.TestCase):
    def test_j_quotes_and_each_outcome_have_separate_clocks(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        cutoff='2026-08-10T21:05:00+08:00'
        case=dict(日期='2026-08-03',可用自='2026-08-03T21:00:00+08:00',历史对标='2024-09-24',原话来源='fixture',
            J原话=[dict(时间='2026-08-03T20:00:00+08:00',原话='分歧低吸的事前类比',消息键='q1')],
            后来实际怎么走=dict(走势=[dict(代码='SZ000001',交易日后={'1':{'收盘变化%':2,'可用自':'2026-08-04T15:00:00+08:00'},'5':{'收盘变化%':99,'可用自':'2026-08-11T15:00:00+08:00'}})]),含后验种子='不能输入后来的结论')
        same=dict(case,日期='2026-08-10')
        with TemporaryDirectory() as folder:
            path=Path(folder)/'cases.jsonl';path.write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in (case,same)),'utf8')
            rows=known_j_cases(path,cutoff,signal_day='2026-08-10');self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['known_outcomes'],[['SZ000001',{'1':2}]])
            packed=json.dumps(analogue_input({'rows':[]},cutoff,rows),ensure_ascii=False,separators=(',',':'))
            self.assertLessEqual(len(packed.encode()),1000);self.assertNotIn('后验种子',packed);self.assertNotIn('99',packed)
    def test_financial_disclosure_dates_and_ambiguous_versions(self):
        f=pd.DataFrame([dict(ann_date='20260105',end_date='20251231',netprofit_yoy=100,tr_yoy=20),dict(ann_date='20251020',end_date='20250930',netprofit_yoy=3,tr_yoy=2)])
        self.assertEqual(disclosed_financial(f,'2026-01-05T21:05:00+08:00')['period'],'20250930')
        self.assertEqual(disclosed_financial(f,'2026-01-06T00:00:00+08:00')['netprofit_yoy_pct'],100)
        g=pd.concat([f,pd.DataFrame([dict(ann_date='20260105',end_date='20251231',netprofit_yoy=50,tr_yoy=20)])])
        self.assertIn('矛盾',disclosed_financial(g,'2026-01-06T21:05:00+08:00')['status'])
    def test_institutional_generic_names_are_not_same_actor_repeats(self):
        f=pd.DataFrame([dict(ts_code='000001.SZ',trade_date=d,exalter=n,side='0') for d in ('20260105','20260106') for n in ('机构专用','某营业部')])
        r=seats(f,'SZ000001','2026-01-06',['2026-01-05','2026-01-06'])
        by={x['seat']:x for x in r['rows']}
        self.assertIsNone(by['机构专用']['previous5_sessions']);self.assertEqual(by['某营业部']['previous5_sessions'],2)
        self.assertIn('身份缺',by['某营业部']['category'])
        r=seats(f,'SZ000001','2026-01-06',['2026-01-02','2026-01-05','2026-01-06'])
        self.assertFalse(r['previous5_coverage_complete']);self.assertTrue(all(x['previous5_sessions'] is None for x in r['rows']))
        mapping={'某营业部':dict(category='量化',research_label=True,available_at='2026-01-06T22:00:00+08:00',source='dated primary report')}
        before=seats(f,'SZ000001','2026-01-06',['2026-01-05','2026-01-06'],classifications=mapping,as_of='2026-01-06T21:05:00+08:00')
        after=seats(f,'SZ000001','2026-01-06',['2026-01-05','2026-01-06'],classifications=mapping,as_of='2026-01-06T22:05:00+08:00')
        self.assertIn('身份缺',next(r for r in before['rows'] if r['seat']=='某营业部')['category'])
        self.assertEqual(next(r for r in after['rows'] if r['seat']=='某营业部')['category'],'量化（报道标签）')
    def test_analogue_outcomes_are_matured_and_future_rows_have_no_effect(self):
        days=pd.bdate_range('2024-01-01',periods=80).strftime('%Y-%m-%d');index=pd.DataFrame(dict(day=days,close=[100+i*.3+(i%7) for i in range(80)]));index['high']=index.close+2;index['low']=index.close-2
        feedback=pd.DataFrame(dict(day=days,yesterday_limit_premium=[i%5/100 for i in range(80)]))
        day=days[60];r=analogues(index,feedback,day)
        self.assertEqual(len(r['rows']),3)
        self.assertTrue(all(list(days).index(x['day'])+5<=60 for x in r['rows']))
        index.loc[index.day.gt(day),'close']=1e9
        self.assertEqual(r,analogues(index,feedback,day))
    def test_basis_uses_same_day_native_close_and_unexpired_contract(self):
        c=pd.DataFrame([dict(ts_code='IF2601.CFX',list_date='20251101',delist_date='20260116')]);f=pd.DataFrame([dict(ts_code='IF2601.CFX',trade_date='20260105',close=4010)]);i=pd.DataFrame([dict(day='2026-01-05',close=4000)])
        self.assertEqual(futures_basis(f,i,'2026-01-05',c)['points'],10)
        self.assertIn('缺',futures_basis(f,i,'2026-01-06',c)['status'])
        far=pd.DataFrame([dict(ts_code='IF2612.CFX',list_date='20260101',delist_date='20261218')])
        self.assertIn('不能把远月当近月',futures_basis(f,i,'2026-01-05',far)['status'])
