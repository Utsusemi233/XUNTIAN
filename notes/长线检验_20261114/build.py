# 从 Qlib 日线包构建：个股日收益矩阵（复权）、月末的近60日平均成交额快照
import numpy as np, os, time, json, sys
P=os.path.expanduser("~/mnt/XUNTIAN/workspace/private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider")
cal=open(P+"/calendars/day.txt").read().split()
T0=next(i for i,d in enumerate(cal) if d>="2003-01-01"); T=len(cal)-T0
syms=sorted(s for s in os.listdir(P+"/features") if s[:2] in ("sh","sz"))
N=len(syms)
days=cal[T0:]
mends=[i for i in range(T) if i==T-1 or days[i][:7]!=days[i+1][:7]]   # 月末位置
M=len(mends)
new=not os.path.exists("ret.npy")
ret=np.lib.format.open_memmap("ret.npy",mode="w+" if new else "r+",dtype="<f4",shape=(T,N))
amt=np.lib.format.open_memmap("amt60.npy",mode="w+" if new else "r+",dtype="<f4",shape=(M,N))
age=np.lib.format.open_memmap("age.npy",mode="w+" if new else "r+",dtype="<i4",shape=(T,N))
prog=json.load(open("prog.json")) if os.path.exists("prog.json") else {"next":0}
t=time.time(); k=prog["next"]
def rd(sym,f):
    a=np.fromfile(f"{P}/features/{sym}/{f}.day.bin",dtype="<f4"); return int(a[0]),a[1:]
while k<N and time.time()-t<140:
    sym=syms[k]
    full_c=np.full(len(cal),np.nan,dtype="f8"); full_a=np.zeros(len(cal),dtype="f8")
    try:
        s,c=rd(sym,"close"); full_c[s:s+len(c)]=c
        s2,a=rd(sym,"amount"); full_a[s2:s2+len(a)]=np.nan_to_num(a)
    except Exception as e:
        ret[:,k]=np.nan; amt[:,k]=0; age[:,k]=0; k+=1; continue
    valid=np.isfinite(full_c)&(full_c>0)
    # 停牌日用前值填充，复牌日的收益相对停牌前最后一个收盘
    idx=np.where(valid,np.arange(len(cal)),-1); idx=np.maximum.accumulate(idx)
    ff=np.where(idx>=0,full_c[np.maximum(idx,0)],np.nan)
    r=np.full(len(cal),np.nan); r[1:]=ff[1:]/ff[:-1]-1
    r[~valid]=np.nan                      # 停牌日不计
    ag=np.cumsum(valid)                   # 已上市的有效交易日数
    cs=np.cumsum(full_a); m60=np.zeros(len(cal)); m60[60:]=(cs[60:]-cs[:-60])/60
    ret[:,k]=r[T0:]; age[:,k]=ag[T0:]; amt[:,k]=m60[T0:][mends]
    k+=1
ret.flush(); amt.flush(); age.flush()
json.dump({"next":k,"N":N,"T":T,"M":M},open("prog.json","w"))
json.dump({"days":days,"syms":syms,"mends":mends},open("meta.json","w"))
print("done" if k>=N else "partial",k,N,"T",T,"M",M,"sec",round(time.time()-t,1))
