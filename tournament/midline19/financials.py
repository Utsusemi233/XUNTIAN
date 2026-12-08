"""#23 prosperity: dated CSRC proxy groups, true parent NP, known versions only."""
from pathlib import Path
import json,sys
import numpy as np
import pandas as pd

LOCAL=Path(__file__).resolve().parent;HERE=LOCAL.parent
sys.path.insert(0,str(HERE));sys.path.insert(0,str(LOCAL))
from inputs import RESEARCH
from long_inputs import CSRC_TO_INDEX,INDEX
from market import Market,_active


def parent_growth(levels,latest,symbol):
    period=latest.get(symbol)
    if period is None:return np.nan
    current=levels.get((symbol,period));previous=levels.get((symbol,str(int(period[:4])-1)+period[4:]))
    return (current-previous)/abs(previous)*100 if current is not None and previous is not None and previous!=0 else np.nan


def build():
    cols=['symbol','period','NOTICE_DATE','version_available_date','PARENTNETPROFIT']
    data=pd.read_csv(RESEARCH/'research-ABCD/B/v2/financial_snapshots.csv.gz',usecols=cols).dropna(subset=cols)
    data['available_date']=data[['NOTICE_DATE','version_available_date']].max(axis=1)
    data=data.sort_values(['available_date','symbol','period']).to_dict('records')
    market=Market('replay');env=pd.read_parquet(HERE/'env_features.parquet');days=env.date.tolist()
    levels={};latest={};growth={};available={};rows=[];i=0
    for n,day in enumerate(days):
        changed=set()
        while i<len(data) and data[i]['available_date']<day:
            r=data[i];s=r['symbol'];period=r['period'];levels[s,period]=float(r['PARENTNETPROFIT'])
            latest[s]=max(period,latest.get(s,period));changed.add(s);available[s]=r['available_date'];i+=1
        for symbol in changed:growth[symbol]=parent_growth(levels,latest,symbol)
        f=market.frame(day);f=f.loc[_active(f)].copy()
        f['sector_index']=f.industry.astype(str).str[:3].map(CSRC_TO_INDEX)
        f['parent_yoy']=f.index.to_series().map(growth);f['profit_period']=f.index.to_series().map(latest)
        f['profit_available_date']=f.index.to_series().map(available)
        for symbol in INDEX:
            group=f.loc[f.sector_index.eq(symbol)];known=group.loc[group.parent_yoy.notna()]
            rows.append(dict(day=day,symbol=symbol,median_parent_yoy_pct=float(known.parent_yoy.median()) if len(known) else np.nan,
                known_parent_yoy=len(known),known_classified_members=len(group),
                coverage=float(len(known)/len(group)) if len(group) else np.nan,
                oldest_report_period=known.profit_period.min() if len(known) else None,
                newest_report_period=known.profit_period.max() if len(known) else None,
                max_available_date=known.profit_available_date.max() if len(known) else None,
                membership_basis='dated_CSRC_TO_INDEX_proxy_NOT_exact_CSI_constituents',
                profit_basis='latest_known_cumulative_parent_NP_vs_same_period_prior_year_abs_base; both versions known before date'))
        if n%400==0:print(json.dumps(dict(stage='parent_profit',day=day,records=i)),flush=True)
    result=pd.DataFrame(rows);result.to_parquet(LOCAL/'industry_profit.parquet',index=False)
    result.assign(year=result.day.str[:4]).groupby(['year','symbol']).agg(days=('day','size'),
        supported_days=('median_parent_yoy_pct','count'),mean_coverage=('coverage','mean')).to_csv(LOCAL/'profit_coverage_by_year.csv',encoding='utf-8-sig')
    print(result.loc[result.day.eq(days[-1]),['symbol','median_parent_yoy_pct','known_parent_yoy','known_classified_members']].to_string(index=False),flush=True)


if __name__=='__main__':build()
