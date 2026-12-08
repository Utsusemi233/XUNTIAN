"""Decode published exchange events, preserving complete-range receipt evidence."""
from hashlib import sha256
import json
from pathlib import Path
import re

import pandas as pd

HERE=Path(__file__).resolve().parent


def _received(meta,cutoff,status):
    success=meta.get('status')==status if 'status' in meta else meta.get('http_status')==200
    return success and bool(meta.get('received_at')) and pd.Timestamp(meta['received_at'])<=cutoff


def read_events(days,cutoff):
    events=[];coverage={};sources=[]
    for board,prefix in [('sse_main','sse-trade-public-'),('sse_star','sse-star-trade-public-')]:
        covered=[]
        for day in days:
            path=HERE/'evidence'/(prefix+day.replace('-','')+'.json');receipt=path.with_suffix('.receipt.json')
            if not path.exists() or not receipt.exists():continue
            meta=json.loads(receipt.read_text('utf-8'))
            if not _received(meta,cutoff,'parsed'):continue
            raw=json.loads(path.read_text('utf-8'))
            if raw.get('actionErrors') or raw.get('fieldErrors'):continue
            data=raw.get('pageHelp',{}).get('data')
            if not isinstance(data,list):continue
            source=dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),received_at=meta['received_at'],
                        url=meta['url'],query_day=day,rows=len(data))
            sources.append(source);covered.append(day)
            mapping={'1':'ordinary_up','2':'ordinary_down',**{x:'severe_'+('up' if x in ('Z3','Z5','Z7') else 'down') for x in ('Z3','Z4','Z5','Z6','Z7','Z8')}} if board=='sse_main' else {
                '5':'ordinary_up','6':'ordinary_down',**{str(x):'severe_'+('up' if x in (7,9,11) else 'down') for x in range(7,13)}}
            for row in data:
                ref=str(row.get('refType',''));kind=mapping.get(ref)
                if board=='sse_main' and ref=='15':kind='exempt_no_price_limit'
                if not kind:continue
                published=str(row.get('fileDate') or row.get('tradeDate') or '')
                if published!=day.replace('-',''):continue
                events.append(dict(symbol='SH'+row['secCode'],publication_day=day,kind=kind,native_reason_code=ref,
                    period_start=row.get('abnormalStart') or row.get('unnormalStartDate'),
                    period_end=row.get('abnormalEnd') or row.get('unnormalEndDate'),
                    published_value_raw=row.get('secValue',row.get('secIndct')),source=source))
        coverage[board]=dict(complete=set(covered)==set(days),requested_days=list(days),covered_days=covered)

    options=[]
    for path in (HERE/'evidence').glob('szse-public-*.rows.json'):
        tag=path.name[:-len('.rows.json')];receipt=path.parent/(tag+'.receipt.json');page=path.parent/(tag+'-page1.json')
        if not receipt.exists() or not page.exists():continue
        meta=json.loads(receipt.read_text('utf-8'));params=meta.get('params',{})
        if _received(meta,cutoff,'received') and params.get('txtStart','9999')<=max(days) and params.get('txtEnd','')>=min(days):
            page_receipt=page.with_suffix('.receipt.json')
            if page_receipt.exists() and not _received(json.loads(page_receipt.read_text('utf8')),cutoff,'received'):continue
            options.append((meta['received_at'],path,receipt,page))
    selected={}
    for _,path,receipt,page in sorted(options,key=lambda x:pd.Timestamp(x[0])):
        meta=json.loads(receipt.read_text('utf-8'))
        if meta.get('received_at') and pd.Timestamp(meta['received_at'])<=cutoff:
            rows=json.loads(path.read_text('utf-8'))[1:]
            expected=json.loads(page.read_text('utf-8'))[0]['metadata']['recordcount']
            data=[{re.sub(r'\d+$','',x['cell']):x['value'] for x in row} for row in rows]
            if len(data)!=int(expected):continue
            source=dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),received_at=meta['received_at'],
                        url=meta['url'],rows=len(data),expected_record_count=expected)
            sources.append(source)
            for day in days:
                if meta['params']['txtStart']<=day<=meta['params']['txtEnd']:
                    selected[day]=([r for r in data if r.get('A')==day],source)
    for day,(data,source) in selected.items():
        for row in data:
            reason=row.get('F','');kind=None
            if reason.startswith('严重异常期间'):
                if '涨幅偏离值累计达到' in reason:kind='severe_up'
                elif '跌幅偏离值累计达到' in reason:kind='severe_down'
            elif reason.startswith('异常期间价格'):
                if '涨幅偏离值累计达到' in reason:kind='ordinary_up'
                elif '跌幅偏离值累计达到' in reason:kind='ordinary_down'
            elif reason=='无价格涨跌幅限制':kind='exempt_no_price_limit'
            elif reason=='退市整理期':kind='exempt_delisting'
            if kind and row['A'] in days:
                events.append(dict(symbol='SZ'+row['B'],publication_day=row['A'],kind=kind,
                    published_reason=reason,period_start=None,period_end=None,source=source))
    coverage['szse']=dict(complete=set(selected)==set(days),requested_days=list(days),covered_days=sorted(selected))
    unique={json.dumps({k:v for k,v in x.items() if k!='source'},sort_keys=True,ensure_ascii=False):x for x in events}
    return dict(events=list(unique.values()),coverage=coverage,sources=sources)
