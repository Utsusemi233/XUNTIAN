from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from trader import decisions, inputs, rules, run
from trader.test_inputs_decisions import DecisionInputs


class DailyPublication(unittest.TestCase):
    def test_same_saved_decision_republishes_without_call_or_extra_orders(self):
        fixture = DecisionInputs()
        with tempfile.TemporaryDirectory(prefix='daily25-') as folder:
            path = Path(folder)
            ledger = run.ledger_for(path/'books.sqlite', True)
            run.initialize(ledger, datetime.now(run.TZ))
            context = fixture.context()
            context.update(account=ledger.snapshot(run.MODEL_BOOK), short_ready=False, missing=[], materials={})
            context['materials']={'sanitized_summaries':[dict(speaker='J',published_at='2026-11-05T20:20:00+08:00')]}
            body = fixture.response()
            body['daily_plan'] = {'core': '按唯一动作排底仓订单。', 'short': '观察，不下单。',
                'group_learning':[f'实际材料学习条目{i}' for i in range(7)]}
            calls = []
            def call(system, content):
                calls.append(1); return body, {'total_tokens': 20}
            with closing(sqlite3.connect(ledger.path)) as db:
                first = decisions.decide(db, context, {'version': 'fixture'}, call=call)
                second = decisions.decide(db, context, {'version': 'fixture'}, call=call)
            one = run.finish(ledger, context, first['response'], {'version': 'fixture'}, path/'journal')
            note=Path(one['daily_plan']['markdown'])
            note.write_text(note.read_text('utf8').replace('（待 Owner 填写）','这里是Owner亲自填写的纠正。'),encoding='utf8')
            with closing(sqlite3.connect(ledger.path)) as db:
                before = db.execute('select count(*) from decisions').fetchone()[0]
            two = run.finish(ledger, context, second['response'], {'version': 'fixture'}, path/'journal')
            with closing(sqlite3.connect(ledger.path)) as db:
                self.assertEqual(before, db.execute('select count(*) from decisions').fetchone()[0])
            self.assertEqual(len(calls), 1)
            self.assertEqual(one['daily_plan'], two['daily_plan'])
            self.assertTrue(Path(one['daily_plan']['image']).exists())
            text = Path(one['daily_plan']['markdown']).read_text('utf8')
            self.assertIn('成本回撤5%', text)
            self.assertIn('排版/链路样例', text)
            self.assertEqual(len(first['response']['daily_plan']['group_learning']),5)
            self.assertIn('这里是Owner亲自填写的纠正。',text)
            self.assertIn('今天群里学到什么',text)
            self.assertNotIn('实际材料学习条目5',text)

    def test_j_after_2010_is_available_at_the_actual_2100_decision(self):
        with tempfile.TemporaryDirectory(prefix='j-input25-') as folder:
            path = Path(folder); (path/'teacher-signals').mkdir()
            row = dict(speaker='J', visibility='sanitized_derivative', summary='本地归纳的当日摘要', metrics=[],
                published_at='2026-11-06T20:18:00+08:00', observed_at='2026-11-06T20:20:00+08:00',
                available_at='2026-11-06T20:21:00+08:00', raw_text='不得出站原件', member_id='不得出站身份')
            packet = dict(day='2026-11-06', source_cutoff='2026-11-06T20:20:00+08:00',
                available_at='2026-11-06T20:21:00+08:00', sanitized_summaries=[row])
            (path/'teacher-signals/2026-11-06.json').write_text(json.dumps(packet), encoding='utf8')
            with patch.object(inputs, 'HERE', path):
                before = inputs.public_materials('2026-11-06', datetime.fromisoformat('2026-11-06T20:10:00+08:00'))
                after = inputs.public_materials('2026-11-06', datetime.fromisoformat('2026-11-06T21:00:00+08:00'))
            self.assertEqual(before['sanitized_summaries'], [])
            self.assertEqual(len(after['sanitized_summaries']), 1)
            self.assertNotIn('不得出站', json.dumps(after, ensure_ascii=False))

    def test_trader_start_is_independent_of_p1(self):
        self.assertTrue(run.released('2026-11-06'))
        self.assertTrue(run.released('2026-11-09', opening=True))
        self.assertFalse(run.released('2026-11-06', opening=True))
        self.assertEqual(run.decision_window('2026-11-06')[0].hour, 21)
        self.assertEqual(rules.START, '2026-11-06')

    def test_owner_teaching_is_read_without_inventing_or_backdating_content(self):
        with tempfile.TemporaryDirectory(prefix='teaching29-') as folder:
            path=Path(folder)/'J解读本.md'
            path.write_text('Owner亲笔讲解。',encoding='utf8')
            with patch.object(rules,'TEACHING',path):
                self.assertEqual(rules.teaching(datetime.now(run.TZ))['body'],'Owner亲笔讲解。')
                self.assertEqual(rules.teaching(datetime.fromisoformat('2026-11-05T21:00:00+08:00'))['body'],'')

    def test_daily_owner_comments_are_read_verbatim_without_writing_producer_book(self):
        with tempfile.TemporaryDirectory(prefix='owner-collection29-') as folder:
            root=Path(folder);book=root/'J解读本.md';daily=root/'daily';daily.mkdir()
            direct='# J 解读本\n\nOwner和Claude直接写入的内容必须保留。\n'
            book.write_text(direct,encoding='utf8')
            note='  保留原来的缩进和措辞。\n第二行：这是Owner的纠正。'
            (daily/'2026-11-05.md').write_text('# 昨日预案\n\n## Owner 批注\n\n'+note+'\n',encoding='utf8')
            (daily/'2026-11-04.md').write_text('## Owner 批注\n\n（待 Owner 填写）\n',encoding='utf8')
            (daily/'2026-11-09.md').write_text('## Owner 批注\n\n未来来源不读。\n',encoding='utf8')
            with patch.object(rules,'TEACHING',book):
                first=rules.teaching(datetime.now(run.TZ),daily_dir=daily,day='2026-11-06',collect=True)
                second=rules.teaching(datetime.now(run.TZ),daily_dir=daily,day='2026-11-06',collect=True)
            saved=book.read_text('utf8')
            self.assertEqual(saved,direct)
            self.assertIn(note,first['body'])
            self.assertEqual(first['body'],second['body'])
            self.assertEqual(first['body'].count(note),1)
            self.assertEqual((first['collected_daily_comments'],second['collected_daily_comments']),(0,0))
            self.assertIn('Owner 原文批注 · 2026-11-05',first['body'])
            self.assertNotIn('未来来源',first['body'])
            self.assertNotIn('待 Owner 填写',first['body'])

    def test_previous_plan_contains_original_actions_and_actual_execution(self):
        with tempfile.TemporaryDirectory(prefix='previous-plan29-') as folder:
            ledger=run.ledger_for(Path(folder)/'books.sqlite',True)
            run.initialize(ledger,datetime.now(run.TZ))
            body=DecisionInputs().response()
            body['actions'].append(dict(body['actions'][0],symbol='SH515080',target_weight=.2))
            body.update(made_at=datetime.now(run.TZ).isoformat(),daily_plan={'core':'两只ETF分别计划30%和20%。'})
            with closing(sqlite3.connect(ledger.path)) as db:
                db.execute(decisions.SCHEMA)
                db.execute('INSERT INTO trader_model_calls(purpose,day,status,response_json) VALUES(?,?,?,?)',
                    ('daily','2026-11-05','complete',json.dumps(body)));db.commit()
            ledger.queue_decision(run.MODEL_BOOK,'daily:2026-11-05',body['made_at'],body['actions'],'fixture',signal_day='2026-11-05')
            quote=dict(day='2026-11-06',open=4.113,close=4.05,prev_close=4.1,upper=4.51,
                observed_at=datetime.now(run.TZ).isoformat(),source='fixture',price_basis='unadjusted',factor=1.,tick=.001)
            ledger.settle_open('2026-11-06',{'SH510300':quote},datetime.now(run.TZ).isoformat())
            ledger.mark_close('2026-11-06',{'SH510300':quote},datetime.now(run.TZ).isoformat())
            with closing(sqlite3.connect(ledger.path)) as db:
                previous=run.previous_plan(db,'2026-11-06',ledger.snapshot(run.MODEL_BOOK),datetime.now(run.TZ),rehearsal=True)
            self.assertEqual(previous['actions'],body['actions'])
            self.assertEqual(previous['daily_plan'],body['daily_plan'])
            self.assertEqual(previous['execution']['execute_day'],'2026-11-06')
            self.assertEqual(len(previous['execution']['trades']),1)
            self.assertEqual(previous['execution']['trades'][0]['symbol'],'SH510300')
            statuses={o['symbol']:o['status'] for o in previous['execution']['orders']}
            self.assertEqual(statuses,{'SH510300':'filled','SH515080':'unfilled'})

    def test_paper_close_never_fills_missed_pending_open(self):
        from trader import opening
        for snapshot_exists in (False,True):
            with self.subTest(snapshot_exists=snapshot_exists),tempfile.TemporaryDirectory(prefix='missed-open29-') as folder:
                path=Path(folder);journal=path/'journal';journal.mkdir()
                ledger=run.ledger_for(path/'books.sqlite',True)
                run.initialize(ledger,datetime.now(run.TZ))
                ledger.queue_decision(run.MODEL_BOOK,'daily:2026-11-05',datetime.now(run.TZ).isoformat(),
                    DecisionInputs().response()['actions'],'fixture',signal_day='2026-11-05')
                # The original pending order is created in a temporary rehearsal
                # store, then the real paper closing consumer handles the miss.
                ledger.mode='paper';at=datetime.now(run.TZ)
                quote=dict(day='2026-11-06',open=4.113,close=4.05,prev_close=4.1,upper=4.51,
                    observed_at=at.isoformat(),source='closing_fixture',price_basis='unadjusted',factor=1.,tick=.001)
                if snapshot_exists:
                    (journal/'2026-11-06-opening.json').write_text(json.dumps(dict(day='2026-11-06',
                        quotes={'SH510300':dict(quote,observed_at='2026-11-06T09:25:00+08:00')})),encoding='utf8')
                with patch.object(run,'quotes_for',return_value=({'SH510300':quote},{'day':'2026-11-06'})),\
                     patch.object(run,'cash_and_actions',return_value=([],[])),\
                     patch.object(ledger,'settle_open',side_effect=AssertionError('must not replay an opening at close')):
                    result=run.settle(ledger,'2026-11-06',at,journal)
                self.assertEqual(len(result['open']['unexecuted_orders']),1)
                self.assertEqual(ledger.trades(run.MODEL_BOOK),[])
                self.assertEqual(ledger.snapshot(run.MODEL_BOOK)['orders'][0]['status'],'unfilled')
                self.assertEqual(opening.capture(ledger,'2026-11-06',journal/'late.json')['status'],
                    'missed_or_outside_opening_window')


if __name__ == '__main__':
    unittest.main()
