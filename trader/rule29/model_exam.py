"""v31 continuous model account, causal daily plans and native crossing bars."""
from collections import defaultdict,Counter
from copy import deepcopy
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import argparse
import json
import pickle
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'j-brain')]
import training_account as training
from training_account import TrainingAccount,Parameters,iso,available,reserved_state,finite,OriginalTrainingFees,TZ
from board_rolling import inputs,minutes
from trader import screenplay,conditions
from trader.intraday import match_price,order_window
from trader.ledger import packed
from observation import atomic_json,clean
from model_exam_support import ModelLedger,staged_size,compact
from model_exam_input import HistoricalInput,SYSTEM,restore_and_validate

OUT=HERE/'daily_exam_v2/model-v31'
BOOK='trader-xuntian-v1'
from model_io import PRO_OUTPUT_LIMIT as MAX_OUTPUT
PROBE=HERE.parent/'backtest/blind-dev/compact-v31/pro-thinking-131k/scores.json'


def model_call(root,identity,system,payload,*,model='mimo-v2.6-pro'):
    """One durable paid answer per identity; schema repairs use separate IDs."""
    from model_io import call,ModelOutputError
    path=Path(root)/'calls'/f'{identity}.json';path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        record=json.loads(path.read_text('utf8'))
        if record['status']!='complete':raise RuntimeError('Inspect original call before any resend: '+str(path))
        if record.get('thinking')!='enabled':raise ValueError('Thinking exam cannot reuse non-thinking calls')
        if record.get('system')!=system or record.get('payload')!=payload:
            raise ValueError('Saved paid answer has different causal input: '+str(path))
        return record['response'],record
    record=dict(status='started',model=model,thinking='enabled',max_completion_tokens=MAX_OUTPUT,timeout_seconds=300,reasoning_tokens=None,started_at=datetime.now(TZ).isoformat(),system=system,payload=payload,
        input_bytes=len((system+compact(payload)).encode('utf8')))
    atomic_json(path,record)
    try:
        response,usage=call(system,compact(payload),max_tokens=MAX_OUTPUT,model_id=model,thinking='enabled',timeout=300,identity=f'{Path(root).name}/{identity}')
        record.update(status='complete',response=response,usage=usage,reasoning_tokens=usage.get('completion_tokens_details',{}).get('reasoning_tokens'),finished_at=datetime.now(TZ).isoformat())
    except Exception as exc:
        record.update(status='failed',error_type=type(exc).__name__,finished_at=datetime.now(TZ).isoformat())
        if isinstance(exc,ModelOutputError):record.update(details=exc.details,reasoning_tokens=exc.details.get('usage',{}).get('completion_tokens_details',{}).get('reasoning_tokens'),partial_text=getattr(exc,'partial_text',''))
        atomic_json(path,record);raise
    atomic_json(path,record)
    return response,record


class ModelAccount(TrainingAccount):
    def __init__(self,b,root,cutoff,*,start='2024-01-01',end='2026-10-30',call=model_call,input_factory=HistoricalInput,resume=False):
        training.BOOK=BOOK
        first=b['days'].index(next(d for d in b['days'] if d>=start))
        p=Parameters(startup_confirmation=2,retreat_share_drop=.2,grid_source='v31 prior-three-year rolling winner')
        root=Path(root);root.mkdir(parents=True,exist_ok=True)
        for name in ('plans','days','calls'):(root/name).mkdir(exist_ok=True)
        if (root/'summary.json').exists():raise ValueError('Completed model account exists; inspect original result')
        self.b=b;self.p=p;self.out=root;self.cutoff=cutoff;self.period=(start,end)
        self.policy=training.RevisionPolicy();self.parameter_id='model-v31';self.parameter_schedule=[]
        self.names={a:j for j,a in enumerate(b['symbols'])};self.dates={d:t for t,d in enumerate(b['days'])}
        self.ledger=ModelLedger(root/'training.sqlite',b['execution_calendar'],mode='rehearsal',account_directory=root/'account-lock')
        self.ledger.init(BOOK,iso(b['days'][first-1],'09:00'))
        self.cm=None;self.db=None;self.s=None;self.orders=[];self.trades=[];self.equity=[];self.positions=[];self.rejections=[];self.transitions=[];self.corporate=[]
        self.serial=0;self.calls=Counter();self.attempts={};self.failures=Counter();self.resume_from=None;self.continuation=None;self.daily_gaps=[]
        self.input=input_factory(b,cutoff);self.call=call;self.model_calls=[];self.reviews=[];self.plan_history=[];self.reused_sources=[]
        self.observed={};self.plan_key=None;self.revision_points=set();self.model_plan=None;self.current_t=None
        self._restore(resume)

    def _restore(self,resume):
        with self.ledger.write() as db:
            state=self.ledger._get(db,BOOK)
            if state['close_days'] or state['last_decision']:
                if not resume:raise ValueError('Existing account requires confirmed-ended resume; do not restart a live process')
                row=db.execute("SELECT state FROM history WHERE id=? AND kind IN ('CLOSE','INIT') ORDER BY seq DESC LIMIT 1",(BOOK,)).fetchone()
                if row is None:raise ValueError('No committed recovery state')
                state=json.loads(row[0]);db.execute('UPDATE books SET state=? WHERE id=?',(packed(state),BOOK))
        closed=state['close_days']
        for day in closed:
            path=self.out/'days'/f'{day}.json'
            if not path.exists():raise ValueError('Committed close needs its original day export: '+day)
            row=json.loads(path.read_text('utf8'));self.equity.append(row['equity']);self.reviews.append(dict(day=day,**row['review']))
            self.trades.extend(row['trades']);self.orders.extend(row['orders']);self.positions.extend(row['positions'])
            self.corporate.extend(row.get('corporate',[]));self.daily_gaps.extend(row.get('daily_gaps',[]));self.reused_sources.extend(row.get('sources',[]))
        if closed:
            self.resume_from=next(d for d in self.b['execution_calendar'] if d>closed[-1])
            last=json.loads((self.out/'plans'/f'{closed[-1]}.json').read_text('utf8'))
            self.input.aliases=last['key'].get('alias_assets',{})
            self.input.topic_aliases=last['key'].get('alias_themes',{})
            self.continuation=dict(reused_sessions=len(closed),reused_trades=len(self.trades),last_close=closed[-1])
        for path in sorted((self.out/'calls').glob('*.json')):
            row=json.loads(path.read_text('utf8'))
            if row.get('status')=='complete':self._register_call(path.stem,row)

    def _register_call(self,identity,record):
        identity=record.get('call_identity',identity)
        if not any(r['id']==identity for r in self.model_calls):self.model_calls.append(dict(id=identity,model=record['model'],usage=record.get('usage',{})))

    def exit(self,*args,**kwargs):return None
    def deadline(self,*args,**kwargs):return None

    def permissions(self,t,candidates=()):
        permissions=super().permissions(t,candidates)
        permissions['restrictions'].update(stock_max=.30,theme_max=.60,trial_stock_max=.05,positive_stock_max=.15)
        return permissions

    def missing_buy_types(self,raw,key,identity):
        """Ask the original model for omitted labels without rewriting orders."""
        body=deepcopy(raw);missing=[];targets=[]
        held={l['symbol'] for l in self.s['lots']}
        for branch in screenplay.branches(body):
            for i,action in enumerate(branch.get('actions',[])):
                if isinstance(action,list):
                    if len(action)==11 and conditions.numeric(action[3]):
                        action=[*action[:3],None,*action[3:]];branch['actions'][i]=action
                    if len(action)!=12:continue
                    symbol,_,act,entry=action[:4]
                elif isinstance(action,dict):
                    symbol=action.get('symbol');act=action.get('action');entry=action.get('entry_type')
                else:continue
                if act not in ('buy','add') or entry or key['assets'].get(symbol,symbol) in held:continue
                missing.append(dict(target=len(targets),branch=branch.get('id'),action=deepcopy(action)))
                targets.append(action)
        if not targets:return raw
        system='只补原交易剧本漏写的新买入个股买型，不改选股、仓位、价格、条件或卖法。只据原理由与卖法，从尾盘买/低吸套利、分歧低吸、主升趋势、打板/接力、中线好价格选五选一。输出JSON：entry_types:[{target:输入序号,entry_type:买型}]，逐项覆盖，不能添加别的字段。不要猜匿名日期或代码。'
        payload=dict(missing_buy_types=missing,story=raw.get('story'),stance=raw.get('stance'))
        if len((system+compact(payload)).encode('utf8'))>15000:raise ValueError('Buy-type repair exceeds15KB')
        answer,record=self.call(self.out,identity+'-entry-types',system,payload);self._register_call(identity+'-entry-types',record)
        rows=answer.get('entry_types',[])
        if len(rows)!=len(targets) or {r.get('target') for r in rows}!=set(range(len(targets))):raise ValueError('Buy-type repair must cover exactly its original targets')
        for row in rows:
            if set(row)!={'target','entry_type'} or row['entry_type'] not in conditions.ENTRY_TYPES:raise ValueError('Buy-type repair must only supply an allowed label')
            action=targets[row['target']]
            if isinstance(action,list):action[3]=row['entry_type']
            else:action['entry_type']=row['entry_type']
        return body

    def plan(self,s,nextday,*,review=None):
        at=iso(self.b['days'][s],'21:05')
        payload,key=self.input.build(s,self.s,nextday,review)
        identity=nextday+'-night'
        errors=[]
        for attempt in range(3):
            supplied=payload if not errors else dict(payload,格式修正=errors[-1])
            if len((SYSTEM+compact(supplied)).encode('utf8'))>15000:raise ValueError('Repair payload exceeds15KB')
            raw,record=self.call(self.out,identity+f'-{attempt}',SYSTEM,supplied)
            self._register_call(identity+f'-{attempt}',record)
            try:
                labeled=self.missing_buy_types(raw,key,identity+f'-{attempt}')
                answer=restore_and_validate(labeled,key,self.s,at);break
            except (ValueError,KeyError,TypeError) as exc:
                errors.append(str(exc));atomic_json(self.out/'calls'/f'{identity}-{attempt}-schema.json',dict(error=str(exc)))
        else:raise ValueError('Three paid plan answers failed declared schema: '+repr(errors))
        fields=('actual_scenario','recognition_verdict','basis','execution_verdict')
        if review and (not isinstance(answer.get('yesterday_review'),dict) or not all(k in answer['yesterday_review'] for k in fields)):
            answer['yesterday_review']=self.review_commentary(review,identity+'-review')
        self.flush(at)
        saved_decision=self.ledger.queue_decision(BOOK,identity,at,[], 'model-v31-staged-screenplay',diary=compact(raw),
            permissions=self.permissions(s+1,[dict(symbol=a) for a in key['candidate_symbols']]),signal_day=self.b['days'][s],execute_day=nextday,
            input_ref=dict(mode=key['source_mode'],input_bytes=record['input_bytes'],scope='retrospective-model-exam',model='mimo-v2.6-pro'))
        self.open();self.s['last_decision']=saved_decision
        self.ledger._set_permissions(self.s,saved_decision['permissions'])
        screenplay.install_state(self.s,answer,nextday,at,identity,{})
        self.model_plan=answer;self.plan_key=key;self.revision_points=set();self.observed={}
        self._core_evidence(s,key)
        self.s['exam_input_key']=key
        atomic_json(self.out/'plans'/f'{nextday}.json',dict(signal_day=self.b['days'][s],execute_day=nextday,mode=key['source_mode'],payload=payload,answer=answer,key=key))
        self.plan_history.append(dict(day=nextday,mode=key['source_mode'],plan=answer))
        self.flush(at,'MODEL_PLAN')

    def _core_evidence(self,s,key):
        evidence=self.s.setdefault('exam_core_evidence',{})
        for symbol in set(key['candidate_symbols'])|{l['symbol'] for l in self.s['lots']}:
            tag=next((l['origin'].get('theme_id') for l in self.s['lots'] if l['symbol']==symbol),None)
            if tag not in self.input.topics:
                latest=self.input.latest.get(symbol)
                tags=latest[1] if latest and latest[0]>=s-2 else []
                tag=min((tag for tag in tags if tag in self.input.topics),key=lambda tag:int(self.b['short_theme_rank'][s,self.input.topics[tag]]),default=None)
            rows=[]
            if tag is not None:
                k=self.input.topics[tag];j=self.names[symbol]
                for t in (s-1,s):
                    rows.append(dict(day=self.b['days'][t],known_at=iso(self.b['days'][t],'15:00'),
                        core=int(self.b['short_theme_leader'][t,k])==j,
                        state={0:'观察',1:'启动',2:'主升',3:'分歧',4:'退潮'}[int(self.b['revision_state'][key['pair'],t,k])]))
            evidence[symbol]=rows

    def observe(self,t,at,native_rows):
        from model_replay_runtime import json_value
        day=self.b['days'][t];events=[]
        for symbol,r in native_rows:
            if not bool(r['input_valid']) or r['volume_native']<=0:continue
            self.mark(symbol,float(r['close']),at)
            prior=self.observed.get(symbol,{})
            j=self.names[symbol];D=self.b['data'];previous=float(D['close'][t-1,j]/D['factor'][t-1,j])
            for action in self.b['corporate']['ex'].get(t,[]):
                if action['j']==j:previous=(previous-action['cash'])/(1+action['bonus'])
            opening=float(D['open'][t,j]/D['factor'][t,j])
            if not finite(opening):opening=float(r['open'])
            event=dict(symbol=symbol,day=day,kind='minute',start_at=r['bar_start'].isoformat(),end_at=at,
                observed_at=self.cutoff.isoformat(),source='original_native_research_window',
                price=float(r['close']),open=prior.get('open',opening),high=max(prior.get('high',opening),float(r['high'])),
                low=min(prior.get('low',opening),float(r['low'])),previous_close=previous,
                bar_low=float(r['low']),bar_high=float(r['high']),bar_amount_yuan=float(r.get('amount_yuan',0)),
                amount_is_cumulative=True,interval_minutes=int(r.get('interval_minutes',(datetime.fromisoformat(at)-r['bar_start']).total_seconds()/60)),
                volume_shares=prior.get('volume_shares',0)+float(r['volume_shares']),
                amount_yuan=prior.get('amount_yuan',0)+float(r.get('amount_yuan',0)))
            upper=float(D['upper'][t,j]/D['factor'][t,j]);lower=float(D['lower'][t,j]/D['factor'][t,j])
            event['at_limit_up']=float(r['close'])>=round(upper,2)-.005 if finite(upper) and finite(lower) and upper>lower>0 else None
            event['at_limit_down']=float(r['close'])<=round(lower,2)+.005 if finite(upper) and finite(lower) and upper>lower>0 else None
            event.update(upper_limit=round(upper,2) if finite(upper) else None,lower_limit=round(lower,2) if finite(lower) else None,
                ma5=float(self.b['ma5'][t-1,j]/D['factor'][t-1,j]) if finite(self.b['ma5'][t-1,j]) else None,ma10=float(self.b['ma10'][t-1,j]/D['factor'][t-1,j]) if finite(self.b['ma10'][t-1,j]) else None)
            event['touched_limit_up']=event['high']>=round(upper,2)-.005 if finite(upper) else None
            event=json_value(event);self.observed[symbol]=event;events.append(event)
        events.extend(self.market_events(t,at))
        if events:
            events=json_value(events)
            plan=self.s.get('screenplay_plan',{})
            if plan.get('constant_fields'):plan['constant_fields']=json_value(plan['constant_fields'])
            before=len(self.s.get('screenplay_log',[]))
            screenplay.observe(self.ledger,self.s,events[-1],datetime.fromisoformat(at),batch=events)
            for log in self.s.get('screenplay_log',[])[before:]:
                log['version']=self.s['screenplay_plan']['id']
                branch=next(b for b in screenplay.branches(self.s['screenplay_plan']) if b['id']==log['branch'])
                log['recognition']=deepcopy(branch['recognition'])
            # Runtime reconciliation in this adapter uses branch logs and its
            # source windows; it does not need copies of every past quote.
            self.s['screenplay_events']=[]
        for o in self.s['orders']:
            if o['status']!='pending':continue
            o['exam_activation_tracked']=True
            if o['action']=='hold':o.update(status='no_change',actual_quantity=0.);continue
            o.setdefault('buy_type',conditions.ENTRY_TYPES.get(o.get('entry_type')))
            o.setdefault('training_setup',dict(card_id='model_script',plan_id=o['id'],signal_high_raw=self.b['data']['high'][t-1,self.names[o['symbol']]]/self.b['data']['factor'][t-1,self.names[o['symbol']]]))
            event=self.observed.get(o['symbol'])
            if not event:continue
            if not conditions.resolve_limit(o,event,datetime.fromisoformat(at),state=self.s):
                o['exam_validity_ready']=False;o['last_wait_reason']='deferred_limit_quote_missing';continue
            if conditions.gates(o,self.s,datetime.fromisoformat(at)) is not True:
                o['exam_validity_ready']=False;o['last_wait_reason']='order_time_or_cross_symbol_gate_not_met';continue
            facts=conditions.facts(event)
            status,reason=conditions.validity(o,facts,state=self.s,at=datetime.fromisoformat(at))
            if status=='void':o.update(status='void',reason=reason);continue
            o['exam_validity_ready']=status!='wait'
            if o['execution'].get('when') and not o.get('triggered_at'):
                if conditions.matched(o['execution']['when'],facts,state=self.s,day=day,at=datetime.fromisoformat(at)) is True:o['triggered_at']=at
            branch=self.s['screenplay_branch_state'].get(o.get('screenplay_branch'),{})
            if o['action'] in ('buy','add') and branch.get('matched'):
                confirms=self.s.setdefault('exam_script_confirmations',{}).setdefault(o['symbol'],[])
                if not any(r['day']==day for r in confirms):confirms.append(dict(day=day,known_at=at))

    def market_events(self,t,at):return []

    def market_points(self,t):return []

    def before_session(self,t):pass

    def checkpoint_performance(self):return {}

    def start_bar(self,t,side,symbol,bar):
        day=self.b['days'][t];start=bar['bar_start'].isoformat()
        for o in sorted(self.s['orders'],key=lambda o:o['id']):
            if o['status']!='pending' or o['execute_day']!=day or o['symbol']!=symbol or ('buy' if o['action'] in ('buy','add') else 'sell')!=side:continue
            if o['id'] in self.attempts or not o.get('exam_validity_ready',False):continue
            ready=o.get('triggered_at',o['decided_at'])
            if o['execution'].get('when') and not o.get('triggered_at') or pd.Timestamp(ready)>pd.Timestamp(start):continue
            event=dict(start_at=start,end_at=bar['timestamp'].isoformat(),kind='minute')
            reason=order_window(o,event)
            if reason:
                o['last_wait_reason']=reason
                if reason not in o.setdefault('exam_wait_reasons',[]):o['exam_wait_reasons'].append(reason)
                continue
            o.setdefault('exam_activated_at',start)
            price=o['execution']['limit_price'];virtual=reserved_state(self.s,self.attempts)
            qty,reason=staged_size(self.ledger,virtual,o,price,day)
            if side=='sell':
                lots=[l for l in self.s['lots'] if l['symbol']==symbol and l['sleeve']==o['sleeve']]
                if qty>available(lots,day)+1e-8:qty=0;reason='whole_order_waits_for_T1_and_bonus_listing'
            if qty<=0:
                self.failures[reason or 'no_budget_or_lot']+=1;o['last_wait_reason']=reason
                if reason not in o.setdefault('exam_wait_reasons',[]):o['exam_wait_reasons'].append(reason)
                continue
            fee=sum(OriginalTrainingFees().calculate(day,side.upper(),price,Decimal(str(qty))).values())+round(qty*price*.001,2)
            self.attempts[o['id']]=dict(order_id=o['id'],order=deepcopy(o),side=side,quantity=qty,price=price,fee=fee,day=day,bar=bar,start=start)

    def end_bar(self,t,side,symbol,bar,floor_returns=()):
        day=self.b['days'][t];end=bar['timestamp'].isoformat()
        for identity,a in list(self.attempts.items()):
            if a['side']!=side or a['order']['symbol']!=symbol or a['bar']['timestamp']!=bar['timestamp']:continue
            self.attempts.pop(identity);o=next(o for o in self.s['orders'] if o['id']==identity)
            if o['status']!='pending':continue
            j=self.names[symbol];D=self.b['data'];factor=D['factor'][t,j]
            event=dict(kind='minute',start_at=a['start'],end_at=end,low=float(bar['low']),high=float(bar['high']),
                upper=round(float(D['upper'][t,j]/factor),2),lower=round(float(D['lower'][t,j]/factor),2),tick=.01)
            event['open']=float(bar['open'])
            price,reason=match_price(o,event,replay=True) if finite(event['upper']) and finite(event['lower']) else (None,'missing_price_limit')
            if not bool(bar.get('can_match',False)) or bar['volume_native']<=0:price=None;reason='non_executable_native_bar'
            if price is not None and a['quantity']>bar['volume_native']+1e-8:price=None;reason='whole_order_exceeds_native_volume'
            if price is None:
                o['last_wait_reason']=reason;self.failures[reason]+=1
                if reason not in o.setdefault('exam_wait_reasons',[]):o['exam_wait_reasons'].append(reason)
                continue
            lots=[l for l in self.s['lots'] if l['symbol']==symbol and l['sleeve']==o['sleeve']]
            first_buy=min((l['buy_day'] for l in lots),default=day)
            if (self.s.get('screenplay_plan') or {}).get('compiler_version') and not screenplay.check_pending_order(self.s,o,datetime.fromisoformat(end)):continue
            trade=self.ledger._fill(self.db,self.s,o,side,a['quantity'],price,day,end,dict(source='historical_adverse_native_bar',observed_at=self.cutoff.isoformat()))
            if trade is None:continue
            trade.update(bar_start=a['start'],bar_low=float(bar['low']),bar_high=float(bar['high']),interval_minutes=int(bar['interval_minutes']),
                buy_day=day if side=='buy' else first_buy,position_stage=o.get('position_stage'),validation=o.get('validation'))
            if o.get('price_trigger'):trade['price_trigger']=deepcopy(o['price_trigger'])
            if (self.s.get('screenplay_plan') or {}).get('compiler_version'):trade['compiler_version']=self.s['screenplay_plan']['compiler_version']['id']
            self.db.execute('UPDATE trades SET body=? WHERE seq=last_insert_rowid()',(packed(trade),))
            self.trades.append(trade);o.update(status='filled',actual_quantity=a['quantity'],filled_at=end,fill_price=price)
            self.transitions.append(dict(order_id=identity,at=end,status='filled',reason=trade['reason']))
            if side=='buy':
                self.s['training_positions'][identity]=dict(kind=training.BUY_TYPES.index(o['buy_type']),buy_index=t,gross_entry_raw=price,
                    signal_high_raw=o['training_setup']['signal_high_raw'],plan_id=identity,exit_limit=price,exit_intent_reason='model_holding_branches_own_exit')

    def flush(self,at,kind='RESEARCH_EVENT'):
        from model_replay_runtime import json_value
        # Unknown research observations may be null. Cash, lots and fill
        # amounts retain the ledger's strict finite-number requirement.
        for field in ('screenplay_observations','screenplay_events'):
            if field in self.s:self.s[field]=json_value(self.s[field])
        if kind=='CLOSE':self.last_day_review=self._record_close(self.current_t)
        return super().flush(at,kind)

    def close_day(self,t):
        self.current_t=t;before=len(self.equity);super().close_day(t)
        if len(self.equity)!=before+1:raise AssertionError('Missing daily close')
        return self.last_day_review

    def _record_close(self,t):
        # Export before the one close commit. An interrupted pre-commit file is
        # ignored on resume, which trusts only committed ledger close_days.
        day=self.b['days'][t]
        states=self.s.get('screenplay_branch_state',{})
        matched=list(dict.fromkeys(r['branch'] for r in self.s.get('screenplay_log',[])))
        daily_trades=[r for r in self.trades if r['day']==day]
        orders=[o for o in self.orders if o['execute_day']==day]
        previous=self.equity[-2]['equity'] if len(self.equity)>1 else 1e7
        unfilled=[o for o in orders if o['action'] in ('buy','add') and o['status']!='filled']
        fear=[]
        for o in unfilled:
            j=self.names[o['symbol']];price=o['execution']['limit_price'];close=self.b['data']['close'][t,j]/self.b['data']['factor'][t,j]
            if finite(close) and conditions.numeric(price) and price>0:fear.append(max(0.,close/price-1)*o['target_weight'])
        review=dict(matched_branches=matched,recognition=[dict(branch=k,invalid=v.get('invalid',False)) for k,v in states.items() if v.get('recognition_evaluated')],
            executed_fills=len(daily_trades),buy_fills=sum(r['side']=='buy' for r in daily_trades),sell_fills=sum(r['side']=='sell' for r in daily_trades),
            account_day_return=self.equity[-1]['equity']/previous-1,
            unexecuted_buy_opportunity_weighted_price_proxy=sum(fear),fear_scope='未成交买计划至收盘的正向价格机会，含缺源/封板/容量等原因，不当可实现懦弱净收益')
        review['planned_market_branches']=[dict(id=b['id'],probability=b['probability'],premise=b['premise']) for b in self.model_plan['scenarios']]
        unresolved=[b['id'] for b in self.model_plan['scenarios'] if b.get('uncompiled')]
        if unresolved:
            review.update(technical_uncompiled_branches=unresolved,native_quote_coverage=dict(observed=len(self.observed),visible_pool=len(self.plan_key['assets'])),
                execution_scope='技术未编译的分支不能自动下单；无匹配/零成交不等于市场没走该剧本或模型主动空仓。未编译部分的未执行机会未知，不以价格机会0认定没有懦弱成本。')
        close_feedback={};ids={v:k for k,v in self.plan_key['assets'].items()}
        for asset in self.observed:
            if asset not in ids:continue
            j=self.names[asset];current=self.b['data']['close'][t,j];prior=self.b['data']['close'][t-1,j]
            if finite(current) and finite(prior):close_feedback[ids[asset]]=round(float(current/prior-1),5)
        review['known_stock_close_feedback']=close_feedback
        self.reviews.append(dict(day=day,**review))
        atomic_json(self.out/'days'/f'{day}.json',clean(dict(equity=self.equity[-1],review=review,trades=daily_trades,orders=orders,
            positions=[p for p in self.positions if p['day']==day],mode=self.plan_key['source_mode'],
            matching_history=[{k:log[k] for k in ('branch','at','version','recognition') if k in log} for log in self.s.get('screenplay_log',[])],
            market_probabilities_by_version={v['id']:{b['id']:b['probability'] for b in v['scenarios']} for v in self.s.get('screenplay_versions',[])},
            corporate=[r for r in self.corporate if r['day']==day],daily_gaps=[r for r in self.daily_gaps if r['day']==day],
            sources=[r for r in self.research_reader.audit if r['day']==day])))
        return review

    def revision(self,t,at):
        if at[11:16] in self.revision_points:return
        self.revision_points.add(at[11:16])
        states=self.s.get('screenplay_branch_state',{})
        if any(states.get(b['id'],{}).get('matched') and not states.get(b['id'],{}).get('invalid') for b in self.s['screenplay_plan']['scenarios']):return
        key=self.plan_key;ids={v:k for k,v in key['assets'].items()};rows=[]
        for symbol,event in self.observed.items():
            if symbol not in ids:continue
            scale=key['scales'][symbol]
            rows.append([ids[symbol],round(event['price']*scale,4),round(event['open']*scale,4),round(event['high']*scale,4),round(event['low']*scale,4),round(event['price']/event['previous_close']-1,5)])
        candidates=[ids[a] for a in key['candidate_symbols']]
        payload=dict(point=at[11:16],columns=['symbol','price','open','high','low','gap_pct'],observed=rows,
            candidate_symbols=candidates,unmatched=self.model_plan['unmatched'],
            holdings=[dict(symbol=ids[l['symbol']],sleeve=l['sleeve']) for l in self.s['lots'] if l['symbol'] in ids])
        # Compact market revisions change recognition only; the daily 3–5-stock
        # action sets and individualized holding branches remain available.
        system='''现有市场剧本都未匹配。只据当前已知价量，改写2–3个互斥市场剧本认法与失效，保留原编号。输出{"scenarios":[{"id":"S1","probability":50,"premise":"一句","recognition":[{"at":"当前时刻","until":"15:00","symbol":"候选之一","conditions":[{"field":"price","op":"gte","value":100}]}],"invalidations":[同结构]}],"revision_reason":"改变依据"}；概率和100，认法和失效均须非空。不能用未来资料或资金身份。原候选动作沿用，不另写动作和持仓。'''
        payload['scenario_ids']=[b['id'] for b in self.model_plan['scenarios']]
        if len((system+compact(payload)).encode('utf8'))>3000:
            payload['observed']=[r for r in rows if r[0] in candidates[:8]]
        if len((system+compact(payload)).encode('utf8'))>3000:raise ValueError('Intraday revision exceeds3KB')
        identity=self.b['days'][t]+'-'+at[11:16].replace(':','')
        raw,record=self.call(self.out,identity,system,payload)
        self._register_call(identity,record)
        revised=deepcopy(self.model_plan);patches={p['id']:p for p in raw.get('scenarios',[])}
        if set(patches)!={b['id'] for b in revised['scenarios']}:raise ValueError('Revision must retain scenario identities')
        for b in revised['scenarios']:
            patch=deepcopy(patches[b['id']]);patch['actions']=b['actions'];b.update(patch)
        revised['revision_reason']=raw['revision_reason']
        # Actions already restored; normalize only revised clauses with a local
        # identity projection, then install through the same runtime consumer.
        for b in revised['scenarios']:
            for field in ('recognition','invalidations'):
                for c in b[field]:
                    if c.get('at')=='当前时刻':c['at']=at[11:16]
                    c['symbol']=key['assets'].get(c['symbol'],c['symbol'])
                    for p in c['conditions']:
                        if p['field'] in {'price','open','high','low','previous_close'}:p['value']=round(float(p['value'])/float(key['scales'][c['symbol']]),2)
                screenplay._clauses(b[field],set(key['assets'].values()),required=True)
        if abs(sum(b['probability'] for b in revised['scenarios'])-100)>1e-8:raise ValueError('Revision probabilities do not sum100')
        screenplay.install_state(self.s,revised,self.b['days'][t],at,identity,{})
        self.model_plan=revised

    def run_session(self,t,day,reader,review):
        self.open();self.plan(t-1,day,review=review);self.before_session(t);self.day_open(t);self.current_t=t
        self.s['permissions']=self.permissions(t,[dict(symbol=a) for a in self.plan_key['candidate_symbols']])
        assets=sorted(set(self.plan_key['candidate_symbols'])|{l['symbol'] for l in self.s['lots']})
        windows={a:reader.read(a,t) for a in assets};starts=defaultdict(list);ends=defaultdict(list);observations=defaultdict(list)
        for asset,(native,scores) in windows.items():
            for row in native.to_dict('records') if len(native) else []:observations[row['timestamp'].isoformat()].append((asset,row))
            for side,score in scores.items():
                for row in score.to_dict('records'):
                    starts[row['bar_start'].isoformat()].append((side,asset,row));ends[row['timestamp'].isoformat()].append((side,asset,row))
        points={iso(day,p) for p in screenplay.CHECKPOINTS}
        for at in sorted(set(starts)|set(ends)|set(observations)|set(self.market_points(t))|points):
            shared=bool((self.s.get('screenplay_plan') or {}).get('compiler_version'))
            if shared:self.observe(t,at,observations.get(at,[]))
            for side,asset,row in sorted(ends.get(at,[]),key=lambda x:(x[1],x[0])):self.end_bar(t,side,asset,row)
            if not shared:self.observe(t,at,observations.get(at,[]))
            if at in points:self.revision(t,at)
            for side,asset,row in sorted(starts.get(at,[]),key=lambda x:(x[1],x[0])):self.start_bar(t,side,asset,row)
        return self.close_day(t)

    def run_exam(self,reader,until=None):
        self.validation_window=None;review={k:v for k,v in self.reviews[-1].items() if k!='day'} if self.reviews else {}
        self.research_reader=reader;reader.audit[:0]=self.reused_sources
        for t,day in enumerate(self.b['days']):
            if not self.period[0]<=day<=self.period[1]:continue
            if self.resume_from and day<self.resume_from:continue
            if until and day>until:break
            if getattr(self,'warnings_only',False):
                stop=self.out/'failure-threshold.json'
                if stop.exists():return dict(status='stopped_attention',reason=json.loads(stop.read_text('utf8')),sessions=len(self.equity),through=self.equity[-1]['day'] if self.equity else None)
            try:review=self.run_session(t,day,reader,review)
            except Exception as exc:
                if not getattr(self,'unattended',False):raise
                if getattr(self,'warnings_only',False):
                    from model_exam_repair import JSONConversionFailure,ComparisonStopped
                    if isinstance(exc,ComparisonStopped):return dict(status='stopped_attention',reason=str(exc),sessions=len(self.equity),through=self.equity[-1]['day'] if self.equity else None)
                    if not isinstance(exc,JSONConversionFailure):raise
                review=self.skip_session(t,day,exc)
            if not getattr(self,'unattended',False):print(compact(dict(day=day,sessions=len(self.equity),trades=len(self.trades),equity=self.equity[-1]['equity'],model_calls=len(self.model_calls))),flush=True)
            if len(self.equity)%20==0:
                from model_exam_usage import write
                peak=1e7;drawdown=0.
                for row in self.equity:peak=max(peak,row['equity']);drawdown=max(drawdown,1-row['equity']/peak)
                checkpoint=write(self.out,day,len(self.equity),performance=dict(net_return=self.equity[-1]['equity']/1e7-1,max_drawdown=drawdown,trades=len(self.trades),**self.checkpoint_performance()))
                print(compact(checkpoint),flush=True)
                with (self.out/'checkpoints.jsonl').open('a',encoding='utf8') as stream:stream.write(compact(checkpoint)+'\n')
                if getattr(self,'warnings_only',False):
                    from model_replay_runtime import failure_window
                    window=failure_window(self.reviews,self.out)
                    if window['failure_rate']>.10:
                        result=dict(status='stopped_attention',version=self.version,through=day,sessions=len(self.equity),**window,warnings_count=sum(r.get('warnings_count',0) for r in self.reviews),reason='本版修复后失败率超过10%，仅停本版；历史失败单列')
                        atomic_json(stop,result);atomic_json(self.out/'progress.json',result);print(compact(result),flush=True);return result
        if until and until<self.period[1]:
            result=dict(status='bounded_segment_complete',through=self.equity[-1]['day'],sessions=len(self.equity),model_calls=len(self.model_calls))
            atomic_json(self.out/'progress.json',result);return result
        if self.period[1]=='2026-10-30':self.final_reconcile()
        stats=self.report([],reader)
        for field in ('parameters','parameter_schedule','candidate_count','candidate_counts','eligible_signal_close_plans',
                'eligible_by_type','triggers','incomplete_buy_types','consumer_calls'):
            stats.pop(field,None)
        plans=[json.loads((self.out/'plans'/f"{row['day']}.json").read_text('utf8')) for row in self.equity]
        stats.update(decision_days=len(plans),candidate_pool_stockdays=sum(len(p['key']['candidate_symbols']) for p in plans),
            planned_market_buy_actions=sum(a['action'] in ('buy','add') for p in plans for b in p['answer']['scenarios'] for a in b['actions']),
            market_context_parameter_source='task② rolling/fits.json; each quarter uses its prior-three-year winner only for observed mainline proxies')
        stats.update(model_calls=len(self.model_calls),training_account_runs=0,test_period_account_runs=1,scope='v31 staged model retrospective exam',
            model='mimo-v2.6-pro',thinking='enabled',max_completion_tokens=MAX_OUTPUT,timeout_seconds=300,working_cutoff_month='2025-12',knowledge_cutoff_verified=False,
            mechanical_comparison='frozen task② winner, stock12%/theme30%; model uses v31 5→15→30%,theme60%',
            template_scope='v31 learned general method applied retrospectively; J same-day and later messages withheld')
        failed=sum(bool(r.get('session_error')) for r in self.reviews)
        stats.update(failed_sessions=failed,successful_sessions=len(self.equity)-failed,status='complete_with_errors' if failed else 'complete')
        atomic_json(self.out/'summary.json',stats);atomic_json(self.out/'model-usage.json',self.model_calls)
        pd.DataFrame(self.reviews).to_csv(self.out/'daily-reconciliation.csv',index=False,encoding='utf-8-sig')
        return stats

    def final_reconcile(self):
        answer=self.review_commentary({k:v for k,v in self.reviews[-1].items() if k!='day'},self.period[1]+'-final-review')
        atomic_json(self.out/'final-review.json',answer)

    def review_commentary(self,review,identity):
        system='''这是已结束交易日的收盘对账，只补文字，不生成或修改买卖计划。只据输入的当时认法、个股收盘反馈和账户结果，输出JSON四字段：actual_scenario、recognition_verdict、basis、execution_verdict。每项一句；没有市场剧本匹配可填null，依据不足明确写未知并在basis解释。区分条件认法成立与故事判断成立；不能改写账目，不能把未成交正向价格机会当可兑现净收益。不要猜匿名代码和日期。'''
        payload=dict(account_reconciliation=review)
        if len((system+compact(payload)).encode('utf8'))>15000:raise ValueError('Final reconciliation exceeds15KB')
        for attempt in range(2):
            call_id=identity+f'-{attempt}'
            answer,record=self.call(self.out,call_id,system,payload);self._register_call(call_id,record)
            if all(k in answer for k in ('actual_scenario','recognition_verdict','basis','execution_verdict')) and answer.get('basis'):
                return answer
            payload['format_correction']='必须有actual_scenario/recognition_verdict/basis/execution_verdict四字段，basis解释依据；无匹配可用null。'
        raise ValueError('Final review did not satisfy its four-field schema')


def run(end='2026-10-30',root=OUT,*,resume=False,until=None,calibrate=False):
    if calibrate:
        if until not in (None,'2024-01-04'):raise ValueError('Calibration is exactly the first three trading days')
        until='2024-01-04'
    else:
        probe=json.loads(PROBE.read_text('utf8'))
        if probe.get('thinking')!='enabled' or probe.get('samples')!=50 or probe.get('identifiable_warning'):
            raise ValueError('Matching thinking-mode fifty-case anonymity probe is incomplete or shows identifiable evidence')
    b,_,_,cutoff=inputs();account=ModelAccount(b,root,cutoff,end=end,resume=resume)
    reader=minutes(b,cutoff,('2024-01-01',end))
    try:
        result=account.run_exam(reader,until=until)
        if result.get('status')!='bounded_segment_complete':
            from model_exam_report import write
            result['report']=write(root)
        return result
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info());account.cm=None


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--end',default='2026-10-30');parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--until');parser.add_argument('--resume-ended-account',action='store_true');parser.add_argument('--calibrate-three-days',action='store_true')
    args=parser.parse_args();print(compact(run(args.end,args.out,resume=args.resume_ended_account,until=args.until,calibrate=args.calibrate_three_days)))
