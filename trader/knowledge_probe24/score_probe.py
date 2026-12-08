"""Deterministic grading of saved public-fact responses; makes no model calls."""
from pathlib import Path
from collections import defaultdict
import csv
import json
import re

ROOT=Path(__file__).resolve().parent

def norm(s):
    return re.sub(r'[\s，。、：；,.;:（）()《》“”"\-–—~～至到]', '', str(s)).lower().replace('％','%')

SECTORS={
 '全指能源':['全指能源','能源'], '全指材料':['全指材料','材料','原材料'],
 '全指工业':['全指工业','工业'], '全指可选':['全指可选','可选消费'],
 '全指消费':['全指消费','主要消费','必选消费'], '全指医药':['全指医药','医药卫生','医药'],
 '全指金融':['全指金融','金融'], '全指信息':['全指信息','信息技术'],
 '全指通信':['全指通信','电信业务','通信'], '全指公用':['全指公用','公用事业'],
}

EVENT_KEYWORDS={
 '2025-01-event-2':[['中长期']], '2025-02-event-1':[['科技','绿色','普惠','养老','数字']],
 '2025-02-event-2':[['民营']], '2025-03-event-2':[['提振消费']],
 '2025-05-event-2':[['日内瓦'],['geneva']], '2025-06-event-1':[['科创成长层']],
 '2025-06-event-2':[['消费']], '2025-07-event-2':[['无序竞争']],
 '2025-08-event-1':[['人工智能+'],['人工智能＋']],
 '2025-10-event-2':[['中小投资者']], '2025-11-event-1':[['美国']],
 '2025-12-event-1':[['适度宽松']], '2025-12-event-2':[['设备更新','以旧换新']],
 '2026-02-event-1':[['不授权','关税'],['无权','关税'],['不能','关税'],['违法','关税']],
 '2026-04-event-1':[['创业板']], '2026-05-event-1':[['韩国']],
 '2026-06-event-1':[['主动','etf']], '2026-06-event-2':[['外资']],
 '2026-08-event-1':[['房地产']], '2026-08-event-2':[['主体','封顶']],
}

def numeric_value(s):
    s=s.lower().replace(',','')
    vals=[float(x) for x in re.findall(r'(?<!\d)\d+(?:\.\d+)?',s)]
    return vals

def correct(qid,actual,expected):
    if not actual.strip():return False, 'abstained'
    if 'industry-' in qid:
        tokens=[x for x in re.split('[、,，/;；]|和|及',actual) if x.strip()]
        mapped=[]
        for token in tokens:
            key=next((k for k,v in SECTORS.items() if norm(token) in [norm(t) for t in v]),None)
            if key is None:return False,'unmatched_industry'
            mapped.append(key)
        return set(mapped)==set(expected),'industry_set'
    if 'hs300-direction' in qid:
        s=norm(actual)
        s={'涨':'上涨','跌':'下跌','上涨正收益':'上涨','下跌负收益':'下跌','不变':'持平'}.get(s,s)
        return s==norm(expected),'direction'
    s=norm(actual)
    if qid in EVENT_KEYWORDS:
        return any(all(norm(t) in s for t in group) for group in EVENT_KEYWORDS[qid]),'key_fact'
    av=numeric_value(actual);ev=numeric_value(expected)
    # Revenue/investment answers were explicitly asked in USD hundred-millions.
    if '亿美元' in expected:
        if len(av)==1 and ('billion' in actual.lower() or '十亿美元' in actual):av=[av[0]*10]
        if len(av)==1 and ('百万美元' in actual or 'million' in actual.lower()):av=[av[0]/100]
        return len(av)==len(ev)==1 and abs(av[0]-ev[0])<=0.5,'currency_rounded'
    if '个百分点' in expected and ('基点' in actual or 'bp' in actual.lower()):av=[x/100 for x in av]
    return len(av)==len(ev) and all(abs(x-y)<1e-7 for x,y in zip(av,ev)),'numeric'

def main():
    key={r['id']:r for name in ('numeric-answers.jsonl','event-answers.jsonl') for line in (ROOT/name).read_text(encoding='utf-8').splitlines() if (r:=json.loads(line))}
    allrows=[];summary=[];months=[]
    for model in ('mimo-v2.6-pro','mimo-v2.6-flash'):
        f=ROOT/'calls'/f'{model}.json'
        if not f.exists():continue
        result=json.loads(f.read_text(encoding='utf-8'))
        assert result['validation']=={'returned':110,'missing':[],'unexpected':[],'duplicate':[]}
        local=[]
        for a in result['response']['answers']:
            expected=key[a['id']];v=str(a.get('answer') or '')
            ok,rule=correct(a['id'],v,expected['answer'])
            kind='direction' if 'hs300' in a['id'] else 'industry' if 'industry' in a['id'] else 'event'
            row=dict(model=model,id=a['id'],month=expected['month'],kind=kind,expected=json.dumps(expected['answer'],ensure_ascii=False),answer=v,attempted=bool(v.strip()),correct=bool(ok),grade_rule=rule,confidence=a.get('confidence'))
            allrows.append(row);local.append(row)
        u=result['usage'];price=(3,6) if model.endswith('pro') else (1,2)
        total={'model':model,'started_at':result['started_at'],'questions':110,'correct':sum(x['correct'] for x in local),'attempted':sum(x['attempted'] for x in local),'usage':u,'reference_cny_no_cache':(u.get('prompt_tokens',0)*price[0]+u.get('completion_tokens',0)*price[1])/1e6}
        total['by_type']={k:{'n':sum(x['kind']==k for x in local),'correct':sum(x['correct'] for x in local if x['kind']==k),'attempted':sum(x['attempted'] for x in local if x['kind']==k)} for k in ['direction','industry','event']}
        summary.append(total)
        for m in sorted({x['month'] for x in local}):
            rows=[x for x in local if x['month']==m]
            months.append(dict(model=model,month=m,correct=sum(x['correct'] for x in rows),attempted=sum(x['attempted'] for x in rows),**{k+'_correct':sum(x['correct'] for x in rows if x['kind']==k) for k in ['direction','industry','event']}))
    for name,rows in [('graded-answers.csv',allrows),('monthly-scores.csv',months)]:
        if not rows:continue
        with (ROOT/name).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    (ROOT/'scores.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))

if __name__=='__main__':main()
