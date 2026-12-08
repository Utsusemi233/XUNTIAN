"""Read dated rule29 producer outputs for the next nightly decision.

This adapter reads the saved training choice and computes no mainline state.
A closed session packet is never an intraday event the next morning.
"""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
import copy
import csv
import json

from . import policy29
from .rule29 import Parameters
from .rule29.bridge import trader_candidates

ROOT=Path(__file__).resolve().parent/'rule29/output'
TZ=timezone(timedelta(hours=8))
CSRC='dated_CSRC_proxy_not_KPL_theme'


def _at(value):
    at=datetime.fromisoformat(value.replace('Z','+00:00'))
    if at.tzinfo is None:raise ValueError('rule29 source clock needs timezone')
    return at


def _source(path,cutoff,packet=None):
    packet=packet or {}
    generated=packet.get('generated_at')
    # The legacy proposals file has no generated_at. Its actual local mtime
    # is a conservative availability boundary, not a claimed publication time.
    available=_at(generated) if generated else datetime.fromtimestamp(path.stat().st_mtime,TZ)
    for key in ('as_of','available_at'):
        if packet.get(key):available=max(available,_at(packet[key]))
    if available>cutoff:return None
    return dict(path=str(path),available_at=available.isoformat(),generated_at=generated,
        clock_basis='producer_generated_at' if generated else 'local_file_modified_at',
        source_cutoff=packet.get('source_cutoff',packet.get('as_of')))


def _parameters(root,cutoff,sources):
    path=root/'rolling/parameter-grid.csv'
    if not path.exists() or not (source:=_source(path,cutoff)):return {}
    sources['parameters']=source;result={}
    for row in csv.DictReader(path.read_text(encoding='utf-8-sig').splitlines()):
        identity=row.pop('parameter_id')
        for k in ('startup_confirmation','reversal_sessions'):row[k]=int(row[k])
        for k in ('retreat_share_drop','volume_low','volume_high'):row[k]=float(row[k])
        if 'mainline_top_n' in row:row['mainline_top_n']=int(row['mainline_top_n']) if row['mainline_top_n'] else None
        result[identity]=Parameters(**row)
    return result


def _merge_scenarios(rows,ignored):
    groups={}
    for original in rows:
        drop=ignored if original.get('parameter_ids') or original.get('parameter_id') else ignored-{'startup_confirmation','retreat_share_drop'}
        row={k:v for k,v in original.items() if k not in drop|{'parameter_ids','parameter_id'}}
        key=json.dumps(row,sort_keys=True,ensure_ascii=False)
        if key not in groups:groups[key]=dict(row,parameter_ids=[])
        groups[key]['parameter_ids'].extend(original.get('parameter_ids') or ([original['parameter_id']] if original.get('parameter_id') else []))
    for row in groups.values():row['parameter_ids']=sorted(set(row['parameter_ids']))
    return list(groups.values())


def _observation(result,path,cutoff,excluded,base):
    """Consume the producer's observation schema without inventing buy types."""
    from .rule29.observation import read_packet,KIND
    if base['kind']==KIND:base=read_packet(result['day'],cutoff,out=path.parent)
    elif max(_at(base['available_at']),datetime.fromtimestamp(path.stat().st_mtime,TZ))>cutoff:base=None
    if base is None:
        result['missing']=['rule29_daily_packet_not_yet_available'];return result
    source=_source(path,cutoff,base)
    source['available_at']=max(_at(source['available_at']),datetime.fromtimestamp(path.stat().st_mtime,TZ)).isoformat()
    source['clock_basis']=base.get('packet_availability_basis',source['clock_basis'])
    stocks=[r for r in base.get('stocks',[]) if r['symbol'] not in excluded]
    leaders=[r for r in base.get('candidates',[]) if r['symbol'] not in excluded]
    volume=copy.deepcopy(base.get('volume_reference',{}))
    regimes={r['regime'] for r in volume.get('allowed_band_observations',[])}
    if len(regimes)==1:volume['volume_regime']=regimes.pop()
    result.update(status='observed',kind=base['kind'],source_kind=base['source_kind'],
        source_scope=base['interpretation'],interpretation=base['interpretation'],
        sources={'daily':source},source_ids=['rule29:'+result['day']+':daily'],
        observation_sources=base.get('sources',{}),coverage=base.get('coverage',{}),
        parameter_grid=base.get('parameter_grid',{}),observation_only=True,
        volume_reference=volume,kpl_strength=base.get('native_strength_boards',[]),
        native_strength_curves=base.get('native_strength_curves',{}),
        mainline_facts=base.get('mainline_facts',[]),limit_review_groups=base.get('limit_review_groups',[]),
        stock_observations=stocks,
        leaders=[{k:r[k] for k in ('symbol','name','recognized_in_observed_tags','watch_only','eligible','ready') if k in r}
            for r in leaders],
        observed_leader_count=len(leaders),excluded_leader_count=len(base.get('candidates',[]))-len(leaders),
        raw_proposal_count=0,merged_candidate_count=0,rule_ready_count=0,
        missing=list(base.get('missing_state_inputs',[])),
        selection_needed='观察包未确认主线状态、买入类型和当前参数；规则交易员不据此新开仓。')
    from .production_parameters import read as production_choice
    choice=base.get('parameter_selection') or base.get('parameter_grid',{}).get('selected') or production_choice(result['day'],cutoff)
    if choice and choice.get('parameters') and choice['train_end']<result['day'] and _at(choice.get('available_at',source['available_at']))<=cutoff:
        identity=choice['parameter_id'];parameters={identity:Parameters(**choice['parameters'])}
        result.update(selected_parameter=identity,parameter_selection=choice,
            parameter_definitions={identity:asdict(parameters[identity])},selection_needed=None)
        result['mainline_states']=[dict(day=result['day'],sector_id=r['sector_id'],state=r.get('state'),
            parameter_id=identity,source_kind=result['source_kind']) for r in result['mainline_facts']
            if r.get('selected_parameter_id')==identity]
        result['missing']=[m for m in result['missing'] if m!='selected_parameters']
        return _map_candidates(result,base.get('proposals',[]),parameters,identity,excluded,result['source_ids'][0])
    return result


def read(day,cutoff,*,root=None,excluded=()):
    root=Path(root) if root is not None else ROOT
    cutoff=_at(cutoff) if isinstance(cutoff,str) else cutoff
    result=dict(day=day,status='missing',scope='closed_session_for_next_decision',intraday_usable=False,
        sources={},candidates=[],leaders=[],mainline_states=[],state_scenarios=[],closed_exit_facts=[],
        selected_parameter=None,parameter_definitions={},missing=[],source_ids=[])
    path=root/f'{day}.json'
    if not path.exists():result['missing']=['rule29_daily_packet'];return result
    base=json.loads(path.read_text('utf-8-sig'))
    if base.get('kind') in ('rule29-kpl-close-observation-v1','rule29-mixed-tag-close-observation-v2'):
        return _observation(result,path,cutoff,excluded,base)
    source=_source(path,cutoff,base)
    if base.get('day')!=day or not source:
        result['missing']=['rule29_daily_packet_not_yet_available'];return result
    sources=result['sources'];sources['daily']=source
    kinds={s['source_kind'] for s in base.get('mainline_states',[]) if s.get('source_kind')}
    source_kind=base.get('source_kind') or (next(iter(kinds)) if len(kinds)==1 else 'unspecified')
    result.update(status='observed',source_kind=source_kind,
        source_scope=base.get('state_scope','日终来源，按各行source_kind解释'),
        interpretation='CSRC行业代理与KPL原生板块强度分别展示；KPL标签考试是另一来源，成绩和参数不移植。',
        volume_reference={k:v for k,v in base.get('volume_reference',{}).items() if k in
            ('turnover_yuan','turnover_median60_prior','turnover_ratio60','volume_regime','source_observed_at')},
        kpl_strength=base.get('kpl_strength',[]),kpl_source=base.get('kpl_source'),
        mainline_states=base.get('mainline_states',[]),
        leaders=[r for r in base.get('candidates',[]) if r['symbol'] not in excluded],
        unmapped_stock_count=base.get('unmapped_stock_count'))
    if result.get('kpl_source',{} ) and _at(result['kpl_source']['available_at'])>cutoff:
        result['kpl_strength']=[];result['missing'].append('kpl_strength_not_yet_available')
    source_ids=result['source_ids'];source_ids.append('rule29:'+day+':daily')
    parameters=_parameters(root,cutoff,sources)
    result['parameter_definitions']={k:asdict(v) for k,v in parameters.items()}
    if not parameters:result['missing'].append('rule29_parameter_definitions')
    # Future producers may include their own dated scenarios and exit facts.
    # Only the legacy CSRC packet uses the existing CSRC sidecar files.
    result['state_scenarios']=base.get('state_scenarios',[])
    result['closed_exit_facts']=base.get('exit_facts',[])
    if result['source_kind']==CSRC:
        path=root/'state-scenarios.csv'
        if path.exists() and (source:=_source(path,cutoff)):
            sources['states']=source
            for row in csv.DictReader(path.read_text(encoding='utf-8-sig').splitlines()):
                if row['day']!=day:continue
                row['startup_confirmation']=int(row['startup_confirmation'])
                row['retreat_share_drop']=float(row['retreat_share_drop'])
                row['parameter_ids']=[k for k,p in parameters.items() if
                    (p.startup_confirmation,p.retreat_share_drop)==(row['startup_confirmation'],row['retreat_share_drop'])]
                result['state_scenarios'].append(row)
        path=root/'daily-facts-allstocks.parquet'
        if path.exists() and (source:=_source(path,cutoff)):
            import pandas as pd
            sources['exit_facts']=source
            frame=pd.read_parquet(path,filters=[('day','==',day)])
            result['closed_exit_facts']=json.loads(frame.to_json(orient='records',force_ascii=False))
    if result['state_scenarios']:
        result['state_scenarios']=_merge_scenarios(result['state_scenarios'],
            {'startup_confirmation','retreat_share_drop','source','available_at','parameter_source','version'})
        result['mainline_states']=[]  # Parameterless initial observations are superseded by the dated scenarios.
    path=root/f'proposals-{day}.json'
    if not path.exists():path=root/'proposals.json'
    packet=json.loads(path.read_text('utf-8-sig')) if path.exists() else {}
    if packet.get('day')!=day or not (source:=_source(path,cutoff,packet)):
        result['missing'].append('rule29_proposals_not_yet_available');return result
    sources['proposals']=source;source_id='rule29:'+day+':proposals';source_ids.append(source_id)
    proposal_kind=packet.get('source_kind') or (CSRC if 'dated CSRC membership' in packet.get('source_clock','') else 'unspecified')
    if proposal_kind!=result['source_kind'] or proposal_kind=='unspecified':
        result['missing'].append('rule29_proposal_source_mismatch');return result
    selected=packet.get('selected_parameter')
    if selected is None:
        from .production_parameters import read as production_choice
        selected=production_choice(day,cutoff)
        if selected:
            parameters[selected['parameter_id']]=Parameters(**selected['parameters'])
            result['parameter_definitions'][selected['parameter_id']]=selected['parameters']
    result['parameter_selection']=copy.deepcopy(selected)
    if isinstance(selected,dict) and (selected.get('available_at') or selected.get('selected_at')) and _at(selected.get('available_at',selected.get('selected_at')))>cutoff:
        result['missing'].append('rule29_parameter_selection_not_yet_available');selected=None
    selected=selected.get('parameter_id') if isinstance(selected,dict) else selected
    if selected not in parameters:
        result['missing'].append('rule29_current_parameter_not_selected' if selected is None else 'rule29_selected_parameter_not_in_visible_grid')
        selected=None
    result['selected_parameter']=selected
    result['selection_needed']='需提供当前信号日采用的参数ID、选择依据和可用时点；不从旧考试收益自行择参。' if selected is None else None
    return _map_candidates(result,packet.get('proposals',[]),parameters,selected,excluded,source_id)


def _map_candidates(result,raw,parameters,selected,excluded,source_id):
    day=result['day'];sources=result['sources'];grouped=defaultdict(list)
    for c in raw:
        if c.get('day',day)!=day or c['symbol'] in excluded:continue
        if c.get('source_kind',result['source_kind'])!=result['source_kind']:
            result['missing'].append('rule29_proposal_source_mismatch');continue
        identity=c.get('parameter_id') or selected
        if identity not in parameters:continue
        mapped=trader_candidates([c],parameters[identity],selected_parameter_id=identity,
            mode='paper' if identity==selected else 'observe',policy_version=policy29.VERSION)
        if not mapped:continue
        if c.get('execution'):mapped[0]['execution']=copy.deepcopy(c['execution'])
        missing=list(c.get('missing',[]))
        if c.get('financial_not_dragging') is not True:missing.append('financial_not_dragging')
        variant=dict(mapped[0],ready=bool(c.get('ready')),missing=sorted(set(missing)),
            leader_rank=c.get('leader_rank'),relative_strength=c.get('relative_strength'),
            financial_not_dragging=c.get('financial_not_dragging'),financial_available_date=c.get('financial_available_date'),
            membership_day=c.get('membership_day'),entry_evidence=c.get('entry_evidence'),
            source_kind=result['source_kind'],source_refs=[source_id],signal_day=day,
            available_at=max((s['available_at'] for s in sources.values()),key=_at),exit_conditions={'parameters':asdict(parameters[identity])},
            exit_plan=policy29.ENTRY_EXITS[mapped[0]['entry_type']])
        variant['exit_conditions'].update(copy.deepcopy(c.get('exit_conditions') or {}))
        if c.get('entry_evidence') and 'execution' not in variant:
            from .conditions import normalize
            variant=normalize(variant)
        grouped[(c['symbol'],c['buy_type'])].append(variant)
    for (symbol,buy_type),variants in sorted(grouped.items()):
        picked=next((v for v in variants if v['parameter_id']==selected),None)
        # A representative watch row is presentation only; differing states,
        # limits and contracts remain in scenarios instead of becoming a vote.
        row=copy.deepcopy(picked or variants[0]);row['parameter_id']=selected if picked else None
        row.update(parameter_ids=sorted({v['parameter_id'] for v in variants}),
            source_id=source_id,parameter_selected=bool(picked),rule_ready=bool(picked and picked['ready'] and picked['eligible']),
            scenario_count=len(variants),scenario_variants=_merge_scenarios([{k:v[k] for k in
                ('parameter_id','mainline_state','ready','missing','limit_price','exit_contract')} for v in variants],set()))
        row['watch_only']=not row['rule_ready']
        row['ready']=row['rule_ready']
        if not picked:
            row['missing']=sorted(set(row['missing']+['current_parameter_not_selected']))
            row.pop('exit_conditions',None);row.pop('exit_rules',None)
            row['mainline_state']=next(iter(states)) if len(states:={v['mainline_state'] for v in variants})==1 else '参数间状态不同'
            if len({v['limit_price'] for v in variants})>1:row['limit_price']=None
            row['exit_contract']=dict(buy_type=buy_type,status='parameter_not_selected',variants='见scenario_variants')
        result['candidates'].append(row)
    result.update(raw_proposal_count=len(raw),merged_candidate_count=len(result['candidates']),
        rule_ready_count=sum(c['rule_ready'] for c in result['candidates']),
        observation_only=not any(c['rule_ready'] for c in result['candidates']))
    result['missing']=sorted(set(result['missing']))
    return result


def closed_facts_for(context,origin):
    """Attach a held lot's own parameter scenario; never promote it to live data."""
    packet=context.get('rule29',{});theme=origin.get('theme_id');identity=origin.get('parameter_id')
    if origin.get('source_kind') and origin['source_kind']!=packet.get('source_kind'):
        return dict(day=packet.get('day'),scope='closed_session_for_next_decision',intraday_usable=False,
            parameter_id=identity,state=None,facts=None,missing=['entry_and_current_state_source_differ'])
    state=next((r for r in packet.get('state_scenarios',[]) if r['sector_id']==theme and
        identity in r.get('parameter_ids',[])),None)
    if state is None:
        state=next((r for r in packet.get('mainline_states',[]) if r['sector_id']==theme and r.get('parameter_id')==identity),None)
    facts=next((r for r in packet.get('closed_exit_facts',[]) if r['sector_id']==theme),None)
    return dict(day=packet.get('day'),scope='closed_session_for_next_decision',intraday_usable=False,
        parameter_id=identity,state=state,facts=facts,
        missing=[] if state and facts else ['matching_dated_state_or_exit_facts'])
