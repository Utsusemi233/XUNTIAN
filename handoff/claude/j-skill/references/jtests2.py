exec(open('jtests.py').read().split("rows=[]")[0])
rows=[]
crash=med<=-0.02
ma5=pd.DataFrame(C).rolling(5).mean().values
upr=pd.DataFrame((up&valid).astype(float)).rolling(5).sum().values
strong=(upr>=1)&valid&~up
C3=nxt(C,3)
idx_up=np.concatenate([[False],med[1:]>0])
for nm,mask in [('大跌日(全市场中位数≤-2%)',crash),('普通下跌日(-2%~0)',(med<0)&(med>-0.02)),('上涨日',med>=0)]:
    stat(strong&mask[:,None],C,C1,f'强势股 {nm} 尾盘买→次日收',rows)
    stat(strong&mask[:,None],C,C3,f'强势股 {nm} 尾盘买→3日收',rows)
q=pd.Series(nup[start:]).quantile([.2,.8]).values
for nm,mask in [('冰点日(涨停家数后20%)',nup<=q[0]),('高潮日(涨停家数前20%)',nup>=q[1])]:
    stat(strong&mask[:,None],C,C1,f'强势股 {nm} 尾盘买→次日收',rows)
# 基准: 全部股票同样日子
for nm,mask in [('大跌日',crash),('上涨日',med>=0)]:
    stat(valid&bar&mask[:,None],C,C1,f'对照:全部股票 {nm} 尾盘买→次日收',rows)
R=pd.DataFrame(rows)
for c in ['mean','daymean','hit']: R[c]=(R[c]*100).round(2)
R['t']=R.t.round(2); print(R.to_string(index=False))
