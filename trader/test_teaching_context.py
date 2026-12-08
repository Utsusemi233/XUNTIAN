"""Three dated J notes and an essence; actual availability bounds all reading."""
from datetime import datetime
from pathlib import Path
import json
import os
import tempfile
import unittest

from trader.teaching_context import read_teaching_context,ESSENCE_MAX_BYTES
from trader import daily_plan
from trader.prompt_projection import project,expand,compact_json

AT=datetime.fromisoformat('2026-11-07T00:30:00+08:00')


class TeachingWindow(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.book=self.root/'J解读本.md';(self.root/'逐日').mkdir()
        self.write(self.book,'# J精华\n\n模型解读：待确认。\n\n## Owner的纠正\n  原字句优先。\n')

    def tearDown(self):self.temp.cleanup()

    def write(self,path,body,at=None):
        path.write_text(body,encoding='utf8');stamp=(at or AT).timestamp()-1
        os.utime(path,(stamp,stamp))

    def read(self):return read_teaching_context(self.book,AT,decision_day='2026-11-06')

    def test_exact_three_calendar_dates_and_literal_owner_priority(self):
        for day in ('2026-08-24','2026-11-03','2026-11-04','2026-11-05','2026-11-06'):
            self.write(self.root/'逐日'/f'{day}.md',f'# {day}\n- {day}T14:00:00+08:00｜J｜消息ID 928263807:7680753173988503777｜原话。\n')
        result=self.read();self.assertEqual(result['projection']['requested_days'],['2026-11-04','2026-11-05','2026-11-06'])
        self.assertEqual(result['missing_days'],[])
        self.assertNotIn('2026-08-24',result['body']);self.assertNotIn('2026-11-03',result['body'])
        self.assertIn('模型解读：待确认。',result['body']);self.assertIn('  原字句优先。',result['body'])
        self.assertEqual(expand(project({'owner_teaching':result})),{'owner_teaching':result})
        self.assertTrue(daily_plan.today_j(dict(day='2026-11-06',owner_teaching=result)))

    def test_large_legacy_book_is_omitted_not_repackaged(self):
        marker='旧整本历史不能换字段继续发送。'
        self.write(self.book,marker*(ESSENCE_MAX_BYTES//len(marker)+1))
        result=self.read()
        self.assertEqual(result['essence']['status'],'essence_exceeds_20KB')
        self.assertEqual(result['body'],'');self.assertNotIn(marker,str(result))
        self.assertEqual(result['missing_days'],['2026-11-04','2026-11-05','2026-11-06'])

    def test_later_price_outcomes_cannot_reenter_an_earlier_decision(self):
        path=self.root/'逐日/2026-11-06.md'
        self.write(path,'原话和后来才补齐的次日最高最低收盘。',datetime.fromisoformat('2026-11-09T16:00:00+08:00'))
        result=self.read();self.assertNotIn('次日最高',result['body'])
        self.assertEqual(result['daily_notes'][-1]['status'],'not_available_at_this_cutoff')
        self.write(path,'观察结果可用时间：2026-11-09T16:00:00+08:00\n未来价格结果。')
        result=self.read();self.assertNotIn('未来价格结果',result['body'])
        self.assertEqual(result['daily_notes'][-1]['status'],'content_not_yet_visible')

    def test_historical_methods_and_prior_day_notes_are_not_today_j(self):
        self.write(self.root/'逐日/2026-11-04.md','J历史经验，消息ID 928263807:7680753173988503777。')
        teaching=self.read();context=dict(day='2026-11-06',owner_teaching=teaching,materials={})
        self.assertFalse(daily_plan.today_j(context));self.assertTrue(daily_plan.received_group(context))
        context.update(account={},universe=[],environment={})
        parts=daily_plan.sections(context,dict(actions=[],diary=[],daily_plan=dict(group_learning=['2026-11-04：保留当日语境。'])),dict(execute_day='2026-11-09'))
        text=str(parts);self.assertIn('2026-11-05缺可用笔记',text);self.assertIn('2026-11-04：保留当日语境。',text)
        self.assertIn('当日J摘要尚未到达',text)
        self.write(self.root/'逐日/2026-11-06.md','本日整理的历史建议。\n- 2026-08-03T15:00:00+08:00｜J｜消息ID 928263807:7680753173988503777｜旧原话。')
        context['owner_teaching']=self.read()
        self.assertFalse(daily_plan.today_j(context))


class PayloadEncoding(unittest.TestCase):
    def test_nested_stock_and_parameter_columns_keep_all_values(self):
        rows=[dict(symbol='SH'+str(i),daily={f'metric{k}':i+k/10 for k in range(9)},
            state_scenarios=[dict(parameter_id='p'+str(k),state='观察',source='explicit source retained',
                strength_known=None,sector_id='tag:'+str(i)) for k in range(4)]) for i in range(60)]
        payload=dict(rows=rows,types=[False,0,1,1.0,None,{},dict(unknown=None)])
        encoded=project(payload);text=compact_json(encoded)
        self.assertIn('column_values',text);self.assertIn('$slices',text)
        self.assertLess(len(text),len(compact_json(payload)))
        self.assertEqual(json.dumps(expand(encoded),sort_keys=True),json.dumps(payload,sort_keys=True))

    def test_original_marker_fields_are_literal_data(self):
        payload=dict(rows=[{'$table':{'actual':'source field'}},{'$slices':None},{'$literal':[1,2]}])
        self.assertEqual(expand(project(payload)),payload)
        self.assertEqual(expand(project({'rows':[{'$table':None}]*3})),{'rows':[{'$table':None}]*3})

    def test_prior_row_tables_still_decode(self):
        old=dict(encoding='prior encoding',data={'rows':{'$table':dict(columns=['rank','number'],
            common={'status':None},rows=[[False,1],[0,1.0]])}})
        self.assertEqual(compact_json(expand(old)),compact_json({'rows':[
            dict(status=None,rank=False,number=1),dict(status=None,rank=0,number=1.0)]}))


if __name__=='__main__':unittest.main()
