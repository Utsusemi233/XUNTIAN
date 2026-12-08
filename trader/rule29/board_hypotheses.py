"""v31 supplement 1: training-only, timestamped board-event hypotheses."""
from collections import Counter,OrderedDict,defaultdict
from datetime import datetime
from pathlib import Path
import argparse
import json
import pickle
import re
import subprocess
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import prepare as original_bundle,Minutes,TZ
from feedback import source_floor_event
from entry_training_audit import TRAIN
from observation import atomic_json,clean
from tag_sources import history_packet
from kpl_exam import tag_tokens
from trader.data.sources.tushare_channel.packages import read_dragon_history

OUT=HERE/'daily_exam_v2/board-classes-v2/hypotheses-training'
HYPOTHESES=HERE.parent/'带教/板的分类表.md'
FEATURES={
 'signal_minute':'信号距开盘交易分钟','open_minutes':'本次开板观察分钟','open_depth':'本次开板相对涨停最低回撤',
 'open_count':'截至信号已观察开板次数','total_open_minutes':'累计开板观察分钟','turnover_pct':'累计量/前日已披露流通股本(%)',
 'same_clock_volume_ratio5':'累计量/前5日同刻均量','amount_to_prior5_mean':'累计额/前5日全天均额',
 'prior_height':'前收盘连板数','attempted_height':'当前尝试板数','relative_high20':'相对前20日完整高点',
 'prior_theme_state':'前收盘主线代理状态','prior_theme_rank':'前收盘题材成交额排名','prior_core':'前收盘核心身份',
 'height_gap_to_prior_core':'与前收盘核心的高度差','prior5_turnover_pct':'前5日量/前日已披露股本(%)',
 'prior_floor_opened':'前日可证实触地后离开','distance_prior_high':'信号相对昨日最高价','distance_prior_close':'信号相对昨收',
 'prior_lhb_inst':'前日买榜有机构专用显示名','prior_lhb_max_buy_share':'前日单原因最大买席占比',
 'prior5_lhb_named_repeat':'前5日非泛称买席同名最大重复次数'}
MAP={1:['signal_minute','open_minutes'],2:['open_depth'],3:['open_count','total_open_minutes'],
 4:['prior_theme_state','prior_theme_rank'],5:[],6:['prior_core'],7:['turnover_pct'],8:['same_clock_volume_ratio5'],
 9:['relative_high20','turnover_pct'],10:['prior_height','attempted_height','height_gap_to_prior_core'],11:[],12:[],13:[],14:[],
 15:['prior5_turnover_pct','prior_floor_opened'],16:['prior_floor_opened','prior_height','distance_prior_high','distance_prior_close'],
 17:['prior_lhb_inst','prior_lhb_max_buy_share','prior5_lhb_named_repeat'],18:['prior_height','prior_theme_state','prior_theme_rank']}


def trading_minute(stamp):
    minute=stamp.hour*60+stamp.minute
    return minute-570 if minute<=690 else minute-780+120


def sampled_events(frame,upper):
    """A reseal needs ordered completed closes; every event uses its prefix."""
    f=frame.loc[frame.input_valid&frame.volume_native.gt(0)].sort_values('timestamp')
    ever=False;sealed=False;opened=None;depth=0.;opens=0;elapsed_open=0.;turnover_seen=False
    total_v=total_a=0.;prefix_low=np.inf;prefix_high=-np.inf;traded_below=False;rows=[]
    for r in f.itertuples():
        at=r.timestamp;minute=trading_minute(at);low=float(r.low);high=float(r.high)
        shares=float(r.volume_shares);amount=float(getattr(r,'amount_yuan',np.nan))
        total_v+=shares
        total_a=total_a+amount if np.isfinite(amount) and np.isfinite(total_a) else np.nan
        prefix_low=min(prefix_low,low);prefix_high=max(prefix_high,high)
        traded_below=traded_below or low<=upper-.01+1e-7
        on=abs(float(r.close)-upper)<=.0051
        if not on:
            if sealed:opened=minute;depth=0.;opens+=1;sealed=False
            if opened is not None:depth=min(depth,low/upper-1)
            continue
        if opened is not None:depth=min(depth,low/upper-1)
        reseal=ever and not sealed and opened is not None
        first_turnover=traded_below and not turnover_seen
        if reseal or first_turnover:
            duration=minute-opened if reseal else 0.
            vwap=total_a/total_v if total_v>0 else np.nan
            unit_ok=bool(np.isfinite(vwap) and prefix_low*.98<=vwap<=prefix_high*1.02)
            rows.append(dict(known_at=at.isoformat(),signal_minute=minute,reseal=bool(reseal),first_turnover=bool(first_turnover),
                open_minutes=duration if reseal else np.nan,open_depth=depth if reseal else np.nan,
                open_count=opens,total_open_minutes=elapsed_open+duration,
                cumulative_shares=total_v if unit_ok else np.nan,cumulative_amount=total_a,
                quantity_unit_supported=unit_ok,signal_raw=upper))
            if first_turnover:turnover_seen=True
        if reseal:elapsed_open+=minute-opened
        opened=None;depth=0.;ever=True;sealed=True
    return rows


def forward_returns(close,factor,t,j,reference):
    # The caller physically slices these arrays at 2023-12-29.
    return {f'forward_{h}':float(close[t+h,j]/(reference*factor[t,j])-1)
            if t+h<len(close) and np.isfinite(close[t+h,j]) and close[t+h,j]>0 else np.nan for h in (1,3,5)}


def source_tables(days,symbols):
    base=HERE.parent/'data/sources/tushare_channel/packages';names={s:j for j,s in enumerate(symbols)}
    caps=[]
    for api,field in [('limit_list_d','float_mv'),('top_list','float_values')]:
        f=pd.read_parquet(base/api/'data.parquet',columns=['trade_date','ts_code','close',field],filters=[('trade_date','<=','20231231')])
        f=f.rename(columns={field:'float_value'});caps.append(f)
    c=pd.concat(caps).dropna().drop_duplicates();c=c.loc[c.close.gt(0)&c.float_value.gt(0)]
    c['shares']=c.float_value/c.close
    grouped=c.groupby(['trade_date','ts_code']).shares.agg(['min','max','first'])
    valid=grouped.loc[(grouped['max']/grouped['min']-1).abs().lt(1e-6)]
    cap={(str(d)[:4]+'-'+str(d)[4:6]+'-'+str(d)[6:8],str(s)[-2:]+str(s)[:6]):float(v)
         for (d,s),v in valid['first'].items()}
    seats,meta=read_dragon_history('top_inst','2024-01-01T09:15:00+08:00',start_day='2020-01-01')
    buy=seats.loc[seats.side.astype(str).eq('0')].copy();seatstats={};named={}
    for (d,s),g in buy.groupby(['trade_date','ts_code'],sort=False):
        key=(str(d)[:4]+'-'+str(d)[4:6]+'-'+str(d)[6:8],str(s)[-2:]+str(s)[:6])
        ratios=[]
        for _,part in g.groupby('reason',dropna=False):
            if part._amounts_consistent.all() and part.buy.notna().all() and part.buy.sum()>0:
                ratios.append(float(part.buy.max()/part.buy.sum()))
        seatstats[key]=dict(prior_lhb_inst=float(g.exalter.eq('机构专用').any()),prior_lhb_max_buy_share=max(ratios) if ratios else np.nan)
        named[key]=set(x for x in g.exalter.dropna().astype(str) if x!='机构专用')
    seat_days={str(d)[:4]+'-'+str(d)[4:6]+'-'+str(d)[6:8] for d in seats.trade_date.unique()}
    return cap,seatstats,named,seat_days


def build_context():
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/'context.pkl').exists():return
    b=original_bundle(frozen_diagnosis=True);n=sum(d<=TRAIN[1] for d in b['days'])
    ctx=dict(days=b['days'][:n],symbols=b['symbols'],topics=b['topics'],
        data={k:v[:n].copy() for k,v in b['data'].items()},height=b['height'][:n].copy(),
        theme_state=b['revision_state'][0,:n].copy(),theme_rank=b['short_theme_rank'][:n].copy(),
        theme_leader=b['short_theme_leader'][:n].copy())
    original=json.loads((HERE/'daily_exam_v2/account-training-five-types-v1/summary.json').read_text('utf8'))
    ctx['cutoff']=original['source_cutoff']
    with np.load(HERE.parents[1]/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:ctx['volume']=z['volume'][:n].copy()
    packets,_=history_packet(HERE.parents[1],datetime.fromisoformat(ctx['cutoff']),TRAIN[1],tag_tokens)
    ids={s:j for j,s in enumerate(ctx['symbols'])};topics={s:k for k,s in enumerate(ctx['topics'])}
    latest={};known={}
    for t,day in enumerate(ctx['days'][:-1]):
        for code,row in packets.get(day,{}).get('rows',{}).items():latest[code]=(t,row['tags'])
        next_day=ctx['days'][t+1]
        if next_day<TRAIN[0]:continue
        for code,(seen,tags) in latest.items():
            symbol=('SH' if code.startswith(('5','6','9')) else 'BJ' if code.startswith(('4','8')) else 'SZ')+code
            j=ids.get(symbol);ks=[topics[x] for x in tags if x in topics]
            if seen<t-2 or j is None or not ks:continue
            k=min(ks,key=lambda k:(int(ctx['theme_rank'][t,k]),ctx['topics'][k]))
            rank=int(ctx['theme_rank'][t,k]);lead=int(ctx['theme_leader'][t,k])
            known[(next_day,symbol)]=dict(prior_theme_state=float(ctx['theme_state'][t,k]) if rank<32767 else np.nan,
                prior_theme_rank=float(rank) if rank<32767 else np.nan,prior_core=float(lead==j) if lead>=0 else np.nan,
                height_gap_to_prior_core=float(ctx['height'][t,lead]-ctx['height'][t,j]) if lead>=0 else np.nan)
    ctx['known']=known;ctx['caps'],ctx['seats'],ctx['named'],ctx['seat_days']=source_tables(ctx['days'],ctx['symbols'])
    D=ctx['data'];rows=[]
    for t,day in enumerate(ctx['days']):
        if day<TRAIN[0]:continue
        hit=(D['upper'][t]>0)&np.isfinite(D['high'][t])&np.isfinite(D['low'][t])&(D['amount'][t]>0)&(D['close'][t]>0)
        hit&=(D['high'][t]>=D['upper'][t]-D['factor'][t]*.0051)&(D['low'][t]<D['upper'][t]-D['factor'][t]*.0051)
        rows.extend(dict(t=t,j=int(j),day=day,symbol=ctx['symbols'][j]) for j in np.flatnonzero(hit))
    ctx['candidates']=rows
    with (OUT/'context.tmp').open('wb') as stream:pickle.dump(ctx,stream,protocol=pickle.HIGHEST_PROTOCOL)
    (OUT/'context.tmp').replace(OUT/'context.pkl')
    pd.DataFrame(rows).to_csv(OUT/'daily-touch-denominator.csv',index=False,encoding='utf-8-sig')
    hypotheses=[]
    for line in HYPOTHESES.read_text('utf8').splitlines():
        cells=line.strip().strip('|').split('|')
        match=re.match(r'\s*(\d+)\.',cells[0]) if cells else None
        if match:hypotheses.append(dict(id=int(match[1]),description=cells[0].strip(),measure=cells[1].strip(),source=cells[2].strip(),features=MAP[int(match[1])]))
    atomic_json(OUT/'spec.json',dict(training=TRAIN,label_horizons=[1,3,5],source=str(HYPOTHESES),hypotheses=hypotheses,
        source_cutoff=ctx['cutoff'],candidate_stock_days=len(rows),features=FEATURES,
        choice='我选2021—2022学习分界、2023年内对照，因为两段都属于训练期；跨2023年的结果一律未成熟。',
        sampling='首次可观察换手信号及每次三段闭合报价回封；包括后来炸板未封者；事件与股票日分别计数',
        missing='盘口买一、同期强度/核心分时、监管起止、异动公告重算及2021—2023席位追捧原文缺失，不以事后结果补填'))


def scan(worker,workers):
    if (OUT/f'worker-{worker}.json').exists():return
    with (OUT/'context.pkl').open('rb') as stream:b=pickle.load(stream)
    reader=Minutes(b,datetime.fromisoformat(b['cutoff']),date_range=('2020-01-01','2023-12-31'))
    cache=OrderedDict();D=b['data'];rows=[];coverage=[]
    candidates=sorted((r for r in b['candidates'] if (r['j']*3+int(r['day'][:4])-2021)%workers==worker),key=lambda r:(r['j'],r['day']))
    def read(j,t):
        key=(j,t)
        if key not in cache:
            f,score=reader.read(b['symbols'][j],t);meta=dict(reader.audit[-1])
            completeness=source_floor_event(f,b['days'][t],D['lower'][t,j]/D['factor'][t,j])
            cache[key]=(f,meta,completeness)
            while len(cache)>12:cache.popitem(last=False)
            while len(reader.reader.cache)>3:reader.reader.cache.pop(next(iter(reader.reader.cache)))
        return cache[key]
    for index,r in enumerate(candidates):
        j=r['j'];t=r['t'];day=r['day'];symbol=r['symbol'];f,meta,complete=read(j,t)
        complete_path=complete.get('status','').startswith('observed_')
        item=dict(symbol=symbol,day=day,source_status=meta.get('status'),native_rows=len(f),complete_path=complete_path,
            source_path=meta.get('path') or meta.get('fallback_source'),missing_slots=complete.get('missing_regular_label_count'),
            invalid_bars=complete.get('invalid_source_bar_count'),interval_minutes=complete.get('interval_minutes'))
        if f.empty:coverage.append(dict(item,events=0,reseals=0,turnover_signals=0));continue
        upper=D['upper'][t,j]/D['factor'][t,j];events=sampled_events(f,upper)
        item.update(events=len(events),reseals=sum(e['reseal'] for e in events),turnover_signals=sum(e['first_turnover'] for e in events));coverage.append(item)
        if not events:continue
        prev=b['days'][t-1];cap=b['caps'].get((prev,symbol),np.nan)
        prior_frames=[read(j,s) for s in range(max(0,t-5),t)]
        seat=b['seats'].get((prev,symbol),dict(prior_lhb_inst=0. if prev in b['seat_days'] else np.nan,prior_lhb_max_buy_share=np.nan))
        namecounts=Counter(x for s in range(max(0,t-5),t) for x in b['named'].get((b['days'][s],symbol),set()))
        floor_open=np.nan
        pf=prior_frames[-1][0] if prior_frames else pd.DataFrame()
        if len(pf):
            low=D['lower'][t-1,j]/D['factor'][t-1,j]
            known=pf.loc[pf.input_valid&pf.volume_native.gt(0)]
            seen_floor=False;floor_open=0.
            for q in known.itertuples():
                seen_floor=seen_floor or q.low<=low+.0051
                if seen_floor and q.close>low+.0051:floor_open=1.;break
            if not prior_frames[-1][2].get('status','').startswith('observed_'):floor_open=np.nan
        named_repeat=float(max(namecounts.values(),default=0)) if all(b['days'][s] in b['seat_days'] for s in range(t-5,t)) else np.nan
        prior_amount=float(np.mean(D['amount'][max(0,t-5):t,j]))
        move=upper*D['factor'][t,j]/D['close'][t-1,j]-1
        band=f'{round(move*100):d}%' if np.isfinite(move) else 'unknown'
        static=dict(prior_height=float(b['height'][t-1,j]),attempted_height=float(b['height'][t-1,j]+1),
            relative_high20=upper*D['factor'][t,j]/np.nanmax(D['high'][max(0,t-20):t,j])-1,
            prior5_turnover_pct=float(np.sum(b['volume'][max(0,t-5):t,j])/cap*100) if np.isfinite(cap) else np.nan,
            prior_floor_opened=floor_open,distance_prior_high=upper*D['factor'][t,j]/D['high'][t-1,j]-1,
            distance_prior_close=upper*D['factor'][t,j]/D['close'][t-1,j]-1,
            prior5_lhb_named_repeat=named_repeat,**seat,**b['known'].get((day,symbol),{}))
        for number,e in enumerate(events,1):
            previous_vol=[]
            for pf,pm,pc in prior_frames:
                if not pc.get('status','').startswith('observed_'):break
                valid=pf.loc[pf.input_valid&pf.volume_native.gt(0)]
                taken=valid.loc[valid.timestamp.map(trading_minute).le(e['signal_minute'])]
                previous_vol.append(float(taken.volume_shares.sum()))
            denominator=float(np.mean(previous_vol)) if len(previous_vol)==5 else np.nan
            features=dict(e,event_id=f'{symbol}:{day}:{number}',symbol=symbol,day=day,year=day[:4],band=band,complete_path=complete_path,
                interval_minutes=item['interval_minutes'],turnover_pct=e['cumulative_shares']/cap*100 if np.isfinite(cap) else np.nan,
                same_clock_volume_ratio5=e['cumulative_shares']/denominator if denominator>0 else np.nan,
                amount_to_prior5_mean=e['cumulative_amount']/prior_amount if t>=5 and prior_amount>0 else np.nan,
                **static,**forward_returns(D['close'],D['factor'],t,j,upper))
            rows.append(features)
        if (index+1)%500==0:print(json.dumps(dict(worker=worker,stock_days=index+1,total=len(candidates),events=len(rows))),flush=True)
    for name,data in [('events',rows),('coverage',coverage)]:
        path=OUT/f'{name}-{worker}.parquet';pd.DataFrame(data).to_parquet(path.with_suffix('.tmp'),index=False);path.with_suffix('.tmp').replace(path)
    atomic_json(OUT/f'worker-{worker}.json',dict(stock_days=len(coverage),events=len(rows)))


def analyze(workers):
    from sklearn.tree import DecisionTreeClassifier,export_text
    from sklearn.metrics import roc_auc_score
    f=pd.concat([pd.read_parquet(OUT/f'events-{i}.parquet') for i in range(workers)],ignore_index=True)
    coverage=pd.concat([pd.read_parquet(OUT/f'coverage-{i}.parquet') for i in range(workers)],ignore_index=True)
    f.to_parquet(OUT/'events.parquet',index=False);coverage.to_parquet(OUT/'coverage.parquet',index=False)
    spec=json.loads((OUT/'spec.json').read_text('utf8'));group_rows=[];tops=[];trees=[];hypothesis_rows=[]
    questions={'回封承接':f.reseal.eq(True),'有效换手':f.first_turnover.eq(True),'接力后回落预警':pd.Series(True,index=f.index)}
    for question,mask in questions.items():
        g=f.loc[mask&f.complete_path.eq(True)].copy();g['weight']=1/g.groupby(['symbol','day']).event_id.transform('size')
        train=g.loc[g.year.lt('2023')];validation=g.loc[g.year.eq('2023')]
        effects=[];usable=[]
        for feature,label in FEATURES.items():
            if feature not in g:continue
            observed=train[feature].replace([np.inf,-np.inf],np.nan).dropna()
            if len(observed)<100 or observed.nunique()<2:continue
            values=sorted(observed.unique())
            if len(values)<=8:
                bins=None
            else:
                cuts=sorted(set(observed.quantile([.25,.5,.75]).tolist()));bins=[-np.inf,*cuts,np.inf]
            local=[];populations={}
            for period,part in [('2021—2022',train),('2023',validation)]:
                known=part.loc[part[feature].notna()&np.isfinite(part[feature])].copy()
                known['bin']=known[feature].astype(str) if bins is None else pd.cut(known[feature],bins).astype(str)
                populations[period]=known
                for label_bin,subset in known.groupby('bin',observed=True):
                    row=dict(question=question,feature=feature,label=label,period=period,bin=label_bin,
                        events=len(subset),stock_days=len(subset[['symbol','day']].drop_duplicates()))
                    for h in (1,3,5):
                        valid=subset.loc[subset[f'forward_{h}'].notna()];w=valid.weight
                        row[f'n_{h}']=len(valid);row[f'mean_{h}']=float(np.average(valid[f'forward_{h}'],weights=w)) if len(valid) else np.nan
                        row[f'positive_{h}']=float(np.average(valid[f'forward_{h}'].gt(0),weights=w)) if len(valid) else np.nan
                        row[f'stock_days_{h}']=len(valid[['symbol','day']].drop_duplicates())
                    local.append(row);group_rows.append(row)
            learning=[r for r in local if r['period']=='2021—2022' and r['stock_days_3']>=50 and r['n_3']>=50]
            if len(learning)>=2:
                low=min(learning,key=lambda r:r['mean_3']);high=max(learning,key=lambda r:r['mean_3'])
                val={r['bin']:r for r in local if r['period']=='2023'};a=val.get(low['bin']);b=val.get(high['bin'])
                delta=b['mean_3']-a['mean_3'] if a and b else np.nan
                effects.append(dict(question=question,feature=feature,label=label,low_bin=low['bin'],high_bin=high['bin'],
                    train_difference=high['mean_3']-low['mean_3'],validation_difference=delta,
                    train_stock_days=len(populations['2021—2022'].loc[populations['2021—2022'].bin.isin([low['bin'],high['bin']])&populations['2021—2022'].forward_3.notna(),['symbol','day']].drop_duplicates()),
                    validation_stock_days=len(populations['2023'].loc[populations['2023'].bin.isin([low['bin'],high['bin']])&populations['2023'].forward_3.notna(),['symbol','day']].drop_duplicates()) if a and b else 0,
                    direction_supported=bool(a and b and a['stock_days_3']>=50 and b['stock_days_3']>=50 and delta>0)))
            if len(observed)/max(1,len(train))>=.8:usable.append(feature)
        selected=sorted(effects,key=lambda r:-r['train_difference'])[:3];tops.extend(selected)
        if usable:
            a=train.replace([np.inf,-np.inf],np.nan).dropna(subset=[*usable,'forward_3']);v=validation.replace([np.inf,-np.inf],np.nan).dropna(subset=[*usable,'forward_3'])
            if len(a)>=100:
                model=DecisionTreeClassifier(max_depth=3,min_samples_leaf=max(30,int(len(a)*.02)),random_state=31)
                y=a.forward_3.gt(0).astype(int);model.fit(a[usable],y,sample_weight=a.weight)
                predicted=model.predict_proba(v[usable])[:,list(model.classes_).index(1)] if len(v) and 1 in model.classes_ else np.zeros(len(v))
                auc=float(roc_auc_score(v.forward_3.gt(0),predicted,sample_weight=v.weight)) if len(v) and v.forward_3.gt(0).nunique()==2 else None
                (OUT/(question+'-tree.txt')).write_text(export_text(model,feature_names=usable,max_depth=3,decimals=5),encoding='utf8')
                trees.append(dict(question=question,max_depth=model.get_depth(),learning_events=len(a),validation_events=len(v),
                    learning_stock_days=len(a[['symbol','day']].drop_duplicates()),validation_stock_days=len(v[['symbol','day']].drop_duplicates()),
                    validation_auc=auc,importance={key:float(value) for key,value in zip(usable,model.feature_importances_) if value>0}))
        ids=range(1,7) if question=='回封承接' else range(7,13) if question=='有效换手' else range(13,19)
        for h in spec['hypotheses']:
            if h['id'] not in ids:continue
            available={key:int(g[key].notna().sum()) if key in g else 0 for key in h['features']}
            compared=[r for r in effects if r['feature'] in h['features']]
            hypothesis_rows.append(dict(question=question,hypothesis_id=h['id'],description=h['description'],source=h['source'],
                total_events=len(g),available=json.dumps(available,ensure_ascii=False),
                status='可观察部分代理，见分组表' if any(available.values()) else '缺当时来源，未作零值',
                within_training_evidence=('至少一项代理在2023同向；不能证明资金意图' if any(r['direction_supported'] for r in compared)
                    else '已分组代理未获2023足量同向支持' if compared else '无足量可比较特征'),
                feature_comparisons=json.dumps(compared,ensure_ascii=False),
                selected_features=','.join(r['feature'] for r in selected if r['feature'] in h['features'])))
    pd.DataFrame(group_rows).to_csv(OUT/'single-feature-groups.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(tops).to_csv(OUT/'top-features.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(hypothesis_rows).to_csv(OUT/'hypothesis-comparison.csv',index=False,encoding='utf-8-sig')
    band_rows=[]
    for (year,band),part in f.loc[f.complete_path.eq(True)].groupby(['year','band']):
        for kind,part2 in [('回封',part.loc[part.reseal]),('首次换手',part.loc[part.first_turnover])]:
            band_rows.append(dict(year=year,band=band,kind=kind,events=len(part2),stock_days=len(part2[['symbol','day']].drop_duplicates()),
                **{f'mean_{h}':float(part2[f'forward_{h}'].mean()) for h in (1,3,5)}))
    pd.DataFrame(band_rows).to_csv(OUT/'year-band.csv',index=False,encoding='utf-8-sig')
    atomic_json(OUT/'trees.json',trees)
    result=dict(candidate_stock_days=len(coverage),readable_stock_days=int(coverage.native_rows.gt(0).sum()),
        complete_stock_days=int(coverage.complete_path.sum()),events=len(f),reseal_events=int(f.reseal.sum()),
        reseal_stock_days=len(f.loc[f.reseal,['symbol','day']].drop_duplicates()),turnover_stock_days=int(f.first_turnover.sum()),
        source_missing=coverage.source_status.value_counts().to_dict(),trees=trees,top_features=tops,
        hypothesis_count=len(hypothesis_rows),training_end='2023-12-29',exam_outcomes_used=0)
    atomic_json(OUT/'summary.json',result)
    text=['# 回封、换手与接力回落：训练期假设检验','',
        f"本地日线全量枚举{len(coverage):,}个非一字触板股票日；可读原生路径{result['readable_stock_days']:,}，完整路径{result['complete_stock_days']:,}。观察到{result['reseal_events']:,}次分钟收板回封（{result['reseal_stock_days']:,}股票日）及{result['turnover_stock_days']:,}次首次换手收板信号。",'',
        '换手信号包括后来炸板未封者。回封须先封、开、再封的已完成报价，单根分钟线的高低价不补顺序。事件与股票日分列；同股票日多个事件的总权重为1。',
        '', '| 问题 | 特征 | 学习期低组 → 高组 | 学习期D+3差 | 2023差 | 学习/2023股票日数 | 同方向 |',
        '| --- | --- | --- | ---: | ---: | ---: | --- |']
    for r in tops:text.append(f"| {r['question']} | {r['label']} | {r['low_bin']} → {r['high_bin']} | {r['train_difference']:.2%} | {r['validation_difference']:.2%} | {r['train_stock_days']}/{r['validation_stock_days']} | {'是' if r['direction_supported'] else '否'} |")
    text+=['','每个问题按2021—2022的单特征D+3组差选前三，分界只在该段学习，再列2023年内对照。1/3/5日全表见single-feature-groups.csv；这两段都属于训练期，未使用2024年及以后走势。跨出2023年的标签留未成熟。',
        '', '| 问题 | 树深 | 学习/2023事件数 | 2023 AUC |','| --- | ---: | ---: | ---: |']
    for r in trees:text.append(f"| {r['question']} | {r['max_depth']} | {r['learning_events']}/{r['validation_events']} | {r['validation_auc']:.3f} |" if r['validation_auc'] is not None else f"| {r['question']} | {r['max_depth']} | {r['learning_events']}/{r['validation_events']} | 缺 |")
    text+=['','树仅使用学习段可见率≥80%的特征，并在完整特征子集拟合，最多3层；具体节点分界与叶子规则见同名tree.txt。18条C线假设逐项来源、可用数、各代理分界与2023同向证据见hypothesis-comparison.csv；同向要求2023高低两组各至少50个成熟股票日。',
        '', '流通股本只取前一日已经披露的流通市值/收盘价代理；累计量沿既有shares读口，并由截至信号的量价额关系支持。同刻量比使用此前5个完整原生交易日，不以全日量冒充信号时累计量。',
        '', '历史原生板块强度/核心同期分时、买一封单、监管起止、异动重算边界及当年的席位追捧原文缺失，未倒填。前日席位只保留机构专用显示名及算术一致的榜单金额；机构专用不视为同一资金。',
        '', '各年涨跌幅制度与原生粒度另列year-band.csv；信号到昨收的距离也受涨跌幅制度和报价取整影响，不当成独立筹码优势。',
        '', '随后走势为信号价至后续1/3/5日调整价格的反馈，不是板价一定可成交的净策略。“洗盘”“出货”缺少可核资金意图真值；本表检验价格关系，规则交Owner和Claude决定，原分类表不改。']
    (OUT/'结果.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    return result


def run(workers):
    build_context();children=[]
    for worker in range(workers):
        with (OUT/f'worker-{worker}.log').open('ab') as stream:
            children.append(subprocess.Popen([sys.executable,'-u','-I','-B','-X','utf8',str(Path(__file__).resolve()),'scan',
                '--worker',str(worker),'--workers',str(workers)],stdout=stream,stderr=subprocess.STDOUT,cwd=HERE.parents[1]))
    codes=[p.wait() for p in children]
    if any(codes):raise RuntimeError('Hypothesis worker codes: '+str(codes))
    result=analyze(workers);print(json.dumps({k:v for k,v in result.items() if k not in ('trees','top_features','source_missing')},ensure_ascii=False),flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=['prepare','scan','analyze','run']);parser.add_argument('--workers',type=int,default=4);parser.add_argument('--worker',type=int,default=0)
    args=parser.parse_args()
    if args.action=='prepare':build_context()
    elif args.action=='scan':scan(args.worker,args.workers)
    elif args.action=='analyze':print(json.dumps(analyze(args.workers),ensure_ascii=False))
    else:run(args.workers)
