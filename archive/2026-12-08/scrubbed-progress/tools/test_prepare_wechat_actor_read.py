"""Synthetic export boundaries; no client, network, account or pixel decoding."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
import hashlib
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

SPEC=importlib.util.spec_from_file_location('_wechat_actor_packet_under_test',Path(__file__).with_name('prepare_wechat_actor_read.py'))
M=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)
WORKSPACE=Path(__file__).resolve().parents[1]

class PacketBoundary(unittest.TestCase):
    def setUp(self):
        temp_root=WORKSPACE/'private/tmp'
        temp_root.mkdir(parents=True,exist_ok=True)
        self.temp=tempfile.TemporaryDirectory(prefix='wechat-reader-fixture-',dir=temp_root)
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name).resolve()
        self.assertEqual(self.root.parent,temp_root.resolve())
        self.snapshot=self.root/'snapshot'
        (self.snapshot/'media').mkdir(parents=True)
        with closing(sqlite3.connect(self.snapshot/'messages.sqlite')) as con:
            con.execute('CREATE TABLE messages(group_key TEXT,group_id TEXT,shard TEXT,local_id INTEGER,server_id TEXT,version_hash TEXT,source_ts INTEGER,source_time_local TEXT,sender_username TEXT,sender_name TEXT,msg_type TEXT,first_obtained_at TEXT,content TEXT)')
        self.set_media([])

    def add(self,*,actor='actor',stamp='2026-10-19T08:00:00+08:00',local=1,server='123',version='a'*64,text='original',kind='文本',group='xueqiu_retail',shard='shard.db'):
        row=(group,'group@chatroom',shard,local,server,version,
            int(datetime.fromisoformat(stamp).timestamp()),stamp,actor,'sample',kind,
            '2026-10-20T09:00:00+08:00',text)
        with closing(sqlite3.connect(self.snapshot/'messages.sqlite')) as con:
            con.execute('INSERT INTO messages VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',row)
            con.commit()

    def set_media(self,rows):
        (self.snapshot/'media.json').write_text(json.dumps({'available':rows}),encoding='utf-8')

    def packet(self,**kwargs):
        return M.prepare_actor_read(self.snapshot,'xueqiu_retail','actor','2026-10-19','2026-10-20',**kwargs)

    def asset(self,version='a'*64):
        target=self.snapshot/'media/fixture.jpg'
        target.write_bytes(b'synthetic reference, not real pixels')
        return {'group_key':'xueqiu_retail','group_id':'group@chatroom','shard':'shard.db',
            'local_id':1,'server_id':'123','version_hash':version,
            'path':'media/fixture.jpg','sha256':hashlib.sha256(target.read_bytes()).hexdigest(),
            'message_binding_status':'MATCHED_CURRENT_MESSAGE_VERSION','status':'DECLARED_FIXTURE_NOT_DECODED'}

    def test_actor_and_half_open_window_keep_both_clocks(self):
        self.add(stamp='2026-10-19T00:00:00+08:00')
        self.add(local=2,server='124',actor='other')
        self.add(local=3,server='125',stamp='2026-10-20T00:00:00+08:00')
        packet=self.packet()
        self.assertEqual(packet['selectedVersions'],1)
        row=packet['rows'][0]
        self.assertEqual(row['source_time_local'],'2026-10-19T00:00:00+08:00')
        self.assertEqual(row['first_obtained_at'],'2026-10-20T09:00:00+08:00')
        self.assertFalse(row['semanticRead'])
        self.assertFalse(packet['countsAreLearningCoverage'])

    def test_separate_media_index_works_without_media_json_column(self):
        self.add(kind='图片')
        self.set_media([self.asset()])
        row=self.packet()['rows'][0]
        self.assertEqual(len(row['mediaReferences']),1)
        self.assertFalse(row['mediaReferences'][0]['assetBytesVerifiedThisRun'])
        self.assertFalse(row['pixelsRead'])

    def test_other_version_or_server_media_never_attached(self):
        self.add(kind='图片')
        old=self.asset(version='b'*64)
        other=self.asset()
        other['server_id']='999'
        self.set_media([old,other])
        row=self.packet()['rows'][0]
        self.assertEqual(row['mediaReferences'],[])
        self.assertEqual(row['unresolvedMediaCandidates'],1)

    def test_distinct_versions_are_preserved_not_counted_as_two_parents(self):
        self.add(version='a'*64)
        self.add(version='b'*64,text='edited')
        packet=self.packet()
        self.assertEqual(packet['selectedVersions'],2)
        self.assertEqual(packet['distinctParentIdentities'],1)
        self.assertEqual({r['visibleText'] for r in packet['rows']},{'original','edited'})

    def test_row_cap_does_not_return_a_silently_incomplete_day(self):
        self.add()
        self.add(local=2,server='124')
        with self.assertRaisesRegex(ValueError,'NO_SILENT_TRUNCATION'):
            self.packet(limit=1)

    def test_missing_index_is_unknown_while_text_study_remains_possible(self):
        self.add()
        (self.snapshot/'media.json').unlink()
        packet=self.packet()
        self.assertEqual(packet['mediaIndex']['status'],'MISSING_NOT_ZERO_AVAILABLE')
        self.assertIsNone(packet['rows'][0]['mediaReferences'])
        self.assertIsNone(packet['rows'][0]['unresolvedMediaCandidates'])
        self.assertEqual(packet['rows'][0]['visibleText'],'original')

    def test_xml_projection_hides_unselected_private_fields(self):
        self.add(kind='文件/链接/卡片',text='<msg><appmsg><title>subject</title><aeskey>private-secret</aeskey><refermsg><content>quoted https://example.invalid/x sk-abcdefghijklmnop</content></refermsg></appmsg></msg>')
        text=self.packet()['rows'][0]['visibleText']
        self.assertIn('subject',text)
        self.assertIn('quoted',text)
        self.assertNotIn('private-secret',text)
        self.assertNotIn('https://',text)
        self.assertNotIn('sk-abcdefghijklmnop',text)

    def test_auth_shaped_tokens_are_hidden_without_a_word_boundary(self):
        fake_sk='sk-'+'fixture_only_'+'0'*16
        fake_em='EM_'+'fixture_only_'+'1'*16
        for raw,expected in [
            ('中文'+fake_sk+' 后文','中文[认证串已隐藏] 后文'),
            ('label'+fake_sk+':done','label[认证串已隐藏]:done'),
            ('前缀'+fake_em+' 结束','前缀[认证串已隐藏] 结束'),
        ]:
            with self.subTest(context=raw[:5]):self.assertEqual(M.clean(raw),expected)
        self.assertEqual(M.clean('中文sk-short 保留普通文字'),'中文sk-short 保留普通文字')

    def test_actor_and_context_xml_projections_hide_adjacent_token_shapes(self):
        fake_sk='sk-'+'fixture_only_'+'0'*16
        fake_em='em_'+'fixture_only_'+'1'*16
        text=('注释'+fake_sk+' 后文<msg><appmsg><title>标题'+fake_em+'</title>'
              '<des>说明保留</des><refermsg><content>引用'+fake_sk+'</content>'
              '</refermsg></appmsg></msg>')
        self.add(kind='文件/链接/卡片',text=text)
        packets=[self.packet(),M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20')]
        for packet in packets:
            visible=packet['rows'][0]['visibleText']
            self.assertNotIn(fake_sk,visible)
            self.assertNotIn(fake_em,visible)
            self.assertEqual(visible.count('[认证串已隐藏]'),3)
            for word in ('注释','后文','标题','说明保留','引用'):self.assertIn(word,visible)
            self.assertEqual(packet['rows'][0]['contentSHA256'],hashlib.sha256(text.encode('utf-8')).hexdigest())
            self.assertFalse(packet['rows'][0]['semanticRead'])

    def test_new_skills_auth_shapes_do_not_enter_actor_or_context_packets(self):
        fake='mkt_'+'fixture_only_'+'2'*16
        text=('注释'+fake+' 后文<msg><appmsg><title>标题'+fake.upper()+'</title>'
              '<refermsg><content>引用'+fake+'</content></refermsg></appmsg></msg>')
        self.add(kind='文件/链接/卡片',text=text)
        before=(self.snapshot/'messages.sqlite').read_bytes()
        packets=[self.packet(),M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20')]
        for packet in packets:
            row=packet['rows'][0]
            serialized=json.dumps(packet,ensure_ascii=False)
            self.assertNotIn(fake,serialized)
            self.assertNotIn(fake.upper(),serialized)
            self.assertEqual(row['visibleText'].count('[认证串已隐藏]'),3)
            self.assertEqual(row['contentSHA256'],hashlib.sha256(text.encode('utf-8')).hexdigest())
            self.assertEqual(row['source_time_local'],'2026-10-19T08:00:00+08:00')
            self.assertFalse(row['semanticRead'])
        self.assertEqual((self.snapshot/'messages.sqlite').read_bytes(),before)

    def test_short_mkt_labels_and_market_text_remain_visible(self):
        for text in ('mkt_short 不是凭据','MKT_芯片 研究','铜价与PCB成本'):
            with self.subTest(label=text):self.assertEqual(M.clean(text),text)

    def test_shared_atomic_writer_preserves_existing_output_and_source(self):
        self.add()
        packet=self.packet()
        db_before=hashlib.sha256((self.snapshot/'messages.sqlite').read_bytes()).hexdigest()
        output=self.root/'packet.json'
        M.write_packet(output,packet)
        original=output.read_bytes()
        with self.assertRaises(FileExistsError):
            M.write_packet(output,dict(packet,rows=[]))
        self.assertEqual(output.read_bytes(),original)
        self.assertEqual(hashlib.sha256((self.snapshot/'messages.sqlite').read_bytes()).hexdigest(),db_before)
        with self.assertRaisesRegex(ValueError,'MUTATE_SOURCE_EXPORT'):
            M.write_packet(self.snapshot/'new.json',packet)

    def test_context_keeps_other_speakers_and_same_local_id_in_separate_shards(self):
        self.add(text='question')
        self.add(actor='other',shard='other.db',server='124',text='answer')
        self.add(actor='outside',local=2,server='125',group='yangshen')
        self.add(actor='too-late',local=3,server='126',stamp='2026-10-20T00:00:00+08:00')
        packet=M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20')
        self.assertEqual(packet['schema'],'WECHAT_CONTEXT_READ_PACKET_V1')
        self.assertEqual(packet['scope']['mode'],'GROUP_WINDOW_CONTEXT')
        self.assertIsNone(packet['scope']['senderUsername'])
        self.assertEqual(packet['selectedVersions'],2)
        self.assertEqual({(r['sender_username'],r['shard'],r['local_id'],r['visibleText']) for r in packet['rows']},
                         {('actor','shard.db',1,'question'),('other','other.db',1,'answer')})
        self.assertTrue(all(r['first_obtained_at']=='2026-10-20T09:00:00+08:00' for r in packet['rows']))
        self.assertFalse(packet['countsAreLearningCoverage'])

    def test_context_cap_applies_to_all_speakers_without_truncation(self):
        self.add()
        self.add(actor='other',local=2,server='124')
        with self.assertRaisesRegex(ValueError,'NO_SILENT_TRUNCATION'):
            M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20',limit=1)

    def test_context_keeps_versions_and_uses_current_message_media_binding(self):
        self.add(actor='other',kind='图片')
        self.add(actor='other',kind='图片',version='b'*64)
        self.set_media([self.asset()])
        packet=M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20')
        self.assertEqual(packet['selectedVersions'],2)
        self.assertEqual(packet['distinctParentIdentities'],1)
        rows={r['version_hash']:r for r in packet['rows']}
        self.assertEqual(len(rows['a'*64]['mediaReferences']),1)
        self.assertEqual(rows['b'*64]['mediaReferences'],[])
        self.assertFalse(rows['a'*64]['mediaReferences'][0]['assetBytesVerifiedThisRun'])
        self.assertFalse(rows['a'*64]['pixelsRead'])

    def test_context_cli_publishes_packet_and_refuses_ambiguous_mode(self):
        self.add(actor='other',text='context')
        exports=self.root/'exports'
        exports.mkdir()
        target=exports/'wechat-context-fixture'
        self.snapshot.rename(target)
        self.snapshot=target
        output=self.root/'context-packet.json'
        args=['--snapshot',str(target),'--group','xueqiu_retail','--start','2026-10-19',
              '--end','2026-10-20','--output',str(output)]
        with patch.object(M,'SOURCE_HOME',exports):
            self.assertEqual(M.main(args+['--context']),0)
            body=json.loads(output.read_text(encoding='utf-8'))
            self.assertEqual(body['rows'][0]['sender_username'],'other')
            original=output.read_bytes()
            with self.assertRaises(FileExistsError):M.main(args+['--context'])
            with self.assertRaises(SystemExit) as mixed:M.main(args+['--context','--sender','actor'])
            self.assertEqual(mixed.exception.code,2)
            with self.assertRaises(SystemExit) as missing:M.main(args)
            self.assertEqual(missing.exception.code,2)
            self.assertEqual(output.read_bytes(),original)

    def test_public_article_reference_keeps_identity_without_share_or_auth_fields(self):
        self.add(kind='文件/链接/卡片',text='article title')
        fake='mkt_'+'fixture_only_'+'4'*16
        public=('https://mp.weixin.qq.com/s?__biz=MjI3Njc0NTk4MQ==&mid=2650664386&idx=1&'
                'sn=1b3b7c39c215af352b004ab2358cc334&sharer_shareinfo='+fake+'&scene=1#rd')
        private='https://example.invalid/private?api_key='+fake
        raw=json.dumps([public,private])
        with closing(sqlite3.connect(self.snapshot/'messages.sqlite')) as con:
            con.execute('ALTER TABLE messages ADD COLUMN links_json TEXT')
            con.execute('UPDATE messages SET links_json=?',(raw,))
            con.commit()
        before=(self.snapshot/'messages.sqlite').read_bytes()
        for packet in (self.packet(),M.prepare_context_read(self.snapshot,'xueqiu_retail','2026-10-19','2026-10-20')):
            row=packet['rows'][0]
            ref=row['linkReferences'][0]
            self.assertEqual(ref['canonicalPublicUrl'],
                'https://mp.weixin.qq.com/s?__biz=MjI3Njc0NTk4MQ%3D%3D&mid=2650664386&idx=1&sn=1b3b7c39c215af352b004ab2358cc334')
            self.assertEqual(ref['sourceUrlSHA256'],hashlib.sha256(public.encode()).hexdigest())
            self.assertEqual(row['linkEvidence']['rawSHA256'],hashlib.sha256(raw.encode()).hexdigest())
            self.assertEqual(row['linkEvidence']['declaredLinks'],2)
            self.assertIsNone(row['linkReferences'][1]['canonicalPublicUrl'])
            self.assertEqual(row['linkReferences'][1]['kind'],'UNPROJECTED_SOURCE_LINK')
            self.assertNotIn(fake,json.dumps(packet))
            self.assertNotIn('sharer_shareinfo',json.dumps(packet))
            self.assertFalse(ref['openedThisRun'])
            self.assertFalse(row['semanticRead'])
        self.assertEqual((self.snapshot/'messages.sqlite').read_bytes(),before)

    def test_links_are_from_exact_message_version_without_filling_an_empty_version(self):
        self.add(version='a'*64,text='old title')
        self.add(version='b'*64,text='new title')
        with closing(sqlite3.connect(self.snapshot/'messages.sqlite')) as con:
            con.execute('ALTER TABLE messages ADD COLUMN links_json TEXT')
            con.execute('UPDATE messages SET links_json=? WHERE version_hash=?',('[]','a'*64))
            con.execute('UPDATE messages SET links_json=? WHERE version_hash=?',
                        (json.dumps(['https://mp.weixin.qq.com/s/Public_Article-1?scene=1']),'b'*64))
            con.commit()
        packet=self.packet()
        rows={r['version_hash']:r for r in packet['rows']}
        self.assertEqual(packet['distinctParentIdentities'],1)
        self.assertEqual(rows['a'*64]['linkReferences'],[])
        self.assertEqual(rows['a'*64]['linkEvidence']['status'],'READ')
        self.assertEqual(rows['b'*64]['linkReferences'][0]['canonicalPublicUrl'],
                         'https://mp.weixin.qq.com/s/Public_Article-1')

    def test_missing_or_invalid_links_remain_unknown_and_keep_text_readable(self):
        self.add(text='readable')
        missing=self.packet()['rows'][0]
        self.assertIsNone(missing['linkReferences'])
        self.assertEqual(missing['linkEvidence']['status'],'UNAVAILABLE_NOT_ZERO_LINKS')
        with closing(sqlite3.connect(self.snapshot/'messages.sqlite')) as con:
            con.execute('ALTER TABLE messages ADD COLUMN links_json TEXT')
            con.execute('UPDATE messages SET links_json=?',('{broken',))
            con.commit()
        invalid=self.packet()['rows'][0]
        self.assertIsNone(invalid['linkReferences'])
        self.assertEqual(invalid['linkEvidence']['status'],'INVALID_LINKS_JSON')
        self.assertEqual(invalid['visibleText'],'readable')

    def test_nonpublic_or_ambiguous_links_never_become_openable_public_references(self):
        query='__biz=MjI3Njc0NTk4MQ==&mid=2650664386&idx=1&sn='+'a'*32
        for value in (
            'https://mp.weixin.qq.com.evil.invalid/s?'+query,
            'https://mp.weixin.qq.com/s?'+query,
            'https://mp.weixin.qq.com:8443/s?'+query,
            'https://mp.weixin.qq.com/s?'+query+'&mid=999',
            'https://mp.weixin.qq.com/s?mid=123&idx=1',
            'https://mp.weixin.qq.com/s/mkt_'+'fixture_only_'+'0'*16,
            'file:///private/article',
            'javascript:alert(1)',
        ):
            with self.subTest(value=value):
                refs,_=M.project_links(json.dumps([value]))
                self.assertIsNone(refs[0]['canonicalPublicUrl'])
                self.assertEqual(refs[0]['kind'],'UNPROJECTED_SOURCE_LINK')

if __name__=='__main__':
    unittest.main(verbosity=2)
