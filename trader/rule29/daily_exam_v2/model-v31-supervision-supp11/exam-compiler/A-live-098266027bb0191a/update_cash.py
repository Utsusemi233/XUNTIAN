"""Extend #17's 511880 NAV cash series without changing its historical rows."""
import argparse
import csv
from datetime import datetime,timedelta,timezone
from decimal import Decimal
import json
from pathlib import Path
import re

import requests

HERE=Path(__file__).resolve().parent
OLD=HERE.parent/'tournament/p2_replay/diagnostics17/inputs/cash-511880.csv'
DATA=HERE/'data'
URL='https://fund.eastmoney.com/pingzhongdata/511880.js'
TZ=timezone(timedelta(hours=8))


def update(source=None):
    now=datetime.now(TZ)
    if source:
        source=Path(source);raw=source.read_bytes();observed=datetime.fromtimestamp(source.stat().st_mtime,TZ)
    else:
        response=requests.get(URL,timeout=(8,30));response.raise_for_status()
        raw=response.content;observed=datetime.now(TZ)
        source=DATA/'sources'/('511880-'+observed.strftime('%Y%m%dT%H%M%S')+'.js')
        source.parent.mkdir(parents=True,exist_ok=True);source.write_bytes(raw)
    text=raw.decode('utf8')
    if not re.search(r'var\s+fS_code\s*=\s*["\']511880["\']',text):raise ValueError('Wrong fund identity')
    def series(name):
        match=re.search(r'var\s+'+name+r'\s*=\s*(\[.*?\]);',text,re.S)
        if not match:raise ValueError('Missing NAV series')
        return json.loads(match.group(1),parse_float=Decimal)
    unit=series('Data_netWorthTrend');total=dict(series('Data_ACWorthTrend'))
    path=DATA/'cash-511880.csv';base=path if path.exists() else OLD
    with base.open(encoding='utf-8-sig',newline='') as stream:
        reader=csv.DictReader(stream);fields=list(reader.fieldnames);rows=list(reader)
    for field in ('known_at','observed_at'):
        if field not in fields:fields.append(field)
    for r in rows:
        r.setdefault('known_at',r['cash_return_available_by_date']+'T23:59:59.999999+08:00')
        r.setdefault('observed_at','')
    last=rows[-1]['date'];added=0;omitted=[]
    calendar_path=Path(json.loads((HERE.parent/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'))['provider'])/'calendars/day_future.txt'
    calendar=set(calendar_path.read_text('utf8').splitlines())
    for item in unit:
        date=datetime.fromtimestamp(item['x']/1000,TZ).date().isoformat()
        if date<=last or date>now.date().isoformat() or date not in calendar:continue
        prev=rows[-1];nav=Decimal(str(item['y']));cum=Decimal(str(total[item['x']]))
        change=nav-Decimal(prev['unit_nav_cny_per_share'])
        cumulative_change=cum-Decimal(prev['cumulative_nav_cny_per_share'])
        # New distributions need their actual notice; a NAV drop is not enough.
        if item.get('unitMoney') or abs(cumulative_change-change)>Decimal('0.00000001'):
            omitted.append(dict(date=date,reason='需实际分红/折算来源，未从净值跳变猜补'))
            break
        rate=change/Decimal(prev['unit_nav_cny_per_share'])
        available=(datetime.fromisoformat(date).date()+timedelta(days=1)).isoformat()
        known=max(observed,datetime.fromisoformat(available+'T23:59:59.999999+08:00'))
        past=[x for x in rows if x['cash_return_available_by_date']<date]
        record=dict(date=date,previous_nav_date=prev['date'],unit_nav_cny_per_share=str(nav),
            previous_unit_nav_cny_per_share=prev['unit_nav_cny_per_share'],cumulative_nav_cny_per_share=str(cum),
            cash_dividend_cny_per_share='0',cash_return=f'{rate:.12f}',cash_return_available_by_date=available,
            known_return_nav_date_at_open=past[-1]['date'] if past else '',
            cash_rate_known_at_open=past[-1]['cash_return'] if past else '',known_at=known.isoformat(),observed_at=observed.isoformat())
        rows.append(record);added+=1
    DATA.mkdir(parents=True,exist_ok=True)
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    meta=dict(source=URL,source_file=str(source),observed_at=observed.isoformat(),rows=len(rows),
              added=added,latest_nav_date=rows[-1]['date'],omitted=omitted,
              policy='保持#17历史NAV现金代理；新增期按实际取得钟与次日最迟公布钟较晚者，随后交易开盘入账；缺分红不猜补')
    (DATA/'cash-511880-source.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf8')
    return meta


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path);args=p.parse_args()
    print(json.dumps(update(args.source),ensure_ascii=False))
