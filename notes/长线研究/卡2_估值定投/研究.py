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

def series(api,sym,field):
    periods=[(f'{y}0101',min(f'{y+5}1231','20261030')) for y in range(2000,2027,6)]
    def part(pair):
        return ts(api,'ts_code,trade_date,'+field,ts_code=sym,start_date=pair[0],end_date=pair[1])
    with ThreadPoolExecutor(3) as pool: data=pd.concat(pool.map(part,periods),ignore_index=True)
    data=data.drop_duplicates('trade_date').set_index('trade_date')[field].astype(float)
    data.index=pd.to_datetime(data.index);return data.sort_index()
def bond_series():
    path=cache/'china10.csv'
    if not path.exists():
        import akshare as ak
        data=ak.bond_zh_us_rate(start_date='20000101')
        data[['日期','中国国债收益率10年']].to_csv(path,index=False)
    f=pd.read_csv(path,index_col=0,parse_dates=True).iloc[:,0].dropna().sort_index()
    return f/100

def ranks(x,ends):
    x=x.dropna().sort_index()
    out={}
    for d in ends:
        if x.empty or d not in x.index or x.index[0]>d-pd.DateOffset(years=5):continue
        win=x.loc[(x.index>d-pd.DateOffset(years=10))&(x.index<=d)]
        out[d]=(win<=x.at[d]).mean()
    return out
def simulate(px,ends,p,spread,first,method):
    dates=ends[ends>=pd.Timestamp(first)]
    deposits=set(dates); cash=qty=paid=peak=dd=under=0.;idle=longest=0; cashshare=[]
    for day,price in px.loc[dates[0]:dates[-1]].items():
        if day in deposits:
            cash+=1;paid+=1
            v=(spread if method=='d' else p).get(day,np.nan)
            if method=='a' or pd.isna(v): amount=1
            elif method=='c': amount=2 if v<.3 else 0 if v>.7 else 1
            elif method=='d': amount=2*v
            else: amount=2*(1-v)
            spent=min(amount,cash);qty+=spent*.999/price;cash-=spent
            idle=idle+1 if spent==0 else 0;longest=max(longest,idle)
        wealth=qty*price+cash;peak=max(wealth,peak)
        dd=min(dd,wealth/peak-1);under=min(under,wealth/paid-1)
        if day in deposits:cashshare.append(cash/wealth)
    yrs=np.array((dates[-1]-dates).days)/365.2425
    lo,hi=-.95,3
    for _ in range(80):
        mid=(lo+hi)/2
        if np.sum((1+mid)**yrs)<wealth:lo=mid
        else:hi=mid
    return [wealth/paid,mid,dd,under,np.mean(cashshare),longest]
def etf_total_return():
    folder=WORK/'tournament/midline19'
    file=sorted(f for f in (folder/'sources').glob('SH510300-since-listing-*.json') if 'qfq' not in f.name and 'session' not in f.name)[-1]
    px=pd.DataFrame(json.loads(file.read_text('utf8'))['rows']).set_index('day').close
    div=pd.read_csv(folder/'etf_dividends.csv')
    cash=div.loc[div.symbol.eq('SH510300')].groupby('ex_date').cash_dividend_cny_per_share.sum()
    return ((px+cash.reindex(px.index,fill_value=0))/px.shift()).fillna(1).cumprod()

def run():
    cal=pd.DatetimeIndex(pd.to_datetime((P/'calendars/day.txt').read_text().split()))
    ends=pd.DatetimeIndex(pd.Series(cal,index=cal.to_period('M')).groupby(level=0).last().loc['2005-01':'2026-10'])
    bond=bond_series()
    results=[];firstsig=[];absent=[]
    for name,sym,full in [('沪深300','000300.SH','H00300.CSI'),('中证500','000905.SH','H00905.CSI')]:
        px=series('index_daily',full,'close')
        if not ends.isin(px.index).all():raise ValueError('全收益月末行情不全')
        pe=series('index_dailybasic',sym,'pe_ttm');pe=pe[pe>0]
        spread=1/pe-bond.reindex(pe.index)
        p,q=ranks(pe,ends),ranks(spread,ends)
        firstsig.append(f'{name} {min(p):%Y-%m}')
        missing=cal[(cal>=ends[0])&(cal<=ends[-1])].difference(px.index)
        absent.append(f'{name} {len(missing)} 日')
        for start in ('2005-01','2010-01','2015-06'):
            for method in 'abcd':
                results.append([name,start,method,*simulate(px,ends,p,q,start,method)])
        if name=='沪深300':
            control=simulate(px,ends,p,q,'2013-04','a')[0]
            et=etf_total_return()
            et.index=pd.to_datetime(et.index)
            etcontrol=simulate(et,ends,{}, {},'2013-04','a')[0]
    out=pd.DataFrame(results,columns=['指数','起点','法','倍数','资金年化','回撤','浮亏','现金','停买'])
    pivot=out.pivot(index=['指数','起点'],columns='法',values='倍数')
    wins=(pivot.drop(columns='a').gt(pivot.a,axis=0)).sum()
    means=out.groupby('法')[['资金年化','回撤']].mean()*100
    diff=means-means.loc['a']
    text='六组等权平均，相对等额买入，'+ '、'.join(f'{label}年化{diff.loc[k,"资金年化"]:+.2f}个百分点、最大回撤减轻{diff.loc[k,"回撤"]:.2f}个百分点' for k,label in zip('bcd',['分位法','阈值法','股债法']))+'。把握中。\n\n'
    text+='全收益指数，截止 2026-10-30。每格依次为期末倍数 / 资金加权年化% / 总资产最大回撤% / 相对累计投入最深浮亏% / 月末平均现金占比% / 最长连续停买月数。\n\n|指数与起点|a 等额|b 分位|c 阈值|d 股债|\n|---|---|---|---|---|\n'
    for (name,start),g in out.groupby(['指数','起点'],sort=False):
        cells=[f'{r.倍数:.3f} / {100*r.资金年化:.1f} / {100*r.回撤:.1f} / {100*r.浮亏:.1f} / {100*r.现金:.1f} / {r.停买:.0f}' for r in g.itertuples()]
        text+='| '+' | '.join([name+' '+start]+cells)+' |\n'
    text+=f"""
我选了估值历史不足五年时各法都买一份，因为三个起点需要按相同日期、同额入金比较。首次可用 PE 分位分别为{'、'.join(firstsig)}。每月最后交易日收盘入金，按当日及此前日频数据的十年经验分位买入，现金不足用尽。b 买 2×(1−p) 份，c 在低于 30% / 30%–70% / 高于 70% 时买 2 / 1 / 0 份。d 取盈利收益率减十年国债收益率的历史分位 p，买 2×p 份。买入扣 0.1%，现金利息为零。

自查：2013-04 至 2026-10，沪深300全收益定投为 {control:.3f} 倍，510300 同期同口径为 {etcontrol:.3f} 倍；510300 已改用不复权收盘价加除息日现金分红。资金年化按各笔投入到期末的实际天数计算，回撤按含入金的逐日总资产计算。

局限：① 指数可回溯至发布日期以前，指数点位成交及按当日收盘估值成交均为研究假设。② 月末价格齐全；全收益日线相对交易日历缺{'、'.join(absent)}，日内及缺日的谷底可能更深。③ Tushare 中证红利估值无返回，未列入；国债采用东方财富中国十年期序列。[指数行情](https://tushare.pro/document/2?doc_id=95) · [指数估值](https://tushare.pro/document/2?doc_id=128) · [国债收益率](https://data.eastmoney.com/cjsj/zmgzsyl.html)
"""
    (OUT/'结果.md').write_text(text,encoding='utf8');print(text.splitlines()[0])
if __name__=='__main__':run()

