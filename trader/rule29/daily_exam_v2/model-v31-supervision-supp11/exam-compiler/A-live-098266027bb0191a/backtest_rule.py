"""#23-5 fixed-playbook replay through the forward ledger, without model calls.

Prices retain their actual archive receipt clock. Signal day is the historical
session; accounting/processing happens now in an isolated rehearsal database.
Qualification uses only setup trades whose exit session is before signal day.
"""
from bisect import bisect_left
from datetime import datetime
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
import argparse
import json
import math
import sys
import time

import numpy as np
import pandas as pd

if __package__ in (None,''):
    sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
    from trader.ledger import Ledger,now,TZ,execution_permissions
    from trader.rule_trader import propose_actions,benchmark_actions
    from trader.inputs import EXCLUDED
else:
    from .ledger import Ledger,now,TZ,execution_permissions
    from .rule_trader import propose_actions,benchmark_actions
    from .inputs import EXCLUDED

HERE=Path(__file__).resolve().parent
WORK=HERE.parent
LOCAL=WORK/'tournament/midline19'
BOOK=HERE/'playbook'
OUT=HERE/'backtest'
FIRST='2020-08-03'
LAST='2026-10-30'
RULE='trader-rule-v1'
CONTROLS=('benchmark-510300','benchmark-515080')
VERSION='playbook-v1-grade-asof-no-historical-cards'


def clean(r):
    return {k:(v.item() if isinstance(v,np.generic) else v) for k,v in r.items()
            if v is not None and not (isinstance(v,(float,np.floating)) and pd.isna(v))}


def grade_key(r):
    band=r.get('band')
    return (r['pattern_id'],r['env_cell'],r.get('instrument_kind','stock'),
        int(band) if band is not None and pd.notna(band) else 0)


class AsOfGrades:
    """Fixed 50/20-trade and positive/trimmed-positive gates; no final CSV flag."""
    def __init__(self,trades):
        self.groups={};self.cache={}
        valid=trades.loc[trades.status.eq('resolved')&trades.exit_day.notna()&trades.net_return.notna()]
        for key,g in valid.groupby(['pattern_id','env_cell','instrument_kind','band'],dropna=False):
            g=g.sort_values(['exit_day','day','symbol'])
            k=(key[0],key[1],key[2],int(key[3]) if pd.notna(key[3]) else 0)
            self.groups[k]=(g.exit_day.tolist(),g.net_return.to_numpy(float),g.sleeve.iloc[0])

    def at(self,day,row):
        key=grade_key(row);cache_key=day,key
        if cache_key in self.cache:return self.cache[cache_key]
        dates,values,sleeve=self.groups.get(key,([],np.array([]),row.get('sleeve','short')))
        n=bisect_left(dates,day)  # Exit today is intentionally not part of today's gate.
        v=values[:n];trim=np.sort(v)[:max(0,n-math.ceil(n*.05))]
        mean=float(v.mean()) if n else None;trimmed=float(trim.mean()) if len(trim) else None
        minimum=50 if sleeve=='short' else 20
        usable=bool(n>=minimum and mean>0 and trimmed is not None and trimmed>=0 and key[2]!='index_proxy')
        result=dict(n=n,mean_net=mean,trimmed_mean=trimmed,usable=usable,
            last_finished_day=dates[n-1] if n else None,minimum=minimum)
        self.cache[cache_key]=result
        return result

    def audit(self,signals):
        rows=[]
        for r in signals.to_dict('records'):
            if not FIRST<=r['day']<=LAST:continue
            g=self.at(r['day'],r)
            reason=('index_proxy_not_tradable' if r['instrument_kind']=='index_proxy' else
                'historical_cards_missing' if r['sleeve']=='medium' else
                'owner_excluded_stock' if r['symbol'] in EXCLUDED else
                'asof_grade_pass' if g['usable'] else 'asof_grade_not_passed')
            rows.append(dict(day=r['day'],symbol=r['symbol'],pattern_id=r['pattern_id'],sleeve=r['sleeve'],
                env_cell=r['env_cell'],instrument_kind=r['instrument_kind'],band=r.get('band'),**g,
                eligible=bool(reason=='asof_grade_pass'),reason=reason))
        return pd.DataFrame(rows)


class ReplayLedger(Ledger):
    """Same accounting/execution; retain latest full snapshot, export daily NAV.

    A replay does not need thousands of cumulative JSON copies per book. The
    decisions/trades tables remain intact; earlier daily NAV is exported in CSV.
    """
    def _save(self,db,s,at,kind):
        result=super()._save(db,s,at,kind)
        db.execute('DELETE FROM history WHERE id=? AND seq<(SELECT MAX(seq) FROM history WHERE id=?)',
            (s['portfolio_id'],s['portfolio_id']))
        return result


def load_cash():
    path=HERE/'data/cash-511880.csv'
    if not path.exists():path=WORK/'tournament/p2_replay/diagnostics17/inputs/cash-511880.csv'
    f=pd.read_csv(path);rows=[]
    for r in f.to_dict('records'):
        r=clean(r)
        r.setdefault('known_at',r['cash_return_available_by_date']+'T23:59:59.999999+08:00')
        rows.append(r)
    return path,rows


def load_playbook_inputs():
    """Read producer-defined triggers and outcomes without extra conditions."""
    info={};result=[]
    for name in ('signals_daily','exam_trades'):
        f=pd.read_parquet(BOOK/(name+'.parquet'))
        info[name]=dict(rows=len(f),same_tier_rows=int(f.pattern_id.eq('same-tier-catchup').sum()))
        result.append(f)
    return *result,info


def load_actions():
    rows=[]
    for r in pd.read_csv(LOCAL/'etf_dividends.csv').to_dict('records'):
        if r['ex_date']<FIRST or r['record_date']>LAST:continue
        rows.append(dict(event_id=r['symbol']+':cash:'+r['ex_date'],symbol=r['symbol'],type='cash_dividend',
            known_at=r['known_at'],record_date=r['record_date'],ex_date=r['ex_date'],payment_date=r['payment_date'],
            cash_per_share=float(r['cash_dividend_cny_per_share']),source=r['source_html']))
    for r in json.loads((LOCAL/'etf_splits.json').read_text('utf-8-sig')):
        if not FIRST<=r['effective_date']<=LAST:continue
        rows.append(dict(event_id=r['symbol']+':split:'+r['effective_date'],symbol=r['symbol'],type='split',
            known_at=r['known_at'],effective_date=r['effective_date'],ratio=float(r['new_shares_per_old_share']),source=r['source_html']))
    return rows


def tick_round(x):return float(Decimal(str(x)).quantize(Decimal('.001'),rounding=ROUND_HALF_UP))


class HistoricalQuotes:
    def __init__(self,bars,stock_symbols,actions):
        self.bars=bars.set_index(['symbol','day']).sort_index();self.actions=actions
        self.stock={};self.symbols={};self.days={};self.factor_warnings=[]
        if stock_symbols:
            path=WORK/'handoff/claude/daily_ohlc.npz'
            self.stock_observed=datetime.fromtimestamp(path.stat().st_mtime,TZ).isoformat()
            with np.load(path,allow_pickle=False) as z:
                days=[str(x) for x in z['days']];symbols=[str(x) for x in z['symbols']]
                names=sorted(set(stock_symbols)&set(symbols));cols=[symbols.index(s) for s in names]
                self.days={d:i for i,d in enumerate(days)};self.symbols={s:i for i,s in enumerate(names)}
                for key in ('open','close','low','upper','lower','factor'):
                    self.stock[key]=z[key][:,cols].copy()
            self.stock_source=str(path)

    def quote(self,day,asset,phase):
        if (asset,day) in self.bars.index:
            r=self.bars.loc[(asset,day)];value=float(r[phase])
            if not math.isfinite(value) or value<=0:return None
            q=dict(day=day,observed_at=r.observed_at,source=str(LOCAL/'bars.parquet'),
                price_basis='unadjusted',tick=.001,factor=1.,**{phase:value})
            if phase=='open':
                prior=float(r.prev_close)
                for a in self.actions:
                    if a['symbol']!=asset:continue
                    if a['type']=='cash_dividend' and a['ex_date']==day:prior-=a['cash_per_share']
                    elif a['type']=='split' and a['effective_date']==day:prior/=a['ratio']
                if math.isfinite(prior) and prior>0:q.update(prev_close=prior,upper=tick_round(prior*1.1),lower=tick_round(prior*.9))
            return q
        t=self.days.get(day);j=self.symbols.get(asset)
        if t is None or j is None:return None
        factor=float(self.stock['factor'][t,j]);value=float(self.stock[phase][t,j])
        if not math.isfinite(factor) or factor<=0 or not math.isfinite(value) or value<=0:return None
        q=dict(day=day,observed_at=self.stock_observed,source=self.stock_source,price_basis='unadjusted',
            tick=.01,factor=1.,**{phase:value/factor})
        if phase=='open':
            for k in ('upper','lower'):
                v=float(self.stock[k][t,j])
                if math.isfinite(v) and v>0:q[k]=v/factor
            if t:q['prev_close']=float(self.stock['close'][t-1,j])/factor
        else:
            for n in (10,60):
                values=self.stock['close'][max(0,t-n+1):t+1,j]
                if len(values)==n and np.isfinite(values).all():q['ma'+str(n)]=float(values.mean())/factor
        return q

    def low(self,day,asset):
        if (asset,day) in self.bars.index:return float(self.bars.loc[(asset,day),'low'])
        t=self.days.get(day);j=self.symbols.get(asset)
        if t is None or j is None:return None
        return float(self.stock['low'][t,j]/self.stock['factor'][t,j])

    def inspect_held_factors(self,day,lots):
        t=self.days.get(day)
        if t is None or t==0:return
        for asset in sorted({l['symbol'] for l in lots if l['buy_day']<day}):
            j=self.symbols.get(asset)
            if j is None:continue
            before=float(self.stock['factor'][t-1,j]);after=float(self.stock['factor'][t,j])
            if before>0 and after>0 and abs(after/before-1)>1e-5:
                self.factor_warnings.append(dict(day=day,symbol=asset,previous_factor=before,factor=after,
                    reason='stock_corporate_action_schedule_missing'))


class CoreAllocation:
    def __init__(self,bars,macro):
        index=bars.loc[bars.symbol.eq('SH000300')].set_index('day').sort_index()
        self.index=pd.DataFrame(dict(close=index.close,low60=index.low.shift(1).rolling(60,min_periods=60).min(),
            ma20=index.close.rolling(20,min_periods=20).mean()))
        self.macro=macro.set_index('day')

    def index_context(self,day):
        if day not in self.index.index:return {}
        r=self.index.loc[day]
        return dict(break_prior60=bool(r.close<r.low60) if pd.notna(r.low60) else None,
            restore_ma20=bool(r.close>=r.ma20) if pd.notna(r.ma20) else None)

    def candidates(self,day,account,cell):
        rows=[]
        if day in self.macro.index:
            r=self.macro.loc[day]
            if pd.notna(r.li_defense):
                # Producer already aligns H15 to its historical release clock;
                # its missing Brent branch remains nullable, never filled.
                rows.append(dict(symbol='SH515080' if bool(r.li_defense) else 'SH510300',sleeve='core',
                    pattern_id='rule-li-defense',role='allocation_switch',env_cell=cell,action='set_target',
                    target_weight=.6,max_open_gap=.03,exit_rules={},references=[],eligible=True))
        index=self.index_context(day)
        if index.get('break_prior60') or index.get('restore_ma20'):
            reduced=bool(index.get('break_prior60'))
            rows.append(dict(symbol='SH510300',sleeve='core',pattern_id='index-gates',role='allocation_overlay',
                env_cell=cell,action='reduce_core_cap' if reduced else 'restore_core_cap',
                target_weight=.3 if reduced else .6,max_open_gap=.03,exit_rules={},references=[],eligible=True))
        return rows


def prepare_candidates(signals,audit,quotes):
    rows={};allowed=set(zip(audit.loc[audit.eligible,'day'],audit.loc[audit.eligible,'symbol'],audit.loc[audit.eligible,'pattern_id']))
    for raw in signals.to_dict('records'):
        if (raw['day'],raw['symbol'],raw['pattern_id']) not in allowed:continue
        r=clean(raw);r.pop('source_observed_at',None);r.pop('exit_rules',None)
        if r['instrument_kind']!='stock' or r['sleeve']!='short':continue
        if r['symbol'][:2] not in ('SH','SZ'):continue
        r.update(usable=True,eligible=True,target_weight=.05,action='buy',references=[])
        if r['pattern_id']=='mainline-ma-pullback':r['exit_rules']={'close_below_field':'ma10'}
        else:
            low=quotes.low(r['day'],r['symbol'])
            if low is None or not math.isfinite(low):continue
            r['exit_rules']={'close_below':low}
        rows.setdefault(r['day'],[]).append(r)
    return rows


def summary(equity,trades):
    rows=[]
    for period,first,last in [('development',FIRST,'2023-12-31'),('exam','2024-01-01',LAST)]:
        for book,g in equity.groupby('book'):
            g=g.sort_values('day');f=g.loc[g.day.between(first,last)]
            prior=g.loc[g.day.lt(first)]
            initial=float(prior.equity.iloc[-1]) if len(prior) else 10_000_000.
            start=pd.Timestamp(prior.day.iloc[-1]) if len(prior) else pd.Timestamp(first)
            years=(pd.Timestamp(f.day.iloc[-1])-start).days/365.25
            nav=np.r_[initial,f.equity.to_numpy(float)];dd=1-nav/np.maximum.accumulate(nav)
            annual=float((nav[-1]/initial)**(1/years)-1);mdd=float(dd.max())
            t=trades.loc[trades.book.eq(book)&trades.day.between(first,last)]
            rows.append(dict(period=period,book=book,start=f.day.iloc[0],end=f.day.iloc[-1],sessions=len(f),
                initial=initial,terminal=float(nav[-1]),total_return=float(nav[-1]/initial-1),annual=annual,
                max_drawdown=mdd,return_drawdown=annual/mdd if mdd else None,trades=len(t),fees=float(t.fee.sum()),
                short_buys=int((t.side.eq('buy')&t.sleeve.eq('short')).sum()),
                mean_core_exposure=float(f.core_value.div(f.equity).mean()),mean_short_exposure=float(f.short_value.div(f.equity).mean())))
    return pd.DataFrame(rows)


def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True);db_path=out/'books.sqlite'
    if db_path.exists():raise ValueError('Existing replay store: inspect or choose a new --out; do not restart it')
    started=time.monotonic();signals,trades,input_source=load_playbook_inputs()
    grades=AsOfGrades(trades);audit=grades.audit(signals)
    audit.to_csv(out/'qualification-asof.csv.gz',index=False)
    passed=audit.loc[audit.eligible];stock_symbols=passed.loc[passed.sleeve.eq('short'),'symbol'].unique().tolist()
    actions=load_actions();cash_path,cash=load_cash();bars=pd.read_parquet(LOCAL/'bars.parquet')
    quotes=HistoricalQuotes(bars,stock_symbols,actions);candidates=prepare_candidates(signals,audit,quotes)
    core=CoreAllocation(bars,pd.read_parquet(LOCAL/'macro_features.parquet'))
    labels=pd.read_parquet(HERE/'env/labels.parquet').set_index('day').cell.to_dict()
    calendar=sorted(bars.loc[bars.symbol.eq('SH510300'),'day'].unique())
    sessions=[d for d in calendar if FIRST<=d<=LAST];previous=calendar[calendar.index(sessions[0])-1]
    lockdir=out/'writer';lockdir.mkdir(exist_ok=True)
    ledger=ReplayLedger(db_path,calendar,mode='rehearsal',account_directory=lockdir)
    for book in (RULE,*CONTROLS):ledger.init(book,now().isoformat())
    with ledger.write() as db:ledger._input(db,cash,actions,now())
    for book in CONTROLS:ledger.queue_decision(book,'initial-buy-hold',now().isoformat(),benchmark_actions(book),'buy-hold-v1',signal_day=previous)
    daily=[];short_ready=False;orders=[];cash_dates={r['date'] for r in cash};missing_cash=[]
    def decide(day):
        nonlocal short_ready
        snapshot=ledger.snapshot(RULE);cell=labels.get(day)
        day_rows=candidates.get(day,[])
        short_ready=short_ready or bool(day_rows)
        rows=core.candidates(day,snapshot,cell)+day_rows
        ctx=dict(account=snapshot,environment_cell=cell,active_cards=[],candidates=rows,questions=[],index_context=core.index_context(day))
        permissions=execution_permissions(ctx,short_ready=short_ready)
        ctx['account']=ledger.update_permissions(RULE,now().isoformat(),permissions)
        actions_for_day=propose_actions(ctx,short_ready=short_ready)
        ledger.queue_decision(RULE,'fixed:'+day,now().isoformat(),actions_for_day,VERSION,
            signal_day=day,permissions=permissions)
    decide(previous)
    for i,day in enumerate(sessions):
        before=ledger.snapshot(RULE);quotes.inspect_held_factors(day,before['lots'])
        wanted={'SH510300','SH515080'}|{l['symbol'] for l in before['lots']}|{
            o['symbol'] for o in before['orders'] if o['status']=='pending' and o['execute_day']==day}
        opening={a:q for a in wanted if (q:=quotes.quote(day,a,'open')) is not None}
        settled=ledger.settle_open(day,opening,now().isoformat())
        for book,state in settled['portfolios'].items():
            for o in state['orders']:
                if o['execute_day']==day:orders.append(dict(o,book=book,day=day))
        wanted|={p['symbol'] for p in settled['portfolios'][RULE]['positions']}
        closing={a:q for a in wanted if (q:=quotes.quote(day,a,'close')) is not None}
        marked=ledger.mark_close(day,closing,now().isoformat())
        if day not in cash_dates:missing_cash.append(day)
        for book,state in marked['portfolios'].items():
            daily.append(dict(day=day,book=book,equity=state['known_equity'],cash=state['cash'],receivable=state['receivable'],
                peak=state['peak_equity'],drawdown=state['drawdown'],fees=state['fees'],positions=len(state['positions']),
                core_value=state['sleeve_values']['core'],short_value=state['sleeve_values']['short'],medium_value=state['sleeve_values']['medium'],
                risk_latched=state['risk_latched'],missing_close=','.join(sorted({p['symbol'] for p in state['positions']}-set(closing)))))
        if i<len(sessions)-1:decide(day)
        if i%100==0 or i==len(sessions)-1:
            print(json.dumps(dict(day=day,sessions=i+1,total=len(sessions),elapsed_seconds=round(time.monotonic()-started,1),
                stock_candidates=len(day_rows) if (day_rows:=candidates.get(day,[])) else 0)),flush=True)
    eq=pd.DataFrame(daily);tx=pd.DataFrame([dict(t,book=book) for book in (RULE,*CONTROLS) for t in ledger.trades(book)])
    eq.to_csv(out/'equity.csv.gz',index=False);tx.to_csv(out/'trades.csv.gz',index=False)
    pd.DataFrame(orders).to_json(out/'orders.jsonl.gz',orient='records',lines=True,force_ascii=False)
    stats=summary(eq,tx);stats.to_csv(out/'summary.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(quotes.factor_warnings).to_csv(out/'stock-action-gaps.csv',index=False)
    inputs=dict(signals=len(signals),setup_trades=len(trades),input_source=input_source,qualified_signal_rows=len(passed),
            first_eligible_signal_day=passed.day.min() if len(passed) else None,
            last_qualification_exit_day_max=audit.last_finished_day.dropna().max(),
            medium_signal_rows=int(signals.sleeve.eq('medium').sum()),medium_account_trades=0,
            missing_cash_nav_sessions=missing_cash,stock_action_gaps=quotes.factor_warnings,
            cash_source=str(cash_path),etf_limit_source='10pct tick-rounded ex-distribution reference reconstruction',
            etf_corporate_events=len(actions),declared_mode='retrospective rule replay; no historical model prediction',
            ledger_history='latest full snapshot; chronological equity/trades/decisions retained separately',
        elapsed_seconds=round(time.monotonic()-started,1))
    (out/'inputs.json').write_text(json.dumps(inputs,ensure_ascii=False,indent=2),encoding='utf8')
    report(stats,inputs,out)
    print(stats.to_json(orient='records',force_ascii=False),flush=True)
    return stats


def report(stats,inputs,out):
    exam=stats.loc[stats.period.eq('exam')].set_index('book');r=exam.loc[RULE]
    lines=['# #23-5 规则交易员历史回放','',
        f"考试段规则交易员年化{r.annual:.2%}、最大回撤{r.max_drawdown:.2%}；510300与515080买入持有年化分别为{exam.loc[CONTROLS[0]].annual:.2%}、{exam.loc[CONTROLS[1]].annual:.2%}。",'',
        '| 区间 | 账本 | 年化 | 最大回撤 | 年化/回撤 | 成交笔数 | 短线买入 |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: |']
    names={RULE:'规则交易员',CONTROLS[0]:'510300买入持有',CONTROLS[1]:'515080买入持有'}
    for r in stats.itertuples():
        ratio=f'{r.return_drawdown:.2f}' if pd.notna(r.return_drawdown) else '—'
        lines.append(f"| {'开发2020-08–2023-12' if r.period=='development' else '考试2024-01–2026-10'} | {names[r.book]} | {r.annual:.2%} | {r.max_drawdown:.2%} | {ratio} | {r.trades} | {r.short_buys} |")
    r=exam.loc[RULE]
    lines+=['',f"规则交易员考试段共{int(r.trades)}笔成交、费用{r.fees/10000:.2f}万元；平均底仓{r.mean_core_exposure:.2%}、短线{r.mean_short_exposure:.2%}。",'',
        f"资格逐日计算：累计2020-08以来、退出日早于信号日的已结束招式交易（开发和此前考试样本共同累积），短线至少50笔、中线至少20笔，均值>0且去掉最好5%后均值≥0；按模式×环境×10/20%价格带分组。未读取考试期最终usable列；首个实际合格信号日为{inputs['first_eligible_signal_day']}。",'',
        '底仓按既有进攻转防御与指数关口定义配置：防御条件已知时选515080/510300，未知保留；跌破此前60日低点把当前底仓上限再减半，站回20日均线解除，和回撤约束叠加。适用整个底仓，不再独立给钱。相同模式候选按pattern_id、symbol固定排序，全部经过同一Ledger与rule_trader。没有概率仓位或参数搜索。', '',
        '历史没有真实主线卡，中线始终空仓；这不是中线模式无效的证据，三模式自身成绩沿#23-4。景气指数代理不映射成可成交ETF。', '',
        '账户从2020-08连续运行，考试段继承2023年末持仓、现金与风控峰值；表内最大回撤按各报告区间起点重新计，账户风控仍沿全程峰值。买卖各0.1%，T+1、收盘触发下一开盘退出；基准首次买入后不再买入，分红现金进入现金收益基数。期末按收盘估值，不额外假定清仓。', '',
        f"现金NAV缺{len(inputs['missing_cash_nav_sessions'])}个交易日期（{inputs['missing_cash_nav_sessions'][0] if inputs['missing_cash_nav_sessions'] else '无'}至{inputs['missing_cash_nav_sessions'][-1] if inputs['missing_cash_nav_sessions'] else '无'}），该段未记现金收益；其余沿#17实际NAV期收益和公布后下一开盘入账。", '',
        f"原始行情、公司行动保留实际归档接收时钟，rehearsal按历史交易日顺序处理。ETF现金分红与拆股按实际登记/除息/发放或生效日记账；历史ETF官方逐日涨跌停价缺失，按除息/拆股后前收参考±10%、0.001元tick重建。股票使用已有原生价格/上下限除以当日复权因子恢复元价；持仓期间检测到的公司行动缺口为{len(inputs['stock_action_gaps'])}条，见stock-action-gaps.csv。", '',
        '环境分档及模式参数采用开发段固定定义，因此开发段属于样本内；考试段不借用期末成绩。宏观沿既有H15发布时间假设，Brent历史发布时点缺失时不补信号。']
    if inputs.get('input_source'):
        s=inputs['input_source']['signals_daily']
        lines+=['',f"同梯队直接采用生产者的{s['same_tier_rows']}条触发：行业龙头涨停、同行业同市值档、未涨前3，不附加当前有主线条件。"]
        aligned=inputs.get('qualification_alignment')
        if aligned:
            lines+=[f"本次仅更新同梯队逐日资格：补回{aligned['same_tier_rows_added']}条历史触发，均未达到可用门槛；{aligned['other_pattern_rows_reused']}条其他模式资格直接复用，{inputs['qualified_signal_rows']}条可执行信号及其时点不变，资金路径沿用原1,513日回放。"]
    (out/'结果.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def self_test():
    import unittest
    class Causality(unittest.TestCase):
        def test_qualification_waits_for_completed_past_exits(self):
            rows=[dict(day='2023-01-01',symbol='SZ000001',pattern_id='P',sleeve='short',env_cell='E',
                instrument_kind='stock',band=10,status='resolved',exit_day='2024-01-03',net_return=.01) for _ in range(50)]
            r=rows[0];g=AsOfGrades(pd.DataFrame(rows))
            self.assertFalse(g.at('2024-01-03',r)['usable'])
            self.assertTrue(g.at('2024-01-04',r)['usable'])
            self.assertEqual(g.at('2024-01-04',r)['last_finished_day'],'2024-01-03')
            # Adding an extreme future outcome cannot change the earlier gate.
            more=rows+[dict(rows[0],exit_day='2025-01-01',net_return=-100.)]
            self.assertEqual(g.at('2024-01-04',r),AsOfGrades(pd.DataFrame(more)).at('2024-01-04',r))
        def test_best_five_percent_gate_and_proxy_are_not_skipped(self):
            rows=[dict(day='2023-01-01',symbol='SZ000001',pattern_id='P',sleeve='short',env_cell='E',instrument_kind='stock',
                band=10,status='resolved',exit_day='2023-01-02',net_return=-.001) for _ in range(50)]
            rows[0]['net_return']=1.;r=rows[0]
            self.assertFalse(AsOfGrades(pd.DataFrame(rows)).at('2024-01-04',r)['usable'])
        def test_core_unknown_preserves_state_and_gate_uses_past_low(self):
            days=pd.bdate_range('2020-01-01',periods=65).strftime('%Y-%m-%d')
            b=pd.DataFrame(dict(day=days,symbol='SH000300',close=100.,low=99.))
            b.loc[60,'close']=98.;b.loc[61,'close']=99.;b.loc[61,'low']=90.
            c=CoreAllocation(b,pd.DataFrame(dict(day=days,li_defense=pd.NA)))
            account=dict(positions=[],known_equity=10_000_000)
            self.assertEqual(c.candidates(days[60],account,'E')[0]['target_weight'],.3)
            self.assertTrue(c.index_context(days[60])['break_prior60'])
            self.assertEqual(c.candidates(days[61],account,'E'),[])
            self.assertFalse(c.index_context(days[61])['restore_ma20'])
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Causality))
    if not result.wasSuccessful():raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--self-test',action='store_true')
    args=parser.parse_args()
    if args.self_test:self_test()
    else:run(args.out)
