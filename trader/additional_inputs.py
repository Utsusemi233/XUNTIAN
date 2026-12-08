"""Appendix-seven second batch: next-exam context, never injected into a running exam."""
from collections import Counter
from datetime import datetime,timedelta
import math
import numpy as np
import pandas as pd

def known_j_cases(path,decision_at,query='',signal_day=None):
    """Project only C's pre-event words; never copy its hindsight seeds/outcomes."""
    import json
    from pathlib import Path
    rows=[]
    for line in Path(path).read_text('utf8').splitlines():
        if not line.strip():continue
        case=json.loads(line)
        if case.get('可用自','9999')>decision_at:continue
        if case.get('日期','9999')>=(signal_day or decision_at[:10]):continue
        quotes=[r for r in case.get('J原话',[]) if r.get('时间','9999')<=decision_at and r.get('原话')]
        if not quotes:continue
        quote=quotes[0];excerpt=quote['原话'][:100]+('…' if len(quote['原话'])>100 else '')
        outcomes=[]
        for series in case.get('后来实际怎么走',{}).get('走势',[]):
            matured={n:r['收盘变化%'] for n,r in series.get('交易日后',{}).items() if r.get('可用自','9999')<=decision_at}
            if matured:outcomes.append([series.get('代码'),matured])
        rows.append(dict(available_at=case['可用自'],dates=[case['日期'],case.get('历史对标','')],quote=excerpt,
            source=case.get('原话来源',str(path))+'#'+quote['消息键'],seed=case.get('检索种子',''),known_outcomes=outcomes))
    terms=('科技','机器人','反核','低吸','分歧','主升','缩量','放量','退潮','高开','修复','震荡')
    rows.sort(key=lambda r:(sum(t in query and t in r['seed'] for t in terms),r['available_at']),reverse=True)
    return rows

def finite(value):
    return float(value) if value is not None and pd.notna(value) and math.isfinite(float(value)) else None

def disclosed_financial(frame,decision_at):
    """Date-only announcements become usable the following midnight."""
    ceiling=decision_at[:10].replace('-','');f=frame.copy()
    if f.empty:return dict(status='缺已公告业绩源')
    f=f[f.ann_date.astype(str).str.fullmatch(r'\d{8}')&f.ann_date.astype(str).lt(ceiling)]
    if f.empty:return dict(status='无截止前已公告一期')
    f=f.sort_values(['end_date','ann_date']);latest=f.iloc[-1];same=f[f.end_date.eq(latest.end_date)&f.ann_date.eq(latest.ann_date)]
    fields=['netprofit_yoy','tr_yoy']
    if any(same[k].dropna().nunique()>1 for k in fields if k in same):return dict(status='同公告日版本矛盾，缺事前版本')
    return dict(period=str(latest.end_date),announced=str(latest.ann_date),netprofit_yoy_pct=finite(latest.get('netprofit_yoy')),
        revenue_yoy_pct=finite(latest.get('tr_yoy')),clock='仅日期公告，次日零点起用；历史修订首发版本未证')

def attributes(bundle,t,symbol,basic,financial,decision_at):
    j=bundle['symbols'].index(symbol);day=bundle['days'][t];data=bundle['data']
    board='科创板' if symbol.startswith('SH68') else '创业板' if symbol.startswith('SZ30') else '北交所' if symbol.startswith('BJ') else '沪主板' if symbol.startswith('SH60') else '深主板'
    lower=(datetime.fromisoformat(day)-timedelta(days=365)).date().isoformat();indices=[i for i,d in enumerate(bundle['days'][:t+1]) if d>lower]
    values=data['close'][indices,j];upper=data['upper'][indices,j];factors=data['factor'][indices,j]
    valid=np.isfinite(values)&np.isfinite(upper)&(values>0)&(upper>0)&(data['amount'][indices,j]>0)
    count=int(((abs(values-upper)<=factors*.0051)&valid).sum())
    code=symbol[2:]+'.'+symbol[:2];q=basic[basic.ts_code.eq(code)&basic.trade_date.astype(str).eq(day.replace('-',''))] if not basic.empty else basic
    row=q.iloc[0] if len(q)==1 else pd.Series(dtype=object)
    return dict(board=board,常规板幅='20cm' if board in ('科创板','创业板') else '30cm' if board=='北交所' else '10cm',
        监管='普通3日偏离±30pp' if board in ('科创板','创业板') else '北交所门槛缺，不能套沪深' if board=='北交所' else '普通3日偏离±20pp；风险警示/特殊状态另核',
        circulating_value_yi=(finite(row.get('circ_mv'))/10000 if finite(row.get('circ_mv')) is not None else None),pe_ttm=finite(row.get('pe_ttm')),
        year_limit_up_closes=count,covered_traded_days=int(valid.sum()),financial=disclosed_financial(financial,decision_at))

def seats(frame,symbol,day,calendar,classifications=None,covered_days=None,as_of=None):
    """Displayed institutional seats are not a single repeatable actor."""
    code=symbol[2:]+'.'+symbol[:2];t=calendar.index(day);days=calendar[max(0,t-4):t+1]
    f=frame[frame.ts_code.eq(code)&frame.trade_date.astype(str).isin([d.replace('-','') for d in days])].copy()
    latest=f[f.trade_date.astype(str).eq(day.replace('-',''))];rows=[]
    coverage=set(covered_days or [str(d)[:4]+'-'+str(d)[4:6]+'-'+str(d)[6:8] for d in frame.trade_date.unique()]);complete=set(days)<=coverage
    for name,g in latest.groupby('exalter',dropna=False):
        name=str(name);mapping=(classifications or {}).get(name)
        clock=mapping.get('available_at',mapping.get('published_at','9999')) if mapping else '9999'
        known=mapping if mapping and clock<=(as_of or day+'T23:59:59+08:00') else None
        category='机构席位显示名' if name=='机构专用' else known['category']+('（报道标签）' if known.get('research_label') else '') if known and known.get('source') else '陆股通通道，账户身份缺' if name in ('沪股通专用','深股通专用') else '游资/量化身份缺'
        lower_bound=int(f[f.exalter.eq(name)].trade_date.nunique()) if name!='机构专用' else None
        repeat=lower_bound if complete else None
        rows.append(dict(seat=name,category=category,previous5_sessions=repeat,
            observed_repeat_lower_bound=lower_bound,side=sorted(set(g.side.astype(str))) if 'side' in g else [],source=known.get('source') if known else None))
    return dict(day=day,rows=rows,status='有前日上榜记录' if rows else '该股前日无已取得上榜记录',
        previous5_coverage_complete=complete,scope='同名席位不是同一资金证明；泛称机构专用不计同一席位重复；不把金额倒置源当净流入')

def analogues(index,feedback,day,*,limit=3):
    """All neighbours and their +5 outcomes must already have matured."""
    f=index[index.day.le(day)].sort_values('day').set_index('day').copy()
    close=f.close;features=pd.DataFrame(index=f.index)
    for n in (1,3,5,20):features['index_return_'+str(n)]=close.pct_change(n,fill_method=None)
    features['above_ma20']=close/close.rolling(20).mean()-1
    features['range20']=f.high.rolling(20).max()/f.low.rolling(20).min()-1
    feedback=feedback.set_index('day') if 'day' in feedback else feedback
    names=['yesterday_limit_premium','first_board_next_premium','strong_ma5_next_return','tail_next_high_amplitude','floor_rebound_t1_price_return','broken_board_rate','multiboard_promotion_rate']
    features=features.join(feedback[[n for n in names if n in feedback]],how='left')
    if day not in features.index:return dict(status='缺当前已收盘形态',rows=[])
    history=features.iloc[:-5];current=features.loc[day];fields=[k for k in features if pd.notna(current[k]) and history[k].notna().sum()>=20]
    if not fields:return dict(status='缺可比事前特征',rows=[])
    scale=history[fields].std().replace(0,np.nan);delta=(history[fields]-current[fields])/scale
    required=min(6,len(fields));scores=(delta**2).mean(axis=1);scores[delta.notna().sum(axis=1)<required]=np.nan
    feedback_fields=[k for k in fields if k in names]
    if not feedback_fields:return dict(status='缺反馈与指数形态的共同可比维度',rows=[])
    scores[delta[feedback_fields].notna().sum(axis=1)<min(3,len(feedback_fields))]=np.nan
    rows=[]
    for other,distance in scores.dropna().nsmallest(limit).items():
        t=f.index.get_loc(other)
        rows.append(dict(day=other,distance=round(float(distance),3),after_pct={str(n):round(float(close.iloc[t+n]/close.iloc[t]-1)*100,2) for n in (1,3,5)}))
    return dict(rows=rows,features=fields,scope='只用当日以前且+5交易日已成熟样本，标准差只拟合这些事前样本；相似不等于重复，J案例库另按原话日期接入')

def analogue_input(result,decision_at,cases=()):
    import json
    payload=dict(列=['历史日','距离','后1/3/5日收益%'],行=[[r['day'],r['distance'],[r['after_pct'][str(n)] for n in (1,3,5)]] for r in result.get('rows',[])],
        口径='反馈+指数形态；仅事前且+5日已成熟，不作必然重复',J案例=[])
    for row in cases:
        if not row.get('available_at') or row['available_at']>decision_at or not row.get('source'):continue
        candidate=[row.get('dates',[]),row.get('quote',''),row['source'],row.get('known_outcomes',[])]
        trial=dict(payload,J案例=payload['J案例']+[candidate])
        if len(json.dumps(trial,ensure_ascii=False,separators=(',',':')).encode('utf8'))<=1000:payload=trial
    if not payload['J案例']:payload['J案例状态']='缺截止前可用的C线原话对标库'
    if len(json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode('utf8'))>1000:raise ValueError('Historical analogue exceeds1KB')
    return payload

def futures_basis(futures,index,day,contracts):
    observed=futures[futures.trade_date.astype(str).eq(day.replace('-',''))&futures.ts_code.str.match(r'IF\d{4}\.CFX')]
    if 'vol' in observed:observed=observed[pd.to_numeric(observed.vol,errors='coerce').gt(0)]
    if set(observed.ts_code)-set(contracts.ts_code):return dict(status='缺同日已成交IF的完整合约定义，不能把远月当近月')
    d=day.replace('-','');active=contracts[contracts.list_date.astype(str).le(d)&contracts.delist_date.astype(str).ge(d)&contracts.ts_code.str.match(r'IF\d{4}\.CFX')].sort_values('delist_date')
    if active.empty:return dict(status='缺已上市未到期IF合约定义')
    contract=active.iloc[0];g=futures[futures.ts_code.eq(contract.ts_code)&futures.trade_date.astype(str).eq(d)]
    idx=index[index.day.eq(day)]
    if len(g)!=1 or len(idx)!=1:return dict(status='缺同日IF/沪深300收盘')
    future=finite(g.iloc[0].get('close'));spot=finite(idx.iloc[0].get('close'))
    if future is None or future<=0 or spot is None or spot<=0:return dict(status='缺有效同日收盘')
    if 'vol' in g and (finite(g.iloc[0]['vol']) is None or float(g.iloc[0]['vol'])<=0):return dict(status='缺同日有成交IF价格')
    return dict(contract=contract.ts_code,expiry=str(contract.delist_date),points=round(future-spot,2),pct=round((future/spot-1)*100,3),basis='近月未到期IF收盘−沪深300同日收盘，非主力拼接/非年化')
