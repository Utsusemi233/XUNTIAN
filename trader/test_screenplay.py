"""Script input limits and real paper consumers, with synthetic observations."""
from datetime import datetime,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock,patch
import copy
import json
import sqlite3
import unittest
from contextlib import closing

from trader import test_intraday as harness
minute=harness.minute
limit=harness.limit
from trader.test_policy29 import context
from trader.test_ledger23 import BOOK
from trader import screenplay,decisions


def clause(symbol='SZ000001',field='price',op='gte',value=10.):
    return dict(at='10:00',until='11:00',symbol=symbol,conditions=[dict(field=field,op=op,value=value)])


def script():
    return dict(story=[dict(fact='合成观察样例。',inference='资金身份未知。')],bullish=['理由甲','理由乙'],
        bearish=['风险甲','风险乙'],stance='按认法决定。',revision_reason='合成初版',
        scenarios=[dict(id='S1',probability=60,premise='价格转强',recognition=[clause()],invalidations=[clause(op='lt',value=9.)],
            actions=[limit(10.05,entry_type='分歧低吸')]),
            dict(id='S2',probability=40,premise='继续走弱',recognition=[clause(op='lt',value=9.)],invalidations=[clause(op='gt',value=10.)],actions=[])],
        holding_branches=[],unmatched=dict(plan='等待三个固定点复核',buy_when='明确认法成立后才买'))


class ScriptRuntime(unittest.TestCase):
    def test_pre_fill_rechecks_core_for_an_already_triggered_order(self):
        day='2026-11-11';at=datetime.fromisoformat(day+'T10:14:06+08:00')
        order=dict(action='add',execute_day=day,screenplay_id='plan',screenplay_branch='S1',
                   triggered_at=day+'T10:13:00+08:00',status='pending')
        rule=clause(symbol='core',op='lt',value=9.)
        s=dict(screenplay_plan=dict(day=day,id='plan',scenarios=[dict(id='S1',invalidations=[rule])]),
               screenplay_branch_state={'S1':{'activated':True,'validity_status':'valid'}},
               screenplay_observations={'follower':dict(end_at=at.isoformat(),facts={'at_limit_up':True})})
        self.assertFalse(screenplay.check_pending_order(s,order,at))
        self.assertEqual(order['status'],'pending')
        s['screenplay_observations']['core']=dict(end_at=at.isoformat(),facts={'price':10.})
        self.assertTrue(screenplay.check_pending_order(s,order,at))
        s['screenplay_observations']['core']['facts']['price']=8.9
        self.assertFalse(screenplay.check_pending_order(s,order,at))
        self.assertEqual((order['status'],order['invalidation_check']['invalid']),('void',True))

    def setUp(self):
        self.h=harness.Intraday();self.h.setUp();self.ledger=self.h.ledger
        self.ledger.update_permissions(BOOK,'2024-01-02T15:31:00+08:00',self.h.permissions)
        self.context=context();self.context['account']=self.ledger.snapshot(BOOK)
        self.data={k:None for k in screenplay.KEYS}
        self.data['持仓成本']=dict(positions=[],monitors=['SH000300'])
        self.data['前三题材']=[dict(core=[],front=[dict(symbol='SZ000001')])]

    def tearDown(self):self.h.tearDown()

    def install(self,body=None):
        answer=screenplay.validate(body or script(),self.context,self.data)
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK)
            screenplay.install_state(s,answer,'2024-01-03','2024-01-02T21:00:00+08:00','script:0',screenplay.validation_context(self.context,self.data))
            s['screenplay_input']=self.data
            self.ledger._save(db,s,'2024-01-02T21:00:00+08:00','TEST_SCRIPT')
        return answer

    def test_probability_observability_and_all_holding_branches(self):
        bad=script();bad['scenarios'][0]['probability']=50
        with self.assertRaises(ValueError):self.install(bad)
        bad=script();bad['scenarios'][0]['recognition']=[clause(field='mainline_strength_rank',op='lte',value=3)]
        with self.assertRaises(ValueError):self.install(bad)
        bad=script();bad['scenarios'][0]['recognition']=[clause(field='abnormal_price_headroom_pct',op='lte',value=3)]
        with self.assertRaises(ValueError):self.install(bad)
        self.context['account']['positions']=[dict(symbol='SZ000001',sleeve='core',market_value=10000)]
        with self.assertRaises(ValueError):self.install()

    def test_daily_market_branches_require_three_to_five_candidates_at_five_to_twelve_percent(self):
        from trader.daily_plan import screenplay_sections
        body=script();actions=[]
        for symbol in ('SZ000001','SH600000','SH600036','SZ000002','SH600010','SH600011'):
            if symbol not in {r['symbol'] for r in self.context['universe']}:
                self.context['universe'].append(dict(self.context['universe'][0],symbol=symbol,source_id='close:'+symbol))
            actions.append(limit(10.05,entry_type='分歧低吸',symbol=symbol,target_weight=.05,
                                 source_refs=['close:'+symbol],exit_plan='次日冲高卖出'))
            actions[-1]['execution']['basis']='合成样例：指数和题材的认法均成立后，等个股在限价内回落承接。'
        body['scenarios'][0]['actions']=actions[:3]
        body['scenarios'][1]['actions']=actions[3:]
        self.data['前三题材'][0]['front']=[dict(symbol=a['symbol']) for a in actions]
        answer=screenplay.validate(body,self.context,self.data,daily=True)
        parts=dict(screenplay_sections(self.context,answer,dict(execute_day='2024-01-03')))
        for group,branch in zip((actions[:3],actions[3:]),answer['scenarios']):
            lines=parts[f"剧本 {branch['id']} · {branch['probability']}%"]
            for a in group:
                line=next(line for line in lines if line.startswith(a['symbol']))
                for value in ('分歧低吸','5.0%','次日冲高卖出'):self.assertIn(value,line)
        bad=copy.deepcopy(body);bad['scenarios'][1]['actions'].pop()
        with self.assertRaisesRegex(ValueError,'3–5'):screenplay.validate(bad,self.context,self.data,daily=True)
        bad=copy.deepcopy(body);bad['scenarios'][1]['actions']=actions
        with self.assertRaisesRegex(ValueError,'3–5'):screenplay.validate(bad,self.context,self.data,daily=True)
        bad=copy.deepcopy(body);bad['scenarios'][0]['actions'][0]['target_weight']=.01
        with self.assertRaisesRegex(ValueError,'5–12%'):screenplay.validate(bad,self.context,self.data,daily=True)

        compact=copy.deepcopy(body)
        for front in self.data['前三题材'][0]['front']:
            front['source_id']='close:'+front['symbol']
        for branch in compact['scenarios']:
            branch['actions']=[[a['symbol'],'short','buy','分歧低吸',.05,'观察题材','10:01','10:30',10.05,
                [],'同题材承接后限价低吸','下一交易日冲高卖出'] for a in branch['actions']]
        expanded=screenplay.validate(compact,self.context,self.data,daily=True)
        first=expanded['scenarios'][0]['actions'][0]
        self.assertEqual(first['source_refs'],['close:'+first['symbol']])
        self.assertEqual((first['target_weight'],first['execution']['limit_price'],first['exit_plan']),
                         (.05,10.05,'下一交易日冲高卖出'))
        self.assertIsInstance(compact['scenarios'][0]['actions'][0],list)

        self.install(body)
        change=dict(index=0,premise='合成：另等确认',recognition=[clause(value=10.2)],invalidations=[clause(op='lt',value=9.5)])
        at=datetime.fromisoformat('2024-01-03T10:00:00+08:00')
        call=Mock(return_value=(dict(updates=[change],revision_reason='原承接待确认'),{}))
        with patch('trader.screenplay.datetime',wraps=datetime) as clock:
            clock.now.return_value=at
            result=screenplay.revise(self.ledger,'2024-01-03',at,call=call)
            self.assertEqual(result['status'],'complete',result)
            self.assertTrue(screenplay.revise(self.ledger,'2024-01-03',at,call=call)['reused'])
        system,message=call.call_args.args
        self.assertEqual(system,screenplay.MARKET_REVISION_SYSTEM)
        self.assertLessEqual(len(system.encode())+len(message.encode()),3000)
        self.assertEqual(call.call_count,1)
        with closing(sqlite3.connect(self.ledger.path)) as db:state=self.ledger._get(db,BOOK)
        initial,updated=state['screenplay_versions']
        self.assertEqual(updated['scenarios'][0]['recognition'],change['recognition'])
        self.assertEqual(initial['scenarios'][0]['actions'],updated['scenarios'][0]['actions'])
        self.assertEqual(initial['scenarios'][1],updated['scenarios'][1])
        self.assertEqual(state['orders'],[])

    def test_recognition_creates_order_then_later_bar_fills_and_never_duplicates(self):
        self.install();out=self.h.match(minute())
        self.assertEqual(out['trades'],[])
        out=self.h.match(minute('2024-01-03T10:02:00+08:00'))
        self.assertEqual(len(out['trades']),1)
        self.assertEqual(out['trades'][0]['price'],10.05)
        self.assertEqual(self.h.match(minute('2024-01-03T10:02:00+08:00'))['trades'],[])
        report=screenplay.reconciliation(self.ledger,datetime.fromisoformat('2024-01-03T16:00:00+08:00'))
        self.assertEqual(report['matched'],['S1']);self.assertIsNone(report['cowardice_cost'])

    def test_reconciliation_separates_missing_quotes_unmatched_and_invalidation(self):
        self.install()
        cutoff=datetime.fromisoformat('2024-01-03T16:00:00+08:00')
        def assessment():
            return screenplay.reconciliation(self.ledger,cutoff)['recognition_assessment']
        self.assertEqual(assessment(),dict(S1='insufficient_observations',S2='insufficient_observations'))
        self.h.match(minute(close=9.99))
        self.assertEqual(assessment(),dict(S1='not_matched',S2='not_matched'))
        self.h.match(minute('2024-01-03T10:02:00+08:00',close=10.1))
        self.assertEqual(assessment(),dict(S1='observed_conditions_matched',S2='invalid_before_match'))
        self.h.match(minute('2024-01-03T10:03:00+08:00',open=8.95,low=8.8,high=9.,close=8.9))
        self.assertEqual(assessment()['S1'],'later_invalidated')

    def test_model_plan_preserves_three_buy_type_bases_without_rule_setup_or_j_confirmation(self):
        for kind in ('尾盘买/低吸套利','打板/接力','中线好价格'):
            with self.subTest(kind=kind):
                body=script();a=body['scenarios'][0]['actions'][0]
                a.update(entry_type=kind,exit_plan='巡天预期失效再退出，非历史资格结论')
                a['execution']['basis']='合成传递例：冰点身份/长期锚未核，不当历史事实'
                if kind=='中线好价格':
                    a['exit_conditions']=dict(long_trend_destroyed=dict(field='price',op='lt',value=9.7),long_trend_basis='巡天结构假设')
                answer=screenplay.validate(body,self.context,self.data)
                row=answer['scenarios'][0]['actions'][0]
                self.assertEqual(row['execution']['basis'],a['execution']['basis'])
                self.assertEqual(row['execution']['limit_price'],a['execution']['limit_price'])
                self.assertEqual(row['exit_plan'],a['exit_plan'])
                self.assertEqual(row['exit_conditions'],a.get('exit_conditions',{}))
                self.assertNotIn('owner_teaching',self.context);self.assertNotIn('rule29_setup',row)

    def test_model_structure_survives_fill_revision_and_next_evening_then_drives_holding_exit(self):
        dated='close:2024-01-02:SZ000001';self.context['universe'][0]['source_id']=dated
        body=script();s1=body['scenarios'][0];s1['premise']='巡天结构预期，非已确认历史长期锚'
        s1['recognition'][0]['until']='15:00';s1['invalidations']=[dict(clause(op='lt',value=9.7),until='15:00')]
        a=s1['actions'][0];a.update(sleeve='medium',entry_type='中线好价格',source_refs=[dated],exit_plan='结构低于9.7时重评退出')
        a['execution']['basis']='合成传递例：依据已见价格自主提出结构预期'
        a['exit_conditions']=dict(long_trend_destroyed=dict(field='price',op='lt',value=9.7),long_trend_basis='巡天假设，不是历史确认')
        self.install(body);self.h.match(minute());filled=self.h.match(minute('2024-01-03T10:02:00+08:00'))
        self.assertEqual(len(filled['trades']),1)
        self.h.match(minute('2024-01-03T13:29:00+08:00',close=9.6,low=9.5,ma250=12))
        with closing(sqlite3.connect(self.ledger.path)) as db:state=self.ledger._get(db,BOOK)
        origin=state['lots'][0]['origin']
        self.assertEqual(origin['screenplay_context']['invalidations'],s1['invalidations'])
        payload=screenplay.revision_input(state,datetime.fromisoformat('2024-01-03T13:30:00+08:00'))
        row=dict(zip(payload['action_fields'],payload['scripts'][0]['actions'][0]))
        self.assertEqual(row['execution']['basis'],a['execution']['basis']);self.assertEqual(row['exit_conditions'],a['exit_conditions'])
        self.assertEqual(row['exit_plan'],a['exit_plan']);self.assertEqual(payload['holds'][0]['sleeve'],'medium')
        screenplay.bounded(screenplay.REVISION_SYSTEM,payload,screenplay.REVISION_LIMIT)
        account=self.ledger.snapshot(BOOK);positions=screenplay.holding_positions(account,datetime.fromisoformat('2024-01-03T21:00:00+08:00'))
        self.assertEqual(positions[0]['entry_plans'][0]['exit_conditions'],a['exit_conditions'])
        self.assertEqual(positions[0]['entry_plans'][0]['source_refs'],[dated])
        next_context=copy.deepcopy(self.context);next_context.update(day='2024-01-03',account=account)
        next_context['universe'][0]['source_id']='close:2024-01-03:SZ000001'
        data=copy.deepcopy(self.data);data['持仓成本']['positions']=positions
        next_body=script();next_body['scenarios']=[dict(id='wait',probability=100,premise='其他前提待证',
            recognition=[clause(value=20)],invalidations=[clause(op='lt',value=5)],actions=[])]
        sell=limit(action='sell',target_weight=0,sleeve='medium',entry_type='中线好价格',source_refs=[dated],
            execution=dict(type='market',start='10:00',end='11:00',when=[],basis='巡天原结构假设被实际价格否定'))
        sell['exit_plan']='原结构失效退出'
        next_body['holding_branches']=[dict(symbol='SZ000001',sleeve='medium',
            expected=dict(recognition=[dict(clause(value=9.7),conditions=[dict(field='price',op='gte',value=9.7),dict(field='price',op='lt',value=10.5)])],actions=[]),
            better=dict(recognition=[clause(value=10.5)],actions=[]),worse=dict(recognition=[clause(op='lt',value=9.7)],actions=[sell]))]
        answer=screenplay.validate(next_body,next_context,data)
        with self.ledger.write() as db:
            state=self.ledger._get(db,BOOK)
            screenplay.install_state(state,answer,'2024-01-04','2024-01-03T21:00:00+08:00','script:next',screenplay.validation_context(next_context,data))
            self.ledger._save(db,state,'2024-01-03T21:00:00+08:00','TEST_NEXT_SCRIPT')
        later=screenplay.revision_input(state,datetime.fromisoformat('2024-01-04T10:00:00+08:00'))
        self.assertEqual(later['holds'][0]['entry_plans'][0]['exit_conditions'],a['exit_conditions'])
        screenplay.bounded(screenplay.REVISION_SYSTEM,later,screenplay.REVISION_LIMIT)
        # Even below the inactive policy MA250 metadata, the model uses its own structure.
        self.assertEqual(self.h.match(minute('2024-01-04T10:01:00+08:00',ma250=12))['trades'],[])
        triggered=self.h.match(minute('2024-01-04T10:02:00+08:00',open=9.7,high=9.8,low=9.5,close=9.6,ma250=12))
        self.assertEqual(triggered['trades'],[])
        sold=self.h.match(minute('2024-01-04T10:03:00+08:00',open=9.6,high=9.7,low=9.4,close=9.5,ma250=12))
        self.assertEqual([t['side'] for t in sold['trades']],['sell']);self.assertEqual(sold['portfolios'][BOOK]['lots'],[])

    def test_index_quote_can_recognize_without_fabricating_price_limits_or_fills(self):
        body=script();body['scenarios'][0]['recognition']=[clause('SH000300',value=4000)]
        body['scenarios'][0]['invalidations']=[clause('SH000300',op='lt',value=3990)]
        self.install(body)
        quote=minute(kind='quote',symbol='SH000300',price=4001.,can_match=False,
            match_exclusion='fallback_auction_open_close_only',upper=None,lower=None)
        self.assertEqual(self.h.match(quote)['trades'],[])
        self.assertEqual(len(self.h.match(minute('2024-01-03T10:02:00+08:00'))['trades']),1)

    def test_three_checkpoint_calls_are_small_and_idempotent(self):
        self.install();calls=Mock(side_effect=lambda system,content:(script(),{'synthetic':True}))
        for point in screenplay.CHECKPOINTS:
            at=datetime.fromisoformat('2024-01-03T'+point+':00+08:00')
            with patch('trader.screenplay.datetime') as clock:
                clock.now.return_value=at;clock.fromisoformat.side_effect=datetime.fromisoformat
                result=screenplay.revise(self.ledger,'2024-01-03',at,call=calls)
                self.assertEqual(result['status'],'complete',result)
                self.assertTrue(screenplay.revise(self.ledger,'2024-01-03',at,call=calls)['reused'])
        self.assertEqual(calls.call_count,3)
        for args in calls.call_args_list:
            system,content=args.args
            self.assertLessEqual(len(system.encode())+len(content.encode()),3000)

    def test_failed_revision_is_not_paid_twice(self):
        self.install();call=Mock(side_effect=RuntimeError('synthetic failure'))
        at=datetime.fromisoformat('2024-01-03T10:00:00+08:00')
        self.assertEqual(screenplay.revise(self.ledger,'2024-01-03',at,call=call)['status'],'failed')
        self.assertTrue(screenplay.revise(self.ledger,'2024-01-03',at,call=call)['reused'])
        self.assertEqual(call.call_count,1)

    def test_input_budget_blocks_before_model(self):
        with self.assertRaises(ValueError):screenplay.bounded(screenplay.SYSTEM,{'守则':'大'*6000},15000)

    def test_model_input_preserves_holdings_quotes_and_readonly_text(self):
        positions=[dict(symbol='SH601595',sleeve=s,quantity=q,cost=10.1,market_value=q*11,
            buy_days=['2026-11-04','2026-11-06']) for s,q in [('short',100),('medium',200)]]
        templates=[dict(template_id=str(i),template_formed_at='2026-11-07T02:00:00+08:00',
            source_ids=['928263807:000'+str(i),'928263807:000'+str(i+5),'860316836:7696334585712840792'],premise='原前提'+str(i)) for i in range(5)]
        data={k:None for k in screenplay.KEYS}
        data.update({'今日事实':dict(day='2026-11-06'),
            '隔夜外围':dict(rows=[dict(market_date='2026-11-05',close_points=100,observed_at='2026-11-07T01:00:00+08:00')]),
            '指数量能护盘银行':dict(turnover={},support=dict(columns=['symbol','estimated_cny'],
                rows=[['SH510300','539896500.00000'],['SH510050','-419283000.0000']])),
            '打法反馈':dict(day='2026-11-06',signal_day='2026-11-05',
                values=dict(floor_rebound_success_rate=4/19),n=dict(floor_rebound_success_rate=19),
                floor_coverage=dict(cohort_count=27,source_readable_count=27,complete_path_count=27,missing_count=0),
                reaction_feedback=dict(value=-.05265344001688524,sample_count=4,cohort_count=4,missing_count=0,
                    cohort_day='2026-11-05',unit='fraction',status='matured_next_close_price_proxy_on_observed_fixed_buy_crosses',
                    sell_price_cross_count=2,exit_path_missing_count=0,daily_touch_candidate_count=6,
                    signal_source_readable_count=6,source_unobserved_touch_count=0),
                cohort_rule='premium/MA5/tail: signal_day; counts/broken/floor: day',
                available_at='2026-11-07T04:53:41.123892+08:00',
                scope='post-close descriptive feedback; daily proxies are not executions'),
            '前三题材':[dict(name='一组',front=[dict(symbol='SH601595',close=35.76,source_id='close:2026-11-06:SH601595')]),
                dict(name='空组',front=[]),dict(name='二组',front=[dict(symbol='SZ002578',close=5.01,source_id='close:2026-11-06:SZ002578')])],
            '持仓成本':dict(positions=positions,abnormal=dict(status='closed_session_fields',meaning='收盘估计，非官方距离。无实时钟，禁盘中认法。',
                rows=[['SH601595','SH000002',[1,0,4],dict(status='公布后待重算',on='2026-11-09')],
                      ['SZ002578','SZ399107',[2,0,4],dict(status='公布后待重算',on='2026-11-09')]])),
            '守则v2':'12条原文','形成法一页版':'形成法原文',
            '条件模板':dict(templates=templates)})
        before=copy.deepcopy(data);packed=screenplay.model_input(data)
        def rows(table):return [{**table.get('common',{}),**dict(zip(table['columns'],r))} for r in table['rows']]
        self.assertEqual(rows(packed['持仓成本']['positions']),positions)
        restored=rows(packed['条件模板']['templates'])
        for template in restored:
            ids=[]
            for group in template['source_ids'].split(';'):
                key,value=group.split(':')
                if '[' in value:
                    prefix,suffix=value[:-1].split('[');messages=[prefix+v for v in suffix.split(',')]
                else:messages=value.split(',')
                ids.extend(key+':'+message for message in messages)
            template['source_ids']=ids
        self.assertEqual(restored,templates)
        self.assertEqual(packed['持仓成本']['abnormal']['restart_on'],'2026-11-09')
        self.assertEqual(packed['持仓成本']['abnormal']['rows'][0][3],'公布后待重算')
        self.assertEqual(packed['守则v2'],data['守则v2']);self.assertEqual(packed['形成法一页版'],data['形成法一页版'])
        feedback=packed['打法反馈'];reaction=feedback['reaction_feedback']
        self.assertEqual(feedback['真分钟覆盖'],dict(cohort=27,readable=27,complete=27,missing=0))
        self.assertEqual(reaction,dict(value=-.05265344001688524,n=4,cohort=4,missing=0,
            status='已观察固定买价穿越，次收成熟价代理',sell_cross=2,exit_gap=0,daily_touch=6,signal_readable=6,source_no_touch=0))
        self.assertEqual(feedback['rows'][0][1:3],[4/19,19])
        self.assertIn('/reaction: signal_day',feedback['cohort_rule'])
        self.assertEqual(feedback['signal_day'],'2026-11-05');self.assertEqual(feedback['available_at'],data['打法反馈']['available_at'])
        self.assertIn('非成交/净收益',feedback['units'])
        themes=packed['前三题材'];restored=rows(themes)
        for theme in restored:
            theme['front']=[dict(zip(themes['front_columns'],r)) for r in theme['front']]
            for quote in theme['front']:quote['source_id']=themes['source_id_format'].format(symbol=quote['symbol'])
        self.assertEqual(restored,data['前三题材'])
        self.assertEqual(packed['指数量能护盘银行']['support']['rows'],[['SH510300','539896500'],['SH510050','-419283000']])
        self.assertEqual(packed['指数量能护盘银行']['margin'],'缺')
        self.assertIn('缺',str(packed['隔夜外围']))
        self.assertEqual(data,before)

    def test_training_fact_respects_actual_version_clock_and_uses_existing_style_consumer(self):
        import os
        at=datetime.fromisoformat('2026-11-07T06:30:00+08:00')
        with TemporaryDirectory() as temp:
            here=Path(temp)/'trader';here.mkdir();path=here/'summary.json'
            row=dict(source_cutoff='2026-11-07T05:50:29.419544+08:00',sessions=727,buy_fills=143,sell_fills=138,
                net_return=-.5021748938989116,max_drawdown=.5437327461912197,fees=435678.00999999966,
                missing_source_stockdays=1172,ending_stale_marks=[dict(market_value=33878.00018845414),dict(market_value=55552.00352662632)])
            path.write_text(json.dumps(row),'utf8');stamp=at.timestamp();os.utime(path,(stamp,stamp))
            with patch.object(screenplay,'HERE',here):
                self.assertIsNone(screenplay.training_fact(at-timedelta(seconds=1),path))
                fact=screenplay.training_fact(at,path)
                self.assertEqual(fact['available_at'],at.isoformat());self.assertEqual(fact['path'],'trader/summary.json')
                self.assertIn('727日、买143/卖138',fact['fact']);self.assertIn('-50.217489%',fact['fact'])
                self.assertIn('非J本人/前向成绩',fact['fact']);self.assertIn('五买型未齐',fact['fact'])
                row['source_cutoff']='2026-11-08T00:00:00+08:00';path.write_text(json.dumps(row),'utf8');os.utime(path,(stamp,stamp))
                self.assertIsNone(screenplay.training_fact(at,path))
            context=dict(style_feedback=dict(values={'x':1}))
            with patch.object(screenplay,'training_fact',return_value=fact) as read:
                packed=screenplay.style_feedback(context,at)
                self.assertEqual(packed['research_fact'],fact);read.assert_called_once_with(at)
                self.assertNotIn('research_fact',context['style_feedback'])

    def test_template_research_keeps_selected_order_unknowns_and_real_version_cutoff(self):
        import os
        at=datetime.fromisoformat('2026-11-07T07:20:00+08:00')
        selected=dict(status='未来认法未成立',templates=[dict(template_id='J-script-'+i) for i in ['17','03','08','06','20']])
        common=dict(statistical_unit='核心证券日',cohort_count=30,observed_outcomes=30,missing_outcomes=0,
            mean_close_price_return=-.017515265941619874,missing_full_premise='完整前提未知')
        table=[dict(common,template_id='J-script-03'),dict(common,template_id='J-script-01')]
        for i in ['08','17']:table.append(dict(common,template_id='J-script-'+i,cohort_count=None,observed_outcomes=None,missing_outcomes=None,mean_close_price_return=None))
        table.append(dict(common,template_id='J-script-06',cohort_count=875,observed_outcomes=874,missing_outcomes=1,
            conditional_next_technology_up={'银行跌科技涨→':dict(n=455,up=224),'银行涨科技跌→':dict(n=419,up=205)}))
        table.append(dict(common,template_id='J-script-20',observed_high_open_branches=dict(n=83285,counts={'下探且收盘仍低于开盘':38471,'下探后收盘回到开盘或以上':34951,'日内未跌破开盘价':9863})))
        packet=dict(available_at='2026-11-07T07:11:00+08:00',source_cutoff='2026-11-07T07:03:00+08:00',
            first_day='2020-01-02',through='2026-11-06',templates=table)
        before=copy.deepcopy(selected)
        with TemporaryDirectory() as temp:
            here=Path(temp)/'trader';here.mkdir();path=here/'scorecard.json';path.write_text(json.dumps(packet),'utf8')
            os.utime(path,(at.timestamp(),at.timestamp()))
            with patch.object(screenplay,'HERE',here):
                self.assertEqual(screenplay.template_research(selected,'2026-11-06',at-timedelta(seconds=1),path),before)
                self.assertEqual(screenplay.template_research(selected,'2026-11-06',datetime.fromisoformat('2026-11-06T21:00:00+08:00'),path),before)
                result=screenplay.template_research(selected,'2026-11-06',at,path)
        self.assertEqual(selected,before)
        self.assertEqual([r['template_id'] for r in result['templates']],[r['template_id'] for r in before['templates']])
        rows={r['template_id']:r['research'] for r in result['templates']}
        self.assertEqual(rows['J-script-03']['result'],-.017515265941619874)
        self.assertEqual(rows['J-script-06']['result'],{'银行跌科技涨→':[224,455],'银行涨科技跌→':[205,419]})
        self.assertIsNone(rows['J-script-08']['n']);self.assertIsNone(rows['J-script-17']['result'])
        self.assertNotIn('J-script-01',rows);self.assertEqual(result['research_source']['available_at'],at.isoformat())

    def test_training_fact_updates_only_after_both_new_report_versions_are_available(self):
        import os
        def clock(value):return datetime.fromisoformat('2026-11-07T'+value+'+08:00')
        with TemporaryDirectory() as temp:
            here=Path(temp)/'trader';root=here/'rule29/daily_exam_v2/entry-audit'
            old=root/'account-training-p00-tick-correction/summary.json';new=root/'account-training-p00-exit-source-update/summary.json'
            old.parent.mkdir(parents=True);new.parent.mkdir(parents=True)
            previous=dict(source_cutoff=clock('05:50:00').isoformat(),sessions=727,buy_fills=143,sell_fills=138,
                net_return=-.5021748938989116,max_drawdown=.5437327461912197,fees=435678.01,missing_source_stockdays=1172,
                ending_stale_marks=[],ending_positions=[dict(symbol=s) for s in ['A','B','C','D','SZ002952']],buy_fills_by_type={'分歧低吸':24})
            current=dict(previous,source_cutoff=clock('07:42:00').isoformat(),buy_fills=145,sell_fills=144,
                net_return=-.40738979970774847,max_drawdown=.4921568521069918,fees=430693.60,
                ending_positions=[dict(symbol='SZ002952')],buy_fills_by_type={'分歧低吸':26},remaining_source_classifications={'unexplained_source_gap':665})
            for path,row,at in [(old,previous,clock('06:26:00')),(new,current,clock('07:50:00'))]:
                path.write_text(json.dumps(row),'utf8');os.utime(path,(at.timestamp(),at.timestamp()))
            report=new.with_name('补源对照.md');report.write_text('补源对照','utf8');at=clock('07:53:00');os.utime(report,(at.timestamp(),at.timestamp()))
            with patch.object(screenplay,'HERE',here):
                self.assertIn('tick-correction',screenplay.training_fact(clock('07:52:00'))['path'])
                fact=screenplay.training_fact(clock('07:54:00'))
                self.assertEqual(fact['available_at'],clock('07:53:00').isoformat())
                for value in ['145买/144卖','-40.73898%','49.21569%','430693.60','未知分钟窗665','4旧长仓全退','增2低吸','-50.217489%']:
                    self.assertIn(value,fact['fact'])
                current['source_cutoff']=clock('06:00:00').isoformat();new.write_text(json.dumps(current),'utf8');at=clock('07:50:00');os.utime(new,(at.timestamp(),at.timestamp()))
                self.assertIn('tick-correction',screenplay.training_fact(clock('07:40:00'))['path'])
                cached=dict(style_feedback=dict(values={},research_fact=fact))
                early=screenplay.style_feedback(cached,datetime.fromisoformat('2026-11-06T21:00:00+08:00'))
                self.assertNotIn('research_fact',early);self.assertEqual(cached['style_feedback']['research_fact'],fact)
                chain=root/'account-training-p00-chain-source-update/summary.json';chain.parent.mkdir()
                row=dict(current,source_cutoff=clock('08:13:00').isoformat(),net_return=-.3853442245487766,
                    max_drawdown=.4496783398347177,fees=450907.19,missing_source_stockdays=46,
                    remaining_source_classifications={'official_suspension':29,'provider_reported_suspension':17})
                chain.write_text(json.dumps(row),'utf8');at=clock('08:20:00');os.utime(chain,(at.timestamp(),at.timestamp()))
                report=chain.with_name('资金链补源对照.md');report.write_text('本账实际消费本665批次2个有路径窗口；两笔次日退出。','utf8')
                at=clock('08:24:00');os.utime(report,(at.timestamp(),at.timestamp()))
                self.assertIn('exit-source-update',screenplay.training_fact(clock('08:23:00'))['path'])
                latest=screenplay.training_fact(clock('08:25:00'))
                self.assertEqual(latest['available_at'],clock('08:24:00').isoformat())
                for value in ['-38.534422%','44.967834%','450907.19','665批2窗/次日退','请求窗未释0','停牌46(官29/供17)','公司行为/旧数量假设局限']:
                    self.assertIn(value,latest['fact'])
                self.assertNotIn('未知分钟窗665',latest['fact'])
                self.assertIn('exit-source-update',screenplay.training_fact(clock('07:54:00'))['path'])

    def test_background_uses_version_reader_and_keeps_shsz_scope(self):
        import pandas as pd
        at=datetime.fromisoformat('2026-11-07T03:00:00+08:00')
        packet=dict(market_day='2026-11-06',details_path=str(screenplay.HERE/'data/latest-v5.json'),
            available_at=at.isoformat(),overseas=[],bank_tech=[],
            etf_share_estimates=[dict(symbol=str(i),day='2026-11-05',estimated_cny=str(i),status='available',observed_at=at.isoformat()) for i in range(7)],
            etf_estimate_definition='share delta times same-day price; proxy',
            turnover=dict(day='2026-11-06',amount_yuan=100,scope='reported market',observed_at=at.isoformat()),
            margin=dict(day='2026-11-05',nov6='unknown'))
        frame=pd.DataFrame([dict(exchange_id=k,rzrqye=v,observed_at=at.isoformat(),source=k) for k,v in [('SSE',12),('SZSE',11),('BSE',3)]])
        history=dict(margin=frame,manifest_path=str(screenplay.HERE/'data/manifest-v7.json'),available_at=at.isoformat())
        with patch('trader.data.sources.market_background.reader.read_latest',return_value=packet) as latest,patch('trader.data.sources.market_background.reader.read_history',return_value=history):
            result=screenplay.background('2026-11-06',at)
        latest.assert_called_once_with(at)
        self.assertEqual(len(result['etf_share_proxy']['rows']),7)
        self.assertEqual(result['margin']['shsz_total_yuan'],23)
        self.assertEqual({r['exchange'] for r in result['margin']['rows']},{'SSE','SZSE'})
        self.assertIn('manifest-v7',result['margin']['source'])
        self.assertEqual(result['market_turnover_reported']['scope'],'reported market')

    def test_daily_background_keeps_latest_overnight_and_exact_domestic_day_with_unknowns(self):
        import pandas as pd
        from trader.data.sources.market_background import reader
        at=datetime.fromisoformat('2026-11-08T21:05:00+08:00');day='2026-11-06'
        daily=dict(available_at='2026-11-07T14:02:15+08:00',path=str(screenplay.HERE/'data/daily-background.parquet'),
            frame=pd.DataFrame([dict(day=day,nasdaq_day='2026-11-05',nasdaq_close=100.,
                etf_510300_share_change=10.,etf_510300_estimated_cny=40.,etf_510300_status='available',
                bank_close=20.,bank_change_pct=1.,technology_close=30.,technology_change_pct=-2.,
                margin_sse_yuan=1000.,margin_szse_yuan=float('nan'),margin_total_yuan=float('nan'))]))
        recent=dict(overnight=dict(rows=[dict(instrument='纳斯达克',market_date='2026-11-06',close_points=110.)],source='latest-compact.json'),
            market_turnover_reported=dict(day=day,amount_yuan=123.))
        with patch.object(reader,'read_daily',return_value=daily) as read,patch.object(screenplay,'_snapshot_background',return_value=recent):
            result=screenplay.background(day,at)
        read.assert_called_once_with(at,day,day)
        self.assertEqual(result['overnight']['rows'][0]['market_date'],'2026-11-06')
        self.assertEqual(result['overnight']['rows'][0]['close_points'],110.)
        self.assertEqual(result['etf_share_proxy']['rows'][0][1:4],[day,10.,40.])
        self.assertEqual(result['margin']['rows'][0]['balance_yuan'],1000.)
        self.assertIsNone(result['margin']['rows'][1]['balance_yuan']);self.assertIsNone(result['margin']['shsz_total_yuan'])
        self.assertEqual(result['bank_technology']['rows'][0]['market_date'],day)
        self.assertEqual(result['market_turnover_reported']['amount_yuan'],123.)
        screenplay.compact(result)

    def test_template_filter_uses_formation_time_and_explicit_background(self):
        at=datetime.fromisoformat('2026-11-07T03:00:00+08:00');formed='2026-11-07T02:00:00+08:00'
        names=['周五新题材','周五拉、周一一字','分歧到二分','一周节奏','跷跷板','银行节点','救市只托','单边下跌日','急杀后企稳','地板反核/翘板',
            '弱转强','抱团瓦解','抱团出货','解套剧本','政策底到市场底','对标历史节点','补票','第二个加强题材','焚诀','高开砸再吸']
        rows=[dict(record_type='template',template_id='J-script-'+str(i),name=name,
            premise='source premise',recognition='source recognition',action='source action',invalidation='source unknowns',
            template_formed_at=formed,interpretation_available_at=formed,source_latest_at='2026-11-06T14:00:00+08:00',
            source_quotes=[dict(source_id='original-'+str(i),published_at='2026-11-06T14:00:00+08:00')],
            actual_later_path=[{'must_not_send':'future result'}]) for i,name in enumerate(names,1)]
        rows.append(dict(record_type='script_index',source_id='must-not-send-index'))
        path=Path(self.h.temp.name)/'library.jsonl';path.write_text('\n'.join(json.dumps(r) for r in rows),encoding='utf8')
        context=dict(day='2026-11-06',environment={'hs300_vs_ma20':-.01},account={'lots':[]},
            rule29={'stock_observations':[dict(symbol='SZ000001',daily={'day_return':.01})],'limit_review_groups':[{},{}]},
            owner_teaching={'body':'- 2026-11-06T10:20:25+08:00｜J｜消息ID：actual-14｜588170昨天追高都不见得说亏多少\n- 2026-11-07T04:00:00+08:00｜J｜消息ID：future-14｜追高解套'})
        ext=dict(bank_technology={'rows':[dict(symbol='SZ399986',market_date=context['day'],change_pct=1),dict(symbol='SH000993',market_date=context['day'],change_pct=-1)]})
        picked=screenplay.select_templates(context,ext,at,path=path)
        self.assertEqual([r['template_id'] for r in picked],['J-script-6','J-script-8'])
        self.assertTrue(all(r['template_formed_at']==formed and r['source_ids'] and r['unconfirmed'] for r in picked))
        self.assertNotIn('future result',str(picked));self.assertNotIn('must-not-send-index',str(picked))
        assessed=screenplay.assess_templates(context,ext,at,path=path)
        self.assertEqual(len(assessed),20)
        selection=screenplay.template_selection(assessed)
        self.assertEqual(len(selection['templates']),2)
        self.assertIn('不足3条',selection['status'])
        by_name={r['name']:r for r in assessed}
        self.assertEqual(by_name['高开砸再吸']['match_status'],'不适用')
        self.assertEqual(by_name['周五新题材']['match_status'],'前提待核')
        self.assertEqual(by_name['第二个加强题材']['match_status'],'前提待核')
        self.assertEqual(by_name['焚诀']['match_status'],'前提待核')
        self.assertIn('actual-14',str(by_name['解套剧本']['evidence']))
        self.assertNotIn('future-14',str(assessed))
        context['public_sources']={'kpl_content':dict(day=context['day'],
            sources={'sentiment_live_news':dict(observed_at='2026-11-06T19:00:00+08:00')},
            features={'sentiment_live_news':dict(rows=[{'raw':{'comment':'指数下跌。市场全天弱势轮动，整体氛围低迷。'}}])})}
        reviewed={r['name']:r for r in screenplay.assess_templates(context,ext,at,path=path)}
        for name in ('周五拉、周一一字','焚诀'):
            self.assertIn('弱势轮动',str(reviewed[name]['evidence']))
            self.assertEqual(reviewed[name]['match_status'],'前提待核')
        self.assertIn('周末发酵',str(reviewed['周五拉、周一一字']['unconfirmed']))
        self.assertEqual([r['template_id'] for r in screenplay.select_templates(context,ext,at,path=path)],['J-script-6','J-script-8'])
        context['public_sources']['kpl_content']['sources']['sentiment_live_news']['observed_at']='2026-11-07T04:00:00+08:00'
        self.assertIsNone(screenplay.closed_rotation_note(context,at))
        context['public_sources']['kpl_content']['sources']['sentiment_live_news']['observed_at']='2026-11-06T19:00:00+08:00'
        context['public_sources']['kpl_content']['features']['sentiment_live_news']['rows'][0]['raw']['comment']='市场并非全天弱势轮动。'
        self.assertIsNone(screenplay.closed_rotation_note(context,at))
        self.assertEqual(screenplay.select_templates(context,ext,at.replace(hour=1),path=path),[])
        ext['bank_technology']['rows'][1]['change_pct']=1
        self.assertEqual(screenplay.select_templates(context,ext,at,path=path),[])
        ext['bank_technology']['rows'][0]['change_pct']=-1
        reverse=screenplay.select_templates(context,ext,at,path=path)
        self.assertEqual([r['template_id'] for r in reverse],['J-script-6'])
        self.assertIn('银行跌、科技涨',str(reverse[0]['evidence']))

    def test_abnormal_background_keeps_units_reset_and_actual_request(self):
        at=datetime.fromisoformat('2026-11-07T03:00:00+08:00')
        estimate=dict(status='source_backed_closed_price_estimate',
            up=dict(price_headroom_pct=3.5218622683,distance_pp=4.0482735053),
            down=dict(price_headroom_pct=-28.275166503,distance_pp=31.101813416))
        raw=dict(status='closed_session_fields',available_at='2026-11-07T02:39:13+08:00',missing_symbols=[],rows=[
            dict(symbol='SH601595',status='closed_session_diagnostics',benchmark='SH000002',
                event_counts_10d=dict(up=0,down=0,required=4),price_distances={'ordinary':estimate}),
            dict(symbol='SZ002578',status='closed_session_diagnostics',benchmark='SZ399107',
                event_counts_10d=dict(up=2,down=0,required=4),price_distances={'ordinary':dict(status='awaiting_next_session_after_publication',counter_restarts_on='2026-11-09')})])
        with patch('trader.data.sources.abnormal_moves.read_scenario_fields',return_value=raw) as read:
            result=screenplay.abnormal_background(['SZ002578','SH601595','SZ002578'],'2026-11-06',at)
        read.assert_called_once_with(['SH601595','SZ002578'],market_day='2026-11-06',as_of=at)
        self.assertEqual(result['rows'][0][3],[3.52,4.05,-28.28,31.1])
        self.assertEqual(result['rows'][1][2],[2,0,4])
        self.assertEqual(result['rows'][1][3],dict(status='公布后待重算',on='2026-11-09'))
        self.assertFalse(result['intraday_recognition_usable']);self.assertIsNone(result['actual_live_quote_clock'])
        with patch('trader.data.sources.abnormal_moves.read_scenario_fields',return_value=dict(status='not_available_at_cutoff',rows=[])):
            unavailable=screenplay.abnormal_background(['SH601595'],'2026-11-06',at)
        self.assertEqual(unavailable['status'],'not_available_at_cutoff');self.assertNotIn('rows',unavailable)

    def test_current_candidates_generate_our_hypotheses_without_j_naming(self):
        at=datetime.fromisoformat('2026-11-07T03:00:00+08:00');day='2026-11-06'
        method=[]
        for i,name in [(3,'分歧到二分'),(6,'银行节点'),(8,'单边下跌日'),(17,'补票')]:
            method.append(dict(record_type='template',template_id='J-script-'+str(i),name=name,
                premise='历史实例云南/磷化铟',recognition='历史股票认法',action='历史动作',invalidation='历史日期失效',
                template_formed_at='2026-11-07T02:00:00+08:00',interpretation_available_at='2026-11-07T02:00:00+08:00',
                source_latest_at='2026-11-04T14:07:00+08:00',source_quotes=[dict(source_id='original-'+str(i),published_at='2026-11-04T14:07:00+08:00')]))
        path=Path(self.h.temp.name)/'applications.jsonl';path.write_text('\n'.join(json.dumps(t) for t in method),encoding='utf8')
        stocks=[dict(symbol=s,current_daily_board_height=h,daily=dict(open_raw=o,low_raw=l,close_raw=c,day_return=r),moving_average_raw={'10':ma})
            for s,h,o,l,c,r,ma in [('SZ002578',5,5.01,4.88,5.01,.1011,3.769),('SH603381',4,20.74,20.74,20.74,.1003,15.74),('SH600207',1,4.32,4.32,4.88,.0991,4.286)]]
        context=dict(day=day,environment={'hs300_vs_ma20':-.01},account={'lots':[]},
            universe=[dict(symbol=s['symbol'],source_id='close:'+day+':'+s['symbol']) for s in stocks],
            rule29=dict(day=day,stock_observations=stocks,kpl_strength=[dict(code='PV',name='光伏')],volume_reference={'turnover_ratio60':.90},
                limit_review_groups=[dict(board_id='PV',observed_stock_codes=[s['symbol'][2:] for s in stocks],native_strength_curve={'last5':[
                    dict(day=d,value=v,source_available_at='2026-11-06T23:00:00+08:00') for d,v in [('2026-11-04',7518),('2026-11-05',14744),('2026-11-06',3680)]]})]))
        ext=dict(bank_technology={'rows':[dict(symbol='SZ399986',market_date=day,change_pct=1),dict(symbol='SH000993',market_date=day,change_pct=-1)]})
        picked=screenplay.select_templates(context,ext,at,path=path)
        self.assertEqual([t['template_id'] for t in picked],['J-script-3','J-script-6','J-script-8','J-script-17'])
        self.assertNotIn('owner_teaching',context)
        for t in (picked[0],picked[-1]):
            self.assertEqual(t['match_status'],'有据假设，待认法');self.assertTrue(t['counterevidence'])
            self.assertIn('巡天假设',t['application']['premise']);self.assertNotIn('云南',str(t['application']))
            self.assertIn('SZ002578',str(t['application']))
        data={k:None for k in screenplay.KEYS};data.update({'持仓成本':dict(positions=[]),'前三题材':[],
            '指数量能护盘银行':dict(turnover={}), '打法反馈':{},'条件模板':dict(templates=picked)})
        outbound=screenplay.model_input(data)['条件模板']['templates']
        restored=[{**outbound.get('common',{}),**dict(zip(outbound['columns'],r))} for r in outbound['rows']]
        self.assertNotIn('云南',str(restored));self.assertEqual(restored[0]['source_ids'],['original-3'])
        counter=copy.deepcopy(context)
        for p,v in zip(counter['rule29']['limit_review_groups'][0]['native_strength_curve']['last5'],[5,4,3]):p['value']=v
        counter['rule29']['stock_observations'][0]['daily']['low_raw']=5.01
        rejected=screenplay.select_templates(counter,ext,at,path=path)
        self.assertEqual([t['template_id'] for t in rejected],['J-script-6','J-script-8'])

    def test_evening_history_keeps_counts_conditions_caution_and_availability(self):
        ready='2026-11-07T14:00:23+08:00';rows=[]
        for number,name,rank,group,primary,settled,secondary in [
                (8,'单边下跌日',5,'前五候选',1,1,0),(6,'银行节点',4,'前五候选',1,1,0),
                (9,'急杀后企稳',14,'历史不灵，慎用',0,2,1)]:
            rows.append(dict(record_type='template',template_id=f'J-script-{number:02}',name=name,
                premise='原前提',recognition='原认法',action='原动作',invalidation='原失效',
                template_formed_at='2026-11-07T02:00:00+08:00',interpretation_available_at='2026-11-07T02:00:00+08:00',
                source_latest_at='2026-11-06T10:00:00+08:00',source_quotes=[dict(source_id='original-'+str(number),published_at='2026-11-06T10:00:00+08:00')],
                evening_history=dict(available_at=ready,rank=rank,group=group,primary=primary,settled=settled,
                    secondary_with_plan=secondary,pending=0,condition_note=name+'的适用前提')))
        path=Path(self.h.temp.name)/'ranked-library.jsonl'
        path.write_text('\n'.join(json.dumps(r,ensure_ascii=False) for r in rows),encoding='utf8')
        context=dict(day='2026-11-06',environment={'hs300_vs_ma20':-.01},account={'lots':[]},rule29={})
        ext=dict(bank_technology={'rows':[dict(symbol='SZ399986',market_date=context['day'],change_pct=1),dict(symbol='SH000993',market_date=context['day'],change_pct=-1)]})
        before=screenplay.template_selection(screenplay.assess_templates(context,ext,datetime.fromisoformat('2026-11-07T13:59:59+08:00'),path=path))
        self.assertEqual([r['template_id'] for r in before['templates']],['J-script-08','J-script-06'])
        self.assertNotIn('evening_history',str(before))
        selection=screenplay.template_selection(screenplay.assess_templates(context,ext,datetime.fromisoformat(ready),path=path))
        self.assertEqual([r['template_id'] for r in selection['templates']],['J-script-06','J-script-08'])
        self.assertIn('历史不灵，慎用 09',selection['status'])
        selection['templates'][0]['evidence'].append('行情ID：尚未随包送达')
        data={k:None for k in screenplay.KEYS};data.update({'持仓成本':dict(positions=[]),'前三题材':[],
            '隔夜外围':{'nasdaq':None},'指数量能护盘银行':dict(turnover={}), '打法反馈':{},'条件模板':selection})
        view=screenplay.model_input(data)['条件模板'];table=view['templates']
        restored=[{**table.get('common',{}),**dict(zip(table['columns'],r))} for r in table['rows']]
        for row in restored:
            history=dict(zip(view['history_columns'],row['evening_history']))
            self.assertEqual((history['primary'],history['settled'],history['secondary_with_plan']),(1,1,0))
            self.assertIn('适用前提',history['condition_note'])
        self.assertEqual(view['history_available_at'],ready)
        self.assertIsInstance(selection['templates'][0]['evening_history'],dict)

    def test_t_template_requires_lifted_existing_lots_and_keeps_sleeve(self):
        at=datetime.fromisoformat('2026-11-07T03:00:00+08:00')
        row=dict(record_type='template',template_id='J-script-20',name='高开砸再吸',premise='已有先手',recognition='次早高开',
            action='先卖再吸',position='未给比例',invalidation='不高开不成立',template_formed_at='2026-11-07T02:00:00+08:00',
            interpretation_available_at='2026-11-07T02:00:00+08:00',source_latest_at='2026-08-24T14:00:00+08:00',
            source_quotes=[dict(source_id='original-20',published_at='2026-08-24T14:00:00+08:00')])
        path=Path(self.h.temp.name)/'holding-template.jsonl';path.write_text(json.dumps(row),encoding='utf8')
        c=dict(day='2026-11-06',account={'lots':[dict(sleeve='short',symbol='SZ000001',buy_day='2026-11-06',quantity=100,cost=1000)]},
            universe=[dict(symbol='SZ000001',close=11,source_id='close:actual')],
            rule29={'stock_observations':[dict(symbol='SZ000001',daily={'day_return':.02})]})
        picked=screenplay.select_templates(c,{},at,path=path)
        self.assertEqual([r['template_id'] for r in picked],['J-script-20'])
        self.assertIn('short/SZ000001',str(picked[0]['evidence']))
        self.assertIn('明日高开',str(picked[0]['unconfirmed']))
        c['account']['lots'][0]['cost']=1200
        self.assertEqual(screenplay.select_templates(c,{},at,path=path),[])
        c['account']['lots'][0].update(cost=1000,buy_day='2026-11-09')
        self.assertEqual(screenplay.select_templates(c,{},at,path=path),[])

    def test_human_cost_replays_original_conditions_fees_and_end_mark(self):
        self.install();self.h.match(minute())
        with self.ledger.write() as db:
            s=self.ledger._get(db,BOOK);o=s['orders'][-1]
            o.update(status='human_skipped',human_nonexecution=True,reason='explicit synthetic human choice')
            self.ledger._save(db,s,'2024-01-03T10:01:30+08:00','TEST_HUMAN_CHOICE')
        self.h.match(minute('2024-01-03T10:02:00+08:00'))
        self.h.match(dict(symbol='SZ000001',day='2024-01-03',kind='price_point',point='close',
            end_at='2024-01-03T15:00:00+08:00',observed_at='2024-01-03T15:00:00+08:00',
            price=10.3,upper=11.,lower=9.,source='explicit synthetic closing price',price_basis='unadjusted',can_match=True))
        report=screenplay.reconciliation(self.ledger,datetime.fromisoformat('2024-01-03T16:00:00+08:00'))
        self.assertGreater(report['cowardice_cost'],0)
        self.assertEqual(report['counterfactual_trades'],1)
        self.assertEqual(self.ledger.trades(BOOK),[])

    def test_watch_uses_current_minute_and_exits_at_lunch(self):
        from trader import run
        clock=[datetime.fromisoformat('2026-11-09T11:30:00+08:00')]
        def tick(args,*,execution_from=None):
            self.assertIn('--skip-revision',args)
            clock[0]=datetime.fromisoformat('2026-11-09T11:31:00+08:00');return dict(status='synthetic tick')
        with TemporaryDirectory() as directory,patch('trader.run.HERE',Path(directory)),patch('trader.run.datetime') as date,patch('trader.run._calendar',return_value=['2026-11-09']),patch('trader.run.main',side_effect=tick) as tick_call,patch('trader.run.dump'),patch('time.sleep'):
            date.now.side_effect=lambda *args:clock[0]
            result=run.watch_intraday()
        self.assertEqual(result['ticks'],1);self.assertEqual(tick_call.call_count,1)


if __name__=='__main__':unittest.main()
