import json,re,numpy as np,pandas as pd
names=json.load(open('/mnt/user-data/uploads/XUNTIAN/workspace/private/research/speaker-edge-20261105/scoring/market/industry-20260727.json'))
d=np.load('/mnt/user-data/uploads/XUNTIAN/workspace/private/research/market-patterns-20261105/market-cache.npz',allow_pickle=True)
days=list(d['days']); syms=list(d['symbols']); si={s:i for i,s in enumerate(syms)}
O=d['open'].astype(float); C=d['close'].astype(float); bar=d['bar']; valid=d['limit_valid']; up=d['up']
O[~bar]=np.nan; C[~bar]=np.nan
def code(nm):
    m=[r for r in names if nm in r['code_name']]
    m=[r for r in m if r['code'].replace('.','').upper() in si]
    return [(r['code'].replace('.','').upper(),r['code_name']) for r in m]
# (date, name-substring, how, source quote)
T=[('2026-07-31','利欧','低吸','周五低吸的利欧'),('2026-07-31','顺钠','低吸','周五低吸顺钠'),('2026-08-03','风华高','低吸','今天预期就是要吸一把风华'),
('2026-08-03','宏和','地板','昨天宏和给地板我就爽买了'),('2026-08-03','岩山','埋伏','我埋伏的金桥和岩山'),('2026-08-03','金桥信','埋伏','我埋伏的金桥和岩山'),
('2026-08-04','华策影视','买','我去买的华策影视'),('2026-08-04','利欧','低吸','利欧我是3个点买的'),('2026-08-05','一鸣食品','MA5','一鸣食品五日线 底仓'),
('2026-08-06','传智','地板','我已经买了一笔传智/昨天地板买传智'),('2026-08-06','爱丽','买','0.2c爱丽'),('2026-08-07','凯文教育','挂单','挂4.8 买 凯文教育'),('2026-08-07','泛微','地板','泛微买地板'),
('2026-08-07','爱丽','地板','今天地板买点爱丽'),('2026-08-07','神农种业','避险','避险 买点 神农种业 晓程科技'),('2026-08-07','晓程科技','避险','避险 买点 神农种业 晓程科技'),
('2026-08-07','普联','MA5','普联ma5 符合买入做t'),('2026-08-13','百普赛斯','买','我买的百普赛斯'),('2026-08-14','南威软件','低吸','1个点买了点mini仓的南威软件'),
('2026-08-17','安孚科技','埋伏','我就买个安孚尝尝咸淡'),('2026-08-17','蓝盾','打板','我蓝盾挂的板砸'),('2026-08-17','亨通光电','买','光纤我买的亨通和特发'),('2026-08-17','特发信息','买','光纤我买的亨通和特发'),
('2026-08-17','川润','买','液冷我拿的川润'),('2026-08-18','东北制药','埋伏','东北制药 埋伏 越低越好'),('2026-08-24','长鑫','买','我买的长鑫'),('2026-08-25','海森药业','埋伏','海森药业 埋伏低吸'),
('2026-08-25','通鼎','MA5','ma5让吸的通鼎/通鼎昨天我也吸'),('2026-08-27','高新发展','低吸','明天去低吸高新发展'),('2026-08-27','财富趋势','买','我买的财富趋势'),('2026-08-27','透景生命','买','我今天医药真买的透景生命'),
('2026-08-27','沃特股份','打回','我打回来一个沃特'),('2026-08-31','杭州','x','skip'),('2026-08-31','太平洋','套利','我买的香菜 才通 太平洋这些套利'),('2026-09-04','金健米业','MA10','金健米业今天低吸确实是计划内的'),
('2026-09-07','特发信息','埋伏','埋伏一个特发信息吧'),('2026-09-07','芒果','低吸','早上2个点悬空s的芒果 然后低吸的'),('2026-09-08','寒武纪','加仓','寒武纪我继续加仓了'),('2026-09-09','北方长龙','买','我买的北方长龙'),
('2026-09-10','永鼎股份','低吸','永鼎我昨天早上吸了一笔'),('2026-09-11','剑桥科技','MA5','剑桥我买了点了'),('2026-09-11','黄河旋风','MA10','黄河旋风ma10'),('2026-09-18','沈阳机床','买','买了沈阳机床'),
('2026-09-18','中材科技','打板','中材我板砸的'),('2026-09-24','光电股份','埋伏','给2个埋伏等语料的票'),('2026-09-24','深纺织','埋伏','给2个埋伏等语料的票'),
('2026-10-22','亨通光电','抄底','买了点亨通，博弈一下暴跌的反弹'),('2026-10-23','华瓷','深水','我去买点深水的华瓷'),('2026-10-26','华瓷','地板','一会儿地板我撬开 我又去买华瓷'),
('2026-10-26','天奇','打板','我就是板砸了天奇'),('2026-10-27','正裕','地板','正裕工业-8到地板之间小仓位博弈'),('2026-10-28','多伦','地板','多伦都买的到地板附近')]
rows=[]
allret={}
for dt,nm,how,q in T:
    if how=='x': continue
    cs=code(nm)
    if len(cs)!=1: print('AMBIG',nm,cs[:5]); continue
    s,full=cs[0]; j=si[s]
    if dt not in days: print('nodate',dt); continue
    t=days.index(dt)
    r=dict(date=dt,name=full,code=s,how=how,quote=q,uplimit_day=bool(up[t,j]))
    for lab,(ex) in [('次日开',O[t+1:t+2]),('次日收',C[t+1:t+2]),('3日收',C[t+3:t+4])]:
        k={'次日开':1,'次日收':1,'3日收':3}[lab]; arr=O if lab=='次日开' else C
        if t+k>=len(days): r[lab]=np.nan; r[lab+'_mkt']=np.nan; continue
        x=arr[t+k,j]/C[t,j]-1
        m=np.nanmean(np.where(valid[t]&bar[t]&bar[t+k], arr[t+k]/C[t]-1, np.nan))
        r[lab]=x-0.002; r[lab+'_mkt']=m-0.002
    rows.append(r)
df=pd.DataFrame(rows)
for lab in ['次日开','次日收','3日收']: df[lab+'_超额']=df[lab]-df[lab+'_mkt']
pd.set_option('display.width',250)
show=df[['date','name','how','次日开','次日收','3日收','3日收_超额']].copy()
for c in show.columns[3:]: show[c]=(show[c]*100).round(1)
print(show.to_string(index=False))
print('N',len(df))
for lab in ['次日开','次日收','3日收']:
    x=df[lab].dropna(); e=df[lab+'_超额'].dropna(); m=df[lab+'_mkt'].dropna()
    print(f"{lab}: 平均{x.mean()*100:.2f}% 胜率{(x>0).mean()*100:.0f}% | 同期全市场{m.mean()*100:.2f}% | 超额{e.mean()*100:.2f}% t={e.mean()/(e.std()/np.sqrt(len(e))):.2f} 超额胜率{(e>0).mean()*100:.0f}% N={len(e)}")
low=df[df.how.isin(['低吸','地板','MA5','MA10','埋伏','深水','抄底','避险'])]
for lab in ['次日开','次日收','3日收']:
    e=low[lab+'_超额'].dropna(); print('低吸类',lab,f"超额{e.mean()*100:.2f}% t={e.mean()/(e.std()/np.sqrt(len(e))):.2f} N={len(e)}")
df.to_csv('j_self_trades.csv',index=False)
