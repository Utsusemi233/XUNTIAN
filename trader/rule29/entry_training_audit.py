"""Training-only event/price audit for the missing entry classes.

Reuses frozen inputs and existing candidates. No simulate(), fit, test-period
outcomes or account. Extracted annual CSVs are local research sources only.
"""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import argparse
import io
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from revised_exam import prepare
from kpl_exam import financial_panel
from rolling import parameter_grid
from engine import Parameters,volume_regime,exit_intent,crossed_limit,entry_candidates
from entry_events import trigger,sell_mapping,contract_t_plus_one_check
from observation import TZ,aware,file_time,atomic_json,clean

OUT=HERE/'daily_exam_v2/entry-audit'
INDEX=Path('E:/Xuntian-Compute/data-source-packages/baidu/archive-index.json')
TRAIN=('2021-01-01','2023-12-31')


class LocalResearchMinutes:
    def __init__(self,cutoff,*,date_range=TRAIN):
        self.cutoff=cutoff;self.date_range=date_range;self.index=json.loads(INDEX.read_text('utf8'));self.cache={}

    def read(self,symbol,day,expected):
        if not self.date_range[0]<=day<=self.date_range[1]:raise ValueError('Declared research source boundary')
        family='京市' if symbol.startswith('BJ') else '沪深'
        suffix=f'1分钟_按年汇总\\{day[:4]}_1min.zip'
        item=next((r for r in self.index if family in r['source'] and r['source'].endswith(suffix)),None)
        if item is None:return pd.DataFrame(),dict(status='missing_extracted_family')
        path=Path(item['destination'])/(symbol.lower()+'_'+day[:4]+'.csv')
        if not path.exists():return pd.DataFrame(),dict(status='missing_symbol_csv',path=str(path))
        ready=max(file_time(path),aware(item['recorded_at']))
        if ready>self.cutoff:return pd.DataFrame(),dict(status='not_available_at_cutoff',path=str(path))
        key=str(path)
        if key not in self.cache:
            body=path.read_bytes()
            table=pd.read_csv(io.BytesIO(body),usecols=['时间','代码','开盘价','收盘价','最高价','最低价','成交量','成交额'])
            self.cache[key]=(table,sha256(body).hexdigest(),table.groupby(table['时间'].str[:10],sort=False).indices)
        table,digest,positions=self.cache[key];f=table.iloc[positions.get(day,[])].copy()
        meta=dict(path=str(path),sha256=digest,available_at=ready.isoformat(),archive_mapping=item,archive_index_path=str(INDEX),
            raw_volume_unit='source native; positive-volume tests only, no quantity/capacity inference',
            scope='specific training window only; not a source-wide execution certificate')
        if f.empty:return pd.DataFrame(),dict(meta,status='empty_symbol_day')
        f=f.rename(columns={'时间':'timestamp','代码':'code','开盘价':'open','收盘价':'close','最高价':'high','最低价':'low','成交量':'volume_native','成交额':'amount_yuan'})
        f['timestamp']=pd.to_datetime(f.timestamp).dt.tz_localize(TZ)
        if not f.code.str.upper().eq(symbol).all():raise ValueError('Annual source symbol mismatch')
        f=f.drop_duplicates().sort_values('timestamp')
        if f.timestamp.duplicated().any():return pd.DataFrame(),dict(meta,status='conflicting_source_timestamps')
        prices=['open','high','low','close']
        for k in [*prices,'volume_native','amount_yuan']:f[k]=pd.to_numeric(f[k],errors='coerce')
        regular=((f.timestamp.dt.hour*60+f.timestamp.dt.minute).between(571,690)|
                 (f.timestamp.dt.hour*60+f.timestamp.dt.minute).between(781,900))
        f['input_valid']=regular&f[prices+['volume_native']].gt(0).all(axis=1)&np.isfinite(f[prices+['volume_native']]).all(axis=1)
        f['input_valid']&=f.low.le(f[['open','close']].min(axis=1))&f.high.ge(f[['open','close']].max(axis=1))
        closing=f.loc[f.timestamp.dt.strftime('%H:%M:%S').eq('15:00:00')]
        close_diff=abs(float(closing.close.iloc[-1])-float(expected['close']/expected['factor'])) if len(closing) else None
        meta['daily_raw_close_difference']=close_diff
        # Existing 2020 family evidence establishes the raw-price candidate.
        # This comparison supports this window; never rescale by a close ratio.
        if close_diff is None or not np.isfinite(close_diff) or close_diff>.010001:
            return pd.DataFrame(),dict(meta,status='raw_price_basis_unresolved; no ratio repair')
        meta['daily_OHLC_differences']={k:float((f[k].iloc[0] if k=='open' else f[k].iloc[-1] if k=='close' else f[k].max() if k=='high' else f[k].min())-expected[k]/expected['factor']) for k in prices}
        f['interval_minutes']=1;f['bar_start']=f.timestamp-pd.Timedelta(minutes=1)
        f['can_match']=f.input_valid;f['volume_shares']=f.volume_native*100
        f['source_id']='extracted_year_csv';f['source_file']=str(path);f['observed_at']=ready.isoformat()
        f['bounded_estimate']=False;f['source_price_basis']='annual_CSV_raw_yuan_supported_for_this_window'
        meta.update(status='research_raw_price_window',original_interval_minutes=1,
            timestamp_basis='original labels retained; right-end interpretation inherited from fixed source-family comparison',
            execution_qualified=False)
        return f,meta


def scoring_frame(native,legacy,side):
    """Reuse the existing adverse convention; genuine native path stays separate."""
    from trader.data.sources.local_minutes.scoring_view import _aggregate
    interval=int(legacy.get('interval_minutes',1)) if len(legacy['frame']) else 1
    candidate=_aggregate(native,interval)
    candidate=candidate.loc[candidate.input_valid].copy()
    old=legacy['frame'];groups=[]
    if len(candidate):groups.append(candidate)
    if len(old):groups.append(old.loc[old.can_match].assign(input_valid=True))
    rows=[]
    if not groups:return pd.DataFrame()
    for stamp,g in pd.concat(groups,ignore_index=True).groupby('timestamp'):
        choice=g[['open','high','low','close']].max() if side=='buy' else g[['open','high','low','close']].min()
        rows.append(dict(timestamp=stamp,bar_start=stamp-pd.Timedelta(minutes=interval),interval_minutes=interval,
            **choice.to_dict(),volume_native=float(g.get('volume_shares',g.get('volume_native')).min()),
            can_match=True,side=side,source_count=len(g),execution_qualified=False))
    return pd.DataFrame(rows)


def raw_event_frame(packet):
    """Use a genuine raw path at its native resolution, never a price bound."""
    names=[name for name in packet['source_frames'] if name in ('training_annual_csv','year_csv_sample','jq_checked')]
    names += [name for name in packet['source_frames'] if name.startswith('baostock_5m_')]
    names += [name for name in packet['source_frames'] if name=='cross_2026_raw']
    if not names:return pd.DataFrame(),None
    name=names[0];native=packet['source_frames'][name].copy()
    if 'volume_native' not in native:native['volume_native']=native.volume_shares
    if 'bar_start' not in native:native['bar_start']=native.timestamp-pd.to_timedelta(native.interval_minutes,unit='min')
    return native,name


def fallback_metadata(native,name,packet,failed):
    """Keep a successful native identity separate from the failed annual read."""
    if native.empty:return dict(failed,fallback_source=name)
    paths=sorted(set(native.source_file.astype(str)))
    selected=[]
    for item in packet['sources']:
        identity=item.get('source_file')
        if item.get('source_archive') and item.get('source_member'):
            identity=item['source_archive']+'!'+item['source_member']
        if identity in paths:selected.append(item)
    clocks=[pd.Timestamp(x) for x in native.observed_at.dropna().unique()]
    acquired=[s.get('extracted_at') or s.get('observed_at') for s in selected]
    validated=[s.get('validated_at') for s in selected if s.get('validated_at')]
    digest=None
    if len(selected)==1:
        source=selected[0];digest=source.get('member_sha256') or source.get('sha256')
        if not digest:
            digest=next((s.get('sha256') for s in source.get('source_identity',[]) if s.get('source_file') in paths),None)
    source=selected[0] if len(selected)==1 else {}
    return dict(status='research_comparable_native_fallback',fallback_source=name,path=';'.join(paths),sha256=digest,
        available_at=max(clocks).isoformat() if clocks else None,
        acquired_at=max((pd.Timestamp(x) for x in acquired if x),default=None).isoformat() if any(acquired) else None,
        validated_at=max((pd.Timestamp(x) for x in validated),default=None).isoformat() if validated else None,
        source_archive=source.get('source_archive'),source_member=source.get('source_member'),
        cache_path=source.get('member_path'),native_status=source.get('status'),
        annual_source_diagnostic=json.dumps(clean(failed),ensure_ascii=False,sort_keys=True),
        daily_raw_close_difference=source.get('daily_OHLC_differences',{}).get('close'),
        execution_qualified=False)


def enumerate_plans(b,reference,*,include_unreachable=False,observations=None,date_range=TRAIN,pair=0):
    days=b['days'];dates={d:t for t,d in enumerate(days)};names={s:j for j,s in enumerate(b['symbols'])};D=b['data']
    finance=financial_panel(days,b['symbols'])
    observations=pd.read_csv(HERE/'daily_exam_v2/candidate-diagnosis-2021-2023.csv') if observations is None else observations
    observations=observations.loc[observations.pair.eq(pair)&observations.recognition_role.eq('current_largest_mover')&observations.current_member].copy()
    observations=observations.sort_values(['day','symbol','tag']).drop_duplicates(['day','symbol'])
    all_plans=[];counts=Counter()
    for r in observations.itertuples():
        s=dates[r.day];d=s+1
        if d>=len(days) or not date_range[0]<=days[d]<=date_range[1]:continue
        if r.mainline_state not in ('启动','主升'):continue
        counts['board_prior_state_plan_rows']+=1
        regime=volume_regime({'turnover_ratio60':b['volume_ratio'][s]},reference)
        eligible=bool(r.financial_pass and r.first_fail!='fixed_existing_exclusion' and regime not in (None,'地量') and r.listing_age_sessions<=2)
        j=names[r.symbol]
        touched=bool(np.isfinite(D['high'][d,j]) and D['upper'][d,j]>0 and D['high'][d,j]>=D['upper'][d,j]-abs(D['factor'][d,j])*.0051)
        counts['board_eligible_prior_close_plans']+=eligible
        counts['board_daily_touch_screen']+=touched
        if touched or include_unreachable:
            all_plans.append(dict(card_id='board_relay',symbol=r.symbol,signal_day=r.day,entry_day=days[d],tag=r.tag,
                active_after=days[d]+'T09:15:00+08:00',eligible_signal_close_plan=eligible,
                signal_mainline_state=r.mainline_state,signal_volume_regime=regime,financial_pass=bool(r.financial_pass),
                listing_age_at_signal=int(r.listing_age_sessions),volume_scope='prior-close plan assumption; not unseen entry-day full turnover',
                source_cohort='cached training observations; no N filter; daily high only screens possible events after plan enumeration'))
    # Identify the stock before its two closing floors, not after observing a rebound.
    known={(r.day,r.symbol):r for r in observations.itertuples() if r.listing_age_sessions==0}
    close=D['close'];lower=D['lower'];factor=D['factor']
    down=np.isfinite(close)&(close>0)&(lower>0)&(np.abs(close-lower)<=np.abs(factor)*.0051)
    for d,day in enumerate(days):
        if d<3 or not date_range[0]<=day<=date_range[1]:continue
        s=d-1;before=d-3
        for j in np.flatnonzero(down[s]&down[s-1]):
            symbol=b['symbols'][j];r=known.get((days[before],symbol))
            if r is None:continue
            counts['arbitrage_preidentified_two_floor_plan_rows']+=1
            regime=volume_regime({'turnover_ratio60':b['volume_ratio'][s]},reference)
            financial_ok=bool(finance[s,j]==1)
            eligible=bool(financial_ok and r.first_fail!='fixed_existing_exclusion' and regime not in (None,'地量'))
            counts['arbitrage_eligible_prior_close_plans']+=eligible
            possible=bool(D['lower'][d,j]>0 and D['low'][d,j]<=D['lower'][d,j]+abs(factor[d,j])*.0051 and D['high'][d,j]>D['lower'][d,j]+abs(factor[d,j])*.0051)
            counts['arbitrage_daily_floor_and_leave_screen']+=possible
            if possible or include_unreachable:
                all_plans.append(dict(card_id='floor_rebound_arbitrage',symbol=symbol,signal_day=days[s],entry_day=day,tag=r.tag,
                    active_after=day+'T09:15:00+08:00',eligible_signal_close_plan=eligible,financial_pass=financial_ok,
                    signal_volume_regime=regime,identity_known_on=days[before],listing_age_at_signal=2,
                    consecutive_floor_scope='two already completed floors, literal minimum for consecutive; no fitted count',
                    source_cohort='core identified before floors; daily range is only a possible-event screen'))
    return sorted(all_plans,key=lambda p:(p['entry_day'],p['symbol'],p['card_id'])),dict(counts)


def run(source_audit=False,out=OUT):
    root=Path(out);root.mkdir(parents=True,exist_ok=True);cutoff=datetime.now(TZ)
    grid,digest=parameter_grid(HERE/'grid.json');p=Parameters(**{k:v for k,v in grid[0].items() if k!='parameter_id'})
    b=prepare(frozen_diagnosis=True)
    if source_audit and (root/'plan-summary.json').exists() and (root/'training-plans.csv').exists():
        summary=json.loads((root/'plan-summary.json').read_text('utf8'))
        plans=pd.read_csv(root/'training-plans.csv').to_dict('records')
    else:
        plans,counts=enumerate_plans(b,p)
        pd.DataFrame(plans).to_csv(root/'training-plans.csv',index=False,encoding='utf-8-sig')
        summary=dict(scope='2021-2023 source/trigger audit only',counts=counts,plans_with_possible_daily_event=len(plans),
            parameters=asdict(p),parameter_reference='original grid first row, declared before data inspection; not selected by return',
            grid_combinations=len(grid),grid_sha256=digest,parameter_fits=0,account_runs=0,test_outcomes_used=0,model_calls=0)
        atomic_json(root/'plan-summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    if not source_audit:return summary
    sys.path.insert(0,str(HERE.parents[1]))
    from trader.data.sources.local_minutes.scoring_view import read_scoring_window
    reader=LocalResearchMinutes(cutoff);dates={d:t for t,d in enumerate(b['days'])};names={s:j for j,s in enumerate(b['symbols'])}
    observed=[];success=Counter();attempted=Counter()
    for plan in plans:
        if not plan['eligible_signal_close_plan']:continue
        key=(plan['card_id'],plan['entry_day'][:4])
        if success[key]>=3 or attempted[key]>=30:continue
        attempted[key]+=1;t=dates[plan['entry_day']];j=names[plan['symbol']]
        expected={k:float(b['data'][k][t,j]) for k in ('open','high','low','close','factor','upper','lower')}
        native,meta=reader.read(plan['symbol'],plan['entry_day'],expected)
        legacy=read_scoring_window(plan['symbol'],plan['entry_day'],plan['entry_day'],side='buy',as_of=cutoff,
            decision_at=plan['active_after'])
        if native.empty:
            native,name=raw_event_frame(legacy)
            meta=dict(annual_source_gap=meta,source_id=name,source_files=sorted(set(native.source_file)) if len(native) else [],
                scope='genuine raw fallback; native resolution retained')
        if len(legacy['frame']):
            scores=legacy['frame'].copy();scores['volume_native']=scores.volume_shares
        else:scores=scoring_frame(native,legacy,'buy') if len(native) else pd.DataFrame()
        event=trigger(plan,native,scores,expected['upper']/expected['factor'],expected['lower']/expected['factor'])
        event.update(plan=plan,native_source=meta,existing_scoring_sources=legacy.get('sources'),existing_scoring_gaps=legacy.get('gaps'),
            sell_mapping=sell_mapping(event,p),t_plus_one_contract=contract_t_plus_one_check(event,p))
        observed.append(event)
        if event['first_cross_at']:success[key]+=1
        print(f"{plan['card_id']} {plan['entry_day']} {plan['symbol']}: {event['status']}",flush=True)
        atomic_json(root/'source-events.json',dict(available_at=datetime.now(TZ).isoformat(),summary=summary,events=clean(observed),
            price_cross_cases_by_type_year={str(k):v for k,v in success.items()},attempted_by_type_year={str(k):v for k,v in attempted.items()},
            status='source_audit_in_progress',account_runs=0,model_calls=0))
    result=dict(available_at=datetime.now(TZ).isoformat(),summary=summary,events=clean(observed),
        price_cross_cases_by_type_year={str(k):v for k,v in success.items()},attempted_by_type_year={str(k):v for k,v in attempted.items()},
        status='source_audit_completed',account_runs=0,model_calls=0,
        source_scope='specific annual-CSV training windows; not live execution certificates or a full five-type exam')
    atomic_json(root/'source-events.json',result)
    return result


def audit_exits(out=OUT,*,entries=None,result_name='exit-events.json'):
    """Map actual entry observations to their own T+1 exit clock, not a book."""
    root=Path(out);original=json.loads((root/'source-events.json').read_text('utf8'))
    if entries is None:entries=[e for e in original['events'] if e.get('first_cross_at')]
    p=Parameters(**original['summary']['parameters']);b=prepare(frozen_diagnosis=True)
    cutoff=datetime.now(TZ);reader=LocalResearchMinutes(cutoff);days=b['days'];dates={d:t for t,d in enumerate(days)}
    names={s:j for j,s in enumerate(b['symbols'])};D=b['data'];results=[]
    sys.path.insert(0,str(HERE.parents[1]))
    from trader.data.sources.local_minutes.scoring_view import read_scoring_window
    for entry in entries:
        buy=dates[entry['entry_day']];j=names[entry['symbol']];kind=entry['card_id'];signal=None;limit=None;cause=None
        promoted=[];event={}
        if kind=='board_relay':
            broken=None
            for t in range(buy,len(days)):
                if days[t]>TRAIN[1]:break
                up=bool(abs(D['close'][t,j]-D['upper'][t,j])<=abs(D['factor'][t,j])*.0051)
                if not up:broken=t;break
                promoted.append(days[t])
            if broken is None or broken+1>=len(days) or days[broken+1]>TRAIN[1]:
                results.append(dict(entry=entry['symbol'],entry_day=entry['entry_day'],status='promotion_or_break_outcome_not_mature_in_training'));continue
            sell=broken+1;day=days[sell];signal=pd.Timestamp(day+'T09:15:00+08:00')
            limit=round(float(D['close'][broken,j]/D['factor'][sell,j]),2)
            event=dict(broken_board=True);cause='closed_session_break_known_before_next_sell_session'
        else:
            sell=buy+1
            if sell>=len(days) or days[sell]>TRAIN[1]:
                results.append(dict(entry=entry['symbol'],entry_day=entry['entry_day'],status='next_session_outside_training'));continue
            day=days[sell]
        expected={k:float(D[k][sell,j]) for k in ('open','high','low','close','factor','upper','lower')}
        native,meta=reader.read(entry['symbol'],day,expected)
        fallback=None
        if native.empty:
            fallback=read_scoring_window(entry['symbol'],day,day,side='sell',as_of=cutoff,decision_at=signal)
            native,name=raw_event_frame(fallback)
            meta=dict(annual_source_gap=meta,source_id=name,source_files=sorted(set(native.source_file)) if len(native) else [],
                scope='genuine raw fallback; native resolution retained')
        if native.empty:
            results.append(dict(symbol=entry['symbol'],entry_day=entry['entry_day'],exit_day=day,status='missing_exit_source',source=meta,
                existing_scoring_sources=fallback['sources'],existing_scoring_gaps=fallback['gaps']));continue
        if kind=='floor_rebound_arbitrage':
            reference=round(float(entry['reference_raw']*D['factor'][buy,j]/D['factor'][sell,j]),2)
            deadline=pd.Timestamp(day+'T'+p.arbitrage_deadline+':00+08:00')
            rise=native.loc[native.input_valid&native['close'].gt(reference+.0051)&native.timestamp.le(deadline)].sort_values('timestamp')
            if len(rise):
                quote=rise.iloc[0];signal=quote.timestamp;limit=round(float(quote['close']),2)
                event=dict(morning_rise=True);cause='first_completed_morning_quote_above_gross_entry_reference'
            else:
                signal=deadline;limit=reference;event=dict(morning_rise=False,breakeven_limit=reference)
                cause='approved_morning_deadline_gross_price_reference_attempt; net_cost_basis_not_assessed'
        position=dict(buy_type=entry['buy_type'],entry_day=entry['entry_day'],quantity=100,sellable_quantity=100)
        contract_event=dict(day=day,timestamp=signal.isoformat(),holding_session=sell-buy,exit_limit=limit,**event)
        intent=exit_intent(position,contract_event,p)
        legacy=fallback if fallback is not None else read_scoring_window(entry['symbol'],day,day,side='sell',as_of=cutoff,decision_at=signal)
        scores=scoring_frame(native,legacy,'sell');matched=None;lower=expected['lower']/expected['factor']
        if len(scores) and intent['status']=='sell_proposal':
            for r in scores.loc[scores.bar_start.ge(signal)].itertuples():
                sealed=abs(r.low-lower)<=.0051 and abs(r.high-lower)<=.0051
                if crossed_limit('sell',limit,r.low,r.high,.01,sealed=sealed):matched=r;break
        results.append(dict(symbol=entry['symbol'],card_id=kind,buy_type=entry['buy_type'],entry_day=entry['entry_day'],entry_observation_at=entry['first_cross_at'],
            exit_day=day,exit_signal_at=signal.isoformat(),exit_cause=cause,exit_reference_raw=limit,
            exit_first_cross_at=matched.timestamp.isoformat() if matched else None,exit_first_cross_bar_start=matched.bar_start.isoformat() if matched else None,
            intent=intent,promotion_closed_sessions=promoted,source=meta,existing_scoring_sources=legacy['sources'],
            same_day_sell=False,unit_inventory_only=True,actual_account_quantity_unknown=True,
            net_return_not_computed=True,execution_qualified=False,status='T_plus_one_exit_price_cross_observed' if matched else 'T_plus_one_exit_limit_not_crossed'))
        print(f"exit {entry['symbol']} {entry['entry_day']} -> {day}: {results[-1]['status']}",flush=True)
    result=dict(available_at=datetime.now(TZ).isoformat(),scope='training entry/exit source observations and unit-inventory contract checks, not attributed trades',
        results=clean(results),entry_observations=len(entries),exit_price_cross_observations=sum(bool(r.get('exit_first_cross_at')) for r in results),
        auction_branch='not measured; genuine auction data/dated expectation absent',
        net_breakeven_branch='requires account cost basis; gross price reference is explicitly separate',
        account_runs=0,parameter_fits=0,test_outcomes_used=0,model_calls=0)
    atomic_json(root/result_name,result)
    return result


def project_existing_observations(out=OUT,*,source_name='source-events.json',result_name='candidate-consumer-projection.json'):
    """Exercise the actual candidate/bridge consumers without replaying prices."""
    root=Path(out);data=json.loads((root/source_name).read_text('utf8'))
    p=Parameters(**data['summary']['parameters']);b=prepare(frozen_diagnosis=True)
    dates={d:t for t,d in enumerate(b['days'])};topics={s:k for k,s in enumerate(b['topics'])}
    state_names=['观察','启动','主升','分歧','退潮']
    sys.path.insert(0,str(HERE.parents[1]))
    from trader.rule29.bridge import trader_candidates
    rows=[]
    for event in data['events']:
        plan=event['plan'];t=dates[plan['signal_day']];k=topics[plan['tag']]
        state=state_names[int(b['revision_state'][0,t,k])]
        leader=dict(symbol=event['symbol'],sector_id='observed-tag:'+plan['tag'],mainline_state=state,
            candidate_status='eligible' if plan['eligible_signal_close_plan'] else 'watch',missing=[])
        evidence=f"{event['card_id']}; genuine source trigger {event.get('trigger_at')}; {event['native_source'].get('path')}; historical training observation only"
        setup=dict(buy_type=event['buy_type'],trigger_met=event['trigger_at'] is not None,
            entry_limit=event['reference_raw'],source_evidence=evidence,
            board_trigger_observed=event['trigger_at'] is not None,pooling=False)
        candidate=entry_candidates([leader],{'turnover_ratio60':float(b['volume_ratio'][t])},
            {event['symbol']:setup},p)[0]
        candidate['parameter_id']='audit-original-p00'
        bridge=trader_candidates([candidate],p,selected_parameter_id='audit-original-p00',mode='observe')
        rows.append(dict(symbol=event['symbol'],card_id=event['card_id'],entry_day=event['entry_day'],
            plan_signal_day=plan['signal_day'],native_trigger_at=event['trigger_at'],later_price_cross_at=event['first_cross_at'],
            rule_setup_ready=candidate['ready'],missing=candidate['missing'],candidate=candidate,bridge_observation=bridge,
            actual_account_or_trade_created=False,source_execution_qualified=False))
    result=dict(available_at=datetime.now(TZ).isoformat(),source=str(root/source_name),
        rows=clean(rows),canonical_setups_ready=sum(r['rule_setup_ready'] for r in rows),
        bridge_rows=sum(len(r['bridge_observation']) for r in rows),
        all_bridge_rows_watch_only=all(x['watch_only'] for r in rows for x in r['bridge_observation']),
        mode='observe only; historical conditions are not live orders',account_runs=0,parameter_fits=0,model_calls=0)
    atomic_json(root/result_name,result)
    print(json.dumps({k:v for k,v in result.items() if k!='rows'},ensure_ascii=False),flush=True)
    return result


def recheck_source_update(out=OUT):
    """Consume delivered coverage; reprice only changed saved windows."""
    root=Path(out);base=json.loads((root/'source-events.json').read_text('utf8'))
    delivery=HERE.parent/'data/sources/local_minutes/training-coverage-2021-2023'
    coverage=json.loads((delivery/'coverage.json').read_text('utf8'))
    verification=json.loads((delivery/'consumer-verification.json').read_text('utf8'))
    windows={(r['symbol'],r['day']):r for r in coverage['windows']}
    checks={(r['symbol'],r['day']):r for r in verification['windows']}
    plans=pd.read_csv(root/'training-plans.csv')
    current={(r['card_id'],r['symbol'],r['entry_day']):r for r in plans.to_dict('records')}
    old_exits=json.loads((root/'exit-events.json').read_text('utf8'))['results']
    exit_keys={(r.get('symbol'),r.get('exit_day')) for r in old_exits}
    if exit_keys.intersection(windows):raise ValueError('New coverage affects an original exit window; inspect that delta before reuse')
    cutoff=datetime.now(TZ);p=Parameters(**base['summary']['parameters'])
    b=prepare(frozen_diagnosis=True);dates={d:t for t,d in enumerate(b['days'])};names={s:j for j,s in enumerate(b['symbols'])}
    sys.path.insert(0,str(HERE.parents[1]))
    from trader.data.sources.local_minutes.scoring_view import read_scoring_window
    events=[];changes=[];fresh_exits=[];reused_exits=[];rechecked=0
    fields=('status','trigger_at','reference_raw','first_cross_at','scoring_interval_minutes')
    for old in base['events']:
        key=(old['symbol'],old['entry_day']);plan=current[old['card_id'],*key]
        if not plan['eligible_signal_close_plan']:raise ValueError('Saved observation lost current plan eligibility')
        window=windows[key];check=checks[key];annual=window['annual']
        same_native=annual.get('sha256')==old['native_source'].get('sha256') and annual.get('sha256') is not None
        affected=not same_native or check['source_disagreement_rows']>0 or check['interval_minutes']!=1
        if not affected:
            event=old;method='reuse_original; same annual SHA, no new comparable price disagreement'
        else:
            rechecked+=1
            packet=read_scoring_window(key[0],key[1],key[1],side='buy',as_of=cutoff,decision_at=plan['active_after'])
            # Native raw paths establish events; bounded JQ/composite never do.
            native,native_name=raw_event_frame(packet)
            scores=packet['frame'].copy()
            if len(scores):scores['volume_native']=scores.volume_shares
            t=dates[key[1]];j=names[key[0]];factor=b['data']['factor'][t,j]
            event=trigger(plan,native,scores,b['data']['upper'][t,j]/factor,b['data']['lower'][t,j]/factor)
            native_meta=annual if same_native else dict(source_id=native_name,
                source_files=sorted(set(native.source_file)) if len(native) else [],scope='genuine raw source_frames only; native 5m stays 5m')
            event.update(plan=plan,native_source=native_meta,existing_scoring_sources=packet['sources'],existing_scoring_gaps=packet['gaps'],
                current_scoring_coverage=packet['coverage'],sell_mapping=sell_mapping(event,p),t_plus_one_contract=contract_t_plus_one_check(event,p))
            method='rechecked_native_event_and_current_adverse_scores; original observation preserved'
            changes.append(dict(symbol=key[0],day=key[1],before={k:old.get(k) for k in fields},after={k:event.get(k) for k in fields},
                outcome_changed=any(old.get(k)!=event.get(k) for k in fields),new_primary_sources=check['primary_source_rows']))
        event=dict(event,source_update_method=method);events.append(event)
        print(f"source delta {key[0]} {key[1]}: {method}; {event['status']}",flush=True)
        if not event.get('first_cross_at'):continue
        if old.get('first_cross_at') and old['reference_raw']==event['reference_raw']:
            previous=next(r for r in old_exits if r.get('symbol')==key[0] and r['entry_day']==key[1])
            reused_exits.append(dict(previous,current_entry_observation_at=event['first_cross_at'],
                source_update_method='reuse_original_exit; same entry reference/session and no added exit-date source'))
        else:fresh_exits.append(event)
    added=audit_exits(root,entries=fresh_exits,result_name='source-update-selected-exits.json')['results'] if fresh_exits else []
    exits=reused_exits+added
    result=dict(available_at=datetime.now(TZ).isoformat(),status='completed_source_update_only',summary=base['current_plan_summary'],
        delivery_summary=verification['summary'],delivery_verification_sha256=sha256((delivery/'consumer-verification.json').read_bytes()).hexdigest(),
        current_requested_eligible_stock_days=int(plans.eligible_signal_close_plan.sum()),
        original_observations_preserved=True,events=clean(events),affected_window_checks=changes,
        original_windows_reused=len(events)-rechecked,source_changed_windows_rechecked=rechecked,
        outcomes_changed=sum(c['outcome_changed'] for c in changes),current_entry_price_crosses=sum(bool(e.get('first_cross_at')) for e in events),
        exit_results=clean(exits),original_exit_windows_reused=len(reused_exits),new_exit_windows_checked=len(added),
        current_exit_price_crosses=sum(bool(e.get('exit_first_cross_at')) for e in exits),
        account_runs=0,parameter_fits=0,model_calls=0,test_outcomes_used=0,execution_certificates_issued=0)
    atomic_json(root/'source-update.json',result)
    if any(a.get('trigger_at')!=b.get('trigger_at') for a,b in zip(base['events'],events)):
        project_existing_observations(root,source_name='source-update.json',result_name='source-update-consumer-projection.json')
    print(json.dumps({k:v for k,v in result.items() if k not in ('events','exit_results','affected_window_checks','summary','delivery_summary')},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--sources',action='store_true');parser.add_argument('--exits',action='store_true');parser.add_argument('--project',action='store_true');parser.add_argument('--source-update',action='store_true');args=parser.parse_args()
    if args.source_update:recheck_source_update()
    elif args.exits:audit_exits()
    elif args.project:project_existing_observations()
    else:run(args.sources)
