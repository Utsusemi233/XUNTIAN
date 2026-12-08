"""Causal pandas port of TSP market_phase, MIT, fixed commit 9b85efb.

Source: https://github.com/shy3130/tick-stock-panel/blob/
9b85efb9a6734f319c89ba218af1044fe77cc549/backend/app/services/market_phase.py
Copyright (c) 2026 tick-stock-panel contributors; license in third_party/tsp.
Changes: training-only quantiles; never backfill initial EMA with future values;
null promotion is not zero; no synthetic broad-market state/veto is supplied.
"""
import math
import pandas as pd

COMMIT='9b85efb9a6734f319c89ba218af1044fe77cc549'
LABELS=dict(ice='冰点',ignite='启动',rally='主升',climax='高潮',ebb='退潮',repair='修复')
DEFAULTS=dict(CLIMAX_GE2=50,CLIMAX_FIRST_BOARD=220,RALLY_HEIGHT=7,RALLY_GE2=15,RALLY_PROMO=.23,RALLY_PROMO_ALT=.30,RALLY_GE2_ALT=12,RALLY_HEIGHT_ALT=5,EBB_PROMO=.15,EBB_PROMO_STRICT=.13,EBB_SEAL=.57,EBB_RECENT_GE2=12,EBB_RECENT_HEIGHT=6,IGNITE_GE2_DELTA=3,IGNITE_GE2=8,IGNITE_PROMO=.20,IGNITE_HEIGHT_DELTA=1,IGNITE_HEIGHT=5,IGNITE_PROMO_SOFT=.19,ICE_HEIGHT=4,ICE_GE2=6,ICE_FIRST_BOARD=24)


def calibrate(daily):
    train=daily.loc[daily.day.between('2021-01-01','2023-12-31')&daily.height_complete]
    if train.empty:raise ValueError('No 2021–2023 training observations')
    specs=dict(CLIMAX_GE2=('ge2_count',.90,2),CLIMAX_FIRST_BOARD=('first_board',.90,2.5),RALLY_HEIGHT=('max_consecutive',.60,1),RALLY_GE2=('ge2_count',.60,1),RALLY_PROMO=('promo_rate',.60,1),RALLY_PROMO_ALT=('promo_rate',.85,1),RALLY_GE2_ALT=('ge2_count',.50,1),RALLY_HEIGHT_ALT=('max_consecutive',.40,1),EBB_PROMO=('promo_rate',.20,1),EBB_PROMO_STRICT=('promo_rate',.10,1),EBB_SEAL=('seal_rate',.10,1),EBB_RECENT_GE2=('ge2_count',.50,1),EBB_RECENT_HEIGHT=('max_consecutive',.50,1),IGNITE_GE2=('ge2_count',.30,1),IGNITE_PROMO=('promo_rate',.55,1),IGNITE_HEIGHT=('max_consecutive',.40,1),IGNITE_PROMO_SOFT=('promo_rate',.50,1),ICE_HEIGHT=('max_consecutive',.15,1),ICE_GE2=('ge2_count',.10,1),ICE_FIRST_BOARD=('first_board',.10,1))
    thresholds=dict(DEFAULTS);evidence={}
    for name,(field,q,multiplier) in specs.items():
        values=train[field].dropna()
        if values.empty:raise ValueError('Missing training metric: '+field)
        value=float(values.quantile(q))*multiplier
        thresholds[name]=int(math.ceil(value)) if field in ('ge2_count','first_board','max_consecutive') else value
        evidence[name]=dict(field=field,quantile=q,multiplier=multiplier,n=len(values),value=thresholds[name])
    return dict(source_commit=COMMIT,train_start='2021-01-01',train_end='2023-12-31',n=len(train),thresholds=thresholds,quantiles=evidence,fixed_structure=dict(ema_alpha=1/3,confirmation_days=2,promotion_min_pool=10,lookback_sessions=5,height_delta=1,width_delta=3),objective='预先指定的训练分位数，不用2024–2026收益或J标签选阈值')


def causal_ema(values,alpha=1/3):
    result=[];current=None
    for value in values:
        if pd.notna(value):current=float(value) if current is None else current+alpha*(float(value)-current)
        result.append(current)
    return result


def classify(daily,thresholds):
    rows=daily.sort_values('day').reset_index(drop=True).copy();t=thresholds
    fields=['max_consecutive','first_board','ge2_count','promo_rate','seal_rate']
    smooth={f:causal_ema(rows[f].where(rows.height_complete) if f in ('max_consecutive','first_board','ge2_count') else rows[f]) for f in fields};current=None;pending=None;run=0;phases=[];raws=[]
    for i,row in rows.iterrows():
        h,fb,g,pr,sr=[smooth[f][i] for f in fields];gp=smooth['ge2_count'][max(0,i-5)];hp=smooth['max_consecutive'][max(0,i-5)]
        raw=None
        if row['height_complete'] and all(v is not None for v in (h,fb,g,gp,hp)):
            raw='repair'
            if g>=t['CLIMAX_GE2'] or fb>=t['CLIMAX_FIRST_BOARD']:raw='climax'
            elif pr is not None and (h>=t['RALLY_HEIGHT'] and g>=t['RALLY_GE2'] and pr>=t['RALLY_PROMO'] or pr>=t['RALLY_PROMO_ALT'] and g>=t['RALLY_GE2_ALT'] and h>=t['RALLY_HEIGHT_ALT']):raw='rally'
            elif h<=t['ICE_HEIGHT'] and g<=t['ICE_GE2'] and fb<=t['ICE_FIRST_BOARD']:raw='ice'
            elif pr is not None and ((gp>=t['EBB_RECENT_GE2'] or hp>=t['EBB_RECENT_HEIGHT']) and pr<=t['EBB_PROMO'] and g<gp or sr is not None and pr<=t['EBB_PROMO_STRICT'] and sr<=t['EBB_SEAL']):raw='ebb'
            elif pr is not None and (g-gp>=t['IGNITE_GE2_DELTA'] and g>=t['IGNITE_GE2'] and pr>=t['IGNITE_PROMO'] or h-hp>=t['IGNITE_HEIGHT_DELTA'] and h>=t['IGNITE_HEIGHT'] and pr>=t['IGNITE_PROMO_SOFT']):raw='ignite'
        if raw is None:pending=None;run=0;phases.append(None);raws.append(None);continue
        if current is None:current=raw
        elif raw==current:pending=None;run=0
        else:
            run=run+1 if pending==raw else 1;pending=raw
            if run>=2:current=raw;pending=None;run=0
        raws.append(raw);phases.append(current)
    for name,values in smooth.items():rows[name+'_ema']=values
    rows['phase_raw']=raws;rows['phase']=phases;rows['phase_label']=rows.phase.map(LABELS)
    return rows
