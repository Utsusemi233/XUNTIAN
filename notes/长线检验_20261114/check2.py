# 核对：策略最大回撤发生在哪段；2015 年前后 200 日线规则的进出明细；成交口径敏感性；只买不卖的定投
import numpy as np, json, os, glob, io, contextlib
with contextlib.redirect_stdout(io.StringIO()):
    import trend as T
data=T.load()
def mdd_span(days,ret,start):
    i0=next(i for i,d in enumerate(days) if d>=start); eq=np.cumprod(1+ret[i0:]); pk=np.maximum.accumulate(eq); dd=eq/pk-1; t=int(dd.argmin()); p=int(np.argmax(eq[:t+1])); return days[i0+p],days[i0+t],float(dd[t])
for name in ("全A等权","沪深300ETF(510300)"):
    days,px,start=data[name]; sig=T.signals(days,px)
    print("==",name)
    for k in ("站上60日线","站上200日线","月末看200日线"):
        ret,pos=T.run(px,sig[k]); print("  ",k,"最大回撤区间",mdd_span(days,ret,start))
    # 2015 明细（200 日线）
    ret,pos=T.run(px,sig["站上200日线"]); ch=np.diff(np.insert(pos,0,0.0))
    ev=[(days[i-1],"买" if ch[i]>0 else "卖",round(float(px[i-1]),3)) for i in range(1,len(px)) if ch[i]!=0 and "2015-05-01"<=days[i]<="2016-03-31"]
    pk=max((px[i],days[i]) for i in range(len(px)) if "2015-05-01"<=days[i]<="2015-07-01")
    print("   2015 峰值",pk[1],round(float(pk[0]),3),"| 200日线规则的成交(日期,方向,成交价):",ev)
    # 敏感性：当天收盘就成交（偏乐观）
    for k in ("站上60日线","站上200日线"):
        s=sig[k]; r=np.zeros(len(px)); r[1:]=px[1:]/px[:-1]-1; pos2=np.zeros(len(px)); pos2[1:]=s[:-1]
        tr=np.abs(np.diff(np.insert(pos2,0,0.0))); cost=np.zeros(len(px)); cost[:-1]=tr[1:]*T.FEE
        st=T.stats(days,pos2*r-cost,pos2,start); print("   若当天收盘成交",k,"年化",round(st["cagr"]*100,1),"最大回撤",round(st["mdd"]*100,1))
# 只买不卖：每月末投 1 份钱
def irr(flows):   # 月度现金流（负=投入），最后一项含期末市值
    lo,hi=-0.05,0.05
    f=lambda r: sum(c/(1+r)**i for i,c in enumerate(flows))
    for _ in range(100):
        mid=(lo+hi)/2
        if f(mid)>0: lo=mid
        else: hi=mid
    return (1+mid)**12-1
print("== 只买不卖（每月末投 1 份，从不卖出）")
for name in ("全A等权","沪深300ETF(510300)"):
    days,px,start=data[name]; m200=T.ma(px,200)
    me=[i for i in range(len(px)) if days[i]>=start and (i==len(px)-1 or days[i][:7]!=days[i+1][:7])]
    for label,cond in (("每月都买",lambda i:True),("只在200日线上方买",lambda i:px[i]>m200[i]),("只在200日线下方买",lambda i:px[i]<=m200[i])):
        units=0.0;cash=0.0;put=0.0;worst=0.0;peak=0.0;mdd=0.0;wd="";ib=0;flows=[]
        mi=0; nxt=set(me)
        for i in range(me[0],len(px)):
            if i in nxt:
                cash+=1;put+=1;flows.append(-1.0)
                if cond(i): units+=cash*(1-T.FEE)/px[i]; cash=0.0; ib+=1
            w=units*px[i]+cash
            if put>=12:
                if w/put-1<worst: worst=w/put-1; wd=days[i]
                peak=max(peak,w); mdd=min(mdd,w/peak-1)
        flows[-1]+=w
        print(f"  {name:<16} {label:<10} 投入{put:.0f} 期末{w:7.1f} 倍数{w/put:5.2f} 年化(按资金){irr(flows)*100:5.1f}% 最深浮亏(相对已投入){worst*100:6.1f}%({wd}) 总资产最大回撤{mdd*100:6.1f}% 买入月数{ib} 期末现金{cash:.0f}")
