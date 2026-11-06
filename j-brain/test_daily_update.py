"""Offline delivery, source clocks and replay checks; no API calls or production writes."""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import daily_update as live
import label_days
from data_pipeline import TZ, UID

AT=datetime.fromisoformat('2026-11-09T20:22:00+08:00')


class Clock(datetime):
    @classmethod
    def now(cls,tz=None):return AT.astimezone(tz) if tz else AT.replace(tzinfo=None)


def source():
    items=[
        dict(ref='J1',speaker='J',published_at='2026-11-08T21:00:00+08:00',text='补收原话A',source_ids=['100000001:200000001'],media=[]),
        dict(ref='M2',speaker='同学',published_at='2026-11-09T13:59:00+08:00',text='同学问题B',source_ids=['100000001:200000002'],media=[]),
        dict(ref='J3',speaker='J',published_at='2026-11-09T14:00:00+08:00',text='J答复C',source_ids=['100000001:200000003'],media=[])]
    for item in items:item.update(forwarded=False,recalled=False,reply_to_ref=None)
    return dict(day='2026-11-09',prepared_at='2026-11-09T20:20:00+08:00',items=items,
        j_original_messages=2,j_input_messages=2,discussion_input_messages=1,missing_media=[],
        annotations=[],
        new_source_ids=[s for r in items for s in r['source_ids']])


def result():
    return dict(summary='测试当日学习',decision_improvements=['保留原话日期'],
        forecasts=[dict(source_refs=['J1'],target='测试对象',claim='测试条件',horizon='下一个交易日',tone='条件',interpretation='条件未满足先等')],
        experiences=[dict(source_refs=['J3'],lesson='测试经验',decision='测试决定',destination='守则建议')],
        discussions=[dict(question_refs=['M2'],answer_refs=['J3'],interpretation='测试问答',lesson='有原话才解释')],
        slang=[dict(source_refs=['J3'],term='测试词',question_for_owner='待带教')],
        annotation_corrections=[],unresolved=[],revisions=[],
        plan_learning=[dict(source_refs=['J1'],summary='补收只保留原日期')])


def payload():
    return dict(day='2026-11-09',model=live.PRO_MODEL,source=source(),result=result(),usage={'total_tokens':12},
        generated_at=AT.isoformat(),input_cutoff='2026-11-09T14:00:00+08:00')


BOOK='''# J 解读本
历史消化进度：已消化到 2026-08-07，剩余 59 个历史交易日。
## 三、Owner的纠正
此条件只适用于量化票，不适用于所有主线。
## 历史逐日解读｜2026-08-07（待确认）
**1. 待确认**
- 2026-08-07T15:00:00+08:00｜J｜消息ID：100000001:199999999｜旧原话
旧模型解释保留。
'''


class DailyUpdateTests(unittest.TestCase):
    def setUp(self):
        hook=patch.object(live,'refresh_followups',return_value={'status':'offline_fixture'})
        hook.start();self.addCleanup(hook.stop)

    def test_publish_replay_preserves_history_owner_and_other_teachers(self):
        with TemporaryDirectory() as folder,patch.object(live,'datetime',Clock):
            root=Path(folder);book=root/'book.md';book.write_text(BOOK,'utf8');signals=root/'teacher-signals'
            path=signals/'2026-11-09.json';signals.mkdir()
            other=dict(speaker='靳卫萍',id='keep-jin',summary='原有摘要')
            public=[dict(speaker='李大霄',summary='原有公开材料')]
            path.write_text(json.dumps(dict(day='2026-11-09',public_summaries=public,sanitized_summaries=[other],li_alert={'keep':True})),'utf8')
            raw=payload()
            raw['result']['plan_learning'].append(dict(source_refs=['M2','J3'],summary='问答是群讨论，不归作J独立观点'))
            label=live.compatible_label(raw,BOOK)
            live.publish(label,book=book,signals=signals)
            note=root/'逐日/2026-11-09.md'
            once=book.read_text('utf8');note_once=note.read_text('utf8');packet=path.read_text('utf8')
            live.publish(label,book=book,signals=signals)
            self.assertEqual(book.read_text('utf8'),once)
            self.assertEqual(path.read_text('utf8'),packet)
            self.assertTrue(once.startswith(BOOK.rstrip()))
            self.assertEqual(once,BOOK)
            self.assertEqual(note.read_text('utf8'),note_once)
            self.assertEqual(note_once.count(live.marker('2026-11-09')),1)
            row=json.loads(packet)
            self.assertIn(other,row['sanitized_summaries']);self.assertEqual(row['public_summaries'],public)
            self.assertEqual(row['li_alert'],{'keep':True})
            self.assertEqual([r['speaker'] for r in row['sanitized_summaries'][1:]],['J','会员群汇总'])

    def test_late_source_keeps_its_publication_date_and_actual_visibility(self):
        with TemporaryDirectory() as folder,patch.object(live,'datetime',Clock):
            root=Path(folder);book=root/'book.md';book.write_text(BOOK,'utf8')
            raw=payload()
            raw['result']['forecasts'][0]['reasoning_chain']='J3今天的回答是昨天判断的理由'
            raw['result']['forecasts'][0]['reasoning_source_refs']=['J3']
            label=live.compatible_label(raw,BOOK)
            live.publish(label,book=book,signals=root/'teacher-signals')
            note=(root/'逐日/2026-11-09.md').read_text('utf8')
            self.assertNotIn('J3今天的回答是昨天判断的理由',note)
            self.assertIn('模型混入后来的解释',note)
            self.assertEqual(label['可检验预判'][0]['published_at'],'2026-11-08T21:00:00+08:00')
            self.assertEqual(label['可检验预判'][0]['interpretation_available_at'],AT.isoformat())
            row=json.loads((root/'teacher-signals/2026-11-09.json').read_text('utf8'))['sanitized_summaries'][0]
            self.assertEqual(row['published_at'],'2026-11-08T21:00:00+08:00')
            self.assertEqual(row['observed_at'],'2026-11-09T20:20:00+08:00')
            self.assertEqual(row['available_at'],AT.isoformat())
            self.assertIn('补收2026-11-08',row['summary'])
            self.assertNotIn('200000001',json.dumps(row))
            sys.path.insert(0,str(live.WORK/'tournament'));sys.path.insert(0,str(live.WORK/'trader'))
            from trader import inputs
            with patch.object(inputs,'HERE',root):
                self.assertEqual(inputs.public_materials('2026-11-09',AT.replace(hour=20,minute=10))['sanitized_summaries'],[])
                self.assertEqual(len(inputs.public_materials('2026-11-09',AT.replace(hour=21,minute=0))['sanitized_summaries']),1)

    def test_incremental_selection_excludes_seen_j_and_future_messages(self):
        previous=dict(date='2026-11-08',daily_learning=dict(source=dict(items=[source()['items'][0]])))
        rows=[dict(gid='100000001',id='200000001',sender_uid=UID,time='2026-11-08T13:00:00Z'),
              dict(gid='100000001',id='200000004',sender_uid=UID,time='2026-11-08T14:00:00Z'),
              dict(gid='100000001',id='200000005',sender_uid=UID,time='2026-11-09T13:00:00Z')]
        selected,_=live.select_rows('2026-11-09',rows,previous,AT)
        self.assertEqual([r['id'] for r in selected],['200000004'])
        from learning_notes import teaching_for_history
        body='## 方法卡\nJ1的旧方法\n## 精选案例\n8/31后验涨停价99元\n## 8/27新增\n本日之后补的理由'
        context=teaching_for_history(body,'2026-08-27')
        self.assertIn('旧档局部号1(J)',context)
        self.assertNotIn('99元',context)
        self.assertNotIn('本日之后补的理由',context)
        with TemporaryDirectory() as folder:
            root=Path(folder);cache=root/'data/learning';cache.mkdir(parents=True)
            day='2026-08-27'
            src={'items':[dict(ref='J1',speaker='J',published_at=day+'T10:00:00+08:00',text='明天低吸甲',source_ids=['1:2'])]}
            (cache/(day+'-input.json')).write_text(json.dumps(src),'utf8')
            doc=dict(day=day,raw_result={'saved':True},interpretation_available_at='2026-11-09T21:00:00+08:00',
                     result={'forecasts':[dict(source_refs=['J1'],target='甲',claim='明天低吸',horizon='明天')]})
            (cache/(day+'.json')).write_text(json.dumps(doc),'utf8')
            with patch.object(live,'HERE',root):
                self.assertEqual(live.learning_candidates([],AT),[])
                later=AT.replace(hour=22)
                self.assertEqual(len(live.learning_candidates([],later)),1)
                self.assertEqual(len(live.learning_candidates([{'id':'old','source_ids':['1:2']}],later)),1)

    def test_owner_denial_is_added_under_old_generated_entry(self):
        raw=payload()
        quote='此条件只适用于量化票，不适用于所有主线。'
        raw['result']['experiences'][0]['owner_quote']=quote
        raw['result']['revisions']=[dict(target_message_id='100000001:199999999',kind='Owner否定',
            note='旧解释范围过大',owner_quote=quote,source_refs=['J3'])]
        with TemporaryDirectory() as folder,patch.object(live,'datetime',Clock):
            root=Path(folder);book=root/'book.md';book.write_text(BOOK,'utf8')
            archive=root/'逐日/2026-08-07.md';archive.parent.mkdir()
            archive.write_text(BOOK.split('## 历史逐日解读',1)[1],'utf8');original=archive.read_bytes()
            live.publish(live.compatible_label(raw,BOOK),book=book,signals=root/'signals')
            text=archive.read_text('utf8')
            self.assertTrue(archive.read_bytes().startswith(original))
            self.assertIn('已被Owner否定｜Owner否定：旧解释范围过大',text)
            self.assertIn('旧模型解释保留。',text)
            self.assertIn('2026-11-09T20:22:00+08:00',text)
            self.assertTrue((root/'逐日/2026-11-09.md').exists())
            self.assertEqual(book.read_text('utf8'),BOOK)
        raw['result']['experiences'][0]['owner_quote']='Claude自己的待确认解释'
        checked,_=live.checked_result(raw,BOOK+'\n## Claude参考\nClaude自己的待确认解释\n')
        self.assertEqual(checked['experiences'][0]['status'],'待确认')
        bad=payload();bad['result']['forecasts'][0]['source_refs']=['M2']
        checked,issues=live.checked_result(bad,BOOK)
        self.assertEqual(checked['forecasts'],[]);self.assertTrue(issues)

    def test_one_paid_result_repairs_local_publication_without_recalling_model(self):
        with TemporaryDirectory() as folder,patch.object(live,'datetime',Clock):
            root=Path(folder);(root/'labels').mkdir();book=root/'book.md';book.write_text(BOOK,'utf8')
            src=source();src.pop('new_source_ids')
            (root/'data').mkdir()
            (root/'data/quality_gate.json').write_text(json.dumps(dict(passed=True,batch_ready=True,batch_model=live.PRO_MODEL)),'utf8')
            publisher=live.publish
            def deliver(label):return publisher(label,book=book,signals=root/'signals')
            with patch.object(live,'HERE',root),patch.object(live,'BOOK',book),\
                 patch.object(label_days,'HERE',root),patch.object(label_days,'datetime',Clock),\
                 patch.object(label_days,'corpus',return_value=[]),patch.object(label_days,'states_by_date',return_value={}),\
                 patch.object(label_days,'forward_today',side_effect=AssertionError('no teacher mapping')),\
                 patch.object(sys,'argv',['label_days.py','today','--workers','1']),\
                 patch.object(live.learning,'prepare',return_value=src),\
                 patch.object(live.learning,'read_teaching_context',return_value={'body':'测试带教'}),\
                 patch.object(live,'call',return_value=(result(),{'total_tokens':12})) as model:
                with patch.object(live,'publish',side_effect=OSError('模拟写入中断')):
                    with self.assertRaises(OSError):label_days.main()
                with patch.object(live,'publish',side_effect=deliver):label_days.main()
                self.assertEqual(model.call_count,1)
            self.assertIn('已消化到 2026-08-07',book.read_text('utf8'))

    def test_real_november_six_label_is_reused_without_expanding_or_repaying(self):
        real=json.loads((live.HERE/'labels/2026-11-06.json').read_text('utf8'))
        with TemporaryDirectory() as folder,patch.object(live,'call',side_effect=AssertionError('must not call')):
            root=Path(folder);(root/'labels').mkdir()
            path=root/'labels/2026-11-06.json';path.write_text(json.dumps(real),'utf8');before=path.read_bytes()
            with patch.object(live,'HERE',root):out=live.run('2026-11-06',[],{})
            self.assertEqual(out['status'],'legacy_label_no_new_call');self.assertEqual(path.read_bytes(),before)


if __name__=='__main__':unittest.main()
