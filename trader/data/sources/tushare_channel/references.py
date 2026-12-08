"""Export the existing comparison references with the QLIB research interpreter."""
from pathlib import Path
import sys
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
V=HERE/'validation'
WORK=HERE.parents[3]
sys.path.insert(0,str(WORK/'tournament'))
from market import Market,_limits


def export():
    market=Market('forward');daily=[];limits=[]
    for day in ['2020-08-03','2024-09-27','2026-09-30','2026-11-05']:
        frame=market.frame(day)
        for symbol in ['SZ000001','SH600000']:
            r=frame.loc[symbol];factor=float(r.factor)
            daily.append(dict(symbol=symbol,day=day,price_basis='local_qlib_normalized_divided_by_same_day_factor',
                              factor=factor,**{k:float(r[k])/factor for k in ['open','high','low','close']},
                              volume=float(r.volume),amount=float(r.amount)))
        if day=='2026-09-30':continue
        up=_limits(frame);down=_limits(frame,'lower')
        for symbol,r in frame.iterrows():
            factor=float(r.factor)
            if not symbol.startswith(('SH','SZ')) or not np.isfinite(factor) or factor<=0:continue
            st=bool(market.data['is_st'][market._dates[day],market._symbols[symbol]]) if day in market._dates and 'is_st' in market.data else None
            limits.append(dict(day=day,symbol=symbol,**{k:float(r[k])/factor for k in ['close','high','low','upper','lower']},
                               amount=float(r.amount),volume=float(r.volume),is_st=st,up=bool(up.loc[symbol]),down=bool(down.loc[symbol])))
    V.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(daily).to_csv(V/'local-daily-reference.csv',index=False)
    pd.DataFrame(limits).to_parquet(V/'local-limit-reference.parquet',index=False)
    print(dict(daily_rows=len(daily),limit_reference_rows=len(limits)))


if __name__=='__main__':export()
