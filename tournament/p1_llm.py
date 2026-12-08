"""One batch of new, short-horizon forward questions per Flash persona and session."""
import csv
import gzip
import json
import math
from datetime import date,datetime
import re
import sqlite3
import sys

from tournament import DB, ROOT, TZ, _calendar, _deadline, compact

FLASH = 'mimo-v2.6-flash'
PERSONAS = ('llm-generic', 'llm-jskill', 'llm-lidaxiao', 'llm-calm', 'llm-stress')
OBS = ROOT.parent / 'private/research/market-patterns-20261105/forward/observations'
FEATURES = ('state','height','band','cap_bin','category','categories','board_height','industry',
            'control','profit_surprise','profit_period','holder_increase_notice','paper_rules')
ENV = ('up_count','down_count','max_height','breadth','above_ma20_ratio','broken_limit_rate',
       'yesterday_limit_mean_return','yesterday_promotion_rate','turnover_change_5d',
       'hs300_vs_ma5','chinext_vs_ma5','star50_vs_ma5','industry_top3')
SCHEMA = """CREATE TABLE IF NOT EXISTS p1_model_calls (
 day TEXT, forecaster_id TEXT, model TEXT, batch_at TEXT, started_at TEXT, finished_at TEXT, status TEXT,
 eligible INTEGER, answered INTEGER, tokens INTEGER, usage_json TEXT, rejected_json TEXT,
 detail TEXT, PRIMARY KEY(day,forecaster_id))"""
TASK = """你在给 A 股研究题报概率。每题结果为“是”或“否”。只用给出的当时资料。
返回一个 JSON 对象，形如 {"answers":[[0,53],[1,46]],"rejects":[1]}。
answers 每项为 [题号,是的概率百分数]，每个题号恰好一次。概率取 2 至 98 的整数。
rejects 可为空，仅填你明确选择下一交易日不参与的个股或事件题编号。低概率本身不代表拒绝。
template_examples 是各题型范例，实际标的以每行 subject 为准；base 是已成熟的同题历史概率。
不输出交易指令或解释。"""


def _number(value):
    try:
        value=float(value)
        return round(value,5) if math.isfinite(value) else None
    except (TypeError,ValueError):
        return None


def evidence(day, cutoff):
    from env_features import read_env_features
    env={}
    path=ROOT/'env_features.parquet'
    if path.exists():
        frame=read_env_features(path)
        r=frame.loc[frame.date.eq(day)]
        if len(r)==1:
            row=r.iloc[0]
            at=row.get('source_observed_at')
            if isinstance(at,str) and datetime.fromisoformat(at)<=cutoff:
                env={k:_number(row.get(k)) for k in ENV if k!='industry_top3'}
                if isinstance(row.get('industry_top3'),str):
                    env['industry_top3']=json.loads(row['industry_top3'])
    # Later recaptures on the same session cannot replace the publication's snapshot.
    quotes={}
    for file in sorted(OBS.glob(day+'T*.json.gz'),reverse=True):
        with gzip.open(file,'rt',encoding='utf8') as f:
            packet=json.load(f)
        seen=datetime.fromisoformat(packet['observed_at'])
        if packet['day']==day and packet.get('session') and seen<=cutoff:
            quotes=packet['quotes']
            break
    # Previous evening's observed PE/PB is available before today's questions.
    # Publishing it with its own quote date prevents a stale valuation looking current.
    vdir=ROOT/'p1_history/live_inputs'
    for path in sorted(vdir.glob('valuation-????-??-??.csv'),reverse=True):
        val_day=path.stem[-10:]
        age=(date.fromisoformat(day)-date.fromisoformat(val_day)).days
        if age<0:continue
        if age>7:break
        stat=path.stat()
        if datetime.fromtimestamp(max(stat.st_ctime,stat.st_mtime),TZ)>cutoff:continue
        with path.open(encoding='utf-8-sig',newline='') as stream:
            for row in csv.DictReader(stream):
                q=quotes.setdefault(row['symbol'],{})
                q.update(pe_ttm=_number(row['pe_ttm']),pb=_number(row['pb']),valuation_day=val_day)
        break
    return env,quotes


def question_batch(db, day, cutoff):
    # Do not load outcomes, resolved_at, future bars or today's other forecasts into the prompt.
    db.row_factory=sqlite3.Row
    return list(db.execute("""SELECT qid,subject,family,template,text,features,base_rate,created_at
       FROM questions WHERE mode='forward' AND day=? AND created_at<=? AND status='open'
       AND family IN ('state','sector','stock','event') AND horizon_days IN (1,5)
       ORDER BY family,template,subject,qid""",(day,cutoff.isoformat(timespec='microseconds'))))


def pack(day,rows,context=evidence):
    if not rows:raise ValueError('empty batch')
    first=min(datetime.fromisoformat(r['created_at']) for r in rows)
    env,quotes=context(day,first)
    examples={}
    items=[]
    notices={}
    for i,row in enumerate(rows):
        template,subject=row['template'],row['subject']
        examples.setdefault(template,row['text'])
        facts=json.loads(row['features'])
        item={k:facts[k] for k in FEATURES if k in facts and facts[k] is not None}
        for event in facts.get('events',[]):
            source=event.get('source')
            if not isinstance(source,dict) or not source.get('title'):continue
            seen=datetime.fromisoformat(event['visible_at'])
            if seen<=first:
                title=str(source['title'])
                titles=notices.setdefault(subject,[])
                if title not in titles:titles.append(title)
        quote=quotes.get(subject,{})
        prev=_number(quote.get('prev_close'))
        close=_number(quote.get('close'))
        if prev and close and prev>0:
            item['return_today']=round(close/prev-1,5)
        if quote.get('valuation_day'):
            item.update({k:quote[k] for k in ('valuation_day','pe_ttm','pb') if quote.get(k) is not None})
        items.append([i,template,subject,_number(row['base_rate']),item])
    return compact(dict(day=day,market_at_close=env,template_examples=examples,announcement_titles=notices,
                         columns=['id','template','subject','base','facts'],rows=items))


def parse_answer(body,rows):
    if not isinstance(body,dict) or not isinstance(body.get('answers'),list):
        raise ValueError('missing answers')
    indexed={}
    duplicates=set()
    for entry in body['answers']:
        if not isinstance(entry,list) or len(entry)!=2:continue
        i,p=entry
        if type(i)!=int or not 0<=i<len(rows) or type(p) not in (int,float):continue
        if not math.isfinite(p) or not 2<=p<=98:continue
        if i in indexed:duplicates.add(i)
        indexed[i]=float(p)/100
    for i in duplicates:indexed.pop(i)
    rejects=body.get('rejects',[])
    if not isinstance(rejects,list):rejects=[]
    rejected=[dict(qid=rows[i]['qid'],symbol=rows[i]['subject']) for i in sorted(
        {j for j in rejects if type(j)==int and j in indexed and rows[j]['family'] in ('stock','event')
         and re.fullmatch(r'(SH|SZ|BJ)\d{6}',rows[j]['subject'])})]
    return indexed,rejected


def flash(system,content):
    path=str(ROOT.parent/'j-brain')
    if path not in sys.path:sys.path.insert(0,path)
    from model_io import call
    question_count=len(json.loads(content.removeprefix(TASK+'\n'))['rows'])
    output_limit=min(16000,max(800,question_count*12+160))
    return call(system,content,max_tokens=output_limit,model_id=FLASH)


def dispatch(db,day,persona,prompt,rows,content,deadline,call=flash,clock=lambda:datetime.now(TZ),batch_at=None):
    """Reserve the paid request before sending; uncertain failures are never rebilled on a retry."""
    now=clock()
    if now>=deadline or not rows:return 'no_open_window'
    version=FLASH
    if persona=='llm-jskill':
        from p1_personas import J_SKILL
        version=datetime.fromtimestamp(J_SKILL.stat().st_mtime,TZ).isoformat(timespec='microseconds')
        if J_SKILL.read_bytes().decode('utf-8-sig')!=prompt:
            return 'skill_changed_before_call'
    note=compact({'model':FLASH,'prompt_version':version})
    with db:
        fields={r[1] for r in db.execute("PRAGMA table_info(p1_model_calls)")}
        if 'prompt_version' not in fields:
            db.execute("ALTER TABLE p1_model_calls ADD COLUMN prompt_version TEXT")
        added=db.execute("""INSERT OR IGNORE INTO p1_model_calls
            (day,forecaster_id,model,batch_at,started_at,status,eligible,answered,tokens,rejected_json,prompt_version)
            VALUES(?,?,?,?,?,?,?,0,NULL,'[]',?)""",
            (day,persona,FLASH,(batch_at or now).isoformat(timespec='microseconds'),
             now.isoformat(timespec='microseconds'),'started',len(rows),version)).rowcount
    if not added:return 'already_attempted'
    usage={}
    try:
        result,usage=call(prompt,TASK+'\n'+content)
        indexed,rejected=parse_answer(result,rows)
        detail=None
        status='complete' if len(indexed)==len(rows) else 'partial' if indexed else 'invalid'
    except Exception as error:
        usage=getattr(error,'details',{}).get('usage',usage)
        status=('account_unavailable' if type(error).__name__=='InsufficientBalanceError'
                or getattr(error,'code',None) in (401,402,403) else 'failed')
        detail=type(error).__name__  # no prompt, raw response or key in logs
        indexed,rejected={},[]
    at=clock()
    if at>=deadline:
        status='late'
        indexed,rejected={},[]
    stamp=at.isoformat(timespec='microseconds')
    tokens=(usage or {}).get('total_tokens')
    with db:
        n=0
        for i,p in sorted(indexed.items()):
            inserted=db.execute("""INSERT OR IGNORE INTO forecasts
                 SELECT 'forward',qid,?,?,?,?,? FROM questions WHERE mode='forward' AND qid=?
                 AND day=? AND status='open' AND created_at<=?""",
                (persona,p,stamp,note,int(tokens or 0) if n==0 else 0,rows[i]['qid'],day,stamp)).rowcount
            n+=inserted
        db.execute("""INSERT INTO forecasters VALUES(?,?,?,?)
                   ON CONFLICT(forecaster_id) DO UPDATE SET version=excluded.version""",
                   (persona,'llm',version,'P1按人格每交易日一次；概率按原始时间入库'))
        db.execute("""UPDATE p1_model_calls SET finished_at=?,status=?,answered=?,tokens=?,
               usage_json=?,rejected_json=?,detail=? WHERE day=? AND forecaster_id=?""",
               (stamp,status,n,tokens,compact(usage or {}),compact(rejected),detail,day,persona))
        db.execute("UPDATE daily_runs SET forecasts=forecasts+? WHERE mode='forward' AND day=?",(n,day))
    return status


def publish_rejections(db,market,day,personas,now):
    from bisect import bisect_right
    from p1_rejected import CallsPending,rejected_questions
    from tournament import _normalize
    at=now.isoformat(timespec='microseconds')
    if now>=_deadline(day,market.calendar):return {'status':'past_deadline'}
    try:
        drafts=rejected_questions(db,market,day,at,personas)
    except CallsPending as error:
        return {'status':'calls_pending','reason':str(error)}
    n=f=0
    with db:
        db.execute('BEGIN IMMEDIATE')
        for draft in drafts:
            qid,family,template,subject,txt,rule,features,horizon,end=_normalize(
                draft,day,market.calendar,bisect_right(market.calendar,day))
            count,hits=db.execute("""SELECT COUNT(*),SUM(outcome) FROM questions
                    WHERE mode='forward' AND family=? AND template=? AND status='resolved' AND resolved_at<?""",
                    (family,template,at)).fetchone()
            base=hits/count if count else None
            written=db.execute("""INSERT OR IGNORE INTO questions(mode,qid,day,created_at,family,template,subject,
                 text,rule,features,horizon_days,resolve_date,base_rate,status) VALUES('forward',?,?,?,?,?,?,?,?,?,?,?,?,'open')""",
                 (qid,day,at,family,template,subject,txt,compact(rule),compact(features),horizon,end,base)).rowcount
            n+=written
            if written and base is not None:
                f+=db.execute("INSERT INTO forecasts VALUES('forward',?,'baseline',?,?,?,0)",
                              (qid,min(.98,max(.02,base)),at,f'已成熟被拒候选 n={count}')).rowcount
        db.execute("UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+? WHERE mode='forward' AND day=?",(n,f,day))
    return {'issued':n,'baselines':f}


def run():
    from p1_phase import released
    now=datetime.now(TZ)
    day=now.date().isoformat()
    if not released(day):return {'day':day,'status':'等待P1'}
    from p1_personas import get_personas
    personas=get_personas()
    with sqlite3.connect(DB,timeout=60) as db:
        rows=question_batch(db,day,now)
        if not rows:return {'day':day,'status':'今日尚无可答新题'}
        db.execute(SCHEMA)
        content=pack(day,rows)
        deadline=_deadline(day,_calendar())
        outcomes={}
        for persona in PERSONAS:
            if persona not in personas:continue
            outcomes[persona]=dispatch(db,day,persona,personas[persona],rows,content,deadline,batch_at=now)
            if outcomes[persona]=='account_unavailable':break
        from market import Market
        outcomes['rejected']=publish_rejections(db,Market('forward'),day,personas,datetime.now(TZ))
        return outcomes


if __name__=='__main__':print(compact(run()))
