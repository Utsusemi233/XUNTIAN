"""Dated source -> nightly input -> existing proposer and plan, no model or book."""
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
import csv
import json
import os
import tempfile
import unittest

from trader import inputs,policy29,rule29_context,daily_plan
from trader.rule29 import Parameters,BUY_TYPES
from trader.rule_trader import propose_actions

DAY='2026-11-06'
AT=datetime.fromisoformat(DAY+'T23:00:00+08:00')


class NightRuleSources(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.here=Path(self.temp.name)
        self.root=self.here/'rule29/output';(self.root/'rolling').mkdir(parents=True)
        self.base=dict(day=DAY,generated_at=DAY+'T22:40:00+08:00',as_of=DAY+'T22:30:00+08:00',
            source_kind=rule29_context.CSRC,mainline_states=[],candidates=[],
            state_scenarios=[dict(day=DAY,sector_id='csrc:test',state='主升',parameter_ids=['p00','p01'])],
            exit_facts=[dict(day=DAY,sector_id='csrc:test',source_kind=rule29_context.CSRC,leader_divergence=False)],
            volume_reference=dict(turnover_ratio60=.9,volume_regime='常态'))
        c=dict(symbol='SH600000',day=DAY,buy_type=BUY_TYPES[1],sector_id='csrc:test',mainline_state='主升',
            ready=True,entry_limit=10.,entry_evidence='explicit synthetic source',financial_not_dragging=True)
        self.packet=dict(day=DAY,source_kind=rule29_context.CSRC,selected_parameter=None,
            proposals=[dict(c,parameter_id=p) for p in ('p00','p01')])
        rows=[dict(parameter_id=p,**asdict(Parameters(startup_confirmation=2,retreat_share_drop=.2,
            reversal_sessions=n,grid_source='explicit synthetic approved-grid fixture'))) for p,n in [('p00',2),('p01',3)]]
        path=self.root/'rolling/parameter-grid.csv'
        with path.open('w',encoding='utf8',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        os.utime(path,(AT.timestamp()-300,)*2)
        self.write()

    def tearDown(self):self.temp.cleanup()

    def write(self):
        (self.root/(DAY+'.json')).write_text(json.dumps(self.base),encoding='utf8')
        path=self.root/'proposals.json';path.write_text(json.dumps(self.packet),encoding='utf8')
        os.utime(path,(AT.timestamp()-60,)*2)

    def context(self):
        with patch.object(inputs,'HERE',self.here):support=inputs.decision_support(DAY,AT,excluded=set())
        support=inputs.qualify_candidates(support);support['candidates']=policy29.candidates(support)
        return dict(day=DAY,policy_version=policy29.VERSION,account=dict(known_equity=1e7,positions=[],lots=[]),
            universe=[],environment={},materials={},**support)

    def test_unselected_variants_merge_and_do_not_become_rule_orders(self):
        context=self.context();rows=context['candidates']
        self.assertEqual(len(rows),1);self.assertEqual(rows[0]['parameter_ids'],['p00','p01'])
        self.assertTrue(rows[0]['watch_only']);self.assertIsNone(rows[0]['parameter_id'])
        self.assertFalse(rows[0]['ready'])
        self.assertEqual(propose_actions(context),[])
        parts=daily_plan.sections(context,dict(actions=[],diary=['fixture']),dict(execute_day='2026-11-09'))
        text=str(parts);self.assertIn('2条参数记录合并为1个',text);self.assertIn('当前参数未选定',text)
        self.assertIn('收盘包不代表盘中新状态',text)

    def test_selected_parameter_reaches_real_proposer_with_matching_exit_parameters(self):
        self.packet['selected_parameter']='p00';self.write();context=self.context()
        actions=propose_actions(context)
        self.assertEqual(len(actions),1)
        self.assertEqual(actions[0]['parameter_id'],'p00')
        self.assertEqual(actions[0]['exit_rules']['max_holding_sessions'],3)
        self.assertEqual(actions[0]['exit_conditions']['parameters']['reversal_sessions'],2)
        self.assertEqual(actions[0]['source_refs'],['rule29:'+DAY+':proposals'])
        self.assertFalse(actions[0]['watch_only'])

    def test_generated_and_legacy_local_clock_cannot_leak_into_earlier_decision(self):
        before=rule29_context.read(DAY,datetime.fromisoformat(DAY+'T21:00:00+08:00'),root=self.root)
        self.assertEqual(before['candidates'],[]);self.assertEqual(before['status'],'missing')
        before_file=rule29_context.read(DAY,datetime.fromisoformat(DAY+'T22:58:00+08:00'),root=self.root)
        self.assertEqual(before_file['candidates'],[])
        self.assertIn('rule29_proposals_not_yet_available',before_file['missing'])
        self.packet['selected_parameter']=dict(parameter_id='p00',selected_at='2026-11-07T01:00:00+08:00')
        self.write();self.assertEqual(propose_actions(self.context()),[])

    def test_source_mismatch_and_excluded_stock_stay_out(self):
        self.packet['source_kind']='dated_KPL_tags_not_full_constituents';self.write()
        self.assertIn('rule29_proposal_source_mismatch',self.context()['rule29']['missing'])
        self.packet['source_kind']=rule29_context.CSRC;self.write()
        result=rule29_context.read(DAY,AT,root=self.root,excluded={'SH600000'})
        self.assertEqual(result['candidates'],[])

    def test_held_origin_gets_its_closed_exit_facts_without_relabeling_as_live(self):
        context=self.context();context['account'].update(positions=[dict(sleeve='short',symbol='SH600000',market_value=1e5)],
            lots=[dict(sleeve='short',symbol='SH600000',origin=dict(id='old:0',parameter_id='p01',theme_id='csrc:test',references=[]))])
        actions=propose_actions(context);self.assertEqual(actions[0]['action'],'hold')
        facts=actions[0]['closed_rule_exit_facts'][0]
        self.assertEqual(facts['parameter_id'],'p01');self.assertEqual(facts['state']['state'],'主升')
        self.assertFalse(facts['intraday_usable']);self.assertEqual(facts['day'],DAY)

    def observation(self):
        row=dict(symbol='SH600000',name='观察股',recognized_in_observed_tags=['算力'],
            watch_only=True,eligible=False,ready=False,buy_type=None,parameter_id=None,
            daily={'close_raw':10},financial={'not_dragging':False})
        self.base=dict(kind='rule29-kpl-close-observation-v1',day=DAY,
            generated_at=DAY+'T22:59:00+08:00',available_at=DAY+'T22:59:00+08:00',
            source_kind='dated_KPL_tags_not_full_constituents',interpretation='observed tag subset',
            candidates=[row],stocks=[row],proposals=[row],parameter_grid={'selected':None,'applied':False},
            coverage=dict(reason_groups_today=1,reason_stock_rows_today=1),
            mainline_facts=[dict(name='算力',state=None,observed_member_count=1)],
            native_strength_boards=[dict(name='算力',strength=100)],native_strength_curves={'code':{'points':2}},
            missing_state_inputs=['selected_parameters','confirmed_previous_mainline_state'])
        self.write();path=self.root/(DAY+'.json');os.utime(path,(AT.timestamp()-60,)*2)
        return path

    def test_observation_packet_reaches_model_and_plan_without_mirror_or_order(self):
        self.observation();context=self.context();packet=context['rule29']
        self.assertEqual(packet['observed_leader_count'],1)
        self.assertEqual(packet['stock_observations'][0]['financial']['not_dragging'],False)
        self.assertEqual(packet['kpl_strength'][0]['name'],'算力')
        self.assertEqual(packet['native_strength_curves']['code']['points'],2)
        self.assertIsNone(packet['selected_parameter']);self.assertEqual(packet['mainline_states'],[])
        self.assertEqual(packet['raw_proposal_count'],0);self.assertEqual(propose_actions(context),[])
        text=str(daily_plan.sections(context,dict(actions=[],diary=['fixture']),dict(execute_day='2026-11-09')))
        self.assertIn('1只去重观察股',text);self.assertIn('参数尚未确认',text)
        self.assertNotIn('条参数记录合并',text)
        excluded=rule29_context.read(DAY,AT,root=self.root,excluded={'SH600000'})
        self.assertEqual(excluded['leaders'],[]);self.assertEqual(excluded['stock_observations'],[])

    def test_latest_saved_training_choice_reaches_ready_buy_type(self):
        self.observation()
        self.base['parameter_grid']['selected']=dict(parameter_id='p00',parameters=asdict(Parameters(
            startup_confirmation=2,retreat_share_drop=.2,grid_source='explicit synthetic training fold')),
            train_start='2023-04-01',train_end='2026-03-31',fold='2026Q2',source='synthetic saved fits')
        row=dict(self.base['stocks'][0],buy_type=BUY_TYPES[1],sector_id='observed-tag:算力',
            mainline_state='分歧',ready=True,entry_limit=10.,financial_not_dragging=True,
            entry_evidence='synthetic plan: strength held and MA10 pullback recovered')
        self.base['proposals']=[row];self.write();os.utime(self.root/(DAY+'.json'),(AT.timestamp()-60,)*2)
        context=self.context();actions=propose_actions(context)
        self.assertEqual(context['rule29']['selected_parameter'],'p00')
        self.assertEqual(len(actions),1);self.assertEqual(actions[0]['entry_type'],'分歧低吸')
        self.assertIn('MA10',actions[0]['execution']['basis'])
        self.assertIsNone(actions[0]['exit_conditions']['parameters']['mainline_top_n'])

    def test_observation_actual_write_time_cannot_enter_original_cutoff(self):
        path=self.observation()
        before=rule29_context.read(DAY,datetime.fromisoformat(DAY+'T22:58:00+08:00'),root=self.root)
        self.assertEqual(before['status'],'missing');self.assertEqual(before['leaders'],[])
        os.utime(path,(AT.timestamp()+60,)*2)
        later_write=rule29_context.read(DAY,AT,root=self.root)
        self.assertEqual(later_write['status'],'missing')


if __name__=='__main__':unittest.main()
