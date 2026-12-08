"""#23-2 fixed-development 16 cells; actual dated issuer industries, no core writes."""
from pathlib import Path
from bisect import bisect_right
from datetime import datetime
import json,sys
import numpy as np
import pandas as pd

LOCAL=Path(__file__).resolve().parent;HERE=LOCAL.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(LOCAL))
from market import Market,_limits,_active
from inputs import TZ,save
from policy import attach_regimes

OUTPUT=HERE.parent/'trader/env'
COLUMNS=('up_count','down_count','max_height','yesterday_limit_mean_return')
EMOTIONS=('冰点','修复','发酵/高潮','退潮')


def fit_thresholds(env):
    train=env.loc[env.date.between('2020-08-03','2023-12-31')]
    return dict(version='emotion20-80-v1',development_start='2020-08-03',development_end='2023-12-31',n=len(train),
        thresholds={c:dict(low=float(train[c].quantile(.2)),high=float(train[c].quantile(.8))) for c in COLUMNS},
        policy='3 poor votes=cold; 3 good votes=heat; otherwise nondecreasing good-minus-poor score=repair, falling=retreat',
        mainline='same dated CSRC industry top3 limit-ups for >=3 consecutive sessions; turnover share rises on each of these 3 sessions')


def emotion_labels(env,fit,previous_score=None):
    result=[];previous=previous_score
    for row in env.to_dict('records'):
        if any(pd.isna(row.get(c)) for c in COLUMNS):
            result.append(dict(day=row['date'],emotion=None,emotion_score=None,good_votes=None,poor_votes=None));previous=None;continue
        good=poor=0
        for c in COLUMNS:
            low,high=fit['thresholds'][c]['low'],fit['thresholds'][c]['high'];v=row[c]
            if c=='down_count':good+=int(v<=low);poor+=int(v>=high)
            else:good+=int(v>=high);poor+=int(v<=low)
        score=good-poor
        emotion='冰点' if poor>=3 and poor>good else '发酵/高潮' if good>=3 and good>poor else '修复' if previous is None or score>=previous else '退潮'
        result.append(dict(day=row['date'],emotion=emotion,emotion_score=score,good_votes=good,poor_votes=poor));previous=score
    return pd.DataFrame(result)


def industry_history(market,days,seed=None):
    records=[];streak={};shares={};last_day=None
    if seed is not None and len(seed):
        last_day=seed.day.max()
        for industry,g in seed.sort_values('day').groupby('industry'):
            streak[industry]=int(g.iloc[-1].top3_streak);shares[industry]=g.amount_share.tail(2).tolist()
    for n,day in enumerate(days):
        if not market.ready(day):last_day=None;streak={};shares={};continue
        frame=market.frame(day);active=_active(frame);up=_limits(frame)
        frame=frame.loc[active&frame.index.str.startswith(('SH','SZ'))].copy()
        frame['up']=up.reindex(frame.index).astype(int)
        known=frame.amount.notna()&frame.amount.ge(0)
        denominator=float(frame.loc[known,'amount'].sum()) if known.all() else np.nan
        frame=frame.loc[frame.industry.notna()&frame.industry.ne('')]
        g=frame.groupby('industry').agg(limit_up_count=('up','sum'),amount=('amount',lambda x:x.sum(min_count=len(x))))
        ranked=g.reset_index().sort_values(['limit_up_count','industry'],ascending=[False,True])
        top=set(ranked.loc[ranked.limit_up_count.gt(0)].head(3).industry)
        contiguous=last_day is not None and bisect_right(market.calendar,last_day)==bisect_right(market.calendar,day)-1
        if not contiguous:streak={};shares={}
        i=bisect_right(market._industry_days,day)-1
        snapshot=market._industry_days[i] if i>=0 else None
        for industry,row in g.iterrows():
            count=streak.get(industry,0)+1 if industry in top else 0;streak[industry]=count
            share=float(row['amount']/denominator) if denominator>0 and np.isfinite(row['amount']) else np.nan
            prior=shares.get(industry,[])
            rising=len(prior)>=2 and np.isfinite(share) and np.isfinite(prior[-1]) and np.isfinite(prior[-2]) and share>prior[-1]>prior[-2]
            records.append(dict(day=day,industry=industry,industry_snapshot_day=snapshot,limit_up_count=int(row['limit_up_count']),
                amount=float(row['amount']),amount_share=share,top3=industry in top,top3_streak=count,
                share_rising_3=bool(rising),mainline=bool(count>=3 and rising)))
            shares[industry]=(prior+[share])[-2:]
        for industry in set(streak)-set(g.index):streak[industry]=0;shares.pop(industry,None)
        last_day=day
        if n%300==0:print(json.dumps(dict(stage='industries',day=day,rows=len(records))),flush=True)
    return pd.DataFrame(records)


def make_labels(env,industry,bars,fit,previous_score=None):
    result=emotion_labels(env,fit,previous_score)
    hs=bars.loc[bars.symbol.eq('SH000300')].set_index('day').close
    hs=hs.reindex(sorted(set(bars.day)|set(result.day)))
    ma=hs.rolling(60,min_periods=60).mean();above=(hs>=ma).where(hs.notna()&ma.notna()).astype('boolean')
    result['above_ma60']=result.day.map(above)
    main=industry.loc[industry.mainline].groupby('day').industry.agg(list)
    covered=set(industry.day)
    result['mainline']=result.day.map(lambda d:bool(d in main.index) if d in covered else None).astype('boolean')
    result['mainline_industries']=result.day.map(lambda d:json.dumps(main.get(d,[]),ensure_ascii=False))
    source=env.set_index('date').source_observed_at
    result['source_observed_at']=result.day.map(source)
    result['clock_basis']=np.where(result.source_observed_at.notna(),'source_observed_at','replay_close_assumption')
    result['cell']=result.apply(lambda r:f"{r.emotion}|{'线上' if r.above_ma60 else '线下'}|{'有主线' if r.mainline else '无主线'}"
        if r.emotion is not None and pd.notna(r.above_ma60) and pd.notna(r.mainline) else None,axis=1)
    result['threshold_version']=fit['version']
    return attach_regimes(result, sorted(bars.loc[bars.symbol.eq('SH000300') & bars.day.ge('2020-01-01'),'day'].unique()))


def report(labels,industry,local=LOCAL,out=OUTPUT):
    last=labels.iloc[-1];day=last.day
    main=industry.loc[industry.day.eq(day)&industry.mainline]
    bank=pd.read_parquet(local/'bank_features.parquet');bank=bank.loc[bank.day.eq(day)]
    macro=pd.read_parquet(local/'macro_features.parquet');macro=macro.loc[macro.day.eq(day)]
    assets=pd.read_csv(local/'latest_candidates.csv');assets=assets.loc[assets.day.eq(day)]
    trigger=assets.loc[assets.goodprice.fillna(False)|assets.capitulation.fillna(False)]
    lines=[f'# {day} 环境报告','',f'当前格子：**{last.cell}**。情绪票为好 {last.good_votes}、差 {last.poor_votes}；沪深300按含当日收盘的60日均线划档。',
        '',f"制度期：{last.regime_id}（{last.regime_name}，{last.regime_start_day}起）。按已核实生效措施分段，不作为额外参数优化维度。",
        '', '主线：'+('；'.join(f"{r.industry}（连续{r.top3_streak}日涨停数前三，成交额占比{r.amount_share:.2%}）" for r in main.itertuples()) if len(main) else '无行业同时满足连续3日前三、且成交额占比连续上升。'),'',
        '银行/科技：'+(f"银行5日收益减信息技术5日收益为{bank.iloc[0].bank_minus_it_5d:+.2%}，固定档{int(bank.iloc[0].bank_seesaw_bin)}。" if len(bank) and pd.notna(bank.iloc[0].bank_seesaw_bin) else '缺数据。'),'',
        '中线触发：'+('；'.join(f"{r.symbol} {r.name}" for r in trigger.itertuples()) if len(trigger) else '好价格、放量出清暂无触发。' if len(assets) else '当日价格触发表尚未到位，不作无触发判断。'),'',
        '外围：美国10年利率按H.15次一美国工作日16:15 ET的保守发布假定；布油缺历史发布版本，不把观察日当可得日。中美10年差缺值保持空。',
        '', 'J当日大势、李大霄警惕度、靳卫萍指标：本模块未收到可对齐的当日输入，未填成中性或0；由各信息源接入。',
        '', '用途：给交易员判断是否等待中线买点、是否有可参与主线、是否收缩风险。触发不代表招式已通过考试；可用格与仓位由模式成绩单、守则和风控共同约束。',
        '', f'行情日为{day}，本报告生成于{datetime.now(TZ).isoformat()}。历史空source_observed_at仅使用收盘可得假定；已有真实来源时钟原样保留。']
    (out/f'report-{day}.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


def build(out=OUTPUT,local=LOCAL):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    env=pd.read_parquet(HERE/'env_features.parquet').sort_values('date')
    fit_path=out/'thresholds.json'
    fit=json.loads(fit_path.read_text('utf8')) if fit_path.exists() else fit_thresholds(env)
    if not fit_path.exists():save(fit_path,fit)
    market=Market('replay');industry=industry_history(market,env.date.tolist())
    bars=pd.read_parquet(local/'bars.parquet');labels=make_labels(env,industry,bars,fit)
    industry.to_parquet(out/'industry_daily.parquet',index=False);labels.to_parquet(out/'labels.parquet',index=False)
    all_cells=[f"{e}|{trend}|{main}" for e in EMOTIONS for trend in ('线上','线下') for main in ('有主线','无主线')]
    counts=pd.DataFrame(index=pd.Index(all_cells,name='cell'))
    for name,mask in [('development',labels.day.between('2020-08-03','2023-12-31')),
        ('exam',labels.day.between('2024-01-01','2026-10-31')),('all',labels.day.ge('2020-08-03'))]:
        counts[name]=labels.loc[mask].cell.value_counts().reindex(all_cells,fill_value=0)
    counts.to_csv(out/'cell_counts.csv',encoding='utf-8-sig')
    report(labels,industry,local,out)
    print(json.dumps(dict(stage='done',n=len(labels),last=labels.iloc[-1].to_dict(),counts=counts.sum().to_dict()),ensure_ascii=False),flush=True)


def update_day(day,market=None,out=OUTPUT,local=LOCAL):
    """Append one actual closed session; keep existing labels/thresholds intact."""
    env=pd.read_parquet(HERE/'env_features.parquet');current=env.loc[env.date.eq(day)]
    if len(current)!=1 or pd.isna(current.iloc[0].source_observed_at):return dict(status='core_environment_not_ready',day=day)
    market=market or Market('forward')
    if not market.ready(day):return dict(status='core_closed_stocks_not_ready',day=day)
    labels=pd.read_parquet(out/'labels.parquet');industry=pd.read_parquet(out/'industry_daily.parquet')
    if day in set(labels.day):return dict(status='existing_day_reused',day=day)
    if day<labels.day.max():raise ValueError('this entry only appends new closed sessions')
    before=industry.loc[industry.day.lt(day)];recent=sorted(before.day.unique())[-2:]
    fresh=industry_history(market,[day],before.loc[before.day.isin(recent)])
    bars=pd.read_parquet(local/'bars.parquet');fit=json.loads((out/'thresholds.json').read_text('utf8'))
    if not (bars.day.eq(day)&bars.symbol.eq('SH000300')).any():return dict(status='current_HS300_bar_missing',day=day)
    new=make_labels(current,fresh,bars,fit,labels.iloc[-1].emotion_score)
    labels=pd.concat([labels,new],ignore_index=True);industry=pd.concat([industry,fresh],ignore_index=True)
    for name,frame in [('labels',labels),('industry_daily',industry)]:
        temp=out/(name+'.tmp.parquet');frame.to_parquet(temp,index=False);temp.replace(out/(name+'.parquet'))
    report(labels,industry,local,out)
    return dict(status='ok',day=day,cell=new.iloc[0].cell,source_observed_at=new.iloc[0].source_observed_at)


if __name__=='__main__':build()
