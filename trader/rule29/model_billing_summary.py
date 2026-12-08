"""B research cost estimate by actual request date, not simulated session date."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
from collections import defaultdict
import json
from observation import atomic_json
from model_exam_usage import MODEL_PRICES,SOURCES

TZ=timezone(timedelta(hours=8))
START='2026-11-10'


def usage_parts(usage):
    if not isinstance(usage,dict):return
    if all(isinstance(usage.get(k),(int,float)) for k in ('prompt_tokens','completion_tokens')):yield usage
    first=usage.get('first_runaway')
    if isinstance(first,dict):yield from usage_parts(first.get('usage',first))


def estimate(records,today):
    by_day=defaultdict(lambda:dict(known_usage_requests=0,cost_cny=0.,unknown_usage_requests=0,balance_rejections=0))
    records={str(Path(path).resolve()).casefold():record for path,record in records.items()};seen=set()
    for path,record in records.items():
        origin=path;visited=set()
        while origin in records and records[origin].get('reused_from') and origin not in visited:
            visited.add(origin);origin=str(Path(records[origin]['reused_from']).resolve()).casefold()
        if origin in seen:continue
        seen.add(origin)
        model=record.get('model');stamp=record.get('request_sent_at') or record.get('started_at')
        if model not in MODEL_PRICES or not stamp:continue
        day=datetime.fromisoformat(stamp.replace('Z','+00:00')).astimezone(TZ).date().isoformat()
        if day<START or day>today:continue
        usage=record.get('usage') or record.get('details',{}).get('usage') or {}
        parts=list(usage_parts(usage));first=record.get('details',{}).get('first_runaway')
        if first:parts.extend(usage_parts(first.get('usage',first)))
        row=by_day[day]
        for u in parts:
            p=MODEL_PRICES[model]['CNY'];cache=(u.get('prompt_tokens_details') or {}).get('cached_tokens') or 0
            row['known_usage_requests']+=1
            row['cost_cny']+=((u['prompt_tokens']-cache)*p['input']+cache*p['cached']+u['completion_tokens']*p['output'])/1e6
        rejected=record.get('error_type')=='InsufficientBalanceError' or '402' in record.get('message','')
        if rejected:row['balance_rejections']+=1
        elif not all(isinstance(usage.get(k),(int,float)) for k in ('prompt_tokens','completion_tokens')) and (record.get('request_sent_at') or record.get('status') in ('complete','failed','interrupted')):row['unknown_usage_requests']+=1
        initial=usage.get('first_runaway') or first
        if initial and not list(usage_parts(initial.get('usage',initial))):row['unknown_usage_requests']+=1
    total={k:sum(row[k] for row in by_day.values()) for k in ('known_usage_requests','cost_cny','unknown_usage_requests','balance_rejections')}
    current=by_day[today]
    return dict(start=START,today=today,today_estimate=current,cumulative_estimate=total,by_day=dict(sorted(by_day.items())),price_per_million={k:v['CNY'] for k,v in MODEL_PRICES.items()},price_source=SOURCES,price_asof='2026-11-08',
        scope='11/10以来B线所有model-v31研究账、探针及已存档重复的实际调用日期费用估算；复用副本按原记录去重，含失控重试首轮已返回usage。推理包含在completion中，不重复加价；缓存不明按未命中估。未知usage另计不填0，402拒绝单列。非MiMo账单对账；同一调用内的种子重试按首次请求日归集。')


def refresh(root,*,force=False):
    root=Path(root);now=datetime.now(TZ);out=root/'MiMo本日及累计.json'
    if out.exists() and not force:
        old=json.loads(out.read_text('utf8'))
        if old.get('today')==now.date().isoformat() and (now-datetime.fromisoformat(old['updated_at'])).total_seconds()<3600:return old
    cache_path=root/'billing-file-cache.json';cache=json.loads(cache_path.read_text('utf8')) if cache_path.exists() else {};rows={};new={}
    for base in root.parent.glob('model-v31*'):
        if not base.is_dir():continue
        for folder in base.rglob('calls'):
            if not folder.is_dir():continue
            for path in folder.glob('*.json'):
                key=str(path.resolve());stat=path.stat();signature=[stat.st_mtime_ns,stat.st_size];prior=cache.get(key)
                if prior and prior['signature']==signature:record=prior['record']
                else:
                    raw=json.loads(path.read_text('utf8'));record={k:raw[k] for k in ('model','started_at','request_sent_at','status','usage','error_type','message','reused_from') if k in raw}
                    if raw.get('details'):record['details']={k:raw['details'][k] for k in ('usage','first_runaway') if k in raw['details']}
                new[key]=dict(signature=signature,record=record);rows[key]=record
    result=estimate(rows,now.date().isoformat());result['updated_at']=now.isoformat();result['source_records']=len(rows)
    atomic_json(cache_path,new);atomic_json(out,result)
    day=result['today_estimate'];total=result['cumulative_estimate']
    line=f"MiMo本日已知用量估算¥{day['cost_cny']:.3f}，11/10以来累计¥{total['cost_cny']:.3f}；未知用量本日/累计{day['unknown_usage_requests']}/{total['unknown_usage_requests']}次，402拒绝{day['balance_rejections']}/{total['balance_rejections']}次。"
    (root/'MiMo本日及累计.md').write_text(line+'\n\n'+result['scope']+'\n',encoding='utf8')
    return result
