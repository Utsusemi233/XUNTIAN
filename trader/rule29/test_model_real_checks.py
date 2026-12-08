import unittest
from datetime import datetime
from unittest.mock import Mock
from trader import screenplay
from model_real_checks import fact_errors,check_conversion,probability_units,prose_scenarios,quoted_numbers,manual_quote_present,compile_available_clauses,prepare_transcription


class CheckTests(unittest.TestCase):
    def test_order_number_is_not_a_buy_type_and_exact_source_label_is_restored(self):
        from model_real_checks import source_entry_type,prepare_transcription
        quote='**买点① SZ000001 甲股**\n买型：主升趋势回踩低吸。单价：10.00。时段09:35–10:30。仓位5%。'
        action=dict(symbol='SZ000001',action='buy',sleeve='trial',entry_type='买点①',target_weight=.05,execution=dict(type='limit',limit_price=10.,start='09:35',end='10:30',when=[]))
        body=dict(scenarios=[dict(id='S1',recognition=[],invalidations=[],actions=[action])],action_sources=[dict(branch='S1',index=0,quote=quote)])
        answer=prepare_transcription(body,quote,self.facts,set(self.facts))
        self.assertEqual(answer['scenarios'][0]['actions'][0]['entry_type'],'主升趋势')
        parent='两张互斥\n- A 买型：打板。单价：11.00。09:31–09:45。\n- B 买型：低吸。单价：10.00。09:35–10:30。\n合计5%。'
        self.assertEqual(source_entry_type(parent,action['execution']),'分歧低吸')

    def test_global_buy_point_header_covers_new_buys_but_bold_scenario_rule_does_not(self):
        from model_real_checks import global_weight_sources
        text='**S1 延续 50%**\n新买每支5%。\n**S2 分化 32%**\n不下单。\n**S3 退潮 18%**\n不下单。'
        self.assertEqual(global_weight_sources(text),[])
        text+='\n## 七、买点（空仓，新买一律 5%，同线≤60%；每单单价）\n'
        self.assertEqual([r['value'] for r in global_weight_sources(text)],[.05])
    def setUp(self):self.facts={'SZ000001':dict(name='甲股',close=10.,ma5=9.6,ma10=9.3,height=9), 'SZ000002':dict(name='乙股',close=11.,ma5=10.4,ma10=10.,height=2)}

    def test_long_averages_and_prior_highs_remain_attached_to_their_stock(self):
        self.facts['SZ000001'].update(ma20=9.1,ma60=8.8,ma250=8,high20=10.8)
        self.assertFalse(fact_errors('甲股MA20为9.1，MA250为8，20日高点10.8。',self.facts))
        self.assertTrue(fact_errors('甲股MA60为9.1。',self.facts))
        self.facts['SZ000001']['height']=1
        self.assertFalse(fact_errors('1板甲股（111亿大容量）、2板未入池简称（放量）。',self.facts))
        self.assertTrue(fact_errors('2板甲股。',self.facts))

    def test_conditional_next_board_is_not_a_claim_about_completed_height(self):
        self.assertFalse(fact_errors('失效：乙股加速封3板，S2作废。',self.facts))
        self.assertTrue(fact_errors('乙股已3连板。',self.facts))
        self.assertFalse(fact_errors('甲股/乙股各自MA5（9.6/10.4元）。',self.facts))
        self.assertFalse(fact_errors('甲股、乙股收盘高于MA5（9.6、10.4元）。',self.facts))
        self.assertTrue(fact_errors('甲股/乙股各自MA5（10.4/9.6元）。',self.facts))
        self.assertFalse(fact_errors('乙股2板，梯队有三只4板。',self.facts))
        self.assertTrue(fact_errors('乙股3板，梯队有三只4板。',self.facts))
        self.assertFalse(fact_errors('乙股（SZ000002）2板。',self.facts))
        self.assertTrue(fact_errors('乙股（SZ000001）2板。',self.facts))

    def test_manual_reference_annotations_keep_the_exact_original_threshold(self):
        text='认法：机器人概念至少2只涨停；乙股开盘价站上10元。'
        self.assertTrue(manual_quote_present('认法①"机器人概念至少2只涨停"——板块计数无对应字段，仅人工参考',text))
        self.assertTrue(manual_quote_present('机器人概念至少2只涨停（板块计数无对应字段）',text))
        self.assertFalse(manual_quote_present('"机器人概念至少3只涨停"仅人工参考',text))

    def test_inline_revision_heading_probability_does_not_use_stock_return(self):
        self.assertEqual([b['probability'] for b in prose_scenarios('S1 概率40\n认法。\nS2 概率35\n认法。\nS3 概率25\n认法。')],[40,35,25])
        self.assertEqual([b['probability'] for b in prose_scenarios('### —— S1 概率45：强 ——\n认法。\n### —— S2 概率35：弱 ——\n认法。\n### —— S3 概率20：震荡 ——\n认法。')],[45,35,20])
        prose='S1 修复45%：甲股涨3.46%。\nS2 切换30%：振幅16.2%。\nS3 防守25%：未知。'
        branches=[dict(id=f'S{i}',probability=p) for i,p in enumerate(('45%','30%','25%'),1)]
        probability_units(branches,prose)
        self.assertEqual([b['probability'] for b in branches],[45.,30.,25.])
        probability_units(branches,prose.replace('%：','%｜'))
        branches=[dict(id='剧本'+str(i),probability=p) for i,p in enumerate((45,30,25),1)]
        probability_units(branches,'剧本1 概率45%\n剧本2 概率30%\n剧本3 概率25%')
        self.assertEqual([b['id'] for b in branches],['S1','S2','S3'])

    def test_optional_null_duration_wrapped_group_and_observed_touch_alias(self):
        clause=dict(at='09:35',until='10:00',symbol='GROUP',duration_minutes=None,conditions=[dict(count_at_least=1,members=[dict(symbol='SZ000001',conditions=[dict(field='ever_limit_up_today',op='eq',value=True)])])])
        compiled,manual=compile_available_clauses([clause],self.facts,set(self.facts))
        self.assertFalse(manual);self.assertEqual(compiled[0]['count_at_least'],1)
        self.assertEqual(compiled[0]['members'][0]['conditions'][0]['field'],'touched_limit_up')
        clause['duration_minutes']=-1
        self.assertFalse(compile_available_clauses([clause],self.facts,set(self.facts))[0])

    def test_global_new_buy_weight_requires_an_explicit_global_source(self):
        quote='1. SZ000002乙股，买型分歧低吸，限价10元，09:30–10:00，卖法次日。'
        text='### S1 概率60%\n'+quote+'\n### S2 概率40%\n等待。\n'
        action=dict(symbol='SZ000002',sleeve='trial',action='buy',entry_type='分歧低吸',target_weight=.05,execution=dict(limit_price=10,when=[]))
        raw=dict(scenarios=[dict(id='S1',candidates=['SZ000002','SH510300'],recognition=[],invalidations=[],actions=[action]),dict(id='S2',recognition=[],invalidations=[],actions=[])],action_sources=[dict(branch=0,index=0,quote=quote)])
        rejected=prepare_transcription(raw,text,self.facts,set(self.facts))
        self.assertEqual(rejected['scenarios'][0]['actions'],[])
        text+='## 仓位\n当前空仓，全部按新买5%执行。'
        result=prepare_transcription(raw,text,self.facts,set(self.facts))
        self.assertEqual(len(result['scenarios'][0]['actions']),1)
        self.assertEqual(result['action_sources'][0]['branch'],'S1')
        self.assertIn('全部按新买5%',result['action_sources'][0]['weight_source'])
        self.assertEqual(result['scenarios'][0]['candidates'],['SZ000002'])
        self.assertEqual(check_conversion(text,result,self.facts,allow_manual_reference=True),([],[]))

    def test_unknown_numeric_clause_is_manual_without_losing_supported_name_clause(self):
        rows=[dict(at='10:00',until='15:00',symbol='乙股',conditions=[dict(field='price',op='gt',value=value)]) for value in (10,'开盘价（未给数值）')]
        compiled,manual=compile_available_clauses(rows,self.facts,set(self.facts))
        self.assertEqual(len(compiled),1);self.assertEqual(compiled[0]['symbol'],'SZ000002')
        self.assertEqual(len(manual),1);self.assertEqual(manual[0]['status'],'仅人工参考')
        self.assertEqual(rows[0]['symbol'],'乙股')
        single=dict(at='10:00',until='15:00',symbol='SZ000002',conditions=[dict(field='gap_pct',op='gt',value=5)])
        compiled,manual=compile_available_clauses(single,self.facts,set(self.facts),text='gap_pct>+5%')
        self.assertEqual(compiled[0]['conditions'][0]['value'],.05);self.assertFalse(manual)
        compiled,manual=compile_available_clauses(['无具体数字，仅人工参考'],self.facts,set(self.facts))
        self.assertFalse(compiled);self.assertEqual(len(manual),1)

    def test_incomplete_order_stays_manual_while_exact_priced_order_survives(self):
        quote='**单1**：乙股买5%，限价10元，09:30–10:00，卖法次日。'
        text='候选：乙股（分歧低吸，卖法次日）。\n'+quote
        action=dict(symbol='SZ000002',action='buy',entry_type='分歧低吸',target_weight=.05,execution=dict(limit_price=10,when=[]))
        raw=dict(scenarios=[dict(id='S1',recognition=[],invalidations=[],actions=[action,dict(action,execution=dict(limit_price=0,when=[]))])],action_sources=[dict(branch='S1',index=0,quote=quote+'（转写说明）')])
        result=prepare_transcription(raw,text,self.facts,set(self.facts))
        self.assertEqual(len(result['scenarios'][0]['actions']),1)
        self.assertEqual(result['action_sources'][0]['quote'],quote)
        raw['scenarios'][0]['actions'][0]['entry_type']='分歧低吸回踩'
        result=prepare_transcription(raw,text,self.facts,set(self.facts))
        self.assertEqual(result['scenarios'][0]['actions'][0]['entry_type'],'分歧低吸')
        self.assertTrue(result['scenarios'][0]['manual_reference'])
        self.assertEqual(len(raw['scenarios'][0]['actions']),2)
        self.assertEqual(check_conversion(text,result,self.facts,allow_manual_reference=True),([],[]))
        raw['action_sources'][0]['quote']='候选乙股分歧低吸；订单1）乙股，限价10元'
        raw['scenarios'][0]['actions'].append(dict(action,symbol='SZ000001'))
        result=prepare_transcription(raw,text,self.facts,set(self.facts))
        self.assertEqual(len(result['scenarios'][0]['actions']),1)
        self.assertEqual(result['action_sources'][0]['quote'],quote)

    def test_duplicate_transcriptions_merge_only_identical_execution_contracts(self):
        from copy import deepcopy
        quote='乙股SZ000002分歧低吸买5%，限价10元，09:30–10:00，卖法次日。'
        a=dict(symbol='SZ000002',action='buy',entry_type='分歧低吸',target_weight=.05,execution=dict(limit_price=10,when=[],basis='原文'))
        duplicate=deepcopy(a);duplicate['reason']='重复描述';duplicate['execution']['basis']='同一原文另一描述'
        raw=dict(scenarios=[dict(id='S1',recognition=[],invalidations=[],actions=[a,duplicate])],action_sources=[dict(branch='S1',index=i,quote=quote) for i in (0,1)])
        result=prepare_transcription(raw,quote,self.facts,set(self.facts))
        self.assertEqual(len(result['scenarios'][0]['actions']),1)
        self.assertEqual(len(result['scenarios'][0]['transcription_duplicates']),1)
        duplicate['execution']['when']=[dict(field='price',op='gt',value=9)]
        result=prepare_transcription(raw,quote,self.facts,set(self.facts))
        self.assertEqual(len(result['scenarios'][0]['actions']),2)

    def test_action_quotes_keep_currency_volume_and_percent_units(self):
        quote='成交额至少100亿元，成交量10万股，涨幅2%，计划价10.3元'
        self.assertIn(1e10,quoted_numbers(quote,'amount_yuan'))
        self.assertIn(100000,quoted_numbers(quote,'volume_shares'))
        self.assertIn(.02,quoted_numbers(quote,'gap_pct'))
        self.assertNotIn(1e10,quoted_numbers(quote,'price'))

    def test_cross_assigned_average_is_rejected_but_planned_prices_are_not_facts(self):
        self.assertTrue(fact_errors('甲股（000001）MA5=10.4，乙股（000002）MA5=9.6。',self.facts))
        self.assertFalse(fact_errors('甲股（000001）MA5=9.6，计划买价9.8。乙股（000002）高度2。',self.facts))
        self.assertTrue(fact_errors('甲股（000001）8板。',self.facts))
        self.assertTrue(fact_errors('甲股（000001）八连板，收10.2元，MA5的10.4元。',self.facts))
        self.assertFalse(fact_errors('甲股（000001）九连板，收10.00元，MA5的9.60元。',self.facts))
        self.assertFalse(fact_errors('甲股（000001）、乙股（000002）不破各自MA5（9.6、10.4）；乙股不追2板，出现锂电二板再看。',self.facts))
        self.assertTrue(fact_errors('甲股（000001）、乙股（000002）各自MA5（10.4、9.6）。',self.facts))
        self.assertFalse(fact_errors('若甲股000001放量换手晋级10板且同线不垮，改读扩散。',self.facts))

    def test_account_capacity_fraction_is_not_mistaken_for_percent(self):
        self.facts['SZ000001']['capacity_weight']=14.25
        self.assertTrue(fact_errors('甲股000001的2%容量仅14.25%。',self.facts,check_capacity=True))
        self.assertFalse(fact_errors('甲股000001的2%容量占权益1425%，计划买5%。',self.facts,check_capacity=True))
        self.assertFalse(fact_errors('甲股000001的容量足够5%试错。',self.facts,check_capacity=True))
        self.assertTrue(fact_errors('甲股000001计划买5%。卖法按原买点。容量占权益14.25%。',self.facts,check_capacity=True))
        self.assertFalse(fact_errors('1. 甲股000001：乙股000002不炸板才买。容量1425%。',self.facts,check_capacity=True))

    def test_transcribed_close_alias_and_yuan_amount_use_input_units(self):
        self.facts['SZ000001']['amount']=2.07
        quote='甲股000001收10元，成交2.07亿元'
        claims=[dict(symbol='SZ000001',field='price',value=10.,quote=quote),dict(symbol='SZ000001',field='amount_yuan',value=207000000.,quote=quote)]
        self.assertFalse(fact_errors(quote,self.facts,claims))
        claims[-1]['value']=2070000.
        self.assertTrue(fact_errors(quote,self.facts,claims))

    def test_prose_story_keeps_all_six_items_while_legacy_limit_is_preserved(self):
        from test_model_exam import bundle,Input,call
        from model_exam_input import restore_and_validate
        b=bundle();state=dict(cash=1e7,lots=[],marks={},claims={});i=Input(b,'fixture');payload,key=i.build(len(b['days'])-2,state,'2024-01-02',{})
        raw,_=call(None,'2024-01-02-night-0','fixture',payload)
        raw['story']=[dict(fact=f'原事实{x}',inference=f'原推测{x}') for x in range(6)]
        with self.assertRaisesRegex(ValueError,'Story'):restore_and_validate(raw,key,state,'2024-01-01T21:05:00+08:00')
        kept=restore_and_validate(raw,key,state,'2024-01-01T21:05:00+08:00',story_limit=None)
        self.assertEqual(kept['story'],raw['story'])

    def test_fraction_probability_is_restored_only_if_it_matches_original_percent(self):
        prose='S1 修复（55%）\nS2 再攻（25%）\nS3 退潮（20%）'
        rows=[dict(id='S1',probability=.55),dict(id='S2',probability=.25),dict(id='S3',probability=.2)]
        probability_units(rows,prose);self.assertEqual([r['probability'] for r in rows],[55.,25.,20.])
        tagged=[dict(id='SZ000001-'+r['id'],probability=r['probability']) for r in rows]
        probability_units(tagged,'SZ000001行情\n'+prose);self.assertEqual([r['id'] for r in tagged],['S1','S2','S3'])
        probability_units(rows,'S1洗盘，概率55%。\nS2再攻，概率25%。\nS3退潮，概率20%。')
        rows[0]['probability']=60
        with self.assertRaisesRegex(ValueError,'differs'):probability_units(rows,prose)

    def test_global_buy_cards_after_scenarios_keep_explicit_branch_restriction(self):
        from model_real_checks import quote_scope_ok
        shared='① SZ000001 甲股，限价10元，5%。'
        restricted='② SZ000002 乙股，限价20元，5%，仅 S2。'
        text='S1 概率40：修复\n原分支一。\nS2 概率30：续力\n原分支二。\nS3 概率30：防御\n只观察。\n## 六、买点明细\n'+shared+'\n'+restricted
        self.assertTrue(quote_scope_ok(shared,text,'S1'));self.assertTrue(quote_scope_ok(shared,text,'S2'))
        self.assertTrue(quote_scope_ok(restricted,text,'S2'));self.assertFalse(quote_scope_ok(restricted,text,'S3'))
        grouped=text+'\n**S3 尾盘单（仅 S3 成立时挂）**\nSZ000003 丙股限价30元，5%。\n## 持仓\n'
        self.assertTrue(quote_scope_ok('SZ000003 丙股限价30元，5%。',grouped,'S3'))
        self.assertFalse(quote_scope_ok('SZ000003 丙股限价30元，5%。',grouped,'S1'))

    def test_bare_probability_followed_by_previous_probability_keeps_new_values(self):
        rows=prose_scenarios('S1 续力｜概率55（原45）\n前提：翻红。\nS2 兑现｜概率25（原35）\n前提：缩量。\nS3 退潮｜概率20（原20）\n前提：外围弱。')
        self.assertEqual([r['probability'] for r in rows],[55,25,20])
        footer='S1 量能续进\n前提：放量。\nS2 高开分歧\n前提：缩量。\nS3 外围利空\n前提：低开。\n（概率 S1 50 / S2 35 / S3 15；候选沿原。）'
        self.assertEqual([r['probability'] for r in prose_scenarios(footer)],[50,35,15])
        with self.assertRaisesRegex(ValueError,'disagree'):prose_scenarios(footer.replace('S1 量能续进','S1 概率45：量能续进'))
        self.assertEqual([r['probability'] for r in prose_scenarios('**S1（概率55，和=100）**\n前提：量能。\n**S2（概率35）**\n前提：高开。\n**S3（概率10）**\n前提：利空。')],[55,35,10])
        self.assertEqual([r['probability'] for r in prose_scenarios('### S1 续力 — 40%\n前提：量能。\n### S2 分化 — 40%\n前提：高开。\n### S3 退潮 — 20%\n前提：利空。\n## 买点明细\n**S3 尾盘单（仅S3）**\n只转对应单。')],[40,40,20])

    def test_letter_scenarios_keep_their_exact_source_and_percentages(self):
        text='重评，旧S1—S3缺证。\n\n剧本A：修复，45%。前提：承接。认法：未知。\n\n剧本B：兑现，40%。前提：抛压。\n\n剧本C：阴跌，15%。前提：受压。'
        rows=prose_scenarios(text)
        self.assertEqual([r['probability'] for r in rows],[45,40,15]);self.assertEqual([r['id'] for r in rows],['S1','S2','S3'])
        self.assertTrue(all(r['source_text'] in text for r in rows));self.assertEqual(rows[0]['source_label'],'A')
        reordered=prose_scenarios('- **S2 诱多｜45%**：前提：弱。\n- **S1 承接｜35%**：前提：强。\n- **S3 阴跌｜20%**：前提：窄。')
        self.assertEqual([(r['id'],r['probability']) for r in reordered],[('S2',45),('S1',35),('S3',20)])

    def test_uncompiled_empty_recognition_never_activates_or_queues_orders(self):
        state=dict(orders=[],screenplay_plan=dict(id='fixture',day='2026-01-05',holding_branches=[],scenarios=[dict(id='S1',uncompiled=True,uncompiled_reason='缺买一',recognition=[],invalidations=[],actions=[dict(symbol='SZ000001',sleeve='trial',action='buy',target_weight=.05)])]))
        event=dict(day='2026-01-05',symbol='SZ000001',kind='minute',end_at='2026-01-05T10:00:00+08:00',observed_at='2026-01-05T10:00:00+08:00',source='fixture',price=10.)
        ledger=Mock();screenplay.observe(ledger,state,event,datetime.fromisoformat(event['end_at']))
        self.assertEqual(state['orders'],[]);self.assertFalse(state['screenplay_branch_state']['S1'].get('matched'))
        self.assertEqual(state['screenplay_branch_state']['S1']['recognition_status'],'uncompiled');ledger._view.assert_not_called()

    def test_chasing_own_tail_warning_needs_original_explanation(self):
        quote='甲股（000001）09:31至14:50站上10.2以限价10.3做打板/接力，试错5%。'
        text='甲股（000001）高度9，是高位尾段，不追高。'+quote
        body=dict(scenarios=[dict(id='S1',actions=[dict(symbol='SZ000001',action='buy',entry_type='打板/接力',target_weight=.05,execution=dict(limit_price=10.3,when=[dict(value=10.2)]))])],
            holding_branches=[],action_sources=[dict(branch='S1',index=0,quote=quote)])
        errors,conflicts=check_conversion(text,body,self.facts)
        self.assertFalse(errors);self.assertEqual(len(conflicts),1)
        body['scenarios'][0]['actions'][0]['execution']['limit_price']=10.5
        self.assertTrue(check_conversion(text,body,self.facts)[0])


if __name__=='__main__':unittest.main()
