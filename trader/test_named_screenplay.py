"""Production prose, translation and the real shared paper matcher."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch

from trader import intraday_feed,named_screenplay as named,screenplay
from trader.test_policy29 import context
from trader.test_screenplay import script


def fixture():
    ctx=context()
    ctx['account']=dict(positions=[],lots=[],known_equity=100000)
    front=[dict(r,name=r['symbol'],close=10) for r in ctx['universe'][:3]]
    data={'前三题材':[dict(front=front,core=[])],'持仓成本':dict(monitors=['SH000300'],positions=[]),
          '今日事实':dict(execute_day='2024-01-03')}
    body=script();sections=[]
    for b in body['scenarios']:
        b['candidates']=[r['symbol'] for r in front]
        lines=[f"{b['id']}（概率{b['probability']}%）", '前提：'+b['premise'],'观察 '+'、'.join(b['candidates'])]
        for rule in b['recognition']+b['invalidations']:
            pred=rule['conditions'][0];op={'gte':'≥','gt':'>','lt':'<'}[pred['op']]
            rule['quote']=f"{rule['at']}至{rule['until']} {rule['symbol']} 现价{op}{pred['value']}元"
            lines.append(rule['quote'])
        b['actions']=[]
        sections.append('\n'.join(lines))
    return ctx,data,body,'\n'.join(sections)


class ProductionNarrative(TestCase):
    def test_evening_officer_precedes_author_and_cannot_block_or_size(self):
        import json
        from trader import environment_officer as officer
        for valid in (True,False):
            with self.subTest(valid=valid), TemporaryDirectory() as tmp:
                root=Path(tmp);ctx,data,body,text=fixture()
                day='2026-11-11';ctx.update(day=day,information_cutoff=day+'T21:00:00+08:00')
                data['指数量能护盘银行']={'index':{}}
                (root/(day+'-market-phase.json')).write_text(json.dumps(dict(day=day,phase_label='修复',
                    observed_at=day+'T20:55:00+08:00',local_available_at=day+'T20:10:00+08:00')),'utf8')
                stages=[]
                def model(root,identity,system,request,**kwargs):
                    stages.append(identity)
                    if 'environment' in identity:
                        self.assertEqual(kwargs['model_id'],'mimo-v2.6-pro')
                        self.assertEqual(request['阶段'],'修复')
                        return {'阶段理由':'修复，晋级率回升。','指数与赚钱效应':'背离，权重弱而普涨。','开放打法':['分歧低吸'],
                                '转向条件':'跌破3200点换核心低吸' if valid else '跌破3200点空仓'},{}
                    if kwargs.get('prose'):
                        self.assertEqual('环境官参考' in request,valid)
                        return text,{}
                    return deepcopy(body),{}
                with patch.object(screenplay,'model_input',return_value={}):
                    answer,_=named.generate(ctx,data,root,invoke=model)
                self.assertEqual(len(stages),3)
                self.assertEqual(answer['environment_officer']['status'],'complete' if valid else 'unavailable')
                self.assertGreater(answer['author_call']['input_bytes'],0)
                officer.advise(root,ctx,data,lambda *a,**kw:self.fail('重复环境官调用'))

    def test_pro_transport_preserves_large_request_and_caps_output(self):
        from io import BytesIO
        import json
        from trader.rule29 import model_real_exam
        import model_io
        payload={'行情':'数'*8000}
        def reply(request,timeout):
            sent=json.loads(request.data)
            self.assertEqual(json.loads(sent['messages'][1]['content']),payload)
            self.assertEqual((sent['thinking'],timeout),({'type':'enabled'},300))
            self.assertNotIn('max_tokens',sent)
            self.assertEqual(sent['max_completion_tokens'],65536)
            stream=BytesIO(b'{"choices":[{"message":{"content":"ok"},"finish_reason":"stop"}],"usage":{}}')
            stream.headers={'Content-Type':'application/json'}
            return stream
        with TemporaryDirectory() as tmp,patch.object(model_io,'credential',return_value='test'),patch.object(model_io.urllib.request,'urlopen',side_effect=reply):
            _,record=model_real_exam.paid(Path(tmp),'daily-pro','system',payload,prose=True,production=True)
        self.assertEqual(record['input_bytes'],named.wire_bytes('system',payload))
        self.assertEqual(record['max_completion_tokens'],65536)

    def test_short_capped_pro_retries_once_with_new_seed(self):
        from trader.rule29 import model_real_exam
        from io import BytesIO
        import json
        import model_io
        for finish,body,repeat,expected in [('length','短',False,2),('stop','短',True,2),
                                             ('length','长'*1000,True,1)]:
            requests=[]
            def reply(request,timeout):
                requests.append(json.loads(request.data))
                capped=len(requests)==1 or repeat
                response=dict(choices=[dict(message=dict(content=body if capped else '恢复'),finish_reason=finish if capped else 'stop')],
                              usage=dict(completion_tokens=65536 if capped else 50))
                stream=BytesIO(json.dumps(response).encode());stream.headers={};return stream
            with patch.object(model_io,'credential',return_value='test'),patch.object(model_io.urllib.request,'urlopen',side_effect=reply):
                if repeat:
                    with self.assertRaises(model_io.ModelOutputError):model_io.call('s','u',model_id=model_io.PRO_MODEL,json_output=False)
                else:
                    answer,usage=model_io.call('s','u',model_id=model_io.PRO_MODEL,json_output=False)
                    self.assertEqual(answer,'恢复');self.assertEqual(usage['first_runaway']['usage']['completion_tokens'],65536)
            self.assertEqual(len(requests),expected)
            if expected==2:self.assertIn('seed',requests[1]);self.assertNotIn('seed',requests[0])

    def test_http_402_alerts_before_revision_failure(self):
        from trader.rule29 import model_real_exam
        import model_io
        from urllib.error import HTTPError
        with TemporaryDirectory() as tmp,patch.object(model_io,'JOURNAL',Path(tmp)),patch.object(model_io,'credential',return_value='dummy'), \
             patch.object(model_io,'application_error') as event,patch.object(model_io.urllib.request,'urlopen',side_effect=HTTPError('url',402,'balance',{},None)) as transport:
            with self.assertRaises(model_io.InsufficientBalanceError):
                model_io.production_pro('system','data',identity='screenplay-revision-13:30')
            line=next(Path(tmp).glob('ALERT-*.md')).read_text('utf8').strip()
            self.assertIn('screenplay-revision-13:30',line);self.assertIn('余额不足',line)
            event.assert_called_once_with(line);transport.assert_called_once()

    def test_20kb_input_reaches_model_with_protected_sections_intact(self):
        ctx,data,body,text=fixture();calls=[]
        protected={'守则v2':'交易守则','持仓成本':{'positions':['SH603381']},
                   '昨日剧本对账':{'pnl':-52605.49},'立场映射':'谨慎30% 中性50%'}
        payload={**protected,'历史对标':'A'*20000}
        def model(root,identity,system,request,**kwargs):
            calls.append(identity)
            if kwargs.get('prose'):
                self.assertGreater(named.wire_bytes(system,request),20000)
                self.assertEqual(request,payload)
                return text,{}
            return deepcopy(body),{}
        with TemporaryDirectory() as tmp,patch.object(screenplay,'model_input',return_value=deepcopy(payload)):
            answer,_=named.generate(ctx,data,Path(tmp),invoke=model)
        self.assertGreaterEqual(answer['input_budget']['before'],20000)
        self.assertIsNone(answer['input_budget']['limit'])
        self.assertEqual(answer['input_budget']['cuts'],[])
        self.assertEqual(len(calls),2)

    def test_revision_retries_flash_prose_conditions_without_rerunning_pro(self):
        from unittest.mock import Mock
        malformed={'updates':[dict(index=0,premise='守住昨收',
                    recognition='10:00–10:30持续站稳35.76上方',invalidations='跌回35.76下方或翻绿')]}
        call=Mock(side_effect=[('守住昨收',{}),(malformed,{}),
                               ({'updates':[],'revision_reason':'缺少可转写的条件'}, {})])
        result,_=named.revise_market(None,'test',{'branches':[]},{'id':'frozen'},'10:00',invoke=call)
        self.assertEqual(result['market_changes'],{})
        self.assertEqual([args.args[1] for args in call.call_args_list],['test-pro-0','test-flash-0','test-flash-1'])
        self.assertIn('条件对象数组',call.call_args.args[3]['纠错'])

    def test_revision_measures_utf8_before_call(self):
        requests=[]
        def model(root,identity,system,request,**kwargs):
            requests.append(named.wire_bytes(system,request))
            if kwargs.get('prose'):
                self.assertIn('SH603381',request['quotes'])
                return '按现有信号维持预案。',{}
            return {'updates':[],'revision_reason':'维持原认法'},{}
        payload={'branches':[dict(index=0,premise='开盘尚待确认'*500,candidates=['SH603381'],monitors=[])],
                 'quotes':{'SH603381':['10:00',{'price':20.98}]}}
        answer,usage=named.revise_market(None,'test',payload,{'id':'frozen'},'10:00',invoke=model)
        self.assertGreater(requests[0],3000)
        self.assertEqual(usage['stages'][0]['input_bytes'],requests[0])
        self.assertEqual(usage['stages'][0]['cuts'],[])
        self.assertEqual(answer['market_changes'],{})

    def test_new_stock_exit_and_next_session(self):
        for text in ('新买当日了结','当日买入的股票尾盘清仓','低吸买入后回落就卖出'):
            self.assertTrue(named.t1_errors(text),text)
        for text in ('新股当日不能卖出','新买股票最早次日才能卖','新买部分次日尾盘了结','今日只卖昨日底仓'):
            self.assertFalse(named.t1_errors(text),text)
        self.assertTrue(named.t1_errors('若破价当日尾盘兑现',new_exit=True))

    def test_single_rewrite_and_compilation_via_shared_matcher(self):
        ctx,data,body,text=fixture();stages=[]
        def model(root,identity,system,payload,**kwargs):
            stages.append(identity)
            answer=('新买当日了结。\n'+text if len(stages)==1 else text) if kwargs.get('prose') else deepcopy(body)
            return answer,dict(reasoning_tokens=1)
        with TemporaryDirectory() as tmp,patch.object(screenplay,'model_input',return_value={'行情':'样例'}):
            answer,usage=named.generate(ctx,data,Path(tmp),invoke=model)
            self.assertTrue((Path(tmp)/(ctx['day']+'-compile.json')).exists())
        self.assertEqual([s.rsplit('-named-',1)[1] for s in stages],['pro-0','pro-1','flash-1-0'])
        self.assertEqual(answer['narrative'],text)
        self.assertEqual(answer['compile_report']['compiled'],2)
        self.assertEqual(usage['reasoning_tokens'],3)

    def test_second_violation_stops_before_flash(self):
        ctx,data,_,text=fixture();stages=[]
        def model(root,identity,*args,**kwargs):
            stages.append(identity);return text+'新买当日了结。',{}
        with TemporaryDirectory() as tmp,patch.object(screenplay,'model_input',return_value={}):
            with self.assertRaisesRegex(ValueError,'T\\+1'):named.generate(ctx,data,tmp,invoke=model)
        self.assertEqual(len(stages),2)

    def test_unsupported_fact_or_invented_price_stays_out(self):
        ctx,data,body,text=fixture()
        body['scenarios'][0]['recognition'][0]['conditions'][0]['value']=888.88
        with self.assertRaisesRegex(ValueError,'原文'):named.validate_conversion(text,body,ctx,data,{})

    def test_group_and_market_count_round_trip_through_actual_matcher(self):
        from trader import conditions
        from trader.daily_plan import screenplay_sections
        ctx,data,body,text=fixture()
        s=body['scenarios'][0];codes=s['candidates']
        quote='10:00至11:00 '+ '、'.join(codes)+'中至少2只已封涨停'
        group=dict(at='10:00',until='11:00',count_at_least=2,quote=quote,
                   members=[dict(symbol=k,conditions=[dict(field='at_limit_up',op='eq',value=True)]) for k in codes])
        s['recognition']=[group];text=text.replace('前提：'+s['premise'],'前提：'+s['premise']+'。'+quote)
        market_quote='10:00至11:00 沪深两市跌停数至少3只'
        s['invalidations']=[dict(at='10:00',until='11:00',symbol='$market',quote=market_quote,
                                 conditions=[dict(field='limit_down_count',op='gte',value=3)])]
        text=text.replace(quote,quote+'。'+market_quote)
        registry={r['symbol']:r for r in data['前三题材'][0]['front']}
        plan=named.validate_conversion(text,body,ctx,data,registry)
        self.assertTrue(set(codes)<=screenplay.symbols(plan));self.assertNotIn('$market',screenplay.symbols(plan))
        parts=screenplay_sections(ctx,plan,dict(execute_day='2024-01-03'))
        self.assertIn('至少2只',str(parts))
        stamp='2024-01-03T10:01:00+08:00'
        obs={k:dict(end_at=stamp,facts=dict(at_limit_up=True)) for k in codes[:2]}
        self.assertTrue(screenplay._matches([group],obs,'2024-01-03',datetime.fromisoformat(stamp)))
        self.assertIsNone(conditions.compare(dict(field='limit_down_count',op='lte',value=8),
                                             dict(limit_down_count=2,limit_count_missing=None)))
        market=dict(day='2024-01-03',end_at=stamp,start_at=stamp,confirmed_by=stamp,observed_at=stamp,
                    match_exclusion='completed_bar_observation_only',traded_bar=True,at_limit_up=True,at_limit_down=False)
        count=intraday_feed.observed_limit_counts([dict(market,symbol=k) for k in codes]+[dict(market,symbol=codes[0])])[0]
        self.assertEqual(count['limit_up_count'],len(codes))
        self.assertTrue(conditions.compare(dict(field='limit_up_count',op='gte',value=2),conditions.facts(count)))

    def test_closed_bar_needs_a_later_visible_label_and_does_not_fill(self):
        dt=lambda t:datetime.fromisoformat('2026-11-09T'+t+':00+08:00')
        rows=[dict(supplier_time=dt(t).isoformat(),received_at=dt('09:33').isoformat(),
                   open=10,high=11,low=9,close=10,interval_minutes=1) for t in ('09:31','09:32')]
        def read(rows,cut):return intraday_feed.completed_minute_observation(rows,'SH000300','2026-11-09',dt(cut),'fixture')
        self.assertIsNone(read(rows[:1],'09:33'));self.assertIsNone(read(rows,'09:32'))
        event=read(rows,'09:33')
        self.assertEqual(event['end_at'],dt('09:32').isoformat());self.assertFalse(event['can_match'])


if __name__=='__main__':main()
