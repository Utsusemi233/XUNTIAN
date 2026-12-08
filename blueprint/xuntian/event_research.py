"""Source-bound event annotations consumed by the original three-way research path."""
from __future__ import annotations

from copy import deepcopy
import math

from .experience import build_research_packet
from .market import session_at, timestamp, validate_calendar
from .research import run_research


GROWTH_RULE = 'B25-reported-quarter-growth-v1'
GROWTH_FIELDS = ('revenue_yoy_pct', 'attributable_profit_yoy_pct', 'core_profit_yoy_pct')


def annotate_report_growth(fields, *, source_refs, generated_at, calendar):
    """Three reported growth signs; deliberately not an earnings-surprise model."""
    timestamp(generated_at)
    if not source_refs or any(not isinstance(x,str) or not x for x in source_refs):
        raise ValueError('report annotation requires original source references')
    if fields.get('unit') != 'CNY_thousand' or fields.get('period_kind') != 'single_quarter':
        raise ValueError('report figures must retain the single-quarter period and unit')
    for key in ('symbol','report_period','announcement_number','publication_date'):
        if not fields.get(key):raise ValueError('missing report identity: '+key)
    values=[fields.get(key) for key in GROWTH_FIELDS]
    if any(isinstance(v,bool) or not isinstance(v,(int,float)) or not math.isfinite(v) for v in values):
        raise ValueError('missing/nonfinite growth input remains unknown; no neutral fill')
    days=[d for d in validate_calendar(calendar) if d>=fields['publication_date']]
    if len(days)<10:raise ValueError('explicit calendar does not cover event expiry')
    family='issuer-report:'+fields['symbol']+':'+fields['report_period']+':'+fields['announcement_number']
    return dict(id='annotation:'+family,event_id=family,symbol=fields['symbol'],
        score=math.fsum((v>0)-(v<0) for v in values)/len(values),
        source_refs=list(source_refs),source_group_ids=[family],generated_at=generated_at,
        available_at=generated_at,rule_version=GROWTH_RULE,valid_from=generated_at,
        valid_until=session_at(days[9]).isoformat(),publication_date=fields['publication_date'],published_at=None,
        report_period=fields['report_period'],score_components=dict(zip(GROWTH_FIELDS,values)),
        score_meaning='reported-growth sign indicator; not surprise, forecast return or verified economic cause',
        conditions=['same explicitly identified issuer and single-quarter report',
                    'original figures and annotation visible by cutoff','within ten planned sessions of disclosure archive date'],
        invalidation=['corrected or superseding report','period/unit/issuer mismatch','expiry','unavailable original'],
        unknowns=['precise primary publication instant','pre-disclosure expectation','price already reflected',
                  'pure FX/hedging economic contribution'],applicable=True)


def prepare_event_signals(bundle, events, *, cutoff):
    """Enforce real clocks, expiry and event/repost-connected dedup before averaging."""
    cut=timestamp(cutoff)
    packet=build_research_packet(cutoff,bundle.get('sources',[]),bundle.get('viewpoints',[]),bundle.get('reflections',[]))
    visible={x['id']:x for kind in ('sources','viewpoints','reflections') for x in packet[kind]}
    candidates=[];excluded=[]
    for raw in events:
        event=deepcopy(raw);reason=None;refs=event.get('source_refs')
        if not isinstance(refs,list) or not refs:reason='missing_event_evidence'
        elif any(r not in visible for r in refs):reason='event_evidence_not_visible'
        elif not event.get('generated_at'):reason='event_generation_unknown'
        elif not event.get('rule_version'):reason='event_rule_unknown'
        elif not event.get('event_id') or not event.get('source_group_ids'):reason='event_origin_unknown'
        elif not event.get('valid_until'):reason='event_expiry_unknown'
        else:
            times=[event['generated_at'],*[visible[r]['available_at'] for r in refs]]
            times += [event[k] for k in ('available_at','valid_from') if event.get(k)]
            event['available_at']=max(times,key=timestamp)
            if timestamp(event['available_at'])>cut:reason='event_after_cutoff'
            elif timestamp(event['valid_until'])<cut:reason='event_expired'
            elif event.get('applicable',True) is not True:reason='event_conditions_not_applicable'
        if reason:excluded.append(dict(id=event.get('id'),symbol=event.get('symbol'),reason=reason))
        else:candidates.append(event)
    parent=list(range(len(candidates)))
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    keys={}
    for i,event in enumerate(candidates):
        # One macro event may map to several securities. Dedup only within symbol.
        for key in [('event',event['event_id']),*[('origin',x) for x in event['source_group_ids']]]:
            key=(event['symbol'],*key)
            if key in keys:parent[root(i)]=root(keys[key])
            else:keys[key]=i
    components={}
    for i,event in enumerate(candidates):components.setdefault(root(i),[]).append(event)
    accepted=[];families=[]
    for group in components.values():
        ids=[x['id'] for x in group]
        if len({(x['score'],x['rule_version'],x['valid_until']) for x in group})!=1:
            excluded.extend(dict(id=x['id'],symbol=x['symbol'],reason='conflicting_same_origin_annotations') for x in group)
            continue
        item=group[0]
        item['source_refs']=list(dict.fromkeys(r for e in group for r in e['source_refs']))
        item['source_group_ids']=list(dict.fromkeys(r for e in group for r in e['source_group_ids']))
        item['available_at']=max((e['available_at'] for e in group),key=timestamp)
        accepted.append(item)
        families.append(dict(canonical_id=item['id'],annotation_ids=ids,source_refs=item['source_refs'],
                             source_group_ids=item['source_group_ids'],vote_count=1))
        excluded.extend(dict(id=e['id'],symbol=e['symbol'],reason='duplicate_event_origin') for e in group[1:])
    return dict(events=accepted,excluded=excluded,families=families,cutoff=cutoff)


def run_event_research(bundle, snapshot, events, *, generated_at):
    prepared=prepare_event_signals(bundle,events,cutoff=snapshot['cutoff'])
    result=run_research(bundle,snapshot,prepared['events'],generated_at=generated_at)
    result['event_admission']=prepared
    return result
