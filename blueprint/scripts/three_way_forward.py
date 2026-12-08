"""Freeze B25 real three-way research, audit history, or evaluate its fixed endpoint."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xuntian.event_research import annotate_report_growth, run_event_research
from xuntian.evaluation import evaluate_three_way
from xuntian.experiment import run_three_way
from xuntian.market import build_snapshot, load_qlib_daily, session_at, timestamp, validate_calendar
from xuntian.market_acquisition import acquire_daily, load_acquired_daily, load_unreceipted_daily

BASE=Path('E:/XUNTIAN/workspace/private/research/blueprint-20261105')
ROOT=BASE/'real-three-way'


def now():return datetime.now(timezone.utc).isoformat()


def read(path):return json.loads(Path(path).read_text('utf-8-sig'))


def save(root,name,value):
    with (root/name).open('x',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def membership_sources():
    original={s['id']:s for s in read(BASE/'public-events/sources.json')};selected={}
    def add(key):
        if key in selected:return
        selected[key]=original[key]
        for dependency in original[key]['source_refs']:add(dependency)
    add('public:appliance:membership:observed:20261105')
    return list(selected.values())


def annotated_event(sources,fields,calendar):
    field_source=next(s for s in sources if s.get('facts',{}).get('report_period')==fields['report_period'])
    if field_source.get('acquired_at') is None:
        raise ValueError('derived source needs its observed local acquisition clock')
    return annotate_report_growth(fields,source_refs=[*field_source['source_refs'],field_source['id']],generated_at=now(),calendar=calendar)


def load(provider,symbols,start,end):
    loaded=load_qlib_daily(provider,symbols,start=start,end=end)
    completed=now()
    for row in loaded['rows']:row['available_at']=completed
    loaded['metadata'].update(available_at=completed,local_read_completed_at=completed,
        first_acquired_at=None,availability_basis='this finite local read; historical first acquisition not recovered')
    return loaded


def forward_evaluate(frozen,rows,as_of):
    run=frozen['research']['signals'];ready=run['common']['decision_ready_at']
    # Evaluation interval ends after the five-session endpoint, not at old Nov11.
    end=frozen['evaluation_split_end']
    return evaluate_three_way([dict(id=frozen['id'],signals=run,kind='actual_forward')],rows,
        frozen['snapshot']['calendar'],benchmark_spec=frozen['benchmark_spec'],
        splits=[dict(name='forward',start=ready,end=end)],as_of=as_of,assumptions=frozen['assumptions'])


def freeze(args):
    started=now();output=args.output.resolve()
    output.mkdir(parents=True,exist_ok=False)
    protocol=read(ROOT/'protocol.json');members=read(BASE/'public-events/membership.json')
    symbols=[m['symbol'] for m in members['members']]
    assert len(symbols)==protocol['universe']['denominator']==103
    old_demo=read(BASE/'factor-demo/demo.json');provider=Path(old_demo['source_metadata']['provider'])
    observed=validate_calendar((provider/'calendars/day.txt').read_text('utf-8-sig').splitlines())
    planned=validate_calendar((provider/'calendars/day_future.txt').read_text('utf-8-sig').splitlines())
    assert planned[:len(observed)]==observed
    days=observed[-65:];calendar=[d for d in planned if d>=days[0]]
    # Only this operation reads price values. Protocol and comparison conditions already exist.
    loaded=load(provider,symbols,days[0],days[-1]);market_read_at=loaded['metadata']['available_at']
    coverage=[];hashes=[]
    by_symbol={s:[] for s in symbols}
    for row in loaded['rows']:by_symbol[row['symbol']].append(row)
    for member in members['members']:
        symbol=member['symbol'];rows=by_symbol[symbol]
        coverage.append(dict(member,planned_rows=65,observed_valid_rows=sum(r['observed'] for r in rows),
            missing_sessions=[dict(session=r['session'],reason=r['missing_reason'] or ','.join(r['quality_issues'])) for r in rows if not r['observed']],
            zero_volume_sessions=[r['session'] for r in rows if r.get('volume')==0],
            historical_membership=None,current_membership_observed_at=members['observed_at']))
        for field in ('open','high','low','close','volume'):
            path=provider/'features'/symbol.lower()/(field+'.day.bin')
            hashes.append(dict(symbol=symbol,field=field,path=str(path),sha256=digest(path) if path.exists() else None))
    fields=read(ROOT/'event_fields.json');sources=read(args.event_sources)
    sources.extend(membership_sources())
    sources.append(dict(id='B25:market:local-read',kind='market_data',source_uri=provider.as_uri(),
        locator=dict(provider=str(provider),binary_hashes='market_file_hashes.json',release=old_demo['source_metadata']['source'],
            calendar_sha256=digest(provider/'calendars/day.txt')),author_id=None,author_name='xu-duqing/investment_data',
        event_at=None,published_at=old_demo['source_metadata']['source']['release_published_at'],
        acquired_at=market_read_at,generated_at=None,text='Finite local OHLCV read for all 103 observed current appliance members; adjusted research basis.',
        source_refs=[],coverage=dict(text='local data values',verification='provider package, not official executable quotes')))
    event=annotated_event(sources,fields,calendar)
    cutoff=now();assumptions=protocol['assumptions']
    benchmark=dict(name=protocol['benchmark']['name'],symbols=symbols,kind='custom_equal_entry_weight',
        weights={s:1/len(symbols) for s in symbols},membership_observed_at=members['observed_at'],
        effective_membership_time=None,historical_membership=None,official_index=None,
        source_refs=members['source_refs'],rule=protocol['benchmark']['rule'])
    snapshot=build_snapshot(loaded['rows'],calendar,session=days[-1],cutoff=cutoff,universe=symbols,
        source_metadata=loaded['metadata'],universe_metadata=dict(status='all_103_current_observed_vendor_members',
            source_refs=members['source_refs'],observed_at=members['observed_at'],historical_membership=None),
        risk_budget=assumptions)
    research=run_event_research(dict(sources=sources),snapshot,[event],generated_at=now())
    entry=research['signals']['common']['entry_session'];endpoint=calendar[calendar.index(entry)+4]
    frozen=dict(id='B25:forward:'+output.name,created_at=now(),protocol_sha256=digest(ROOT/'protocol.json'),
        snapshot=snapshot,research=research,sources=sources,events=[event],benchmark_spec=benchmark,
        assumptions=assumptions,entry_session=entry,endpoint_session=endpoint,
        evaluation_split_end=(session_at(endpoint)+timedelta(days=1)).isoformat())
    save(output,'forward-inputs.json',frozen);save(output,'market_rows.json',loaded['rows'])
    save(output,'sources.json',sources);save(output,'events.json',[event]);save(output,'coverage.json',coverage)
    save(output,'market_file_hashes.json',hashes)
    initial=forward_evaluate(frozen,loaded['rows'],now());save(output,'forward-evaluation.json',initial)
    # Historical factors use actual current cutoff/generation, and explicit historical
    # analytical target times. They are never represented as historical forward signals.
    cohorts=[];cohort_days=days[20:-5]
    for day in cohort_days:
        historical_snapshot=build_snapshot(loaded['rows'],calendar,session=day,cutoff=cutoff,universe=symbols,
            source_metadata=loaded['metadata'],universe_metadata=snapshot['universe_metadata'],risk_budget=assumptions)
        run=run_three_way(historical_snapshot,[],generated_at=now())
        cohorts.append(dict(id='B25:retrospective:'+day,kind='retrospective_technical',signals=run,
            analytical_decision_at=(session_at(day)+timedelta(minutes=30)).isoformat(),
            event_coverage='No eligible contemporaneous event annotation recovered; current Q3 annotation is not backfilled.'))
    starts=[(session_at(cohort_days[i])+timedelta(minutes=30)).isoformat() for i in (0,14,27)]
    ends=[starts[1],starts[2],(session_at(days[-1])+timedelta(minutes=30)).isoformat()]
    splits=[dict(name=n,start=s,end=e) for n,s,e in zip(('train','development','test'),starts,ends)]
    retrospective=evaluate_three_way(cohorts,loaded['rows'],calendar,benchmark_spec=benchmark,splits=splits,
        as_of=now(),assumptions=assumptions)
    save(output,'historical-cohorts.json',cohorts);save(output,'historical-evaluation.json',retrospective)
    save(output,'evaluation_splits.json',splits)
    counts={b:sum(r['score'] is not None for r in research['signals']['branches'][b]['rows']) for b in ('factor_only','event_only','combined')}
    summary=dict(started_at=started,generated_at=now(),forward_cutoff=cutoff,output=str(output),
        denominator=len(symbols),rows=len(loaded['rows']),full_65_valid_symbols=sum(c['observed_valid_rows']==65 for c in coverage),
        latest_factor_complete=len(research['signals']['factors']['common_universe']),forward_branch_scores=counts,
        event_score=event['score'],event_exclusions=research['event_admission']['excluded'],event_expiry=event['valid_until'],
        forward_entry=entry,forward_endpoint=endpoint,
        forward_labels=dict(initial['coverage'][0]['label_status_counts']),
        historical_cohorts=len(cohorts),historical_samples=retrospective['sample_count'],
        historical_matured_labels=sum(r['label']['status']=='matured' for r in retrospective['records']),
        strict_three_way_common=retrospective['strict_common_count'],
        actual_purge_reasons=dict(__import__('collections').Counter(x['reason'] for x in retrospective['actual_clock_purge']['excluded'])),
        schedule_purge_reasons=dict(__import__('collections').Counter(x['reason'] for x in retrospective['retrospective_schedule_purge']['excluded'])),
        retrospective_kept={k:len(v) for k,v in retrospective['retrospective_schedule_purge']['splits'].items()},
        economic_increment=None,model_requests=0,account_access=False)
    save(output,'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2))


def acquire(args):
    frozen=read(args.frozen/'forward-inputs.json')
    reference=acquire_daily(args.provider,frozen['snapshot']['universe'],start=frozen['entry_session'],
        end=frozen['endpoint_session'],store=args.store)
    print(json.dumps(dict(acquisition_reference=str(reference),frozen_input_sha256=digest(args.frozen/'forward-inputs.json')),
        ensure_ascii=False,indent=2))


def evaluate(args):
    frozen=read(args.frozen/'forward-inputs.json');output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    symbols=frozen['snapshot']['universe']
    if args.acquisition:
        loaded=load_acquired_daily(args.acquisition,symbols=symbols,start=frozen['entry_session'],end=frozen['endpoint_session'])
    else:
        loaded=load_unreceipted_daily(args.provider,symbols,start=frozen['entry_session'],end=frozen['endpoint_session'])
    as_of=now();result=forward_evaluate(frozen,loaded['rows'],as_of)
    result['clock_audit']=dict(decision_ready_at=frozen['research']['signals']['common']['decision_ready_at'],
        entry_session=frozen['entry_session'],endpoint_session=frozen['endpoint_session'],
        return_endpoint_at=session_at(frozen['endpoint_session']).isoformat(),
        evaluation_split_end=frozen['evaluation_split_end'],review_executed_at=as_of,
        price_availability_basis=loaded['metadata'].get('price_clock'),
        source_first_download_at=None,acquisition=loaded['metadata'],
        price_version_clocks=[dict(symbol=r['symbol'],session=r['session'],available_at=r['available_at'],
            reason=r['availability_reason'],row_version_sha256=r['row_version_sha256'],
            first_acquisition_receipt=r.get('first_acquisition_receipt')) for r in loaded['rows']])
    save(output,'market_rows.json',loaded['rows']);save(output,'market_read_provenance.json',loaded['metadata'])
    save(output,'evaluation.json',result)
    print(json.dumps(dict(as_of=as_of,frozen_input_sha256=digest(args.frozen/'forward-inputs.json'),
        entry=frozen['entry_session'],endpoint=frozen['endpoint_session'],coverage=result['coverage'],
        strict_common_count=result['strict_common_count']),ensure_ascii=False,indent=2))
    return result


def repair_forward(args):
    """Use original market/cohort evidence; repair only missing source clock/dependency."""
    prior=read(args.frozen/'forward-inputs.json');output=args.output.resolve();output.mkdir(parents=True,exist_ok=False)
    sources=read(args.event_sources)+membership_sources()
    sources += [s for s in prior['sources'] if s['id']=='B25:market:local-read']
    fields=read(ROOT/'event_fields.json');event=annotated_event(sources,fields,prior['snapshot']['calendar'])
    old=prior['snapshot'];cutoff=now()
    snapshot=build_snapshot(old['rows'],old['calendar'],session=old['session'],cutoff=cutoff,universe=old['universe'],
        source_metadata=old['source_metadata'],universe_metadata=old['universe_metadata'],risk_budget=old['risk_budget'])
    research=run_event_research(dict(sources=sources),snapshot,[event],generated_at=now())
    assert not research['event_admission']['excluded']
    frozen={**prior,'id':'B25:forward:'+output.name,'created_at':now(),'snapshot':snapshot,'research':research,
        'sources':sources,'events':[event],
        'repair_provenance':dict(prior_input=str(args.frozen/'forward-inputs.json'),prior_sha256=digest(args.frozen/'forward-inputs.json'),
            reason='derived-source acquired_at absent; membership raw dependency absent; source facts and market values unchanged')}
    save(output,'forward-inputs.json',frozen);save(output,'sources.json',sources);save(output,'events.json',[event])
    rows=read(args.frozen/'market_rows.json');evaluation=forward_evaluate(frozen,rows,now());save(output,'forward-evaluation.json',evaluation)
    cohorts=read(args.frozen/'historical-cohorts.json');splits=read(args.frozen/'evaluation_splits.json')
    history=evaluate_three_way(cohorts,rows,old['calendar'],benchmark_spec=frozen['benchmark_spec'],splits=splits,
        as_of=now(),assumptions=frozen['assumptions'])
    save(output,'historical-evaluation.json',history)
    save(output,'reused_inputs.json',dict(files=[dict(path=str(args.frozen/name),sha256=digest(args.frozen/name))
        for name in ('market_rows.json','market_file_hashes.json','coverage.json','historical-cohorts.json','evaluation_splits.json')]))
    from collections import Counter
    summary=dict(generated_at=now(),cutoff=cutoff,denominator=len(old['universe']),
        event_score=event['score'],expiry=event['valid_until'],event_exclusions=research['event_admission']['excluded'],
        packet_exclusions=research['packet']['exclusions'],
        forward_branch_scores={b:sum(r['score'] is not None for r in research['signals']['branches'][b]['rows']) for b in ('factor_only','event_only','combined')},
        forward_entry=frozen['entry_session'],forward_endpoint=frozen['endpoint_session'],
        forward_labels=evaluation['coverage'][0]['label_status_counts'],historical_matured_labels=sum(r['label']['status']=='matured' for r in history['records']),
        historical_samples=len(history['records']),strict_common=history['strict_common_count'],
        raw_actual_purge=dict(Counter(x['reason'] for x in history['raw_label_actual_clock_purge']['excluded'])),
        raw_schedule_purge=dict(Counter(x['reason'] for x in history['raw_label_schedule_purge']['excluded'])),
        benchmark_actual_purge=dict(Counter(x['reason'] for x in history['actual_clock_purge']['excluded'])),
        benchmark_schedule_kept={k:len(v) for k,v in history['retrospective_schedule_purge']['splits'].items()},economic_increment=None)
    save(output,'summary.json',summary);print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='action',required=True)
    p=sub.add_parser('freeze');p.add_argument('--output',type=Path,required=True);p.add_argument('--event-sources',type=Path,default=ROOT/'event_sources.json')
    p=sub.add_parser('acquire',help='capture local original bytes once with the actual acquisition clock')
    p.add_argument('--frozen',type=Path,required=True);p.add_argument('--provider',type=Path,required=True);p.add_argument('--store',type=Path,required=True)
    p=sub.add_parser('evaluate');p.add_argument('--frozen',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument('--acquisition',type=Path,help='replay a persisted original acquisition reference')
    source.add_argument('--provider',type=Path,help='legacy unreceipted files; availability remains unknown')
    p=sub.add_parser('repair_forward');p.add_argument('--frozen',type=Path,required=True);p.add_argument('--event-sources',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();globals()[args.action](args)
