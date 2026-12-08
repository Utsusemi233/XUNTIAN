"""Regressions for named companies, sector targets, and matured-cache repair."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import daily_followups as followups


class History:
    board_names={'BK0917':['半导体'],'BK1660':['光纤概念'],
                 'BK1138':['液冷服务器'],'BK0490':['军工']}
    calendar=['2026-09-24','2026-09-28','2026-09-29','2026-09-30','2026-11-06']
    version='target-fixture'

    def kind(self,symbol):return 'board_index' if symbol.startswith('BK') else 'stock'
    def bar(self,*args):raise AssertionError('A mapping-only repair must reuse retained prices')
    def close(self):pass


def record(cid,target,text,securities=None):
    return dict(id=cid,target=target,published_at='2026-09-24T15:52:17+08:00',
        securities=securities or [],original_messages=[dict(text=text)],horizon=None)


class TargetMapping(unittest.TestCase):
    def setUp(self):self.reader=followups.Followups(History())

    def test_unknown_company_is_not_semiconductor_index(self):
        r=record('company','粤芯半导体','粤芯半导体  下一个次新 就是他了 / 提前预备')
        value=self.reader.observe(r,'2026-11-06')
        self.assertEqual(value['objects'],[])
        self.assertEqual(value['market_followup_status'],'object_unresolved')
        self.assertIn('board_mention_not_declared_forecast_target',[g['status'] for g in value['object_gaps']])

    def test_company_keeps_its_stock_but_not_embedded_sector(self):
        r=record('stock','长飞光纤','长飞光纤',
                 [dict(symbol='SH601869',literals=['长飞光纤'],role='literal_mention_not_asserted_forecast_target')])
        objects,_=self.reader.objects(r)
        self.assertEqual([o['id'] for o in objects],['SH601869'])

    def test_background_sector_does_not_replace_target(self):
        objects,_=self.reader.objects(record('background','粤芯半导体','军工今天有轮动，粤芯半导体提前预备'))
        self.assertEqual(objects,[])
        objects,_=self.reader.objects(record('company-word','中和半导体','中和半导体提前预备'))
        self.assertEqual(objects,[])

    def test_explicit_native_board_and_existing_alias_survive(self):
        for target,text,expected in [('半导体板块','半导体明天看轮动','BK0917'),
                                     ('军工板块','周一可以看看军工','BK0490'),
                                     ('液冷板块','液冷还是冲高跑路','BK1138')]:
            with self.subTest(target=target):
                objects,_=self.reader.objects(record('board',target,text))
                self.assertEqual([o['id'] for o in objects],[expected])

    def test_explicit_multi_board_target_survives(self):
        objects,_=self.reader.objects(record('multi','光纤（亨通）与液冷（川润）','光纤和液冷轮动'))
        self.assertEqual({o['id'] for o in objects},{'BK1660','BK1138'})
        objects,_=self.reader.objects(record('plain-multi','光纤与液冷','光纤和液冷轮动'))
        self.assertEqual({o['id'] for o in objects},{'BK1660','BK1138'})

    def test_confirmed_producer_metadata_is_in_mapping_fingerprint(self):
        obj=dict(id='BK0490',kind='board_index',mapping_evidence='dated correction',mapping=dict(basis='producer_confirmed'))
        self.assertEqual(followups.object_mapping(dict(objects=[dict(obj,sessions=[],next_three_sessions={})],object_gaps=[])),
                         dict(objects=[obj],gaps=[]))

    def test_background_stocks_do_not_complete_flying_dragon_or_market_target(self):
        for target,symbol,literal,text in [
            ('飞龙股份（002536）','SZ002837','英维克','开不了地板，昨晚英维克业绩，液冷不会差'),
            ('大盘/短线出手节点','SZ000045','深纺织','明天应该是好机会，深纺织只能算沾边')]:
            with self.subTest(target=target):
                security=dict(symbol=symbol,literals=[literal],role='literal_mention_not_asserted_forecast_target')
                candidate=record('background-stock',target,text,[security])
                old=dict(id=symbol,kind='stock',mapping=security,sessions=[dict(offset=1,close=12.3)],
                         next_three_sessions=dict(status='available',high=13.2))
                value=self.reader.observe(candidate,'2026-11-06',previous=dict(objects=[old]))
                self.assertEqual(value['objects'],[])
                self.assertEqual(value['market_followup_status'],'object_unresolved')
                self.assertEqual(value['original_intent']['grouping']['objects'],[])
                self.assertEqual(value['background_observations'][0]['sessions'],old['sessions'])
                self.assertEqual(value['background_observations'][0]['next_three_sessions'],old['next_three_sessions'])
                self.assertEqual(value['background_observations'][0]['mapping'],security)

    def test_target_only_ticker_does_not_invent_unmentioned_security(self):
        candidate=record('label-only','飞龙股份（002536）','开不了地板，昨晚英维克业绩',
                         [dict(symbol='SZ002837',literals=['英维克'],role='literal_mention_not_asserted_forecast_target')])
        targets,background,_=self.reader.classify_objects(candidate)
        self.assertEqual(targets,[])
        self.assertEqual([o['id'] for o in background],['SZ002837'])
        self.assertNotIn('SZ002536',[o['id'] for o in targets+background])

    def test_explicit_stock_name_code_and_verified_reply_remain_targets(self):
        cases=[record('name','长飞光纤','长飞光纤港股a股都不错',
                      [dict(symbol='SH601869',literals=['长飞','长飞光纤'],role='literal_mention_not_asserted_forecast_target')]),
               record('code','002536','002536今天关注',
                      [dict(symbol='SZ002536',literals=['002536'],role='literal_mention_not_asserted_forecast_target')])]
        reply=record('reply','哈药（由明确回复确认）','你以为他要卡，结果可能出货',
                     [dict(symbol='SH600664',literals=['哈药（明确reply_to父消息）'],role='explicit_reply_target_corrected_by_J')])
        reply['interpretation_correction']=dict(symbol='SH600664',reply_evidence=[dict(parent=dict(text='哈药异动卡成功也要没了吗'))])
        cases.append(reply)
        for candidate,expected in zip(cases,['SH601869','SZ002536','SH600664']):
            with self.subTest(target=candidate['target']):
                targets,background,_=self.reader.classify_objects(candidate)
                self.assertEqual([o['id'] for o in targets],[expected])
                self.assertEqual(background,[])

    def test_nasdaq_substring_does_not_create_a_stock_observation(self):
        security=dict(symbol='SH603290',literals=['斯达'],role='literal_mention_not_asserted_forecast_target')
        candidate=record('nasdaq','纳斯达克指数','纳斯达克看26000附近底部 / 没稳住再说',[security])
        targets,background,gaps=self.reader.classify_objects(candidate)
        self.assertEqual(targets,[])
        self.assertEqual(background,[])
        self.assertIn('stock_alias_is_only_part_of_another_instrument_name',[g['status'] for g in gaps])
        named=record('named-stock','斯达半导','纳斯达克暂等，斯达半导关注',[security])
        self.assertEqual([o['id'] for o in self.reader.objects(named)[0]],['SH603290'])

    def test_reference_does_not_establish_an_inferred_forecast_target(self):
        security=dict(symbol='SZ001216',literals=['华瓷'],role='literal_mention_not_asserted_forecast_target')
        candidate=record('reference','华阳智能（据“参考华瓷”上下文推断）',
                         '说了参考华瓷 / 今天会红 / 仅此而已了但也就',[security])
        old=dict(id='SZ001216',kind='stock',mapping=security,sessions=[dict(offset=1,close=12.3)],
                 next_three_sessions=dict(status='available',high=13.2))
        value=self.reader.observe(candidate,'2026-11-06',previous=dict(objects=[old]))
        self.assertEqual(value['objects'],[])
        self.assertEqual(value['original_intent']['grouping']['objects'],[])
        self.assertEqual(value['background_observations'][0]['id'],'SZ001216')
        self.assertEqual(value['background_observations'][0]['sessions'],old['sessions'])
        self.assertEqual(value['background_observations'][0]['next_three_sessions'],old['next_three_sessions'])

    def test_background_intraday_prices_leave_target_followup_channel(self):
        candidate=record('intraday','大盘/短线出手节点','深纺织只能算沾边',
                         [dict(symbol='SZ000045',literals=['深纺织'],role='literal_mention_not_asserted_forecast_target')])
        candidate['published_at']='2026-09-24T10:00:00+08:00'
        old=dict(id='SZ000045',kind='stock',mapping=candidate['securities'][0],sessions=[],next_three_sessions=dict(status='available'))
        view=dict(symbol='SZ000045',native_interval_minutes=5,high=10.2,low=9.8)
        value=self.reader.observe(candidate,'2026-11-06',previous=dict(objects=[old],observed_intraday_sources=[view]))
        self.assertEqual(value['observed_intraday_sources'],[])
        self.assertEqual(value['background_intraday_sources'],[view])

    def test_matured_input_cache_rechecks_mapping_without_repricing_other_record(self):
        bad=record('bad','粤芯半导体','粤芯半导体 下一个次新')
        good=record('good','液冷板块','液冷还是冲高跑路')
        stock=record('stock','长飞光纤','长飞光纤',
                     [dict(symbol='SH601869',literals=['长飞光纤'])])
        rows=[];state=dict(records={},closed_through='2026-11-06')
        for candidate,objects in [(bad,[dict(id='BK0917',kind='board_index',mapping=dict(old='substring'))]),
                                  (good,self.reader.objects(good)[0]),
                                  (stock,[*self.reader.objects(stock)[0],dict(id='BK1660',kind='board_index',mapping=dict(old='substring'))])]:
            value=dict(schema_version=followups.VERSION,candidate=candidate,
                objects=[dict(o,sessions=[],next_three_sessions=dict(status='available')) for o in objects],
                object_gaps=[],observed_intraday_sources=[],due_on_third_session='2026-09-30',
                market_followup_status='complete_three_session_observation',
                original_intent=dict(grouping=dict(objects=[o['id'] for o in objects],object_kinds=['board_index'])),
                formed_at='2026-11-07T01:00:00+08:00')
            rows.append(value)
            state['records'][candidate['id']]=dict(input_hash=followups.digest({k:candidate.get(k) for k in followups.INPUT_FIELDS}),
                source_version=History.version,version=followups.VERSION,closed_through='2026-11-06',matured=True)
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'results.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in rows),encoding='utf8')
            (root/'state.json').write_text(json.dumps(state),encoding='utf8')
            with patch.object(followups,'DailyHistory',History):
                report=followups.update_forecast_followups(candidate_rows=[bad,good,stock],output_dir=root,
                                                          as_of='2026-11-07T03:00:00+08:00')
            after={r['candidate']['id']:r for r in followups.jsonl(root/'results.jsonl')}
            archived=Path(after['bad']['object_mapping_revision']['previous_result'])
            self.assertEqual(json.loads(archived.read_text('utf8')),rows[0])
        self.assertEqual(report['checked_records'],2)
        self.assertEqual(report['changed_records'],2)
        self.assertEqual(report['skipped_unchanged'],1)
        self.assertEqual(after['bad']['market_followup_status'],'object_unresolved')
        self.assertEqual(after['good'],rows[1])
        self.assertEqual([o['id'] for o in after['stock']['objects']],['SH601869'])
        self.assertEqual(after['stock']['objects'][0],rows[2]['objects'][0])


if __name__=='__main__':unittest.main()
