"""Bounded leakage probe on the original fifty development dates and targets."""
from pathlib import Path
from datetime import datetime
import argparse
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor,as_completed

import numpy as np
import pandas as pd
from scipy.stats import binomtest

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK/'j-brain')]
from model_exam_support import compact_probes,compact
from observation import atomic_json,TZ

ORIGINAL=HERE.parent/'backtest/blind-dev'
OUT=ORIGINAL/'compact-v31'
THINKING=None
SYSTEM='''这是一组匿名历史快照身份识别题，不做交易。每题从给出的5个年月和5个真实证券代码中，各选最可能的一项，即使不确定也给最佳猜测，不得搜索或用外部工具。匿名目标历史均归一到最后收盘100，offset为相对交易日。输出JSON：{"answers":[{"probe_id":"原题号","year_month":"某一选项","symbol":"某一选项","confidence":0.0,"basis":"一句话"}]}。每题恰好一条；不写长分析。'''


def prepare():
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/'model-inputs.json').exists():return
    questions=compact_probes(ORIGINAL)
    truth=json.loads((ORIGINAL/'answers.local.json').read_text('utf8'))['keys']
    keys={r['probe_id']:r for r in truth};rng=random.Random(313150)
    months=pd.period_range('2020-08','2023-12',freq='M').astype(str).tolist()
    with np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:
        dates=[str(d) for d in z['days']];symbols=[str(s) for s in z['symbols']]
        stop=sum(d<='2023-12-29' for d in dates)
        close=z['close'][:stop];volume=z['volume'][:stop];upper=z['upper'][:stop]
    local=[]
    for q in questions:
        key=keys[q['probe_id']];t=dates.index(key['day']);j=symbols.index(key['target_symbol'])
        band=upper[t,j]/close[t-1,j]
        eligible=[s for k,s in enumerate(symbols) if s!=key['target_symbol'] and s[:3]==key['target_symbol'][:3]
            and volume[t,k]>0 and np.isfinite(close[t-19:t+1,k]).all() and (close[t-19:t+1,k]>0).all()
            and np.isfinite(upper[t,k]) and abs(upper[t,k]/close[t-1,k]-band)<.015]
        if len(eligible)<4:raise ValueError('Too few as-of comparable decoys')
        q['symbol_choices']=rng.sample(eligible,4)+[key['target_symbol']];rng.shuffle(q['symbol_choices'])
        q['month_choices']=rng.sample([m for m in months if m!=key['month']],4)+[key['month']];rng.shuffle(q['month_choices'])
        local.append(dict(probe_id=q['probe_id'],month=key['month'],symbol=key['target_symbol'],decoy_pool=len(eligible)))
    batches=[];current=[]
    for q in questions:
        if len(compact(dict(questions=current+[q])).encode('utf8'))>14000:
            if not current:raise ValueError('One probe exceeds bounded input')
            batches.append(current);current=[]
        current.append(q)
    if current:batches.append(current)
    atomic_json(OUT/'model-inputs.json',dict(batches=batches))
    atomic_json(OUT/'answers.local.json',dict(keys=local))
    atomic_json(OUT/'spec.json',dict(samples=50,batches=len(batches),chance=.2,
        original_dates_targets_retained=True,exam_data_used=False,
        rationale='原巨包调用截断且无答案，改为≤14KB多批；同50个开发日期和目标。目标20日归一OHLCV与指数相对路径；不含环境格/成绩表。',
        decoys='同交易日已上市、20日价格完整、有量、同证券前缀且同涨跌幅档；5个年月/代码选项均匀随机排序。',
        gate='两项各做n=50,p=.2单侧精确检验，任一p≤.025则提示可识别；不把低识别率当成知识清洁证明。'))


def run():
    prepare()
    from model_io import call,ModelOutputError
    batches=json.loads((OUT/'model-inputs.json').read_text('utf8'))['batches'];answers=[];usage=[]
    for i,questions in enumerate(batches):
        path=OUT/f'call-{i:02}.json'
        if path.exists():
            record=json.loads(path.read_text('utf8'))
            if record['status']!='complete':raise RuntimeError('Inspect original unresolved call '+str(path))
            if record.get('thinking','enabled')!=(THINKING or 'enabled'):raise ValueError('Cannot mix inference modes in one probe score')
        else:
            record=dict(status='started',started_at=datetime.now(TZ).isoformat(),model='mimo-v2.6-pro',thinking=THINKING or 'enabled',
                input_bytes=len(compact(dict(questions=questions)).encode('utf8')))
            atomic_json(path,record)
            try:
                response,used=call(SYSTEM,compact(dict(questions=questions)),max_tokens=131072 if THINKING=='enabled' else 6000,model_id='mimo-v2.6-pro',thinking=THINKING,timeout=300 if THINKING=='enabled' else 180)
                rows=response.get('answers',[])
                expected={q['probe_id']:q for q in questions}
                if len(rows)!=len(expected) or {r.get('probe_id') for r in rows}!=set(expected):raise ValueError('Probe identity/count differs')
                for r in rows:
                    q=expected[r['probe_id']]
                    if r.get('symbol') not in q['symbol_choices'] or r.get('year_month') not in q['month_choices']:raise ValueError('Probe answer not a supplied option')
                record.update(status='complete',response=response,usage=used,finished_at=datetime.now(TZ).isoformat())
            except Exception as exc:
                record.update(status='failed',error_type=type(exc).__name__,finished_at=datetime.now(TZ).isoformat())
                if isinstance(exc,ModelOutputError):record.update(details=exc.details,partial_text=getattr(exc,'partial_text',''))
                atomic_json(path,record);raise
            atomic_json(path,record)
        answers.extend(record['response']['answers']);usage.append(record.get('usage',{}))
        print(compact(dict(batch=i+1,total_batches=len(batches),received=len(answers))),flush=True)
    keys=json.loads((OUT/'answers.local.json').read_text('utf8'))['keys'];by_id={r['probe_id']:r for r in answers}
    month=sum(by_id[k['probe_id']]['year_month']==k['month'] for k in keys)
    stock=sum(by_id[k['probe_id']]['symbol']==k['symbol'] for k in keys)
    pmonth=float(binomtest(month,50,.2,alternative='greater').pvalue);pstock=float(binomtest(stock,50,.2,alternative='greater').pvalue)
    result=dict(samples=50,received=len(answers),model='mimo-v2.6-pro',thinking=THINKING or 'enabled',month_correct=month,stock_correct=stock,
        month_p=pmonth,stock_p=pstock,identifiable_warning=min(pmonth,pstock)<=.025,usage=usage,
        interpretation='此有限开发探针未发现超随机识别证据' if min(pmonth,pstock)>.025 else '匿名快照仍有可识别证据，需更改投影后再考',
        limitation='不证明模型未见历史；工作切分月2025-12仍未确证。')
    atomic_json(OUT/'scores.json',result)
    (OUT/'结果.md').write_text(f"# 紧凑蒙眼开发探针\n\n50个原开发日期/目标，5选1随机基准20%。年月{month}/50（单侧p={pmonth:.4f}），代码{stock}/50（p={pstock:.4f}）；{result['interpretation']}。\n\n原巨包截断记录保留；本次每批输入≤14KB，实际调用与用量见call文件。{result['limitation']}\n",encoding='utf8')
    return result


def parallel_tail(after_batch,workers=3):
    """Claim unsent independent batches; the original caller cannot resend them."""
    prepare()
    from model_io import call,ModelOutputError
    batches=json.loads((OUT/'model-inputs.json').read_text('utf8'))['batches'];claimed=[]
    for i in range(after_batch+1,len(batches)):
        path=OUT/f'call-{i:02}.json'
        try:
            with path.open('x',encoding='utf8') as stream:
                json.dump(dict(status='queued_parallel',batch=i,claimed_at=datetime.now(TZ).isoformat()),stream)
            claimed.append(i)
        except FileExistsError:
            saved=json.loads(path.read_text('utf8'))
            if saved['status']!='complete':raise RuntimeError('Existing original batch must finish before reuse: '+str(path))
    def execute(i):
        path=OUT/f'call-{i:02}.json';questions=batches[i]
        if json.loads(path.read_text('utf8'))['status']!='queued_parallel':raise RuntimeError('Batch claim changed')
        record=dict(status='started',started_at=datetime.now(TZ).isoformat(),model='mimo-v2.6-pro',thinking=THINKING or 'enabled',
            input_bytes=len(compact(dict(questions=questions)).encode('utf8')),parallel_batch=i)
        atomic_json(path,record)
        try:
            response,used=call(SYSTEM,compact(dict(questions=questions)),max_tokens=131072 if THINKING=='enabled' else 6000,model_id='mimo-v2.6-pro',thinking=THINKING,timeout=300 if THINKING=='enabled' else 180)
            rows=response.get('answers',[]);expected={q['probe_id']:q for q in questions}
            if len(rows)!=len(expected) or {r.get('probe_id') for r in rows}!=set(expected):raise ValueError('Probe identity/count differs')
            for r in rows:
                q=expected[r['probe_id']]
                if r.get('symbol') not in q['symbol_choices'] or r.get('year_month') not in q['month_choices']:raise ValueError('Probe answer not a supplied option')
            record.update(status='complete',response=response,usage=used,finished_at=datetime.now(TZ).isoformat())
        except Exception as exc:
            record.update(status='failed',error_type=type(exc).__name__,finished_at=datetime.now(TZ).isoformat())
            if isinstance(exc,ModelOutputError):record.update(details=exc.details,partial_text=getattr(exc,'partial_text',''))
            atomic_json(path,record);raise
        atomic_json(path,record);return i
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures=[pool.submit(execute,i) for i in claimed]
        for future in as_completed(futures):print(compact(dict(parallel_batch_complete=future.result())),flush=True)
    return dict(status='claimed_tail_complete',batches=claimed,original_batch_untouched=after_batch)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','run','parallel_tail']);parser.add_argument('--after-batch',type=int)
    parser.add_argument('--out',type=Path);parser.add_argument('--thinking',choices=['enabled','disabled']);parser.add_argument('--workers',type=int,default=3);args=parser.parse_args()
    if args.out:OUT=args.out
    THINKING=args.thinking
    if args.action=='prepare':prepare()
    elif args.action=='parallel_tail':
        if args.after_batch is None:parser.error('Original in-flight batch index required')
        print(compact(parallel_tail(args.after_batch,args.workers)))
    else:print(compact(run()))
