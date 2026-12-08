"""#23-3 public ETF distribution schedules; price and cash events stay separate."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import html,json,re,sys
import pandas as pd
import requests

OUT=Path(__file__).resolve().parent
sys.path.insert(0,str(OUT))
from inputs import TARGETS,TZ,save


def tables(text):
    result=[]
    for block in re.findall(r'<table\b[^>]*>(.*?)</table>',text,re.S|re.I):
        rows=[]
        for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>',block,re.S|re.I):
            cells=[html.unescape(re.sub('<[^>]*>','',c)).replace('\xa0',' ').strip()
                for c in re.findall(r'<t[dh]\b[^>]*>(.*?)</t[dh]>',row,re.S|re.I)]
            if cells:rows.append(cells)
        if rows:result.append(rows)
    return result


def parse_dividends(text,symbol):
    events=[];split_rows=[];cash_table=False;no_cash=False
    for table in tables(text):
        heading='|'.join(table[0])
        if re.search(r'每(?:\d+)?份分红',heading) and '除息日' in heading:
            cash_table=True
            for row in table[1:]:
                if '暂无分红' in '|'.join(row):no_cash=True;continue
                dates=[m.group(0) for c in row for m in re.finditer(r'\d{4}-\d{2}-\d{2}',c)]
                amount=[c for c in row if '元' in c]
                if not dates or not amount:continue
                if len(dates)!=3:raise ValueError(f'{symbol}: distribution dates ambiguous {row}')
                values=re.findall(r'\d+(?:\.\d+)?',amount[0]);denom=re.search(r'每(\d+(?:\.\d+)?)份',amount[0])
                value=float(values[-1])/(float(denom.group(1)) if denom else 1.)
                events.append(dict(symbol=symbol,record_date=dates[0],ex_date=dates[1],payment_date=dates[2],
                    cash_dividend_cny_per_share=value,source='fundf10_cash_distribution_table'))
        elif '拆分' in heading or '折算' in heading:
            for row in table[1:]:
                dates=[m.group(0) for c in row for m in re.finditer(r'\d{4}-\d{2}-\d{2}',c)]
                ratios=[re.fullmatch(r'(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)',c) for c in row]
                ratios=[m for m in ratios if m]
                if dates:
                    if len(dates)!=1 or len(ratios)!=1:raise ValueError(f'{symbol}: ambiguous share split {row}')
                    ratio=ratios[0]
                    split_rows.append(dict(symbol=symbol,effective_date=dates[0],new_shares_per_old_share=float(ratio[2])/float(ratio[1]),
                        event_type=row[-2],source='fundf10_split_table',cells=row))
    if not cash_table:raise ValueError(f'{symbol}: distribution table missing')
    if not events and not no_cash:raise ValueError(f'{symbol}: no rows without explicit no-dividend message')
    return events,split_rows,no_cash


def one(symbol,out=OUT):
    folder=out/'sources';folder.mkdir(parents=True,exist_ok=True)
    p=folder/f'{symbol}-dividends.html';meta=p.with_suffix('.json')
    if not p.exists():
        url=f'https://fundf10.eastmoney.com/fhsp_{symbol[2:]}.html'
        r=requests.get(url,timeout=(6,20));r.raise_for_status();r.encoding='utf-8'
        p.write_text(r.text,encoding='utf8');save(meta,dict(source=url,observed_at=datetime.now(TZ).isoformat()))
    events,splits,empty=parse_dividends(p.read_text('utf8'),symbol)
    known_at=json.loads(meta.read_text('utf8'))['observed_at']
    for event in [*events,*splits]:
        event['known_at']=known_at;event['source_html']=str(p);event['known_at_basis']='first_actual_local_source_receipt'
    return symbol,events,splits,empty


def collect(out=OUT):
    symbols=[s for s,v in TARGETS.items() if v['tradable']]
    events=[];splits=[];coverage=[];errors={}
    def fetch(symbol):
        try:return one(symbol,out),None
        except (requests.RequestException,ValueError,IndexError) as exc:return symbol,str(exc)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for result,error in pool.map(fetch,symbols):
            if error:errors[result]=error;continue
            symbol,rows,split,empty=result;events.extend(rows);splits.extend(split)
            coverage.append(dict(symbol=symbol,events=len(rows),split_events=len(split),explicit_no_cash_dividend=empty,
                first_ex_date=min((r['ex_date'] for r in rows),default=None),last_ex_date=max((r['ex_date'] for r in rows),default=None)))
    pd.DataFrame(events,columns=['symbol','record_date','ex_date','payment_date','cash_dividend_cny_per_share','source',
        'known_at','source_html','known_at_basis']).to_csv(out/'etf_dividends.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame(coverage).to_csv(out/'dividend_coverage.csv',index=False,encoding='utf-8-sig')
    save(out/'etf_splits.json',splits);save(out/'dividend_collection.json',dict(errors=errors,coverage=coverage,generated_at=datetime.now(TZ).isoformat()))
    print(json.dumps(dict(events=len(events),splits=len(splits),coverage=coverage,errors=errors),ensure_ascii=False))


if __name__=='__main__':collect()
