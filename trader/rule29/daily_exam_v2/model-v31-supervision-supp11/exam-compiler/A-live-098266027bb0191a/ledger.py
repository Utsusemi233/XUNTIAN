"""#23 independent paper trader books, serialized by the existing account lock.

No quote/model/network client is imported. The old principal journal is never
initialized or committed here. Four sleeves share one portfolio cash balance;
the rule and ETF controls are explicitly parallel, non-consolidatable books.
"""
from bisect import bisect_right
from contextlib import contextmanager,closing
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from pathlib import Path
import copy
import json
import math
import sqlite3
import sys

WORK=Path(__file__).resolve().parents[1]
TROOT=WORK/'tournament'
PAPERLAB=WORK/'private/runtime/PaperTradingLab'
for p in (PAPERLAB/'src',TROOT):
    if str(p) not in sys.path:sys.path.insert(0,str(p))
from paperlab.storage import exclusive,ACCOUNT_ID
from paperlab.market_rules import normal_limit_rule
from p2_replay import FEE
from p2_cash17 import CashIncome
from paperlab.replay import FeeModel
from . import policy29
import pandas as pd

TZ=timezone(timedelta(hours=8))
ACCOUNT_DIRECTORY=PAPERLAB/'data/accounts'/ACCOUNT_ID
PORTFOLIOS=('trader-xuntian-v1','trader-rule-v1','benchmark-510300','benchmark-515080')
INDUSTRY_BOOK='benchmark-industry-etf-ew'
SLEEVES=('short','medium','core','trial')
SCHEMA='''
CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS books(id TEXT PRIMARY KEY,state TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history(seq INTEGER PRIMARY KEY,id TEXT,at TEXT,kind TEXT,state TEXT);
CREATE INDEX IF NOT EXISTS asof_book ON history(id,at,seq);
CREATE TABLE IF NOT EXISTS decisions(book TEXT,id TEXT,body TEXT,PRIMARY KEY(book,id));
CREATE TABLE IF NOT EXISTS trades(seq INTEGER PRIMARY KEY,book TEXT,day TEXT,body TEXT);
CREATE TABLE IF NOT EXISTS cash_rates(day TEXT PRIMARY KEY,body TEXT);
CREATE TABLE IF NOT EXISTS actions(id TEXT PRIMARY KEY,body TEXT);
'''


def now():return datetime.now(TZ)


def instant(value):
    result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if result.utcoffset() is None:raise ValueError('Timezone is required')
    return result.astimezone(TZ)


def stamp(value):return instant(value).isoformat(timespec='microseconds')


def packed(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def number(value):
    x=float(value)
    if not math.isfinite(x):raise ValueError('Finite number required')
    return x


def symbol(value):
    value=str(value)
    if len(value)==6 and value.isdigit():value=('SH' if value[0] in '569' else 'SZ')+value
    if len(value)!=8 or value[:2] not in ('SH','SZ') or not value[2:].isdigit():raise ValueError('Unsupported paper symbol')
    return value


def etf(s):return s.startswith(('SH51','SH56','SH58','SZ15','SZ16'))


def native_symbol(s):return s[2:]+('.XSHG' if s.startswith('SH') else '.XSHE')


def quantity_for(s,wanted,*,sell_holding=None):
    wanted=max(0.,wanted)
    if sell_holding is not None and wanted>=sell_holding-1e-8:
        return int(round(sell_holding)) if abs(sell_holding-round(sell_holding))<1e-8 else int(sell_holding)
    minimum,increment,maximum=(100,100,10**12) if etf(s) else (
        lambda r:(r.minimum,r.increment,r.maximum))(normal_limit_rule(native_symbol(s)))
    if wanted+1e-8<minimum:return 0
    return min(maximum,minimum+int((wanted-minimum+1e-8)//increment)*increment)


def sell_quantity(s,wanted,holding,closable):
    if wanted<=1e-8 or closable<=1e-8:return 0
    if wanted>=holding-1e-8:return quantity_for(s,min(holding,closable),sell_holding=holding)
    minimum,increment,maximum=(100,100,10**12) if etf(s) else (
        lambda r:(r.minimum,r.increment,r.maximum))(normal_limit_rule(native_symbol(s)))
    qty=min(maximum,minimum+max(0,math.ceil((wanted-minimum-1e-8)/increment))*increment)
    if qty>closable+1e-8:return quantity_for(s,closable,sell_holding=holding)
    return qty


def execution_permissions(context,*,short_ready=False):
    """Caller-owned qualification packet, kept separate from model actions."""
    return dict(short_ready=bool(short_ready),environment_cell=context.get('environment_cell'),
        index_context=copy.deepcopy(context.get('index_context') or {}),
        active_cards={c['card_id']:copy.deepcopy(c) for c in context.get('active_cards',[])},
        candidates=copy.deepcopy(context.get('candidates',[])),
        policy_version=context.get('policy_version'),
        information_cutoff=context.get('information_cutoff'),
        stock_liquidity=copy.deepcopy(context.get('stock_liquidity',{})),
        instruments={r['symbol']:copy.deepcopy(r) for r in context.get('universe',[]) if etf(r['symbol'])},
        restrictions=copy.deepcopy(context.get('restrictions',{})))


class Ledger:
    def __init__(self,path,calendar,*,mode='paper',account_directory=ACCOUNT_DIRECTORY):
        if mode not in ('paper','rehearsal'):raise ValueError('Unknown ledger mode')
        self.path=Path(path).resolve();self.calendar=sorted(set(calendar));self.mode=mode
        self.account_directory=Path(account_directory).resolve()
        if mode=='paper' and self.account_directory!=ACCOUNT_DIRECTORY.resolve():raise ValueError('Canonical account lock required')
        self.path.parent.mkdir(parents=True,exist_ok=True)
        with exclusive(self.account_directory),closing(sqlite3.connect(self.path,timeout=30)) as db,db:
            db.executescript(SCHEMA)
            config=dict(account_id=ACCOUNT_ID,mode=mode,calendar=self.calendar)
            old=dict(db.execute('SELECT key,value FROM config'))
            if old and any(json.loads(old[k])!=v for k,v in config.items()):raise ValueError('Existing ledger configuration differs')
            db.executemany('INSERT OR IGNORE INTO config VALUES(?,?)',[(k,packed(v)) for k,v in config.items()])

    @contextmanager
    def write(self):
        with exclusive(self.account_directory),closing(sqlite3.connect(self.path,timeout=30)) as db,db:
            db.execute('BEGIN IMMEDIATE')
            yield db

    def _get(self,db,book):
        row=db.execute('SELECT state FROM books WHERE id=?',(book,)).fetchone()
        if not row:raise ValueError('Portfolio not initialized')
        return json.loads(row[0])

    def _save(self,db,s,at,kind):
        s['known_at']=stamp(at)
        view=self._view(s,instant(at).date().isoformat())
        db.execute('UPDATE books SET state=? WHERE id=?',(packed(s),s['portfolio_id']))
        db.execute('INSERT INTO history(id,at,kind,state) VALUES(?,?,?,?)',
                   (s['portfolio_id'],stamp(at),kind,packed(view)))
        return view

    def _view(self,s,day):
        view=copy.deepcopy(s);positions=[]
        for sleeve in SLEEVES:
            for asset in sorted({l['symbol'] for l in s['lots'] if l['sleeve']==sleeve}):
                lots=[l for l in s['lots'] if l['sleeve']==sleeve and l['symbol']==asset]
                qty=sum(l['quantity'] for l in lots);cost=sum(l['cost'] for l in lots)
                price=s['marks'].get(asset,{}).get('price',0.)
                positions.append(dict(symbol=asset,sleeve=sleeve,quantity=qty,cost=cost,
                    average_cost=cost/qty if qty else 0.,sellable=sum(l['quantity'] for l in lots if l['buy_day']<day),
                    mark=price,market_value=qty*price,mark_known_at=s['marks'].get(asset,{}).get('known_at')))
        equity=s['cash']+sum(p['market_value'] for p in positions)+sum(c['amount'] for c in s['claims'].values())
        view.update(positions=positions,known_equity=equity,net_value=equity/s['initial_cash'],
            peak_equity=s['peak_equity'],drawdown=max(0.,1-equity/s['peak_equity']),
            receivable=sum(c['amount'] for c in s['claims'].values()),
            sleeve_values={sl:sum(p['market_value'] for p in positions if p['sleeve']==sl) for sl in SLEEVES},
            risk_limits=self._limits(s,equity))
        limits=view['risk_limits']
        view['risk_overhang']=dict(total=max(0.,sum(p['market_value'] for p in positions)/equity-limits['total']),
            **{sl:max(0.,view['sleeve_values'][sl]/equity-limits[sl]) for sl in SLEEVES})
        return view

    def _limits(self,s,equity):
        if s['portfolio_id'].startswith('benchmark-'):
            return dict(core=1.,medium=0.,short=0.,trial=0.,total=1.,short_single=0.,benchmark_buy_hold=True)
        if policy29.active(s):
            from .stance_positions import active
            p=active(s)
            return dict(core=1.,medium=1.,short=1.,trial=1.,total=p.get('total',1.),short_single=1.,stock=.40 if p else .12,theme=p.get('theme',.30))
        dd=max(0.,1-equity/s['peak_equity'])
        if s.get('risk_latched') or dd+1e-12>=.15:
            caps=dict(core=.3,medium=0.,short=0.,trial=.05,total=.35)
        elif dd+1e-12>=.08:
            caps=dict(core=.3,medium=.25,short=.1,trial=.025,total=1.)
        else:caps=dict(core=.6,medium=.5,short=.2,trial=.05,total=1.)
        if s.get('core_index_reduced',False):caps['core']*=.5
        if not s.get('permissions',{}).get('short_ready',False):caps['short']=0.
        caps['short_single']=.025 if s['loss_streak']>=4 else .05
        return caps

    def _risk_state(self,s,equity):
        if policy29.active(s):return
        dd=max(0.,1-equity/s['peak_equity'])
        if not s.get('risk_latched') and dd+1e-12>=.15:
            s.update(risk_latched=True,risk_anchor=s['peak_equity'],risk_trough=equity)
        if s.get('risk_latched'):
            s['risk_trough']=min(s['risk_trough'],equity)
            recovery=s['risk_trough']+.5*(s['risk_anchor']-s['risk_trough'])
            if equity>=recovery:s['risk_latched']=False

    def init(self,portfolio_id,created_at,initial_cash=10_000_000):
        if portfolio_id not in (*PORTFOLIOS,INDUSTRY_BOOK):raise ValueError('Unknown paper comparison book')
        at=instant(created_at)
        if at>now():raise ValueError('Future initialization refused')
        if number(initial_cash)!=10_000_000.:raise ValueError('One fixed CNY 10000000 capital per parallel comparison book')
        with self.write() as db:
            old=db.execute('SELECT state FROM books WHERE id=?',(portfolio_id,)).fetchone()
            if old:
                s=json.loads(old[0])
                if s['created_at']!=stamp(at) or s['initial_cash']!=initial_cash:raise ValueError('Immutable initialization differs')
                return self._view(s,instant(s['known_at']).date().isoformat())
            s=dict(portfolio_id=portfolio_id,account_id=ACCOUNT_ID,mode=self.mode,created_at=stamp(at),known_at=stamp(at),
                initial_cash=initial_cash,cash=initial_cash,lots=[],marks={},orders=[],claims={},entitlements={},
                applied_actions=[],cash_basis={},cash_posted=[],cash_income=[],open_days=[],close_days=[],
                peak_equity=initial_cash,last_close_equity=initial_cash,loss_streak=0,risk_p=None,
                last_decision=None,fees=0.,permissions=dict(short_ready=False,active_cards={}),risk_latched=False,
                risk_anchor=initial_cash,risk_trough=initial_cash,comparison_not_consolidatable=True)
            s['core_index_reduced']=False
            db.execute('INSERT INTO books VALUES(?,?)',(portfolio_id,packed(s)))
            return self._save(db,s,at,'INIT')

    def snapshot(self,portfolio_id,cutoff=None,*,day=None):
        if day is not None:cutoff=day+'T23:59:59.999999+08:00'
        at=min(instant(cutoff) if cutoff else now(),now())
        with closing(sqlite3.connect(f'file:{self.path.as_posix()}?mode=ro',uri=True)) as db:
            row=db.execute('SELECT state FROM history WHERE id=? AND at<=? ORDER BY at DESC,seq DESC LIMIT 1',
                (portfolio_id,stamp(at))).fetchone()
        if not row:raise ValueError('No portfolio state visible at cutoff')
        return self._view(json.loads(row[0]),at.date().isoformat())

    @staticmethod
    def _set_permissions(s,permissions):
        s['permissions']=copy.deepcopy(permissions)
        if policy29.active(s):
            s['risk_latched']=False;s['core_index_reduced']=False
            return
        index=permissions.get('index_context') or {}
        if index.get('break_prior60') is True:s['core_index_reduced']=True
        elif index.get('restore_ma20') is True:s['core_index_reduced']=False

    def update_permissions(self,portfolio_id,observed_at,permissions):
        """Persist trusted risk inputs before a model call; create no orders."""
        at=instant(observed_at)
        if at>now():raise ValueError('Future input observation refused')
        with self.write() as db:
            s=self._get(db,portfolio_id)
            if at<instant(s['known_at']):raise ValueError('Input observation predates known state')
            self._set_permissions(s,permissions)
            return self._save(db,s,at,'INPUT')

    def retire_benchmark(self,portfolio_id,at,reason):
        if portfolio_id!='benchmark-515080':raise ValueError('Only the superseded dividend comparator is retired here')
        with self.write() as db:
            s=self._get(db,portfolio_id)
            if s.get('retired'):return self._view(s,instant(at).date().isoformat())
            if s['lots']:raise ValueError('Existing holdings require an explicit exit decision')
            for order in s['orders']:
                if order['status']=='pending':order.update(status='cancelled',reason=reason)
            s.update(retired=True,retired_reason=reason)
            return self._save(db,s,at,'RETIRE_COMPARATOR')

    def queue_decision(self,portfolio_id,decision_id,decided_at,actions,rules_version,*,diary='',risk_p=None,input_ref=None,permissions=None,signal_day=None,execute_day=None):
        at=instant(decided_at)
        if not decision_id or not rules_version or at>now():raise ValueError('Invalid decision identity/version/time')
        signal_day=signal_day or at.date().isoformat()
        if signal_day>at.date().isoformat():raise ValueError('Signal day is later than decision time')
        i=bisect_right(self.calendar,signal_day)
        if i>=len(self.calendar):raise ValueError('Calendar does not cover next open')
        requested_day=execute_day
        execute_day=execute_day or self.calendar[i]
        if execute_day not in self.calendar or execute_day<signal_day:raise ValueError('Invalid execution session')
        if requested_day and self.mode=='paper' and execute_day==at.date().isoformat() and not '09:15:00'<=at.strftime('%H:%M:%S')<='15:00:00':
            raise ValueError('Intraday orders require the actual market order window')
        if self.mode=='paper' and not requested_day and at>=instant(execute_day+'T09:00:00+08:00'):
            raise ValueError('Missed decision deadline: 09:00 before execution open')
        normalized=[];seen=set();exit_updates={}
        for action in actions:
            a=copy.deepcopy(action);a['symbol']=symbol(a['symbol'])
            if portfolio_id=='trader-xuntian-v1' and execute_day>='2026-11-12':
                from .order_review import short_cycle
                short_cycle(a)
            if a.get('action')=='做T':
                from .t_orders import normalize as normalize_t
                normalized.append(normalize_t(a));continue
            if policy29.active(permissions or {}):
                from .conditions import normalize
                a=normalize(a)
            if policy29.active(permissions or {}) and a.get('action') in ('buy','add') and not portfolio_id.startswith('benchmark-'):
                a=policy29.normalize_action(a)
                if not a.get('theme_id'):raise ValueError('New stock policy requires a theme')
                if a['symbol'] in permissions.get('restrictions',{}).get('excluded_stocks',[]):raise ValueError('Owner stopped appliance stock')
                if etf(a['symbol']):
                    if not a.get('etf_reason'):raise ValueError('ETF exception reason required')
                    if not permissions.get('instruments',{}).get(a['symbol'],{}).get('etf_eligible'):
                        raise ValueError('Verified industry/sector/theme ETF classification required')
            for k in ('stop_loss_pct','take_profit_pct','max_holding_sessions','max_open_gap','gap_cap'):
                if a.get(k) is None:a.pop(k,None)
            candidate=next((c for c in (permissions or {}).get('candidates',[]) if
                c['symbol']==a['symbol'] and c.get('pattern_id')==a.get('pattern_id')),None)
            if candidate and not policy29.active(permissions or {}):
                for k in ('usable','env_cell','setup','theme_id'):
                    if k in candidate:a[k]=copy.deepcopy(candidate[k])
                for k in ('stop_loss_pct','take_profit_pct','max_holding_sessions'):
                    if candidate.get(k) is not None:a[k]=candidate[k]
                if candidate.get('max_open_gap') is not None:
                    a['max_open_gap']=min(number(a.get('max_open_gap',candidate['max_open_gap'])),number(candidate['max_open_gap']))
            if 'max_open_gap' in a:a['gap_cap']=number(a['max_open_gap'])
            rules={} if a.get('exit_rules') is None else copy.deepcopy(a['exit_rules'])
            if not isinstance(rules,dict):raise ValueError('Numeric exit_rules must be an object')
            rules={k:v for k,v in rules.items() if v is not None}
            for k in ('stop_loss_pct','take_profit_pct','max_holding_sessions'):
                if k in a:rules[k]=a[k]
            for k in ('stop_loss_pct','take_profit_pct','close_below','close_above'):
                if k in rules:rules[k]=number(rules[k])
            if 'stop_loss_pct' in rules:
                rules['stop_loss_pct']=-abs(rules['stop_loss_pct'])
                if rules['stop_loss_pct']< -1:raise ValueError('Invalid stop loss')
            if rules.get('take_profit_pct',0)<0:raise ValueError('Invalid take profit')
            holding=rules.pop('max_holding_days',rules.get('max_holding_sessions'))
            if holding is not None:
                if number(holding)<1 or number(holding)!=int(holding):raise ValueError('Invalid holding sessions')
                rules['max_holding_sessions']=int(holding)
            a['exit_rules']=rules
            if a['sleeve'] not in SLEEVES or a['action'] not in ('buy','add','reduce','sell','hold'):raise ValueError('Invalid action/sleeve')
            key=a['sleeve'],a['symbol']
            if key in seen:raise ValueError('One target per sleeve/symbol')
            seen.add(key);a['target_weight']=number(a['target_weight'])
            if not 0<=a['target_weight']<=1 or (a['action']=='sell' and a['target_weight']!=0):raise ValueError('Invalid target weight')
            # The input validator owns provenance eligibility: pattern/card or
            # an existing holding can be a real basis without a current qid.
            if not a.get('reason'):raise ValueError('Decision reason required')
            a.setdefault('references',[])
            for r in a['references']:
                if not r.get('qid') or not r.get('forecaster_id') or not 0<=number(r['prob'])<=1:raise ValueError('Invalid forecast reference')
            exit_updates[(a['sleeve'],a['symbol'])]={k for k in ('exit_rules','exit_conditions','stop_loss_pct','take_profit_pct','max_holding_sessions') if k in action}
            normalized.append(a)
        if risk_p is not None and not 0<=number(risk_p)<=1:raise ValueError('Invalid risk probability')
        body=dict(decision_id=decision_id,decided_at=stamp(at),actions=normalized,rules_version=rules_version,
                  diary=diary,risk_p=risk_p,input_ref=input_ref,signal_day=signal_day,
                  execute_day=execute_day,permissions=permissions)
        with self.write() as db:
            old=db.execute('SELECT body FROM decisions WHERE book=? AND id=?',(portfolio_id,decision_id)).fetchone()
            if old:
                if old[0]!=packed(body):raise ValueError('Immutable decision id differs')
                return json.loads(old[0])
            s=self._get(db,portfolio_id)
            if at<instant(s['known_at']):raise ValueError('Decision predates known account state')
            for order in s['orders']:
                if order['status']=='pending' and order['execute_day']==body['execute_day'] and not order.get('mandatory') and (
                    not requested_day or (order['sleeve'],order['symbol']) in seen):
                    order.update(status='superseded',reason='new_decision_before_same_open')
            for j,a in enumerate(normalized):
                if a['action']=='做T':
                    from .t_orders import install
                    if permissions is not None:self._set_permissions(s,permissions)
                    install(s,decision_id+':T:'+str(j),stamp(at),execute_day,a);continue
                order=dict(a,id=decision_id+':'+str(j),decision_id=decision_id,
                    decided_at=stamp(at),rules_version=rules_version,execute_day=body['execute_day'],status='pending')
                if policy29.active(permissions or {}):order['budget_equity']=self._view(s,signal_day)['known_equity']
                s['orders'].append(order)
                new_policy=policy29.active(permissions or {})
                changed_exits=exit_updates.get((a['sleeve'],a['symbol']),set())
                update_exits=(a.get('exit_rules') if not new_policy else
                    a['action'] in ('hold','reduce','sell') and bool(changed_exits))
                if update_exits:
                    for lot in s['lots']:
                        if (lot['sleeve'],lot['symbol'])!=(a['sleeve'],a['symbol']):continue
                        previous=lot.get('exit_origin',lot['origin'])
                        updated=copy.deepcopy({**previous,**order} if new_policy else order)
                        if new_policy and 'exit_conditions' not in changed_exits:updated['exit_conditions']=copy.deepcopy(previous.get('exit_conditions',{}))
                        if new_policy and not changed_exits-{'exit_conditions'}:updated['exit_rules']=copy.deepcopy(previous.get('exit_rules',{}))
                        lot['exit_origin']=updated
            s['risk_p']=risk_p;s['last_decision']=body
            if permissions is not None:
                self._set_permissions(s,permissions)
            db.execute('INSERT INTO decisions VALUES(?,?,?)',(portfolio_id,decision_id,packed(body)))
            self._save(db,s,at,'DECISION');return body

    def _input(self,db,cash_returns,corporate_actions,cutoff):
        for r in cash_returns:
            r=copy.deepcopy(r);d=r['date'];number(r['cash_return'])
            available=r.get('cash_return_available_by_date',r.get('available_by_date'))
            known=instant(r.get('known_at',available+'T23:59:59.999999+08:00'))
            if known>cutoff:continue
            r.update(cash_return_available_by_date=available,known_at=stamp(known))
            old=db.execute('SELECT body FROM cash_rates WHERE day=?',(d,)).fetchone()
            if old and json.loads(old[0])['cash_return']!=r['cash_return']:raise ValueError('Cash return revision needs explicit reconciliation')
            db.execute('INSERT OR IGNORE INTO cash_rates VALUES(?,?)',(d,packed(r)))
        for a in corporate_actions:
            a=copy.deepcopy(a);a['symbol']=symbol(a['symbol'])
            if instant(a['known_at'])>cutoff:continue
            if a['type'] not in ('cash_dividend','split'):raise ValueError('Unsupported corporate action; do not infer from prices')
            old=db.execute('SELECT body FROM actions WHERE id=?',(a['event_id'],)).fetchone()
            if old and old[0]!=packed(a):raise ValueError('Corporate action event differs')
            db.execute('INSERT OR IGNORE INTO actions VALUES(?,?)',(a['event_id'],packed(a)))

    def _cash_open(self,db,s,day,cutoff):
        # #29 keeps idle cash. The old money-ETF yield proxy is not a deposit
        # interest payment and must not accrue without a fund position.
        if policy29.active(s):return 0.
        rows=[json.loads(r[0]) for r in db.execute('SELECT body FROM cash_rates')]
        rows=[r for r in rows if instant(r['known_at'])<=instant(day+'T09:30:00+08:00')]
        if not rows:return 0.
        model=CashIncome(pd.DataFrame(rows));model.basis={d:b for d,b in s['cash_basis'].items() if d in model.rates}
        model.posted=set(s['cash_posted']);amount=model.opening(day)
        s['cash']+=amount;s['cash_posted']=sorted(model.posted);s['cash_income'].extend(model.events)
        return amount

    def _corporate(self,db,s,day,phase,cutoff):
        for raw, in db.execute('SELECT body FROM actions ORDER BY id'):
            a=json.loads(raw);aid=a['event_id'];asset=a['symbol']
            if instant(a['known_at'])>cutoff:continue
            # Retrospective rehearsal keeps the real source receipt clock while
            # applying confirmed events on their economic dates. Paper must
            # have known the event by that session's open.
            if self.mode=='paper' and phase=='open' and instant(a['known_at'])>instant(day+'T09:30:00+08:00'):continue
            if a['type']=='split' and phase=='open' and a['effective_date']==day and aid not in s['applied_actions']:
                ratio=number(a['ratio'])
                if ratio<=0:raise ValueError('Invalid split ratio')
                for lot in s['lots']:
                    if lot['symbol']==asset:lot['quantity']*=ratio
                if asset in s['marks']:s['marks'][asset]['price']/=ratio
                s['applied_actions'].append(aid)
            elif a['type']=='cash_dividend':
                if phase=='close' and a['record_date']==day and aid not in s['entitlements']:
                    s['entitlements'][aid]=sum(l['quantity'] for l in s['lots'] if l['symbol']==asset)
                if phase=='open' and a['ex_date']==day and aid not in s['applied_actions']:
                    qty=s['entitlements'].get(aid)
                    if qty is None:
                        rows=db.execute('SELECT state FROM history WHERE id=? AND kind=? AND at LIKE ? ORDER BY seq DESC LIMIT 1',
                            (s['portfolio_id'],'CLOSE',a['record_date']+'%')).fetchone()
                        prior=json.loads(rows[0]) if rows else {'lots':[]}
                        qty=sum(l['quantity'] for l in prior['lots'] if l['symbol']==asset)
                    amount=qty*number(a['cash_per_share'])
                    s['claims'][aid]=dict(amount=amount,payment_date=a['payment_date'],symbol=asset)
                    lots=[l for l in s['lots'] if l['symbol']==asset];total=sum(l['quantity'] for l in lots)
                    if total:
                        for lot in lots:lot['cost']-=amount*lot['quantity']/total
                    s['applied_actions'].append(aid)
                if phase=='close' and aid in s['claims'] and a['payment_date']<=day:
                    s['cash']+=s['claims'].pop(aid)['amount']

    def _quote(self,quotes,asset,day,kind,cutoff):
        q=quotes.get(asset) or quotes.get(asset[2:])
        if not q or q.get('day',q.get('date'))!=day:return None
        if q.get('price_basis','unadjusted')!='unadjusted':raise ValueError('Live paper book needs unadjusted execution marks')
        if not q.get('source') or not q.get('observed_at'):return None
        observed=instant(q['observed_at'])
        if observed>cutoff:return None
        earliest=instant(day+('T09:25:00+08:00' if kind=='open' else 'T15:00:00+08:00'))
        if observed<earliest:return None
        value=q.get(kind)
        if value is None or not math.isfinite(float(value)) or float(value)<=0:return None
        return dict(q,price=float(value),observed_at=stamp(observed))

    def _fill(self,db,s,order,side,qty,price,day,at,quote):
        qty=float(qty)
        if qty<=0:return None
        # Check the whole sell order before mutating any inventory or cash.
        # All instruments follow the Owner's T+1 convention, including ETFs.
        sellable=sum(l['quantity'] for l in s['lots'] if l['symbol']==order['symbol'] and
                     l['sleeve']==order['sleeve'] and l['buy_day']<day and
                     (not order.get('origin_order_id') or l['origin']['id']==order['origin_order_id']))
        if side=='sell' and qty>sellable+1e-8:
            order.update(status='void',reason='T1_sellable_quantity_exceeded',actual_quantity=0.,
                         requested_sell_quantity=qty,sellable_quantity=sellable,
                         rejected_at=stamp(at),rejected_day=day)
            if not any(o['id']==order['id'] for o in s['orders']):s['orders'].append(order)
            return None
        asset=order['symbol'];sleeve=order['sleeve'];notional=qty*price;fee=round(notional*FEE,2)
        costs=None
        if policy29.active(s):
            config=s.get('permissions',{}).get('restrictions',{})
            costs=FeeModel(commission_rate=config.get('commission_rate',.0003),
                minimum=config.get('minimum_commission',5.)).calculate(day,side.upper(),price,Decimal(str(qty)))
            if etf(asset):costs.update(stamp_tax=0.,transfer_fee=0.)
            costs['slippage']=round(notional*.001,2)
            fee=round(sum(costs.values()),2)
            if side=='buy' and notional+fee>s['cash']+1e-8:
                order.update(status='no_budget_or_lot',actual_quantity=0.,reason_pending='cash_after_actual_costs')
                return None
        order_audit=day>='2026-11-12' and s['portfolio_id']=='trader-xuntian-v1'
        if order_audit and side=='buy':
            from .order_review import short_cycle
            short_cycle(order)
            order.setdefault('holding_cycle','短线')
            order.setdefault('buy_reason',order.get('reason'))
            if not order['buy_reason']:raise ValueError('新开仓缺买入理由')
        origin=copy.deepcopy(order);pnl=None;deviation_quantity=0.;deviation_basis=0.;sold_lots=[]
        if side=='buy':
            s['cash']-=notional+fee
            s['lots'].append(dict(symbol=asset,sleeve=sleeve,quantity=qty,cost=notional+fee,buy_day=day,origin=origin))
        else:
            remaining=qty;basis=0.
            for lot in sorted(s['lots'],key=lambda l:l['buy_day']):
                if lot['symbol']!=asset or lot['sleeve']!=sleeve or lot['buy_day']>=day:continue
                if order.get('origin_order_id') and lot['origin']['id']!=order['origin_order_id']:continue
                take=min(remaining,lot['quantity']);part=lot['cost']*take/lot['quantity']
                if order_audit:
                    original=lot['origin']
                    sold_lots.append(dict(order_id=original['id'],quantity=take,holding_cycle='短线',
                        buy_reason=original.get('buy_reason') or original.get('reason'),buy_day=lot['buy_day'],
                        realized_pnl=round(take*price-fee*take/qty-part,2)))
                if lot['origin'].get('deviation_reason'):
                    deviation_quantity+=take;deviation_basis+=part
                lot['quantity']-=take;lot['cost']-=part;basis+=part;remaining-=take
                if remaining<1e-8:break
            if remaining>1e-6:raise ValueError('T+1 inventory shortage')
            s['lots']=[l for l in s['lots'] if l['quantity']>1e-8]
            s['cash']+=notional-fee;pnl=notional-fee-basis
            s['loss_streak']=s['loss_streak']+1 if pnl<0 else 0
        s['fees']+=fee
        trade=dict(portfolio_id=s['portfolio_id'],account_id=ACCOUNT_ID,day=day,recorded_at=stamp(at),side=side,
            symbol=asset,sleeve=sleeve,quantity=qty,price=price,notional=notional,fee=fee,pnl=pnl,
            decision_id=order['decision_id'],order_id=order['id'],rules_version=order['rules_version'],
            references=order['references'],reason=order.get('reason'),source=quote['source'],observed_at=quote['observed_at'])
        if side=='sell':trade['sellable_before']=sellable
        if order_audit:
            if side=='sell':trade['sold_lots']=sold_lots
            else:trade.update(holding_cycle=origin['holding_cycle'],buy_reason=origin['buy_reason'])
        if side=='sell' and policy29.active(s):
            trade['deviation_realized_pnl']=deviation_quantity*price-fee*deviation_quantity/qty-deviation_basis
        if costs:trade.update(costs=costs,commission_basis='existing_paper_broker_assumption',slippage_rate=.001)
        for k in ('pattern_id','env_cell','gap_cap','exit_rules','card_id','basis','theme_id',
                  'entry_type','exit_plan','deviation_reason','source_refs','etf_reason','policy_version','execution_window','condition','position_level','position_basis'):
            if k in order:trade[k]=order[k]
        db.execute('INSERT INTO trades(book,day,body) VALUES(?,?,?)',(s['portfolio_id'],day,packed(trade)))
        return trade

    def settle_open(self,day,quotes,cutoff=None,*,cash_returns=(),corporate_actions=(),portfolio_id=None):
        at=instant(cutoff) if cutoff else now()
        if day not in self.calendar:raise ValueError('Not an exchange session')
        if at>now() or day>now().date().isoformat() or day>at.date().isoformat():
            return dict(status='pending_future_open',day=day,trades=[])
        if at.date().isoformat()==day and at.time()<datetime.fromisoformat(day+'T09:30:00').time():
            return dict(status='pending_before_open',day=day,trades=[])
        output=[];states={}
        with self.write() as db:
            self._input(db,cash_returns,corporate_actions,at)
            ids=[portfolio_id] if portfolio_id else [r[0] for r in db.execute('SELECT id FROM books ORDER BY id')]
            for book in ids:
                s=self._get(db,book)
                new_policy=policy29.active(s)
                if s.get('retired'):states[book]=self._view(s,day);continue
                if at<instant(s['known_at']):raise ValueError('Open observation predates known state')
                if day in s['close_days']:states[book]=self._view(s,day);continue
                self._cash_open(db,s,day,at);self._corporate(db,s,day,'open',at)
                held={(l['sleeve'],l['symbol']) for l in s['lots']}
                todo=[o for o in s['orders'] if o['execute_day']==day and o['status']=='pending']
                if new_policy and day>='2026-11-09':
                    from .intraday_feed import price_points
                    from .intraday import match_book
                    events=price_points(day,at,quotes,'open',conditional_only=True)
                    filled,_=match_book(self,db,s,events,at,replay=self.mode=='rehearsal')
                    output.extend(filled)
                    todo=[o for o in todo if o['status']=='pending']
                for o in todo:
                    from .conditions import opening_compatible
                    if new_policy and not opening_compatible(o) and day>='2026-11-09':
                        o.setdefault('reason_pending','missing_actual_open_condition_data')
                    elif new_policy and not opening_compatible(o) and o.get('execution_window','open') not in ('open','09:30'):
                        o['reason_pending']='awaiting_intraday_engine_29_6'
                    elif new_policy and not opening_compatible(o):
                        o['reason_pending']='awaiting_conditional_engine_29_6'
                todo=[o for o in todo if not new_policy or opening_compatible(o)]
                keys=held|{(o['sleeve'],o['symbol']) for o in todo};marks={}
                for sl,asset in keys:
                    q=self._quote(quotes,asset,day,'open',at)
                    if q:
                        marks[asset]=q;s['marks'][asset]=dict(price=q['price'],known_at=q['observed_at'],day=day,phase='open',source=q['source'])
                view=self._view(s,day);equity=view['known_equity'];self._risk_state(s,equity)
                limits=self._limits(s,equity);cap=limits['total']
                current={(p['sleeve'],p['symbol']):p['market_value']/equity for p in view['positions']}
                targets=dict(current);order_map={(o['sleeve'],o['symbol']):o for o in todo if not o.get('mandatory')}
                for o in todo:
                    if o.get('mandatory'):
                        key=o['sleeve'],o['symbol']
                        if key in order_map:order_map[key].update(status='blocked_by_exit',reason='mandatory_close_exit')
                        order_map[key]=o
                for key,o in order_map.items():
                    old=current.get(key,0.);new=o['target_weight']
                    targets[key]=old if o['action']=='hold' else min(new,old) if o['action'] in ('reduce','sell') else max(new,old)
                    if not new_policy and key[0]=='medium' and o['action'] in ('buy','add'):
                        card=s.get('permissions',{}).get('active_cards',{}).get(o.get('card_id'),{})
                        state=card.get('status',card.get('state'))
                        allowed=card.get('active',True) and key[1] in card.get('symbols',[]) and (state=='参与' or
                            state=='等好价格' and (o.get('good_price_trigger',False) or o.get('setup')=='goodprice'))
                        if not allowed:targets[key]=min(old,new);o['risk_adjustment']='inactive_or_untriggered_mainline_card'
                    if not new_policy and key[0]=='short' and o['action'] in ('buy','add'):
                        if not (o.get('pattern_id') and o.get('env_cell') is not None and o.get('usable',False) and
                                o.get('env_cell')==s.get('permissions',{}).get('environment_cell')):
                            targets[key]=0.;o['risk_adjustment']='short_pattern_not_usable'
                    if not new_policy and key[0]=='core' and key[1] not in ('SH510300','SH515080'):
                        targets[key]=0.;o['risk_adjustment']='core_requires_broad_or_dividend_etf'
                for asset in {a for _,a in targets}:
                    max_weight=(limits.get('stock',.12) if new_policy else .1) if not etf(asset) else 1.
                    if new_policy and not etf(asset):
                        amount=s.get('permissions',{}).get('stock_liquidity',{}).get(asset,{}).get('amount5_mean_yuan')
                        if amount is None:
                            # Unknown liquidity prevents an addition, never forces a sale.
                            max_weight=min(max_weight,sum(current.get(k,0.) for k in targets if k[1]==asset))
                            for k,o in order_map.items():
                                if k[1]==asset and o['action'] in ('buy','add'):o['risk_adjustment']='missing_prior5_amount'
                        else:max_weight=min(max_weight,.02*number(amount)/equity)
                    asset_keys=[k for k in targets if k[1]==asset]
                    total=sum(targets[k] for k in asset_keys)
                    if total>max_weight:
                        for k in asset_keys:targets[k]*=max_weight/total
                for k in targets:
                    if not new_policy and k[0]=='medium' and etf(k[1]):targets[k]=min(targets[k],.25)
                themes={}
                for k in targets:
                    if not new_policy and k[0]!='medium':continue
                    origin=order_map.get(k) or next((l['origin'] for l in s['lots'] if (l['sleeve'],l['symbol'])==k),{})
                    theme=origin.get('theme_id') or origin.get('card_id') or k[1]
                    themes.setdefault(theme,[]).append(k)
                for group in themes.values():
                    value=sum(targets[k] for k in group)
                    theme_cap=(1. if book.startswith('benchmark-') else limits.get('theme',.30)) if new_policy else .25
                    if value>theme_cap:
                        for k in group:targets[k]*=theme_cap/value
                for k in targets:
                    if k[0]=='short':targets[k]=min(targets[k],limits['short_single'])
                for sl in SLEEVES:
                    total_sleeve=sum(v for k,v in targets.items() if k[0]==sl)
                    if total_sleeve>limits[sl]:
                        for k in targets:
                            if k[0]==sl:targets[k]*=limits[sl]/total_sleeve
                total=sum(targets.values())
                if total>cap:
                    for k in targets:targets[k]*=cap/total
                for k,o in order_map.items():
                    o.update(requested_target_weight=o['target_weight'],applied_target_weight=targets[k])
                    if abs(targets[k]-o['target_weight'])>1e-10 and o['action']!='hold':
                        o.setdefault('risk_adjustment','hard_cap_or_qualification_trim')
                # At most one full sale and repurchase: reserve 2*fee of opening
                # NAV so later fills cannot push an earlier sleeve over its cap.
                turnover=sum(abs(v-current.get(k,0.)) for k,v in targets.items())
                target_equity=equity if book.startswith('benchmark-') or turnover<1e-12 else equity*(1-2*FEE)
                def risk_order(key):
                    lots=[l for l in s['lots'] if (l['sleeve'],l['symbol'])==key]
                    previous=lots[0]['origin'] if lots else None
                    return dict(previous or {},id='risk:'+day+':'+key[0]+':'+key[1],symbol=key[1],sleeve=key[0],
                        decision_id=(s['last_decision'] or {}).get('decision_id','hard-risk'),
                        rules_version=(s['last_decision'] or {}).get('rules_version','risk-v1'),
                        references=(previous or {}).get('references',[]),reason='hard_risk_cap')
                # Reductions precede purchases. Pending missing quotes never become a fabricated fill.
                for key in sorted(targets):
                    sl,asset=key;q=marks.get(asset);o=order_map.get(key)
                    if q is None:
                        if o:o['reason_pending']='missing_actual_open'
                        continue
                    lots=[l for l in s['lots'] if (l['sleeve'],l['symbol'])==key]
                    qty=sum(l['quantity'] for l in lots);closable=sum(l['quantity'] for l in lots if l['buy_day']<day)
                    desired=targets[key]*target_equity/q['price']
                    if qty>desired+1e-8:
                        lower=q.get('lower')
                        if lower is not None and q['price']<=number(lower)+number(q.get('tick',.01))*.51:
                            if o:o['reason_pending']='opening_lower_limit'
                            continue
                        wanted=(qty-desired)/(1-targets[key]*FEE)
                        # Preserve the requested size. _fill rejects a T+1
                        # violation rather than silently selling only old lots.
                        sell=sell_quantity(asset,wanted,qty,qty)
                        if sell:
                            trade=self._fill(db,s,o or risk_order(key),'sell',sell,q['price'],day,at,q)
                            if trade is None:continue
                            output.append(trade)
                        if o and o['action'] in ('sell','reduce','hold'):
                            o.update(status='filled' if qty-sell<=desired+1e-6 else 'pending',actual_quantity=sell)
                            if not sell:o['reason_pending']='T1_or_minimum_quantity'
                    elif o and o['action'] in ('sell','reduce','hold'):o.update(status='no_change',actual_quantity=0.)
                missing_held=any(a not in marks for _,a in held)
                for key in sorted(targets):
                    o=order_map.get(key)
                    if not o or o['status']!='pending' or o['action'] not in ('buy','add'):continue
                    q=marks.get(key[1])
                    if q is None or missing_held:o['reason_pending']='missing_actual_open_or_held_mark';continue
                    upper=q.get('upper')
                    if upper is None or not math.isfinite(float(upper)) or float(upper)<=0:o['reason_pending']='missing_upper_limit';continue
                    if q['price']>=float(upper)-number(q.get('tick',.01))*.51:o.update(status='void',reason='opening_limit');continue
                    if o.get('gap_cap') is not None:
                        prior=q.get('prev_close')
                        if prior is None or not math.isfinite(float(prior)) or float(prior)<=0:o['reason_pending']='missing_gap_reference';continue
                        if q['price']>float(prior)*(1+number(o['gap_cap']))+1e-10:o.update(status='void',reason='pattern_gap_cap');continue
                    qty=sum(l['quantity'] for l in s['lots'] if (l['sleeve'],l['symbol'])==key)
                    desired=max(0.,targets[key]*target_equity/q['price']-qty)
                    market_value=sum(l['quantity']*s['marks'][l['symbol']]['price'] for l in s['lots'])
                    nav=s['cash']+market_value+sum(c['amount'] for c in s['claims'].values())
                    headroom=max(0.,(cap*nav-market_value)/(1+cap*FEE))
                    affordable=min(s['cash']/(1+FEE),headroom,desired*q['price'])
                    sleeve_value=sum(l['quantity']*s['marks'][l['symbol']]['price'] for l in s['lots'] if l['sleeve']==key[0])
                    affordable=min(affordable,max(0.,(limits[key[0]]*nav-sleeve_value)/(1+limits[key[0]]*FEE)))
                    single_limit=(limits.get('stock',.12) if not etf(key[1]) else 1.) if new_policy else limits['short_single'] if key[0]=='short' else .1 if not etf(key[1]) else .25 if key[0]=='medium' else 1.
                    asset_value=sum(l['quantity']*s['marks'][l['symbol']]['price'] for l in s['lots'] if l['symbol']==key[1])
                    affordable=min(affordable,max(0.,(single_limit*nav-asset_value)/(1+single_limit*FEE)))
                    if new_policy:
                        affordable=min(affordable,max(0.,s['cash']-5)/(1+.00181))
                    buy=quantity_for(key[1],affordable/q['price'])
                    if buy:
                        trade=self._fill(db,s,o,'buy',buy,q['price'],day,at,q)
                        if trade is None:continue
                        output.append(trade)
                        o.update(status='filled',actual_quantity=buy,applied_target_weight=targets[key])
                    else:o.update(status='no_budget_or_lot',actual_quantity=0.,applied_target_weight=targets[key])
                s['cash_basis'][day]=s['cash']
                if day not in s['open_days']:s['open_days'].append(day)
                s['last_open_day']=day
                states[book]=self._save(db,s,at,'OPEN')
        return dict(status='observed_paper_open',day=day,trades=output,portfolios=states)

    def _close_exits(self,s,day,quotes,at):
        checks=[]
        if s.get('screenplay_plan') and s['portfolio_id']=='trader-xuntian-v1':return checks
        for sleeve,asset in sorted({(l['sleeve'],l['symbol']) for l in s['lots']}):
            q=self._quote(quotes,asset,day,'close',at)
            if not q:continue
            triggered=[];origin=None
            for lot in s['lots']:
                if (lot['sleeve'],lot['symbol'])!=(sleeve,asset):continue
                exit_origin=lot.get('exit_origin',lot['origin'])
                rules=exit_origin.get('exit_rules',{});entry=lot['cost']/lot['quantity']
                ret=q['price']/entry-1
                sessions=bisect_right(self.calendar,day)-bisect_right(self.calendar,lot['buy_day'])+1
                reasons=[]
                if 'stop_loss_pct' in rules and ret<=rules['stop_loss_pct']:reasons.append('stop_loss_pct')
                if 'take_profit_pct' in rules and ret>=rules['take_profit_pct']:reasons.append('take_profit_pct')
                if 'max_holding_sessions' in rules and sessions>=rules['max_holding_sessions']:reasons.append('max_holding_sessions')
                if 'close_below' in rules and q['price']<=rules['close_below']:reasons.append('close_below')
                if 'close_above' in rules and q['price']>=rules['close_above']:reasons.append('close_above')
                if 'close_below_field' in rules:
                    field=rules['close_below_field'];value=q.get(field)
                    if value is None:checks.append(dict(symbol=asset,sleeve=sleeve,status='missing_exit_field',field=field))
                    elif q['price']<=number(value):reasons.append('close_below_'+field)
                if reasons:triggered.extend(reasons);origin=exit_origin
            if not triggered:continue
            order_id='close-exit:'+day+':'+sleeve+':'+asset
            if any(o['id']==order_id or (o.get('mandatory') and o['status']=='pending' and
                    (o['sleeve'],o['symbol'])==(sleeve,asset)) for o in s['orders']):continue
            i=bisect_right(self.calendar,day)
            if i>=len(self.calendar):raise ValueError('Calendar does not cover close exit')
            s['orders'].append(dict(origin,id=order_id,decision_id=origin['decision_id'],decided_at=stamp(at),
                execute_day=self.calendar[i],action='sell',target_weight=0.,status='pending',mandatory=True,
                execution_window='open',order_type='market',condition=None,limit_price=None,
                reason='close_exit:'+','.join(sorted(set(triggered)))))
            checks.append(dict(symbol=asset,sleeve=sleeve,status='queued_next_open',order_id=order_id))
        return checks

    def mark_close(self,day,quotes,cutoff=None,*,cash_returns=(),corporate_actions=(),portfolio_id=None):
        at=instant(cutoff) if cutoff else now()
        if day not in self.calendar:raise ValueError('Not an exchange session')
        if at>now() or day>at.date().isoformat() or day>now().date().isoformat():return dict(status='pending_future_close',day=day)
        if at.date().isoformat()==day and at.hour<15:return dict(status='pending_before_close',day=day)
        result={}
        with self.write() as db:
            self._input(db,cash_returns,corporate_actions,at)
            ids=[portfolio_id] if portfolio_id else [r[0] for r in db.execute('SELECT id FROM books ORDER BY id')]
            for book in ids:
                s=self._get(db,book)
                if at<instant(s['known_at']):raise ValueError('Close observation predates state')
                # Unfilled orders belong to this open only; a later session needs a fresh decision.
                for o in s['orders']:
                    if o['execute_day']==day and o['status']=='pending':
                        if o.get('mandatory'):
                            i=bisect_right(self.calendar,day)
                            if i>=len(self.calendar):raise ValueError('Calendar does not cover pending exit')
                            o['execute_day']=self.calendar[i]
                        else:o.update(status='unfilled',reason_pending=o.get('reason_pending','open_not_observed'))
                for asset in {l['symbol'] for l in s['lots']}:
                    q=self._quote(quotes,asset,day,'close',at)
                    if q:s['marks'][asset]=dict(price=q['price'],known_at=q['observed_at'],day=day,phase='close',source=q['source'])
                self._corporate(db,s,day,'close',at)
                if s.get('t_plans'):
                    from .t_orders import expire
                    expire(s,at)
                view=self._view(s,day);s['last_close_equity']=view['known_equity'];self._risk_state(s,view['known_equity'])
                s['peak_equity']=max(s['peak_equity'],view['known_equity'])
                s['exit_checks']=self._close_exits(s,day,quotes,at)
                if day not in s['close_days']:s['close_days'].append(day)
                result[book]=self._save(db,s,at,'CLOSE')
        return dict(status='observed_paper_close',day=day,portfolios=result)

    def trades(self,portfolio_id):
        with closing(sqlite3.connect(f'file:{self.path.as_posix()}?mode=ro',uri=True)) as db:
            return [json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? ORDER BY seq',(portfolio_id,))]

    def settle_intraday(self,events,cutoff=None,*,portfolio_id=None,replay=False):
        from . import intraday
        at=instant(cutoff) if cutoff else now()
        if at>now():raise ValueError('Future execution observation refused')
        if replay and self.mode!='rehearsal':raise ValueError('Historical event replay requires an isolated rehearsal book')
        if self.mode=='paper' and not intraday.enabled(at.date().isoformat()):
            return dict(status='intraday_not_enabled_29_6',trades=[],checks=[])
        output=[];checks=[];states={}
        with self.write() as db:
            ids=[portfolio_id] if portfolio_id else [r[0] for r in db.execute('SELECT id FROM books')]
            for book in ids:
                s=self._get(db,book)
                if s.get('retired') or not policy29.active(s):continue
                if at<instant(s['known_at']):raise ValueError('Execution observation predates known state')
                delivered=list(events)
                if not replay:
                    delivered.extend(dict(symbol=asset,day=at.date().isoformat(),kind='clock',end_at=stamp(at))
                        for asset in {l['symbol'] for l in s['lots']}|{o['symbol'] for o in s['orders'] if o['status']=='pending' and o['execute_day']==at.date().isoformat()})
                trades,observations=intraday.match_book(self,db,s,delivered,at,replay=replay)
                if s.get('t_plans'):
                    from .t_orders import process
                    t_trades,t_checks=process(self,db,s,delivered,at,replay=replay)
                    trades.extend(t_trades);observations.extend(t_checks)
                output.extend(trades);checks.extend(dict(c,portfolio_id=book) for c in observations)
                states[book]=self._save(db,s,at,'INTRADAY_REHEARSAL' if replay else 'INTRADAY')
        result=dict(status='intraday_rehearsal' if replay else 'observed_intraday',trades=output,checks=checks,portfolios=states)
        if replay:result.update(actual_processed_at=now().isoformat(),interpretation='隔离账本按历史市场钟做撮合彩排；来源实际取得钟保留，不是当年已发出的模型预测或前向成绩。')
        return result

    def queue_t(self,portfolio_id,decision_id,decided_at,execute_day,action):
        from .t_orders import queue
        return queue(self,portfolio_id,decision_id,decided_at,execute_day,action)

    def deviation_results(self,portfolio_id):
        trades=self.trades(portfolio_id)
        return dict(buy_fills=sum(t['side']=='buy' and bool(t.get('deviation_reason')) for t in trades),
            realized_pnl=sum(t.get('deviation_realized_pnl',0.) for t in trades),
            basis='原买入批次的偏离标记；卖出费用按该批次成交数量分摊')


def open_or_connect(db_path,calendar,*,mode='paper',account_directory=ACCOUNT_DIRECTORY):
    return Ledger(db_path,calendar,mode=mode,account_directory=account_directory)
