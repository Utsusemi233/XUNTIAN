"""Public plan bounds and point-in-time share-price notionals.

The universe is the existing (21-day-deduplicated) announcement index, not a
claim of complete exchange coverage. Missing bounds remain NaN. Only a plan's
quantity cap is priced; actual-sale amounts and per-share prices are not caps.
"""
from __future__ import annotations

import argparse
import bisect
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone, timedelta
import importlib.util
import io
import html
import json
import logging
from pathlib import Path
import re
import sys
import time
import unicodedata
from threading import Lock

import numpy as np
import pandas as pd
import requests

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1]
BASE = WORK / 'private/research/market-patterns-20261105'
RAW = HERE / 'raw-plans'
D_TEXT = BASE / 'research-ABCD/D/v2/text'
OUTPUT = HERE / 'plan-amounts.csv.gz'
TZ = timezone(timedelta(hours=8))
NUM = r'[\d,]+(?:\.\d+)?'
UPPER = r'(?:不超过|不超出|不多于|不高于|至多|最多|上限(?:为|不超过)?|最高(?:为)?)'
LOWER = r'(?:不低于|不少于|不小于|至少|最低(?:为)?|下限(?:为)?)'
SHARE_BOUND = re.compile(UPPER + r'[:：]?(?:合计)?(?:本?公司(?:的)?股份)?(' + NUM + r')(亿股|万股|股)')
MONEY = re.compile(r'(' + NUM + r')(亿元|万元|元)(?![/／每股])')
logging.getLogger('pypdf').setLevel(logging.ERROR)
CNINFO_URL = 'https://www.cninfo.com.cn/new/hisAnnouncement/query'
CNINFO_HEADERS = {'User-Agent':'Mozilla/5.0','Referer':'https://www.cninfo.com.cn/'}
CNINFO_MAP = {}
USE_CNINFO_ONLY = False
PDF_TABLE_LOCK = Lock()


def compact(raw):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', raw or '')).replace('，', ',')


def planned(title):
    if re.search(r'首次回购|进展|实施|结果|完成|届满|终止|取消|调整|变更|补充|更正|延期|达到|超过1%', title):
        return False
    return bool(re.search(r'方案|报告书|预案|提议|拟回购|计划|预披露', title))


def value(number, unit):
    return float(number.replace(',', '')) * {'股': 1, '万股': 1e4, '亿股': 1e8,
                                             '元': 1, '万元': 1e4, '亿元': 1e8}[unit]


def overview(text):
    """Issuer summaries precede the numbered sections and their duplicate tables."""
    end = re.search(r'(?:一[、.．]|一[)）]|\(一\))', text)
    return text[:end.start()] if end and end.start() > 100 else ''


def quantity_candidates(text):
    out = []
    fixed = re.compile(r'(?:本次)?拟减持(?:股份)?(?:数量)?(?:为|:)?('+NUM+r')(亿股|万股|股)')
    matches = sorted(list(SHARE_BOUND.finditer(text))+list(fixed.finditer(text)), key=lambda m:m.start())
    for m in matches:
        before = text[max(0, m.start()-125):m.start()]
        # An upper bound on a holding, a pledge, a 90-day statutory cap, or an
        # IPO promise is not the announced plan's quantity cap.
        anchor = before.rfind('减持')
        is_fixed = m.re is fixed
        if not is_fixed and (anchor < 0 or len(before)-anchor > 100):
            continue
        near = before[anchor:]
        if re.search(r'每年|任意连续|连续90|九十|承诺|质押|解禁|解除限售|已减持|累计减持|实际减持', before[-100:]):
            continue
        if re.search(r'价格|金额', near) and not re.search(r'数量|股份|股数', near):
            continue
        amount = value(*m.groups())
        if not 1 <= amount <= 2e10:
            continue
        # A generic "不超过X股" can be the table's mode-specific duplicate.
        sentence_start = max(text.rfind('。',0,m.start()), text.rfind(';',0,m.start()), text.rfind('；',0,m.start()))
        sentence = text[sentence_start+1:m.start()]
        single_mode=bool(re.search(r'集中竞价|竞价交易',sentence)) != bool(re.search(r'大宗交易',sentence))
        mode_paragraph=single_mode and bool(re.match(r'(?:(?:其中|具体如下)[:,]?)?(?:\d+[、.]?)?(?:通过|采取|以)',sentence))
        mode = bool(re.search(r'(?:竞价交易|大宗交易|集中竞价)减持[,，:]$', before[-24:]))
        if re.search(r'采取(?:集中竞价|大宗交易)(?:方式)?减持(?:本?公司股份)?$',before[-50:]):
            mode = True
        if '其中' in sentence[-180:] and ('集中竞价' in sentence[-65:]) != ('大宗交易' in sentence[-65:]):
            mode = True
        total = bool(re.search(r'(?:合计|总计|共计|累计|共同|共)减持.{0,35}$|减持.{0,20}(?:合计|总计|共计|总数|总量).{0,12}$', before[-65:]))
        out.append(dict(value=amount, unit=m[2], pos=m.start(), end=m.end(), mode=mode,
                        total=total, sentence=sentence_start,
                        mode_paragraph=mode_paragraph,
                        quote=text[max(0, m.start()-150):m.end()+100]))
    # A total followed by "其中" remains the total even when its second mode
    # starts a new sentence. Reset at a new named/numbered holder's plan.
    for n,c in enumerate(out):
        local=text[max(c['sentence']+1,c['pos']-300):c['pos']]
        if not re.search(r'集中竞价|大宗交易|竞价交易',local):
            continue
        for prior in reversed(out[:n]):
            middle=text[prior['end']:c['pos']]
            detail=re.search(r'其中|具体如下|具体包括',middle)
            direct_mode=c['mode_paragraph'] and prior['total'] and not prior['mode']
            if prior['value'] < c['value'] or not (detail or direct_mode):
                continue
            tail=middle[detail.end():] if detail else middle
            if re.search(r'(?:\d+[、.](?:直接)?(?:持有|持本|持公司|股东|公司董事)|先生|女士|股东名称).{0,100}(?:计划|拟)',tail):
                continue
            c['mode']=True
            prior['total']=True
            break
    return out


def combine_quantities(candidates, summary=False):
    if not candidates:
        return np.nan, '', 'quantity_not_found'
    # Identical repeated wording in a summary/table is not a second shareholder.
    unique = []
    for c in candidates:
        if not any(c['value'] == x['value'] and c['sentence'] == x['sentence'] for x in unique):
            unique.append(c)
    main = unique
    if any(x['total'] and not x['mode'] for x in unique):
        main = [x for x in unique if not x['mode']] or unique
    totals = [x for x in main if x['total']]
    if totals:
        # A stated overall total commonly accompanies its mode components. If
        # several named holders each have a total, retain the separate totals.
        largest = max(totals, key=lambda x: x['value'])
        others = [x for x in main if x is not largest]
        remainder = sum(x['value'] for x in others)
        if len(totals) == 1 and (not others or abs(largest['value']-remainder) <= max(1,largest['value']*1e-5)):
            return largest['value'], largest['quote'], 'quantity_explicit_total'
        if len(totals) > 1 and summary:
            vals = [x['value'] for x in totals]
            if abs(max(vals)-(sum(vals)-max(vals))) <= max(1,max(vals)*1e-5) and len(vals) > 2:
                return largest['value'], largest['quote'], 'quantity_explicit_total'
    if summary:
        # The overview contains each announced holder once. Equal caps for
        # different holders are retained when separated in the overview.
        return sum(x['value'] for x in main), ' | '.join(x['quote'] for x in main), 'quantity_summary_components'
    vals = {x['value'] for x in main}
    if len(vals) == 1:
        return main[0]['value'], main[0]['quote'], 'quantity_unique_bound'
    # Body tables contain plan, per-mode and repeated numbers. Without an
    # unambiguous total or an overview, do not sum them speculatively.
    return np.nan, ' | '.join(x['quote'] for x in main)[:1800], 'quantity_ambiguous'


def current_plan_body(text,prefer_numbered=True):
    if prefer_numbered:
        start = re.search(r'二[、.．](?:本次)?(?:集中竞价)?(?:股份)?减持(?:股份)?(?:计划|的主要内容)', text)
        if not start:start=re.search(r'减持计划的主要内容',text)
    else:
        start=re.search(r'二[、.．](?:本次)?(?:股份)?减持(?:股份)?计划|二[、.．]本次减持|减持计划的主要内容',text)
    body = text[start.start():] if start else text
    end = re.search(r'三[、.．]|相关(?:股东|主体).{0,15}承诺|此前.{0,30}承诺', body)
    return body[:end.start()] if end else body


def pdf_plan_table_cap(pdf_path):
    # PyMuPDF's table finder uses shared intermediate table state.
    with PDF_TABLE_LOCK:
        return _pdf_plan_table_cap(pdf_path)


def _pdf_plan_table_cap(pdf_path):
    """Read only the labelled plan-quantity column, including a page continuation."""
    if not pdf_path or not Path(pdf_path).exists():
        return np.nan,''
    import pymupdf
    values=[];quotes=[];column=None;width=None;last_page=None
    with pymupdf.open(pdf_path) as pdf:
        for page_no,page in enumerate(pdf,1):
            for table in page.find_tables().tables:
                rows=table.extract()
                if not rows:continue
                header=[compact(x) for x in rows[0]]
                columns=[j for j,s in enumerate(header) if re.search(r'计划减持数(?:量)?\(股\)',s)]
                if len(columns)==1:
                    column=columns[0];width=len(header);data=rows[1:]
                elif column is not None and len(rows[0])==width and last_page==page_no-1:
                    data=rows
                else:
                    continue
                for cells in data:
                    if len(cells)!=width:continue
                    cell=compact(cells[column])
                    numbers=re.findall(r'('+NUM+r')(亿股|万股|股)',cell)
                    if len(numbers)!=1:continue
                    v=value(*numbers[0])
                    if not 1<=v<=2e10:continue
                    values.append(v)
                    quotes.append('PDF第'+str(page_no)+'页计划减持数量列:'+compact(cells[0])+' '+cell)
                last_page=page_no
    return (sum(values),' | '.join(quotes)) if values else (np.nan,'')


def resolve_summary_unit_conflict(text,head,candidates,pdf_path):
    # Compare a stated cap with explicit holdings only to identify a unit
    # contradiction. Never correct a unit or infer shares from a percentage.
    holding_rx=re.compile(r'(?:合计)?持有(?:本?公司)?(?:A股)?(?:股份|股票)('+NUM+r')(亿股|万股|股)')
    holdings=[value(*m.groups()) for m in holding_rx.finditer(head)]
    if not holdings:return None
    ceiling=max(holdings)
    contradictory=[c for c in candidates if c['unit']=='万股' and c['value']/1e4>=1e5 and c['value']>100*ceiling]
    if not contradictory:return None
    body=current_plan_body(text)
    totals=[c for c in quantity_candidates(body) if c['total'] and not c['mode'] and c['value']<=100*ceiling]
    alternatives=[]
    if totals and len({c['value'] for c in totals})==1:
        alternatives.append((totals[0]['value'],totals[0]['quote']))
    table_value,table_quote=pdf_plan_table_cap(pdf_path)
    if np.isfinite(table_value) and table_value<=100*ceiling:
        alternatives.append((table_value,table_quote))
    amounts={v for v,_ in alternatives}
    contradiction='摘要单位冲突:'+contradictory[0]['quote']
    if len(amounts)==1:
        return alternatives[0][0],alternatives[0][1]+' | '+contradiction,'quantity_explicit_body_resolves_unit_conflict'
    return np.nan,contradiction,'quantity_unit_conflict_unresolved'


def extract_shares(text,pdf_path=None):
    head = overview(text)
    candidates = quantity_candidates(head) if head else []
    if candidates:
        # Shenzhen notices may repeat the entire special-notice summary in the
        # receipt narrative before section one. Keep the summary once.
        receipt=re.search(r'(?:本公司|公司)(?:于近日|近日|于20\d{2}年\d{1,2}月\d{1,2}日)?(?:收到|接到)',head)
        if receipt and receipt.start()>candidates[0]['pos'] and re.search(r'特别提示|重要内容提示',head):
            head=head[:receipt.start()]
            candidates=quantity_candidates(head)
        conflict=resolve_summary_unit_conflict(text,head,candidates,pdf_path)
        if conflict is not None:
            return conflict
        return combine_quantities(candidates, summary=True)
    # Limit the fallback to the current plan's section, before promises and
    # historical dealings. This avoids treating earlier plans as new supply.
    body=current_plan_body(text,prefer_numbered=False)
    return combine_quantities(quantity_candidates(body))


def extract_plan_table(raw):
    # Preserve a boundary between the share and percentage cells. Compacting a
    # table first would turn "1,045,000 1%" into an apparent 10,450,001 shares.
    spaced = re.sub(r'(?<=\d)\s+(?=\d)', '§', unicodedata.normalize('NFKC',raw))
    text = compact(spaced)
    start = re.search(r'二[、.．](?:本次)?(?:股份)?减持(?:股份)?计划|二[、.．]本次减持', text)
    if not start:
        return np.nan, '', 'quantity_table_not_found'
    body = text[start.start():]
    end = re.search(r'\(一\)|三[、.．]|股东此前', body)
    if end:
        body = body[:end.start()]
    if not re.search(r'计划减持数量|计划减持数', body):
        return np.nan, '', 'quantity_table_not_found'
    rx = re.compile(r'(?<![\d.%])('+NUM+r')(?:股)?§('+NUM+r')%')
    hits = []
    for m in rx.finditer(body):
        v = float(m[1].replace(',',''))
        pct = float(m[2].replace(',',''))
        if not (1 <= v <= 2e10 and 0 <= pct <= 100):
            continue
        context = body[max(0,m.start()-55):m.end()+65]
        hits.append((v, context, '合计' in body[max(0,m.start()-10):m.start()]))
    if not hits:
        return np.nan, '', 'quantity_table_not_found'
    totals = [x for x in hits if x[2]]
    if len(totals) == 1:
        return totals[0][0], totals[0][1].replace('§',' '), 'quantity_table_total'
    return sum(x[0] for x in hits), ' | '.join(x[1].replace('§',' ') for x in hits), 'quantity_table_components'


def extract_money(text, category):
    """Select planned aggregate monetary bounds, never prices or actual spend."""
    wanted = UPPER if category == '减持' else LOWER
    rx = re.compile(wanted + r'[:：]?(?:\(含\))?(?:人民币|人民)?(' + NUM + r')(亿元|万元|元)(?![/／每股])')
    hits = []
    for m in rx.finditer(text):
        start = max(text.rfind('。', 0, m.start()), text.rfind('；', 0, m.start()), m.start()-170)
        end = min([p for p in (text.find('。', m.end()), text.find('；', m.end()), m.end()+100) if p >= 0])
        clause = text[start+1:end]
        before = text[max(start+1, m.start()-100):m.start()]
        monetary_anchor=bool(re.search(r'金额|资金|增持总额|回购总额',before) or
            re.search(r'(?:拟|计划)以.{0,12}$',before) or
            re.search(category+r'(?:股份)?(?:合计)?(?:不少于|不低于|不超过|为)?$',before))
        if category not in clause or not monetary_anchor:
            continue
        if re.search(r'已(?:累计)?(?:增持|回购|减持)|累计(?:增持|回购|减持)|实际(?:增持|回购|减持)', before[-65:]):
            continue
        if not re.search(r'拟|计划|本次|方案|提议|资金总额|回购金额|增持金额', clause):
            continue
        if re.search(r'港元|港币|美元|欧元', clause):
            continue
        v = value(*m.groups())
        if 1e3 <= v <= 1e12:
            hits.append((v, clause))
    if not hits:
        # A range whose first amount carries no unit: "金额5,000-10,000万元".
        rx = re.compile(r'(?:'+category+r').{0,12}(?:金额|资金总额).{0,15}?('+NUM+r')(亿元|万元|元)?(?:至|到|[-—~～])(?:人民币)?('+NUM+r')(亿元|万元|元)')
        for m in rx.finditer(text):
            if '约' in m[0][:m.start(1)-m.start()]:
                continue
            a, b = value(m[1], m[2] or m[4]), value(m[3], m[4])
            if 1e3 <= a <= b <= 1e12:
                hits.append((b if category == '减持' else a, text[max(0,m.start()-50):m.end()+80]))
    unique = {v for v, q in hits}
    if len(unique) == 1:
        return hits[0][0], hits[0][1], 'money_explicit_bound'
    # Conflicting bounds often refer to different plans/holders. Preserve them
    # for review rather than silently choosing the largest or summing repeats.
    return np.nan, ' | '.join(q for _, q in hits)[:1800], 'money_ambiguous' if hits else 'money_not_found'


def extract_document(doc, category, title=''):
    raw = '\n'.join(p['text'] for p in doc.get('pages', []))
    text = compact(raw)
    result = dict(shares_upper=np.nan, sell_upper_yuan=np.nan,
                  sell_upper_yuan_est=np.nan, buyback_lower_yuan=np.nan,
                  increase_lower_yuan=np.nan, quote='', plan_anchor_date=None)
    if len(text) < 100:
        return {**result, 'extraction_status': 'insufficient_text'}
    if re.search(r'再次披露|重新披露|重[新复]公告', title):
        return {**result, 'extraction_status': 'repeat_disclosure_excluded'}
    # The existing title filter can admit a notice whose headline conceals a
    # completed plan. Its historical cap must not become a new plan.
    if re.search(r'计划.{0,8}(?:完成|结束|届满)', title):
        return {**result, 'extraction_status': 'completed_plan_excluded'}
    money, quote, mstatus = extract_money(text, category)
    if category == '减持':
        shares, q, status = extract_shares(text,doc.get('_local_pdf'))
        if not np.isfinite(shares) and status!='quantity_unit_conflict_unresolved':
            table_shares, table_q, table_status = extract_plan_table(raw)
            if np.isfinite(table_shares):
                shares, q, status = table_shares, table_q, table_status
        result.update(shares_upper=shares, sell_upper_yuan=money,
                      quote=('金额: '+quote+' | ' if np.isfinite(money) else '')+q,
                      extraction_status=status if np.isfinite(shares) else status+';'+mstatus)
        if status=='quantity_unit_conflict_unresolved':
            result['sell_upper_yuan']=np.nan
    else:
        result['buyback_lower_yuan' if category == '回购' else 'increase_lower_yuan'] = money
        result.update(quote=quote, extraction_status=mstatus)
    if category == '回购':
        dates=[]
        date_rx=r'(20\d{2})年(\d{1,2})月(\d{1,2})日'
        for m in re.finditer(date_rx,text[:6000]):
            context=text[max(0,m.start()-55):m.end()+140]
            if not (re.search(r'董事会|股东大会',context) and '审议通过' in context and '回购' in context):
                continue
            try:dates.append(datetime(*map(int,m.groups())).date().isoformat())
            except ValueError:pass
        result['plan_anchor_date']=max(dates) if dates else None
    return result


def calendar_clocks():
    sys.path.insert(0, str(WORK/'tournament'))
    from event_source import _historical, _calendar
    _, events = _historical()
    clocks = {(r['symbol'], r['category'], r['id']): r['visible_at'] for r in events}
    return _calendar(), clocks


def time_fields(day, timestamp, calendar):
    if timestamp:
        dt = datetime.fromisoformat(timestamp.replace('Z', '+00:00')).astimezone(TZ)
        date = dt.date().isoformat()
        usable = bisect.bisect_left(calendar, date)
        if usable < len(calendar) and calendar[usable] == date and (dt.hour, dt.minute, dt.second, dt.microsecond) > (20, 10, 0, 0):
            usable += 1
        price_pos = bisect.bisect_right(calendar, date)-1 if (dt.hour, dt.minute, dt.second) >= (15, 0, 0) else bisect.bisect_left(calendar, date)-1
        clock = 'exact_disclosure_time'
    else:
        usable = bisect.bisect_right(calendar, day)
        price_pos = bisect.bisect_left(calendar, day)-1
        clock = 'date_only_next_session'
    return dict(disclosure_at=timestamp or day,
                usable_session=calendar[usable] if usable < len(calendar) else None,
                price_cutoff_day=calendar[price_pos] if price_pos >= 0 else None,
                source_clock=clock)


def existing_document(ident):
    for path in (RAW/f'{ident}.json', D_TEXT/f'{ident}.json'):
        if path.exists():
            doc=json.loads(path.read_text(encoding='utf8'))
            pdf=RAW/f'{ident}.pdf'
            if pdf.exists():doc['_local_pdf']=str(pdf)
            return doc, str(path)
    return None, ''


def title_key(title):
    return re.sub(r'^[^:：]*[:：]', '', compact(re.sub(r'<[^>]*>', '', title))).replace('*','')


def cninfo_page(query, page, begin='2020-08-01', end='2026-11-04'):
    if page > 100:
        raise ValueError('cninfo search silently repeats page one above page 100; split dates')
    key = query.replace(' ','_')
    period='' if (begin,end)==('2020-08-01','2026-11-04') else f'{begin}_{end}-'
    path = RAW/f'cninfo-index-{period}{key}-{page:04d}.json'
    if path.exists():
        return json.loads(path.read_text(encoding='utf8'))
    response = requests.post(CNINFO_URL, data={'pageNum':str(page),'pageSize':'30',
        'column':'szse','tabName':'fulltext','plate':'','stock':'','searchkey':query,
        'secid':'','category':'','trade':'','seDate':f'{begin}~{end}',
        'sortName':'time','sortType':'asc','isHLtitle':'false'},
        headers=CNINFO_HEADERS, timeout=(7,28))
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload.get('announcements'), list):
        raise ValueError('cninfo index not a list')
    path.write_text(json.dumps(payload,ensure_ascii=False),encoding='utf8')
    return payload


def collect_cninfo_index(workers=4):
    queries = ['减持 计划','减持 预披露','回购 方案','回购 报告书','回购 提议','回购 预案','增持 计划','增持 预披露']
    jobs = []
    def partition(q,begin,end):
        first=cninfo_page(q,1,begin,end)
        count=first['totalAnnouncement']
        if count>3000:
            a,b=date.fromisoformat(begin),date.fromisoformat(end)
            mid=a+timedelta(days=(b-a).days//2)
            if mid<a or mid>=b:
                raise ValueError('cninfo single-day result exceeds 3000')
            partition(q,begin,mid.isoformat())
            partition(q,(mid+timedelta(days=1)).isoformat(),end)
        else:
            print('cninfo partition',q,begin,end,count,flush=True)
            jobs.extend((q,i,begin,end) for i in range(2,(count+29)//30+1))
    for q in queries:
        partition(q,'2020-08-01','2026-11-04')
    failed = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        fs = {pool.submit(cninfo_page,q,i,begin,end):(q,i,begin,end) for q,i,begin,end in jobs}
        for n,f in enumerate(as_completed(fs),1):
            try:f.result()
            except Exception as exc:failed.append((*fs[f],type(exc).__name__))
            if n%200==0:print('cninfo index pages',n,'/',len(jobs),'failed',len(failed),flush=True)
    print('cninfo index completed',len(jobs)-len(failed),'failures',failed[:10],flush=True)


def load_cninfo_mapping(records):
    bydate = {}
    unique = {}
    for path in RAW.glob('cninfo-*.json'):
        for row in json.loads(path.read_text(encoding='utf8')).get('announcements') or []:
            if not planned(row['announcementTitle']):
                continue
            day = datetime.fromtimestamp(row['announcementTime']/1000,TZ).date().isoformat()
            title = re.sub(r'<[^>]*>','',row['announcementTitle'])
            cats = [c for c in ('减持','回购','增持') if c in title]
            if len(cats) != 1:
                continue
            row = {**row, 'category':cats[0], 'day':day, 'plain_title':title}
            unique[row['announcementId']] = row
    for row in unique.values():
        bydate.setdefault((row['secCode'],row['day'],row['category']),[]).append(row)
    matched = {}
    for r in records:
        candidates = bydate.get((r['symbol'][2:],r['day'],r['category']),[])
        key = title_key(r['title'])
        exact = [x for x in candidates if title_key(x['plain_title'])==key or
                 key.endswith(title_key(x['plain_title'])) or title_key(x['plain_title']).endswith(key)]
        choice = exact[0] if len(exact)==1 else None
        if not choice:
            day=date.fromisoformat(r['day'])
            near=[]
            for delta in (-1,):
                near.extend(bydate.get((r['symbol'][2:],(day+timedelta(days=delta)).isoformat(),r['category']),[]))
            exact=[x for x in near if title_key(x['plain_title'])==key or
                key.endswith(title_key(x['plain_title'])) or title_key(x['plain_title']).endswith(key)]
            if len(exact)==1:
                choice=exact[0]
        if choice:
            matched[r['id']] = choice
    return matched


def fetch_document(row, offline=False):
    ident = row['id']
    try:
        selected=CNINFO_MAP.get(ident)
        if selected and row.get('symbol') and row['symbol'][2:]!=selected['secCode']:
            return None,'source_symbol_not_matched',''
        doc, path = existing_document(ident)
        if doc is not None:
            original_id=doc.get('original_source_id')
            if original_id:
                selected=CNINFO_MAP.get(ident)
                if not selected or selected['announcementId']!=original_id:
                    return None,'cached_original_identity_not_matched',''
            return doc, 'cached_text', path
        pdf = RAW/f'{ident}.pdf'
        if pdf.exists() and offline:
            return None,'cached_pdf_without_source_metadata',''
        if not pdf.exists():
            if offline:
                return None, 'cninfo_original_not_matched' if USE_CNINFO_ONLY and ident not in CNINFO_MAP else 'source_body_not_cached', ''
            cninfo = CNINFO_MAP.get(ident)
            if cninfo:
                original_url = 'https://static.cninfo.com.cn/'+cninfo['adjunctUrl']
                response = requests.get(original_url, headers=CNINFO_HEADERS, timeout=(7,28))
                response.raise_for_status()
                if not response.content.startswith(b'%PDF'):
                    return None,'cninfo_not_pdf',''
                pdf.write_bytes(response.content)
            elif USE_CNINFO_ONLY:
                return None, 'cninfo_original_not_matched', ''
        if not pdf.exists():
            # The provider's public original-content endpoint returns the same
            # issuer notice without downloading a PDF. It is not an AI summary.
            content_url = 'https://np-cnotice-stock.eastmoney.com/api/content/ann'
            response = requests.get(content_url, params={'art_code':ident,
                'client_source':'web','page_index':1}, timeout=(7, 28))
            response.raise_for_status()
            payload = response.json()
            data = payload.get('data') or {}
            raw = data.get('notice_content') or ''
            if data.get('art_code') == ident and len(raw.strip()) >= 100 and not data.get('is_ai_summary'):
                doc = {'pages':[{'page':None,'text':html.unescape(re.sub(r'<br\s*/?>','\n',raw,flags=re.I))}],
                    'source_url':row['url'], 'text_url':response.url,
                    'provider_art_code':data['art_code'], 'is_ai_summary':data.get('is_ai_summary'),
                    'text_source':'public_original_notice_content', 'provider_eitime':data.get('eitime')}
                path = RAW/f'{ident}.json'
                path.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf8')
                return doc, 'public_original_notice_content', str(path)
            response = requests.get(row['url'], headers={'User-Agent': 'Mozilla/5.0'}, timeout=(7, 28))
            response.raise_for_status()
            if not response.content.startswith(b'%PDF'):
                return None, 'source_not_pdf', ''
            temp = pdf.with_suffix('.pdf.part')
            temp.write_bytes(response.content)
            temp.replace(pdf)
        import pymupdf
        with pymupdf.open(pdf) as reader:
            pages = [{'page': i+1, 'text': p.get_text(sort=True)} for i, p in enumerate(reader)]
        if sum(len(p['text'].strip()) for p in pages) < 100:
            from pypdf import PdfReader
            pages = [{'page': i+1, 'text': p.extract_text() or ''} for i, p in enumerate(PdfReader(str(pdf)).pages)]
        cninfo = CNINFO_MAP.get(ident)
        doc = {'pages': pages, 'source_url': row['url']}
        if cninfo:
            doc.update(original_source_id=cninfo['announcementId'],
                original_source_url='https://static.cninfo.com.cn/'+cninfo['adjunctUrl'],
                original_title=cninfo['plain_title'], original_source_day=cninfo['day'],
                mapping='symbol+same_or_prior_day+matching_title')
        path = RAW/f'{ident}.json'
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding='utf8')
        doc['_local_pdf']=str(pdf)
        return doc, 'downloaded_text', str(path)
    except Exception as exc:
        return None, 'source_error:'+type(exc).__name__, ''


class Prices:
    def __init__(self):
        with np.load(WORK/'handoff/claude/daily_ohlc.npz', allow_pickle=False) as z:
            self.days = z['days'].astype(str).tolist()
            self.symbols = {str(s): i for i, s in enumerate(z['symbols'])}
            self.close = z['close']
            self.factor = z['factor']

    def before(self, symbol, cutoff):
        j = self.symbols.get(symbol)
        if j is None or not cutoff:
            return None, np.nan
        i = bisect.bisect_right(self.days, cutoff)-1
        while i >= 0:
            close, factor = self.close[i, j], self.factor[i, j]
            if np.isfinite(close) and np.isfinite(factor) and close > 0 and factor > 0:
                return self.days[i], float(close/factor)
            i -= 1
        return None, np.nan


def process_plan(row, *, prices, calendar, offline=False):
    """Process one plan for replay or a new daily batch without scanning history.

    Required keys: id, symbol, category, title, disclosure_at (ISO timestamp or
    YYYY-MM-DD), and url/source_url. Reuse one Prices and calendar per batch.
    """
    when = str(row.get('disclosure_at') or row.get('day') or row.get('disclosure_date'))
    day = str(row.get('day') or row.get('disclosure_date') or when[:10])
    timestamp = when if 'T' in when or len(when) >= 19 else None
    clock = time_fields(day, timestamp, calendar)
    price_day, price_raw = prices.before(row['symbol'], clock['price_cutoff_day'])
    url = row.get('source_url') or row.get('url')
    result = dict(id=str(row['id']), symbol=row['symbol'], category=row['category'],
        title=row['title'], disclosure_date=day, **clock, shares_upper=np.nan,
        sell_upper_yuan=np.nan, sell_upper_yuan_est=np.nan, buyback_lower_yuan=np.nan,
        increase_lower_yuan=np.nan, price_day=price_day, price_raw=price_raw,
        source_url=url, extraction_status='pending_download', quote='', text_source='')
    doc, status, path = fetch_document({'id':result['id'], 'url':url,'symbol':result['symbol']}, offline)
    if doc:
        result.update(extract_document(doc, result['category'], result['title']))
    else:
        result['extraction_status'] = status
    if np.isfinite(result['shares_upper']) and np.isfinite(price_raw) and not np.isfinite(result['sell_upper_yuan']):
        result['sell_upper_yuan_est'] = result['shares_upper']*price_raw
    result.update(text_source=path, fetch_status=status)
    if doc:
        result.update(original_source_id=doc.get('original_source_id'),
            original_source_url=doc.get('original_source_url'), original_title=doc.get('original_title'),
            original_source_day=CNINFO_MAP.get(result['id'],{}).get('day') if doc.get('original_source_id') else None,
            source_match_status='matching_title_same_or_prior_day' if doc.get('original_source_id') else 'issuer_announcement_id')
    return result


def process_plans(rows, *, prices, calendar, workers=4, offline=False):
    """Resolve original issuer PDFs and process only the supplied daily batch."""
    global CNINFO_MAP
    RAW.mkdir(exist_ok=True)
    records=[]
    for row in rows:
        day=str(row.get('day') or row.get('disclosure_date') or row['disclosure_at'][:10])
        records.append({**row,'day':day})
    missing=[r for r in records if existing_document(str(r['id']))[0] is None]
    if missing and not offline:
        begin=(date.fromisoformat(min(r['day'] for r in missing))-timedelta(days=1)).isoformat()
        end=(date.fromisoformat(max(r['day'] for r in missing))+timedelta(days=1)).isoformat()
        for cat in sorted({r['category'] for r in missing}):
            first=cninfo_page(cat,1,begin,end)
            for page in range(2,(first['totalAnnouncement']+29)//30+1):
                cninfo_page(cat,page,begin,end)
    CNINFO_MAP.update(load_cninfo_mapping(records))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda r:process_plan(r,prices=prices,calendar=calendar,offline=offline),records))


def export(rows):
    frame = pd.DataFrame(rows).sort_values(['disclosure_date', 'symbol', 'id', 'category'])
    temp = HERE/'plan-amounts.tmp.csv.gz'
    frame.to_csv(temp, index=False, encoding='utf-8-sig', compression='gzip')
    temp.replace(OUTPUT)
    summary = frame.groupby('category').agg(index_plans=('id', 'size'),
        cached_texts=('text_source', lambda s: s.ne('').sum()),
        shares_present=('shares_upper', 'count'), sell_disclosed=('sell_upper_yuan', 'count'),
        sell_estimated=('sell_upper_yuan_est', 'count'), buyback_lower=('buyback_lower_yuan', 'count'),
        increase_lower=('increase_lower_yuan', 'count'))
    print(summary.to_string(), flush=True)
    print('statuses', frame.extraction_status.value_counts().head(12).to_dict(), flush=True)
    return frame


def deduplicate_plan_documents(frame):
    """Count proposal/report duplicates only with the same explicit board date."""
    frame=frame.copy()
    frame['duplicate_plan_of']=''
    amounts=['shares_upper','sell_upper_yuan','sell_upper_yuan_est','buyback_lower_yuan','increase_lower_yuan']
    if 'plan_anchor_date' not in frame:
        return frame
    seen={}
    for i,r in frame.sort_values(['disclosure_at','id']).iterrows():
        anchor=r.get('plan_anchor_date')
        if r['category']!='回购' or not isinstance(anchor,str) or not anchor or not np.isfinite(r['buyback_lower_yuan']):
            continue
        key=(r['symbol'],r['category'],anchor,float(r['buyback_lower_yuan']))
        if key in seen:
            frame.loc[i,'duplicate_plan_of']=seen[key]
            frame.loc[i,'extraction_status']='duplicate_same_board_plan'
            for col in amounts:
                frame.loc[i,col]=np.nan
        else:
            seen[key]=r['id']
    return frame


def main():
    global CNINFO_MAP, USE_CNINFO_ONLY
    parser = argparse.ArgumentParser()
    parser.add_argument('--workers', type=int, default=12)
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--cninfo-index', action='store_true')
    parser.add_argument('--cninfo-only', action='store_true')
    args = parser.parse_args()
    RAW.mkdir(exist_ok=True)
    records = pd.read_csv(BASE/'grid/inputs/announcement-events.csv', dtype=str, encoding='utf-8-sig')
    records = records[records.category.isin(['减持', '回购', '增持']) & records.title.map(planned)]
    records = records.drop_duplicates(['symbol', 'id', 'category']).sort_values(['day', 'symbol', 'id'])
    if args.cninfo_index:
        collect_cninfo_index(min(args.workers,4))
    CNINFO_MAP = load_cninfo_mapping(records.to_dict('records'))
    USE_CNINFO_ONLY = args.cninfo_only
    print('cninfo mapped',len(CNINFO_MAP),'of',len(records),flush=True)
    calendar, clocks = calendar_clocks()
    prices = Prices()
    rows = []
    for row in records.to_dict('records'):
        clock = time_fields(row['day'], clocks.get((row['symbol'], row['category'], row['id'])), calendar)
        price_day, price_raw = prices.before(row['symbol'], clock['price_cutoff_day'])
        rows.append(dict(id=row['id'], symbol=row['symbol'], category=row['category'], title=row['title'],
            disclosure_date=row['day'], **clock, shares_upper=np.nan, sell_upper_yuan=np.nan,
            sell_upper_yuan_est=np.nan, buyback_lower_yuan=np.nan, increase_lower_yuan=np.nan,
            price_day=price_day, price_raw=price_raw, source_url=row['url'],
            extraction_status='pending_download', quote='', text_source='',published_code=row.get('published_code')))
    # Spread the first completed tranche across the full history and categories.
    positions = sorted(range(len(rows)), key=lambda i: (i % 97, rows[i]['category'], i))
    if args.limit:
        positions = positions[:args.limit]
    start = time.monotonic()
    def work(i):
        row = rows[i]
        published=row.get('published_code')
        if isinstance(published,str) and re.fullmatch(r'\d{6}',published) and published!=row['symbol'][2:]:
            return i,{'extraction_status':'index_symbol_alias_not_original_code'}
        doc, status, path = fetch_document({'id': row['id'], 'url': row['source_url'],'symbol':row['symbol']}, args.offline)
        result = extract_document(doc, row['category'], row['title']) if doc else {'extraction_status': status}
        if np.isfinite(result.get('shares_upper', np.nan)) and np.isfinite(row['price_raw']) and not np.isfinite(result.get('sell_upper_yuan', np.nan)):
            result['sell_upper_yuan_est'] = result['shares_upper']*row['price_raw']
        result.update(text_source=path, fetch_status=status)
        if doc:
            result.update(original_source_id=doc.get('original_source_id'),
                          original_source_url=doc.get('original_source_url'),
                          original_title=doc.get('original_title'),
                          original_source_day=CNINFO_MAP.get(row['id'],{}).get('day') if doc.get('original_source_id') else None,
                          source_match_status='matching_title_same_or_prior_day' if doc.get('original_source_id') else 'issuer_announcement_id')
        return i, result
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(work, i) for i in positions]
        for n, future in enumerate(as_completed(futures), 1):
            i, result = future.result()
            rows[i].update(result)
            if n % 500 == 0:
                print('processed', n, '/', len(positions), 'elapsed', round(time.monotonic()-start), flush=True)
                export(rows)
    frame = export(deduplicate_plan_documents(pd.DataFrame(rows)).to_dict('records'))
    coverage = frame.groupby([frame.disclosure_date.str[:4], 'category']).agg(
        index_plans=('id','size'), texts=('text_source',lambda x:x.ne('').sum()),
        shares=('shares_upper','count'), sell_disclosed=('sell_upper_yuan','count'),
        sell_estimated=('sell_upper_yuan_est','count'), buyback_lower=('buyback_lower_yuan','count'),
        increase_lower=('increase_lower_yuan','count'))
    print('YEAR COVERAGE\n'+coverage.to_string(), flush=True)
    print('saved', OUTPUT, 'rows', len(frame), 'elapsed', round(time.monotonic()-start), flush=True)


if __name__ == '__main__':
    main()
