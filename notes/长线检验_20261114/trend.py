# 趋势避险检验：几条事先定好的均线规则 vs 一直持有；另测“只买不卖”的定投版本
# 口径：收盘后看信号，第二天收盘成交；每次买或卖扣 0.1%；空仓时现金收益按 0 算
import numpy as np, json, os, glob
FEE=0.001
def load():
    z=np.load("idx.npz",allow_pickle=True); days=[str(x) for x in z["days"]]
    i0=next(i for i,d in enumerate(days) if d>="2004-01-01")
    out={}
    for k,name in (("ew","全A等权"),("top","最活跃300只")):
        r=z[k][i0:]; px=np.cumprod(1+r); out[name]=(days[i0:],px,"2005-01-01")
    d,px=etf_total_return()
    out["沪深300ETF(510300)"]=(d,px,"2013-04-01")
    return out
def etf_total_return():
    # 用不复权收盘价加现金分红算全收益。东方财富的前复权价是减法复权，会放大早年的涨跌幅，不能直接用
    import csv
    base=os.path.expanduser("~/mnt/XUNTIAN/workspace/tournament/midline19")
    f=[x for x in sorted(glob.glob(base+"/sources/SH510300-since-listing-*.json")) if "qfq" not in os.path.basename(x) and "session" not in os.path.basename(x)][-1]
    rows=json.load(open(f,encoding="utf8"))["rows"]
    div={}
    for r in csv.DictReader(open(base+"/etf_dividends.csv",encoding="utf-8-sig")):
        if r["symbol"]=="SH510300": div[r["ex_date"]]=div.get(r["ex_date"],0)+float(r["cash_dividend_cny_per_share"])
    days=[r["day"] for r in rows]; c=np.array([float(r["close"]) for r in rows])
    ret=np.zeros(len(c))
    for i in range(1,len(c)): ret[i]=(c[i]+div.get(days[i],0.0))/c[i-1]-1
    return days,np.cumprod(1+ret)
def ma(px,n):
    c=np.cumsum(np.insert(px,0,0.0)); m=np.full(len(px),np.nan); m[n-1:]=(c[n:]-c[:-n])/n; return m
def signals(days,px):
    s={}
    for n in (60,120,200): s[f"站上{n}日线"]=(px>ma(px,n)).astype(float)
    m200=px>ma(px,200); mon=np.zeros(len(px)); cur=0.0
    for i in range(len(px)):
        mon[i]=cur
        if i==len(px)-1 or days[i][:7]!=days[i+1][:7]:
            cur=float(m200[i]); mon[i]=cur
    s["月末看200日线"]=mon
    return s
def run(px,sig):
    r=np.zeros(len(px)); r[1:]=px[1:]/px[:-1]-1
    pos=np.zeros(len(px)); pos[2:]=sig[:-2]              # t 收盘信号 -> t+1 收盘成交 -> 从 t+2 的涨跌开始算
    trade=np.abs(np.diff(np.insert(pos,0,0.0)))           # 在 t+1 收盘换仓，费用记在生效前一日
    cost=np.zeros(len(px)); cost[:-1]=trade[1:]*FEE
    return pos*r-cost,pos
def stats(days,ret,pos,start,end=None):
    m=np.array([(d>=start) and (end is None or d<=end) for d in days])
    rr=ret[m]; eq=np.cumprod(1+rr); n=len(rr)
    cagr=eq[-1]**(250/n)-1; mdd=float((eq/np.maximum.accumulate(eq)-1).min())
    dd=[d for d,k in zip(days,m) if k]; yrs=sorted(set(d[:4] for d in dd)); worst=min((np.prod(1+rr[[i for i,d in enumerate(dd) if d[:4]==y]])-1,y) for y in yrs)
    p=pos[m]; ent=np.where(np.diff(np.insert(p,0,0.0))>0)[0]; ex=np.where(np.diff(np.append(p,0.0))<0)[0]
    trips=[np.prod(1+rr[a:b+1])-1 for a,b in zip(ent,ex)]
    return dict(cagr=cagr,mdd=mdd,worst=worst[0],worst_y=worst[1],inmkt=float(p.mean()),trips=len(trips),lose=float(np.mean([t<0 for t in trips])) if trips else 0.0,total=float(eq[-1]-1))
def crises(days,px,start,k=6):
    i0=next(i for i,d in enumerate(days) if d>=start); found=[]
    def rec(a,b):
        if b-a<20: return
        seg=px[a:b+1]; peak=np.maximum.accumulate(seg); dd=seg/peak-1; t=int(dd.argmin())
        if dd[t]>-0.15: return
        p=int(np.argmax(seg[:t+1])); found.append((float(dd[t]),a+p,a+t)); rec(a,a+p); rec(a+t,b)
    rec(i0,len(px)-1); found.sort(); return found[:k]
def fmt(x): return f"{x*100:6.1f}"
res={}
data=load()
for name,(days,px,start) in data.items():
    bh=np.zeros(len(px)); bh[1:]=px[1:]/px[:-1]-1; sig=signals(days,px)
    runs={"一直持有":(bh,np.ones(len(px)))}
    for k,s in sig.items(): runs[k]=run(px,s)
    half="2016-01-01" if start<"2010" else "2020-01-01"
    print(f"\n=== {name}  {start} ~ {days[-1]} ===")
    print("规则            年化   最大回撤  最差年(年份)   持仓占比 进出次数 亏损进出占比 | 前半段年化/回撤   后半段年化/回撤")
    res[name]={"start":start,"end":days[-1],"rules":{},"crises":[]}
    for k,(ret,pos) in runs.items():
        s=stats(days,ret,pos,start); a=stats(days,ret,pos,start,str(int(half[:4])-1)+"-12-31"); b=stats(days,ret,pos,half)
        res[name]["rules"][k]=dict(all=s,first=a,second=b,half=half)
        print(f"{k:<10} {fmt(s['cagr'])} {fmt(s['mdd'])}  {fmt(s['worst'])}({s['worst_y']})   {fmt(s['inmkt'])}   {s['trips']:4d}    {fmt(s['lose'])}     | {fmt(a['cagr'])}/{fmt(a['mdd'])}    {fmt(b['cagr'])}/{fmt(b['mdd'])}")
    print("历次大跌（一直持有的峰→谷）以及同一段时间各规则的收益：")
    for depth,p,t in sorted(crises(days,px,start),key=lambda x:x[1]):
        row={"peak":days[p],"trough":days[t],"hold":depth}
        line=f"  {days[p]} → {days[t]}  持有 {fmt(depth)}"
        for k,(ret,pos) in runs.items():
            if k=="一直持有": continue
            v=float(np.prod(1+ret[p+1:t+1])-1); row[k]=v; line+=f" | {k} {fmt(v)}"
        res[name]["crises"].append(row); print(line)
json.dump(res,open("trend_result.json","w"),ensure_ascii=False,indent=1)
