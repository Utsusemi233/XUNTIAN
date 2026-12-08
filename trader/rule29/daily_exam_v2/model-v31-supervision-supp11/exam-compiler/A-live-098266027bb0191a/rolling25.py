"""#29-5 (continued from #25-C): quarterly examination of the daily playbook.

Only this file and rolling25/ are written. Existing trade results are reused;
ice-repair triggers are rebuilt because emotion thresholds change each fold.
No final-period usable flag, model call, or paper-account mutation is used.
"""
from datetime import datetime
from itertools import product
from pathlib import Path
import argparse
import importlib.util
import json
import math
import sys
import time

import numpy as np
import pandas as pd
import yaml

HERE=Path(__file__).resolve().parent
WORK=HERE.parent
LOCAL=WORK/'tournament/midline19'
BOOK=HERE/'playbook'
OUT=HERE/'rolling25'
END='2026-10-30'
FEATURES=('up_count','down_count','max_height','yesterday_limit_mean_return')
GROUP=['pattern_id','env_cell','instrument_kind','band_key']
ICE='ice-repair-firstboard'


def producer(name):
    """Read the existing local implementation without running its CLI."""
    for p in (WORK/'tournament',LOCAL):
        if str(p) not in sys.path:sys.path.insert(0,str(p))
    spec=importlib.util.spec_from_file_location('rolling25_'+name,LOCAL/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def folds():
    rows=[]
    for q in pd.period_range('2024Q1','2026Q4',freq='Q'):
        start=q.start_time;end=min(q.end_time,pd.Timestamp(END))
        rows.append(dict(fold=str(q),train_start=(start-pd.DateOffset(years=3)).date().isoformat(),
            train_end=(start-pd.Timedelta(days=1)).date().isoformat(),test_start=start.date().isoformat(),
            test_end=end.date().isoformat(),complete_quarter=bool(q.end_time.date()<=pd.Timestamp(END).date())))
    return rows


def definitions():
    return {p.stem:yaml.safe_load(p.read_text('utf-8-sig')) for p in sorted(BOOK.glob('*.yaml'))}


def fit_environment(env,fold):
    train=env.loc[env.date.ge(fold['train_start'])&env.date.lt(fold['test_start'])]
    if train.empty:raise ValueError('No actual training environment rows: '+fold['fold'])
    return dict(version='rolling25-'+fold['fold'],train_start=fold['train_start'],train_end=fold['train_end'],
        first_observation=train.date.min(),last_observation=train.date.max(),n=len(train),
        thresholds={c:dict(low=float(train[c].quantile(.2)),high=float(train[c].quantile(.8))) for c in FEATURES},
        parameter_policy='Existing v1 rule parameters unchanged; only 20/80 environment quantiles refit on prior three years')


def normalized(frame):
    f=frame.copy();f['band_key']=f.band.fillna(0).astype(int)
    return f


def metrics(frame,quarters,minimum):
    resolved=frame.loc[frame.status.eq('resolved')&frame.net_return.notna()]
    values=resolved.net_return.to_numpy(float);n=len(values)
    trimmed=np.sort(values)[:max(0,n-math.ceil(n*.05))]
    clock=resolved.entry_day
    means=resolved.assign(quarter=clock.str[:4]+'Q'+((pd.to_datetime(clock).dt.month-1)//3+1).astype(str)).groupby('quarter').net_return.mean()
    positive=sum(bool(means.get(q,0.)>0) for q in quarters)
    active=sum(q in means.index for q in quarters)
    mean=float(values.mean()) if n else None;trim=float(trimmed.mean()) if len(trimmed) else None
    positive_share=positive/len(quarters) if quarters else 0.
    passed=bool(n>=minimum and mean is not None and mean>0 and trim is not None and trim>=0 and positive_share>=.6)
    return dict(n=n,mean_net=mean,trimmed_mean=trim,net_sum=float(values.sum()),positive_quarters=positive,
        quarters=len(quarters),active_quarters=active,positive_quarter_share=positive_share,
        positive_active_quarter_share=positive/active if active else 0.,passes_numeric=passed,
        pending=int(frame.status.str.startswith('pending').sum()),void=int(frame.status.str.contains('void').sum()))


def train_quarters(fold):
    return [str(x) for x in pd.period_range(pd.Timestamp(fold['train_start']).to_period('Q'),
        pd.Timestamp(fold['train_end']).to_period('Q'),freq='Q')]


def training_scores(frame,fold,groups):
    # Entry cohort lies in the training window, and every label must have
    # matured before the test-quarter boundary. No within-quarter updates.
    train=frame.loc[frame.entry_day.ge(fold['train_start'])&frame.entry_day.lt(fold['test_start'])&
        frame.status.eq('resolved')&frame.exit_day.lt(fold['test_start'])]
    pools={key:g for key,g in train.groupby(GROUP,dropna=False)};rows=[]
    for key,sleeve in groups.items():
        g=pools.get(key,train.iloc[:0]);m=metrics(g,train_quarters(fold),50 if sleeve=='short' else 20)
        rows.append(dict(fold=fold['fold'],**dict(zip(GROUP,key)),sleeve=sleeve,**m,
            last_training_exit=g.exit_day.max() if len(g) else None,train_usable=bool(m['passes_numeric'] and key[2]!='index_proxy')))
    return pd.DataFrame(rows)


def build_labels(env,industry,bars,windows,out):
    module=producer('environment');labels={};fits={};parts=[];coverage=[]
    native=np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False)
    market_days=set(str(x) for x in native['days']);native.close()
    for w in windows:
        fit=fit_environment(env,w);fits[w['fold']]=fit
        f=module.make_labels(env.loc[env.date.le(w['test_end'])],industry,bars,fit)
        previous=f.loc[f.day.lt(w['train_start']),'day'].tail(2)
        seed=previous.min()
        f=f.loc[f.day.ge(seed if pd.notna(seed) else w['train_start'])].copy()
        f['fold']=w['fold'];labels[w['fold']]=f.set_index('day');parts.append(f)
        expected={d for d in market_days if w['train_start']<=d<w['test_start']}
        actual=set(env.loc[env.date.ge(w['train_start'])&env.date.lt(w['test_start']),'date'])
        coverage.append(dict(w,training_market_sessions=len(expected),training_environment_sessions=len(actual),
            missing_environment_sessions=len(expected-actual),full_three_year_market_window=bool(expected and min(market_days)<=w['train_start'])))
    pd.concat(parts,ignore_index=True).to_parquet(out/'labels.parquet',index=False)
    pd.DataFrame(coverage).to_csv(out/'folds.csv',index=False,encoding='utf-8-sig')
    (out/'thresholds.json').write_text(json.dumps(fits,ensure_ascii=False,indent=2),encoding='utf8')
    return labels


def ice_pool(labels,source,out):
    """Reuse existing ice outcomes; price-evaluate only newly required triggers."""
    days=set()
    for f in labels.values():
        wanted=f.emotion.eq('修复')&f.emotion.shift(1).eq('冰点')
        days.update(f.index[wanted])
    cache=out/'ice-trades.parquet'
    old=source.loc[source.pattern_id.eq(ICE)]
    info=json.loads((out/'ice-inputs.json').read_text('utf8')) if cache.exists() else {}
    if cache.exists() and set(info.get('repair_day_values',[]))==days:return pd.read_parquet(cache),info
    base=pd.read_parquet(cache) if cache.exists() else old
    module=producer('playbook');from market import Market
    started=time.monotonic();market=Market('replay');records=[]
    mode=next(m for m in module.MODES if m['pattern_id']==ICE)
    for day in sorted(days):
        t=market._dates.get(day)
        if t is None:continue
        known=np.ones(len(market.symbols),bool)
        for c in ('open','high','low','close','volume'):
            v=market.data[c][t];known&=np.isfinite(v)&(v>0)
        up=abs(market.data['close'][t]-market.data['upper'][t])<=abs(market.data['factor'][t])*.0051
        selected=known&np.isin(market._band[t],(10,20))&up&(market._height[t]==1)
        for j in np.flatnonzero(selected):
            records.append(dict(day=day,symbol=market.symbols[j],pattern_id=ICE,sleeve='short',triggered=True,usable=False,
                env_cell=None,max_open_gap=.03,stop_loss_pct=None,take_profit_pct=None,max_holding_sessions=5,
                exit_rules=json.dumps(mode['exit_rules'],ensure_ascii=False),card_id=None,industry=None,
                band=int(market._band[t,j]),instrument_kind='stock',source_observed_at=None))
    triggers=pd.DataFrame(records)
    old_keys=set(zip(base.day,base.symbol))
    missing=triggers.loc[[k not in old_keys for k in zip(triggers.day,triggers.symbol)]]
    new=module.evaluate_trades(missing,market,{},end=END) if len(missing) else old.iloc[:0]
    pool=pd.concat([base,new],ignore_index=True)
    pool.to_parquet(cache,index=False)
    info=dict(repair_days=len(days),repair_day_values=sorted(days),universal_triggers=len(triggers),reused_outcomes=len(base),
        new_outcomes=len(new),elapsed_seconds=round(time.monotonic()-started,1))
    (out/'ice-inputs.json').write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(dict(stage='ice_pool',**{k:v for k,v in info.items() if k!='repair_day_values'})),flush=True)
    return pool,info


def quarter_frames(windows,labels,source,ice):
    other=source.loc[source.pattern_id.ne(ICE)]
    for w in windows:
        f=labels[w['fold']]
        prior=f.emotion.shift(1)
        repair=set(f.index[f.emotion.eq('修复')&prior.eq('冰点')])
        chosen=ice.loc[ice.day.isin(repair)]
        frame=pd.concat([other,chosen],ignore_index=True)
        frame=frame.loc[frame.entry_day.ge(w['train_start'])&frame.entry_day.le(w['test_end'])].copy()
        frame['env_cell']=frame.day.map(f.cell)
        frame=normalized(frame.loc[frame.env_cell.notna()])
        yield w,frame


def aggregate_scores(test,windows,defs):
    quarters=[w['fold'] for w in windows];rows=[]
    for scope,f in [('all_triggers_diagnostic',test),('qualified_at_quarter_start',test.loc[test.train_usable])]:
        for key,g in f.groupby(GROUP,dropna=False):
            mode=defs[key[0]];m=metrics(g,quarters,50 if mode['sleeve']=='short' else 20)
            rows.append(dict(scope=scope,**dict(zip(GROUP,key)),sleeve=mode['sleeve'],**m,
                usable=bool(scope=='qualified_at_quarter_start' and m['passes_numeric'] and key[2]!='index_proxy')))
    return pd.DataFrame(rows)


def quarterly_scores(test,windows,defs):
    rows=[]
    for scope,f in [('all_triggers_diagnostic',test),('qualified_at_quarter_start',test.loc[test.train_usable])]:
        for w in windows:
            for key,g in f.loc[f.fold.eq(w['fold'])].groupby(GROUP,dropna=False):
                mode=defs[key[0]];m=metrics(g,[w['fold']],50 if mode['sleeve']=='short' else 20)
                rows.append(dict(scope=scope,fold=w['fold'],complete_quarter=w['complete_quarter'],**dict(zip(GROUP,key)),**m))
    return pd.DataFrame(rows)


def pattern_scores(test,scores,windows,defs):
    rows=[];quarters=[w['fold'] for w in windows]
    for pid,mode in defs.items():
        f=test.loc[test.pattern_id.eq(pid)];selected=f.loc[f.train_usable]
        m=metrics(selected,quarters,50 if mode['sleeve']=='short' else 20)
        raw=metrics(f,quarters,50 if mode['sleeve']=='short' else 20)
        usable=int((scores.pattern_id.eq(pid)&scores.usable).sum()) if len(scores) else 0
        reason='allocation_account_metric_not_single_trade' if mode['sleeve']=='core' else 'historical_cards_absent' if mode['sleeve']=='medium' else 'quarter_frozen_qualification'
        rows.append(dict(pattern_id=pid,name=mode['name'],sleeve=mode['sleeve'],**m,raw_n=raw['n'],raw_mean_net=raw['mean_net'],
            raw_trimmed_mean=raw['trimmed_mean'],raw_positive_quarters=raw['positive_quarters'],usable_cells=usable,
            account_allowed=False if mode['sleeve']=='medium' else bool(usable),coverage_reason=reason))
    return pd.DataFrame(rows)


def usable_table(test,windows,defs):
    """Explicit mode/cell/band table; account actions retain an ungraded status."""
    rows=[];quarters=[w['fold'] for w in windows]
    cells=['|'.join(c) for c in product(('冰点','修复','发酵/高潮','退潮'),('线上','线下'),('有主线','无主线'))]
    pools={key:g for key,g in test.loc[test.train_usable].groupby(GROUP,dropna=False)}
    for pid,mode in defs.items():
        kinds=[('stock',10),('stock',20)] if mode['sleeve']=='short' else [('etf',0),('index_proxy',0)] if mode['sleeve']=='medium' else [('allocation_account',0)]
        for cell,(kind,band) in product(cells,kinds):
            key=pid,cell,kind,band;g=pools.get(key,test.iloc[:0])
            m=metrics(g,quarters,50 if mode['sleeve']=='short' else 20)
            reason='account_metric_required' if mode['sleeve']=='core' else 'index_proxy_not_executable' if kind=='index_proxy' else 'no_quarter_start_qualified_samples' if m['n']==0 else 'rolling_numeric_gates'
            rows.append(dict(zip(GROUP,key),sleeve=mode['sleeve'],**m,
                usable=None if mode['sleeve']=='core' else bool(m['passes_numeric'] and kind!='index_proxy'),
                qualification_status=reason,requires_grade_for_short_entry=mode['sleeve']=='short'))
    return pd.DataFrame(rows)


def attach_regimes(out,path):
    """Read the official producer's day-keyed table; never move to exit day."""
    out=Path(out);path=Path(path) if path else HERE/'env/policy/by_day.parquet'
    policy=pd.read_parquet(path) if path.suffix=='.parquet' else pd.read_csv(path,dtype=str)
    for c in ('day','regime_id','regime_name','regime_event_ids'):
        if c not in policy:raise ValueError('Official regime input missing '+c)
    fields=[c for c in policy if c!='day']
    test=pd.read_parquet(out/'test-trades.parquet')
    f=test.drop(columns=fields,errors='ignore').merge(policy,on='day',how='left',validate='many_to_one')
    if f.regime_id.isna().any():raise ValueError('Official regime table does not cover every test signal day')
    events=pd.read_csv(path.parent/'events.csv',dtype=str).set_index('event_id')
    def urls(raw):
        result=set()
        for event_id in json.loads(raw):
            if event_id in events.index:result.update(json.loads(events.loc[event_id,'source_urls']))
        return ';'.join(sorted(result))
    f['regime_source_urls']=f.regime_event_ids.map(urls)
    rows=[]
    for scope,part in [('all_triggers_diagnostic',f),('qualified_at_quarter_start',f.loc[f.train_usable])]:
        for key,g in part.groupby(['regime_id']+GROUP,dropna=False):
            resolved=g.loc[g.status.eq('resolved')&g.net_return.notna()];v=resolved.net_return.to_numpy(float)
            trim=np.sort(v)[:max(0,len(v)-math.ceil(len(v)*.05))]
            rows.append(dict(scope=scope,regime_id=key[0],**dict(zip(GROUP,key[1:])),n=len(v),
                regime_name=g.regime_name.iloc[0],regime_start_day=g.regime_start_day.iloc[0],
                mean_net=float(v.mean()) if len(v) else None,trimmed_mean=float(trim.mean()) if len(trim) else None,
                source_urls=';'.join(sorted(set(';'.join(g.regime_source_urls).split(';'))))))
    pd.DataFrame(rows).to_csv(out/'regime-scores.csv',index=False,encoding='utf-8-sig')
    f.to_parquet(out/'test-trades.parquet',index=False)
    labels=pd.read_parquet(out/'labels.parquet').drop(columns=fields,errors='ignore')
    labels=labels.merge(policy,on='day',how='left',validate='many_to_one')
    if labels.regime_id.isna().any():raise ValueError('Official regime table does not cover training/test environment days')
    labels.to_parquet(out/'labels.parquet',index=False)
    run=json.loads((out/'run.json').read_text('utf8'));run['regime_status']='official_source_joined';run['regime_source']=str(path.resolve())
    run['test_regimes']=int(f.regime_id.nunique());run['policy_catalog_version']=policy.policy_catalog_version.iloc[-1]
    (out/'run.json').write_text(json.dumps(run,ensure_ascii=False,indent=2),encoding='utf8')
    write_report(out)


def write_report(out):
    run=json.loads((out/'run.json').read_text('utf8'));p=pd.read_csv(out/'patterns.csv')
    usable=int(p.usable_cells.sum());selected=int(p.loc[p.sleeve.ne('core'),'n'].sum())
    lines=['# #29-5 日线招式滚动考试首版','',f"七个单笔型招式滚动考试得到{usable}个可用格，季初资格后完成{selected}笔；两个底仓配置动作保留账户型评估缺口。",'',
        '| 招式 | 季初资格后完成笔数 | 合并均值 | 去最好5%后 | 正季度/12 | 可用格 |',
        '| --- | ---: | ---: | ---: | ---: | ---: |']
    def pct(v):return f'{v:.2%}' if pd.notna(v) else '—'
    for r in p.itertuples():
        if r.sleeve=='core':lines.append(f'| {r.name} | — | — | — | — | 待账户滚动 |')
        else:lines.append(f'| {r.name} | {r.n} | {pct(r.mean_net)} | {pct(r.trimmed_mean)} | {r.positive_quarters}/12 | {r.usable_cells} |')
    lines+=['','全量触发诊断（合并环境与价格带，只帮助解释差异，不授予可用资格）：','',
        '| 招式 | 完成笔数 | 净收益均值 | 去最好5%后 | 正季度/12 |',
        '| --- | ---: | ---: | ---: | ---: |']
    for r in p.loc[p.sleeve.ne('core')].itertuples():
        lines.append(f'| {r.name} | {r.raw_n} | {pct(r.raw_mean_net)} | {pct(r.raw_trimmed_mean)} | {r.raw_positive_quarters}/12 |')
    lines+=['',
        '2024Q1起，每季只用此前三个日历年的训练窗；按入场日分训练/考试季，已结束交易的退出日须早于考试季起点。上季末信号若下季才入场，采用下季季初冻结资格；制度期仍按信号日连接。每季资格整季固定，本季完成标签不更新本季资格。固定招式参数沿用现九个YAML，没有搜索；情绪20/80分位只在本季训练窗重新估计。冰点修复因触发依赖情绪标签，按新阈值重建触发；其他招式既有价格路径结果复用，再按该季阈值分环境。', '',
        '训练资格和合并考试均使用：单笔扣费净收益均值>0、去掉最好5%后均值≥0、短线≥50/中线≥20、正季度占全部季度≥60%。没有成交的季度不算正；另列有成交季度占比供理解。合并净收益沿既有单招式均值口径，不把重叠样本连乘成账户收益。考试为11个完整季度加2026Q4截至10月的部分季度，主门槛按12窗统计，部分季在folds.csv标出。', '',
        '原1513日账户路径保持留存，本报告没有重跑该账户。两个底仓配置是账户型动作，既有单笔成绩没有独立标签，表内空值不是亏损或考试失败；其季度账户归因需另行定义。历史没有主线卡，中线账户继续空仓，指数代理不变成可交易ETF。', '',
        f"首窗市场覆盖：{run['first_window_coverage']}。个别ETF上市不足三年依实际历史保留，不补上市前价格。", '',
        '训练/考试标签均由历史数据事后重建，方法定义与资料实际形成于本次研究，属于历史规则检验；从后段J材料提炼的方法不称为纯前向。已有九招是日线次日开盘口径。', '',
        '制度期：'+(f"已按生产者的逐信号日制度表连接，测试样本覆盖{run['test_regimes']}个制度期，见regime-scores.csv；制度标签只作分段描述，不参与本次参数选择。" if run['regime_status']=='official_source_joined' else '等待官方制度期生产者交付；未自行采集或猜补。'),'',
        '指令#29-5受阻：盘中成交数据和J经验库可执行规则卡尚未交付，不能把日线结果冒充盘中或J经验招式成绩；日线首版和已接入的制度分段已经完成。后续仍复用同一季度训练/成熟标签入口。', '',
        '后续输入沿现exam_trades字段：day为信号日，exit_day为实际标签成熟日，net_return含该打法规定的费用和滑点；参数和方法卡保留真实形成时点。盘中招式还须注明环境信息的可得时点，不能用当天收盘格子解释上午入场；收到实际数据后再接适配，不预造记录。']
    if run.get('quarter_boundary_correction'):
        lines+=['','季度边界修正：2025-03-31冰点修复信号在2025-04-01入场，使用2025Q2冻结资格后不放行；早期按信号季计入的15笔收益不作为正式滚动结论。']
    (out/'结果.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def run(out=OUT,rescore=False):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'test-trades.parquet').exists() and not rescore:raise ValueError('Rolling outcomes already exist; reuse them for regime joins')
    started=time.monotonic();windows=folds();defs=definitions()
    env=pd.read_parquet(WORK/'tournament/env_features.parquet').sort_values('date')
    industry=pd.read_parquet(HERE/'env/industry_daily.parquet');bars=pd.read_parquet(LOCAL/'bars.parquet')
    source=pd.read_parquet(BOOK/'exam_trades.parquet');labels=build_labels(env,industry,bars,windows,out)
    ice,ice_info=ice_pool(labels,source,out)
    groups={}
    cells=['|'.join(c) for c in product(('冰点','修复','发酵/高潮','退潮'),('线上','线下'),('有主线','无主线'))]
    for r in normalized(source).drop_duplicates(['pattern_id','instrument_kind','band_key','sleeve']).to_dict('records'):
        for cell in cells:
            groups[r['pattern_id'],cell,r['instrument_kind'],r['band_key']]=r['sleeve']
    tests=[];training=[]
    for w,frame in quarter_frames(windows,labels,source,ice):
        grade=training_scores(frame,w,groups);training.append(grade)
        lookup=grade.set_index(GROUP).train_usable.to_dict()
        test=frame.loc[frame.entry_day.ge(w['test_start'])&frame.entry_day.le(w['test_end'])].copy()
        test['train_usable']=[bool(lookup.get(tuple(r),False)) for r in test[GROUP].itertuples(index=False,name=None)]
        test['fold']=w['fold'];test['account_eligible']=test.train_usable&test.sleeve.eq('short')
        tests.append(test)
        print(json.dumps(dict(fold=w['fold'],train_usable=int(grade.train_usable.sum()),test_triggers=len(test),
            test_qualified=int(test.train_usable.sum()),elapsed_seconds=round(time.monotonic()-started,1))),flush=True)
    train=pd.concat(training,ignore_index=True);test=pd.concat(tests,ignore_index=True)
    if (train.last_training_exit.fillna('')>=train.fold.map({w['fold']:w['test_start'] for w in windows})).any():
        raise ValueError('Training label crosses a quarter boundary')
    train.to_csv(out/'training-scores.csv.gz',index=False);test.to_parquet(out/'test-trades.parquet',index=False)
    scores=aggregate_scores(test,windows,defs);scores.to_csv(out/'rolling-scores.csv',index=False,encoding='utf-8-sig')
    quarterly_scores(test,windows,defs).to_csv(out/'quarter-scores.csv.gz',index=False)
    pattern_scores(test,scores,windows,defs).to_csv(out/'patterns.csv',index=False,encoding='utf-8-sig')
    usable_table(test,windows,defs).to_csv(out/'usable_cells.csv',index=False,encoding='utf-8-sig')
    (out/'parameters.json').write_text(json.dumps(defs,ensure_ascii=False,indent=2),encoding='utf8')
    coverage=pd.read_csv(out/'folds.csv').iloc[0]
    metadata=dict(active_instruction='#29-5',status='daily_first_pass_awaiting_intraday_and_J_rule_inputs',
        created_at=datetime.now().astimezone().isoformat(),folds=len(windows),complete_quarters=sum(w['complete_quarter'] for w in windows),
        first_window_coverage=f"{coverage.train_start}至{coverage.train_end}，{coverage.training_market_sessions}个市场日，缺{coverage.missing_environment_sessions}个环境日",
        fixed_parameters_not_searched=True,ice=ice_info,regime_status='awaiting_official_producer',
        elapsed_seconds=round(time.monotonic()-started,1))
    (out/'run.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf8')
    write_report(out)
    p=pd.read_csv(out/'patterns.csv')
    print(json.dumps(dict(stage='complete',usable_cells=int(p.usable_cells.sum()),qualified_resolved=int(p.n.sum()))),flush=True)


def self_test():
    import unittest
    class Causality(unittest.TestCase):
        def test_future_environment_cannot_change_fit(self):
            w=folds()[0];f=pd.DataFrame(dict(date=['2021-01-04','2023-12-29','2024-01-02'],**{c:[1.,2.,1e9] for c in FEATURES}))
            first=fit_environment(f,w);f.loc[2,list(FEATURES)]=-1e12
            self.assertEqual(first,fit_environment(f,w))
        def test_current_quarter_label_does_not_change_training(self):
            w=folds()[0];r=dict(day='2023-01-01',entry_day='2023-01-02',exit_day='2023-01-03',pattern_id='P',env_cell='E',instrument_kind='stock',band_key=10,
                status='resolved',net_return=.01,sleeve='short')
            base=pd.DataFrame([r]*49);later=pd.concat([base,pd.DataFrame([dict(r,exit_day='2024-01-02')])],ignore_index=True)
            groups={('P','E','stock',10):'short'}
            a=training_scores(base,w,groups);b=training_scores(later,w,groups)
            pd.testing.assert_frame_equal(a,b);self.assertEqual(int(a.n.iloc[0]),49)
        def test_no_trade_quarters_are_not_positive(self):
            f=pd.DataFrame([dict(day='2024-01-02',entry_day='2024-01-03',status='resolved',net_return=.1)])
            m=metrics(f,['2024Q1','2024Q2','2024Q3','2024Q4'],1)
            self.assertEqual(m['positive_quarter_share'],.25);self.assertFalse(m['passes_numeric'])
            self.assertEqual(sum(w['complete_quarter'] for w in folds()),11)
        def test_training_first_repair_keeps_previous_session_seed(self):
            w=folds()[0]
            labels=pd.DataFrame(dict(day=['2020-12-31','2021-01-04'],emotion=['冰点','修复'],cell=['E','E'])).set_index('day')
            ice=pd.DataFrame([dict(day='2021-01-04',entry_day='2021-01-05',pattern_id=ICE,band=10,sleeve='short',env_cell='old')])
            _,f=next(quarter_frames([w],{w['fold']:labels},ice,ice))
            self.assertEqual(f.day.tolist(),['2021-01-04'])
        def test_next_quarter_entry_uses_next_quarter_policy(self):
            w=folds()[0]
            f=pd.DataFrame([dict(day='2025-03-31',entry_day='2025-04-01',status='resolved',net_return=.1)])
            m=metrics(f,['2025Q1','2025Q2'],1)
            self.assertEqual(m['active_quarters'],1)
            self.assertEqual(metrics(f,['2025Q1'],1)['positive_quarters'],0)
            self.assertEqual(metrics(f,['2025Q2'],1)['positive_quarters'],1)
            labels=pd.DataFrame(dict(day=['2025-03-31'],emotion=['修复'],cell=['E'])).set_index('day')
            row=pd.DataFrame([dict(day='2025-03-31',entry_day='2025-04-01',pattern_id='P',band=10,sleeve='short',env_cell='old')])
            q1=folds()[4];q2=folds()[5]
            a=list(quarter_frames([q1,q2],{q1['fold']:labels,q2['fold']:labels},row,row.iloc[:0]))
            self.assertTrue(a[0][1].entry_day.le(q1['test_end']).all())
            self.assertEqual(a[1][1].entry_day.tolist(),['2025-04-01'])
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(Causality))
    if not result.wasSuccessful():raise SystemExit(1)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['run','rescore','regimes','self-test'])
    parser.add_argument('--out',type=Path,default=OUT);parser.add_argument('--path',type=Path)
    args=parser.parse_args()
    if args.command in ('run','rescore'):run(args.out,rescore=args.command=='rescore')
    elif args.command=='regimes':attach_regimes(args.out,args.path)
    else:self_test()
