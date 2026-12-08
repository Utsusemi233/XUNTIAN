"""Publish the completed, fixed Kronos replay to the common historical scoreboard."""
import csv
import json
import math
import sqlite3
from collections import Counter
from contextlib import closing

from p1_kronos import RUN,TEMPLATES,p1_questions
from tournament import DB,compact


def ingest(db,rows):
    db.row_factory=sqlite3.Row
    issued=Counter()
    forecasts=Counter()
    resolved=Counter()
    cold=Counter()
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)",
                   ('ml-kronos','ml','P1.1','Kronos-small 原权重；每指数32条路径，120日输入；2024年6月前或与预训练重叠'))
        for row in rows:
            qid,day,template=row['qid'],row['day'],row['template']
            if template not in TEMPLATES:raise ValueError('unexpected Kronos replay template')
            if template==TEMPLATES[2]:
                d=next(p1_questions(None,day))
                at=day+'T20:10:01.000000+08:00'
                y=int(float(row['outcome'])) if row['outcome'] else None
                end=row['resolve_date']
                finished=end+'T20:10:00.000000+08:00' if y is not None else None
                base=float(row['baseline_prob']) if row['baseline_prob'] else None
                n=db.execute("""INSERT OR IGNORE INTO questions(mode,qid,day,created_at,family,template,
                    subject,text,rule,features,horizon_days,resolve_date,base_rate,status,outcome,resolved_at)
                    VALUES('replay',?,?,?,'state',?,?,?,?,?,5,?,?,?,?,?)""",
                    (qid,day,at,template,d['subject'],d['text'],compact(d['rule']),'{}',end,base,
                     'resolved' if y is not None else 'open',y,finished)).rowcount
                if n:
                    issued[day]+=1
                    if y is not None:resolved[end]+=1
                    if base is None:cold[day]+=1
                    else:
                        forecasts[day]+=db.execute("""INSERT INTO forecasts VALUES('replay',?,'baseline',?,?,?,0)""",
                                                 (qid,base,at,'同模板当时已成熟的历史频率')).rowcount
            else:
                q=db.execute("SELECT created_at FROM questions WHERE mode='replay' AND qid=?",(qid,)).fetchone()
                if q is None:raise ValueError(f'no historical question for {qid}')
                at=q['created_at']
            if row['prob']:
                prob=float(row['prob'])
                if not math.isfinite(prob) or not .02<=prob<=.98:raise ValueError('invalid path probability')
                forecasts[day]+=db.execute("INSERT OR IGNORE INTO forecasts VALUES('replay',?,'ml-kronos',?,?,?,0)",
                      (qid,prob,at,'原权重32条路径；历史回放时钟，不计入前向')).rowcount
        for day in set(issued)|set(forecasts)|set(resolved)|set(cold):
            if not any((issued[day],forecasts[day],resolved[day],cold[day])):continue
            n=db.execute("""UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+?,resolved=resolved+?,
                       cold_start=cold_start+? WHERE mode='replay' AND day=?""",
                       (issued[day],forecasts[day],resolved[day],cold[day],day)).rowcount
            if n!=1:raise ValueError(f'missing replay issue/settlement session {day}')
    return dict(mode='replay',added_questions=sum(issued.values()),added_probabilities=sum(forecasts.values()),
                added_settled=sum(resolved.values()))


if __name__=='__main__':
    with closing(sqlite3.connect(DB,timeout=90)) as db, (RUN/'paired_predictions.csv').open(encoding='utf-8-sig',newline='') as stream:
        print(json.dumps(ingest(db,csv.DictReader(stream)),ensure_ascii=False))
