from pathlib import Path
import os,json,time,tempfile,requests,runpy
import numpy as np
import pandas as pd
O=Path(__file__).resolve().parent
C=Path(tempfile.gettempdir())/'xuntian_v32_market'
old=runpy.run_path(str(next(O.parent.glob('卡2*/*.py'))))
def pages(api,fields,**params):
    offset=0; chunks=[]
    while True:
        key=C/(api+'_'+str(next(iter(params.values())))+'_v5_'+str(offset)+'.json')
        if not key.exists():
            for attempt in range(50):
                resp=requests.post(os.environ['TUSHARE_API_URL'],json=dict(api_name=api,token=os.environ['TUSHARE_TOKEN'],params=dict(**params,limit=2000,offset=offset),fields=fields),timeout=45)
                if resp.status_code==429:time.sleep(min(12,2+attempt));continue
                resp.raise_for_status();j=resp.json()
                if j['code']:raise ValueError(j['msg'])
                key.write_text(json.dumps(j['data'],ensure_ascii=False),encoding='utf8');break
        j=json.loads(key.read_text('utf8'));chunks.append(pd.DataFrame(j['items'],columns=j['fields']))
        if not j.get('has_more') and len(j['items'])<2000 or not j['items']:break
        offset+=len(j['items'])
    return pd.concat(chunks,ignore_index=True)
def financials():
    cf=[]; earn=[]; div=[]
    for y in range(2001,2023):
        end=f'{y}1231'
        cf.append(pages('cashflow_vip','ts_code,end_date,ann_date,f_ann_date,report_type,n_cashflow_act',period=end))
        earn.append(pages('fina_indicator_vip','ts_code,end_date,ann_date,profit_dedt',period=end))
        for md in ['0331','0630','0930','1231']:
            div.append(pages('dividend','ts_code,end_date,ann_date,imp_ann_date,div_proc,cash_div_tax,base_share,record_date,ex_date',end_date=str(y)+md))
    return [pd.concat(xs,ignore_index=True) for xs in (cf,earn,div)]

def run():
    cf,earn,div=financials()
    cf=cf[cf.report_type.astype(str).eq('1')].copy()
    cf['known']=cf.f_ann_date.fillna(cf.ann_date)
    div=div[(div.div_proc=='实施') & div.cash_div_tax.gt(0)].copy()
    div['known']=div.imp_ann_date
    div['paid']=div.cash_div_tax*div.base_share.where(div.base_share.gt(0))*10000
    for df in [cf,earn,div]:df['year']=df.end_date.str[:4].astype(int)
    bank=pages('index_member_all','ts_code,name,in_date,out_date,l1_name',l1_code='801780.SI')
    folder=next(O.parent.glob('卡1*'))
    stocks=pd.read_csv(folder/'个股明细.csv',usecols=['ts_code','day','ret','age','ST','dv_ttm','amount60'],dtype={'day':str})
    random=pd.read_csv(folder/'组合明细.csv.gz',usecols=['day','n','ret'],dtype={'day':str,'n':str}).query('n=="20"')
    idx={}
    for label,code in [('A','H00300.CSI'),('B','H00922.CSI')]:
        px=old['series']('index_daily',code,'close')
        idx[label]=px.groupby(px.index.to_period('M')).last()
    out=[]
    for d,g in stocks.groupby('day'):
        cutoff=g.amount60.quantile(.2)
        pool=g[g.ST.eq(0)&g.age.ge(3)&g.amount60.ge(cutoff)&g.dv_ttm.gt(0)].sort_values(['dv_ttm','ts_code'],ascending=[False,True])
        # Identify latest disclosed year before checking profitability or cash flow.
        reports=cf[cf.known.lt(d)&cf.known.notna()].sort_values('known').drop_duplicates(['ts_code','year'],keep='last')
        profits=earn[earn.ann_date.lt(d)&earn.ann_date.notna()].sort_values('ann_date').drop_duplicates(['ts_code','year'],keep='last')
        years=pd.concat([reports,profits]).groupby('ts_code').year.max()
        known=div[div.known.lt(d)&div.known.notna()&div.ex_date.le(d)].drop_duplicates(['ts_code','end_date','ex_date'],keep='last')
        grouped=known.groupby(['ts_code','year']).paid
        money=grouped.sum().where(grouped.count()==grouped.size())
        frame=reports.set_index(['ts_code','year'])[['n_cashflow_act']].join(money.rename('paid')).reset_index()
        frame=frame[frame.year.ge(frame.ts_code.map(years)-2)]
        sums=frame.groupby('ts_code').agg(cash=('n_cashflow_act','sum'),div=('paid','sum'),n=('paid','count'),k=('n_cashflow_act','count'))
        latest=profits[profits.year.eq(profits.ts_code.map(years)) & profits.profit_dedt.gt(0)].ts_code
        ok=sums.index[(sums.n==3)&(sums.k==3)&(sums.cash>=sums['div'])].intersection(latest)
        banks=bank.loc[bank.in_date.le(d)&(bank.out_date.isna()|bank.out_date.gt(d)),'ts_code']
        month=pd.Period(pd.Timestamp(d),freq='M')
        row={k:s.loc[month+36]/s.loc[month]*.999-1 for k,s in idx.items()}
        for key,sub in [('C',pool),('D',pool[pool.ts_code.isin(ok)])]:
            for suffix,v in [('',sub),('去银行',sub[~sub.ts_code.isin(banks)])]:
                row[key+suffix]=v.head(20).ret.mean() if len(v)>=20 else np.nan
        out.append(dict(day=d,**row))
    df=pd.DataFrame(out).set_index('day')
    passed={k:True for k in ('C','D')}; lines=[]
    for period,g in [('2005–2015',df.loc[:'20151231']),('2016–2023',df.loc['20160101':])]:
        for label in ['A','B','C','C去银行','D','D去银行','E']:
            v=g[label].dropna() if label!='E' else random[random.day.isin(g.index)].ret
            peer=g.B.reindex(v.index) if label.startswith(('C','D')) else None
            win=f'{(v>peer).mean():.1%}' if peer is not None and len(v) else '—'
            if label in passed:
                passed[label] &= bool(len(v) and v.median()-peer.median()>=.05 and (v<-.3).mean()<=(peer<-.3).mean())
            n=len(v) if label!='E' else len(g)
            metrics=' | '.join(f'{z:.1%}' for z in [v.median(),(v<0).mean(),(v<-.3).mean(),v.quantile(.05)]) if len(v) else '— | — | — | —'
            lines.append(f'| {period} | {label} | {n} | {metrics} | {win} |')
    answer='自己选有好处' if any(passed.values()) else '买红利指数就够了'
    late=df.loc['20160101':]
    report=f'{answer}。2016–2023 年买入，三年中位收益为红利指数 {late.B.median():.1%}、高股息 20 只 {late.C.median():.1%}、龟龟式 20 只 {late.D.median():.1%}。把握中。\n\n'
    report+='|买入期|组合|月份|三年中位收益|亏损率|亏超30%|最差5%分位|胜红利指数|\n|---|---|---:|---:|---:|---:|---:|---:|\n'+'\n'.join(lines)
    report+='\n\nA 沪深300全收益，B 中证红利全收益。C 从非 ST、上市满三年、近 60 日日均成交额高于或等于全市场第 20 百分位的股票中，按当月末过去十二个月股息率从高到低取 20 只。D 加入最近三个已披露年度连续现金分红、三年经营净现金流覆盖现金分红、最近一年扣非净利为正的条件。去银行按当期申万银行成分在筛选前剔除。E 复用卡 1 每月 2,000 次随机 20 只的收益分布。\n\n我选了买入日前已发布实施公告且已除息的现金分红，按所属年度合并季中及年末派息。财报取买入日前已公告的合并年报及当时可见的扣非指标。等权买入后持有 36 个月，扣 0.1%。\n\n局限：不足 20 只的月份留空，对 B 的胜率及门槛按同月比较；早期经营现金流或分红基数缺失会缩小 D 的范围。各月份持有期重叠。'
    comp=[]; bank_effect=[]
    for period,seg in [('早段',df.loc[:'20151231']),('晚段',df.loc['20160101':])]:
        for key in ('C','D'):
            pair=seg[[key,'B']].dropna()
            if not pair.empty:
                comp.append(f'{period}{key} {100*(pair[key].median()-pair.B.median()):+.1f} / {100*((pair[key]<-.3).mean()-(pair.B<-.3).mean()):+.1f}')
            both=seg[[key,key+'去银行']].dropna()
            if not both.empty:bank_effect.append(f'{period}{key} {100*(both.iloc[:,1].median()-both.iloc[:,0].median()):+.1f}')
    report+='\n\n同月比较，中位收益差 / 亏超 30% 概率差（相对 B，百分点）：'+'，'.join(comp)+'。剔除银行后的中位收益变化（相同月份，百分点）：'+'，'.join(bank_effect)+'。'
    (O/'结果.md').write_text(report,encoding='utf8');print(report.splitlines()[0])
if __name__=='__main__':run()

