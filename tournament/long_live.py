"""Publish #11's long questions only after P0 acceptance and settle them on the common scoreboard."""
import json
from datetime import datetime
from pathlib import Path
import sqlite3
import sys

import numpy as np
from tournament import DB, ROOT, TZ, _deadline, _normalize, compact
from long_questions import RULES, generate_long, history_before, resolve_long
from p1_phase import CONTROL, START, released

TEMPLATES=('index_beats_hs300_20d','index_beats_hs300_60d','beats_size50_20d','beats_size50_60d')
MARKS=','.join('?' for _ in TEMPLATES)
def post(db, market, day, asof, inputs, bars, history, clock):
    if asof.date().isoformat()!=day or (asof.hour,asof.minute)<(20,10):
        raise ValueError('长题只在当日例行收盘任务中发布')
    if not db.execute("SELECT 1 FROM daily_runs WHERE mode='forward' AND day=? AND issued>0",(day,)).fetchone():
        return dict(status='core_not_published',day=day)
    pos=market.calendar.index(day)
    n_res=n_void=0
    with db:
        for qid,raw in db.execute(f"""SELECT qid,rule FROM questions WHERE mode='forward' AND status='open'
                AND resolve_date<=? AND template IN ({MARKS})""",(day,*TEMPLATES)).fetchall():
            result=resolve_long(market,day,json.loads(raw),bars)
            if result=='pending':continue
            if result not in (0,1,'void'):raise ValueError('unknown long outcome')
            void=result=='void'
            stamp=clock().isoformat(timespec='microseconds')
            changed=db.execute("UPDATE questions SET status=?,outcome=?,resolved_at=?,resolution_note=? WHERE mode='forward' AND qid=? AND status='open'",
                       ('void' if void else 'resolved',None if void else int(result),stamp,'长题：按原始入场及到期日结算',qid)).rowcount
            n_void+=changed*int(void);n_res+=changed*int(not void)
        if n_res or n_void:
            db.execute("UPDATE daily_runs SET resolved=resolved+?,void=void+? WHERE mode='forward' AND day=?",(n_res,n_void,day))
    families={r[0] for r in db.execute(f"SELECT DISTINCT family FROM questions WHERE mode='forward' AND day=? AND template IN ({MARKS})",(day,*TEMPLATES))}
    if families=={'sector','stock'}:
        return dict(status='already_published',day=day,resolved=n_res,void=n_void)
    members,member_day,closes,val=inputs(day,market)
    history=history(day)
    for tpl,raw,y in db.execute(f"""SELECT template,features,outcome FROM questions WHERE mode='forward'
        AND status='resolved' AND resolved_at<? AND template IN ({MARKS})""",
        (clock().isoformat(timespec='microseconds'),*TEMPLATES)):
        feat=json.loads(raw)
        history[tpl].observe(np.array([[feat[k+'_bin'] for k in RULES]]),np.array([y]))
    assembled=[]
    for draft,forecasts in generate_long(day,market,members,member_day,closes,val,history):
        if draft['family'] in families:continue
        if draft['family']=='sector' and (day not in closes.index or
                not np.isfinite(closes.loc[day].get(draft['subject'],np.nan))):
            continue
        assembled.append((_normalize(draft,day,market.calendar,pos+1),forecasts))
    made=clock()
    if made.date().isoformat()!=day or made>=_deadline(day,market.calendar):
        raise ValueError('过期不补发长题')
    stamp=made.isoformat(timespec='microseconds')
    added=answered=0
    with db:
        db.executemany('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',
               [(r,'rule','long.1','按发布前已成立的20/60日条件频率') for r in RULES])
        for q,p in assembled:
            qid,f,t,s,txt,rule,features,h,end=q
            inserted=db.execute("""INSERT OR IGNORE INTO questions(mode,qid,day,created_at,family,template,subject,text,rule,
                features,horizon_days,resolve_date,base_rate,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'open')""",
                ('forward',qid,day,stamp,f,t,s,txt,compact(rule),compact(features),h,end,p['baseline'])).rowcount
            if not inserted:continue
            added+=1;answered+=len(p)
            db.executemany("INSERT INTO forecasts VALUES('forward',?,?,?,?,?,0)",
                [(qid,k,float(v),stamp,'20/60日；只训练已成熟历史') for k,v in p.items()])
        db.execute("UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+? WHERE mode='forward' AND day=?",
                   (added,answered,day))
    return dict(day=day,issued=added,forecasts=answered,
                resolved=n_res,void=n_void,membership_day=member_day)


def main():
    now=datetime.now(TZ);day=now.date().isoformat()
    if not released(day):return dict(status='P1等待日期或P0验收',day=day)
    from long_live_inputs import get_live_inputs,load_index_bars
    from market import Market
    market=Market('forward')
    if day not in market.calendar:return dict(status='非交易日',day=day)
    with sqlite3.connect(DB,timeout=60) as db:
        return post(db,market,day,now,get_live_inputs,load_index_bars(day),history_before,lambda:datetime.now(TZ))


if __name__=='__main__':print(json.dumps(main(),ensure_ascii=False))
