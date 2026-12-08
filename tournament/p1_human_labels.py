"""Read-only adapter for J-brain daily predictions, with real snapshot clocks."""
from __future__ import annotations
import json,re,sqlite3
from collections import Counter
from datetime import date,datetime,timedelta,timezone
from pathlib import Path

TZ=timezone(timedelta(hours=8))
ROOT=Path(__file__).resolve().parent.parent
LABELS=ROOT/'j-brain/labels'
CHAT=ROOT/'j-brain/data/chat_all.jsonl'
TOURNAMENT=ROOT/'tournament/tournament.sqlite'
J_UID='u_y3zSTwG2cZaAx40SC9cebg'
DENY=re.compile(r'条件|疑问|假设|推断|推测|可能|也许|祝愿|戏言|建议|未明|转述|不确定')


def instant(value):
    result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('missing timezone')
    return result.astimezone(TZ)


def read_snapshot(path):
    """Return content with last-change time and actual read time; reject races."""
    before=path.stat();data=json.loads(path.read_text(encoding='utf-8-sig'));after=path.stat()
    if (before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
        raise ValueError('label snapshot changed while reading')
    snapshot=datetime.fromtimestamp(max(after.st_mtime,after.st_ctime),TZ);read_at=datetime.now(TZ)
    if snapshot>read_at:raise ValueError('label snapshot timestamp in future')
    return data,snapshot,read_at


def coverage():
    files=0;count=0;dates=[];times=[];unreadable=0;stages=Counter()
    question_times={}
    if TOURNAMENT.exists():
        db=sqlite3.connect(TOURNAMENT.as_uri()+'?mode=ro',uri=True)
        try:
            question_times={day:instant(at) for day,at in db.execute("SELECT day,MIN(created_at) FROM questions WHERE mode IN ('replay','forward') GROUP BY day") if day and at}
        finally:db.close()
    for path in sorted(LABELS.glob('????-??-??.json')):
        try:
            item,at,_=read_snapshot(path)
            if item.get('date')!=path.stem or not isinstance(item.get('可检验预判'),list):raise ValueError('invalid labels')
        except (OSError,ValueError,TypeError):unreadable+=1;continue
        files+=1;count+=len(item['可检验预判']);dates.append(path.stem);times.append(at.isoformat())
        question_time=question_times.get(path.stem)
        if question_time:
            stages['days_with_existing_questions']+=1
            stages['rows_label_before_question' if at<=question_time else 'rows_label_after_question']+=len(item['可检验预判'])
            try:fixed=instant(item['input_cutoff'])<=question_time and instant(item['input_snapshot_at'])<=question_time
            except (KeyError,TypeError,ValueError):fixed=False
            if fixed:
                stages['days_with_pre_question_input_snapshot']+=1
                stages['rows_with_pre_question_input_snapshot']+=len(item['可检验预判'])
        for row in item['可检验预判']:
            if row.get('quote_type')!='native_text' or not row.get('source_ids'):continue
            stages['native_text_with_source_ids']+=1
            if not row.get('tone') or DENY.search(str(row['tone'])):continue
            stages['native_and_unconditional_tone']+=1
            if not re.fullmatch(r'明天(?:早上|开盘|收盘)?',str(row.get('horizon') or '').strip()):continue
            stages['native_unconditional_next_day']+=1
    return {'status':'coverage_only','observed_at':datetime.now(TZ).isoformat(),'label_days':files,'prediction_rows':count,
            'earliest_label_day':min(dates) if dates else None,'latest_label_day':max(dates) if dates else None,
            'earliest_local_snapshot_at':min(times) if times else None,'latest_local_snapshot_at':max(times) if times else None,
            'unstable_or_unreadable_files':unreadable,'filter_coverage':dict(stages),'historical_forward_scores_written':0}


def _chat_rows(ids):
    selected={}
    with CHAT.open(encoding='utf8') as file:
        for line in file:
            item=json.loads(line);ref=str(item.get('gid',''))+':'+str(item.get('id',''))
            if ref in ids:selected[ref]=item
    return selected


def _direct_stock(text,subject):
    text=re.sub(r'\s+','',text);target=re.escape(subject)
    if re.search(r'如果|假如|要是|除非|可能|也许|未必|希望|[?？“”「」]',text):return None
    match=re.fullmatch(rf'(?:明天{target}|{target}明天)(不会收盘涨停|收盘涨停|涨停收盘|不会高开|高开)(?:了|啊|呀|！|!|。)*',text)
    if not match:return None
    return {'收盘涨停':('promote',True),'涨停收盘':('promote',True),
            '不会收盘涨停':('promote',False),'高开':('open_above_prev_close',True),
            '不会高开':('open_above_prev_close',False)}[match[1]]


def _direct_state(text):
    text=re.sub(r'\s+','',text)
    if re.search(r'如果|假如|要是|除非|可能|也许|未必|希望|[?？“”「」]',text):return None
    table={r'明天跌停(?:家数)?超过30家':('down_count',30,'>'),
           r'明天上涨(?:家数)?占比超过50%':('breadth',.5,'>'),
           r'明天涨停家数(?:比|多于)今天多?':('up_count',None,'>')}
    return next((v for pat,v in table.items() if re.fullmatch(pat+r'[。！!]*',text)),None)


def _target(target,names):
    target=str(target or '').strip()
    if not target:return None,None
    if re.fullmatch(r'(SH|SZ|BJ)\d{6}',target):return target,target
    matches={symbol for name,symbol in names.items() if name==target or (len(target)>=2 and name.startswith(target))}
    return (next(iter(matches)),target) if len(matches)==1 else (None,None)


def _claim_supports(text,metric,direction):
    text=re.sub(r'\s+','',str(text or ''))
    negative=bool(re.search(r'不|未|无',text))
    if metric=='promote':
        present=bool(re.search(r'收盘.{0,4}涨停|涨停.{0,4}收盘',text))
    else:present='高开' in text
    return present and negative != direction


def _state_claim_supports(text,field):
    text=re.sub(r'\s+','',str(text or ''))
    if re.search(r'不|未|无|少于|低于',text):return False
    if field=='down_count':return '跌停' in text and '30' in text and bool(re.search(r'超过|多于|大于',text))
    if field=='breadth':return '上涨' in text and '50%' in text and bool(re.search(r'超过|多于|大于',text))
    return '涨停' in text and bool(re.search(r'比今天多|多于今天',text))


def label_forecasts(day,questions,names,messages,deadline):
    """Return independently supported exact matches and aggregate exclusions."""
    counts=Counter();path=LABELS/(day+'.json')
    if not path.exists():return [],{'label_file_absent':1}
    try:label,snapshot,read_at=read_snapshot(path)
    except (OSError,ValueError,TypeError):return [],{'label_snapshot_unstable':1}
    rows=label.get('可检验预判')
    if label.get('date')!=day or not isinstance(rows,list):return [],{'label_schema_invalid':1}
    counts['prediction_rows']=len(rows)
    if label.get('next_day_market_in_input') is not False:return [],dict(counts,input_provenance_unknown=1)
    if read_at>=deadline:return [],dict(counts,label_read_after_deadline=len(rows))
    refs={str(x) for row in rows for x in (row.get('source_ids') or [])}
    try:chat=_chat_rows(refs)
    except (OSError,ValueError,TypeError):return [],dict(counts,original_snapshot_unavailable=len(rows))
    original={str(r['gid'])+':'+str(r['id']):r for r in messages if str(r.get('gid',''))+':'+str(r.get('id','')) in refs}
    found={};dedup=set()
    for i,row in enumerate(rows):
        ids=[str(s) for s in row.get('source_ids') or []]
        if not ids or row.get('quote_type')!='native_text':counts['source_or_media_unresolved']+=1;continue
        if not row.get('tone') or DENY.search(str(row['tone'])):counts['tone_unresolved']+=1;continue
        if not re.fullmatch(r'明天(?:早上|开盘|收盘)?',str(row.get('horizon') or '').strip()):counts['horizon_unresolved']+=1;continue
        if date.fromisoformat(deadline.date().isoformat())!=date.fromisoformat(day)+timedelta(days=1):counts['horizon_unresolved']+=1;continue
        evidence=[]
        for key in ids:
            c=chat.get(key);r=original.get(key)
            if not c or not r or c.get('sender_uid')!=J_UID or r.get('sender')!=J_UID or c.get('forwarded') or c.get('recalled') or c.get('system') or c.get('text_conflict') or c.get('text')!=r.get('text') or r.get('seen') is None:
                evidence=[];break
            evidence.append(r)
        if not evidence:counts['native_author_or_original_unresolved']+=1;continue
        symbol,alias=_target(row.get('target'),names)
        for q in questions:
            created=instant(q['created_at']);rule=json.loads(q['rule']) if isinstance(q['rule'],str) else q['rule']
            raw_predictions=[_direct_stock(r['text'],alias) for r in evidence] if symbol==q['subject'] else []
            match=None
            if rule.get('signal_day')==day and rule.get('horizon')==1:
                for pred in raw_predictions:
                    if pred and pred[0]==rule.get('metric') and _claim_supports(row.get('claim'),pred[0],pred[1]) and (pred[0]!='open_above_prev_close' or float(rule.get('threshold',.02))==0):match=pred[1]
                if q.get('family')=='state' and str(row.get('target') or '').strip() in ('大盘','A股','全市场','市场','沪深两市'):
                    for r in evidence:
                        pred=_direct_state(r['text'])
                        if pred and rule.get('metric')=='state_value' and rule.get('field')==pred[0] and _state_claim_supports(row.get('claim'),pred[0]) and rule.get('op')==pred[2] and (pred[1] is None or rule.get('threshold')==pred[1]):match=True
            if match is None:continue
            if any(r['at']>created or r['seen']>created or r['seen']<r['at'] for r in evidence):
                counts['original_after_question_or_unavailable']+=1;continue
            if snapshot>created:
                # A late label can be read before the forecast deadline only if
                # its inputs were fixed before the question existed.
                try:input_cutoff=instant(label['input_cutoff']);input_snapshot=instant(label['input_snapshot_at'])
                except (KeyError,TypeError,ValueError):counts['late_label_input_unproven']+=1;continue
                if input_cutoff>created or input_snapshot>created:counts['late_label_input_unproven']+=1;continue
            key=(q['qid'],tuple(sorted(ids)))
            if key in dedup:counts['duplicate_rows']+=1;continue
            dedup.add(key)
            record={'qid':q['qid'],'forecaster_id':'human-j','prob':.65 if match else .35,
              'made_at':None,'source_original_at':max(r['at'] for r in evidence).isoformat(),
              'source_observed_at':max(r['seen'] for r in evidence).isoformat(),'label_snapshot_at':snapshot.isoformat(),
              'label_read_at':read_at.isoformat(),'label_ref':f'{path.name}:可检验预判:{i+1}',
              'question_created_at':q['created_at'],'mapping':'formal label; original text and exact predicate verified'}
            found.setdefault(q['qid'],[]).append(record)
    out=[]
    for items in found.values():
        if len({r['prob'] for r in items})>1:counts['conflicting_question_labels']+=1;continue
        out.append(items[0])
    decision_at=datetime.now(TZ)
    if decision_at<read_at or decision_at>=deadline:
        counts['decision_time_unavailable_or_late']=len(out);out=[]
    else:
        for item in out:item['made_at']=decision_at.isoformat()
    counts['same_question_matches']=len(out)
    counts['snapshot_at']=snapshot.isoformat();counts['read_at']=read_at.isoformat()
    return out,dict(counts)
