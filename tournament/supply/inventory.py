"""Inventory existing public-announcement text; never interpret missing amounts as zero."""
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import datetime,timezone,timedelta
import importlib.util,json,re,sqlite3,sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
BASE=WORK/'private/research/market-patterns-20261105'
D=BASE/'research-ABCD/D/v2'; B=WORK/'private/research/all-a-event-comparison/event500'
sys.path.insert(0,str(WORK/'tournament'))
from event_source import _historical
spec=importlib.util.spec_from_file_location('prior_d_parse',D/'parse.py');dparse=importlib.util.module_from_spec(spec);spec.loader.exec_module(dparse)
TZ=timezone(timedelta(hours=8))

def planned(title):
    if re.search(r'首次回购|进展|实施|结果|完成|届满|终止|取消|调整|变更|补充|更正|延期|达到|超过1%',title):return False
    return bool(re.search(r'方案|报告书|预案|提议|拟回购|计划|预披露',title))

def bound(raw,category):
    clean=re.sub(r'\s+','',raw or '')
    words=r'不超过|不高于|最高|上限|至多' if category=='减持' else r'不低于|不少于|最低|下限'
    rx=re.compile(r'(?:'+words+r')(?:人民币)?([\d,]+(?:\.\d+)?)(亿元|万元|元)(?![／/每股])')
    found=[]
    for clause in re.split(r'[。；;！]',clean):
        if not re.search('计划|拟',clause) or category not in clause:continue
        if category=='减持' and not re.search(r'减持(?:的)?(?:资金)?(?:总)?金额|(?:资金|金额).{0,15}减持',clause):continue
        if category=='增持' and not re.search(r'金额|资金',clause):continue
        if re.search(r'不(?:存在|进行|实施).{0,15}'+category,clause):continue
        for m in rx.finditer(clause):
            val=float(m[1].replace(',',''))*{'元':1,'万元':1e4,'亿元':1e8}[m[2]]
            if val>0:found.append((val,clause[:350]))
    values={x[0] for x in found}
    if len(values)!=1:return np.nan,''
    return found[0]

def usable_session(timestamp,calendar):
    if not timestamp:return None
    try:when=datetime.fromisoformat(str(timestamp).replace('Z','+00:00')).astimezone(TZ)
    except ValueError:return None
    pos=bisect_left(calendar,when.date().isoformat())
    if pos>=len(calendar):return None
    day=calendar[pos]
    if day==when.date().isoformat() and (when.hour,when.minute,when.second,when.microsecond)>(20,10,0,0):pos+=1
    return calendar[pos] if pos<len(calendar) else None

def main():
    cal=(WORK/'private/research/tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day_future.txt').read_text(encoding='utf-8-sig').splitlines()
    index=pd.read_csv(BASE/'grid/inputs/announcement-events.csv',encoding='utf-8-sig',dtype=str)
    relevant=index[index.category.isin(['回购','增持','减持'])].copy()
    byid={r.id:r for r in relevant.itertuples()}
    _,archives=_historical()
    clock={(r['symbol'],r['category'],r['id']):r['visible_at'] for r in archives}
    rows=[]
    for p in sorted((D/'text').glob('*.json')):
        r=byid.get(p.stem)
        if r is None or r.category!='回购' or not planned(r.title):continue
        if re.search(r'\(?[BbＨH]股\)?',r.title) and not re.search(r'\(?[AaＡ]股\)?',r.title):continue
        doc=json.loads(p.read_text(encoding='utf8'));value=dparse.extract(doc)
        visible=clock.get((r.symbol,'回购',r.id))
        rows.append(dict(source='D_actual_pdf',id=r.id,symbol=r.symbol,category='回购',disclosure_date=r.day,
            visible_at=visible,usable_session=usable_session(visible,cal),title=r.title,url=r.url,
            amount_yuan=value['amount_low'],bound='下限',quote=value['amount_quote'],
            evidence_location='PDF第'+str(value['amount_page'])+'页' if value['amount_page'] else '',
            selection='D已有样本，不是完整市场',source_clock='公告索引记录的可见时间' if visible else '缺可见时间'))
    with sqlite3.connect(f'file:{(B/"selected-text.sqlite").as_posix()}?mode=ro',uri=True) as db:
        texts={r[0]:(r[1],r[2]) for r in db.execute('select id,raw,status from body')}
    for line in (B/'sample.jsonl').read_text(encoding='utf8').splitlines():
        r=json.loads(line);title=r['title']
        if r['category']=='增减持':
            if ('增持' in title)==('减持' in title):continue
            cat='增持' if '增持' in title else '减持'
        elif r['category']=='回购':cat='回购'
        else:continue
        if not planned(title):continue
        raw,status=texts.get(r['id'],('','missing'))
        if cat=='回购':
            value=dparse.extract({'pages':[{'page':1,'text':raw or ''}]});amount=value['amount_low'];quote=value['amount_quote']
        else:amount,quote=bound(raw,cat)
        pos=bisect_right(cal,r['day']);usable=cal[pos] if pos<len(cal) else None
        rows.append(dict(source='B_500_first3pages',id=r['id'],symbol=r['symbol'],category=cat,disclosure_date=r['day'],
            visible_at=None,usable_session=usable,title=title,url='https://static.cninfo.com.cn/'+r['path'],
            amount_yuan=amount,bound='上限' if cat=='减持' else '下限',quote=quote,
            evidence_location='原PDF前3页节选' if quote else '',selection='500案分层抽样，不是完整市场',
            source_clock='仅公告日期，取下一交易日；当时可用时钟未核'))
    frame=pd.DataFrame(rows)
    frame.to_csv(HERE/'observed-plan-inventory.csv.gz',index=False,encoding='utf-8-sig')
    # The 21-day-deduplicated index itself is only a lower bound on plan coverage.
    relevant['candidate_plan']=relevant.title.map(planned)
    coverage=relevant.groupby(['day','category']).agg(index_events=('id','size'),index_plans=('candidate_plan','sum')).reset_index()
    coverage.to_csv(HERE/'index-daily-counts.csv.gz',index=False,encoding='utf-8-sig')
    print('saved index',relevant.category.value_counts().to_dict(),'plan-like',relevant[relevant.candidate_plan].category.value_counts().to_dict())
    print(frame.groupby(['source','category']).agg(documents=('id','size'),amount_present=('amount_yuan','count'),timestamped=('visible_at','count')).to_string())

if __name__=='__main__':main()
