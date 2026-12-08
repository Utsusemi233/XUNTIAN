import numpy as np, pandas as pd, datetime
d=np.load('/mnt/user-data/uploads/XUNTIAN/workspace/private/research/market-patterns-20261105/market-cache.npz',allow_pickle=True)
days=d['days']; O=d['open'].astype(float); C=d['close'].astype(float); bar=d['bar']; valid=d['limit_valid']
up=d['up']; one=d['oneprice']; olim=d['open_limit']; streak=d['streak']
T,N=C.shape; COST=0.002
O[~bar]=np.nan; C[~bar]=np.nan
prevC=np.vstack([np.full((1,N),np.nan),C[:-1]])
ret=C/prevC-1
wd=np.array([datetime.date.fromisoformat(x).weekday() for x in days])
start=np.searchsorted(days,'2024-01-02')
# market state
med=np.nanmedian(np.where(valid,ret,np.nan),axis=1)
nup=(up&valid).sum(1)
# down-limit approx: ret <= -9.5% (main) — rough
ndown=((ret<=-0.095)&valid).sum(1)
def nxt(arr,k): return np.vstack([arr[k:],np.full((k,N),np.nan)])
O1=nxt(O,1); C1=nxt(C,1); C2=nxt(C,2); one1=np.vstack([one[1:],np.zeros((1,N),bool)])
def stat(mask,entry,exitp,name,rows):
    tt,jj=np.where(mask)
    keep=tt>=start
    tt,jj=tt[keep],jj[keep]
    r=exitp[tt,jj]/entry[tt,jj]-1-COST
    ok=np.isfinite(r); tt,jj,r=tt[ok],jj[ok],r[ok]
    df=pd.DataFrame(dict(t=tt,r=r)); df['day']=days[df.t]
    for per,sel in [('2024-01~2026-07',df.day<'2026-08-01'),('2026-08~11-04',df.day>='2026-08-01')]:
        x=df[sel]
        if len(x)==0: continue
        daily=x.groupby('t').r.mean()
        tstat=daily.mean()/(daily.std(ddof=1)/np.sqrt(len(daily))) if len(daily)>2 else np.nan
        rows.append(dict(test=name,period=per,N=len(x),days=len(daily),mean=x.r.mean(),daymean=daily.mean(),hit=(x.r>0).mean(),t=tstat))
rows=[]
base_valid=valid&bar
# T0 baseline: any stock buy close sell next open / next close
stat(base_valid,C,O1,'基准:任意股 收盘买→次日开盘卖',rows)
stat(base_valid,C,C1,'基准:任意股 收盘买→次日收盘卖',rows)
# T1 打板 (首板, 非一字) buy at close(limit) sell next open/close
fb=(streak==1)&valid&~one
stat(fb,C,O1,'T1 打首板(非一字)→次日开盘卖',rows)
stat(fb,C,C1,'T1 打首板(非一字)→次日收盘卖',rows)
# T1b 首板次日分歧(未封板且收阴) 收盘低吸
prev_fb=np.vstack([np.zeros((1,N),bool),fb[:-1]])
fen=prev_fb&valid&~up&(C<O)
stat(fen,C,O1,'T1b 首板次日分歧收阴 尾盘吸→次日开盘卖',rows)
stat(fen,C,C1,'T1b 首板次日分歧收阴 尾盘吸→次日收盘卖',rows)
# T2 强势股回踩MA5 (近5日有涨停, 今日未涨停, 收盘在MA5 -2%~+1%)
ma5=pd.DataFrame(C).rolling(5).mean().values
ma10=pd.DataFrame(C).rolling(10).mean().values
upr=pd.DataFrame((up&valid).astype(float)).rolling(5).sum().values
strong=(upr>=1)&valid&~up
near5=strong&(C>=ma5*0.98)&(C<=ma5*1.01)
far5=strong&(C>ma5*1.05)
near10=strong&(C>=ma10*0.98)&(C<=ma10*1.01)&(C<ma5*0.98)
stat(near5,C,O1,'T2 强势股回踩MA5 尾盘吸→次日开盘卖',rows)
stat(near5,C,C1,'T2 强势股回踩MA5 尾盘吸→次日收盘卖',rows)
stat(near5,C,C2,'T2 强势股回踩MA5 尾盘吸→第2日收盘卖',rows)
stat(near10,C,C1,'T2b 强势股回踩MA10 尾盘吸→次日收盘卖',rows)
stat(far5,C,C1,'T2c 对照:强势股远离MA5(>5%) 收盘买→次日收盘',rows)
# T3 暴跌日 (全市场中位数<=-2%) 当天涨停=冰点表态 ; 暴跌次日首板
crash=med<=-0.02
crash_prev=np.concatenate([[False],crash[:-1]])
print('暴跌日数',crash[start:].sum(), [days[i] for i in np.where(crash)[0] if i>=start][-12:])
stat(fb&crash[:,None],C,O1,'T3a 暴跌日当天首板(冰点表态)→次日开盘卖',rows)
stat(fb&crash_prev[:,None],C,O1,'T3b 暴跌次日的首板→次日开盘卖',rows)
stat(fb&~crash[:,None]&~crash_prev[:,None],C,O1,'T3c 对照:非暴跌期首板→次日开盘卖',rows)
# T4 周五首板 vs 其他
stat(fb&(wd==4)[:,None],C,O1,'T4 周五首板→周一开盘卖',rows)
stat(fb&(wd!=4)[:,None],C,O1,'T4c 对照:周一至周四首板→次日开盘卖',rows)
# T5 高潮/冰点: 涨停家数分位
q=pd.Series(nup[start:]).quantile([.2,.8]).values
hot=nup>=q[1]; cold=nup<=q[0]
stat(fb&hot[:,None],C,O1,'T5a 高潮日(涨停家数前20%)首板→次日开盘',rows)
stat(fb&cold[:,None],C,O1,'T5b 冰点日(涨停家数后20%)首板→次日开盘',rows)
# T6 一分/二分: 强势股(近5日涨停) 连续下跌1天/2天
dn=(ret<0)&valid
dn1=strong&dn&~np.vstack([np.zeros((1,N),bool),dn[:-1]])
dn2=strong&dn&np.vstack([np.zeros((1,N),bool),dn[:-1]])&~np.vstack([np.zeros((2,N),bool),dn[:-2]])
stat(dn1,C,C1,'T6a 强势股一分(首日下跌)尾盘吸→次日收盘',rows)
stat(dn2,C,C1,'T6b 强势股二分(连跌第2日)尾盘吸→次日收盘',rows)
# T7 一致加速: 高标(连板>=4)次日
hi=(streak>=4)&valid
stat(hi&~one,C,O1,'T7 打4板及以上(非一字)→次日开盘',rows)
R=pd.DataFrame(rows)
pd.set_option('display.width',250); pd.set_option('display.max_colwidth',40)
for c in ['mean','daymean','hit']: R[c]=(R[c]*100).round(2)
R['t']=R.t.round(2)
print(R.to_string(index=False))
R.to_csv('jtests_round1.csv',index=False)
