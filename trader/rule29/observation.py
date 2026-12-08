"""Archive-only dated KPL observation producer for the existing entry points.

Shares tag/metric/recognition primitives with kpl_exam. Does not fit, replay,
choose parameters, persist a mainline state or authorize an order.
"""
from __future__ import annotations
from datetime import datetime,timedelta,timezone
from pathlib import Path
import hashlib
import importlib.util
import json
import os
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
WORK=HERE.parents[1]
TZ=timezone(timedelta(hours=8))
OUT=HERE/'output'
KIND='rule29-mixed-tag-close-observation-v2'
if __package__:
    from .kpl_exam import tag_tokens,tag_pool_metrics,recognized_members
    from .engine import financial_gate
    from . import tag_sources
    from .observation_states import reconstruct
    from .production import enrich
else:
    from kpl_exam import tag_tokens,tag_pool_metrics,recognized_members
    from engine import financial_gate
    import tag_sources
    from observation_states import reconstruct
    from production import enrich


def load_module(name,path):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def aware(value):
    result=datetime.fromisoformat(value) if isinstance(value,str) else value
    if result.tzinfo is None:raise ValueError('A timezone-aware cutoff is required')
    return result.astimezone(TZ)


def finite(value):return float(value) if value is not None and np.isfinite(float(value)) else None


def clean(value):
    if isinstance(value,dict):return {str(k):clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [clean(v) for v in value]
    if isinstance(value,np.generic):value=value.item()
    if isinstance(value,float) and not np.isfinite(value):return None
    return value


def file_time(path):return datetime.fromtimestamp(Path(path).stat().st_mtime,TZ)


def source_info(manifest,entries,cutoff):
    path=Path(manifest);meta=json.loads(path.read_text('utf8'))
    times=[file_time(path)];files=[]
    for entry in entries:
        times.append(aware(entry['observed_at']))
        raw=path.parent/entry['raw_file'];times.append(file_time(raw))
        actual=hashlib.sha256(raw.read_bytes()).hexdigest()
        if entry.get('sha256') and actual!=entry['sha256']:raise ValueError('Archived KPL raw-file identity changed')
        files.append(dict(path=str(raw),sha256=actual,observed_at=entry['observed_at']))
    if meta.get('available_at'):times.append(aware(meta['available_at']))
    ready=max(times)
    if ready>cutoff:return None
    return dict(manifest=str(path),available_at=ready.isoformat(),raw_files=files,
        availability_basis='max actual receipt, raw-file write, manifest write and declared archive availability')


def reason_packet(day,cutoff,collector):
    packet=collector.read_snapshot(day,'reason',as_of=cutoff.isoformat())
    if not packet:return None
    path=Path(packet['source_path']);meta=json.loads(path.read_text('utf8'))
    entries=[e for e in meta['entries'] if e.get('kind')=='reason' and e.get('status')=='ok']
    provenance=source_info(path,entries,cutoff)
    if provenance is None:return None
    groups=[];rows={}
    for page in packet['pages']:
        if page.get('date')!=day:raise ValueError('KPL reason response belongs to a different day')
        for group in page.get('list',[]):
            ids=[]
            for row in group.get('StockList',[]):
                if len(row)<=17:raise ValueError('Unrecognized archived reason-row layout')
                code=str(row[0]);ids.append(code)
                item=dict(code=code,name=row[1],board_label=row[9],tags_raw=row[11],tags=tag_tokens(row[11]),provider='KPL',
                    supplier_reason_raw=row[16],supplier_reason_excerpt=str(row[17])[:240],
                    source_time_raw_index6=row[6],first_limit_time=None,
                    first_limit_time_status='raw index6 preserved; precise field semantics not used for recognition',
                    membership_day=day,source_available_at=provenance['available_at'],
                    historical_effective_after_close=day+'T15:00:00+08:00')
                if code in rows and rows[code]['tags']!=item['tags']:
                    raise ValueError('Conflicting same-day KPL tags; do not choose an arbitrary membership')
                rows[code]=item
            groups.append(dict(board_id=str(group.get('ZSCode')),board_name=group.get('ZSName'),
                reported_count=group.get('num'),observed_stock_codes=ids,
                scope='supplier limit-up review group, not complete board constituents'))
    provenance['provider']='KPL'
    return dict(day=day,rows=rows,groups=groups,provider='KPL',source=provenance)


def strength_data(day,cutoff,collector,features):
    packet=collector.read_sectors(day,as_of=cutoff.isoformat());boards=[];sources=[]
    if packet:
        path=Path(packet['source_path']).parent/'manifest.json';m=json.loads(path.read_text('utf8'))
        entries=[e for e in m['entries'] if e.get('kind') in ('sector','sector_live') and e.get('status')=='ok']
        source=source_info(path,entries,cutoff)
        if source:
            sources.append(source)
            boards=[dict(r,source_available_at=source['available_at']) for r in packet['rows']]
    points={};curve_sources={}
    for packet in features._read_features(day,'sector_strength_native',cutoff.isoformat()):
        if packet['status']!='ok_sample':continue
        e=packet['metadata'];source=source_info(packet['source_path'],[e],cutoff)
        if source is None:continue
        code=str(e['parameters']['StockID']);curve_sources.setdefault(code,[]).append(source)
        for line in packet['data'].get('Info',[]):
            date,value=line.split(',',1)
            if date>day:continue
            key=(code,date);old=points.get(key)
            if old is None or source['available_at']>old['source_available_at']:
                points[key]=dict(day=date,value=float(value),source_available_at=source['available_at'])
    curves={}
    for code,source_list in curve_sources.items():
        values=sorted([v for (c,d),v in points.items() if c==code],key=lambda x:x['day'])
        curves[code]=dict(code=code,points=len(values),first_day=values[0]['day'],last_day=values[-1]['day'],
            latest=values[-1],last5=values[-5:],sources=source_list,
            scope='native curve; retained separately from the strength-ranking snapshot')
    return boards,curves,sources


def current_metrics(frame,by_symbol):
    eligible=frame.loc[frame['close'].gt(0)&frame.prev_close.gt(0)&frame.amount.gt(0)].copy()
    eligible['return']=eligible['close']/eligible.prev_close-1
    eligible['limit_up']=(eligible['close']-eligible.upper).abs().le(eligible.factor.abs()*.0051)
    total_amount=float(eligible.amount.sum());total_up=int(eligible.limit_up.sum());market_return=float(eligible['return'].mean())
    pools={}
    for symbol,item in by_symbol.items():
        if symbol not in eligible.index:continue
        for tag in item['tags']:pools.setdefault(tag,[]).append(symbol)
    symbols=list(eligible.index);lookup={s:j for j,s in enumerate(symbols)}
    returns=eligible['return'].to_numpy();amount=eligible.amount.to_numpy();up=eligible.limit_up.to_numpy()
    output={}
    for tag,members in pools.items():
        js=np.array(sorted(lookup[s] for s in set(members)),dtype=int)
        metrics=tag_pool_metrics(returns[js],amount[js],up[js],total_amount,total_up,market_return)
        _,recognized=recognized_members(js,returns,amount,symbols,{})
        output[tag]=dict(metrics,member_symbols=[symbols[j] for j in js],
            recognized_symbols=[symbols[j] for j in recognized],
            recognition='largest daily mover in the observed tag subset; exact first-limit time unavailable')
    return output


def volume_competition(volume,topics):
    ordered=sorted(topics,key=lambda t:(-t['observed_subset_metrics']['share'],t['name']))
    total=sum(t['observed_subset_metrics']['share'] for t in ordered)
    volume['topic_competition_observation']=dict(observed_single_label_pools=len(ordered),
        observed_tagged_market_turnover_share=total,
        top3_share_of_observed_tagged_turnover=sum(t['observed_subset_metrics']['share'] for t in ordered[:3])/total if total>0 else None,
        leading_observed_pools=[dict(name=t['name'],market_turnover_share=t['observed_subset_metrics']['share']) for t in ordered[:3]],
        scope='current/prior2 dated label subset, not all market themes; descriptive only, not a rule')
    return volume


def archive_legacy(path):
    if not path.exists():return
    old=json.loads(path.read_text('utf-8-sig'))
    if old.get('kind')==KIND:return
    directory='legacy-kpl-v1' if old.get('kind')=='rule29-kpl-close-observation-v1' else 'legacy-csrc'
    target=path.parent/directory/path.name;target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and target.read_bytes()!=path.read_bytes():raise ValueError('Legacy archive would overwrite a different packet')
    if not target.exists():target.write_bytes(path.read_bytes())


def atomic_json(path,body):
    import tempfile
    if __package__:from .model_replay_runtime import json_value
    else:from model_replay_runtime import json_value
    text=json.dumps(json_value(body),ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=path.parent,prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
        temporary=Path(stream.name);stream.write(text)
    os.replace(temporary,path)


def build(day,as_of=None,out=None):
    cutoff=aware(as_of) if as_of else datetime.now(TZ)
    if day>cutoff.date().isoformat() or day>datetime.now(TZ).date().isoformat():raise ValueError('Cannot produce future-day observations')
    sys.path.insert(0,str(WORK/'trader/data/kpl'));sys.path.insert(0,str(WORK/'tournament'))
    import collector
    import market_features
    from market import Market
    market=Market(mode='forward',as_of=cutoff)
    if day not in market.calendar:raise ValueError('A close observation needs an actual trading day')
    # Inventory only already archived source days. No missing date is fetched.
    kpl_packets={}
    for folder in collector.SNAPSHOTS.iterdir():
        if not folder.is_dir() or folder.name>day:continue
        if not list((folder/'kpl').glob('*/reason_*.json')):continue
        p=reason_packet(folder.name,cutoff,collector)
        if p:kpl_packets[folder.name]=p
    historical,historical_source=tag_sources.history_packet(WORK,cutoff,day,tag_tokens)
    historical_days=set(historical)
    adapter=load_module('rule29_zt_archive',WORK/'trader/data/sources/zt_ladder/adapter.py')
    extra=tag_sources.extra_packets(WORK/'trader/data/sources/zt_ladder/extra_history/20261106T164443Z',cutoff,day)
    main={}
    for folder in collector.SNAPSHOTS.iterdir():
        if not folder.is_dir() or folder.name>day or not (folder/'zt_ladder').exists():continue
        p=tag_sources.main_packet(folder.name,cutoff,adapter)
        if p:main[folder.name]=p
    packets={}
    for d in sorted(set(historical)|set(kpl_packets)|set(main)|set(extra)):
        packets[d]=tag_sources.select_day(kpl_packets.get(d) or historical.get(d),main.get(d),extra.get(d))
    calendar=[d for d in market.calendar if market.days[0]<=d<=day]
    known_dates=set(packets)
    tail=[]
    for d in reversed(calendar):
        if d not in known_dates:break
        tail.append(d)
    tail=list(reversed(tail))
    source_days=tail
    native_path=WORK/'handoff/claude/daily_ohlc.npz'
    native_ready=file_time(native_path)
    frame=market.frame(day) if native_ready<=cutoff and market.ready(day) else pd.DataFrame()
    current=packets.get(day)
    boards,curves,strength_sources=strength_data(day,cutoff,collector,market_features)
    # Height is always daily-derived. Source-native M-board labels stay raw.
    for d,p in packets.items():
        if d<=day and (d in market._dates or d in market._obs) and native_ready<=cutoff and market.ready(d):
            tag_sources.annotate_heights(p,market._historical_frame(d) if d in market._dates and d not in market._obs else market.frame(d))
    members,facts,state_scenarios,_=reconstruct(market,packets,tail,frame,curves,boards) if len(frame) and tail else ({},{},{},{})
    by_code={s[2:]:s for s in frame.index}
    mapped={by_code[c]:v for c,v in members.items() if c in by_code}
    strength_by_id={str(r['code']):r for r in boards};strength_by_name={r['name']:r for r in boards}
    sources={f'tag_day_{d}':p['source'] for d,p in packets.items() if d in source_days and d not in historical_days}
    if historical_source:sources['kpl_history_package']=historical_source
    if native_ready<=cutoff:
        sources['daily_native_bundle']=dict(path=str(native_path),available_at=native_ready.isoformat(),
            basis='existing historical daily input; no historical local availability is backdated')
    for i,s in enumerate(strength_sources):sources[f'kpl_strength_ranking_{i}']=s
    for code,c in curves.items():
        for i,s in enumerate(c['sources']):sources[f'kpl_native_curve_{code}_{i}']=s
    price_source=None
    if day in market._obs:
        path,batch=market._obs[day]
        price_source=dict(path=str(path),observed_at=batch['observed_at'],
            available_at=max(aware(batch['observed_at']),file_time(path)).isoformat(),basis='actual archived closing packet')
        sources['daily_close']=price_source
    finance_path=WORK/'private/research/market-patterns-20261105/research-ABCD/B/v2/financial_snapshots.csv.gz'
    finance=pd.DataFrame()
    if file_time(finance_path)<=cutoff:
        sys.path.insert(0,str(WORK/'tournament/midline19'))
        features=load_module('rule29_observation_finance',WORK/'tournament/midline19/features.py')
        finance=features.parent_profit_asof(day).set_index('symbol')
        sources['financial_disclosures']=dict(path=str(finance_path),available_at=file_time(finance_path).isoformat(),
            basis='existing disclosed-version filter; usable date strictly before signal day')
    ref_path=WORK/'trader/allocation29a/latest.json';volume={}
    if ref_path.exists():
        ref=json.loads(ref_path.read_text('utf8'));ready=max(aware(ref['rendered_at']),file_time(ref_path))
        if ref.get('signal_day')==day and ready<=cutoff:
            fields=('turnover_yuan','turnover_median60_prior','turnover_ratio60')
            volume={k:ref['components'].get(k) for k in fields}
            ratio=volume.get('turnover_ratio60')
            volume['allowed_band_observations']=[dict(low=lo,high=hi,regime=None if ratio is None else '地量' if ratio<lo else '放量' if ratio>hi else '常态') for lo,hi in ((.8,1.3),(.85,1.2))]
            sources['volume_reference']=dict(path=str(ref_path),available_at=ready.isoformat(),basis='existing prior-60-session median; no parameter selected')
    topic_facts=[];recognized={}
    revised_run=HERE/'daily_exam_v2/run.json'
    revised_ready=revised_run.exists() and json.loads(revised_run.read_text('utf8')).get('status')=='completed_revised_daily_exam'
    fit_path=HERE/('daily_exam_v2' if revised_ready else 'daily_exam_v1')/'fit-2026Q2.json'
    if file_time(fit_path)>cutoff:raise ValueError('Selected production fit is not available at cutoff')
    fit=json.loads(fit_path.read_text('utf8'))
    selected_parameters=dict(parameter_id=fit['selected_parameter_id'],parameters=fit['parameters'],
        fold=fit['fold'],train_start=fit['train_start'],train_end=fit['train_end'],source=str(fit_path),
        status='provisional_latest_completed_fold_authorized_by_appendix_IV_2',
        caveat='v2 p00 retained while unsupported universal entry N gate and recognition semantics are audited; zero-trade exam is not method validation'
            if revised_ready else 'original training had the execution defect; explicitly authorized interim choice, pending revised latest fold')
    sources['selected_production_fit']=dict(path=str(fit_path),available_at=file_time(fit_path).isoformat(),
        basis='latest completed fold; actual file clock, provisional as explicitly authorized')
    missing=['complete_theme_constituents','unmeasured_other_buy_type_setups','intraday_condition_confirmation']
    for tag,f in sorted(facts.items()):
        board=strength_by_name.get(tag);scenarios=state_scenarios[tag]
        computable=all(s['confirmation'] in ('observed','observed_proxy') for s in scenarios)
        consensus=scenarios[0]['state'] if computable and len({s['state'] for s in scenarios})==1 else None
        chosen=next(s for s in scenarios if s['startup_confirmation']==fit['parameters']['startup_confirmation'] and s['retreat_share_drop']==fit['parameters']['retreat_share_drop'])
        selected_state=chosen['state'] if chosen['confirmation'] in ('observed','observed_proxy') else None
        directional={key:f[key] for key in ('strength_rising','share_rising','diffusion_rising','limit_concentration_rising','relative_strength_rising')}
        topic_facts.append(dict(sector_id='observed-tag:'+tag,name=tag,day=day,state=selected_state,observation_status='watch_only',
            selected_parameter_id=fit['selected_parameter_id'],
            scope='signal labels from current or prior two sessions; strongest label per stock; not complete constituents',
            observed_member_count=len(f['member_symbols']),observed_members=f['member_symbols'],
            observed_subset_metrics=f['observed_subset_metrics'],directional_inputs=directional,
            state_inputs={k:v for k,v in f.items() if k not in ('member_symbols','recognized_symbols','observed_subset_metrics')},
            state_scenarios=scenarios,state_scenarios_computable=computable,scenario_consensus=consensus,
            member_providers=f['member_providers'],
            comparison_caveat='observed membership can change; subset diagnostics are not verified board-wide changes',
            recognized_symbols=f['recognized_symbols'],recognition='largest daily mover in the observed tag subset; heterogeneous supplier times unused',
            native_strength_ranking=None if board is None else dict(code=board['code'],name=board['name'],strength=board['strength'],source_available_at=board['source_available_at']),
            native_strength_curve=None if board is None else curves.get(str(board['code'])),
            missing_state_inputs=sorted(set(k for s in scenarios for k in s['missing'])),
            missing_production_inputs=missing))
        for s in f['recognized_symbols']:recognized.setdefault(s,[]).append(tag)
    stock_facts=[]
    for s,item in sorted(mapped.items()):
        r=frame.loc[s];p=finance.loc[s].to_dict() if len(finance) and s in finance.index else {}
        stock_facts.append(dict(symbol=s,name=item['name'],instrument_kind='stock',membership_day=item['membership_day'],
            membership_source_available_at=item['source_available_at'],membership_provider=item['provider'],
            listing_age_sessions=item['listing_age_sessions'],signal_label_usable=item['signal_label_usable'],
            selected_tag=item['selected_tag'],label_expires_after_sessions=item['label_expires_after_sessions'],
            historical_effective_after_close=item['historical_effective_after_close'],tags=item['tags'],tags_raw=item['tags_raw'],
            supplier_reason_raw=item['supplier_reason_raw'],supplier_reason_excerpt=item['supplier_reason_excerpt'],
            KPL_board_label=item['board_label'] if item['provider']=='KPL' else None,
            supplier_board_count_raw=item.get('supplier_board_count_raw'),
            supplier_board_count_semantics=item.get('supplier_board_count_semantics'),
            membership_day_daily_board_height=item.get('daily_board_height'),
            current_daily_board_height=int(r.board_height) if pd.notna(r.board_height) and r.board_height>=0 else None,
            first_limit_time=None,first_limit_time_status=item['first_limit_time_status'],
            source_time_raw_index6=item['source_time_raw_index6'],recognized_in_observed_tags=recognized.get(s,[]),
            daily=dict(open_raw=finite(r['open']/r.factor),high_raw=finite(r['high']/r.factor),low_raw=finite(r['low']/r.factor),
                close_raw=finite(r['close']/r.factor),day_return=finite(r['close']/r.prev_close-1),amount_yuan=finite(r.amount)),
            financial=dict(parent_profit=p.get('PARENTNETPROFIT'),parent_profit_yoy_pct=p.get('parent_netprofit_yoy_pct'),
                version_available_date=p.get('available_date'),not_dragging=financial_gate(p.get('PARENTNETPROFIT'),p.get('parent_netprofit_yoy_pct'))),
            candidate_status='watch',watch_only=True,eligible=False,ready=False,buy_type=None,entry_type=None,parameter_id=None))
    volume=volume_competition(volume,topic_facts)
    stock_facts=enrich(stock_facts,topic_facts,market,frame,day,selected_parameters,volume)
    candidates=[r for r in stock_facts if r['recognized_in_observed_tags'] or r.get('prior_leader_entry_watch')]
    group_facts=[]
    for g in current['groups'] if current else []:
        board=strength_by_id.get(g['board_id'])
        group_facts.append(dict(g,state=None,source_available_at=current['source']['available_at'],
            native_strength_ranking=board,native_strength_curve=curves.get(g['board_id'])))
    historical_last=max(historical_days) if historical_days else None
    gaps=[d for d in calendar if historical_last and historical_last<d<=day and d not in packets]
    recent=[d for d in source_days if historical_last and d>historical_last]
    unknown=[dict(day=d,**r) for d in recent for r in packets[d]['rows'].values() if r.get('daily_price_status')!='comparable']
    providers={p:sum(packets[d]['provider']==p for d in recent) for p in sorted({packets[d]['provider'] for d in recent})}
    scenario_counts={}
    for t in topic_facts:
        for s in t['state_scenarios']:
            key=f"startup{s['startup_confirmation']}_retreat{s['retreat_share_drop']}"
            counts=scenario_counts.setdefault(key,dict(states={},computable=0,incomplete=0))
            counts['states'][s['state']]=counts['states'].get(s['state'],0)+1
            counts['computable' if s['confirmation'] in ('observed','observed_proxy') else 'incomplete']+=1
    generated=datetime.now(TZ).isoformat()
    source_times=[aware(s['available_at']) for s in sources.values()]
    coverage=dict(reason_groups_today=len(current['groups']) if current else 0,
        reason_stock_rows_today=len(current['rows']) if current else 0,contiguous_reason_days=source_days,
        reason_stock_rows_by_day={d:len(packets[d]['rows']) for d in source_days},
        contiguous_tag_sessions=len(tail),historical_package_last_day=historical_last,
        contiguous_first_day=tail[0] if tail else None,contiguous_last_day=tail[-1] if tail else None,
        recent_tag_sessions=len(recent),recent_provider_days=providers,
        recent_day_providers={d:packets[d]['provider'] for d in recent},
        fallback_extra_available_days=len(extra),fallback_main_available_days=len(main),
        kpl_priority_overlap_days=sorted(set(kpl_packets)&(set(main)|set(extra))),
        unknown_price_tag_rows=len(unknown),
        missing_tag_sessions_after_package=len(gaps),missing_tag_session_dates=gaps,
        known_tagged_stocks_in_tail=len(members),daily_mapped_stocks=len(mapped),
        unique_observed_tag_pools=len(topic_facts),deduplicated_leader_watch_stocks=len(candidates),
        native_strength_ranking_rows=len(boards),native_strength_curve_boards=len(curves),
        native_strength_curve_unique_points=sum(c['points'] for c in curves.values()),
        computable_scenario_pools=sum(t['state_scenarios_computable'] for t in topic_facts),
        incomplete_scenario_pools=sum(not t['state_scenarios_computable'] for t in topic_facts),
        scenario_state_counts=scenario_counts,confirmed_mainline_states=sum(t['state'] is not None for t in topic_facts),
        active_mainline_states=sum(t['state'] in ('启动','主升','分歧') for t in topic_facts),
        order_qualified_candidates=sum(s['ready'] for s in candidates))
    packet=dict(kind=KIND,day=day,source_cutoff=cutoff.isoformat(),generated_at=generated,available_at=generated,
        source_available_at=max(source_times).isoformat() if source_times else None,
        source_kind=tag_sources.SOURCE_KIND,coverage=coverage,sources=sources,
        parameter_grid=dict(combinations=64,legacy_combinations=32,added_parameter={'mainline_top_n':[3,5]},
            selected=selected_parameters,applied=True,revised_fit_pending=not revised_ready,
            revised_entry_semantics_under_review=revised_ready),
        opening_buy_types=['分歧低吸','尾盘/低吸套利','打板','冰点后修复首板','中线好价格'],
        opening_type_coverage=dict(measured_daily='divergence dip; current-largest-mover recognition under audit',
            other_four='require dated original setup/qualified trigger; interfaces available, not claimed measured'),
        state_engine='rule29.engine.mainline_step; four startup/retreat scenarios and authorized provisional latest-fold choice; holding_evidence separate per stock',
        state_reconstruction=dict(scope='retrospective close observation only; no historical local vintage claim',
            label_rule='effective after own date close; never available for same-day intraday decisions',
            membership_rule='signal-day or prior two trading sessions only; >5-session listing expiry; strongest exact label by native ranking, otherwise amount share',
            native_strength_rule='exact name match and adjacent same-series last5 points; otherwise unknown',
            source_priority=['KPL','zt_ladder_EM_pool_THS_reasons','zt_ladder_THS_extra']),
        mainline_facts=topic_facts,limit_review_groups=group_facts,native_strength_boards=boards,
        native_strength_curves=curves,stocks=stock_facts,candidates=candidates,proposals=candidates,
        unpriced_tag_observations=unknown,
        volume_reference=volume,missing_state_inputs=missing,
        interpretation='continuous mixed-source close-label state scenarios; actual acquisition retained; provisional latest-fit state; entry setup and revised hold evidence still required',
        account_writes=False,model_calls=0,new_return_examinations=0)
    packet=clean(packet)
    output=Path(out) if out else OUT;output.mkdir(parents=True,exist_ok=True)
    for path in (output/f'{day}.json',output/'proposals.json'):archive_legacy(path)
    for name in ('candidates.csv','proposals.csv','states.csv'):
        path=output/name
        if path.exists():
            try:
                prior=pd.read_csv(path)
            except pd.errors.EmptyDataError:
                continue  # An earlier empty observation published no legacy rows.
            if 'sector_id' in prior and prior.sector_id.astype(str).str.startswith('csrc:').any():
                legacy=output/'legacy-csrc'/name;legacy.parent.mkdir(parents=True,exist_ok=True)
                if not legacy.exists():legacy.write_bytes(path.read_bytes())
    atomic_json(output/f'{day}.json',packet)
    atomic_json(output/'proposals.json',packet)
    flat=[dict(day=day,symbol=s['symbol'],name=s['name'],membership_day=s['membership_day'],
        source_kind=packet['source_kind'],tags='、'.join(s['tags']),recognized_in='、'.join(s['recognized_in_observed_tags']),
        state=s['mainline_state'],buy_type=s['buy_type'],parameter_id=s['parameter_id'],
        watch_only=s['watch_only'],eligible=s['eligible'],ready=s['ready']) for s in candidates]
    pd.DataFrame(flat).to_csv(output/'candidates.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(flat).to_csv(output/'proposals.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame([dict(day=day,sector_id=t['sector_id'],state=t['state'],scenario_consensus=t['scenario_consensus'],
        state_scenarios_computable=t['state_scenarios_computable'],watch_only=True,
        source_kind=packet['source_kind'],observed_member_count=t['observed_member_count']) for t in topic_facts]).to_csv(output/'states.csv',index=False,encoding='utf-8-sig')
    print(json.dumps(dict(day=day,path=str(output/f'{day}.json'),**{k:v for k,v in coverage.items() if k not in ('missing_tag_session_dates','contiguous_reason_days','reason_stock_rows_by_day','recent_day_providers')}),ensure_ascii=False))
    return packet


def read_packet(day,as_of,out=OUT):
    path=Path(out)/f'{day}.json'
    if not path.exists():return None
    packet=json.loads(path.read_text('utf8'))
    if packet.get('kind')!=KIND or packet.get('day')!=day:return None
    ready=max(aware(packet['available_at']),file_time(path))
    if ready>aware(as_of):return None
    packet['payload_ready_at']=packet['available_at']
    packet['available_at']=ready.isoformat()
    packet['packet_availability_basis']='max producer payload ready and actual packet file write time'
    return packet
