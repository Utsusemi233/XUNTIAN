"""Incremental, post-hoc market observations for the existing J learning producer.

No network, model, original-intent hit decision, training or trading action.
"""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter,defaultdict
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parents[5]))
    __package__='workspace.trader.data.sources.local_minutes'

import pandas as pd

from .catalog import TZ
from .daily_history import DailyHistory
from .forecast_paths import OUT,BRAIN,identities,literal_securities,read_forecast_path

ROOT=OUT.parent/'followups'
VERSION='j-market-followup-v5'
MAPPING_POLICY='declared-target-attribution-v2'
INPUT_FIELDS=('id','speaker','published_at','target','claim','horizon','source_ids','original_messages','origin_file','origin_sha256',
    'interpretation','interpretation_correction','interpretation_history','available_at','securities','market_objects','how','buy_type','tone')


def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False)
def digest(value):return sha256(canonical(value).encode()).hexdigest()
def jsonl(path):
    return [json.loads(s) for s in Path(path).read_text('utf8').splitlines() if s.strip()] if Path(path).exists() else []


def declared_board_term(record,term,known_terms=()):
    """A board word must name a target, not sit inside a company's name."""
    target=str(record.get('target') or '')
    separators=' \t\r\n/／、,，;；:：（）()[]【】'
    for match in re.finditer(re.escape(term),target,re.IGNORECASE):
        before,after=target[:match.start()],target[match.end():]
        left=not before or before[-1] in separators
        if before.endswith(('与','及','和')):
            prior=before[:-1].strip()
            # A conjunction joins already named targets; the final “和” in a
            # company name such as 中和半导体 is not a target boundary.
            prior_term=re.split('[与及和]',prior)[-1]
            left=bool(prior and (prior[-1] in ')）]】' or prior_term in known_terms))
        right=not after or after[0] in separators or after.startswith(('板块','题材','概念','行业','方向','与','及','和'))
        if left and right:return True
    return False


def stock_literal_occurs(text,literal):
    # A known longer instrument name does not mention the embedded stock alias.
    return literal in text.replace('纳斯达克','')


def object_mapping(value):
    headers=lambda rows:[{k:v for k,v in o.items() if k not in ('sessions','next_three_sessions')} for o in rows]
    result=dict(objects=headers(value.get('objects',[])),gaps=value.get('object_gaps',[]))
    if value.get('background_observations'):
        result['background_observations']=headers(value['background_observations'])
    return result


def load_candidates(candidate_rows=None):
    if candidate_rows is not None:return list(candidate_rows)
    records=jsonl(OUT/'resolved-candidates.jsonl')
    seen={tuple(sorted(r.get('source_ids',[]))) for r in records}
    aliases,codes=identities()
    # Future 20:20 outputs already contain quoted original messages and full
    # clocks. Copy them; never ask another model or infer a clock from a filename.
    for path in sorted((BRAIN/'labels').glob('*.json')):
        label=json.loads(path.read_text('utf8'));live=label.get('daily_learning')
        if not live:continue
        native={s:r for r in live.get('source',{}).get('items',[]) for s in r['source_ids']}
        for item in label.get('可检验预判',[])+label.get('未定期判断',[]):
            ids=item.get('source_ids',[]);key=tuple(sorted(ids))
            if not ids or key in seen:continue
            messages=list({id(native[s]):native[s] for s in ids if s in native}.values())
            if not messages or any(s not in native for s in ids):continue
            published=max(pd.Timestamp(r['published_at']) for r in messages)
            if published.tzinfo is None:raise ValueError('Original message clock requires timezone')
            row=dict(id='J-live-'+digest(key)[:20],speaker='J',published_at=published.tz_convert(TZ).isoformat(),
                original_messages=[dict(published_at=r['published_at'],text=r['text'],source_ids=r['source_ids']) for r in messages],
                source_ids=ids,target=item.get('target'),claim=item.get('claim'),horizon=item.get('horizon'),tone=item.get('tone'),
                how=item.get('how'),available_at=item.get('interpretation_available_at'),origin_file=str(path),
                source_status='complete',outcome=None)
            row['securities']=literal_securities(' / '.join(m['text'] for m in row['original_messages']),aliases,codes)
            records.append(row);seen.add(key)
    return records


class Followups:
    def __init__(self,history):
        self.history=history
        self.aliases=json.loads((BRAIN/'data/concepts/j_aliases.json').read_text('utf8'))
        self.names={}
        for code,names in history.board_names.items():
            for name in names:
                self.names.setdefault(name,set()).add(code)
                if name.endswith('概念') and len(name)>3:
                    self.names.setdefault(name[:-2],set()).add(code)
        self.board_terms=set(self.names)|set(self.aliases)

    def security_target_supported(self,record,security):
        """Consume a mention's role; target text alone cannot supply identity."""
        symbol=security['symbol']
        if any(o.get('id')==symbol and o.get('mapping_evidence') for o in record.get('market_objects') or []):
            return True
        correction=record.get('interpretation_correction') or {}
        if (security.get('role')=='explicit_reply_target_corrected_by_J' and
            correction.get('symbol')==symbol and correction.get('reply_evidence')):
            return True
        target=str(record.get('target') or '')
        text=' / '.join(m.get('text','') for m in record.get('original_messages') or [])
        if re.search(r'(?:据|根据).*(?:推断|推测)',target):return False
        code=symbol[2:]
        code_pattern=r'(?<!\d)'+re.escape(code)+r'(?!\d)'
        if re.search(code_pattern,target) and re.search(code_pattern,text):return True
        for literal in security.get('literals') or []:
            if len(literal)<2 or not stock_literal_occurs(target,literal) or not stock_literal_occurs(text,literal):continue
            if literal in self.board_terms and declared_board_term(record,literal,self.board_terms):
                continue  # A sector label is not evidence for a same-name stock.
            return True
        return False

    def classify_objects(self,record):
        text=' / '.join(m.get('text','') for m in (record.get('original_messages') or []))
        objects={};background={}
        gaps=[]
        for security in record.get('securities') or []:
            symbol=security['symbol']
            literals=security.get('literals') or []
            if any(literal in text for literal in literals) and not any(stock_literal_occurs(text,literal) for literal in literals) and not re.search(r'(?<!\d)'+re.escape(symbol[2:])+r'(?!\d)',text):
                gaps.append(dict(status='stock_alias_is_only_part_of_another_instrument_name',symbol=symbol,literals=literals))
                continue
            item=dict(id=symbol,kind=self.history.kind(symbol),mapping=security)
            if self.security_target_supported(record,security):objects[symbol]=item
            else:
                background[symbol]=dict(item,observation_role='background_literal_mention_not_forecast_target')
                gaps.append(dict(status='security_mention_not_supported_as_forecast_target',symbol=symbol,
                    declared_target=record.get('target'),source_role=security.get('role'),literals=security.get('literals',[])))
        # A producer may pass a separately confirmed historical index identity.
        # Its evidence remains explicit and no constituents are reconstructed.
        for item in record.get('market_objects') or []:
            if item.get('id') and item.get('mapping_evidence'):
                objects[item['id']]=dict(item,kind=self.history.kind(item['id']),mapping=dict(basis='producer_confirmed',evidence=item['mapping_evidence']))
                background.pop(item['id'],None)
        found=set()
        for name,codes in self.names.items():
            if len(name)<2 or name not in text:continue
            if len(self.aliases.get(name,{}).get('boards',[]))>1:continue
            if name in ('黄金','特斯拉','中芯','北交所') and not any(full in text for code in codes for full in self.history.board_names[code]):
                gaps.append(dict(term=name,status='shorthand_does_not_establish_concept_index_object',candidate_indices=sorted(codes)))
                continue
            if name=='历史新高' and not re.search('历史新高(?:概念|板块|题材)',text):
                gaps.append(dict(term=name,status='price_description_not_an_identified_sector'))
                continue
            if len(codes)==1:
                code=next(iter(codes));found.add(name)
                if not declared_board_term(record,name,self.board_terms):
                    gaps.append(dict(term=name,status='board_mention_not_declared_forecast_target',
                        declared_target=record.get('target'),candidate_indices=[code]))
                    continue
                objects[code]=dict(id=code,kind='board_index',mapping=dict(basis='literal_native_board_index_name',literal=name,
                    source=str(BRAIN/'data/concepts/history.parquet'),uses_current_constituents=False,
                    semantic_forecast_target_confirmed=False))
        for term,mapping in self.aliases.items():
            if len(term)<2 or term not in text or term in found:continue
            boards=mapping.get('boards',[])
            if len(boards)==1 and '近似' not in mapping.get('interpretation',''):
                code=boards[0]['板块代码']
                if code in self.history.board_names:
                    if not declared_board_term(record,term,self.board_terms):
                        gaps.append(dict(term=term,status='board_mention_not_declared_forecast_target',
                            declared_target=record.get('target'),candidate_indices=[code]))
                        continue
                    objects.setdefault(code,dict(id=code,kind='board_index',mapping=dict(basis='existing_one_to_one_J_alias',literal=term,
                        source=str(BRAIN/'data/concepts/j_aliases.json'),native_name=boards[0]['板块名称'],
                        uses_current_constituents=False,semantic_forecast_target_confirmed=False)))
            elif boards:gaps.append(dict(term=term,status='ambiguous_or_proxy_board_mapping',candidates=boards))
        # Common board shorthand is not a stock symbol; no 300024 fallback.
        if not objects:gaps.append(dict(status='no_reliably_identified_market_object'))
        return list(objects.values()),list(background.values()),gaps

    def objects(self,record):
        objects,_,gaps=self.classify_objects(record)
        return objects,gaps

    def sessions(self,published):
        day=published.date().isoformat();i=bisect_right(self.history.calendar,day)
        return [day if day in self.history.calendar else None,*self.history.calendar[i:i+3]]

    def intraday(self,record,day):
        if day!=record['published_at'][:10]:return []
        try:items=read_forecast_path(record['id'])
        except KeyError:return []
        rows=[]
        for item in items:
            if item['candidate'].get('day')!=day:continue
            for view in item['paths']:
                f=view['frame']
                f=f.loc[f.bar_start.ge(pd.Timestamp(record['published_at']))]
                if f.empty:continue
                rows.append(dict(symbol=item['candidate']['symbol'],native_interval_minutes=view['metadata']['interval_minutes'],
                    high=float(f.high.max()),low=float(f.low.min()),last_observed_close=float(f.close.iloc[-1]),bars=len(f),
                    first=f.timestamp.min().isoformat(),last=f.timestamp.max().isoformat(),
                    source=view['metadata'],full_post_message_extrema_proven=False,
                    post_message_lower_bound=record['published_at'],
                    scope='Only existing full source bars beginning after the utterance; straddling first bar excluded'))
        return rows

    def observe(self,record,closed_through,previous=None):
        published=pd.Timestamp(record['published_at'])
        if published.tzinfo is None:raise ValueError('Candidate publication clock requires timezone')
        published=published.tz_convert(TZ)
        objects,background,gaps=self.classify_objects(record);dates=self.sessions(published)
        retained={o['id']:o for field in ('objects','background_observations') for o in (previous or {}).get(field,[])}
        data=[]
        for obj in [*objects,*background]:
            if obj['id'] in retained:
                # The caller proves input/source stability before passing old
                # observations. A mapping correction need not reprice them.
                old=retained[obj['id']]
                data.append(dict(obj,sessions=old['sessions'],next_three_sessions=old['next_three_sessions']))
                continue
            sessions=[]
            for offset in range(4):
                day=dates[offset] if offset<len(dates) else None
                row=dict(offset=offset,day=day,status='pending_calendar_extension',after_message_high=None,after_message_low=None,after_message_close=None,
                    closed_at_limit_up=None,touched_limit_up=None)
                if day is None:
                    if offset==0:row['status']='utterance_on_nontrading_date'
                    sessions.append(row);continue
                if offset==0 and published>=pd.Timestamp(day+'T15:00:00+08:00'):
                    row.update(status='utterance_at_or_after_close',note='Earlier closing price is not an outcome after this utterance')
                    sessions.append(row);continue
                if day>closed_through:
                    row['status']='pending_session_close';sessions.append(row);continue
                bar=self.history.bar(obj['id'],day)
                row['daily_observation']=bar
                if bar['status']!='available':row['status']=bar['status'];sessions.append(row);continue
                row.update(status='available',after_message_close=bar['close'],
                    source_native_interval=bar['source']['native_interval'])
                if offset==0:
                    before_auction=published<pd.Timestamp(day+'T09:15:00+08:00')
                    row['daily_context_may_include_pre_message_prices']=not before_auction
                    row['whole_session_high_context']=bar['high'];row['whole_session_low_context']=bar['low']
                    row['whole_session_limit_up_context']=bar['closed_at_limit_up']
                    row['whole_session_touched_limit_up_context']=bar['touched_limit_up']
                    row['post_message_close_after_utterance']=True
                    row['closed_at_limit_up']=bar['closed_at_limit_up']
                    row['limit_status']=bar['limit_status']
                    if before_auction:
                        row.update(after_message_high=bar['high'],after_message_low=bar['low'],touched_limit_up=bar['touched_limit_up'],
                            post_message_daily_extrema_basis='utterance_before_0915_opening_auction')
                    # Whole-day daily highs/lows/touch flags must not enter
                    # post-utterance extrema, even when they look favourable.
                else:
                    row.update(after_message_high=bar['high'],after_message_low=bar['low'],
                        closed_at_limit_up=bar['closed_at_limit_up'],touched_limit_up=bar['touched_limit_up'],
                        limit_status=bar['limit_status'],daily_context_may_include_pre_message_prices=False)
                sessions.append(row)
            following=sessions[1:];complete=len(following)==3 and all(r['status']=='available' for r in following)
            aggregate=dict(status='available' if complete else 'pending_third_session' if any(r['status'].startswith('pending') for r in following) else 'daily_data_gap',
                dates=[r['day'] for r in following],high=None,low=None,close_on_third_session=None,any_close_at_limit_up=None,
                observation_window_is_original_horizon=False)
            if complete:
                flags=[r['closed_at_limit_up'] for r in following]
                aggregate.update(high=max(r['after_message_high'] for r in following),low=min(r['after_message_low'] for r in following),
                    close_on_third_session=following[-1]['after_message_close'],
                    any_close_at_limit_up=True if any(x is True for x in flags) else False if all(x is False for x in flags) else None)
            data.append(dict(**obj,sessions=sessions,next_three_sessions=aggregate))
        target_ids={o['id'] for o in objects};background_ids={o['id'] for o in background}
        background_data=[o for o in data if o['id'] in background_ids]
        data=[o for o in data if o['id'] in target_ids]
        horizon=str(record.get('horizon') or '')
        text=' / '.join(m.get('text','') for m in record.get('original_messages',[]))
        reasons=['no_predeclared_original_intent_hit_rule_supplied']
        if not horizon or re.search('未|不明|短期|当前|这波|本轮|一段',horizon):reasons.append('horizon_not_operationally_defined')
        if re.search('如果|等一个|等.*再|不一定',text):reasons.append('conditional_or_waiting_statement')
        if not record.get('how') and not record.get('buy_type'):reasons.append('style_not_structurally_defined')
        if gaps:reasons.append('object_or_board_mapping_gap')
        done=bool(data) and all(o['next_three_sessions']['status']=='available' for o in data)
        key={k:record.get(k) for k in INPUT_FIELDS}
        views=[]
        if (objects or background) and published.date().isoformat()<=closed_through and published<pd.Timestamp(published.date().isoformat()+'T15:00:00+08:00'):
            views=([*previous.get('observed_intraday_sources',[]),*previous.get('background_intraday_sources',[])]
                   if previous is not None else self.intraday(record,published.date().isoformat()))
        intraday=[v for v in views if v['symbol'] in target_ids]
        background_intraday=[v for v in views if v['symbol'] not in target_ids]
        return dict(schema_version=VERSION,object_mapping_policy=MAPPING_POLICY,candidate=key,objects=data,object_gaps=gaps,
            background_observations=background_data,observed_intraday_sources=intraday,background_intraday_sources=background_intraday,
            due_on_third_session=dates[3] if len(dates)>3 else None,
            market_followup_status='complete_three_session_observation' if done else 'object_unresolved' if not data else 'pending_or_missing_daily_data',
            original_intent=dict(hit=None,status='observation_only',constraints=reasons,
                grouping=dict(objects=[o['id'] for o in objects],object_kinds=sorted({o['kind'] for o in objects}),
                    style=record.get('how') or record.get('buy_type') or '未结构化提供',original_horizon=horizon),
                fixed_three_session_window_is_not_original_horizon=True),
            outcome=None,historical_first_publication_proven=False,mode='posthoc_learning_market_observation')


def update_forecast_followups(*,as_of=None,candidate_rows=None,output_dir=ROOT,candidate_ids=None,metadata_only=False):
    now=pd.Timestamp.now(tz=TZ)
    cutoff=pd.Timestamp(as_of) if as_of is not None else now
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    cutoff=cutoff.tz_convert(TZ)
    if cutoff>now:raise ValueError('Future observation cutoffs are not available')
    root=Path(output_dir);root.mkdir(parents=True,exist_ok=True)
    previous={r['candidate']['id']:r for r in jsonl(root/'results.jsonl')}
    state=json.loads((root/'state.json').read_text('utf8')) if (root/'state.json').exists() else dict(records={})
    history=DailyHistory()
    try:
        closed=[d for d in history.calendar if d<cutoff.date().isoformat() or (d==cutoff.date().isoformat() and cutoff.hour>=15)]
        through=closed[-1]
        if state.get('closed_through','')>through:raise ValueError('Use another output_dir for an earlier observation cutoff')
        producer=Followups(history);records=load_candidates(candidate_rows)
        incoming={r['id'] for r in records}
        for cid,old in previous.items():
            if cid not in incoming and (old['market_followup_status']=='pending_or_missing_daily_data' or
                any(o['next_three_sessions']['status']=='pending_third_session' for o in old.get('background_observations',[]))):
                records.append(old['candidate'])
        if candidate_ids is not None:records=[r for r in records if r['id'] in set(candidate_ids)]
        changed=checked=skipped=0
        for record in records:
            cid=record['id'];input_hash=digest({k:record.get(k) for k in INPUT_FIELDS});oldstate=state['records'].get(cid,{})
            mapped,background,gaps=producer.classify_objects(record)
            mapping_hash=digest(object_mapping(dict(objects=mapped,background_observations=background,object_gaps=gaps)))
            prior=previous.get(cid)
            prior_mapping_hash=digest(object_mapping(prior)) if prior is not None else None
            dates=producer.sessions(pd.Timestamp(record['published_at']).tz_convert(TZ))
            price_keys=[(o['id'],d) for o in [*mapped,*background] for d in dates if d]
            source_version=history.key_version(price_keys) if hasattr(history,'key_version') else history.version
            stable=bool(prior is not None and oldstate.get('input_hash')==input_hash and
                oldstate.get('source_version')==source_version and oldstate.get('version')==VERSION and
                (oldstate.get('closed_through')==through or oldstate.get('matured')))
            if metadata_only:
                retained_ids={o['id'] for field in ('objects','background_observations') for o in (prior or {}).get(field,[])}
                if candidate_ids is None or prior is None or oldstate.get('input_hash')!=input_hash or not {o['id'] for o in [*mapped,*background]}.issubset(retained_ids):
                    raise ValueError('Mapping-only update requires explicit IDs, unchanged inputs and already observed objects')
            if stable and prior_mapping_hash==mapping_hash:
                skipped+=1;continue
            value=producer.observe(record,through,previous=prior if stable or metadata_only else None);checked+=1
            if prior is not None and prior_mapping_hash!=mapping_hash:
                archive=root/'mapping-history'/(digest(prior)+'.json')
                archive.parent.mkdir(exist_ok=True)
                if not archive.exists():archive.write_text(canonical(prior)+'\n',encoding='utf8')
                value['object_mapping_revision']=dict(previous_result=str(archive),
                    previous_result_canonical_sha256=digest(prior),previous_formed_at=prior.get('formed_at'),
                    removed_object_ids=sorted({o['id'] for o in prior['objects']}-{o['id'] for o in mapped}),
                    moved_to_background_ids=sorted({o['id'] for o in prior['objects']}&{o['id'] for o in background}),
                    policy=MAPPING_POLICY)
            content_hash=digest(value)
            if content_hash!=oldstate.get('content_hash'):
                previous[cid]=dict(value,formed_at=now.isoformat());changed+=1
            matured=(value['market_followup_status']=='object_unresolved' and not value.get('background_observations')) or (value['due_on_third_session'] is not None and value['due_on_third_session']<=through)
            state['records'][cid]=dict(input_hash=input_hash,content_hash=content_hash,source_version=history.version,version=VERSION,
                object_mapping_hash=mapping_hash,object_mapping_policy=MAPPING_POLICY,closed_through=through,matured=matured)
            state['records'][cid]['source_version']=source_version
            if metadata_only:
                state['records'][cid]['source_version']=oldstate.get('source_version')
                state['records'][cid]['price_observations_reused_for_mapping_only']=True
        state.update(closed_through=through,last_checked_at=now.isoformat(),source_invalidation_basis='file size/mtime for change detection only; never historical publication time')
        if changed or not (root/'results.jsonl').exists() or not (root/'candidate-status.csv').exists():
            (root/'results.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False,allow_nan=False)+'\n' for r in previous.values()),encoding='utf8')
            flat=[];background_flat=[];groups=Counter();candidate_status=[];gap_rows=[]
            for r in previous.values():
                c=r['candidate'];groups[canonical(r['original_intent']['grouping'])]+=1
                candidate_status.append(dict(candidate_id=c['id'],speaker=c.get('speaker'),published_at=c['published_at'],
                    original_target=c.get('target'),original_horizon=c.get('horizon'),
                    market_objects='|'.join(o['id'] for o in r['objects']),market_followup_status=r['market_followup_status'],
                    background_objects='|'.join(o['id'] for o in r.get('background_observations',[])),
                    due_on_third_session=r['due_on_third_session'],
                    mapping_gap_count=len(r['object_gaps']),original_intent_hit=None))
                for gap in r['object_gaps']:
                    gap_rows.append(dict(candidate_id=c['id'],kind='object_mapping',object_id=None,day=None,reason=gap['status'],details=canonical(gap)))
                background_ids={o['id'] for o in r.get('background_observations',[])}
                for obj in [*r['objects'],*r.get('background_observations',[])]:
                    is_background=obj['id'] in background_ids
                    for s in obj['sessions']:
                        bar=s.get('daily_observation',{});source=bar.get('source') or {}
                        if s['status'] not in ('available','utterance_at_or_after_close','utterance_on_nontrading_date'):
                            gap_rows.append(dict(candidate_id=c['id'],kind='background_market_data' if is_background else 'market_data_or_unclosed_session',object_id=obj['id'],day=s['day'],reason=s['status'],details=None))
                        if bar.get('limit_status')=='limit_price_unavailable':
                            gap_rows.append(dict(candidate_id=c['id'],kind='background_limit_price_reference' if is_background else 'limit_price_reference',object_id=obj['id'],day=s['day'],reason='limit_price_unavailable',details=None))
                        flat_row=dict(candidate_id=c['id'],published_at=c['published_at'],original_target=c.get('target'),original_horizon=c.get('horizon'),
                            object_id=obj['id'],object_kind=obj['kind'],offset=s['offset'],day=s['day'],status=s['status'],
                            high_after_message=s['after_message_high'],low_after_message=s['after_message_low'],close_after_message=s['after_message_close'],
                            whole_session_high_context=s.get('whole_session_high_context'),whole_session_low_context=s.get('whole_session_low_context'),
                            closed_at_limit_up=s['closed_at_limit_up'],touched_limit_up=s['touched_limit_up'],
                            whole_session_limit_up_context=s.get('whole_session_limit_up_context'),
                            limit_status=bar.get('limit_status'),limit_reference=bar.get('limit_reference'),
                            source_path=source.get('path'),native_interval=source.get('native_interval'),price_basis=source.get('price_basis'),
                            source_received_at=source.get('upstream_received_at'),
                            original_intent_hit=None)
                        if is_background:background_flat.append(dict(flat_row,observation_role='background_literal_mention_not_forecast_target'))
                        else:flat.append(flat_row)
            pd.DataFrame(flat).to_csv(root/'observations.csv',index=False,encoding='utf-8-sig')
            pd.DataFrame(background_flat).to_csv(root/'background-observations.csv',index=False,encoding='utf-8-sig')
            pd.DataFrame(candidate_status).to_csv(root/'candidate-status.csv',index=False,encoding='utf-8-sig')
            pd.DataFrame(gap_rows).to_csv(root/'gaps.csv',index=False,encoding='utf-8-sig')
            (root/'review-groups.json').write_text(json.dumps([dict(group=json.loads(k),candidates=n,hits=None) for k,n in groups.items()],ensure_ascii=False,indent=2),encoding='utf8')
        (root/'state.json').write_text(json.dumps(state,ensure_ascii=False,indent=2),encoding='utf8')
        summary=dict(updated_at=now.isoformat(),observation_cutoff=cutoff.isoformat(),closed_through=through,candidates=len(previous),changed_records=changed,checked_records=checked,skipped_unchanged=skipped,
            statuses=dict(Counter(r['market_followup_status'] for r in previous.values())),
            candidates_with_market_objects=sum(bool(r['objects']) for r in previous.values()),
            candidates_with_background_observations=sum(bool(r.get('background_observations')) for r in previous.values()),
            candidates_with_board_indices=sum(any(o['kind']=='board_index' for o in r['objects']) for r in previous.values()),
            pending_third_session=sum(r['due_on_third_session'] is not None and r['due_on_third_session']>through for r in previous.values()),
            mapped_candidates_pending_third_session=sum(bool(r['objects']) and r['due_on_third_session'] is not None and r['due_on_third_session']>through for r in previous.values()),
            limit_price_gaps=sum(s.get('daily_observation',{}).get('limit_status')=='limit_price_unavailable' for r in previous.values() for o in r['objects'] for s in o['sessions']),
            original_intent_hits_computed=False,models_called=0,network_requests=0,production_schedule_created=False,
            results=str(root/'results.jsonl'))
        (root/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
        return summary
    finally:history.close()


def read_forecast_followup(candidate_id,*,output_dir=ROOT):
    for row in jsonl(Path(output_dir)/'results.jsonl'):
        if row['candidate']['id']==candidate_id:return row
    raise KeyError(candidate_id)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--as-of',help='Timezone-aware observation cutoff; historical publication availability is not implied')
    p.add_argument('--candidate-id',action='append',dest='ids')
    p.add_argument('--output-dir',default=str(ROOT))
    a=p.parse_args();print(json.dumps(update_forecast_followups(as_of=a.as_of,candidate_ids=a.ids,output_dir=a.output_dir),ensure_ascii=False))


if __name__=='__main__':main()
