"""Fixed-p00, continuous 2021--2023 research account using the real ledger.

Original rule_trader/production/bridge/RevisionPolicy own proposals and exits;
Ledger owns cash, lots, costs and trades. This adapter schedules native closed
observations and subsequent adverse 1m/5m crossing bars. It is a historical
research matcher, not a live source execution certificate or a parameter fit.
"""
from collections import Counter, defaultdict
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
import argparse
import json
import math
import sqlite3
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE.parents[1]),str(HERE)]
from trader import policy29
from trader.ledger import Ledger,execution_permissions,FeeModel as RuntimeFeeModel,packed
from trader.intraday import _size,match_price
from trader.rule_trader import propose_actions
from trader.rule29.bridge import trader_candidates
from trader.rule29.production import enrich
from engine import Parameters,BUY_TYPES,volume_regime
from entry_events import KINDS,trigger
from entry_training_audit import LocalResearchMinutes,enumerate_plans,raw_event_frame,fallback_metadata,scoring_frame,TRAIN
from feedback_floor import existing_comparable_keys,empty_packet
from revised_exam import prepare,RevisionPolicy
from rolling import parameter_grid
from observation import TZ,atomic_json,clean

OUT=HERE/'daily_exam_v2/entry-audit/account-training-p00'
BOOK='trader-rule-v1'
FEE_SCHEDULE_VERSION='cn-stock-transfer-20220429-v1'
EXCLUDED={'SZ000333','SZ000921','SH600060','SH600336','SH600261'}
KEYS=('open','high','low','close','factor','upper','lower')
INCOMPLETE={
    'ordinary_tail':'逐笔分歧回流/轮动预案、窗口限价及次晨卖法已接；无当时预期和目标记录的历史资格仍未知，未做全候选枚举。',
    'ice_repair_first_board':'节点先后、首板触发及晋级/断板卖法已接；冰点/回暖节点语义仍须具体带读，未将人工例证节点当历史识别结果。',
    'midline_good_price':'逐笔价格与长期结构谓词已接，未默认MA250；新仓好价格和长期结构锚的语义仍待带读，未将前日低点例证推广为通用规则。',
}


def iso(day,clock):return f'{day}T{clock}:00+08:00'
def finite(x):return bool(np.isfinite(x) and x>0)


class OriginalTrainingFees(RuntimeFeeModel):
    """Historical stock transfer rates, including the 2022-04-29 reduction."""
    def calculate(self,day,side,price,quantity):
        if day>='2022-07-01':return super().calculate(day,side,price,quantity)
        value=float(price)*float(quantity)
        transfer=.00002 if day<'2022-04-29' else .00001
        return dict(commission=round(max(self.minimum,value*self.commission_rate),2),
            stamp_tax=round(value*.001,2) if side=='SELL' else 0.,transfer_fee=round(value*transfer,2))


class TrainingLedger(Ledger):
    """Same cash/inventory engine, with a process-local historical fee adapter."""
    def _fill(self,*args,**kwargs):
        from trader import ledger as module
        previous=module.FeeModel
        try:
            module.FeeModel=OriginalTrainingFees
            return super()._fill(*args,**kwargs)
        finally:module.FeeModel=previous


def all_plans(b,p,*,diagnosis=None,date_range=TRAIN,pair=0):
    plans,counts=enumerate_plans(b,p,include_unreachable=True,observations=diagnosis,date_range=date_range,pair=pair)
    dates={d:t for t,d in enumerate(b['days'])};names={s:j for j,s in enumerate(b['symbols'])}
    topics={s:j for j,s in enumerate(b['topics'])}
    diagnosis=pd.read_csv(HERE/'daily_exam_v2/candidate-diagnosis-2021-2023.csv') if diagnosis is None else diagnosis
    dips=diagnosis.loc[diagnosis.pair.eq(pair)&diagnosis.recognition_role.eq('previous_day_leader')]
    # Keep every diagnosed row, including absent identities and failed gates.
    for r in dips.to_dict('records'):
        t=dates[r['day']]
        if t+1>=len(b['days']) or not date_range[0]<=b['days'][t+1]<=date_range[1]:continue
        pooling=r['mainline_state']=='主升' and b['short_theme_share'][t,topics[r['tag']]]>b['short_theme_share'][t-1,topics[r['tag']]]
        regime=volume_regime(dict(turnover_ratio60=float(b['volume_ratio'][t])),p)
        volume_ok=bool(r['volume_reference_pass']) if p.volume_low==.8 else regime is not None and (regime!='地量' or pooling)
        plans.append(dict(card_id='divergence_dip',symbol=r['symbol'] if pd.notna(r['symbol']) else None,
            tag=r['tag'],signal_day=r['day'],entry_day=b['days'][t+1],active_after=iso(b['days'][t+1],'09:15'),
            eligible_signal_close_plan=bool(r['setup_pass_before_unsupported_N'] and volume_ok),
            signal_mainline_state=r['mainline_state'],financial_pass=bool(r['financial_pass']),
            signal_label_usable=bool(r['current_member']),signal_or_listing_height=r['signal_or_listing_height'],
            first_fail=r['first_fail'] if pd.notna(r['first_fail']) else None,
            source_cohort='all fixed-pair previous-day-leader diagnosis rows; no N entry gate',
            setup_pass_before_volume=bool(r['setup_pass_before_unsupported_N'])))
    for i,plan in enumerate(plans):
        plan['plan_id']=f'train-{i:05d}';t=dates[plan['signal_day']];symbol=plan['symbol'];k=topics[plan['tag']]
        plan['signal_index']=t;plan['entry_index']=dates[plan['entry_day']]
        plan.setdefault('signal_mainline_state',{0:'观察',1:'启动',2:'主升',3:'分歧',4:'退潮'}[int(b['state'][pair,t,k])])
        plan.setdefault('signal_label_usable',True)
        plan['fixed_existing_exclusion']=symbol in EXCLUDED or plan.get('first_fail')=='fixed_existing_exclusion'
        plan['pooling']=bool(plan['signal_mainline_state']=='主升' and t and b['theme_share'][t,k]>b['theme_share'][t-1,k])
        if symbol in names:
            j=names[symbol];factor=b['data']['factor'][t,j]
            plan['signal_high_raw']=float(b['data']['high'][t,j]/factor)
            plan['signal_close_raw']=float(b['data']['close'][t,j]/factor)
        plan['candidate_status']='signal_eligible_waiting_event' if plan['eligible_signal_close_plan'] else 'signal_ineligible'
    plans.sort(key=lambda r:(r['entry_day'],str(r['symbol']),r['card_id'],r['tag']))
    counts['divergence_diagnosis_candidates']=len(dips)
    counts['divergence_signal_eligible']=sum(r['eligible_signal_close_plan'] for r in plans if r['card_id']=='divergence_dip')
    return plans,counts


def measured_candidate(b,plan,p,*,trigger_at=None,limit=None,parameter_id='p00'):
    """Run the actual production adapter on signal-close facts, not day highs."""
    symbol=plan['symbol']
    if symbol is None:return None
    t=plan['signal_index'];j=b['symbols'].index(symbol);D=b['data']
    frame=pd.DataFrame({k:[float(D[k][t,j])] for k in ('open','high','low','close','factor')},index=[symbol])
    frame['prev_close']=D['close'][t-1,j] if t else np.nan
    market=SimpleNamespace(days=b['days'],symbols=b['symbols'],data=D,_dates={d:i for i,d in enumerate(b['days'])})
    topic=dict(name=plan['tag'],state=plan['signal_mainline_state'],state_inputs=dict(previous_leader_symbol=symbol),
        observed_subset_metrics=dict(share=0.),state_scenarios=[],directional_inputs=dict(share_rising=plan['pooling']))
    stock=dict(symbol=symbol,selected_tag=plan['tag'],signal_label_usable=plan['signal_label_usable'],
        financial=dict(not_dragging=plan['financial_pass']),fixed_existing_exclusion=plan['fixed_existing_exclusion'],
        membership_day_daily_board_height=plan.get('signal_or_listing_height',plan.get('listing_age_at_signal',0)))
    setups=None
    if plan['card_id']!='divergence_dip':
        setups={symbol:dict(plan.get('conditional_setup') or {},card_id=plan['card_id'],buy_type=KINDS[plan['card_id']],trigger_met=trigger_at is not None,
            trigger_at=trigger_at,entry_limit=limit,source_evidence=(plan.get('conditional_setup') or {}).get('source_evidence') or f"{plan['plan_id']}: prior-close plan; native closed event {trigger_at}",
            board_trigger_observed=trigger_at is not None,pooling=plan['pooling'])}
    selection=dict(parameter_id=parameter_id,parameters=asdict(p))
    enrich([stock],[topic],market,frame,plan['signal_day'],selection,dict(turnover_ratio60=float(b['volume_ratio'][t])),intraday_setups=setups)
    if plan['card_id']=='divergence_dip' and stock.get('buy_type') is None:return None
    if plan['card_id']=='divergence_dip':
        # Preserve all previously diagnosed gates, including dated membership.
        missing=list(stock.get('missing',[]))
        if plan.get('first_fail'):missing.append(plan['first_fail'])
        if missing:stock.update(missing=sorted(set(missing)),ready=False,eligible=False,watch_only=True)
        if limit is not None:stock['entry_limit']=limit
    return stock


class Minutes:
    def __init__(self,b,cutoff,*,date_range=TRAIN):
        self.b=b;self.cutoff=cutoff;self.reader=LocalResearchMinutes(cutoff,date_range=date_range);self.keys,self.inventory=existing_comparable_keys()
        self.names={s:j for j,s in enumerate(b['symbols'])};self.audit=[]
        # Reuse the two explicit source deliveries, without changing strategy
        # eligibility or consuming their posthoc no-trading explanations.
        from trader.data.sources.local_minutes.scoring_view import TRAINING_EXIT,TRAINING_CHAIN_EXIT
        self.exit_source_keys={};self.exit_window_keys=set()
        for directory in (TRAINING_EXIT,TRAINING_CHAIN_EXIT):
            path=directory/'available-keys.csv'
            if not path.exists():continue
            body=path.read_bytes();rows=pd.read_csv(path).to_dict('records')
            accepted={(r['symbol'],r['day']):dict(r,delivery_batch=directory.name) for r in rows
                      if pd.Timestamp(r['observed_at'])<=pd.Timestamp(cutoff)}
            self.exit_source_keys.update(accepted);self.exit_window_keys.update(accepted)
            self.inventory.append(dict(path=str(path),sha256=sha256(body).hexdigest(),
                accepted_keys_at_cutoff=len(accepted),scope='native exit-source windows only; no-trading classifications are not trading signals'))
        path=TRAINING_CHAIN_EXIT/'no-trading-keys.csv'
        if path.exists():
            # Index the one requested empty window, using keys/time only.
            # Its reason remains posthoc; the raw reader decides availability.
            rows=pd.read_csv(path,usecols=['symbol','day','observed_at','evidence_received_at']).to_dict('records')
            accepted={(r['symbol'],r['day']) for r in rows if pd.Timestamp(
                r['observed_at'] if pd.notna(r['observed_at']) else r['evidence_received_at'])<=pd.Timestamp(cutoff)}
            self.exit_window_keys.update(accepted)
            self.inventory.append(dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),
                accepted_keys_at_cutoff=len(accepted),scope='requested empty window index only; no reason or price supplied to strategy'))
        self.keys.update(self.exit_window_keys)

    def read(self,symbol,t):
        from trader.data.sources.local_minutes.scoring_view import read_scoring_window
        day=self.b['days'][t];j=self.names[symbol]
        expected={k:float(self.b['data'][k][t,j]) for k in KEYS}
        native,meta=self.reader.read(symbol,day,expected)
        # Only pre-existing comparable reader windows need a second path.
        packets={side:read_scoring_window(symbol,day,day,side=side,as_of=self.cutoff,
            decision_at=iso(day,'09:15')) if (symbol,day) in self.keys else empty_packet() for side in ('buy','sell')}
        if native.empty:
            native,name=raw_event_frame(packets['buy']);meta=fallback_metadata(native,name,packets['buy'],meta)
        if (symbol,day) in self.exit_source_keys:
            meta['exit_source_delivery']=self.exit_source_keys[(symbol,day)]
        self.audit.append(dict(symbol=symbol,day=day,native_rows=len(native),**meta))
        # Retain a bounded original-file cache, not an unbounded full-universe copy.
        while len(self.reader.cache)>64:self.reader.cache.pop(next(iter(self.reader.cache)))
        if native.empty:return native,dict(buy=pd.DataFrame(),sell=pd.DataFrame())
        scores={}
        for side,packet in packets.items():
            if len(packet['frame']):scores[side]=scoring_frame(native,packet,side)
            else:
                scores[side]=native.loc[native.input_valid&native.volume_native.gt(0)].copy()
                scores[side]['volume_native']=scores[side]['volume_shares']
        return native,scores


def available(lots,day):
    return sum(l['quantity'] for l in lots if l['buy_day']<day and l.get('available_day',l['buy_day'])<=day)


def reserved_state(s,attempts):
    """Reserve at bar start without learning whether that future bar crosses."""
    virtual=deepcopy(s)
    for a in attempts.values():
        if a['side']!='buy' or a['quantity']<=0:continue
        q=a['quantity'];price=a['price'];order=a['order']
        virtual['cash']-=q*price+a['fee']
        virtual['lots'].append(dict(symbol=order['symbol'],sleeve=order['sleeve'],quantity=q,
            cost=q*price+a['fee'],buy_day=a['day'],origin=order))
        virtual['marks'][order['symbol']]=dict(price=price)
    return virtual


def breakeven_limit(lots,day):
    """Smallest tick covering remaining cost and the original actual sell fees."""
    q=sum(l['quantity'] for l in lots);basis=sum(l['cost'] for l in lots)
    ticks=max(1,math.ceil((basis/q)*100-1e-8))
    while True:
        price=ticks/100
        fees=OriginalTrainingFees().calculate(day,'SELL',price,Decimal(str(q)))
        if q*price-sum(fees.values())-round(q*price*.001,2)>=basis-1e-8:return price
        ticks+=1


class TrainingAccount:
    def __init__(self,b,p,out,cutoff,*,period=TRAIN,parameter_id='p00'):
        self.b=b;self.p=p;self.out=Path(out);self.cutoff=cutoff;self.policy=RevisionPolicy();self.period=period
        self.parameter_id=parameter_id;self.parameter_schedule=[]
        self.names={s:j for j,s in enumerate(b['symbols'])};self.dates={d:t for t,d in enumerate(b['days'])}
        self.ledger=TrainingLedger(self.out/'training.sqlite',b.get('execution_calendar',b['days']),mode='rehearsal',account_directory=self.out/'account-lock')
        if (self.out/'summary.json').exists():raise ValueError('Completed training account exists; inspect it, do not rerun')
        first=next(day for day in b['days'] if period[0]<=day<=period[1])
        self.ledger.init(BOOK,iso(first,'09:00'))
        with self.ledger.write() as db:
            old=self.ledger._get(db,BOOK)
            if old['last_decision'] or old['close_days']:raise ValueError('Existing run is not empty; resume its original handle/state')
        self.cm=None;self.db=None;self.s=None;self.orders=[];self.trades=[];self.equity=[];self.positions=[];self.rejections=[];self.transitions=[];self.corporate=[]
        self.serial=0;self.calls=Counter();self.attempts={};self.failures=Counter()
        self.resume_from=None;self.continuation=None;self.daily_gaps=[]

    def reuse_prefix(self,source,from_day,plans,minutes):
        """Continue a corrected suffix from the last unaffected original close."""
        source=Path(source)
        if source.resolve()==self.out.resolve():raise ValueError('Original diagnostic must remain intact')
        if not ((source/'summary.json').exists() or (source/'failure.json').exists()):raise ValueError('Confirm the original handle ended before continuation')
        cutoff=iso(from_day,'00:00')
        with closing(sqlite3.connect('file:'+(source/'training.sqlite').resolve().as_posix()+'?mode=ro',uri=True)) as old:
            row=old.execute("SELECT at,state FROM history WHERE id=? AND kind='CLOSE' AND at<? ORDER BY at DESC,seq DESC LIMIT 1",(BOOK,cutoff)).fetchone()
            if row is None:raise ValueError('No unaffected close to reuse')
            state=json.loads(row[1]);prefix_day=row[0][:10]
            with self.ledger.write() as db:
                db.execute('UPDATE books SET state=? WHERE id=?',(packed(state),BOOK))
                db.execute('DELETE FROM history WHERE id=?',(BOOK,))
                db.executemany('INSERT INTO history(id,at,kind,state) VALUES(?,?,?,?)',old.execute('SELECT id,at,kind,state FROM history WHERE id=? AND at<=? ORDER BY seq',(BOOK,row[0])).fetchall())
                decisions=old.execute('SELECT book,id,body FROM decisions WHERE book=?',(BOOK,)).fetchall()
                decisions=[r for r in decisions if json.loads(r[2])['decided_at']<cutoff]
                db.executemany('INSERT INTO decisions VALUES(?,?,?)',decisions)
                db.executemany('INSERT INTO trades(book,day,body) VALUES(?,?,?)',old.execute('SELECT book,day,body FROM trades WHERE book=? AND day<=? ORDER BY seq',(BOOK,prefix_day)).fetchall())
        self.serial=max((int(r[1].rsplit('-',1)[1]) for r in decisions),default=0)
        if (source/'orders.json').exists():
            self.orders=[r for r in json.loads((source/'orders.json').read_text('utf8')) if r['execute_day']<from_day]
            self.trades=[r for r in json.loads((source/'trades.json').read_text('utf8')) if r['day']<from_day]
            self.corporate=[r for r in json.loads((source/'corporate-actions.json').read_text('utf8')) if r['day']<from_day]
            self.daily_gaps=[r for r in json.loads((source/'missing-daily-prices.json').read_text('utf8')) if r['day']<from_day]
            for filename,target in [('equity.csv','equity'),('positions-by-day.csv','positions'),('order-transitions.csv','transitions')]:
                f=pd.read_csv(source/filename,float_precision='round_trip');clock='at' if target=='transitions' else 'day'
                setattr(self,target,clean(f.loc[f[clock].str[:10].lt(from_day)].to_dict('records')))
            minutes.audit=[r for r in json.loads((source/'source-windows.json').read_text('utf8')) if r['day']<from_day]
            known={r['plan_id']:r for r in clean(pd.read_csv(source/'candidates.csv').to_dict('records')) if r['entry_day']<from_day}
            for p in plans:
                if p['plan_id'] in known:p.update(known[p['plan_id']])
        else:
            # The first process failed after 564 closes before writing exports.
            # Cash, trades and daily inventories already exist in its real DB.
            with closing(sqlite3.connect('file:'+(source/'training.sqlite').resolve().as_posix()+'?mode=ro',uri=True)) as old:
                history=[(at,kind,json.loads(body)) for at,kind,body in old.execute('SELECT at,kind,state FROM history WHERE id=? AND at<=? ORDER BY seq',(BOOK,row[0]))]
                self.trades=[json.loads(r[0]) for r in old.execute('SELECT body FROM trades WHERE book=? AND day<=? ORDER BY seq',(BOOK,prefix_day))]
            for t,events in self.b['corporate']['ex'].items():
                if self.b['days'][t]>=from_day:continue
                for e in events:
                    captured=state['entitlements'].get(str(e['id']),[])
                    if captured:self.corporate.append(dict(day=self.b['days'][t],symbol=self.b['symbols'][e['j']],event_id=e['id'],
                        cash_claim=sum(l['quantity'] for l in captured)*e['cash'],
                        bonus=sum(math.floor(l['quantity']*e['bonus']+1e-8) for l in captured),listing_index=e['listing']))
            seen={o['id']:o for _,_,s in history for o in s['orders']};trades={r['order_id']:r for r in self.trades}
            for _,identity,body in decisions:
                d=json.loads(body)
                for i,action in enumerate(d['actions']):
                    o=dict(action,id=identity+':'+str(i),decision_id=identity,decided_at=d['decided_at'],rules_version=d['rules_version'],execute_day=d['execute_day'],status='expired')
                    o.update(seen.get(o['id'],{}));trade=trades.get(o['id'])
                    if trade:o.update(status='filled',filled_at=trade['recorded_at'],actual_quantity=trade['quantity'],fill_price=trade['price'])
                    else:o.update(status='original_prefix_day_order_ended_without_fill',expiry_reason='immutable DB confirms no fill; exact cancel/expiry detail was not exported')
                    self.orders.append(o)
            for at,kind,s in history:
                if kind!='CLOSE':continue
                day=at[:10]
                self.equity.append(dict(day=day,cash=s['cash'],market_value=sum(p['market_value'] for p in s['positions']),receivable=s['receivable'],equity=s['known_equity'],fees=s['fees'],positions=len(s['positions'])))
                for p in s['positions']:
                    lots=[l for l in s['lots'] if (l['symbol'],l['sleeve'])==(p['symbol'],p['sleeve'])]
                    self.positions.append({**p,'day':day,'sellable':available(lots,day)})
            by_plan={o.get('training_plan_id'):o for o in self.orders if o['action'] in ('buy','add')}
            for p in plans:
                if p['entry_day']>=from_day:continue
                o=by_plan.get(p['plan_id'])
                if o:
                    p.update(o['training_setup']);p.update(order_id=o['id'],candidate_status='original_prefix_order_reused')
                elif p['eligible_signal_close_plan']:p['candidate_status']='unaffected_prefix_no_order_in_original_DB; trigger_audit_not_exported_before_failure'
            needed={(p['symbol'],p['entry_day']) for p in plans if p['eligible_signal_close_plan'] and p['symbol'] and p['entry_day']<from_day}
            prior_assets=set()
            for at,kind,s in history:
                if kind!='CLOSE':continue
                current={p['symbol'] for p in s['positions']}
                needed.update((asset,at[:10]) for asset in current|prior_assets)
                prior_assets=current
            needed.update((r['symbol'],r['day']) for r in self.trades)
            windows={key:minutes.read(key[0],self.dates[key[1]]) for key in sorted(needed,key=lambda x:(x[1],x[0]))}
            for p in plans:
                if p['entry_day']>=from_day or not p['eligible_signal_close_plan'] or not p['symbol']:continue
                native,scores=windows[(p['symbol'],p['entry_day'])];t=self.dates[p['entry_day']];j=self.names[p['symbol']];factor=self.b['data']['factor'][t,j]
                if p['card_id']=='divergence_dip':p.update(trigger_at=p['active_after'],reference_raw=round(p['signal_close_raw'],2))
                else:p.update(trigger(p,native,scores['buy'],self.b['data']['upper'][t,j]/factor,self.b['data']['lower'][t,j]/factor))
                p['native_rows']=len(native)
            order_map={o['id']:o for o in self.orders}
            for r in self.trades:
                o=order_map[r['order_id']];r.update(buy_day=o['training_setup']['entry_day'],origin_order_id=o.get('origin_order_id'),training_plan_id=o.get('training_plan_id'))
                score=windows[(r['symbol'],r['day'])][1][r['side']]
                bar=score.loc[score.timestamp.eq(pd.Timestamp(r['recorded_at']))]
                if len(bar)!=1:raise ValueError('Cannot recover original prefix fill bar')
                bar=bar.iloc[0]
                r.update(bar_start=bar.bar_start.isoformat(),bar_low=float(bar.low),bar_high=float(bar.high),interval_minutes=int(bar.interval_minutes),native_source_execution_certified=False)
            for o in self.orders:
                self.transitions.extend([dict(order_id=o['id'],at=o['decided_at'],status='pending',reason='original_prefix_immutable_decision'),
                    dict(order_id=o['id'],at=o.get('filled_at',iso(o['execute_day'],'15:00')),status=o['status'],reason='original_prefix_trade_or_day_validity')])
        self.resume_from=from_day
        self.continuation=dict(original=str(source),unaffected_through=prefix_day,recomputed_from=from_day,
            reason='fresh next-session evaluation omitted a board already broken at its entry-day close; never roll an invalid T0 instruction',
            reused_sessions=len(self.equity),reused_trades=len(self.trades),reused_orders=len(self.orders),
            original_diagnostic_preserved=True,parameters_changed=False)
        if not (source/'orders.json').exists():self.continuation['prefix_auxiliary_audit']='cash/trades/equity from immutable DB; lost native/trigger/fill-bar audit recovered for prefix stockdays only; original bar-attempt counters and exact unfilled cancellation details unavailable'
        elif 'floating-restored daily bands' in json.loads((source/'summary.json').read_text('utf8')).get('validity',''):
            self.continuation['reason']='normalize restored daily price bands to actual one-cent yuan ticks before runtime comparison; no OHLC, threshold or parameter change'

    def open(self):
        self.cm=self.ledger.write();self.db=self.cm.__enter__();self.s=self.ledger._get(self.db,BOOK)
        self.s.setdefault('training_positions',{})

    def flush(self,at,kind='RESEARCH_EVENT'):
        self.ledger._save(self.db,self.s,at,kind);self.cm.__exit__(None,None,None);self.cm=None

    def queue(self,at,actions,permissions,signal_day):
        if not actions:return []
        self.serial+=1;identity=f'train-{self.parameter_id}-{self.serial:05d}'
        self.flush(at)
        body=self.ledger.queue_decision(BOOK,identity,at,actions,'rule29-training-native-v1',
            permissions=permissions,signal_day=signal_day,execute_day=at[:10],
            input_ref=dict(scope='declared_historical_window',period=self.period,parameter_id=self.parameter_id,model_calls=0))
        self.open();self.calls['ledger.queue_decision']+=1
        result=[o for o in self.s['orders'] if o['decision_id']==identity]
        for o in result:self.transitions.append(dict(order_id=o['id'],at=at,status=o['status'],reason='queued'))
        return result

    def permissions(self,t,candidates=()):
        liquidity={}
        for asset in set(self.names)&(set(c['symbol'] for c in candidates)|set(l['symbol'] for l in self.s['lots'])):
            j=self.names[asset];a=self.b['data']['amount'][max(0,t-5):t,j]
            liquidity[asset]=dict(amount5_mean_yuan=float(np.mean(a)) if len(a)==5 and np.isfinite(a).all() else None)
        return execution_permissions(dict(policy_version=policy29.VERSION,candidates=list(candidates),stock_liquidity=liquidity,
            restrictions=dict(excluded_stocks=sorted(EXCLUDED)),information_cutoff=iso(self.b['days'][t],'09:15')),short_ready=True)

    def entries(self,at,plans):
        t=self.dates[at[:10]];candidates=[];lookup={}
        held={l['symbol'] for l in self.s['lots']}
        for plan in plans:
            c=measured_candidate(self.b,plan,self.p,trigger_at=plan['trigger_at'],limit=plan['reference_raw'],parameter_id=self.parameter_id)
            self.calls['production.enrich']+=1
            if c is None or not c.get('ready'):
                plan.update(candidate_status='production_watch',production_missing=c.get('missing') if c else ['measured_setup'])
                continue
            rows=trader_candidates([c],self.p,selected_parameter_id=self.parameter_id,mode='paper');self.calls['bridge.trader_candidates']+=1
            candidates.extend(rows);lookup[(plan['symbol'],KINDS[plan['card_id']])]=plan
            plan['candidate_status']='rule_no_new_order_same_symbol_or_priority'
        permissions=self.permissions(t,candidates)
        context=dict(policy_version=policy29.VERSION,candidates=candidates,account=self.ledger._view(self.s,at[:10]),
            stock_liquidity=permissions['stock_liquidity'],restrictions=permissions['restrictions'])
        actions=propose_actions(context,short_ready=True);self.calls['rule_trader.propose_actions']+=1
        buys=[a for a in actions if a['action'] in ('buy','add')]
        for plan in plans:
            if plan['symbol'] in held:plan['candidate_status']='held_symbol_retained_no_new_order'
        for a in buys:
            plan=lookup[(a['symbol'],a['buy_type'])]
            a['training_plan_id']=plan['plan_id'];a['training_setup']=deepcopy(plan)
            plan['candidate_status']='pending_order';plan['order_activated_at']=at
        queued=self.queue(at,buys,permissions,min(p['signal_day'] for p in plans))
        for o in queued:
            plan=next(p for p in plans if p['plan_id']==o['training_plan_id']);plan['order_id']=o['id']

    def groups(self):
        groups=defaultdict(list)
        for lot in self.s['lots']:groups[lot['origin']['id']].append(lot)
        return groups

    def exit(self,origin,lots,t,at,**event):
        day=self.b['days'][t];meta=self.s['training_positions'][origin]
        if meta.get('exit_active_day')==day:return
        p=dict(kind=meta['kind'],buy=meta['buy_index'],quantity=sum(l['quantity'] for l in lots),
            sellable_quantity=available(lots,day),selected_parameters=self.p,
            exit_conditions=lots[0]['origin'].get('exit_conditions',{}))
        e=dict(day=day,timestamp=at,holding_session=t-meta['buy_index'],**event)
        self.policy.sell_decision(self.b,p,self.names[lots[0]['symbol']],t,0.,'hold',None,event=e)
        self.calls['RevisionPolicy.sell_decision']+=1;intent=p['last_exit_intent']
        if intent['status']!='sell_proposal':return
        original=lots[0]['origin']
        a={k:deepcopy(original[k]) for k in ('symbol','sleeve','policy_version','buy_type','entry_type',
            'pattern_id','theme_id','training_plan_id','training_setup','exit_contract','exit_conditions','source_refs','exit_plan') if k in original}
        a.update(action='sell',target_weight=0.,limit_price=float(intent['limit']),order_type='limit',
            reason=intent['reason'],requested_quantity=intent['requested_quantity'],origin_order_id=origin,
            execution_window='any',exit_rules={},references=original.get('references',[]))
        a.pop('execution',None);a.pop('budget_equity',None)
        self.queue(at,[a],self.permissions(t),day)
        meta=self.s['training_positions'][origin]
        meta.update(exit_active_day=day,exit_intent_reason=intent['reason'],exit_limit=float(intent['limit']))

    def mark(self,symbol,price,at):
        if finite(price):self.s['marks'][symbol]=dict(price=float(price),known_at=at,source='completed_native_or_known_daily_price')

    def day_open(self,t):
        day=self.b['days'][t];self.open();self.s['permissions']=self.permissions(t)
        for e in self.b['corporate']['ex'].get(t,[]):
            captured=self.s['entitlements'].get(str(e['id']),[])
            if not captured:continue
            asset=self.b['symbols'][e['j']];cash=sum(l['quantity'] for l in captured)*e['cash']
            if cash:self.s['claims'][str(e['id'])]=dict(amount=cash,payment_date=self.b['days'][e['pay']] if e['pay']<len(self.b['days']) else '9999-12-31',symbol=asset)
            live=[l for l in self.s['lots'] if l['symbol']==asset];q=sum(l['quantity'] for l in live)
            if q and cash:
                for l in live:l['cost']-=cash*l['quantity']/q
            for lot in captured:
                bonus=math.floor(lot['quantity']*e['bonus']+1e-8)
                if bonus:
                    extra=deepcopy(lot);extra.update(quantity=bonus,cost=0.,buy_day=self.b['days'][max(0,t-1)],
                        available_day=self.b['days'][e['listing']] if e['listing']<len(self.b['days']) else '9999-12-31')
                    self.s['lots'].append(extra)
            for origin in {l['origin']['id'] for l in captured}:
                meta=self.s['training_positions'][origin]
                for k in ('gross_entry_raw','signal_high_raw','exit_limit'):
                    if k in meta:meta[k]=round((meta[k]-e['cash'])/(1+e['bonus']),2)
            if asset in self.s['marks']:
                self.mark(asset,(self.s['marks'][asset]['price']-e['cash'])/(1+e['bonus']),iso(day,'09:15'))
            self.corporate.append(dict(day=day,symbol=asset,event_id=e['id'],cash_claim=cash,
                bonus=sum(math.floor(l['quantity']*e['bonus']+1e-8) for l in captured),listing_index=e['listing']))
        for key,claim in list(self.s['claims'].items()):
            if claim['payment_date']<=day:self.s['cash']+=claim['amount'];self.s['claims'].pop(key)
        self.s['open_days'].append(day)
        # This is a new legal session's decision on its known preceding close.
        # No invalid same-day sell instruction is postponed into tomorrow.
        for origin,lots in list(self.groups().items()):
            meta=self.s['training_positions'][origin]
            if meta.get('exit_intent_reason') or t<=meta['buy_index']:continue
            j=self.names[lots[0]['symbol']]
            previous=float(self.b['data']['close'][t-1,j]/self.b['data']['factor'][t-1,j])
            if not finite(previous):continue
            for e in self.b['corporate']['ex'].get(t,[]):
                if e['j']==j:previous=(previous-e['cash'])/(1+e['bonus'])
            if meta['kind'] in (3,5):
                D=self.b['data'];broken=bool(abs(D['close'][t-1,j]-D['upper'][t-1,j])>D['factor'][t-1,j]*.0051)
                self.exit(origin,lots,t,iso(day,'09:15'),broken_board=broken,exit_limit=round(previous,2))
            elif meta['kind']==1:
                self.exit(origin,lots,t,iso(day,'09:15'),reversal=bool(previous>=meta['signal_high_raw']),
                    rise=bool(previous>meta['gross_entry_raw']),exit_limit=round(previous,2))
            elif meta['kind']==4:
                self.exit(origin,lots,t,iso(day,'09:15'),price=previous,exit_limit=round(previous,2))
        # A failed liquidation remains a dated, explicit intent on the account.
        for origin,lots in list(self.groups().items()):
            meta=self.s['training_positions'][origin]
            if not meta.get('exit_intent_reason'):continue
            reason=meta['exit_intent_reason'];j=self.names[lots[0]['symbol']]
            if meta['kind'] in (1,3,5):
                price=float(self.b['data']['close'][t-1,j]/self.b['data']['factor'][t-1,j])
                for e in self.b['corporate']['ex'].get(t,[]):
                    if e['j']==j:price=(price-e['cash'])/(1+e['bonus'])
                if finite(price):meta['exit_limit']=round(price,2)
                else:self.daily_gaps.append(dict(day=day,symbol=lots[0]['symbol'],role='carried_exit_limit',action='retained_last_known_explicit_limit',limit=meta.get('exit_limit')))
            if meta['kind']==0 and reason=='morning_deadline_breakeven_attempt':meta['exit_limit']=breakeven_limit(lots,day)
            facts=dict(exit_limit=meta['exit_limit'])
            if meta['kind'] in (3,5):facts['broken_board']=True
            elif meta['kind']==1:facts['reversal']=True
            elif meta['kind']==4:facts['long_trend_destroyed']=True
            else:facts['breakeven_limit']=meta['exit_limit']
            self.exit(origin,lots,t,iso(day,'09:15'),**facts)

    def observe(self,t,at,native_rows):
        day=self.b['days'][t]
        for symbol,r in native_rows:
            if bool(r['input_valid']) and r['volume_native']>0:self.mark(symbol,r['close'],at)
        bysymbol={s:r for s,r in native_rows if bool(r['input_valid']) and r['volume_native']>0}
        for origin,lots in list(self.groups().items()):
            meta=self.s['training_positions'][origin];symbol=lots[0]['symbol']
            if day<=self.b['days'][meta['buy_index']] or symbol not in bysymbol:continue
            r=bysymbol[symbol]
            if meta['kind']==1:
                self.exit(origin,lots,t,at,reversal=bool(r['close']>=meta['signal_high_raw']),
                    rise=bool(r['close']>meta['gross_entry_raw']),exit_limit=float(r['close']))
            elif meta['kind']==0 and at[11:16]<=self.p.arbitrage_deadline:
                self.exit(origin,lots,t,at,morning_rise=bool(r['close']>meta['gross_entry_raw']),exit_limit=float(r['close']))
            elif meta['kind']==4:
                self.exit(origin,lots,t,at,price=float(r['close']),exit_limit=float(r['close']))

    def deadline(self,t,at):
        day=self.b['days'][t]
        for origin,lots in list(self.groups().items()):
            meta=self.s['training_positions'][origin]
            if meta['kind']!=0 or meta['buy_index']>=t:continue
            self.exit(origin,lots,t,at,morning_rise=False,breakeven_limit=breakeven_limit(lots,day))

    def start_bar(self,t,side,symbol,bar):
        day=self.b['days'][t];start=bar['bar_start'].isoformat()
        orders=[o for o in self.s['orders'] if o['status']=='pending' and o['execute_day']==day and o['symbol']==symbol and
            ('buy' if o['action'] in ('buy','add') else 'sell')==side and pd.Timestamp(o['decided_at'])<=pd.Timestamp(start)]
        for order in sorted(orders,key=lambda o:o['id']):
            if order['id'] in self.attempts:continue
            execution=order.get('execution',{})
            if execution.get('valid_from') and pd.Timestamp(start)<pd.Timestamp(execution['valid_from']):continue
            if execution.get('valid_until') and bar['timestamp']>pd.Timestamp(execution['valid_until']):
                order['last_wait_reason']='completed_bar_outside_dated_entry_window';continue
            order['source_bars_attempted']=order.get('source_bars_attempted',0)+1
            # At this clock only order price, cash and prior inventory are used.
            price=order['execution']['limit_price']
            virtual=reserved_state(self.s,self.attempts)
            qty,reason=_size(self.ledger,virtual,order,price,day);self.calls['intraday._size']+=1
            if side=='sell':
                lots=[l for l in self.s['lots'] if l['symbol']==symbol and l['origin']['id']==order['origin_order_id']]
                if qty>available(lots,day)+1e-8:qty=0;reason='whole_order_waits_for_T1_and_bonus_listing'
            if qty<=0:
                self.failures[reason or 'no_budget_or_lot']+=1
                order['last_wait_reason']=reason or 'no_budget_or_lot';continue
            costs=OriginalTrainingFees().calculate(day,side.upper(),price,Decimal(str(qty)))
            fee=sum(costs.values())+round(qty*price*.001,2)
            self.attempts[order['id']]=dict(order_id=order['id'],order=deepcopy(order),side=side,quantity=qty,
                price=price,fee=fee,day=day,bar=bar,start=start)

    def end_bar(self,t,side,symbol,bar,floor_returns):
        day=self.b['days'][t];end=bar['timestamp'].isoformat()
        for identity,a in list(self.attempts.items()):
            if a['side']!=side or a['order']['symbol']!=symbol or a['bar']['timestamp']!=bar['timestamp']:continue
            self.attempts.pop(identity)
            order=next(o for o in self.s['orders'] if o['id']==identity)
            if order['status']!='pending':continue
            j=self.names[symbol];D=self.b['data'];factor=D['factor'][t,j]
            # The runtime accepts actual yuan ticks. Adjusted float arrays can
            # restore 4.31 as 4.3099999577; this is the same legal one-cent band.
            upper=round(float(D['upper'][t,j]/factor),2);lower=round(float(D['lower'][t,j]/factor),2)
            event=dict(kind='minute',day=day,start_at=a['start'],end_at=end,
                low=float(bar['low']),high=float(bar['high']),upper=upper,lower=lower,tick=.01)
            if not (finite(upper) and finite(lower)):
                price,reason=None,'missing_price_limit'
            else:
                price,reason=match_price(order,event,replay=True);self.calls['intraday.match_price']+=1
            if not bool(bar.get('can_match',False)) or bar['volume_native']<=0:reason='non_executable_source_bar';price=None
            if side=='buy' and order.get('training_setup',{}).get('card_id')=='floor_rebound_arbitrage':
                if any(pd.Timestamp(a['start'])<r<pd.Timestamp(end) for r in floor_returns):
                    reason='floor_return_inside_coarser_bar_unresolved';price=None
            if price is not None and a['quantity']>bar['volume_native']+1e-8:price=None;reason='whole_order_exceeds_observed_volume'
            if price is None:
                self.failures[reason or 'no_cross']+=1;order['last_wait_reason']=reason or 'no_cross';continue
            trade=self.ledger._fill(self.db,self.s,order,side,a['quantity'],price,day,end,
                dict(source=f"historical_adverse_{int(bar['interval_minutes'])}m; native identity in source-windows.json",observed_at=self.cutoff.isoformat()))
            self.calls['Ledger._fill']+=1
            if trade is None:continue
            trade.update(bar_start=a['start'],bar_low=float(bar['low']),bar_high=float(bar['high']),
                interval_minutes=int(bar['interval_minutes']),native_source_execution_certified=False,
                training_plan_id=order.get('training_plan_id'),origin_order_id=order.get('origin_order_id'),
                buy_day=self.b['days'][t] if side=='buy' else self.b['days'][self.s['training_positions'][order['origin_order_id']]['buy_index']])
            self.trades.append(trade);order.update(status='filled',actual_quantity=a['quantity'],filled_at=end,fill_price=price)
            self.transitions.append(dict(order_id=identity,at=end,status='filled',reason=trade['reason']))
            if side=='buy':
                setup=order['training_setup'];self.s['training_positions'][identity]=dict(kind=BUY_TYPES.index(order['buy_type']),
                    buy_index=t,gross_entry_raw=price,signal_high_raw=setup['signal_high_raw'],plan_id=setup['plan_id'])
                for other in self.s['orders']:
                    if other['id']!=identity and other['symbol']==symbol and other['action'] in ('buy','add') and other['status']=='pending':
                        other.update(status='cancelled',reason='symbol_became_held')

    def close_day(self,t):
        day=self.b['days'][t];D=self.b['data'];at=iso(day,'15:00')
        for origin,lots in list(self.groups().items()):
            asset=lots[0]['symbol'];j=self.names[asset];meta=self.s['training_positions'][origin]
            raw=float(D['close'][t,j]/D['factor'][t,j])
            self.mark(asset,raw,at)
            if not finite(raw):
                self.daily_gaps.append(dict(day=day,symbol=asset,role='close_valuation',action='retained_last_known_mark',known_at=self.s['marks'].get(asset,{}).get('known_at')))
                continue
            if meta.get('exit_intent_reason') or t<=meta['buy_index']:continue
            p=dict(kind=meta['kind'],buy=meta['buy_index'],quantity=sum(l['quantity'] for l in lots),sellable_quantity=available(lots,day),selected_parameters=self.p,
                exit_conditions=lots[0]['origin'].get('exit_conditions',{}))
            event=dict(day=day,timestamp=at,holding_session=t-meta['buy_index'],session_complete=True,exit_limit=raw)
            if meta['kind'] in (3,5):event.update(promoted=bool(abs(D['close'][t,j]-D['upper'][t,j])<=D['factor'][t,j]*.0051),broken_board=bool(abs(D['close'][t,j]-D['upper'][t,j])>D['factor'][t,j]*.0051))
            elif meta['kind']==1:event.update(reversal=bool(raw>=meta['signal_high_raw']),rise=bool(raw>meta['gross_entry_raw']))
            elif meta['kind']==4:event.update(price=raw)
            else:continue
            self.policy.sell_decision(self.b,p,j,t,0.,'hold',None,event=event);self.calls['RevisionPolicy.sell_decision']+=1
            intent=p['last_exit_intent']
            if intent['status']=='sell_proposal':
                # A closing observation cannot match an earlier closing bar.
                meta.update(exit_intent_reason=intent['reason'],exit_limit=raw,exit_known_at=at)
        for e in self.b['corporate']['records'].get(t,[]):
            asset=self.b['symbols'][e['j']];lots=[deepcopy(l) for l in self.s['lots'] if l['symbol']==asset]
            if lots:self.s['entitlements'][str(e['id'])]=lots
        for o in self.s['orders']:
            if o['status']=='pending':
                o.update(status='expired',expired_at=at,expiry_reason='exchange_day_order; position_exit_intent_retained')
                self.transitions.append(dict(order_id=o['id'],at=at,status='expired',reason=o.get('last_wait_reason','no_subsequent_bar')))
            self.orders.append(deepcopy(o))
        self.s['orders']=[];self.s['close_days'].append(day)
        view=self.ledger._view(self.s,day);self.s['peak_equity']=max(self.s['peak_equity'],view['known_equity'])
        self.s['last_close_equity']=view['known_equity']
        self.equity.append(dict(day=day,cash=view['cash'],market_value=sum(p['market_value'] for p in view['positions']),
            receivable=view['receivable'],equity=view['known_equity'],fees=view['fees'],positions=len(view['positions'])))
        for p in view['positions']:
            lots=[l for l in self.s['lots'] if (l['symbol'],l['sleeve'])==(p['symbol'],p['sleeve'])]
            self.positions.append({**p,'day':day,'sellable':available(lots,day)})
        if self.attempts:raise AssertionError('Unresolved source bar reservations at close')
        self.flush(at,'CLOSE')

    def run(self,plans,minutes,*,validation_window=None,parameters_by_day=None):
        self.validation_window=validation_window
        grouped=defaultdict(list)
        for plan in plans:grouped[plan['signal_index']].append(plan)
        self.b['minute_training_plans']=grouped
        for t,day in enumerate(self.b['days']):
            if not self.period[0]<=day<=self.period[1]:continue
            if validation_window and not validation_window[0]<=day<=validation_window[1]:continue
            if self.resume_from and day<self.resume_from:continue
            if parameters_by_day is not None:
                selected=parameters_by_day(day)
                if isinstance(selected,tuple):self.parameter_id,self.p=selected
                else:self.p=selected
            if not self.parameter_schedule or self.parameter_schedule[-1]['parameter_id']!=self.parameter_id:
                self.parameter_schedule.append(dict(from_day=day,parameter_id=self.parameter_id,parameters=asdict(self.p)))
            self.day_open(t)
            dayplans=self.policy.entry_rows(self.b,0,t-1,self.p,[]);self.calls['RevisionPolicy.entry_rows']+=1
            eligible=[p for p in dayplans if p['eligible_signal_close_plan'] and p['symbol']]
            symbols=sorted({p['symbol'] for p in eligible}|{l['symbol'] for l in self.s['lots']})
            windows={symbol:minutes.read(symbol,t) for symbol in symbols}
            starts=defaultdict(list);ends=defaultdict(list);observations=defaultdict(list);activations=defaultdict(list);returns={}
            for symbol,(native,scores) in windows.items():
                j=self.names[symbol];lower=self.b['data']['lower'][t,j]/self.b['data']['factor'][t,j]
                returns[symbol]=list(native.loc[native.input_valid&native.volume_native.gt(0)&(native['close']-lower).abs().le(.0051),'timestamp']) if len(native) else []
                for r in native.to_dict('records') if len(native) else []:observations[r['timestamp'].isoformat()].append((symbol,r))
                for side,score in scores.items():
                    for r in score.to_dict('records'):
                        starts[r['bar_start'].isoformat()].append((side,symbol,r));ends[r['timestamp'].isoformat()].append((side,symbol,r))
            for plan in eligible:
                symbol=plan['symbol'];native,scores=windows[symbol];j=self.names[symbol];factor=self.b['data']['factor'][t,j]
                if plan['card_id']=='divergence_dip':
                    price=plan['signal_close_raw']
                    for e in self.b['corporate']['ex'].get(t,[]):
                        if e['j']==j:price=(price-e['cash'])/(1+e['bonus'])
                    observed=dict(trigger_at=plan['active_after'],reference_raw=round(price,2),status='prior_close_dip_plan')
                else:observed=trigger(plan,native,scores['buy'],float(self.b['data']['upper'][t,j]/factor),float(self.b['data']['lower'][t,j]/factor))
                plan.update(observed)
                if observed['trigger_at']:activations[observed['trigger_at']].append(plan)
                else:plan['candidate_status']=observed['status']
                plan['native_rows']=len(native)
            deadline=iso(day,self.p.arbitrage_deadline)
            timeline=sorted(set(starts)|set(ends)|set(observations)|set(activations)|{deadline,iso(day,'09:30')})
            for at in timeline:
                # Release/fill completed intervals, observe, queue, then reserve
                # the next intervals. No future sale is spent at an earlier start.
                for side,symbol,bar in sorted(ends.get(at,[]),key=lambda x:(x[1],x[0])):self.end_bar(t,side,symbol,bar,returns[symbol])
                if at==iso(day,'09:30'):
                    for symbol in symbols:
                        j=self.names[symbol];self.mark(symbol,self.b['data']['open'][t,j]/self.b['data']['factor'][t,j],at)
                self.observe(t,at,observations.get(at,[]))
                for order in self.s['orders']:
                    if order['status']=='pending' and order['action'] in ('buy','add') and order.get('training_setup',{}).get('card_id')=='floor_rebound_arbitrage' and pd.Timestamp(at) in returns[order['symbol']]:
                        order.update(status='cancelled',reason='observed_return_to_floor_after_trigger')
                        self.transitions.append(dict(order_id=order['id'],at=at,status='cancelled',reason=order['reason']))
                if at==deadline:self.deadline(t,at)
                if at in activations:self.entries(at,activations[at])
                for side,symbol,bar in sorted(starts.get(at,[]),key=lambda x:(x[1],x[0])):self.start_bar(t,side,symbol,bar)
            self.close_day(t)
            if len(self.equity)%25==0:print(json.dumps(dict(day=day,sessions=len(self.equity),trades=len(self.trades),equity=self.equity[-1]['equity'],source_windows=len(minutes.audit)),ensure_ascii=False),flush=True)
        return self.report(plans,minutes)

    def report(self,plans,minutes):
        orders={o['id']:o for o in self.orders}
        for p in plans:
            if p.get('order_id') in orders:
                o=orders[p['order_id']];p['final_order_status']=o['status'];p['last_wait_reason']=o.get('last_wait_reason');p['fill_at']=o.get('filled_at')
        pd.DataFrame(plans).to_csv(self.out/'candidates.csv',index=False,encoding='utf-8-sig')
        pd.DataFrame(self.equity).to_csv(self.out/'equity.csv',index=False,encoding='utf-8-sig')
        pd.DataFrame(self.positions).to_csv(self.out/'positions-by-day.csv',index=False,encoding='utf-8-sig')
        pd.DataFrame(self.trades).to_csv(self.out/'trades.csv',index=False,encoding='utf-8-sig')
        pd.DataFrame(self.transitions).to_csv(self.out/'order-transitions.csv',index=False,encoding='utf-8-sig')
        for filename,rows in [('orders.json',self.orders),('trades.json',self.trades),('source-windows.json',minutes.audit),('corporate-actions.json',self.corporate),('missing-daily-prices.json',self.daily_gaps)]:atomic_json(self.out/filename,clean(rows))
        curve=pd.DataFrame(self.equity);nav=curve.equity.to_numpy();peak=np.maximum.accumulate(np.r_[10_000_000.,nav])[1:]
        terminal=float(nav[-1]);buys=[r for r in self.trades if r['side']=='buy'];sells=[r for r in self.trades if r['side']=='sell']
        violations=[r for r in sells if r['quantity']>r['sellable_before']+1e-8 or r['day']<=r['buy_day']]
        audited_trades=[r for r in self.trades if 'bar_low' in r]
        price_violations=[r for r in audited_trades if not r['bar_low']-1e-8<=r['price']<=r['bar_high']+1e-8 or pd.Timestamp(r['bar_start'])<pd.Timestamp(orders[r['order_id']]['decided_at'])]
        missing=[r for r in minutes.audit if r.get('native_rows',r.get('rows',0))==0]
        latest=self.ledger.snapshot(BOOK,day=curve.day.iloc[-1]);ending=[p for p in self.positions if p['day']==curve.day.iloc[-1]]
        stats=dict(scope='fixed p00 full continuous 2021-2023 research account, previously seen training data',start=curve.day.iloc[0],end=curve.day.iloc[-1],sessions=len(curve),
            parameters=asdict(self.p),parameter_schedule=self.parameter_schedule,initial_cash=10_000_000.,terminal_equity=terminal,net_return=terminal/10_000_000-1,
            annualized_return=(terminal/10_000_000)**(365.25/((pd.Timestamp(curve.day.iloc[-1])-pd.Timestamp(curve.day.iloc[0])).days+1))-1,
            max_drawdown=float(np.max(1-nav/peak)),
            candidate_count=len(plans),candidate_counts=dict(Counter(p['card_id'] for p in plans)),
            eligible_signal_close_plans=sum(p['eligible_signal_close_plan'] for p in plans),
            eligible_by_type=dict(Counter(p['card_id'] for p in plans if p['eligible_signal_close_plan'])),
            triggers=dict(Counter(p['card_id'] for p in plans if p.get('trigger_at'))),
            order_statuses=dict(Counter(o['status'] for o in self.orders)),buy_fills=len(buys),sell_fills=len(sells),
            buy_fills_by_type=dict(Counter(r['entry_type'] for r in buys)),fees=float(latest['fees']),
            gross_dividend_claims=sum(r['cash_claim'] for r in self.corporate),ending_positions=ending,
            ending_cash=latest['cash'],ending_receivable=latest['receivable'],missing_source_windows=len(missing),
            missing_source_stockdays=len({(r['symbol'],r['day']) for r in missing}),native_source_windows=len(minutes.audit)-len(missing),
            failure_observations=dict(self.failures),T1_violations=len(violations),price_or_clock_violations=len(price_violations),
            consumer_calls=dict(self.calls),incomplete_buy_types=INCOMPLETE,auction_branch='no genuine dated auction expectation; inactive',
            model_calls=0,parameter_fits=0,test_period_account_runs=0,training_account_runs=1,source_cutoff=self.cutoff.isoformat(),
            profit_scope='net marked account including unsold inventory; research price bounds, not live executable performance')
        if tuple(self.period)!=tuple(TRAIN):stats['scope']='continuous historical native-bar account for declared window'
        stats['fee_schedule_version']=FEE_SCHEDULE_VERSION
        stats['fee_assumption']='commission .0003 min5; stock transfer .00002 before 2022-04-29 and .00001 thereafter; historical stamp step; .001 slippage'
        if self.validation_window:
            stats['scope']='bounded 2021-2023 condition-consumer example; semantic premises are explicitly supplied, not a historical qualification scan'
            stats['validation_window']=self.validation_window
        stats['continuation']=self.continuation
        stats['failure_observation_scope']='recomputed suffix only; prefix order attempts and final reasons reused' if self.continuation else 'all sessions'
        stats['order_failures_by_final_reason']=dict(Counter(o.get('last_wait_reason') or o.get('reason') or o['status'] for o in self.orders if o['status']!='filled'))
        stats['missing_daily_price_observations']=len(self.daily_gaps)
        stats['ending_stale_marks']=[p for p in ending if (p.get('mark_known_at') or '')[:10]<curve.day.iloc[-1]]
        stats['reused_trade_bar_audit_not_exported']=len(self.trades)-len(audited_trades)
        if violations or price_violations:raise AssertionError('Account violated inventory/price/clock conditions')
        if not np.allclose(curve.cash+curve.market_value+curve.receivable,curve.equity,atol=.0001):raise AssertionError('Daily balance mismatch')
        atomic_json(self.out/'summary.json',clean(stats))
        pd.DataFrame(missing).to_csv(self.out/'missing-source-windows.csv',index=False,encoding='utf-8-sig')
        return stats


def run(out=OUT,*,continue_from=None,from_day=None,source_cutoff=None):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'summary.json').exists():return json.loads((out/'summary.json').read_text('utf8'))
    formed=datetime.now(TZ);cutoff=formed;rows,digest=parameter_grid(HERE/'grid.json')
    if bool(continue_from)!=bool(from_day):raise ValueError('Continuation needs original directory and first affected day')
    if continue_from:
        definition=json.loads((Path(continue_from)/'definition.json').read_text('utf8'))
        cutoff=datetime.fromisoformat(definition.get('source_cutoff',definition['formed_at']))
        if digest!=definition['grid_sha256']:raise ValueError('Continuation must retain original grid identity')
    original_cutoff=cutoff
    if source_cutoff is not None:
        cutoff=datetime.fromisoformat(str(source_cutoff))
        if cutoff.utcoffset() is None:raise ValueError('Source cutoff requires an aware timestamp')
    p=Parameters(**{k:v for k,v in rows[0].items() if k!='parameter_id'})
    b=prepare(frozen_diagnosis=True);plans,counts=all_plans(b,p)
    atomic_json(out/'definition.json',dict(parameters=asdict(p),parameter_id='p00',grid_sha256=digest,plan_counts=counts,
        parameter_selection='first original five-binary-group row fixed before this account; no fit',
        source='same frozen prepared.pkl/revision-facts.pkl and corrected prior-day-leader diagnosis; no test outcomes read',
        execution='native completed trigger, then later adverse research crossing; reserve cash/stock/theme at bar start',
        order_lifetime='exchange day order; pending until fill/cancel/close; held exit intent carried without forced terminal liquidation',
        board_break='fresh next-session check of known preceding close, including entry-day failure; carried known prior-close limit; auction branch inactive',
        dip_exit='completed native rise above entry or reclaim signal high; otherwise fixed post-entry session deadline at close',
        arbitrage_exit='completed positive native quote above entry by fixed deadline; otherwise actual net-cost breakeven limit',
        corporate_actions='existing explicit record/ex/pay/listing events; unlisted bonuses not sellable',
        fees='actual Ledger._fill; process-local original frozen fee assumption adapter for pre-2022-07-01 unsupported runtime dates',
        missing_sources='unknown; no fabricated fills or zero returns',incomplete_buy_types=INCOMPLETE,
        formed_at=formed.isoformat(),source_cutoff=cutoff.isoformat(),prior_source_cutoff=original_cutoff.isoformat(),
        source_update_scope='later acquired historical materials for seen training diagnosis only; no posthoc announcement classification used as a signal' if source_cutoff else None))
    print(json.dumps(dict(started_at=formed.isoformat(),source_cutoff=cutoff.isoformat(),plans=len(plans),counts=counts),ensure_ascii=False),flush=True)
    account=TrainingAccount(b,p,out,cutoff);minutes=Minutes(b,cutoff)
    if continue_from:account.reuse_prefix(continue_from,from_day,plans,minutes)
    if source_cutoff and account.continuation:
        account.continuation.update(reason='new exit-source inputs first potentially affect this suffix; original parameters, candidates and daily inputs unchanged',
            prior_source_cutoff=original_cutoff.isoformat(),updated_source_cutoff=cutoff.isoformat())
    try:return account.run(plans,minutes)
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info())


def write_report(root):
    """Export review tables from the completed account, with no matching run."""
    root=Path(root);stats=json.loads((root/'summary.json').read_text('utf8'))
    trades=json.loads((root/'trades.json').read_text('utf8'));orders=json.loads((root/'orders.json').read_text('utf8'))
    order_ids={o['id']:o for o in orders}
    with closing(sqlite3.connect('file:'+(root/'training.sqlite').resolve().as_posix()+'?mode=ro',uri=True)) as db:
        state=json.loads(db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()[0])
        journal=[json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? ORDER BY seq',(BOOK,))]
    if [(r['order_id'],r['quantity'],r['price'],r['fee']) for r in journal]!=[(r['order_id'],r['quantity'],r['price'],r['fee']) for r in trades]:
        raise AssertionError('Trade export differs from the actual ledger')
    inventory=[]
    for p in stats['ending_positions']:
        lots=[l for l in state['lots'] if (l['symbol'],l['sleeve'])==(p['symbol'],p['sleeve'])]
        origins=sorted({l['origin']['id'] for l in lots})
        inventory.append(dict(p,buy_types=sorted({l['origin']['buy_type'] for l in lots}),entry_days=sorted({l['origin']['training_setup']['entry_day'] for l in lots}),
            exit_intents=[dict(origin_order_id=o,**state['training_positions'][o]) for o in origins]))
    atomic_json(root/'open-inventory.json',inventory)
    by_type=[]
    for kind in ('divergence_dip','board_relay','floor_rebound_arbitrage'):
        ts=[r for r in trades if order_ids[r['order_id']].get('training_setup',{}).get('card_id')==kind]
        lots=[l for l in state['lots'] if l['origin']['training_setup']['card_id']==kind]
        value=sum(l['quantity']*state['marks'][l['symbol']]['price'] for l in lots);cost=sum(l['cost'] for l in lots)
        by_type.append(dict(card_id=kind,buy_fills=sum(r['side']=='buy' for r in ts),sell_fills=sum(r['side']=='sell' for r in ts),
            fees=sum(r['fee'] for r in ts),realized_net_pnl=sum(r.get('pnl') or 0. for r in ts),
            ending_quantity=sum(l['quantity'] for l in lots),ending_cost=cost,ending_market_value=value,unrealized_net_pnl=value-cost))
    pd.DataFrame(by_type).to_csv(root/'by-buy-type.csv',index=False,encoding='utf-8-sig')
    def period(r):
        start=r['bar_start'][11:16];end=r['recorded_at'][11:16]
        if start<'14:57'<end:return '跨收盘竞价栏'
        if start>='14:57':return '收盘竞价区间的历史栏'
        if end<='10:30':return '09:30–10:30'
        if end<='11:30':return '10:30–11:30'
        return '13:00–14:57'
    times=[]
    for (label,grain),g in pd.DataFrame([dict(period=period(r),grain=r['interval_minutes'],side=r['side'],fee=r['fee']) for r in trades]).groupby(['period','grain']):
        times.append(dict(period=label,interval_minutes=int(grain),buy_fills=int(g.side.eq('buy').sum()),sell_fills=int(g.side.eq('sell').sum()),fees=float(g.fee.sum())))
    pd.DataFrame(times).to_csv(root/'by-execution-period.csv',index=False,encoding='utf-8-sig')
    dividend_paid=stats['gross_dividend_claims']-stats['ending_receivable']
    expected=1e7-sum(r['notional']+r['fee'] for r in trades if r['side']=='buy')+sum(r['notional']-r['fee'] for r in trades if r['side']=='sell')+dividend_paid
    if abs(expected-state['cash'])>.001:raise AssertionError('Cash does not reconcile to actual fills and paid claims')
    if abs(sum(r['fee'] for r in journal)-stats['fees'])>.001:raise AssertionError('Fees do not reconcile')
    stats['account_reconciliation']=dict(trade_export_matches_actual_DB=True,cash_difference=state['cash']-expected,
        fee_difference=sum(r['fee'] for r in journal)-stats['fees'],opening_prefix_reused=stats.get('continuation') is not None)
    atomic_json(root/'summary.json',stats)
    labels=dict(divergence_dip='分歧低吸',board_relay='打板/接力',floor_rebound_arbitrage='地板反弹套利研究子型')
    rows=['# 固定 p00 全训练账户','',
        f"{stats['start']}—{stats['end']}，{stats['sessions']}个交易日连续记账。按已知报价标记的期末净值{stats['terminal_equity']:,.2f}元，累计净收益{stats['net_return']:.2%}，年化{stats['annualized_return']:.2%}，日收盘最大回撤{stats['max_drawdown']:.2%}。已扣费用{stats['fees']:,.2f}元；未卖出的库存保留估值，未强制期末卖出。",'',
        '参数固定为原32组合首行：启动2日、退潮20%、等反包2日、套利截止10:00、量能0.8/1.3；N不作入场门槛。没有模型调用、重新拟合或2024以后账户考试。历史训练资料已被看过，本次不是独立前向验证。','',
        f"全候选{stats['candidate_count']:,}个：打板{stats['candidate_counts'].get('board_relay',0):,}、地板套利{stats['candidate_counts'].get('floor_rebound_arbitrage',0):,}、分歧低吸{stats['candidate_counts'].get('divergence_dip',0):,}。完整训练的低吸来自原3,221条诊断，末日4条的下一交易日在2024年，未进入本账户。前收盘合格预案{stats['eligible_signal_close_plans']}个。原714个可能触价证券日只作既有覆盖证据，未代替全候选账户。",'',
        '| 买型 | 前收盘合格 | 原生触发 | 买入成交 | 卖出成交 | 已实现净盈亏（元） | 期末未实现净盈亏（元） |',
        '| --- | ---: | ---: | ---: | ---: | ---: | ---: |']
    for r in by_type:
        k=r['card_id'];rows.append(f"| {labels[k]} | {stats['eligible_by_type'].get(k,0)} | {stats['triggers'].get(k,0)} | {r['buy_fills']} | {r['sell_fills']} | {r['realized_net_pnl']:,.2f} | {r['unrealized_net_pnl']:,.2f} |")
    rows+=['',f"实际买入{stats['buy_fills']}笔、卖出{stats['sell_fills']}笔；期末{len(inventory)}只持仓，现金{stats['ending_cash']:,.2f}元、应收{stats['ending_receivable']:,.2f}元。T+1越界{stats['T1_violations']}笔，价格/前置时点越界{stats['price_or_clock_violations']}笔。真实SQLite逐笔与导出、现金及费用已对账。",'',
        f"读取{stats['native_source_windows']}个有原生路径的证券日，另{stats['missing_source_stockdays']}个证券日缺路径；缺日价观察{stats['missing_daily_price_observations']}次。缺源不记失败或零收益；已有持仓续持，缺报价保留最后已知估值，期末陈旧标价{len(stats['ending_stale_marks'])}只。明细在missing-source-windows.csv、missing-daily-prices.json及open-inventory.json。",'',
        '撮合沿真实production→bridge→rule_trader→Ledger，卖法经RevisionPolicy；在栏起点占用资金，完整栏结束后确认穿价。原生1m/5m认事件，既有不利价格界只评分；每笔仍须在限价内一跳穿过、未封死且有足够原生量。recorded_at是历史栏结束的确认钟，不冒称逐笔实际成交钟或实时执行证书。未成交日单到期，尚未完成的退出意图继续留在账户。时段与粒度另列by-execution-period.csv。','',
        '费用沿原冻结训练假设：佣金0.03%且最低5元，过户费0.001%，卖出印花税按原日期阶梯，另加0.1%滑点。共享费用模块不支持2022-07-01前日期；隔离适配器为该段保留原假设，再调用原Ledger._fill，没有改正式账户，也未把该假设称为重新核验的历史官方费率。','']
    if stats.get('remaining_source_classifications'):
        rows += [f"无原生路径的后补分类为{json.dumps(stats['remaining_source_classifications'],ensure_ascii=False)}。停牌等无交易解释只在撮合后标注；未解释缺源继续保留，未倒作历史信号。",'']
    buys=[o for o in orders if o['action'] in ('buy','add')];sells=[o for o in orders if o['action'] in ('sell','reduce')]
    rows += [f"入场日委托{len(buys)}笔，{sum(o['status']!='filled' for o in buys)}笔未成交；退出日委托{len(sells)}笔，{sum(o['status']!='filled' for o in sells)}笔未成交。退出日单包含同一持仓逐日尝试，不能当作独立亏损笔数。未成交按源栏原因分别记封死、未穿一跳、真实限价超出当日价界、缺五日金额或整笔量不足。",'']
    if 'corporate_ambiguous_held_symbols' in stats:
        rows += [f"原缓存中实际持有过的公司行为冲突证券：{'、'.join(stats['corporate_ambiguous_held_symbols']) or '无'}；另有{len(stats.get('unexplained_held_factor_changes',[]))}个无显式事件解释的持仓因子变化，原日期与比例在summary.json。未按比例修价或补造事件。本净值沿原可确认事件和最后已知报价，不表示期末全部库存均可按标价变现。",'']
    if stats.get('native_quantity_basis'):rows += ['年度原生CSV的数量沿现有适配器每原生单位100股假设；本次没有新增逐窗口数量证书。','']
    rows += ['旧账个别exit_contract.deadline写next_session_10:30，来自共享conditions.normalize无参生成的静态默认模板；本训练实际由self.p→RevisionPolicy→exit_intent读取固定10:00，exit_plan亦保留10:00。旧冻结行不回写。新bridge已将完整已选参数传入exit_conditions.parameters，供实际条件消费者读取。','']
    if stats.get('continuation'):
        c=stats['continuation']
        if c.get('updated_source_cutoff'):
            rows += [f"补源接续复用至{c['unaffected_through']}的{c['reused_sessions']}日、{c['reused_trades']}笔成交，从{c['recomputed_from']}顺序重算后缀。参数、候选和原日线不变；资料截止钟由{c['prior_source_cutoff']}更新为{c['updated_source_cutoff']}，用于已见训练的历史诊断。停牌、退市等后补分类仅解释无报价，未进入历史卖出信号。原tick-correction目录全体文件保留，身份见original-file-identities.json。",'']
        else:
            rows += [f"修正接续复用至{c['unaffected_through']}的{c['reused_sessions']}日、{c['reused_trades']}笔成交，从{c['recomputed_from']}继续，原参数、数据截止与前缀现金/库存/净值未变。原37372缺价失败库、29198含分币浮点比较错误的完整诊断库均保留。最后一项只将复权还原后日涨跌停界转回原一分钱价位，再交原撮合器；原生OHLC和阈值未动。无效T+0指令仍作废，下一交易日按已知前收盘重新作判断。",'']
    rows+=['仍不完整的条件：','']+[f'- {v}' for v in INCOMPLETE.values()]+['- 无真实竞价及其事先预期，竞价退出分支未启用。',
        '', '32条原话及来源见 [缺口原话补充](E:/XUNTIAN/workspace/trader/rule29/daily_exam_v2/entry-audit/缺口原话补充.md)。本账户完成了三个已定义研究买型的完整训练消费者验证，不等于五类交易员或附表四修正版全项完成。','']
    (root/'训练账户.md').write_text('\n'.join(rows),encoding='utf8')
    return stats


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--continue-from',type=Path);parser.add_argument('--from-day');parser.add_argument('--source-cutoff');parser.add_argument('--report-only',action='store_true')
    args=parser.parse_args();result=write_report(args.out) if args.report_only else run(args.out,continue_from=args.continue_from,from_day=args.from_day,source_cutoff=args.source_cutoff)
    print(json.dumps(clean(result),ensure_ascii=False,allow_nan=False),flush=True)
