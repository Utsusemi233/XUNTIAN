"""#16-B4/B5 only: five new templates, sidecar history, no production writes.

Contract for core: risk_return_questions(market, day, cutoff=None) yields the
existing family/template/subject/text/horizon/rule/features draft shape.
resolve_risk_return(market, asof, rule) returns 0/1, 'void', or 'pending'.
rule['_risk_return']=True routes settlement; signal_day fixes entry/end even
when settlement is late. Core owns scheduling, publication, and database import.

State templates:
  hs300_entry_adverse_gt3_5d: min(next five daily lows)/next open-1 < -0.03;
    price adversity from entry, NOT peak-to-trough drawdown; no fee on this metric.
  hs300_amplitude_above_median20_1d: next (high-low)/previous close > the
    median of the last 20 completed sessions, inclusive of signal day.
  csi1000_return_lt_minus3_5d: fifth close/next open-1 < -0.03 (price return).
Stock templates: net_return_positive_1d / net_return_positive_2d. All actual
signal-day limit-up names, equal rule per name, next open to first/second close,
fee .002. Opening at upper => void. Known nontrading entry/exit => void;
unavailable price/limit data => pending. One-day outcome is price-path statistics
only (paper_eligible=False); two-day is T+1-compatible. No endpoint shifts.

History output contract (no production sqlite writes):
  risk_return/history.sqlite: core-compatible questions/forecasts/forecasters;
  risk_return/questions.parquet: one row per qid, JSON rule/features, execution
    prices/status/net_return and paper_eligible;
  risk_return/paired_predictions.parquet: one row per (qid,forecaster_id), prob,
    baseline_prob,outcome,status,entry_day,resolve_date,made_at plus execution data;
  risk_return/skill.csv: template/forecaster/span/N/Brier/skill/CI.
Forecasters: three risk templates use baseline/rule-state/new risk-only ml-lgbm;
stock returns use baseline/rule-promote/rule-event. No training of old templates.
LGBM settings and 504-session quarterly window reuse p1_lgbm; only matured labels.
The shared scoreboard's settlement-day intervals are reused, not parameter-fit.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
if str(HERE) not in sys.path:sys.path.insert(0,str(HERE))
from market import Market, _active, _limits, _cap_bin, market_state

OUT=HERE/'risk_return'
RISK_TEMPLATES=('hs300_entry_adverse_gt3_5d','hs300_amplitude_above_median20_1d','csi1000_return_lt_minus3_5d')
RETURN_TEMPLATES=('net_return_positive_1d','net_return_positive_2d')
START='2020-08-03';END='2026-10-30';ML_START='2021-01-01';FEE=.002
TZ=timezone(timedelta(hours=8))


def _json(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'),allow_nan=False)


class IndexData:
    """Read existing price files only. No Kronos import, GPU, model or API call."""
    def __init__(self,hs_path=HERE/'p1_kronos/index_ohlcva.csv',csi_path=HERE/'p1_history/index_daily.csv',live_dir=OUT/'live_indices'):
        self.rows={};self.receipts={}
        for path in (Path(hs_path),Path(csi_path)):
            if not path.exists():continue
            frame=pd.read_csv(path)
            date='timestamp' if 'timestamp' in frame else 'day'
            for row in frame.to_dict('records'):
                symbol=row.get('symbol');day=str(row[date])[:10]
                if symbol in ('SH000300','SH000852'):
                    for name,value in row.items():
                        if pd.notna(value):
                            self.rows.setdefault((day,symbol),{})[name]=value
                            self.receipts[day,symbol,name]=datetime.fromtimestamp(path.stat().st_mtime,TZ)
        for path in sorted(Path(live_dir).glob('*.json')):
            body=json.loads(path.read_text('utf8'));at=datetime.fromisoformat(body['observed_at'])
            for row in body['rows']:
                day,symbol=row['day'],row['symbol']
                for name,value in row.items():
                    self.rows.setdefault((day,symbol),{})[name]=value
                    self.receipts[day,symbol,name]=at

    def bar(self,market,day,symbol):
        cached=self.rows.get((day,symbol),{})
        if getattr(market,'mode','replay')=='forward':
            cutoff=getattr(market,'as_of',None) or datetime.now(TZ)
            if day>cutoff.date().isoformat() or (day==cutoff.date().isoformat() and cutoff.hour<15):return None
            cached={k:v for k,v in cached.items() if self.receipts[day,symbol,k]<cutoff}
        live=market.index_bar(day,symbol) if hasattr(market,'index_bar') else None
        if getattr(market,'mode','replay')=='replay':return dict(live or {},**cached) or None
        return (dict(cached,**live) if live else dict(cached)) or None


_indices=None
def _index_data():
    global _indices
    if _indices is None:_indices=IndexData()
    return _indices


def _number(row,key):
    try:
        value=float(row.get(key))
        return value if np.isfinite(value) else None
    except (AttributeError,TypeError,ValueError):return None


def _dates(market,day,horizon):
    i=bisect_left(market.calendar,day)
    if i>=len(market.calendar) or market.calendar[i]!=day:return None,None
    if i+horizon>=len(market.calendar):return None,None
    return market.calendar[i+1],market.calendar[i+horizon]


def _amplitude(market,day,indices):
    row=indices.bar(market,day,'SH000300')
    high,low=_number(row,'high'),_number(row,'low')
    previous=_number(row,'prev_close')
    if previous is None:
        i=bisect_left(market.calendar,day)
        previous=_number(indices.bar(market,market.calendar[i-1],'SH000300'),'close') if i else None
    return (high-low)/previous if high is not None and low is not None and previous and previous>0 and high>=low else None


def risk_return_questions(market,day,cutoff=None,*,indices=None):
    indices=indices or _index_data()
    if not market.ready(day):return
    def make(family,template,subject,text,horizon,metric,**rules):
        return dict(family=family,template=template,subject=subject,text=text,horizon=horizon,
            rule=dict(_risk_return=True,metric=metric,subject=subject,signal_day=day,horizon=horizon,**rules),features={})
    yield make('state',RISK_TEMPLATES[0],'SH000300','沪深300从次日开盘入场，随后5日最低价相对入场价跌幅超过3%吗？',5,
        'entry_adverse',threshold=-.03,entry='next_open',fee=0.)
    i=bisect_left(market.calendar,day)
    prior=[_amplitude(market,d,indices) for d in market.calendar[max(0,i-19):i+1]]
    if len(prior)==20 and all(v is not None for v in prior):
        yield make('state',RISK_TEMPLATES[1],'SH000300','明日沪深300的(最高−最低)/昨收振幅，高于截至今日20日中位数吗？',1,
            'amplitude',threshold=float(np.median(prior)),lookback=20,denominator='prev_close')
    yield make('state',RISK_TEMPLATES[2],'SH000852','中证1000从次日开盘至第5交易日收盘，收益低于−3%吗？',5,
        'index_return_below',threshold=-.03,fee=0.,entry='next_open')
    frame=market.frame(day);state=market_state(market,day)
    for symbol,row in frame.loc[_limits(frame)].iterrows():
        height=int(row['board_height']) if row['board_height']>=0 else None
        cap=float(row['cap_yi']) if pd.notna(row['cap_yi']) else np.nan
        band=int(row['band']) if pd.notna(row['band']) else None
        special=band==20 and height==1 and cap>=200 and row['high']>row['low']
        for horizon,template in enumerate(RETURN_TEMPLATES,1):
            q=make('stock',template,str(symbol),f'{symbol}次日开盘买入、第{horizon}交易日收盘卖出，扣0.2%后为正吗？'+('（仅价路统计）' if horizon==1 else '（T+1纸面可用）'),
                horizon,'stock_net_positive',fee=FEE,entry='next_open',opening_limit='void',paper_eligible=horizon==2)
            q['features'].update(height=height,band=band,cap_bin=_cap_bin(cap),state=state,
                paper_rules=['large_first_board_3d'] if special else [],paper_eligible=horizon==2)
            yield q


def settlement_detail(market,asof,rule,*,indices=None):
    """Return status/outcome and the actual execution path used by P2 consumers."""
    indices=indices or _index_data()
    signal=rule.get('signal_day');horizon=rule.get('horizon');subject=rule.get('subject')
    out=dict(status='pending',outcome=None,entry_day=None,resolve_date=None,entry_price=None,entry_upper=None,
        entry_volume=None,exit_price=None,exit_volume=None,net_return=None,metric_value=None,
        paper_eligible=bool(rule.get('paper_eligible',False)),resolution_note=None)
    if not signal or horizon not in (1,2,5):out.update(status='void',resolution_note='invalid_rule');return out
    entry,end=_dates(market,signal,horizon);out.update(entry_day=entry,resolve_date=end)
    if not end or asof<end:return out
    metric=rule.get('metric')
    if metric=='stock_net_positive':
        if not market.ready(entry):return out
        a=market.frame(entry)
        if subject not in a.index:return out
        start=a.loc[subject];last={}
        if market.ready(end):
            b=market.frame(end)
            if subject in b.index:last=b.loc[subject]
        opening=_number(start,'open');upper=_number(start,'upper');volume=_number(start,'volume')
        close=_number(last,'close');last_volume=_number(last,'volume')
        out.update(entry_price=opening,entry_upper=upper,entry_volume=volume,exit_price=close,exit_volume=last_volume)
        if volume is not None and volume<=0:out.update(status='void',resolution_note='entry_nontrading');return out
        tolerance=abs(_number(start,'factor') or 1.)*.0051
        if opening is not None and upper is not None and min(opening,upper)>0 and opening>=upper-tolerance:
            out.update(status='void',resolution_note='opening_limit');return out
        if last_volume is not None and last_volume<=0:out.update(status='void',resolution_note='exit_nontrading');return out
        if opening is None or upper is None or close is None or volume is None or last_volume is None:return out
        if min(opening,upper,close)<=0:return out
        net=close/opening-1-float(rule.get('fee',FEE))
        out.update(status='resolved',outcome=int(close>opening*(1+float(rule.get('fee',FEE)))),net_return=net,metric_value=net)
        return out
    if metric=='amplitude':
        value=_amplitude(market,end,indices)
        if value is None or rule.get('threshold') is None:return out
        out.update(status='resolved',outcome=int(value>rule['threshold']),metric_value=value)
        return out
    opening=_number(indices.bar(market,entry,subject),'open');out['entry_price']=opening
    if opening is None or opening<=0:return out
    if metric=='entry_adverse':
        i=bisect_left(market.calendar,entry)
        lows=[_number(indices.bar(market,d,subject),'low') for d in market.calendar[i:i+horizon]]
        if len(lows)!=horizon or any(x is None or x<=0 for x in lows):return out
        value=min(lows)/opening-1
        below=min(lows)<opening*(1+float(rule['threshold']))
    elif metric=='index_return_below':
        close=_number(indices.bar(market,end,subject),'close');out['exit_price']=close
        if close is None or close<=0:return out
        value=close/opening-1-float(rule.get('fee',FEE));out['net_return']=value
        below=close<opening*(1+float(rule['threshold'])+float(rule.get('fee',FEE)))
    else:out.update(status='void',resolution_note='unknown_metric');return out
    out.update(status='resolved',outcome=int(below),metric_value=value)
    return out


def resolve_risk_return(market,asof,rule,*,indices=None):
    result=settlement_detail(market,asof,rule,indices=indices)
    return result['outcome'] if result['status']=='resolved' else result['status']


QUESTION_COLUMNS=('mode','qid','day','created_at','family','template','subject','text','rule','features',
    'horizon_days','resolve_date','base_rate','status','outcome','resolved_at','resolution_note')
FORECAST_COLUMNS=('mode','qid','forecaster_id','prob','made_at','note','tokens')
EXECUTION_COLUMNS=('entry_day','entry_price','entry_upper','entry_volume','exit_price','exit_volume',
    'net_return','metric_value','paper_eligible')
SCHEMA='''
CREATE TABLE questions(mode TEXT,qid TEXT,day TEXT,created_at TEXT,family TEXT,template TEXT,subject TEXT,
 text TEXT,rule TEXT,features TEXT,horizon_days INTEGER,resolve_date TEXT,base_rate REAL,status TEXT,
 outcome INTEGER,resolved_at TEXT,resolution_note TEXT,PRIMARY KEY(mode,qid));
CREATE TABLE forecasts(mode TEXT,qid TEXT,forecaster_id TEXT,prob REAL,made_at TEXT,note TEXT,tokens INTEGER,
 PRIMARY KEY(mode,qid,forecaster_id));
CREATE TABLE forecasters(forecaster_id TEXT PRIMARY KEY,kind TEXT,version TEXT,notes TEXT);
CREATE TABLE executions(mode TEXT,qid TEXT,entry_day TEXT,entry_price REAL,entry_upper REAL,entry_volume REAL,
 exit_price REAL,exit_volume REAL,net_return REAL,metric_value REAL,paper_eligible INTEGER,PRIMARY KEY(mode,qid));
'''


def make_history(market,start,end,indices):
    """Generate labels once; predictor consumers below reveal them by resolved_at."""
    records=[]
    for n,day in enumerate(d for d in market.days if start<=d<=end):
        created=day+'T20:10:01+08:00'
        for draft in risk_return_questions(market,day,created,indices=indices):
            rule=draft['rule'];detail=settlement_detail(market,end,rule,indices=indices)
            status=detail['status'];status='open' if status=='pending' else status
            records.append(dict(mode='replay',qid=f"{day}:{draft['family']}:{draft['template']}:{draft['subject']}",
                day=day,created_at=created,family=draft['family'],template=draft['template'],subject=draft['subject'],
                text=draft['text'],rule=rule,features=draft['features'],horizon_days=draft['horizon'],base_rate=None,
                **dict(detail,status=status,resolved_at=detail['resolve_date']+'T20:10:00+08:00' if status in ('resolved','void') else None)))
        if n%200==0:print(_json(dict(stage='labels',day=day,questions=len(records))),flush=True)
    return records


def frequency_forecasts(records,environment):
    from predictors import Frequencies
    from rule_state import StateHistory
    history=Frequencies();state=StateHistory(environment)
    settled=sorted((q for q in records if q['status']=='resolved'),key=lambda q:q['resolved_at'])
    forecasts=[];i=0
    for q in sorted(records,key=lambda q:(q['created_at'],q['qid'])):
        while i<len(settled) and settled[i]['resolved_at']<q['created_at']:
            old=settled[i]
            history.observe(old['family'],old['template'],old['features'],old['outcome'])
            if old['family']=='state':state.observe(old)
            i+=1
        base,predictions=history.predict(q['family'],q['template'],q['features']);q['base_rate']=base
        if q['family']=='state':
            predictions=[p for p in predictions if p[0]=='baseline']
            prediction=state.predict(q['template'],q['day'],q['created_at'])
            if prediction:predictions.append(prediction)
        for name,p,note in predictions:
            forecasts.append(dict(mode='replay',qid=q['qid'],forecaster_id=name,prob=p,
                made_at=q['created_at'],note=note,tokens=0))
    return forecasts


def risk_features():
    """Existing market Alpha158 + core numeric environment; no extraction or fitting."""
    from env_features import PARQUET_PYTHON,read_env_features,INT_COLUMNS,FLOAT_COLUMNS
    path=HERE/'p1_history/lgbm_v1/basket_alpha.parquet'
    code="import pandas as p,sys; f=p.read_parquet(sys.argv[1],filters=[('subject','==','market')]); print(f.to_json(orient='records',double_precision=15))"
    result=subprocess.run([str(PARQUET_PYTHON),'-I','-B','-X','utf8','-c',code,str(path)],
        check=True,capture_output=True,text=True,encoding='utf8')
    alpha=pd.DataFrame(json.loads(result.stdout)).drop(columns='subject').set_index('day')
    env=read_env_features().set_index('date')
    numeric=env.loc[:,list(INT_COLUMNS+FLOAT_COLUMNS)].astype('float32').add_prefix('env_')
    if alpha.index.duplicated().any() or numeric.index.duplicated().any():raise ValueError('duplicate feature day')
    return alpha.join(numeric,how='outer').astype('float32').replace([np.inf,-np.inf],np.nan)


def risk_ml_forecasts(records,calendar,environment,out):
    """Only three new risk classifiers; identical fixed P1.1 settings, quarterly."""
    import lightgbm as lgb
    from p1_lgbm import SETTINGS,VERSION
    q=pd.DataFrame([r for r in records if r['family']=='state'])
    features=risk_features();forecasts=[];fits=[]
    periods=pd.to_datetime(q.day).dt.to_period('Q')
    for period in sorted(periods.unique()):
        target=q.loc[(periods==period)&q.day.ge(ML_START)]
        if target.empty:continue
        first=period.start_time.date().isoformat();cutoff=target.created_at.min()
        prior=calendar[max(0,bisect_left(calendar,first)-504)]
        mask=q.day.ge(prior)&q.day.lt(first)&q.status.eq('resolved')&q.resolved_at.lt(cutoff)
        folder=out/'models'/str(period);folder.mkdir(parents=True,exist_ok=True)
        for template in RISK_TEMPLATES:
            train=q.loc[mask&q.template.eq(template)]
            # Same closed-session availability rule as fixed rule-state.
            train=train.loc[[environment.cell(r.day,r.created_at,'replay') is not None for r in train.itertuples()]]
            x=features.reindex(train.day);x.index=train.index
            good=x.notna().any(axis=1);train=train.loc[good];x=x.loc[good]
            fit=dict(quarter=str(period),template=template,cutoff=cutoff,window_start=prior,
                quarter_start=first,n=len(train),max_signal_day=train.day.max() if len(train) else None,
                max_resolved_at=train.resolved_at.max() if len(train) else None,
                feature_columns=list(features.columns),settings=SETTINGS,version=VERSION,status='cold_start')
            if len(train)>=80 and train.outcome.nunique()>=2:
                model=lgb.LGBMClassifier(**SETTINGS);model.fit(x,train.outcome.astype('int8'))
                model.booster_.save_model(str(folder/f'{template}.txt'))
                group=target.loc[target.template.eq(template)]
                group=group.loc[[environment.cell(r.day,r.created_at,'replay') is not None for r in group.itertuples()]]
                gx=features.reindex(group.day);gx.index=group.index;valid=gx.notna().any(axis=1)
                group=group.loc[valid];gx=gx.loc[valid]
                prob=np.clip(model.booster_.predict(gx,num_threads=4),.02,.98) if len(gx) else []
                for (_,r),p in zip(group.iterrows(),prob):
                    forecasts.append(dict(mode='replay',qid=r.qid,forecaster_id='ml-lgbm',prob=float(p),
                        made_at=r.created_at,note=_json(dict(version=VERSION,quarter=str(period),cutoff=cutoff,
                        n=len(train),window_start=prior,risk_only=True)),tokens=0))
                fit['status']='trained'
            fits.append(fit)
        (folder/'fit.json').write_text(_json([f for f in fits if f['quarter']==str(period)]),encoding='utf8')
        print(_json(dict(stage='risk_ml',quarter=str(period),forecasts=len(forecasts))),flush=True)
    (out/'training.json').write_text(_json(fits),encoding='utf8')
    return forecasts


def predict_risk_models(day,feature_row,cutoff,feature_available_at,*,out=OUT):
    """Core adapter: supplied closed-session feature row; no live fitting or writes.

    Columns must match models/<quarter>/fit.json. Absent quarter/model/features or
    unavailable source abstains. Core must pass actual made_at and source receipt.
    """
    from scoreboard import _instant
    import lightgbm as lgb
    cut=_instant(cutoff);available=_instant(feature_available_at)
    if cut is None or available is None or available>=cut:return {}
    folder=Path(out)/'models'/str(pd.Period(day,freq='Q'))
    if not (folder/'fit.json').exists():return {}
    result={}
    for fit in json.loads((folder/'fit.json').read_text('utf8')):
        if fit['status']!='trained' or _instant(fit['cutoff'])>=cut:continue
        if not set(fit['feature_columns']).issubset(feature_row):continue
        x=pd.DataFrame([feature_row]).reindex(columns=fit['feature_columns']).astype('float32').replace([np.inf,-np.inf],np.nan)
        if not x.notna().any(axis=None):continue
        model=lgb.Booster(model_file=str(folder/f"{fit['template']}.txt"))
        result[fit['template']]=('ml-lgbm',float(np.clip(model.predict(x,num_threads=4)[0],.02,.98)),
            _json(dict(quarter=fit['quarter'],cutoff=fit['cutoff'],n=fit['n'],risk_only=True)))
    return result


def write_history(records,forecasts,out):
    path=out/'history.sqlite'
    if path.exists():raise FileExistsError(f'preserve completed history: {path}')
    with sqlite3.connect(path) as db:
        db.executescript(SCHEMA)
        for table,columns,rows in [('questions',QUESTION_COLUMNS,records),('forecasts',FORECAST_COLUMNS,forecasts)]:
            values=[tuple(_json(r[c]) if c in ('rule','features') else r[c] for c in columns) for r in rows]
            db.executemany(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",values)
        db.executemany('INSERT INTO executions VALUES ('+','.join('?' for _ in range(11))+')',
            [(r['mode'],r['qid'],*[r[c] for c in EXECUTION_COLUMNS]) for r in records])
        from p1_lgbm import VERSION
        db.executemany('INSERT INTO forecasters VALUES (?,?,?,?)',[
            ('baseline','baseline','P0.1','本题型所有已成熟历史的频率'),
            ('rule-promote','rule','P0.1','按板高、制度、市值档及状态分层；其他题用基础率'),
            ('rule-event','rule','P0.1','按公告类别、市值档或首板条件分层；其他题用基础率'),
            ('rule-state','rule','1','Existing fixed four-column joint bins'),
            ('ml-lgbm','ml',VERSION,'Three risk templates only; fixed quarterly 504-session settings')])


def export(out=OUT):
    """Run with the Arrow-enabled local venv. No access to the production DB."""
    from scoreboard import _metrics
    out=Path(out)
    with sqlite3.connect(f'file:{(out/"history.sqlite").as_posix()}?mode=ro',uri=True) as db:
        questions=pd.read_sql_query('SELECT q.*,e.* FROM questions q JOIN executions e USING(mode,qid)',db)
        questions=questions.loc[:,~questions.columns.duplicated()]
        pairs=pd.read_sql_query('''SELECT q.*,e.*,f.forecaster_id,f.prob,f.made_at,f.note,
            b.prob AS baseline_prob FROM questions q JOIN executions e USING(mode,qid)
            JOIN forecasts f USING(mode,qid) LEFT JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid
            AND b.forecaster_id='baseline' ''',db)
        pairs=pairs.loc[:,~pairs.columns.duplicated()]
    questions.to_parquet(out/'questions.parquet',index=False)
    notes=pairs.note.map(lambda s:json.loads(s) if isinstance(s,str) and s.startswith('{') else {})
    pairs['model_cutoff']=notes.map(lambda n:n.get('cutoff'))
    pairs['model_quarter']=notes.map(lambda n:n.get('quarter'))
    pairs['training_n']=notes.map(lambda n:n.get('n'))
    pairs.to_parquet(out/'paired_predictions.parquet',index=False)
    rows=[]
    last40=sorted(questions.loc[questions.resolve_date.le(END),'resolve_date'].unique())[-40:]
    scored=pairs.loc[pairs.status.eq('resolved')].dropna(subset=['prob','baseline_prob','outcome'])
    for span,table in [('full',scored),('p2_2021_2026',scored.loc[scored.day.ge(ML_START)]),
                       ('last40',scored.loc[scored.resolve_date.isin(last40)])]:
        for (template,name),g in table.groupby(['template','forecaster_id']):
            m=_metrics(list(zip(g.resolve_date,(g.prob-g.outcome)**2,(g.baseline_prob-g.outcome)**2,g.prob,g.outcome)))
            lo,hi=m['skill_ci95'] or (None,None)
            rows.append(dict(span=span,template=template,forecaster_id=name,n=m['n'],days=m['n_settlement_days'],
                brier=m['brier'],baseline_brier=m['baseline_brier'],skill=m['skill'],low=lo,high=hi,ece=m['ece']))
    scores=pd.DataFrame(rows);scores.to_csv(out/'skill.csv',index=False,encoding='utf-8-sig')
    counts=questions.groupby(['template','status'],dropna=False).size().unstack(fill_value=0)
    counts.to_csv(out/'counts.csv',encoding='utf-8-sig')
    print(counts.to_string());print(scores.loc[scores.span.eq('full')].to_string(index=False))


def replay(start=START,end=END,out=OUT):
    from env_features import PARQUET_PYTHON
    from rule_state import Environment
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'history.sqlite').exists():raise FileExistsError('history already complete; use export for summary')
    market=Market(mode='replay');environment=Environment.read();indices=IndexData()
    records=make_history(market,start,end,indices)
    forecasts=frequency_forecasts(records,environment)
    write_history(records,forecasts,out)
    (out/'run.json').write_text(_json(dict(start=start,end=end,questions=len(records),forecasts=len(forecasts),
        generated_at=datetime.now(TZ).isoformat(),clock='replay_close_assumption',production_written=False,
        status='frequency_complete')),encoding='utf8')
    frequency_count=len(forecasts)
    forecasts=risk_ml_forecasts(records,market.calendar,environment,out)
    with sqlite3.connect(out/'history.sqlite') as db:
        db.executemany('INSERT INTO forecasts VALUES (?,?,?,?,?,?,?)',
            [tuple(r[c] for c in FORECAST_COLUMNS) for r in forecasts])
    run=json.loads((out/'run.json').read_text('utf8'));run.update(status='complete',frequency_forecasts=frequency_count,
        forecasts=frequency_count+len(forecasts),ml_forecasts=len(forecasts))
    (out/'run.json').write_text(_json(run),encoding='utf8')
    subprocess.run([str(PARQUET_PYTHON),'-I','-B','-X','utf8',str(Path(__file__).resolve()),'export','--out',str(out)],check=True)
    print(_json(dict(stage='done',questions=len(records),forecasts=frequency_count+len(forecasts),out=str(out))),flush=True)


def refresh_indices(day,*,out=OUT):
    """Closed daily klines, including CSI1000; receipt time is always actual now.

    A next-morning recovery may read yesterday's daily bar; it never reads a
    current intraday quote as the previous close or fabricates an old receipt.
    """
    import requests
    now=datetime.now(TZ)
    if day>now.date().isoformat() or (day==now.date().isoformat() and now.hour<15):
        raise ValueError('requested index session has not closed')
    folder=Path(out)/'live_indices';folder.mkdir(parents=True,exist_ok=True)
    paths=[]
    for symbol,secid in [('SH000300','1.000300'),('SH000852','1.000852')]:
        path=folder/f'{day}-{symbol}.json'
        if path.exists():paths.append(path);continue
        begin=(pd.Timestamp(day)-pd.Timedelta(days=65)).strftime('%Y%m%d')
        response=requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get',
            params=dict(secid=secid,klt=101,fqt=0,beg=begin,end=day.replace('-',''),lmt=10000,
            fields1='f1,f2,f3,f4,f5,f6',fields2='f51,f52,f53,f54,f55,f56,f57'),timeout=(8,20))
        response.raise_for_status();body=response.json();data=body.get('data') or {}
        if data.get('code')!=symbol[2:]:raise ValueError(f'{symbol}: source identity missing')
        rows=[]
        for line in data.get('klines',[]):
            a=line.split(',')
            if a[0]>day:continue
            row=dict(day=a[0],symbol=symbol,open=float(a[1]),close=float(a[2]),high=float(a[3]),low=float(a[4]),
                volume=float(a[5])*100,amount=float(a[6]))
            if not all(np.isfinite(row[k]) and row[k]>0 for k in ('open','close','high','low')):
                raise ValueError(f'{symbol}: invalid closed OHLC')
            if row['high']<max(row['open'],row['close']) or row['low']>min(row['open'],row['close']):
                raise ValueError(f'{symbol}: inconsistent closed OHLC')
            rows.append(row)
        if not rows or rows[-1]['day']!=day:raise ValueError(f'{symbol}: requested daily close missing')
        path.write_text(_json(dict(observed_at=datetime.now(TZ).isoformat(),source=response.url,
            response=body,rows=rows)),encoding='utf8');paths.append(path)
    return paths


def _live_risk_predictions(market,day,environment,*,out=OUT):
    """CPU-only current-day Alpha158, using the existing closed stock packet."""
    from p1_alpha import live_features
    from env_features import INT_COLUMNS,FLOAT_COLUMNS
    cutoff=datetime.now(TZ).isoformat()
    if environment.cell(day,cutoff,'forward') is None:return {}
    alpha=live_features(market,day,stocks=[],groups={'market'})
    if (day,'market') not in alpha.index:return {}
    values=alpha.loc[(day,'market')].to_dict();env=environment.data[day]
    for name in INT_COLUMNS+FLOAT_COLUMNS:values['env_'+name]=_number(env,name)
    available=datetime.now(TZ).isoformat();folder=Path(out)/'live_features';folder.mkdir(parents=True,exist_ok=True)
    (folder/f'{day}.json').write_text(_json(dict(day=day,generated_at=available,
        features={k:float(v) if v is not None and pd.notna(v) and np.isfinite(v) else None for k,v in values.items()})),encoding='utf8')
    return predict_risk_models(day,values,datetime.now(TZ).isoformat(),available,out=out)


def _forward_transaction(db,market,day,indices,environment,ml_predictions,clock):
    """One transaction owns each new question and all its designated forecasts.

    Internal helper for the real-clock daily entry and temporary-schema tests.
    Core must exclude _risk_return questions from its generic resolver.
    """
    from predictors import Frequencies
    from rule_state import StateHistory
    from forward_ops import closing_window
    db.row_factory=sqlite3.Row
    issued=written=settled=void=cold=0
    with db:
        db.execute('BEGIN IMMEDIATE');settled_at=clock().isoformat()
        due=db.execute("SELECT qid,rule FROM questions WHERE mode='forward' AND status='open' AND resolve_date<=?",(day,)).fetchall()
        for q in due:
            rule=json.loads(q['rule'])
            if not rule.get('_risk_return'):continue
            detail=settlement_detail(market,day,rule,indices=indices)
            if detail['status']=='pending':continue
            db.execute("UPDATE questions SET status=?,outcome=?,resolved_at=?,resolution_note=? WHERE mode='forward' AND qid=? AND status='open'",
                (detail['status'],detail['outcome'],settled_at,detail['resolution_note'],q['qid']))
            settled+=int(detail['status']=='resolved');void+=int(detail['status']=='void')
        at=clock();start,end=closing_window(day)
        if start<=at<end:
            stamp=at.isoformat();history=Frequencies.before(db,'forward',stamp)
            state=StateHistory.before(db,'forward',stamp,environment)
            for draft in risk_return_questions(market,day,stamp,indices=indices):
                qid=f"{day}:{draft['family']}:{draft['template']}:{draft['subject']}"
                if db.execute("SELECT 1 FROM questions WHERE mode='forward' AND qid=?",(qid,)).fetchone():continue
                base,predictions=history.predict(draft['family'],draft['template'],draft['features'])
                if draft['family']=='state':
                    predictions=[p for p in predictions if p[0]=='baseline']
                    sr=state.predict(draft['template'],day,stamp)
                    if sr:predictions.append(sr)
                    if draft['template'] in ml_predictions:predictions.append(ml_predictions[draft['template']])
                _,resolve_date=_dates(market,day,draft['horizon'])
                made=clock()
                if made>=end:raise ValueError('publication window ended during new risk/return issuance')
                created=made.isoformat()
                db.execute('INSERT INTO questions ('+','.join(QUESTION_COLUMNS)+') VALUES ('+','.join('?' for _ in QUESTION_COLUMNS)+')',
                    ('forward',qid,day,created,draft['family'],draft['template'],draft['subject'],draft['text'],
                    _json(draft['rule']),_json(draft['features']),draft['horizon'],resolve_date,base,'open',None,None,None))
                for name,p,note in predictions:
                    db.execute('INSERT INTO forecasts VALUES (?,?,?,?,?,?,?)',('forward',qid,name,p,created,note,0));written+=1
                issued+=1;cold+=int(base is None)
        db.execute("UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+?,resolved=resolved+?,void=void+?,cold_start=cold_start+? WHERE mode='forward' AND day=?",
            (issued,written,settled,void,cold,day))
    return dict(day=day,issued=issued,forecasts=written,resolved=settled,void=void,cold_start=cold)


def daily(*,enabled=False,db_path=HERE/'tournament.sqlite',out=OUT):
    """Main daily first; then this sidecar refreshes the existing forward backup.

    No user-supplied historical date or clock. Default disabled; P1 gate is the
    existing P0 acceptance record and 11/10 start. This entry alone issues these
    five templates: do not also add its drafts to core.publish().
    """
    from p1_phase import released
    from rule_state import Environment
    from forward_ops import closing_window,backup_forward
    now=datetime.now(TZ)
    if not enabled:return dict(status='p1_disabled')
    if now.date().isoformat()<'2026-11-10':return dict(status='before_p1_start')
    path=Path(db_path)
    if not path.exists():return dict(status='core_database_missing')
    with sqlite3.connect(f'file:{path.as_posix()}?mode=ro',uri=True) as db:
        run=db.execute("SELECT day,published_at FROM daily_runs WHERE mode='forward' ORDER BY day DESC LIMIT 1").fetchone()
    if not run:return dict(status='core_has_not_published')
    day=run[0]
    if not released(day):return dict(status='p1_not_released',day=day)
    if datetime.fromisoformat(run[1])>now:return dict(status='core_clock_in_future',day=day)
    refresh_indices(day,out=out);indices=IndexData(live_dir=Path(out)/'live_indices')
    market=Market(mode='forward');environment=Environment.read()
    if not market.ready(day):return dict(status='current_closed_stocks_missing',day=day)
    start,end=closing_window(day);ml={}
    if start<=datetime.now(TZ)<end:ml=_live_risk_predictions(market,day,environment,out=out)
    with sqlite3.connect(path,timeout=90) as db:
        result=_forward_transaction(db,market,day,indices,environment,ml,lambda:datetime.now(TZ))
        if any(result[k] for k in ('issued','forecasts','resolved','void')):
            result['backup']=backup_forward(db,day)
    return dict(status='ok',**result)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['replay','export','daily']);parser.add_argument('--out',type=Path,default=OUT)
    parser.add_argument('--start',default=START);parser.add_argument('--end',default=END)
    parser.add_argument('--enable-p1',action='store_true');parser.add_argument('--db',type=Path,default=HERE/'tournament.sqlite')
    args=parser.parse_args()
    if args.command=='export':export(args.out)
    elif args.command=='daily':print(_json(daily(enabled=args.enable_p1,db_path=args.db,out=args.out)))
    else:replay(args.start,args.end,args.out)
