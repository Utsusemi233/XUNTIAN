"""Point-in-time human-J and crowd forecasts for the tournament.

Offline mode reads prior questions and messages but cannot write forecasts.
Live mode uses only same-day source messages collected before actual issuance.
It never prints group text, message IDs or participant identities.
"""
from __future__ import annotations
import argparse
import bisect
import csv
import importlib.util
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parent
RESEARCH=ROOT.parent/'private/research'
JDIR=RESEARCH/'speaker-edge-20261105/j'
CDIR=RESEARCH/'market-patterns-20261105/research-ABCD/C'
NAMES=RESEARCH/'market-patterns-20261105/inputs'
CALENDAR=RESEARCH/'tool-assessment/20261104_qq922829084/updated/github_packages/xu-duqing_investment_data/2026-11-04/provider/calendars/day_future.txt'
DB=ROOT/'tournament.sqlite'
CROWD_STATE=ROOT/'p1-human-crowd-states.json'
TZ=timezone(timedelta(hours=8))
START='2026-11-06'
J_UID='u_y3zSTwG2cZaAx40SC9cebg'
P_J=.65
MIN_CROWD=3
QUESTION_OR_CONDITION=re.compile(r'如果|假如|要是|除非|若|可能|也许|未必|应该|最好|希望|预计|问|吗|[?？]|转发|引用|听说|别人说')
NEGATION=re.compile(r'不|没|未|无|难|别|怕|防')
_phase_spec=importlib.util.spec_from_file_location('p1_phase_human',ROOT/'p1_phase.py')
p1_phase=importlib.util.module_from_spec(_phase_spec);_phase_spec.loader.exec_module(p1_phase)
_label_spec=importlib.util.spec_from_file_location('p1_human_labels',ROOT/'p1_human_labels.py')
label_adapter=importlib.util.module_from_spec(_label_spec);_label_spec.loader.exec_module(label_adapter)
MARKET_TERMS=re.compile(r'股|大盘|指数|板块|涨停|跌停|涨|跌|买|卖|持仓|行情|亏|赚|仓位|套牢|踏空|卖飞|上车|梭哈')
MOODS={
 'fear':re.compile(r'恐慌|害怕|怕跌|不敢买|担心大跌|风险太大|清仓躲'),
 'greed':re.compile(r'满仓|梭哈|干满|赚钱效应|牛市来了|赚大钱'),
 'fomo':re.compile(r'踏空|错过行情|卖飞|没上车|没买到'),
 'trapped':re.compile(r'被套|套牢|深套|亏本金|亏惨|割肉'),
}


def stamp(value):
    if isinstance(value,datetime):result=value
    else:result=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('timezone required')
    return result.astimezone(TZ)


def calendar_dates(day):
    days=CALENDAR.read_text(encoding='utf-8-sig').splitlines();i=bisect.bisect_left(days,day)
    if i>=len(days)-1 or days[i]!=day:raise ValueError('trading day or next session unavailable')
    return days[i+1],datetime.combine(date.fromisoformat(days[i+1]),time(9,15),TZ)


def _seen(candidate):
    times=[]
    for ref in candidate.get('source_refs') or []:
        if ref.get('firstCollectedAt'):
            try:times.append(stamp(ref['firstCollectedAt']))
            except (TypeError,ValueError):pass
        path=ref.get('path') or ''
        if not path.lower().endswith('.json'):continue
        match=re.search(r'_(\d{8})_(\d{6})(\d{3})\.json$',path)
        if match:
            times.append(datetime.strptime(''.join(match.groups()),'%Y%m%d%H%M%S%f').replace(tzinfo=TZ))
        match=re.search(r'(\d{8})T(\d{6})',path)
        if match:times.append(datetime.strptime(''.join(match.groups()),'%Y%m%d%H%M%S').replace(tzinfo=TZ))
    return min(times) if times else None


def name_table(day,cutoff):
    paths=sorted(p for p in NAMES.glob('industry-????-??-??.csv') if p.stem[-10:]<=day and datetime.fromtimestamp(p.stat().st_mtime,TZ)<=cutoff)
    if not paths:return {}
    path=paths[-1];records=defaultdict(set)
    with path.open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            if row.get('vendor_date','')>day:continue
            symbol=row.get('symbol','');name=(row.get('name') or '').strip()
            if name and re.fullmatch(r'(SH|SZ|BJ)\d{6}',symbol):records[name].add(symbol)
    return {name:next(iter(values)) for name,values in records.items() if len(values)==1}


def predicate(text,subject):
    """Require the named subject, time and prediction in one direct sentence."""
    text=re.sub(r'\s+','',text)
    if not subject or len(text)>100 or QUESTION_OR_CONDITION.search(text) or re.search(r'[“”「」]',text):return None
    subj=re.escape(subject)
    pattern=rf'^(?:明天{subj}|{subj}明天)(?:是|会|肯定|直接|就是|天上)?(不会涨停|不会高开|一字板|一字|涨停|封板|高开)(?:了|板|啊|呀|！|!|。)*$'
    match=re.fullmatch(pattern,text)
    if not match:return None
    value=match[1]
    if value=='不会涨停':return 'next_close_limit',False
    if value=='不会高开':return 'next_open_positive',False
    if NEGATION.search(value):return None
    if value in ('一字','一字板','涨停','封板'):return 'next_close_limit',True
    if value=='高开':return 'next_open_positive',True
    return None


def _symbol_from_text(text,names):
    matches={(name,symbol) for name,symbol in names.items() if name in text}
    # Two overlapping names or distinct codes are not an unambiguous single subject.
    symbols={symbol for _,symbol in matches}
    if len(symbols)!=1:return None,None
    symbol=next(iter(symbols));return symbol,max((name for name,s in matches if s==symbol),key=len)


def j_claims(day,cutoff,names,allow_offline_review=False):
    candidates=json.loads((JDIR/'daily-candidates.json').read_text(encoding='utf8'))['records']
    review_path=JDIR/'reviewed-limit-events.json'
    reviewed={}
    if review_path.exists() and (allow_offline_review or datetime.fromtimestamp(review_path.stat().st_mtime,TZ)<=cutoff):
        for r in json.loads(review_path.read_text(encoding='utf8'))['events']:
            m=re.search(r':((?:SH|SZ|BJ)\d{6}):',r['event_id'])
            if m:
                title=r.get('target') or r.get('target_id','').partition('@')[2]
                aliases=[title[:i] for i in range(2,len(title)+1) if title[:i] in r['quote']]
                if aliases:reviewed[(r['claim_id'],r['quote'])]=(m.group(1),max(aliases,key=len))
    claims=[];counts=Counter()
    for c in candidates:
        if c.get('at','')[:10]!=day:continue
        counts['same_day_candidates']+=1
        try:at=stamp(c['at']);seen=_seen(c)
        except (TypeError,ValueError,KeyError):counts['invalid_time']+=1;continue
        if seen is None or at>cutoff or seen>cutoff or seen<at:
            counts['source_time_unavailable']+=1;continue
        if c.get('text_conflict') or c.get('identity_status') not in ('verified_native','verified_extractor'):
            counts['identity_or_version_unresolved']+=1;continue
        symbol,alias=_symbol_from_text(c.get('text',''),names)
        if symbol is None:symbol,alias=reviewed.get((c['id'],c['text']),(None,None))
        if not symbol:counts['referent_unresolved']+=1;continue
        prediction=predicate(c.get('text',''),alias)
        if prediction is None:counts['predicate_unresolved']+=1;continue
        metric,direction=prediction
        claims.append({'symbol':symbol,'metric':metric,'direction':direction,'at':at,'seen':seen,'source_key':c['id']})
    # A statement copied between groups is one claim. Conflicting J claims are
    # not arbitrarily converted to a high-confidence forecast.
    grouped=defaultdict(list)
    for c in sorted(claims,key=lambda x:x['at']):grouped[(c['symbol'],c['metric'])].append(c)
    unique={k:v[0] for k,v in grouped.items() if len({x['direction'] for x in v})==1}
    counts['conflicting_claim_groups']=len(grouped)-len(unique)
    counts['unambiguous_claims']=len(unique)
    return list(unique.values()),counts


def _crowd_loader():
    spec=importlib.util.spec_from_file_location('existing_group_sentiment',CDIR/'sentiment.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


def crowd_claims(day,cutoff,names,subjects,loaded=None):
    """Reuse local group sources; the generic mood score is not a future claim."""
    if loaded is None:
        module=_crowd_loader();messages,_,_=module.load_messages()
    else:module,messages=loaded
    allowed={n:s for n,s in names.items() if s in subjects};votes=defaultdict(dict);counts=Counter();mood_authors={}
    for msg in messages:
        if msg['at'].date().isoformat()!=day or msg['at']>cutoff:continue
        counts['same_day_messages']+=1
        if msg['seen'] is None or msg['seen']>cutoff or msg['seen']<msg['at']:
            counts['source_time_unavailable']+=1;continue
        if msg['sender']==J_UID:continue
        if re.search(r'转发|转贴|转载|引用|群友说|【转】',msg['text']):
            counts['reposted_or_attributed_elsewhere']+=1;continue
        mood,sign=module.polarity(msg['text'])
        if sign:counts['generic_mood_messages']+=1
        if MARKET_TERMS.search(msg['text']):
            person=mood_authors.setdefault(msg['sender'],{'classes':set(),'at':msg['at'],'seen':msg['seen']})
            for name,pattern in MOODS.items():
                for match in pattern.finditer(msg['text']):
                    if not re.search(r'不|没|未|无|别',msg['text'][max(0,match.start()-3):match.start()]):
                        person['classes'].add(name);break
            person['at']=max(person['at'],msg['at']);person['seen']=max(person['seen'],msg['seen'])
        symbol,alias=_symbol_from_text(msg['text'],allowed)
        prediction=predicate(msg['text'],alias)
        if not prediction or not symbol:continue
        metric,direction=prediction
        # Per-author equal weight, regardless of frequency or group copies.
        key=(symbol,metric);v=votes[key].setdefault(msg['sender'],{'directions':set(),'at':msg['at'],'seen':msg['seen']})
        v['directions'].add(direction);v['at']=max(v['at'],msg['at']);v['seen']=max(v['seen'],msg['seen'])
    result=[]
    for (symbol,metric),authors in votes.items():
        eligible=[v for v in authors.values() if len(v['directions'])==1]
        counts['conflicting_authors']+=len(authors)-len(eligible)
        if len(eligible)>=MIN_CROWD:
            result.append({'symbol':symbol,'metric':metric,'positive_authors':sum(True in v['directions'] for v in eligible),
                           'total_authors':len(eligible),'at':max(v['at'] for v in eligible),'seen':max(v['seen'] for v in eligible)})
    counts['qualified_explicit_groups']=len(result)
    n=len(mood_authors);mood={'participants':n,'counts':{},'ratios':{},
        'latest_published_at':max((v['at'] for v in mood_authors.values()),default=None),
        'latest_observed_at':max((v['seen'] for v in mood_authors.values()),default=None)}
    for name in MOODS:
        value=sum(name in v['classes'] for v in mood_authors.values());mood['counts'][name]=value;mood['ratios'][name]=value/n if n else None
    for k in ('latest_published_at','latest_observed_at'):
        mood[k]=mood[k].isoformat() if mood[k] else None
    return result,counts,mood


def mood_bins(mood):
    """Fixed bins; no direction or return relationship is preselected."""
    if mood['participants']<10:return None
    return tuple(0 if mood['ratios'][k]==0 else 1 if mood['ratios'][k]<=.05 else 2 for k in MOODS)


def crowd_calibrated(db,day,cutoff,questions,mood,now):
    """Use only earlier forward state snapshots and outcomes mature by cutoff."""
    state=mood_bins(mood)
    if state is None or not CROWD_STATE.exists():return []
    saved=json.loads(CROWD_STATE.read_text(encoding='utf8'));out=[]
    for q in questions:
        if q['family']!='state':continue
        eligible=[]
        for item in saved:
            if item['day']>=day or tuple(item['bins'] or ())!=state:continue
            if stamp(item['recorded_at'])>=cutoff:continue
            for earlier in item['questions']:
                if earlier['template']!=q['template']:continue
                result=db.execute("SELECT outcome,resolved_at FROM questions WHERE mode='forward' AND qid=? AND status='resolved'",(earlier['qid'],)).fetchone()
                if result and result[0] in (0,1) and result[1] and stamp(result[1])<cutoff:eligible.append(result[0])
        if len(eligible)>=5:
            out.append({'qid':q['qid'],'forecaster_id':'human-crowd','prob':(sum(eligible)+1)/(len(eligible)+2),
               'made_at':now.isoformat(),'source_observed_at':mood['latest_observed_at'],'question_created_at':q['created_at'],
               'mapping':'same-template historical forward outcomes in fixed mood bins','mature_N':len(eligible)})
    return out


def match_questions(questions,j_rows,crowd_rows,day,next_day):
    out=[];new=[];matched=set()
    def qmatch(q,claim):
        rule=json.loads(q['rule']) if isinstance(q['rule'],str) else q['rule']
        if q['subject']!=claim['symbol'] or rule.get('signal_day')!=day:return False
        if claim['metric']=='next_close_limit':return rule.get('metric')=='promote' and rule.get('horizon')==1
        return rule.get('metric')=='open_above_prev_close' and rule.get('horizon')==1 and float(rule.get('threshold',.02))==0
    for c in j_rows:
        matching=[q for q in questions if qmatch(q,c)]
        for q in matching:
            out.append({'qid':q['qid'],'forecaster_id':'human-j','prob':P_J if c['direction'] else 1-P_J,'made_at':c['at'].isoformat(),
                        'source_observed_at':c['seen'].isoformat(),'question_created_at':q['created_at'],
                        'mapping':'next-session close at upper limit; one-price claim is a stronger condition' if c['metric']=='next_close_limit' else 'higher open vs previous close'})
            matched.add((c['symbol'],c['metric']))
        if not matching:
            template='j_next_close_limit' if c['metric']=='next_close_limit' else 'j_next_open_positive'
            metric='promote' if c['metric']=='next_close_limit' else 'open_above_prev_close'
            rule={'metric':metric,'subject':c['symbol'],'signal_day':day,'horizon':1}
            if metric=='open_above_prev_close':rule.update(threshold=0,entry_day=next_day,resolve_day=next_day,_event_question=True)
            new.append({'qid':f'{day}:human:{template}:{c["symbol"]}','family':'human','template':template,
                        'subject':c['symbol'],'rule':rule,'horizon':1,'resolve_date':next_day,
                        'made_at':c['at'].isoformat(),'source_observed_at':c['seen'].isoformat(),'prob':P_J if c['direction'] else 1-P_J})
    for c in crowd_rows:
        probability=(c['positive_authors']+1)/(c['total_authors']+2)
        for q in questions:
            if qmatch(q,c):
                out.append({'qid':q['qid'],'forecaster_id':'human-crowd','prob':probability,
                            'made_at':c['at'].isoformat(),'authors':c['total_authors'],
                            'source_observed_at':c['seen'].isoformat(),
                            'question_created_at':q['created_at'],'mapping':'explicit same-subject same-horizon statements'})
    return out,new


def merge_label_forecasts(forecasts,label_rows,stats):
    """Keep one forecast per question; conflicting J interpretations abstain."""
    blocked=set()
    for row in label_rows:
        same=[x for x in forecasts if x['qid']==row['qid'] and x['forecaster_id']=='human-j']
        if same and any(abs(x['prob']-row['prob'])>1e-12 for x in same):
            forecasts[:]=[x for x in forecasts if not (x['qid']==row['qid'] and x['forecaster_id']=='human-j')]
            blocked.add(row['qid']);stats['conflicting_direct_and_label']=stats.get('conflicting_direct_and_label',0)+1
        elif same or row['qid'] in blocked:
            stats['already_mapped_same_question']=stats.get('already_mapped_same_question',0)+1
        else:
            forecasts.append(row)


def prepare(day,*,mode='offline'):
    """Read-only result. Historical source mapping is diagnostic, never scored."""
    if mode not in ('offline','forward'):raise ValueError('mode must be offline or forward')
    if mode=='forward' and not p1_phase.released(day):
        return {'status':'p1_not_released','day':day,'same_question_forecasts':[],'new_human_questions':[]}
    now=datetime.now(TZ);next_day,deadline=calendar_dates(day)
    if mode=='forward' and (day!=now.date().isoformat() or day<START or now>=deadline):
        raise ValueError('forward requires the actual current day and unexpired deadline')
    db=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
    try:
        qmode='replay' if mode=='offline' else 'forward'
        if mode=='forward' and not db.execute('SELECT 1 FROM daily_runs WHERE mode=? AND day=?',(qmode,day)).fetchone():
            return {'status':'questions_not_yet_published','day':day,'same_question_forecasts':[],'new_human_questions':[]}
        q=[dict(r) for r in db.execute('SELECT qid,family,template,subject,rule,created_at FROM questions WHERE mode=? AND day=?'+(" AND status='open'" if mode=='forward' else ''),(qmode,day))]
    finally:db.close()
    if not q:return {'status':'no_questions','day':day,'same_question_forecasts':[],'new_human_questions':[]}
    cutoff=min(stamp(x['created_at']) for x in q)
    if cutoff>now:raise ValueError('question creation time is in the future')
    names=name_table(day,cutoff);j,js=j_claims(day,cutoff,names,allow_offline_review=(mode=='offline'))
    module=_crowd_loader();messages,_,_=module.load_messages()
    crowd,cs,mood=crowd_claims(day,cutoff,names,{x['subject'] for x in q},loaded=(module,messages))
    # A bare "tomorrow" is not assumed to mean Monday after Friday or a holiday.
    if date.fromisoformat(next_day)!=date.fromisoformat(day)+timedelta(days=1):
        js['calendar_horizon_unresolved']=len(j);cs['calendar_horizon_unresolved']=len(crowd)
        j=[];crowd=[]
    forecasts,new=match_questions(q,j,crowd,day,next_day)
    label_stats={'status':'historical_coverage_only'}
    if mode=='forward':
        label_rows,label_stats=label_adapter.label_forecasts(day,q,names,messages,deadline)
        merge_label_forecasts(forecasts,label_rows,label_stats)
    for item in forecasts:
        if item['forecaster_id']=='human-crowd':
            item['source_published_at']=item['made_at'];item['made_at']=now.isoformat()
    if mode=='forward':
        db=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True)
        try:forecasts.extend(crowd_calibrated(db,day,cutoff,q,mood,now))
        finally:db.close()
    return {'status':'prepared','day':day,'mode':mode,'processed_at':now.isoformat(),
            'source_cutoff':cutoff.isoformat(),'next_session':next_day,'deadline':deadline.isoformat(),
            'questions_considered':len(q),'j_coverage':dict(js),'formal_label_coverage':label_stats,'crowd_coverage':dict(cs),'crowd_mood':mood,
            'crowd_bins':mood_bins(mood),'state_questions':[{'qid':x['qid'],'template':x['template'],'created_at':x['created_at']} for x in q if x['family']=='state'],
            'same_question_forecasts':forecasts,'new_human_questions':new,
            'notes':['offline outputs never enter forward scores','generic mood requires same-state previously matured forward labels; cold start abstains',
                     'offline symbol review may have been performed after the historical question and is not a historical forecast',
                     'human-j probability is a fixed interpretation proxy, not calibration',
                     'candidate names and original source times stay local; no group text is emitted']}


def publish_forward(day):
    """Write current-day forward-only forecasts, or return why no questions exist."""
    prepared=prepare(day,mode='forward')
    if prepared['status']!='prepared':return prepared
    if not p1_phase.released(day):
        return {'status':'p1_not_released','day':day,'same_question_forecasts':[],'new_human_questions':[]}
    now=datetime.now(TZ)
    if now>=stamp(prepared['deadline']):raise ValueError('prediction deadline passed')
    saved=json.loads(CROWD_STATE.read_text(encoding='utf8')) if CROWD_STATE.exists() else []
    if not any(x['day']==day for x in saved):
        saved.append({'day':day,'recorded_at':now.isoformat(),'source_cutoff':prepared['source_cutoff'],
                      'mood':prepared['crowd_mood'],'bins':prepared['crowd_bins'],'questions':prepared['state_questions']})
        tmp=CROWD_STATE.with_suffix('.json.tmp');tmp.write_text(json.dumps(saved,ensure_ascii=False,indent=2)+'\n',encoding='utf8');tmp.replace(CROWD_STATE)
    db=sqlite3.connect(DB,timeout=60)
    try:
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.executemany('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',[
                ('human-j','human','p1.0','original statement time and local observation recorded'),
                ('human-crowd','human','p1.0','explicit same-question participants; generic sentiment alone not routed')])
            created=0;written=0;baseline_written=0
            for item in prepared['new_human_questions']:
                if db.execute('SELECT 1 FROM questions WHERE mode=? AND qid=?',('forward',item['qid'])).fetchone():continue
                issued=now.isoformat(timespec='microseconds');rule=json.dumps(item['rule'],ensure_ascii=False,separators=(',',':'))
                hits,n=db.execute("""SELECT COALESCE(SUM(outcome),0),COUNT(*) FROM questions
                    WHERE mode IN ('replay','forward') AND family='human' AND template=?
                    AND status='resolved' AND outcome IN (0,1) AND resolved_at<?""",(item['template'],issued)).fetchone()
                base=hits/n if n else .5;prob=max(.02,min(.98,base))
                text=f"{item['subject']}下一交易日{'涨停收盘' if item['template']=='j_next_close_limit' else '开盘高于前收'}吗？"
                db.execute('''INSERT INTO questions(mode,qid,day,created_at,family,template,subject,text,rule,features,horizon_days,resolve_date,base_rate,status)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',('forward',item['qid'],day,issued,'human',item['template'],item['subject'],text,rule,'{}',1,item['resolve_date'],base,'open'))
                baseline_written+=db.execute('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?)',('forward',item['qid'],'baseline',prob,issued,f'同题型已成熟样本 n={n}'+('；冷启动0.5' if not n else ''),0)).rowcount
                prepared['same_question_forecasts'].append({'qid':item['qid'],'forecaster_id':'human-j','prob':item['prob'],
                    'made_at':item['made_at'],'source_observed_at':item['source_observed_at'],'mapping':'new human question'})
                created+=1
            for row in prepared['same_question_forecasts']:
                if stamp(row['made_at'])>=stamp(prepared['deadline']):continue
                current=db.execute("SELECT status FROM questions WHERE mode='forward' AND qid=?",(row['qid'],)).fetchone()
                if not current or current[0]!='open':continue
                source_seen=row.get('source_observed_at')
                note=json.dumps({'processed_at':now.isoformat(),'source_observed_at':source_seen,
                                 'source_published_at':row.get('source_published_at'),
                                 'source_original_at':row.get('source_original_at'),'label_snapshot_at':row.get('label_snapshot_at'),
                                 'label_read_at':row.get('label_read_at'),'label_ref':row.get('label_ref'),
                                 'mapping':row['mapping'],'authors':row.get('authors'),'mature_N':row.get('mature_N')},ensure_ascii=False,separators=(',',':'))
                cursor=db.execute('INSERT OR IGNORE INTO forecasts VALUES(?,?,?,?,?,?,?)',('forward',row['qid'],row['forecaster_id'],float(row['prob']),row['made_at'],note,0))
                written+=cursor.rowcount
            updated=db.execute("UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+? WHERE mode='forward' AND day=?",
                               (created,written+baseline_written,day))
            if updated.rowcount!=1:raise ValueError('forward daily run no longer available')
        return {'status':'published','day':day,'new_human_questions':created,'forecasts_written':written,
                'j_coverage':prepared['j_coverage'],'formal_label_coverage':prepared['formal_label_coverage'],
                'crowd_coverage':prepared['crowd_coverage'],'crowd_mood':prepared['crowd_mood']}
    finally:db.close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('action',choices=('offline','forward','label-coverage'));p.add_argument('--day');a=p.parse_args()
    if a.action=='label-coverage':result=label_adapter.coverage()
    else:
        if not a.day:p.error('--day is required for offline/forward')
        result=prepare(a.day,mode='offline') if a.action=='offline' else publish_forward(a.day)
    print(json.dumps(result,ensure_ascii=False,indent=2))
