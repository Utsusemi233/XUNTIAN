"""Seven issuer-PDF inspections; price-based notionals are estimates only."""
from pathlib import Path
import json,re
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
# Plan quantities transcribed from the marked original PDF table cells.
QUANTITIES={
 '1225610721':([659380],[1]),
 '1225613031':([1116000],[1]),
 '1225626410':([1045000],[1]),
 '1225630301':([749971,450935,400180,399457,399457],[2]),
 '1225631919':([4182908],[1]),
 '1225650190':([1623278,1623278],[1,2]),
 '1225651920':([856471],[1]),
}
def main():
    docs=json.loads((HERE/'sell-original-candidates.json').read_text(encoding='utf8'))
    inventory=pd.read_csv(HERE/'observed-plan-inventory.csv.gz',dtype={'id':str}).set_index('id')
    with np.load(WORK/'handoff/claude/daily_ohlc.npz') as z:
        days=z['days'];symbols=z['symbols'];close=z['close'];factor=z['factor']
    di={d:i for i,d in enumerate(days)};si={s:i for i,s in enumerate(symbols)}
    out=[]
    for item in docs:
        if item['status']!='ok':continue
        r=inventory.loc[item['id']];quantities,pages=QUANTITIES[item['id']]
        pages_doc=json.loads((HERE/'sell-original-text'/f"{item['id']}.json").read_text(encoding='utf8'))['pages']
        text=''.join(re.sub(r'\s+','',p['text']) for p in pages_doc)
        floating=bool(re.search(r'(?:根据|依据).{0,18}市场.{0,20}价格.{0,12}确定|二级市场价格及交易方式确定',text))
        i=di.get(r.disclosure_date);j=si.get(r.symbol);price=None
        if i is not None and j is not None and np.isfinite(close[i,j]) and np.isfinite(factor[i,j]) and factor[i,j]>0:
            price=float(close[i,j]/factor[i,j])
        shares=sum(quantities)
        out.append(dict(id=item['id'],symbol=r.symbol,disclosure_date=r.disclosure_date,url=r.url,
            repeat_disclosure=bool(item['repeat']),quantity_shares=shares,quantity_components='|'.join(map(str,quantities)),
            quantity_pdf_pages='|'.join(map(str,pages)),quantity_type='计划数量合计' if item['id']=='1225630301' else '计划数量上限',
            price_disclosure='随市场价格确定' if floating else '需人工复核',disclosed_amount_upper_yuan=None,
            disclosure_day_raw_close_yuan=price,
            estimate_yuan=shares*price if price is not None else None,
            estimate_description='股数×披露日未复权收盘价；不是公告披露金额或未来成交额'))
    data=pd.DataFrame(out);data.to_csv(HERE/'sell-original-inspection.csv',index=False,encoding='utf-8-sig')
    print('inspected',len(data),'unfixed_price',int((data.price_disclosure=='随市场价格确定').sum()),
          'disclosed_amount',int(data.disclosed_amount_upper_yuan.notna().sum()),
          'estimates',int(data.estimate_yuan.notna().sum()),flush=True)

if __name__=='__main__':main()
