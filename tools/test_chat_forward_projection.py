"""Forward children remain readable without inheriting parent identity/coverage."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import prepare_chat_read as tool


class ForwardProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.source=self.root/'source.json';self.batch=self.root/'batch.json'
        self.children=[dict(id=str(100+i),timestamp=1000+i,time='2026-09-30T04:00:00Z',
            sender=dict(uid='forwarded-uid',uin='other-uin',name='J'),
            content=dict(text='child '+str(i),elements=[])) for i in range(18)]
        self.data=dict(title='chat history',resId='opaque-resource',summary='summary',preview=['preview'],
            messageCount=18,messages=self.children)
        self.message=dict(id='outer',seq='20128',time='2026-09-30T04:02:43Z',
            sender=dict(uid=tool.J_UID,uin=tool.J_UIN,name='J'),
            content=dict(text='[聊天记录]',elements=[dict(type='forward',data=self.data)],resources=[]))

    def read(self):
        self.source.write_text(json.dumps(dict(messages=[self.message])),encoding='utf-8')
        tool.prepare_read_batch(self.source,None,self.root,self.batch,1)
        return list(tool.read_batch_contexts(self.batch,0,1))[0]

    def test_all_forwarded_child_text_ids_and_clocks_survive(self):
        row=self.read();forward=row['repliesOrForwards'][0]
        self.assertEqual([x['content']['text'] for x in forward['data']['messages']],['child '+str(i) for i in range(18)])
        self.assertEqual([x['id'] for x in forward['data']['messages']],[str(100+i) for i in range(18)])
        self.assertEqual(forward['data']['messages'][0]['time'],'2026-09-30T04:00:00Z')
        self.assertEqual(forward['data']['messageCount'],18)
        boundary=forward['forwardedContentBoundary']
        self.assertFalse(boundary['senderIdentityVerified'])
        self.assertFalse(boundary['childrenCountedAsParents'])
        self.assertFalse(boundary['nestedMediaPrepared'])

    def test_nested_text_survives_with_url_and_private_field_filter(self):
        self.children[0]['content']['text']='see https://example.invalid/private'
        self.children[0]['content']['html']='<b>not projected</b>'
        nested=dict(type='forward',data=dict(messageCount=1,messages=[copy.deepcopy(self.children[1])]))
        self.children[0]['content']['elements']=[nested,dict(type='image',data=dict(url='https://example.invalid/image',token='DO_NOT_PROJECT'))]
        row=self.read();forward=row['repliesOrForwards'][0]
        self.assertEqual(forward['data']['messages'][0]['content']['elements'][0]['data']['messages'][0]['content']['text'],'child 1')
        text=json.dumps(row)
        for absent in ('https://','DO_NOT_PROJECT','not projected','opaque-resource','forwarded-uid','other-uin'):
            self.assertNotIn(absent,text)
        self.assertIn('<URL',text)

    def test_auth_shapes_in_plain_text_are_hidden_without_changing_private_bytes(self):
        tokens=['sk-'+'fixture_only_'+'1'*16,'EM_'+'fixture_only_'+'2'*16,'mkt_'+'fixture_only_'+'3'*16]
        self.message['content']['text']='中文'+tokens[0]+' 标记'+tokens[1]+'\n别名'+tokens[2]+' 588170 mkt_short sk-short'
        row=self.read()
        source=self.source.read_bytes();prepared=self.batch.read_bytes()
        for token in tokens:
            self.assertNotIn(token,json.dumps(row,ensure_ascii=False))
            self.assertIn(token,source.decode('utf-8'))
        self.assertEqual(row['text'].count('[认证串已隐藏]'),3)
        for label in ('中文','标记','别名','588170','mkt_short','sk-short'):self.assertIn(label,row['text'])
        list(tool.read_batch_contexts(self.batch,0,1))
        self.assertEqual(self.source.read_bytes(),source)
        self.assertEqual(self.batch.read_bytes(),prepared)
        self.assertTrue(tool.load_read_batch(self.batch)['preparedNotActuallyReadYet'])

    def test_reply_forward_and_display_name_redact_without_changing_author_identity(self):
        fake='mkt_'+'fixture_only_'+'4'*16
        self.message['sender']['name']='昵称'+fake.upper()
        self.children[0]['content']['text']='转发'+fake
        self.children[0]['sender']['name']='子作者'+fake
        self.data['title']='标题'+fake
        self.message['content']['elements'].append(dict(type='reply',data=dict(
            messageId='quoted-id',senderName='引用作者'+fake,content='引用'+fake)))
        row=self.read()
        serialized=json.dumps(row,ensure_ascii=False)
        self.assertNotIn(fake,serialized);self.assertNotIn(fake.upper(),serialized)
        self.assertEqual(row['sender'],'昵称[认证串已隐藏]')
        self.assertTrue(row['isJ'])
        self.assertEqual(row['id'],'outer');self.assertEqual(row['seq'],'20128')
        self.assertEqual(row['sourceTime'],'2026-09-30T04:02:43Z')
        self.assertEqual(row['repliesOrForwards'][1]['data']['messageId'],'quoted-id')
        payload=tool.load_read_batch(self.batch)
        self.assertEqual(payload['rows'][0]['sender'],'昵称'+fake.upper())
        self.assertFalse(row['repliesOrForwards'][0]['forwardedContentBoundary']['senderIdentityVerified'])

    def test_cli_does_not_print_auth_shapes_or_advance_learning(self):
        fake='em_'+'fixture_only_'+'5'*16
        self.message['content']['text']='说明'+fake
        self.read()
        before=(self.source.read_bytes(),self.batch.read_bytes())
        output=io.StringIO()
        with patch.object(sys,'argv',['prepare_chat_read.py','read',str(self.batch),'0','1']),redirect_stdout(output):
            self.assertEqual(tool.main(),0)
        self.assertNotIn(fake,output.getvalue())
        decoded=json.loads(output.getvalue())
        self.assertEqual(decoded['ordinal'],0)
        self.assertEqual(decoded['text'],'说明[认证串已隐藏]')
        self.assertEqual((self.source.read_bytes(),self.batch.read_bytes()),before)

    def test_parent_and_media_coverage_are_not_inflated(self):
        row=self.read();raw=self.batch.read_bytes();source=self.source.read_bytes()
        payload=tool.load_read_batch(self.batch)
        self.assertEqual(len(payload['contexts']),1);self.assertEqual(payload['preparedRange'],[0,1])
        self.assertEqual(payload['media'],[]);self.assertTrue(payload['preparedNotActuallyReadYet'])
        list(tool.read_batch_contexts(self.batch,0,1))
        self.assertEqual(self.batch.read_bytes(),raw);self.assertEqual(self.source.read_bytes(),source)
        self.source.write_bytes(source+b' ')
        with self.assertRaisesRegex(ValueError,'PREPARED_SOURCE_CHANGED'):list(tool.read_batch_contexts(self.batch,0,1))

    def test_unsupported_children_shape_is_explicit(self):
        self.data['messages']={'not':'a list'}
        forward=self.read()['repliesOrForwards'][0]
        self.assertIsNone(forward['forwardedContentBoundary']['projectedChildren'])
        self.assertEqual(forward['forwardedContentBoundary']['messagesShape'],'ABSENT_OR_UNSUPPORTED')


if __name__=='__main__':unittest.main()
