"""Fixed Kronos-small path probabilities for three index state questions.

Run with E:/Xuntian-Compute/finrl-env-20261026/Scripts/python.exe. Official
predict_batch(sample_count=1) receives 32 copies of each index prefix, retaining
32 individual paths instead of the official averaged output. No weight updates.
The excess-index probability uses independent marginal path products, without
an estimated joint covariance. The protocol is fixed before scoring.

replay writes a local sidecar and reads the P0 DB without mutations. forward
returns records without publishing. daily --enable-p1 is the coordinator's P1
entry: after core publication it refreshes real OHLCVA, settles STAR50, then
deduplicates forecasts and updates today's counters. It is closed before
2026-11-10 and requires the explicit coordinator release flag.
"""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
RUN=ROOT/'p1_kronos'
WORK=ROOT.parent
SOURCE=WORK/'private/research/tool-assessment/20261026_finance_tools'
REPO=Path('E:/Xuntian-Compute/research-frameworks/Kronos')
MODELS=Path('E:/Xuntian-Compute/models')
SYMBOLS=('SH000300','SZ399006','SH000688')
TEMPLATES=('hs300_positive_5d','chinext_beats_hs300_5d','star50_positive_5d')
FIELDS=['open','high','low','close','volume','amount']
LOOKBACK=120;SAMPLES=32;MIN_VALID=16;HORIZON=5;T=.6;TOP_P=.9;SEED=20261106;FEE=.002
TZ=timezone(timedelta(hours=8))
SIGNAL_START='2020-08-03';SIGNAL_END='2026-10-30';EVALUATION_END='2026-10-30';P1_START='2026-11-10'


def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp.json')
    temp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf8')
    temp.replace(path)


def calendar():
    meta=WORK/'private/research/market-patterns-20261105/market-cache.json'
    provider=Path(json.loads(meta.read_text('utf8'))['provider'])
    return (provider/'calendars/day_future.txt').read_text('utf-8-sig').splitlines()


def data(path=RUN/'index_ohlcva.csv'):
    return pd.read_csv(path,dtype={'symbol':str,'timestamp':str})


def refresh_inputs(day):
    """Fetch only newly closed index sessions with real OHLCVA; no proxies."""
    import requests
    frame=data();additions=[]
    for symbol,market_id in zip(SYMBOLS,('1.000300','0.399006','1.000688')):
        last=str(frame.loc[frame['symbol']==symbol,'timestamp'].max())
        if last==day:continue
        if last>day:raise ValueError('Cached input extends beyond requested live session')
        begin=(pd.Timestamp(last)+pd.Timedelta(days=1)).strftime('%Y%m%d')
        params=dict(secid=market_id,klt=101,fqt=0,beg=begin,end=day.replace('-',''),lmt=10000,
                    fields1='f1,f2,f3,f4,f5,f6',fields2='f51,f52,f53,f54,f55,f56,f57')
        response=requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get',params=params,timeout=(8,20))
        response.raise_for_status();body=response.json();values=(body.get('data') or {})
        if values.get('code')!=symbol[2:]:raise ValueError(f'{symbol}: source identity unavailable')
        save(RUN/'inputs'/f'{day}-{symbol}.json',dict(observed_at=datetime.now(TZ).isoformat(),response=body))
        rows=[]
        for line in values.get('klines',[]):
            a=line.split(',')
            if not last<a[0]<=day:continue
            rows.append(dict(symbol=symbol,timestamp=a[0],open=float(a[1]),close=float(a[2]),high=float(a[3]),
                low=float(a[4]),volume=float(a[5])*100,amount=float(a[6])))
        if not rows or rows[-1]['timestamp']!=day:raise ValueError(f'{symbol}: actual closed day missing')
        additions.extend(rows)
    if additions:
        frame=pd.concat([frame,pd.DataFrame(additions)],ignore_index=True).sort_values(['symbol','timestamp'])
        temp=RUN/'index_ohlcva.tmp.csv';frame.to_csv(temp,index=False);temp.replace(RUN/'index_ohlcva.csv')
    return frame


def prepare_prefix(frame,day,sessions):
    """Slice before normalization. All 120 exact sessions must be present."""
    i=bisect_left(sessions,day)
    if i>=len(sessions) or sessions[i]!=day or i+HORIZON>=len(sessions):
        raise ValueError('Signal or fixed future calendar unavailable')
    expected=sessions[max(0,i-LOOKBACK+1):i+1]
    if len(expected)!=LOOKBACK:raise ValueError('Insufficient calendar prefix')
    prefix=frame.loc[frame['timestamp'].isin(expected)&frame['symbol'].isin(SYMBOLS)].copy()
    for symbol in SYMBOLS:
        rows=prefix.loc[prefix['symbol']==symbol].sort_values('timestamp')
        if list(rows['timestamp'])!=expected:raise ValueError(f'{symbol}: missing or duplicate completed session')
        values=rows[FIELDS].to_numpy(float)
        if not np.isfinite(values).all() or (values[:,:4]<=0).any() or (values[:,4:]<0).any():
            raise ValueError(f'{symbol}: invalid real OHLCVA input')
        if (rows['high']<rows[['open','close','low']].max(axis=1)).any() or (rows['low']>rows[['open','close','high']].min(axis=1)).any():
            raise ValueError(f'{symbol}: inconsistent real OHLC')
    return prefix,sessions[i+1:i+HORIZON+1]


def valid_paths(paths):
    """Keep raw illegal paths in the artifact; never repair or resample them."""
    return (np.isfinite(paths).all(axis=(1,2)) & (paths[:,:,:4]>0).all(axis=(1,2)) &
        (paths[:,:,4:]>=0).all(axis=(1,2)) &
        (paths[:,:,1]>=paths[:,:,:4].max(axis=2)).all(axis=1) &
        (paths[:,:,2]<=paths[:,:,:4].min(axis=2)).all(axis=1))


def path_probabilities(paths):
    returns={};counts={}
    for j,symbol in enumerate(SYMBOLS):
        good=valid_paths(paths[j]);counts[symbol]=int(good.sum())
        returns[symbol]=paths[j,good,-1,3]/paths[j,good,0,0]-1-FEE
    result={template:None for template in TEMPLATES}
    if counts['SH000300']>=MIN_VALID:result[TEMPLATES[0]]=float(np.clip((returns['SH000300']>0).mean(),.02,.98))
    if counts['SZ399006']>=MIN_VALID and counts['SH000300']>=MIN_VALID:
        value=(returns['SZ399006'][:,None]>returns['SH000300'][None,:]).mean()
        result[TEMPLATES[1]]=float(np.clip(value,.02,.98))
    if counts['SH000688']>=MIN_VALID:result[TEMPLATES[2]]=float(np.clip((returns['SH000688']>0).mean(),.02,.98))
    return result,counts


class Sampler:
    def __init__(self):
        import torch
        self.torch=torch;torch.set_num_threads(4)
        if not torch.cuda.is_available():raise RuntimeError('The configured Kronos consumer requires local CUDA')
        sys.path.insert(0,str(REPO))
        from model import Kronos,KronosTokenizer,KronosPredictor
        torch.cuda.reset_peak_memory_stats();started=time.perf_counter()
        tokenizer=KronosTokenizer.from_pretrained(str(MODELS/'Kronos-Tokenizer-base'),local_files_only=True).eval()
        model=Kronos.from_pretrained(str(MODELS/'Kronos-small'),local_files_only=True).eval()
        self.predictor=KronosPredictor(model,tokenizer,device='cuda:0',max_context=512)
        spec=importlib.util.spec_from_file_location('kronos_existing_consumer',SOURCE/'src/kronos_forecast.py')
        self.consumer=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.consumer)
        torch.cuda.synchronize();self.load_seconds=time.perf_counter()-started
        self.device=torch.cuda.get_device_name(0)

    def predict(self,frame,day,sessions):
        prefix,future=prepare_prefix(frame,day,sessions)
        symbols,frames,times,y,metadata=self.consumer.prepare(prefix,pd.DataFrame({'timestamp':future}),day,LOOKBACK,'reject')
        frames_by=dict(zip(symbols,frames));times_by=dict(zip(symbols,times))
        batch=[frames_by[s].copy() for s in SYMBOLS for _ in range(SAMPLES)]
        stamps=[times_by[s].copy() for s in SYMBOLS for _ in range(SAMPLES)]
        seed=SEED+int(day.replace('-',''));self.torch.manual_seed(seed);np.random.seed(seed)
        started=time.perf_counter()
        with self.torch.inference_mode():
            result=self.predictor.predict_batch(batch,stamps,[y.copy() for _ in batch],pred_len=HORIZON,
                T=T,top_p=TOP_P,sample_count=1,verbose=False)
        self.torch.cuda.synchronize();seconds=time.perf_counter()-started
        paths=np.stack([r[FIELDS].to_numpy(np.float32) for r in result]).reshape(len(SYMBOLS),SAMPLES,HORIZON,len(FIELDS))
        probabilities,counts=path_probabilities(paths)
        info=dict(day=day,target_date=future[-1],input_series=metadata,seed=seed,inference_seconds=seconds,
            probabilities=probabilities,valid_paths=counts,generated_at=datetime.now(TZ).isoformat())
        return paths,future,info


def p1_questions(market,day):
    """Only the missing STAR50 native state template; caller assigns qid/time."""
    yield dict(family='state',template=TEMPLATES[2],subject='SH000688',
        text='未来5个交易日科创50，从次日开盘到到期收盘扣0.2%后收益为正吗？',horizon=5,
        rule=dict(metric='index_return',subject='SH000688',signal_day=day,horizon=5,fee=FEE,threshold=0,entry='next_open',
                  price_source='p1_kronos/index_ohlcva.csv'),features={})


def resolve_p1(market,asof,rule,frame=None):
    sessions=market.calendar
    day=rule.get('signal_day');i=bisect_left(sessions,day or '')
    if rule.get('subject')!='SH000688' or rule.get('horizon')!=5 or i>=len(sessions) or sessions[i]!=day:return 'void'
    if i+5>=len(sessions) or asof<sessions[i+5]:return 'pending'
    frame=data() if frame is None else frame
    rows=frame.loc[frame['symbol']=='SH000688'].set_index('timestamp')
    entry,end=sessions[i+1],sessions[i+5]
    if entry not in rows.index or end not in rows.index:return 'pending'
    opening=float(rows.loc[entry,'open']);close=float(rows.loc[end,'close'])
    if not np.isfinite([opening,close]).all() or min(opening,close)<=0:return 'pending'
    return int(close/opening-1-float(rule.get('fee',FEE))>float(rule.get('threshold',0)))


def replay():
    sessions=calendar();frame=data();days=[d for d in sessions if SIGNAL_START<=d<=SIGNAL_END]
    folder=RUN/'days';folder.mkdir(parents=True,exist_ok=True)
    started=time.perf_counter();sampler=Sampler();total=0.;completed=0
    print(json.dumps(dict(status='running',pid=os.getpid(),device=sampler.device,days=len(days),samples=SAMPLES,
        lookback=LOOKBACK,load_seconds=sampler.load_seconds)),flush=True)
    for day in days:
        path=folder/f'{day}.npz';report=folder/f'{day}.json'
        if path.exists() and report.exists():
            info=json.loads(report.read_text('utf8'))
        else:
            paths,future,info=sampler.predict(frame,day,sessions)
            temp=folder/f'{day}.tmp.npz'
            np.savez_compressed(temp,paths=paths,symbols=np.array(SYMBOLS),future=np.array(future))
            temp.replace(path);save(report,info)
        total+=info['inference_seconds'];completed+=1
        progress=dict(status='running',pid=os.getpid(),completed_days=completed,total_days=len(days),last_day=day,
            inference_seconds=total,elapsed_seconds=time.perf_counter()-started,device=sampler.device,
            peak_allocated_mib=sampler.torch.cuda.max_memory_allocated()/1024**2)
        save(RUN/'run.json',progress)
        if completed==1 or completed%25==0:print(json.dumps(progress),flush=True)
    progress.update(status='inference_complete',load_seconds=sampler.load_seconds,elapsed_seconds=time.perf_counter()-started)
    save(RUN/'run.json',progress)
    print(json.dumps(progress),flush=True)


def _moving_block_ci(rows,sessions):
    if len(rows)<2:return None
    first=min(r['resolve_date'] for r in rows);last=max(r['resolve_date'] for r in rows)
    dates=[d for d in sessions if first<=d<=last]
    if len(dates)<5:return None
    positions={d:i for i,d in enumerate(dates)};loss=np.zeros((len(dates),2))
    for r in rows:loss[positions[r['resolve_date']]]+=[(r['prob']-r['outcome'])**2,(r['baseline_prob']-r['outcome'])**2]
    rng=np.random.default_rng(SEED);count=len(dates);starts=rng.integers(0,count-4,size=(2000,(count+4)//5))
    indices=(starts[:,:,None]+np.arange(5)).reshape(2000,-1)[:,:count]
    totals=loss[indices].sum(axis=1);good=totals[:,1]>0
    return np.quantile(1-totals[good,0]/totals[good,1],[.025,.975]).tolist() if good.any() else None


def evaluate():
    if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
    from scoreboard import _metrics
    sessions=calendar();days=[d for d in sessions if SIGNAL_START<=d<=SIGNAL_END]
    saved={day:json.loads((RUN/'days'/f'{day}.json').read_text('utf8')) for day in days}
    db=sqlite3.connect(f'file:{(ROOT/"tournament.sqlite").as_posix()}?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    native=[dict(r) for r in db.execute("""SELECT q.qid,q.day,q.template,q.subject,q.resolve_date,q.status,q.outcome,
        b.prob AS baseline_prob FROM questions q LEFT JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
        WHERE q.mode='replay' AND q.family='state' AND q.template IN ('hs300_positive_5d','chinext_beats_hs300_5d') ORDER BY q.day,q.template""")]
    db.close();all_rows=[]
    for row in native:
        if row['day'] not in saved:continue
        row['prob']=saved[row['day']]['probabilities'].get(row['template']);row['scope']='native_p0'
        all_rows.append(row)
    bars=data().loc[lambda f:f['symbol']=='SH000688'].set_index('timestamp')
    maturity=defaultdict(list)
    for day in days:
        i=bisect_left(sessions,day);entry,end=sessions[i+1],sessions[i+5]
        if end<=EVALUATION_END and entry in bars.index and end in bars.index:
            y=int(float(bars.loc[end,'close'])/float(bars.loc[entry,'open'])-1-FEE>0);maturity[end].append(y)
    n=hits=0
    for day in days:
        for y in maturity[day]:n+=1;hits+=y
        i=bisect_left(sessions,day);entry,end=sessions[i+1],sessions[i+5]
        mature=end<=EVALUATION_END and entry in bars.index and end in bars.index
        y=int(float(bars.loc[end,'close'])/float(bars.loc[entry,'open'])-1-FEE>0) if mature else None
        all_rows.append(dict(qid=f'{day}:state:{TEMPLATES[2]}:SH000688',day=day,template=TEMPLATES[2],subject='SH000688',resolve_date=end,
            status='resolved' if mature else 'open',outcome=y,baseline_prob=float(np.clip(hits/n,.02,.98)) if n else None,
            prob=saved[day]['probabilities'][TEMPLATES[2]],scope='p1_draft_only'))
    frame=pd.DataFrame(all_rows)
    frame['forecaster_id']='ml-kronos'
    frame['prediction_generated_at']=frame['day'].map({day:r['generated_at'] for day,r in saved.items()})
    frame.to_csv(RUN/'paired_predictions.csv',index=False)
    pairs=frame.loc[frame['status'].eq('resolved')].dropna(subset=['prob','baseline_prob','outcome']).to_dict('records')
    reports=[]
    periods=[('all',SIGNAL_START,SIGNAL_END),('potential_pretraining_overlap',SIGNAL_START,'2024-06-30'),
             ('after_paper_training_cutoff','2024-07-01',SIGNAL_END),('2026','2026-01-01',SIGNAL_END)]
    groups=[('native_combined',TEMPLATES[:2]),('all_three',TEMPLATES)]+[(t,(t,)) for t in TEMPLATES]
    for period,first,last in periods:
        for label,templates in groups:
            rows=[r for r in pairs if first<=r['day']<=last and r['template'] in templates]
            metric=_metrics([(r['resolve_date'],(r['prob']-r['outcome'])**2,(r['baseline_prob']-r['outcome'])**2,r['prob'],r['outcome']) for r in rows])
            metric.update(period=period,group=label,moving_5_session_ci95=_moving_block_ci(rows,sessions))
            reports.append(metric)
    coverage=dict(signal_days=len(days),raw_questions=len(all_rows),paired_questions=len(pairs),
        missing_model_probabilities=int(frame['prob'].isna().sum()),cold_baseline=int(frame['baseline_prob'].isna().sum()),
        unclosed_questions=int(frame['status'].ne('resolved').sum()),
        valid_paths={s:dict(Counter(r['valid_paths'][s] for r in saved.values())) for s in SYMBOLS})
    result=dict(coverage=coverage,metrics=reports,resources=json.loads((RUN/'run.json').read_text('utf8')),
        pretraining=dict(paper='https://arxiv.org/html/2508.02739v1',cutoff='2024-06-30',
          limitation='2020-08 through2024-06 may overlap pretraining. Later segments are retrospective, not live-forward proof. No learned cross-index covariance.'),
        formal_forward_published=False)
    save(RUN/'summary.json',result)
    pd.DataFrame([{k:v for k,v in r.items() if k!='calibration'} for r in reports]).to_csv(RUN/'skill.csv',index=False)
    print(json.dumps(dict(coverage=coverage,all_native=reports[0],after_training_native=reports[10]),ensure_ascii=False),flush=True)
    return result


def forward(day,questions):
    """Return independent forecast records for later coordinator publication."""
    now=datetime.now(TZ);sessions=calendar()
    if day<P1_START or day!=now.date().isoformat() or now.hour<15:raise ValueError('Formal P1 forecasts are not open for this day')
    if not _phase_released(day):raise ValueError('P1 has not been released at the existing acceptance node')
    i=bisect_right(sessions,day)
    if i>=len(sessions) or now>=datetime.fromisoformat(sessions[i]+'T09:15:00+08:00'):raise ValueError('Forecast deadline passed')
    frame=refresh_inputs(day)
    if any(frame.loc[frame['symbol']==s,'timestamp'].max()!=day for s in SYMBOLS):raise ValueError('Refresh the real closed OHLCVA input first')
    info=_sample_live(frame,day,sessions)
    forecasts=[]
    for q in questions:
        p=info['probabilities'].get(q.get('template'))
        if p is not None:forecasts.append(dict(qid=q['qid'],forecaster_id='ml-kronos',prob=p,made_at=datetime.now(TZ).isoformat(),
            tokens=0,note='32 unchanged Kronos-small paths; independent marginals for index excess'))
    return forecasts


def _sample_live(frame,day,sessions):
    folder=RUN/'forward';folder.mkdir(exist_ok=True)
    report=folder/f'{day}.json'
    if report.exists() and (folder/f'{day}.npz').exists():
        info=json.loads(report.read_text('utf8'))
        if info.get('day')!=day:raise ValueError('Cached sampling day differs')
        return info
    sampler=Sampler();paths,future,info=sampler.predict(frame,day,sessions)
    np.savez_compressed(folder/f'{day}.npz',paths=paths,symbols=np.array(SYMBOLS),future=np.array(future))
    save(report,info)
    return info


def _phase_released(day):
    from p1_phase import released
    return released(day)


def _input_available_at(day):
    """All three actual receipt clocks must predate question publication."""
    clocks=[]
    for symbol in SYMBOLS:
        path=RUN/'inputs'/f'{day}-{symbol}.json'
        if not path.exists():return None
        value=json.loads(path.read_text('utf8')).get('observed_at')
        if not value:return None
        stamp=datetime.fromisoformat(value)
        if stamp.tzinfo is None:return None
        clocks.append(stamp)
    return max(clocks)


def daily(*,enabled=False,db_path=ROOT/'tournament.sqlite'):
    """Core publishes first. This entry settles only its explicitly routed STAR50.

    Default is a no-op. The main coordinator passes --enable-p1 after its P1
    release; this module does not create another release file or scheduled task.
    """
    now=datetime.now(TZ);day=now.date().isoformat()
    if not enabled:return dict(status='p1_disabled',day=day)
    if day<P1_START:return dict(status='before_p1_start',day=day)
    if not _phase_released(day):return dict(status='p1_not_released',day=day)
    if now.hour<15:return dict(status='before_close',day=day)
    sessions=calendar();position=bisect_left(sessions,day)
    if position>=len(sessions) or sessions[position]!=day:return dict(status='not_exchange_session',day=day)
    if position+1>=len(sessions):raise ValueError('Next exchange deadline unavailable')
    deadline=datetime.fromisoformat(sessions[position+1]+'T09:15:00+08:00')
    db_path=Path(db_path)
    if not db_path.exists():return dict(status='core_database_missing',day=day)
    # No DB lock is held across acquisition or GPU inference.
    db=sqlite3.connect(db_path,timeout=90);db.row_factory=sqlite3.Row
    run=db.execute("SELECT 1 FROM daily_runs WHERE mode='forward' AND day=?",(day,)).fetchone()
    db.close()
    if not run:return dict(status='core_has_not_published',day=day)
    frame=refresh_inputs(day)
    db=sqlite3.connect(db_path,timeout=90);db.row_factory=sqlite3.Row
    due=[dict(r) for r in db.execute("SELECT qid,rule FROM questions WHERE mode='forward' AND status='open' AND resolve_date<=?",(day,))]
    db.close();settlements=[]
    market=type('IndexCalendar',(),{'calendar':sessions})()
    for q in due:
        rule=json.loads(q['rule'])
        if rule.get('price_source')!='p1_kronos/index_ohlcva.csv':continue
        outcome=resolve_p1(market,day,rule,frame)
        if outcome!='pending':settlements.append((q['qid'],outcome))
    settled=void=0
    db=sqlite3.connect(db_path,timeout=90)
    with db:
        stamp=datetime.now(TZ).isoformat()
        for qid,y in settlements:
            status='void' if y=='void' else 'resolved'
            cursor=db.execute("UPDATE questions SET status=?,outcome=?,resolved_at=?,resolution_note=? WHERE mode='forward' AND qid=? AND status='open'",
                (status,None if y=='void' else int(y),stamp,'p1_kronos fixed index endpoint',qid))
            if cursor.rowcount:
                void+=int(y=='void');settled+=int(y!='void')
        db.execute("UPDATE daily_runs SET resolved=resolved+?,void=void+? WHERE mode='forward' AND day=?",(settled,void,day))
    db.close()
    db=sqlite3.connect(db_path,timeout=90);db.row_factory=sqlite3.Row
    questions=[dict(r) for r in db.execute("""SELECT q.qid,q.template,q.created_at FROM questions q
        LEFT JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid AND f.forecaster_id='ml-kronos'
        WHERE q.mode='forward' AND q.day=? AND q.status='open' AND q.family='state'
        AND q.template IN ('hs300_positive_5d','chinext_beats_hs300_5d','star50_positive_5d') AND f.qid IS NULL""",(day,))]
    db.close()
    inputs_at=_input_available_at(day)
    questions=[q for q in questions if inputs_at is not None and inputs_at<=datetime.fromisoformat(q['created_at'])<=datetime.now(TZ)
               and datetime.fromisoformat(q['created_at'])<deadline]
    if not questions:return dict(status='nothing_new_or_inputs_late',day=day,resolved=settled,void=void,forecasts=0)
    info=_sample_live(frame,day,sessions)
    made_at=datetime.now(TZ)
    if datetime.fromisoformat(info['generated_at'])>made_at:raise ValueError('Sampling artifact has a future generation clock')
    if made_at>=deadline:return dict(status='prediction_deadline_missed',day=day,resolved=settled,void=void,forecasts=0)
    db=sqlite3.connect(db_path,timeout=90);written=0
    with db:
        db.execute("INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)",('ml-kronos','ml','P1.1','Fixed local Kronos-small; 32 paths per index, 120 bars, no tuning'))
        for q in questions:
            p=info['probabilities'].get(q['template'])
            if p is None or made_at<datetime.fromisoformat(q['created_at']):continue
            cursor=db.execute("INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?)",('forward',q['qid'],'ml-kronos',p,made_at.isoformat(),
                '32 original-weight paths; independent index marginals',0))
            written+=cursor.rowcount
        db.execute("UPDATE daily_runs SET forecasts=forecasts+? WHERE mode='forward' AND day=?",(written,day))
    db.close()
    return dict(status='ok',day=day,forecasts=written,resolved=settled,void=void,valid_paths=info['valid_paths'])


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['replay','evaluate','forward','daily'])
    parser.add_argument('--day');parser.add_argument('--questions',type=Path)
    parser.add_argument('--enable-p1',action='store_true')
    args=parser.parse_args()
    if args.action=='replay':replay();evaluate()
    elif args.action=='evaluate':evaluate()
    elif args.action=='daily':print(json.dumps(daily(enabled=args.enable_p1),ensure_ascii=False))
    else:
        if not args.day or not args.questions:parser.error('forward requires --day and --questions')
        print(json.dumps(forward(args.day,json.loads(args.questions.read_text('utf8'))),ensure_ascii=False))


if __name__=='__main__':main()
