from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json, os, tempfile, time, requests
import numpy as np
import pandas as pd
OUT=Path(__file__).resolve().parent
WORK=OUT.parents[2]
P=WORK/'private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider'
cache=Path(tempfile.gettempdir())/'xuntian_v32_market'
cache.mkdir(exist_ok=True)
def ts(api, fields, **params):
    key=api+'_'+('_'.join(str(v) for v in params.values()))+'_'+fields.replace(',','-')
    target=cache/(key+'.json')
    if not target.exists():
        for attempt in range(6):
            try:
                resp=requests.post(os.environ['TUSHARE_API_URL'],json=dict(api_name=api,token=os.environ['TUSHARE_TOKEN'],params=params,fields=fields),timeout=(8,32))
                if resp.status_code==429:
                    time.sleep(4*(attempt+1))
                resp.raise_for_status()
                result=resp.json()
                if result['code']: raise ValueError(str(result.get('msg',''))[:100])
                target.write_text(json.dumps(result['data'],ensure_ascii=False),encoding='utf8')
                break
            except (ValueError,requests.RequestException) as exc:
                if attempt==5: raise
                time.sleep(1+attempt)
    data=json.loads(target.read_text('utf8'))
    return pd.DataFrame(data['items'],columns=data['fields'])
cal=pd.DatetimeIndex(pd.to_datetime((P/'calendars/day.txt').read_text().split()))
me=pd.Series(np.arange(len(cal)),index=cal.to_period('M')).groupby(level=0).last()
buy=me.loc['2005-01':'2023-10']; ix=buy.to_numpy(); end=me.loc[buy.index+36].to_numpy()
dates=cal[ix].strftime('%Y%m%d')
def fetch_month(d):
    basic=ts('daily_basic','ts_code,total_mv,pe_ttm,pb,dv_ttm',trade_date=d,limit=5000,offset=0)
    if len(basic)==5000:
        basic=pd.concat([basic,ts('daily_basic','ts_code,total_mv,pe_ttm,pb,dv_ttm',trade_date=d,limit=5000,offset=5000)]).drop_duplicates('ts_code')
    st=ts('stock_st','ts_code,type',trade_date=d)
    basic['ST']=basic.ts_code.isin(st.loc[st.type.eq('ST'),'ts_code']).astype(float) if len(st) else np.nan
    basic['loss']=basic.pe_ttm.isna()|basic.pe_ttm.le(0)
    basic['day']=d
    return basic
def load_basic():
    with ThreadPoolExecutor(3) as ex: return pd.concat(ex.map(fetch_month,dates),ignore_index=True)

def stock_rows():
    listed=pd.concat([ts('stock_basic','ts_code,list_date,delist_date',list_status=s) for s in ('L','D','P')]).drop_duplicates('ts_code').set_index('ts_code')
    rows=[]
    def series(folder,field):
        raw=np.fromfile(folder/(field+'.day.bin'),'<f4')
        a=np.full(len(cal),np.nan)
        start=int(raw[0]); a[start:start+len(raw)-1]=raw[1:]
        return pd.Series(a)
    months=cal[ix]; exits=cal[end]
    for folder in sorted((P/'features').iterdir()):
        sym=folder.name
        if not sym.startswith(('sh6','sz0','sz3')):continue
        code=sym[2:]+'.'+sym[:2].upper()
        close=series(folder,'close');close=close.where(close.gt(0))
        valid=close.notna(); ff=close.ffill()
        use=valid.to_numpy()[ix]
        if not use.any():continue
        high=series(folder,'high')
        amount=series(folder,'amount').fillna(0)
        last_trade=cal[valid.to_numpy()][-1]
        ipo,delist=listed.loc[code] if code in listed.index else (None,None)
        ipo=pd.to_datetime(ipo);delist=pd.to_datetime(delist)
        first=cal[valid.to_numpy()][0]
        mature=lambda n: (ix>=cal.get_loc(first)+n-1)
        px=close.to_numpy()[ix]
        ratio=ff.to_numpy()[end]/px
        halted=last_trade<exits
        gone=(delist<=exits)&(delist>=months) if pd.notna(delist) else np.zeros(len(ix),bool)
        avg60=amount.rolling(60).mean().to_numpy()[ix];avg250=amount.rolling(250).mean().to_numpy()[ix]
        age=(months-(ipo if pd.notna(ipo) else first)).days/365.2425
        rows.append(pd.DataFrame(dict(ts_code=code,day=dates,ret=ratio*.999-1,stress=ratio*np.where(gone,.2,1)*.999-1,
            confirmed_delist=gone,ended_without_delist=halted&~gone,age=age,
            mom=px/ff.to_numpy()[ix-250]-1,amount60=np.where(mature(60),avg60,np.nan),
            activity=np.where(mature(250)&(avg250>0),avg60/np.where(avg250>0,avg250,np.nan),np.nan),
            nearhigh=np.where(mature(750),px/high.rolling(750,min_periods=1).max().to_numpy()[ix],np.nan),
            vol=np.where(mature(250),ff.pct_change(fill_method=None).where(valid).rolling(250,min_periods=2).std().to_numpy()[ix],np.nan)))[use])
    return pd.concat(rows,ignore_index=True)

def risk(arr):
    return [np.median(arr),np.mean(arr<0),np.mean(arr<-.3),np.mean(arr<-.5),np.quantile(arr,.05)]
def draw(rng,n,k):
    a=rng.integers(n,size=(2000,k))
    # Resample collisions within each portfolio to draw without replacement.
    for j in range(1,k):
        dup=(a[:,:j]==a[:,j,None]).any(axis=1)
        while dup.any():
            a[dup,j]=rng.integers(n,size=dup.sum())
            dup=(a[:,:j]==a[:,j,None]).any(axis=1)
    return a

def crosscheck(base):
    # Compare independent Tushare raw closes × adjustment factors at the four endpoints.
    summary=[]
    for bd,ed in [('20071031','20101029'),('20081031','20111031')]:
        series=[]
        for day in (bd,ed):
            raw=ts('daily','ts_code,close',trade_date=day)
            adj=ts('adj_factor','ts_code,adj_factor',trade_date=day)
            both=raw.merge(adj,on='ts_code')
            series.append((both.close*both.adj_factor).set_axis(both.ts_code))
        independent=(series[1]/series[0]*.999-1).rename('independent')
        common=base[base.day.eq(bd)].set_index('ts_code').join(independent).dropna(subset=['independent'])
        summary.append(f"{bd[:4]} 年双方期初、期末均有成交的 {len(common)} 只，Tushare / Qlib 中位数 {common.independent.median():.1%} / {common.ret.median():.1%}")
    return '；'.join(summary)

def etf_total_return():
    folder=WORK/'tournament/midline19'
    file=sorted(f for f in (folder/'sources').glob('SH510300-since-listing-*.json') if 'qfq' not in f.name and 'session' not in f.name)[-1]
    px=pd.DataFrame(json.loads(file.read_text('utf8'))['rows']).set_index('day').close
    div=pd.read_csv(folder/'etf_dividends.csv')
    cash=div.loc[div.symbol.eq('SH510300')].groupby('ex_date').cash_dividend_cny_per_share.sum()
    return ((px+cash.reindex(px.index,fill_value=0))/px.shift()).fillna(1).cumprod()

def render():
    with ThreadPoolExecutor(1) as pool:
        valuation=pool.submit(load_basic)
        market=pd.read_pickle(cache/'qlib_v32.pkl') if (cache/'qlib_v32.pkl').exists() else stock_rows()
        market.to_pickle(cache/'qlib_v32.pkl')
        extra=ts('stock_basic','ts_code,list_date,delist_date',list_status='L',limit=5000,offset=5000)
        if len(extra):
            dates_ipo=market.ts_code.map(extra.set_index('ts_code').list_date)
            known=dates_ipo.notna()
            market.loc[known,'age']=(pd.to_datetime(market.loc[known,'day'])-pd.to_datetime(dates_ipo[known])).dt.days/365.2425
        # Shanghai reused 600018 for its successor. Settle the predecessor at its own last quote.
        old=ts('stock_basic','ts_code,list_date,delist_date',list_status='D').set_index('ts_code').loc['T600018.SH']
        mask=market.ts_code.eq('600018.SH') & market.day.lt(old.delist_date)
        if mask.any():
            raw=np.fromfile(P/'features/sh600018/close.day.bin','<f4')
            price=pd.Series(raw[1:],index=cal[int(raw[0]):int(raw[0])+len(raw)-1]).dropna()
            last=price.loc[:pd.Timestamp(old.delist_date)].iloc[-1]
            entry=price.reindex(pd.to_datetime(market.loc[mask,'day'])).to_numpy()
            market.loc[mask,'age']=(pd.to_datetime(market.loc[mask,'day'])-pd.Timestamp(old.list_date)).dt.days/365.2425
            market.loc[mask,'ret']=last/entry*.999-1
            market.loc[mask,'stress']=last/entry*.999*.2-1
            market.loc[mask,'confirmed_delist']=True
        base=market.merge(valuation.result(),on=['ts_code','day'],how='left',validate='one_to_one')
    base['period']=np.where(base.day<'2016','早','晚')
    et=etf_total_return()
    features={'mom':'250日涨幅','amount60':'60日日均成交额','activity':'60/250日均额','age':'上市年限','nearhigh':'距750日最高价比','vol':'250日波动','total_mv':'总市值','pe_ttm':'市盈率TTM','pb':'市净率','dv_ttm':'股息率TTM','ST':'ST'}
    rng=np.random.default_rng(20261114);port=[]
    for d,g in base.groupby('day',sort=True):
        vals=g[['ret','stress']].to_numpy()
        for k in (1,5,20):
            a=vals[draw(rng,len(g),k)].mean(axis=1)
            port.append(pd.DataFrame(dict(day=d,n=str(k),ret=a[:,0],stress=a[:,1])))
        port.append(pd.DataFrame([dict(day=d,n='全体',ret=vals[:,0].mean(),stress=vals[:,1].mean())]))
        i=dates.get_loc(d); ed=cal[end[i]].strftime('%Y-%m-%d');bd=cal[ix[i]].strftime('%Y-%m-%d')
        if bd in et.index and ed in et.index:
            ret=et[ed]/et[bd]*.999-1;port.append(pd.DataFrame([dict(day=d,n='510300',ret=ret,stress=ret)]))
    port=pd.concat(port,ignore_index=True);port['period']=np.where(port.day<'2016','早','晚')
    def fmt(vals): return '/'.join(f'{100*x:.1f}' for x in vals)
    tabA=[]; tabB=[]; bcsv=[]
    for label in ('1','5','20','全体','510300'):
        cols=[label]
        for per in ('早','晚'):
            g=port[(port.period==per)&(port.n==label)]
            cols+= [fmt(risk(g[c])) for c in ('ret','stress')]
        tabA.append('| '+' | '.join(cols)+' |')
    port.to_csv(OUT/'组合明细.csv.gz',index=False,float_format='%.8g',compression='gzip')
    for c in ('ret','stress'):
        base[c+'_below']=base[c]<base.groupby('day')[c].transform('median')
    for field,name in features.items():
        x=base[field]
        if field=='age':grp=pd.cut(x,[-np.inf,1,3,10,np.inf],labels=['<1','1–3','3–10','10+'],right=False).astype('string')
        elif field=='ST':grp=x.map({0:'普通',1:'ST'}).astype('string')
        else:
            rank=x.where(x.gt(0) if field=='pe_ttm' else x.notna()).groupby(base.day).rank(method='average',pct=True)
            grp=np.ceil(rank*5).astype('Int64').astype('string')
            if field=='pe_ttm':grp=grp.mask(base.loss.eq(True),'亏损')
        base[field+'_档']=grp
        for (bucket,per),g in base.groupby([grp,'period']):
            for c in ('ret','stress'):
                bcsv.append(dict(特征=name,档=bucket,段=per,口径=c,条数=len(g),中位=g[c].median(),腰斩=(g[c]<-.5).mean(),跑输=g[c+'_below'].mean()))
    b=pd.DataFrame(bcsv);b.to_csv(OUT/'分档统计.csv',index=False,encoding='utf-8-sig',float_format='%.8g')
    for field,name in features.items():
        short=b[(b.特征==name)&(b.口径=='ret')]
        labels=base[field+'_档'].dropna().unique()
        labels=sorted(labels,key=lambda s: {'<1':0,'1–3':1,'3–10':2,'10+':3,'普通':0,'ST':1,'亏损':6}.get(s,int(s) if s.isdigit() else 0))
        row=[name+'（'+'、'.join(labels)+'）']
        for per in ('早','晚'):
            lookup=short[short.段==per].set_index('档')
            row.append('；'.join(fmt(lookup.loc[k,['中位','腰斩','跑输']]) if k in lookup.index else '—' for k in labels))
        tabB.append('| '+' | '.join(row)+' |')
    base.to_csv(OUT/'个股明细.csv',index=False,encoding='utf-8-sig',float_format='%.8g')
    ctrl=base.groupby('day').ret.median()
    one=port[(port.n=='1')&(port.period=='晚')].ret; many=port[(port.n=='20')&(port.period=='晚')].ret
    late=b[(b.段=='晚')&(b.口径=='ret')].sort_values('腰斩',ascending=False).iloc[0]
    report=f"""2016–2023 年随机买一只持有三年，亏超一半的比例为 {(one<-.5).mean():.1%}，买 20 只为 {(many<-.5).mean():.1%}；单项分组中{late.特征}的「{late.档}」档最高（{late.腰斩:.1%}）。把握中。

**表 A　买几只**　单位 %。各格依次为中位收益 / 亏损率 / 亏超 30% / 亏超 50% / 最差 5% 分位。早段为 2005–2015，晚段为 2016–2023；压力口径将持有期间已退市股票的最后市值再减 80%。

|持股数|早段|早段压力|晚段|晚段压力|
|---|---|---|---|---|
"""+'\n'.join(tabA)+"""

**表 B　买哪类**　每组数字为三年中位收益 / 亏超 50% / 跑输买入日全体中位数的比例（%），分号分档。1 至 5 表示月末从低到高；同值同档。各档两种退市口径和样本量见同目录《分档统计.csv》。

|特征（档序）|2005–2015|2016–2023|
|---|---|---|
"""+'\n'.join(tabB)+f"""

共 {len(dates)} 个买入月、{len(base):,} 个股月。2007-10、2008-10 月末买入的全体三年中位收益分别为 {ctrl['20071031']:.1%}、{ctrl['20081031']:.1%}。2007 年与指令预期方向不符，复核原始收盘价乘复权因子：{crosscheck(base)}。我选了上市日计算年限、两个窗口的日均成交额计算倍数，因为两者各自可跨年份和窗口比较。个股份额固定，停牌沿用最后收盘价，每次建仓扣 0.1%。晚段 510300 的 5% 分位按买入本金扣费为 −27.746%；若从累计收益直接减 0.1 个百分点，则为 −27.773%，即补充二的 −27.8%。

局限：① 相邻买入月共享持有期，分档按个股月合并，组合按买入月等权。② 510300 已改用不复权收盘价加除息日现金分红，从首个有报价月起；{int(base.ended_without_delist.sum()):,} 个股月在到期前结束报价、未能确认当期退市，压力表沿用最后价。③ Tushare 估值缺行和无可核 ST 名单的月份留空，PE 仅将有当日指标记录且 PE 为空或非正的股票列入亏损档。股息率空值不填零。[每日指标](https://tushare.pro/document/2?doc_id=32) · [ST 历史覆盖](https://tushare.pro/document/2?doc_id=397)
"""
    (OUT/'结果.md').write_text(report,encoding='utf8')
    print(report.splitlines()[0],ctrl['20071031'],ctrl['20081031'],flush=True)
if __name__=='__main__':render()

