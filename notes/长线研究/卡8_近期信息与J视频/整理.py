from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
import pandas as pd

BASE = Path(__file__).resolve().parent
DATES = [20261120, 20261123, 20261124, 20261125, 20261126]
DAYS = DATES[1:]
NAMES = {'000001.SH':'上证指数','399001.SZ':'深证成指','399006.SZ':'创业板指','000688.SH':'科创50',
         '000300.SH':'沪深300','000852.SH':'中证1000','000922.CSI':'中证红利','H00922.CSI':'中证红利全收益'}

def read(name):
    return pd.read_csv(BASE / (name+'.csv'))

def save(frame, name):
    frame.to_csv(BASE / (name+'.csv'),index=False,encoding='utf-8-sig')

def table(heading, rows):
    return '\n'.join(['| '+' | '.join(heading)+' |','|'+'|'.join(['---']*len(heading))+'|']+
                     ['| '+' | '.join(map(str,row))+' |' for row in rows])

def fmt(n):
    return '待发布' if pd.isna(n) else f'{n:,.2f}'

def day_label(day):
    return f'11/{str(day)[-2:]}'

indices=pd.concat([read('index_daily_'+code) for code in NAMES])
indices['指数']=indices.ts_code.map(NAMES)
idx=indices.set_index(['trade_date','ts_code'],verify_integrity=True)
assert set(idx.index)=={(d,c) for d in DATES for c in NAMES}
for code,control in zip(list(NAMES)[:3],[3538.95,10454.37,2280.20]):
    assert round(idx.loc[(DAYS[0],code),'close'],2)==control
checks=indices.merge(read('指数核对原数'),on=['trade_date','ts_code'],validate='one_to_one')
def displayed(value):
    return Decimal(str(value)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
assert len(checks)==40 and checks.close.map(displayed).eq(checks['核对收盘'].map(displayed)).all()
checks=checks.sort_values(['ts_code','trade_date'])
checks['核对涨跌幅_pct']=checks.groupby('ts_code')['核对收盘'].pct_change()*100
checks['涨跌幅差_百分点']=checks.pct_chg-checks['核对涨跌幅_pct']
assert checks.loc[checks.trade_date.isin(DAYS),'涨跌幅差_百分点'].abs().max()<.005
columns=['trade_date','ts_code','指数','close','pre_close','pct_chg','核对来源','核对收盘','核对涨跌幅_pct','涨跌幅差_百分点']
save(checks[checks.trade_date.isin(DAYS)][columns].sort_values(['trade_date','ts_code']),'指数逐日')

daily=read('daily_info_all')
amount=daily[daily.ts_code.isin(['SH_MARKET','SZ_MARKET'])].pivot(index='trade_date',columns='ts_code',values='amount').reindex(DATES)
assert amount.notna().all().all() and len(amount.columns)==2
m=read('margin_all')
fin=m[m.exchange_id.isin(['SSE','SZSE'])].pivot(index='trade_date',columns='exchange_id',values='rzye').reindex(DATES)
balance=fin.sum(axis=1,min_count=2)/1e8
l=read('limit_list_d_all')
l=l[l.ts_code.str.endswith(('.SH','.SZ')) & ~l.name.str.contains('ST',case=False,na=False) & l.limit.isin(['U','D'])]
assert not l.duplicated(['trade_date','ts_code']).any()
counts=l.groupby(['trade_date','limit']).size().unstack().reindex(DAYS)
assert counts.notna().all().all()
market=pd.DataFrame({'沪市成交额_亿元':amount.SH_MARKET,'深市成交额_亿元':amount.SZ_MARKET,
                     '两市成交额_亿元':amount.sum(axis=1,min_count=2),'涨停家数':counts.U,'跌停家数':counts.D,
                     '沪市融资余额_亿元':fin.SSE/1e8,'深市融资余额_亿元':fin.SZSE/1e8,
                     '两市融资余额_亿元':balance,'融资日变化_亿元':balance.diff()}).loc[DAYS]
market[['涨停家数','跌停家数']]=market[['涨停家数','跌停家数']].astype(int)
save(market.rename_axis('trade_date').reset_index(),'市场逐日')

sw=read('sw_daily_all'); codes=set(read('index_classify_all').index_code)
sw=sw[sw.ts_code.isin(codes)].copy()
assert len(codes)==31 and not sw.duplicated(['ts_code','trade_date']).any()
assert sw.groupby('trade_date').size().to_dict()=={d:31 for d in DATES}
save(sw.sort_values(['trade_date','ts_code']),'申万一级逐日')
last=sw[sw.trade_date==DATES[-1]].set_index('ts_code')
base=sw[sw.trade_date==DATES[0]].set_index('ts_code')
span='四天合计'
ranks=[]
for label in [*DAYS,span]:
    if label==span:
        group=last[['name']].assign(ret=(last.close/base.close-1)*100).reset_index()
    else:
        group=sw[sw.trade_date==label][['ts_code','name','pct_change']].rename(columns={'pct_change':'ret'})
    group=group.sort_values(['ret','ts_code'],ascending=[False,True]).reset_index(drop=True)
    group['排名']=group.index+1;group.insert(0,'期间',label)
    ranks.append(group)
ranking=pd.concat(ranks).rename(columns={'name':'行业','ret':'涨跌幅_pct'})
save(ranking,'申万一级行业排名')

latest=balance.last_valid_index()
summary=[]
for code,name in NAMES.items():
    a=idx.xs(code,level='ts_code')
    change=(a.at[DATES[-1],'close']/a.at[DATES[0],'close']-1)*100
    summary.append([name]+[f"{a.at[d,'close']:,.2f}（{a.at[d,'pct_chg']:+.2f}%）" for d in DAYS]+[f'{change:+.2f}%'])
breadth=[[day_label(d),fmt(r['两市成交额_亿元']),int(r['涨停家数']),int(r['跌停家数']),fmt(r['两市融资余额_亿元']),fmt(r['融资日变化_亿元'])] for d,r in market.iterrows()]
def ranked(rows):
    return '、'.join(f"{r['行业']} {r['涨跌幅_pct']:+.2f}%" for _,r in rows.iterrows())
industry=[]
for label,g in ranking.groupby('期间',sort=False):
    industry.append([span if label==span else day_label(label),ranked(g.head(5)),ranked(g.tail(5).iloc[::-1])])
fin_note=f'截至采集时，沪深融资余额最新为 {day_label(latest)} 的 {fmt(balance.at[latest])} 亿元，较 11/20 {balance.at[latest]-balance.iloc[0]:+,.2f} 亿元。'
if latest<DATES[-1]:fin_note+='11/26 沪深交易所分项在 Tushare 中均未返回，余额及日变化留空。'
md=['# 11/23–11/26 A 股市场',
    f"11/23 创业板指上涨 {idx.at[(DAYS[0],'399006.SZ'),'pct_chg']:.2f}%，11/25 回落 {abs(idx.at[(DAYS[2],'399006.SZ'),'pct_chg']):.2f}%；四天两市合计成交 {market['两市成交额_亿元'].sum()/10000:.2f} 万亿元。".replace('%；','%，'),
    '## 指数收盘与涨跌幅',table(['指数',*map(day_label,DAYS),'四天累计'],summary),
    '日涨跌幅取 Tushare，累计按 11/26 收盘相对 11/20 收盘计算。11/23 三个指定收盘数全部吻合。11/24–26 每日用腾讯行情复核七个价格指数，红利全收益使用指数编制方中证指数公司的日线复核。32 个收盘数均对齐至 0.01 点，按复核行情计算的日涨跌幅与 Tushare 相差均小于 0.005 个百分点。[核对明细](指数逐日.csv)',
    '## 两市成交、涨跌停与融资',table(['日期','成交额（亿元）','涨停（家）','跌停（家）','融资余额（亿元）','较前日（亿元）'],breadth),
    fin_note+'成交额取沪深市场股票成交额合计。涨跌停按沪深非 ST 股票逐日去重，仅计收盘封住的股票，盘中开板后回封计入，收盘炸板剔除。[市场逐日明细](市场逐日.csv)',
    '## 申万一级行业',table(['期间','前五（由高到低）','后五（由低到高）'],industry),
    '申万 2021 版一级行业共 31 个。逐日按申万行业指数日涨跌幅排序，四天合计按 11/26 与 11/20 的行业收盘点位计算。[全行业排名](申万一级行业排名.csv)',
    '## 政策背景','11/22 晚，沪深北交易所宣布将融资保证金比例下限从 100% 降至 80%，11/30 起实施。深交所就《创业板股票做市交易业务细则》公开征求意见，交易所和中国结算推出一揽子降费措施。以上按总监督已核材料列示。']
(BASE/'市场.md').write_text('\n\n'.join(md)+'\n','utf8')
print(fin_note)
