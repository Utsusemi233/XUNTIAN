"""Actual event/label/split consumer failure paths; all fixtures are synthetic."""
from copy import deepcopy
from datetime import date,timedelta
import unittest

from xuntian.event_research import annotate_report_growth,prepare_event_signals,run_event_research
from xuntian.evaluation import evaluate_three_way,equal_entry_benchmark
from xuntian.experiment import build_labels,run_three_way
from xuntian.market import build_snapshot,session_at


def fixture():
    days=[];day=date(2026,1,5)
    while len(days)<45:
        if day.weekday()<5:days.append(day.isoformat())
        day+=timedelta(days=1)
    rows=[dict(symbol=symbol,session=d,open=100+i*(n+1),close=100+i*(n+1)+1,
        volume=100,observed=True,tradable=None,price_basis='adjusted_research',
        available_at=(session_at(d)+timedelta(minutes=1)).isoformat())
        for n,symbol in enumerate(('A','B')) for i,d in enumerate(days)]
    return days,rows


def source(acquired):
    return dict(id='original',kind='text',source_uri='test://explicit-synthetic',locator={},
        author_id='synthetic',author_name='Synthetic',event_at=None,published_at=None,
        acquired_at=acquired,generated_at=None,text='Synthetic report fixture',source_refs=[],coverage={})


class EventAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.days,self.rows=fixture();self.at=(session_at(self.days[22])+timedelta(hours=1)).isoformat()
        self.bundle=dict(sources=[source(self.at)])
        self.event=dict(id='e',event_id='event',symbol='A',score=1,source_refs=['original'],
            source_group_ids=['report-original'],generated_at=self.at,rule_version='synthetic-v1',
            valid_until=(session_at(self.days[30])+timedelta(hours=1)).isoformat())

    def test_same_origin_is_one_vote_and_conflict_is_not_averaged(self):
        second={**self.event,'id':'repost','event_id':'renamed-event'}
        result=prepare_event_signals(self.bundle,[self.event,second],cutoff=self.at)
        self.assertEqual(len(result['events']),1);self.assertEqual(result['families'][0]['vote_count'],1)
        self.assertEqual(result['excluded'][0]['reason'],'duplicate_event_origin')
        second['score']=-1
        conflict=prepare_event_signals(self.bundle,[self.event,second],cutoff=self.at)
        self.assertFalse(conflict['events']);self.assertEqual(len(conflict['excluded']),2)

    def test_source_clock_and_expiry_are_enforced(self):
        late=deepcopy(self.bundle);late['sources'][0]['acquired_at']=(session_at(self.days[23])).isoformat()
        self.assertEqual(prepare_event_signals(late,[self.event],cutoff=self.at)['excluded'][0]['reason'],'event_evidence_not_visible')
        expired=(session_at(self.days[31])).isoformat()
        self.assertEqual(prepare_event_signals(self.bundle,[self.event],cutoff=expired)['excluded'][0]['reason'],'event_expired')

    def test_report_growth_missing_is_unknown_and_expiry_does_not_reset_on_read(self):
        fields=dict(symbol='A',report_period='synthetic-Q3',announcement_number='S1',
            publication_date=self.days[20],unit='CNY_thousand',period_kind='single_quarter',
            revenue_yoy_pct=-4,attributable_profit_yoy_pct=25,core_profit_yoy_pct=-15)
        event=annotate_report_growth(fields,source_refs=['original'],generated_at=self.at,calendar=self.days)
        self.assertAlmostEqual(event['score'],-1/3)
        self.assertEqual(event['valid_until'],session_at(self.days[29]).isoformat())
        fields['core_profit_yoy_pct']=None
        with self.assertRaises(ValueError):annotate_report_growth(fields,source_refs=['original'],generated_at=self.at,calendar=self.days)

    def test_admitted_negative_event_reaches_original_research_and_gate(self):
        snap=build_snapshot(self.rows,self.days,session=self.days[22],cutoff=self.at,universe=['A','B'])
        event={**self.event,'score':-1/3}
        result=run_event_research(self.bundle,snap,[event],generated_at=self.at)
        self.assertEqual(result['signals']['branches']['event_only']['rows'][0]['score'],-1/3)
        self.assertEqual(result['signals']['branches']['combined']['rows'][0]['status'],'negative_event_gate')
        self.assertEqual(result['signals']['branches']['event_only']['rows'][1]['status'],'unknown_event')


class OfflineConsumerTests(unittest.TestCase):
    def setUp(self):
        self.days,self.rows=fixture();self.assumptions=dict(single_name_cap=.2,round_trip_cost_bps=20,gross_long_budget=1)
        self.benchmark=dict(name='synthetic-equal-peer',symbols=['A','B'])

    def run_at(self,i,group=None,actual=None):
        at=actual or (session_at(self.days[i])+timedelta(hours=1)).isoformat()
        snap=build_snapshot(self.rows,self.days,session=self.days[i],cutoff=at,universe=['A','B'])
        events=[] if group is None else [dict(id=group+s,event_id=group,symbol=s,score=1,source_refs=['s'],
            source_group_ids=[group],available_at=at) for s in ['A','B']]
        return run_three_way(snap,events,generated_at=at)

    def evaluate(self,cohorts,splits):
        return evaluate_three_way(cohorts,self.rows,self.days,benchmark_spec=self.benchmark,splits=splits,
            as_of=(session_at(self.days[42])+timedelta(hours=2)).isoformat(),assumptions=self.assumptions)

    def test_equal_entry_basket_exact_schedule_and_missing_no_reweight(self):
        ready=(session_at(self.days[22])+timedelta(hours=1)).isoformat()
        labels=build_labels(self.rows,self.days,symbols=['A','B'],decision_ready_at=ready,
            as_of=(session_at(self.days[40])+timedelta(hours=1)).isoformat())
        basket=equal_entry_benchmark(labels,['A','B'],name='synthetic')
        self.assertAlmostEqual(basket['value'],sum(r['value'] for r in labels['rows'])/2)
        self.assertEqual(basket['entry_session'],self.days[23]);self.assertEqual(basket['endpoint_session'],self.days[27])
        labels['rows'][1]['status']='unavailable'
        incomplete=equal_entry_benchmark(labels,['A','B'],name='synthetic')
        self.assertIsNone(incomplete['value']);self.assertEqual(incomplete['weights'],{'A':.5,'B':.5})

    def test_actual_consumer_compares_same_rows_and_common_budget(self):
        run=self.run_at(22,'event');end=(session_at(self.days[40])).isoformat()
        result=self.evaluate([dict(id='c',signals=run)], [dict(name='test',start=run['common']['decision_ready_at'],end=end)])
        metric=result['strict_metrics']['test'];self.assertEqual(metric['common_count'],2)
        self.assertTrue(all(x['common_comparison_count']==2 for x in metric['branches'].values()))
        self.assertTrue(all(x['gross_exposure']<=1 and x['single_weight']<=.2 for b in metric['branches'].values() for x in b['cohort_diagnostics']))
        broken=deepcopy(run);broken['branches']['event_only']['risk_budget']={'different':True}
        with self.assertRaises(ValueError):self.evaluate([dict(id='bad',signals=broken)],[dict(name='test',start=run['common']['decision_ready_at'],end=end)])

    def test_late_acquisition_is_purged_and_schedule_probe_is_not_strict(self):
        actual=(session_at(self.days[38])+timedelta(hours=1)).isoformat()
        for row in self.rows:row['available_at']=actual
        run=self.run_at(22,actual=actual);analysis=(session_at(self.days[22])+timedelta(hours=1)).isoformat()
        result=self.evaluate([dict(id='retro',signals=run,kind='retrospective_technical',analytical_decision_at=analysis)],
            [dict(name='test',start=analysis,end=session_at(self.days[31]).isoformat())])
        self.assertEqual(result['strict_metrics']['test']['sample_count'],0)
        self.assertTrue(all(x['reason']=='label_crosses_split_boundary' for x in result['raw_label_actual_clock_purge']['excluded']))
        self.assertEqual(len(result['retrospective_schedule_purge']['splits']['test']),2)
        self.assertEqual(result['strict_common_count'],0);self.assertEqual(len(result['clock_exclusions']),2)

    def test_known_negative_gate_compares_cash_without_imputing_unknown(self):
        run=self.run_at(22,'event')
        for branch in run['branches'].values():
            a,b=branch['rows'];a['event_score']=-1
            b.update(score=None,status='unknown_event')
            if branch['name']=='event_only':a['score']=-1
            elif branch['name']=='combined':a.update(score=None,status='negative_event_gate')
        result=self.evaluate([dict(id='cash',signals=run)],[dict(name='test',start=run['common']['decision_ready_at'],end=session_at(self.days[40]).isoformat())])
        metric=result['strict_metrics']['test']
        self.assertEqual(metric['common_count'],0);self.assertEqual(metric['common_policy_count'],1)
        gated=metric['branches']['combined']['common_policy_cohort_diagnostics'][0]
        self.assertEqual(gated['cash_weight'],1);self.assertEqual(gated['net_research_return'],0)
        self.assertEqual(run['branches']['combined']['rows'][0]['score'],None)

    def test_event_and_repost_group_crossing_folds_reaches_real_purge(self):
        first=self.run_at(22,'same-original');second=self.run_at(30,'same-original')
        cohorts=[dict(id='a',signals=first),dict(id='b',signals=second)]
        boundary=second['common']['decision_ready_at']
        result=self.evaluate(cohorts,[dict(name='train',start=first['common']['decision_ready_at'],end=boundary),
            dict(name='test',start=boundary,end=session_at(self.days[40]).isoformat())])
        self.assertEqual(len(result['actual_clock_purge']['excluded']),4)
        self.assertTrue(all(x['reason']=='event_group_crosses_splits' for x in result['actual_clock_purge']['excluded']))
        self.assertEqual(result['strict_common_count'],0)

    def test_transitive_event_alias_bridge_purges_the_whole_component(self):
        first=self.run_at(22,'left');second=self.run_at(30,'right')
        # An earlier sample bridges two origin aliases. The left-only peer must
        # also be purged when a right-only sample later crosses the fold.
        for branch in first['branches'].values():
            branch['rows'][1]['source_group_ids']=['left','right']
        boundary=second['common']['decision_ready_at']
        result=self.evaluate([dict(id='a',signals=first),dict(id='b',signals=second)],
            [dict(name='train',start=first['common']['decision_ready_at'],end=boundary),
             dict(name='test',start=boundary,end=session_at(self.days[40]).isoformat())])
        self.assertEqual(len(result['actual_clock_purge']['excluded']),4)
        self.assertEqual(len(result['connected_event_components']),1)


if __name__=='__main__':unittest.main()
