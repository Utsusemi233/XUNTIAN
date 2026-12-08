"""Quarterly native-bar exams for the training-selected board rule."""
from datetime import datetime
from contextlib import closing
from dataclasses import asdict
import argparse
import json
import pickle
import sqlite3
from pathlib import Path
import subprocess
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from board_class_training import OUT as TRAIN_OUT,BASE
from candidate_diagnosis import run as diagnose
from five_type_training import plans_for_five
from training_account import TrainingAccount,Parameters,TZ,prepare,FEE_SCHEDULE_VERSION
from minute_cache import CachedMinutes
from rolling import parameter_grid
from kpl_exam import PAIRS
from observation import atomic_json

OUT=TRAIN_OUT/'rolling'


def supplemental_keys(paths,cutoff):
    keys=set()
    for path in paths:
        if not path.exists():continue
        for row in json.loads(path.read_text('utf8'))['windows']:
            meta=row.get('local_attempt') or {}
            if meta.get('status')=='comparable_raw_window' and pd.Timestamp(meta['observed_at'])<=pd.Timestamp(cutoff):
                keys.add((row['symbol'],row['day']))
    return keys


def minutes(b,cutoff,period):
    from trader.data.sources.local_minutes.feedback_gap_fill import PLAN
    from trader.data.sources.local_minutes.scoring_view import FEEDBACK_EXIT
    reader=CachedMinutes(b,cutoff,date_range=period,cache_dir=TRAIN_OUT/'minute-cache')
    reader.keys.update(supplemental_keys((PLAN,FEEDBACK_EXIT/'plan.json'),cutoff))
    return reader


def inputs():
    OUT.mkdir(parents=True,exist_ok=True)
    extension=OUT/'extended-inputs'
    if (extension/'coverage.json').exists():
        with (extension/'bundle.pkl').open('rb') as stream:b=pickle.load(stream)
        path=extension/'decision-facts.csv'
    else:
        b=prepare(frozen_diagnosis=True);end=b['days'][-1]
        path=OUT/f'decision-facts/candidate-diagnosis-2020-{end[:4]}.csv'
        if not path.exists():diagnose(start='2020-01-01',end=end,out=OUT/'decision-facts',bundle=b)
    rows=pd.read_csv(path)
    old=pd.read_csv(HERE/'daily_exam_v2/candidate-diagnosis-2021-2023.csv')
    rows=pd.concat([rows.loc[~rows.day.between('2021-01-01','2023-12-31')],old],ignore_index=True)
    original=json.loads((BASE/'summary.json').read_text('utf8'))
    cutoff=datetime.fromisoformat(original['source_cutoff'])
    # Settlement needs the next known trading date, without its future prices.
    with np.load(HERE.parents[1]/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as archive:
        calendar=[str(d) for d in archive['days']]
    end_index=calendar.index(b['days'][-1])
    if end_index+1>=len(calendar):raise ValueError('Source calendar has no next open after exam end')
    b['execution_calendar']=calendar[:end_index+2]
    grid,_=parameter_grid(HERE/'grid.json')
    return b,rows,grid,cutoff


def rule():
    return json.loads((TRAIN_OUT/'训练胜出.json').read_text('utf8'))


def plans(b,diagnosis,p,period,winner):
    pair=PAIRS.index((p.startup_confirmation,p.retreat_share_drop))
    result,_=plans_for_five(b,p,diagnosis=diagnosis,date_range=period,pair=pair)
    names={s:j for j,s in enumerate(b['symbols'])};topics={s:k for k,s in enumerate(b['topics'])}
    for row in result:
        if row['card_id']!='board_relay':continue
        t=row['signal_index'];k=topics[row['tag']]
        identity='事前核心' if names[row['symbol']]==int(b['short_theme_leader'][t,k]) else '其他载体'
        row.update(board_context_class=row['signal_mainline_state']+'|'+identity,
            board_trigger_mode=winner['version'],allowed_board_classes=winner.get('allowed_board_classes'))
        if winner['version']=='selected' and not winner.get('allowed_board_classes'):
            row.update(prior_close_signal_eligible=row['eligible_signal_close_plan'],
                eligible_signal_close_plan=False,candidate_status='excluded_no_selected_board_class')
    return result


def score(s):
    ret=s['annualized_return'];dd=s['max_drawdown']
    return ret/dd if dd else (float('inf') if ret>0 else 0.)


def folds(end):
    for q in pd.period_range('2024Q1',pd.Period(end,freq='Q'),freq='Q'):
        start=q.start_time.date().isoformat();stop=min(end,q.end_time.date().isoformat())
        yield dict(quarter=str(q),train_start=(q.start_time-pd.DateOffset(years=3)).date().isoformat(),
            train_end=(q.start_time-pd.Timedelta(days=1)).date().isoformat(),test_start=start,test_end=stop)


def configure(b,cutoff,winner):
    config=OUT/'考试口径.json'
    previous=json.loads(config.read_text('utf8')) if config.exists() else None
    if previous and previous['end']==b['days'][-1] and previous.get('fee_schedule_version')==FEE_SCHEDULE_VERSION:return
    spec=dict(formed_at=datetime.now(TZ).isoformat(),rule=winner,
        label='考试期已看过1次',training='每季此前3年，原32组合；每个候选从1000万元开始连续训练',
        choice='年化净收益/日收盘最大回撤最大；同分沿原参数表顺序',
        account='考试期同一资金账户跨季延续；每季参数用于当季新决定及持仓卖出判断，不清仓重置',
        source_cutoff=cutoff.isoformat(),end=b['days'][-1])
    spec['fee_schedule_version']=FEE_SCHEDULE_VERSION
    if previous:spec['extended_from']=previous['end']
    atomic_json(config,spec)


def train_worker(worker,workers,*,resume_ended=False):
    b,diagnosis,grid,cutoff=inputs();winner=rule();configure(b,cutoff,winner)
    for fi,fold in enumerate(folds(b['days'][-1])):
        for gi,row in enumerate(grid):
            if (fi*len(grid)+gi)%workers!=worker:continue
            root=OUT/'fits'/fold['quarter']/row['parameter_id'];done=root/'summary.json'
            if done.exists():continue
            if fi==0 and gi==0:
                s=json.loads((TRAIN_OUT/winner['version']/'summary.json').read_text('utf8'))
                if s.get('fee_schedule_version')==FEE_SCHEDULE_VERSION:
                    root.mkdir(parents=True,exist_ok=True);s['reused_account']=str(TRAIN_OUT/winner['version'])
                    atomic_json(done,s);continue
            p=Parameters(**{k:v for k,v in row.items() if k!='parameter_id'});period=(fold['train_start'],fold['train_end'])
            root.mkdir(parents=True,exist_ok=True)
            candidates=plans(b,diagnosis.loc[diagnosis.day.ge(period[0])],p,period,winner)
            source=None
            if resume_ended and (root/'training.sqlite').exists():
                archive=OUT/'failed-fit-prefixes'/fold['quarter']/row['parameter_id']
                if archive.exists() or not archive.resolve().is_relative_to((OUT/'failed-fit-prefixes').resolve()):
                    raise ValueError('Interrupted-fit destination is not available')
                archive.parent.mkdir(parents=True,exist_ok=True);root.rename(archive);source=archive
                atomic_json(source/'failure.json',dict(status='ended_worker_confirmed_by_caller',
                    reason='original worker ended; resume committed closes',
                    worker=worker,parameters=row))
                root.mkdir(parents=True,exist_ok=True)
            account=TrainingAccount(b,p,root,cutoff,period=period,parameter_id=row['parameter_id'])
            print(json.dumps(dict(started=fold['quarter'],parameter_id=row['parameter_id']),ensure_ascii=False),flush=True)
            reader=minutes(b,cutoff,period)
            try:
                if source:
                    # The ended writer may have left a hot rollback journal.
                    # Let SQLite recover it before reading the committed close.
                    with closing(sqlite3.connect(source/'training.sqlite')) as db:
                        last=db.execute("SELECT at FROM history WHERE kind='CLOSE' ORDER BY seq DESC LIMIT 1").fetchone()
                    if last:
                        from_day=next(d for d in b['days'] if d>last[0][:10])
                        account.reuse_prefix(source,from_day,candidates,reader)
                        account.continuation['reason']='worker ended; same fee schedule and strategy resume after last committed close'
                account.run(candidates,reader)
            finally:
                if account.cm is not None:account.cm.__exit__(*sys.exc_info())
            print(json.dumps(dict(completed=fold['quarter'],parameter_id=row['parameter_id']),ensure_ascii=False),flush=True)


def select(b,grid):
    results=[]
    for fold in folds(b['days'][-1]):
        rows=[]
        for r in grid:
            path=OUT/'fits'/fold['quarter']/r['parameter_id']/'summary.json'
            if not path.exists():raise ValueError('Training unfinished: '+str(path))
            s=json.loads(path.read_text('utf8'));rows.append(dict(r,training_score=score(s),training_return=s['net_return'],
                training_drawdown=s['max_drawdown'],missing_source_stockdays=s['missing_source_stockdays']))
        best=max(rows,key=lambda r:r['training_score'])
        results.append(dict(fold,selected=best,training=rows))
    atomic_json(OUT/'fits.json',results);return results


def exam(*,resume_ended=False):
    b,diagnosis,grid,cutoff=inputs();winner=rule();fits=select(b,grid)
    root=OUT/'account'
    source=None;previous=None;prefix_end=None
    if (root/'summary.json').exists():
        previous=json.loads((root/'summary.json').read_text('utf8'))
        if previous['end']==b['days'][-1]:return report()
        if previous['end']>b['days'][-1]:raise ValueError('Cannot shorten an existing completed exam')
        source=OUT/('account-through-'+previous['end'])
        if source.exists() or source.resolve().parent!=OUT.resolve():raise ValueError('Exam prefix destination is not available')
        root.rename(source)
        prefix_end=previous['end']
    elif resume_ended and (root/'training.sqlite').exists():
        source=OUT/'failed-account-prefixes'/datetime.now(TZ).strftime('%Y%m%dT%H%M%S%f')
        if not source.resolve().is_relative_to((OUT/'failed-account-prefixes').resolve()):raise ValueError('Unexpected exam archive')
        source.parent.mkdir(parents=True,exist_ok=True);root.rename(source)
        atomic_json(source/'failure.json',dict(status='ended_exam_confirmed_by_caller',reason='next-open calendar at exam end was missing'))
        with closing(sqlite3.connect(source/'training.sqlite')) as db:
            last=db.execute("SELECT at FROM history WHERE kind='CLOSE' ORDER BY seq DESC LIMIT 1").fetchone()
        if last:prefix_end=last[0][:10]
    root.mkdir(parents=True,exist_ok=True);candidates=[];chosen={}
    for f in fits:
        row=f['selected'];p=Parameters(**{k:row[k] for k in grid[0] if k!='parameter_id'})
        chosen[f['quarter']]=(row['parameter_id'],p)
        candidates+=plans(b,diagnosis,p,(f['test_start'],f['test_end']),winner)
    def pick(day):return chosen[str(pd.Period(day,freq='Q'))]
    candidates.sort(key=lambda r:(r['entry_day'],str(r['symbol']),r['card_id'],r['tag']))
    period=('2024-01-01',b['days'][-1]);pid,p=pick('2024-01-02')
    account=TrainingAccount(b,p,root,cutoff,period=period,parameter_id=pid)
    reader=minutes(b,cutoff,period)
    try:
        if source and prefix_end:
            next_day=next(d for d in b['days'] if d>prefix_end)
            account.reuse_prefix(source,next_day,candidates,reader)
            account.continuation['reason']='reuse committed exam closes and continue with the complete next-open calendar'
            if previous:account.parameter_schedule=[r for r in previous['parameter_schedule'] if r['from_day']<next_day]
            else:
                for day in b['days']:
                    if not period[0]<=day<=prefix_end:continue
                    identity,parameters=pick(day)
                    if not account.parameter_schedule or account.parameter_schedule[-1]['parameter_id']!=identity:
                        account.parameter_schedule.append(dict(from_day=day,parameter_id=identity,parameters=asdict(parameters)))
        s=account.run(candidates,reader,parameters_by_day=pick)
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info())
    s['test_period_label']='考试期已看过1次';s['rule_version']=winner['version'];atomic_json(root/'summary.json',s)
    return report()


def quarter_rows(e,tr,fits,benchmark):
    rows=[];prior=prior_benchmark=10_000_000.
    for f in fits:
        part=e.loc[e.day.between(f['test_start'],f['test_end'])];nav=part.equity.to_numpy()
        control=benchmark.loc[benchmark.day.between(f['test_start'],f['test_end'])]
        if part.day.tolist()!=control.day.tolist():raise ValueError('Account/510300 session mismatch: '+f['quarter'])
        peak=np.maximum.accumulate(np.r_[prior,nav])[1:];ts=tr.loc[tr.day.between(f['test_start'],f['test_end'])]
        bnav=control.equity.to_numpy();bpeak=np.maximum.accumulate(np.r_[prior_benchmark,bnav])[1:]
        ret=float(nav[-1]/prior-1);bret=float(bnav[-1]/prior_benchmark-1)
        rows.append(dict(quarter=f['quarter'],parameter_id=f['selected']['parameter_id'],net_return=float(nav[-1]/prior-1),
            max_drawdown=float(np.max(1-nav/peak)),buy_fills=int(ts.side.eq('buy').sum()),sell_fills=int(ts.side.eq('sell').sum()),
            benchmark_net_return=bret,benchmark_max_drawdown=float(np.max(1-bnav/bpeak)),excess_return=ret-bret,
            label='考试期已看过1次'));prior=float(nav[-1]);prior_benchmark=float(bnav[-1])
    return rows


def report():
    from benchmarks import hold
    root=OUT/'account';s=json.loads((root/'summary.json').read_text('utf8'))
    fits=json.loads((OUT/'fits.json').read_text('utf8'))
    benchmark=OUT/('510300-'+s['end']);benchmark.mkdir(parents=True,exist_ok=True)
    if not (benchmark/'summary.json').exists():
        control=hold(['SH510300'],'hold-510300',benchmark,start=s['start'],end=s['end'])
        atomic_json(benchmark/'summary.json',control)
    control=json.loads((benchmark/'summary.json').read_text('utf8'))
    e=pd.read_csv(root/'equity.csv');tr=pd.read_csv(root/'trades.csv')
    be=pd.read_csv(benchmark/'hold-510300-equity.csv');rows=quarter_rows(e,tr,fits,be)
    pd.DataFrame(rows).to_csv(OUT/'季度成绩.csv',index=False,encoding='utf-8-sig')
    text=['# v31：分类版滚动考试','',
        f"覆盖{s['start']}至{s['end']}，{len(rows)}个季度。考试期已看过1次。每季只用此前3年、原32组合定参；同一账户跨季连续。",'',
        '| 季度 | 参数 | 净收益 | 510300持有 | 超额 | 最大回撤 | 买入/卖出 |',
        '| --- | --- | ---: | ---: | ---: | ---: | ---: |']
    for r in rows:text.append(f"| {r['quarter']} | {r['parameter_id']} | {r['net_return']:.2%} | {r['benchmark_net_return']:.2%} | {r['excess_return']:.2%} | {r['max_drawdown']:.2%} | {r['buy_fills']}/{r['sell_fills']} |")
    text+=['',f"分类版累计{s['net_return']:.2%}，年化{s['annualized_return']:.2%}，最大回撤{s['max_drawdown']:.2%}，{s['buy_fills']}买/{s['sell_fills']}卖。",
        f"510300为同期买入持有，累计{control['total_return']:.2%}，年化{control['annual_return']:.2%}，最大回撤{control['maximum_drawdown']:.2%}，含费用、现金分红和份额变化。",
        f"可执行候选及持仓中，缺分钟源{s['missing_source_stockdays']}个证券日，期末陈旧标价{len(s['ending_stale_marks'])}只；缺源样本保留待成交或持仓状态。",
        '沪深股票过户费在2022-04-29前按0.02‰、此后按0.01‰双向计；佣金沿原0.03%、最低5元，另计历史印花税和0.1%滑点。',
        '', '季度收益以前季末净值为基数，超额为两账户当季收益之差；回撤按每日收盘净值计算。训练选择与32组合成绩见fits.json。']
    if s['end']<'2026-10-30':text+=['',f"当前源资料覆盖至{s['end']}；此表尚未覆盖2026年后续季度。"]
    (OUT/'考试成绩.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    return dict(quarters=len(rows),net_return=s['net_return'],benchmark_net_return=control['total_return'],path=str(OUT/'考试成绩.md'))


def run(workers,*,resume_ended=False):
    b,_,_,cutoff=inputs();configure(b,cutoff,rule());del b
    children=[]
    for worker in range(workers):
        path=OUT/f'train-{worker}.log'
        with path.open('ab') as stream:
            command=[sys.executable,'-I','-B','-X','utf8',str(Path(__file__).resolve()),'train',
                '--worker',str(worker),'--workers',str(workers)]
            if resume_ended:command.append('--resume-ended-worker')
            child=subprocess.Popen(command,stdout=stream,stderr=subprocess.STDOUT,cwd=HERE.parents[1])
        children.append(child)
        print(json.dumps(dict(worker=worker,pid=child.pid,log=str(path)),ensure_ascii=False),flush=True)
    codes=[child.wait() for child in children]
    if any(codes):raise RuntimeError('Training worker exit codes: '+str(codes))
    result=exam(resume_ended=resume_ended);print(json.dumps(result,ensure_ascii=False),flush=True);return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','train','exam','report','run']);parser.add_argument('--worker',type=int,default=0);parser.add_argument('--workers',type=int,default=1)
    parser.add_argument('--resume-ended-worker','--resume-ended-account',action='store_true')
    args=parser.parse_args()
    if args.workers<1 or not 0<=args.worker<args.workers:parser.error('Require workers>=1 and 0<=worker<workers')
    if args.action=='prepare':
        b,rows,grid,cutoff=inputs();print(json.dumps(dict(end=b['days'][-1],decision_rows=len(rows),grid=len(grid)),ensure_ascii=False))
    elif args.action=='train':train_worker(args.worker,args.workers,resume_ended=args.resume_ended_worker)
    elif args.action=='run':run(args.workers,resume_ended=args.resume_ended_worker)
    elif args.action=='report':print(json.dumps(report(),ensure_ascii=False))
    else:print(json.dumps(exam(resume_ended=args.resume_ended_worker),ensure_ascii=False),flush=True)
