"""Actual offline consumer of original labels, benchmark and purged time splits.

Actual acquisition/annotation clocks are never replaced by historical session dates.
A separate schedule-only projection is explicitly retrospective, not forward evidence.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import hashlib
import math
import statistics

from .experiment import build_labels, purged_time_split
from .market import timestamp


BRANCHES=('factor_only','event_only','combined')


def _connect_origins(records):
    """Propagate alias bridges before the original per-group split consumer."""
    parent=list(range(len(records)));seen={}
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,row in enumerate(records):
        for key in [('event',v) for v in row['event_ids']]+[('source',v) for v in row['source_group_ids']]:
            if key in seen:parent[root(i)]=root(seen[key])
            else:seen[key]=i
    groups={}
    for i,row in enumerate(records):
        if row['event_ids'] or row['source_group_ids']:groups.setdefault(root(i),[]).append(row)
    audit=[]
    for rows in groups.values():
        ids=sorted(r['id'] for r in rows)
        identity='evaluation-component:'+hashlib.sha256('\n'.join(ids).encode()).hexdigest()[:20]
        for row in rows:row['source_group_ids'].append(identity)
        audit.append(dict(id=identity,sample_ids=ids))
    return audit


def equal_entry_benchmark(labels, symbols, *, name):
    """Fixed equal-entry-weight basket. Missing components never get reweighted."""
    by_symbol={r['symbol']:r for r in labels['rows']}
    missing=[];used=[]
    for symbol in symbols:
        row=by_symbol.get(symbol)
        if row is None or row.get('status')!='matured' or row.get('value') is None or not row.get('mature_at'):
            missing.append(dict(symbol=symbol,reason=row.get('status') if row else 'missing_component'))
        elif row.get('price_basis')!='adjusted_research':
            missing.append(dict(symbol=symbol,reason='incompatible_price_basis'))
        else:used.append(row)
    result=dict(name=name,kind='custom_observed_peer_equal_entry_weight_not_official_index',
        symbols=list(symbols),component_count=len(symbols),weights={s:1/len(symbols) for s in symbols},
        entry_session=labels['entry_session'],endpoint_session=labels['endpoint_session'],missing=missing,
        status='unavailable' if missing else 'matured',value=None,mature_at=None,price_basis='adjusted_research')
    if not missing:
        result.update(value=statistics.fmean(r['value'] for r in used),mature_at=max((r['mature_at'] for r in used),key=timestamp))
    return result


def _rank(values):
    ordered=sorted(range(len(values)),key=values.__getitem__);ranks=[0.0]*len(values);i=0
    while i<len(ordered):
        j=i+1
        while j<len(ordered) and values[ordered[j]]==values[ordered[i]]:j+=1
        for k in range(i,j):ranks[ordered[k]]=(i+j-1)/2
        i=j
    return ranks


def rank_ic(scores, targets):
    if len(scores)<2:return None
    x,y=_rank(scores),_rank(targets)
    if statistics.pstdev(x)==0 or statistics.pstdev(y)==0:return None
    return statistics.correlation(x,y)


def _metrics(records, assumptions):
    """Three branches on identical rows. Unknown is never a zero score."""
    result={};common=[r for r in records if all(r['scores'][b] is not None for b in BRANCHES)]
    common_cohorts={}
    for record in common:common_cohorts.setdefault(record['cohort_id'],[]).append(record)
    # A negative gate is an observed abstention decision, while an unknown event
    # remains unscorable. Do not manufacture a numeric zero score for either.
    policy_common=[r for r in records if all(r['scores'][b] is not None or r['statuses'][b]=='negative_event_gate' for b in BRANCHES)]
    policy_cohorts={}
    for record in policy_common:policy_cohorts.setdefault(record['cohort_id'],[]).append(record)
    def policy_diagnostic(identity,items,branch):
        selected=[r for r in items if r['scores'][branch] is not None and r['scores'][branch]>0]
        weight=min(assumptions.get('gross_long_budget',1.0)/len(selected),assumptions['single_name_cap']) if selected else 0
        gross=math.fsum(weight*r['label']['value'] for r in selected)
        cost=len(selected)*weight*assumptions['round_trip_cost_bps']/10000
        baseline=items[0]['benchmark_value']
        return dict(cohort_id=identity,sample_ids=[r['id'] for r in items],selected_symbols=[r['symbol'] for r in selected],
            gross_exposure=len(selected)*weight,cash_weight=1-len(selected)*weight,
            gross_research_return=gross,assumed_round_trip_cost=cost,net_research_return=gross-cost,
            benchmark_value=baseline,net_minus_benchmark=gross-cost-baseline)
    for branch in BRANCHES:
        eligible=[r for r in records if r['scores'][branch] is not None]
        cohorts={}
        for r in eligible:cohorts.setdefault(r['cohort_id'],[]).append(r)
        descriptive=[]
        for identity,items in cohorts.items():
            selected=[r for r in items if r['scores'][branch]>0]
            weight=min(assumptions.get('gross_long_budget',1.0)/len(selected),assumptions['single_name_cap']) if selected else 0
            gross=math.fsum(weight*r['label']['value'] for r in selected)
            cost=len(selected)*weight*assumptions['round_trip_cost_bps']/10000
            baseline=items[0]['benchmark_value']
            descriptive.append(dict(cohort_id=identity,selected_symbols=[r['symbol'] for r in selected],
                single_weight=weight,gross_exposure=len(selected)*weight,cash_weight=1-len(selected)*weight,
                gross_research_return=gross,assumed_round_trip_cost=cost,net_research_return=gross-cost,
                benchmark_value=baseline,net_minus_benchmark=gross-cost-baseline,
                rank_ic=rank_ic([r['scores'][branch] for r in items],[r['label']['excess_value'] for r in items])))
        result[branch]=dict(eligible_count=len(eligible),coverage_denominator=len(records),
            common_comparison_count=len(common),common_target_mean_excess=statistics.fmean(r['label']['excess_value'] for r in common) if common else None,
            common_cohort_rank_ics=[dict(cohort_id=key,value=rank_ic([r['scores'][branch] for r in items],
                [r['label']['excess_value'] for r in items])) for key,items in common_cohorts.items()],
            common_policy_cohort_diagnostics=[policy_diagnostic(key,items,branch) for key,items in policy_cohorts.items()],
            cohort_diagnostics=descriptive,
            mean_diagnostic_net_minus_benchmark=statistics.fmean(x['net_minus_benchmark'] for x in descriptive) if descriptive else None)
    return dict(sample_count=len(records),common_sample_ids=[r['id'] for r in common],common_count=len(common),
        common_policy_sample_ids=[r['id'] for r in policy_common],common_policy_count=len(policy_common),branches=result)


def evaluate_three_way(cohorts, rows, calendar, *, benchmark_spec, splits, as_of, assumptions):
    """Consume actual branch outputs and five-session labels with explicit clock audit.

    historical analytical_decision_at plans only a retrospective target schedule;
    signals.common.decision_ready_at remains the actual generation clock. Strict
    metrics reject unavailable information. Logical maturity is used only in the
    separately named retrospective schedule diagnostic.
    """
    if not benchmark_spec.get('symbols') or len(set(benchmark_spec['symbols']))!=len(benchmark_spec['symbols']):
        raise ValueError('benchmark requires a distinct fixed component list')
    if assumptions['round_trip_cost_bps']<0 or not 0<assumptions['single_name_cap']<=1:
        raise ValueError('invalid common cost/risk assumption')
    records=[];label_outputs=[];clock_exclusions=[];coverage=[]
    for cohort in cohorts:
        run=cohort['signals'];common=run['common'];universe=common['universe']
        if universe!=benchmark_spec['symbols']:raise ValueError('candidate and benchmark denominator must be identical')
        for branch in BRANCHES:
            for field in ('snapshot_id','cutoff','universe','risk_budget','decision_ready_at'):
                if run['branches'][branch][field]!=common[field]:raise ValueError('branches do not share '+field)
        analytical=cohort.get('analytical_decision_at',common['decision_ready_at'])
        raw=build_labels(rows,calendar,symbols=universe,decision_ready_at=analytical,as_of=as_of)
        benchmark=equal_entry_benchmark(raw,benchmark_spec['symbols'],name=benchmark_spec['name'])
        branch_rows={b:{r['symbol']:r for r in run['branches'][b]['rows']} for b in BRANCHES}
        for label in raw['rows']:
            if label['status']=='matured' and benchmark['status']=='matured':
                label['excess_value']=label['value']-benchmark['value']
                label['excess_mature_at']=max(label['mature_at'],benchmark['mature_at'],key=timestamp)
            symbol=label['symbol'];score_rows=[branch_rows[b][symbol] for b in BRANCHES]
            identity=cohort['id']+':'+symbol
            reasons=[]
            if timestamp(common['decision_ready_at'])>timestamp(analytical):reasons.append('actual_signal_generation_after_analytical_decision')
            if timestamp(common['cutoff'])>timestamp(analytical):reasons.append('actual_information_cutoff_after_analytical_decision')
            record=dict(id=identity,cohort_id=cohort['id'],symbol=symbol,decision_ready_at=analytical,
                actual_decision_ready_at=common['decision_ready_at'],actual_information_cutoff=common['cutoff'],
                evaluation_kind=cohort.get('kind','actual_forward'),label=deepcopy(label),
                benchmark_value=benchmark['value'],benchmark_status=benchmark['status'],clock_rejections=reasons,
                scores={b:branch_rows[b][symbol]['score'] for b in BRANCHES},
                statuses={b:branch_rows[b][symbol]['status'] for b in BRANCHES},
                event_ids=list(dict.fromkeys(x for r in score_rows for x in r.get('event_ids',[]))),
                source_group_ids=list(dict.fromkeys(x for r in score_rows for x in r.get('source_group_ids',[]))))
            records.append(record)
            if reasons:clock_exclusions.append(dict(id=identity,reasons=reasons))
        label_outputs.append(dict(cohort_id=cohort['id'],labels=raw,benchmark=benchmark))
        coverage.append(dict(cohort_id=cohort['id'],universe_count=len(universe),
            label_status_counts=dict(Counter(r['status'] for r in raw['rows'])),benchmark_status=benchmark['status'],
            branch_score_counts={b:sum(branch_rows[b][s]['score'] is not None for s in universe) for b in BRANCHES}))
    origin_components=_connect_origins(records)
    strict=purged_time_split(records,splits,as_of=as_of,label_field='excess_value')
    raw_actual=purged_time_split(records,splits,as_of=as_of,label_field='value')
    strict_metrics={}
    for name,items in strict['splits'].items():
        strict_metrics[name]=_metrics([r for r in items if not r['clock_rejections']],assumptions)
    projected=[]
    for record in records:
        if record['evaluation_kind']!='retrospective_technical':continue
        item=deepcopy(record);label=item['label']
        if label['status']=='matured':
            label['actual_mature_at']=label['mature_at'];label['mature_at']=label['scheduled_close_at']
            if label['excess_value'] is not None:
                label['actual_excess_mature_at']=label['excess_mature_at'];label['excess_mature_at']=label['scheduled_close_at']
        projected.append(item)
    retrospective=purged_time_split(projected,splits,as_of=as_of,label_field='excess_value')
    raw_schedule=purged_time_split(projected,splits,as_of=as_of,label_field='value')
    retro_metrics={name:_metrics(items,assumptions) for name,items in retrospective['splits'].items()}
    return dict(version='three-way-offline-evaluation-v1',as_of=as_of,assumptions=deepcopy(assumptions),
        benchmark_spec=deepcopy(benchmark_spec),sample_count=len(records),records=records,labels=label_outputs,coverage=coverage,
        actual_clock_purge=strict,clock_exclusions=clock_exclusions,strict_metrics=strict_metrics,
        connected_event_components=origin_components,
        raw_label_actual_clock_purge=raw_actual,raw_label_schedule_purge=raw_schedule,
        strict_common_count=sum(m['common_count'] for m in strict_metrics.values()),
        strict_common_policy_count=sum(m['common_policy_count'] for m in strict_metrics.values()),
        retrospective_schedule_purge=retrospective,retrospective_metrics=retro_metrics,
        retrospective_limit='Logical maturity projection audits label-interval overlap only. Current acquired prices/current members and actual generation clocks remain retrospective; no forward performance or event incremental effect established.',
        economic_increment_conclusion=None,execution=False)
