# 构建两条市场序列：全A等权（平均一只股票）、成交最活跃300只（大票代理），并和真实沪深300核对
import numpy as np, json, os
meta=json.load(open("meta.json")); days=meta["days"]; mends=meta["mends"]
ret=np.load("ret.npy",mmap_mode="r"); age=np.load("age.npy",mmap_mode="r"); amt=np.load("amt60.npy",mmap_mode="r")
T,N=ret.shape
ew=np.zeros(T); cnt=np.zeros(T,dtype=int); top=np.zeros(T); extreme=0
members=None; mi=0
for t in range(T):
    r=np.array(ret[t],dtype="f8"); a=age[t]
    ok=np.isfinite(r)&(a>60)
    extreme+=int((np.abs(r[ok])>0.31).sum())
    rc=np.clip(r,-0.31,0.31)
    ew[t]=rc[ok].mean() if ok.any() else 0.0; cnt[t]=ok.sum()
    if members is not None:
        rm=rc[members]; rm=np.where(np.isfinite(rm),rm,0.0); top[t]=rm.mean()
    if mi<len(mends) and t==mends[mi]:
        score=np.where(a>=120,np.array(amt[mi],dtype="f8"),-1.0)
        if (score>0).sum()>=300: members=np.argsort(-score)[:300]
        mi+=1
np.savez("idx.npz",ew=ew,top=top,cnt=cnt,days=np.array(days))
print("extreme clipped obs:",extreme,"| stocks per day: first",cnt[0],"2005",cnt[days.index(next(d for d in days if d>='2005-01-01'))],"last",cnt[-1])
d=np.array(days)
def yr(series,y):
    m=np.array([x[:4]==str(y) for x in days]); return np.prod(1+series[m])-1
print("year   EW_allA  Top300")
for y in range(2005,2027): print(y, f"{yr(ew,y)*100:8.1f} {yr(top,y)*100:8.1f}")
# 真实沪深300
p=os.path.expanduser("~/mnt/XUNTIAN/workspace/private/research/market-patterns-20261105/grid/inputs/hs300-daily.json")
rec=json.load(open(p,encoding="utf8")); rec=rec.get("rows",rec) if isinstance(rec,dict) else rec
c={r["session"]:float(r["close"]) for r in rec if r.get("close")}
ds=[x for x in days if x in c]; px=np.array([c[x] for x in ds]); hr=px[1:]/px[:-1]-1
ix=[days.index(x) for x in ds[1:]]
print("HS300 real",ds[0],ds[-1],"n",len(ds))
print("corr(top300,hs300)=",round(float(np.corrcoef(top[ix],hr)[0,1]),3),"corr(ew,hs300)=",round(float(np.corrcoef(ew[ix],hr)[0,1]),3))
for y in range(2021,2027):
    m=[i for i,x in enumerate(ds[1:]) if x[:4]==str(y)]
    print(y,"hs300 real",f"{(np.prod(1+hr[m])-1)*100:6.1f}","top300",f"{yr(top,y)*100:6.1f}")
json.dump({"days":ds,"close":px.tolist()},open("hs300.json","w"))
