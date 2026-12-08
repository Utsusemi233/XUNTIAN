from copy import deepcopy
import unittest

from xuntian.contracts import ContractError
from xuntian.experience import build_research_packet
from xuntian.propagation import build_propagation


T = '2026-11-05T00:00:00+00:00'
AT = '2026-11-05T00:01:00+00:00'
PERIOD = {'year':2026,'kind':'H1','start':'2026-01-01','end':'2026-06-30'}


def scope(metric, **kwargs):
    value=dict(object='SZ000333',period=deepcopy(PERIOD),currency='CNY',
               basis='consolidated_operating',unit='CNY_thousand',metric=metric)
    value.update(kwargs)
    return value


def source(identity='s', **changes):
    value=dict(id=identity,kind='synthetic_fixture',source_uri='synthetic://'+identity,
               locator={},author_id=None,author_name=None,event_at=None,published_at=None,
               acquired_at=T,generated_at=T,source_refs=[],text='Artificial accounting/condition example.',
               coverage={'synthetic':True},facts={
                   'revenue':dict(value=100,**scope('revenue')),
                   'cost':dict(value=30,**scope('cost'))})
    value.update(changes)
    return value


def fact(identity, field, *, ref='s', metric=None):
    return dict(id=identity,kind='fact',scope=scope(metric or field),selector={'source_ref':ref,'field':field})


def edge(identity, parent, child, direction='positive', **changes):
    value=dict(id=identity,**{'from':parent,'to':child},direction=direction,claim_type='arithmetic',
               unit='CNY_thousand',conditions=[],falsifiers=[],source_refs=[],
               lag={'seconds':0,'basis':'accounting identity'})
    value.update(changes)
    return value


def specification():
    return dict(id='synthetic-propagation',version='v1',generated_at=T,
                nodes=[fact('revenue','revenue'),fact('cost','cost'),
                       dict(id='gross',kind='calculation',operation='sum',scope=scope('gross_profit'))],
                edges=[edge('rev-gp','revenue','gross'),edge('cost-gp','cost','gross','negative')],branches=[])


def nodes(result):
    return {n['id']:n for n in result['nodes']}


class PropagationTests(unittest.TestCase):
    def run_graph(self, spec=None, sources=None, cutoff=AT):
        packet=build_research_packet(cutoff,sources or [source()])
        return build_propagation(packet,spec or specification(),generated_at=cutoff)

    def test_actual_signed_arithmetic_and_zero_are_preserved(self):
        result=self.run_graph();self.assertEqual(nodes(result)['gross']['value'],70)
        self.assertEqual(result['edges'][1]['value'],-30)
        self.assertTrue(all(n['version']=='v1' for n in result['nodes']))
        zero=source();zero['facts']['revenue']['value']=0;zero['facts']['cost']['value']=0
        r=self.run_graph(sources=[zero])
        self.assertEqual(nodes(r)['gross']['value'],0)
        self.assertEqual(nodes(r)['gross']['status'],'computed')

    def test_missing_future_and_fact_local_clock_propagate_without_mutating_inputs(self):
        spec=specification();spec['nodes'][0]['selector']['field']='absent'
        self.assertEqual(nodes(self.run_graph(spec))['gross']['status'],'unknown')
        future=source(acquired_at='2026-11-05T00:02:00+00:00')
        result=self.run_graph(sources=[future]);self.assertEqual(nodes(result)['gross']['status'],'unknown')
        self.assertTrue(any('source_not_visible' in r for r in nodes(result)['gross']['reasons']))
        local=source();local['facts']['revenue']['available_at']='2026-11-05T00:02:00+00:00'
        before=deepcopy(local);r=self.run_graph(sources=[local])
        self.assertEqual(nodes(r)['gross']['status'],'unknown');self.assertEqual(local,before)

    def test_new_withdrawn_fact_version_blocks_descendants_and_keeps_old_packet(self):
        old=self.run_graph();s=source('withdrawn-version',source_refs=['s'])
        s['facts']['revenue']['status']='withdrawn'
        spec=specification();spec['nodes'][0]['selector']['source_ref']=s['id']
        spec['nodes'].append(dict(id='next',kind='calculation',operation='identity',scope=scope('later_effect')))
        spec['edges'].append(edge('gp-next','gross','next'))
        r=self.run_graph(spec,[source(),s])
        self.assertEqual(nodes(r)['gross']['status'],'withdrawn')
        self.assertEqual(nodes(r)['next']['status'],'withdrawn')
        self.assertEqual(nodes(old)['gross']['value'],70)

    def test_false_condition_and_triggered_falsifier_withdraw_but_missing_condition_is_unknown(self):
        for field,value in [('conditions',False),('falsifiers',True),('conditions',None)]:
            with self.subTest(field=field,value=value):
                s=source();sc=scope('premise');sc.update(unit='boolean',currency=None)
                s['facts']['premise']=dict(value=value,**sc)
                spec=specification();spec['nodes'].append(dict(id='premise',kind='fact',scope=sc,
                    selector={'source_ref':'s','field':'premise'}))
                spec['nodes'][2][field]=[{'node':'premise','expected':True}]
                r=self.run_graph(spec,[s])
                self.assertEqual(nodes(r)['gross']['status'],'unknown' if value is None else 'withdrawn')

    def test_lag_is_tested_at_evidence_cutoff_not_later_interpretation_clock(self):
        spec=specification();spec['edges'][0]['lag']={'seconds':60,'basis':'synthetic declared delay'}
        packet=build_research_packet('2026-11-05T00:00:30+00:00',[source()])
        r=build_propagation(packet,spec,generated_at=AT)
        self.assertEqual(nodes(r)['gross']['status'],'unknown')
        self.assertTrue(any('lag_not_elapsed' in x for x in nodes(r)['gross']['reasons']))
        self.assertEqual(nodes(self.run_graph(spec))['gross']['value'],70)

    def test_unit_currency_object_period_and_basis_mismatch_do_not_form_total(self):
        for update in ({'unit':'CNY_million'},{'currency':'USD','unit':'USD_thousand'},
                       {'object':'SH600519'},{'period':{**PERIOD,'year':2025,'start':'2025-01-01','end':'2025-06-30'}},
                       {'basis':'parent_after_tax'}):
            with self.subTest(update=update):
                s=source();s['facts']['cost'].update(update)
                spec=specification();spec['nodes'][1]['scope'].update(update)
                result=self.run_graph(spec,[s]);self.assertIsNone(nodes(result)['gross']['value'])
                self.assertTrue(any('mismatch' in r for r in nodes(result)['gross']['reasons']))
        s=source();s['facts']['cost']['period']={**PERIOD,'start':'not-a-date'}
        spec=specification();spec['nodes'][1]['scope']['period']=s['facts']['cost']['period']
        self.assertEqual(nodes(self.run_graph(spec,[s]))['gross']['status'],'unknown')

    def test_competing_branches_share_computation_but_cannot_sum_it_twice(self):
        spec=specification()
        for name in ('a','b'):
            spec['nodes'].append(dict(id=name,kind='calculation',operation='identity',scope=scope('branch-'+name)))
            spec['edges'].append(edge('gross-'+name,'gross',name))
        spec['branches']=[dict(id=name,claim_type='hypothesis',outputs=[name],next_observations=[]) for name in ('a','b')]
        r=self.run_graph(spec)
        self.assertEqual([b['values'][b['id']] for b in r['branches']],[70,70])
        self.assertTrue(all(b['aggregate_across_competing_branches'] is None for b in r['branches']))
        self.assertEqual(r['topological_order'].count('gross'),1)
        spec['nodes'].append(dict(id='invalid-total',kind='calculation',operation='sum',scope=scope('invalid-total')))
        spec['edges'] += [edge('a-total','a','invalid-total'),edge('b-total','b','invalid-total')]
        self.assertIn('overlapping_additive_lineage',nodes(self.run_graph(spec))['invalid-total']['reasons'])

    def test_opposite_signed_shared_terms_cancel_to_valid_zero(self):
        spec=specification();spec['nodes'].append(dict(id='cancel',kind='calculation',operation='sum',scope=scope('cancellation')))
        spec['edges'] += [edge('gp-plus','gross','cancel'),edge('gp-minus','gross','cancel','negative')]
        self.assertEqual(nodes(self.run_graph(spec))['cancel']['value'],0)

    def test_hypothesis_direction_is_not_a_numeric_causal_coefficient(self):
        spec=specification();spec['edges'][0]['claim_type']='hypothesis'
        r=self.run_graph(spec)
        self.assertEqual(nodes(r)['gross']['status'],'unknown')
        self.assertFalse(r['causal_certification'])

    def test_prior_expectation_needs_real_pre_event_record(self):
        s=source();f=s['facts']['revenue']
        f.update(role='prior_expectation',expectation_basis='contemporaneous_expectation_record',
                 recorded_at='2026-10-25T00:00:00+00:00',event_at='2026-10-24T00:00:00+00:00')
        spec=specification();spec['nodes'][0]['required_role']='prior_expectation'
        r=self.run_graph(spec,[s]);self.assertIn('pre_event_expectation_not_established',nodes(r)['revenue']['reasons'])

    def test_future_withdrawal_is_unknown_until_its_own_clock(self):
        s=source();s['facts']['revenue'].update(status='withdrawn',available_at='2026-11-05T00:02:00+00:00')
        r=self.run_graph(sources=[s])
        self.assertEqual(nodes(r)['revenue']['status'],'unknown')
        self.assertIsNone(nodes(r)['revenue']['source_fact_status'])
        self.assertIsNone(nodes(r)['revenue']['value'])

    def test_foreign_condition_and_conflicting_object_alias_do_not_qualify(self):
        s=source();sc=scope('premise',unit='boolean',currency=None,object='SH600519')
        s['facts']['premise']=dict(value=True,**sc)
        spec=specification();spec['nodes'].append(dict(id='premise',kind='fact',scope=sc,
             selector={'source_ref':'s','field':'premise'}))
        spec['nodes'][2]['conditions']=[{'node':'premise','expected':True}]
        r=self.run_graph(spec,[s]);self.assertEqual(nodes(r)['gross']['status'],'unknown')
        self.assertTrue(any('premise_scope_mismatch' in x for x in nodes(r)['gross']['reasons']))
        s=source();s['facts']['revenue']['symbol']='SH600519'
        self.assertEqual(nodes(self.run_graph(sources=[s]))['gross']['status'],'unknown')

    def test_inline_fact_values_cycles_and_future_specifications_are_rejected(self):
        spec=specification();spec['nodes'][0]['value']=999
        with self.assertRaises(ContractError):self.run_graph(spec)
        spec=specification();spec['nodes'][0]['conditions']=[{'node':'gross','expected':True}]
        with self.assertRaisesRegex(ContractError,'Cyclic propagation'):self.run_graph(spec)
        spec=specification();spec['generated_at']='2026-11-05T00:02:00+00:00'
        with self.assertRaises(ContractError):self.run_graph(spec)


if __name__=='__main__':unittest.main()
