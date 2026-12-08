"""New teacher material -> literal-score forecasts and today's trader context.

This sidecar owns its teacher_* questions. It does not reissue old material or
change the frozen P0 path; attach after the first-launch freeze has ended.
"""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pandas as pd
from sklearn.isotonic import IsotonicRegression

from interpret_teachers20 import OUT, WORK, TZ, QUESTIONS, interpret
from score_teachers20 import targets, canonical_question

sys.path.insert(0, str(WORK / 'tournament'))
from tournament import DB, _calendar, compact
from p1_phase import released
from forward_ops import closing_window, backup_forward

INBOX = OUT / 'forward-materials.jsonl'
IDS = {'李大霄': 'human-li', '靳卫萍': 'human-jin'}


def instant(value):
    if not value:
        return None
    result = datetime.fromisoformat(value)
    return result.astimezone(TZ) if result.tzinfo else None


def materials_for(day, calendar, path=INBOX, *, cutoff=None):
    """Include newly observed public material, preserving its publication date."""
    position = calendar.index(day)
    cutoff = cutoff or instant(day + 'T20:10:00+08:00')
    before = instant(calendar[position-1] + 'T20:10:00+08:00') if position else cutoff-timedelta(days=1)
    if not path.exists():
        return []
    result = {}
    for line in path.read_text('utf-8-sig').splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        published, observed = instant(row.get('published_at')), instant(row.get('observed_at'))
        # Member-group derivatives have their own authorized local producer.
        if (row.get('visibility') != 'public' or row.get('speaker') not in IDS
                or not row.get('text') or not str(row.get('url', '')).startswith('https://')):
            continue
        if published is None or observed is None or not before < max(published,observed) <= cutoff:
            continue
        result.setdefault(row['id'], row)
    return list(result.values())


def save_packet(packet, path=None):
    """Preserve J/Jin derivatives when this public-material producer updates the day."""
    path = path or WORK/'trader/teacher-signals'/f"{packet['day']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    prior = json.loads(path.read_text('utf-8-sig')) if path.exists() else {}
    if prior and prior.get('day') != packet['day']:
        raise ValueError('teacher packet day mismatch')
    merged = dict(prior, **packet)
    for field in ('public_summaries','sanitized_summaries'):
        if field not in prior and field not in packet:continue
        rows=list(prior.get(field,[]))
        # Refreshing a packet does not make identical text newly available.
        # Changed text keeps its new clock alongside the earlier visible version.
        def content(row):return {k:v for k,v in row.items() if k not in ('observed_at','available_at')}
        for row in packet.get(field,[]):
            if not any(content(old)==content(row) for old in rows):rows.append(row)
        merged[field]=rows
    for field in ('available_at', 'source_cutoff'):
        stamps = [instant(x[field]) for x in (prior, packet) if x.get(field)]
        merged[field] = max(stamps).isoformat()
    merged.setdefault('forecasts', [])
    merged.setdefault('li_alert', None)
    known = merged.get('public_summaries', []) + merged.get('sanitized_summaries', [])
    merged['missing'] = [s for s in ('J','李大霄','靳卫萍') if not any(x.get('speaker') == s for x in known)]
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding='utf8')
    return path


def context():
    """Public text for the same nightly trader call; no paid interpretation or new question."""
    at = datetime.now(TZ)
    calendar = _calendar()
    day = (at.date()-timedelta(days=int(at.hour < 9))).isoformat()
    if day not in calendar or at < instant(day+'T21:00:00+08:00'):
        return dict(status='before_teacher_context_window', day=day)
    if at >= closing_window(day)[1]:
        return dict(status='outside_teacher_context_window', day=day)
    summaries = []
    for row in materials_for(day, calendar, cutoff=at):
        saved = OUT/'signals'/(row['id']+'.json')
        interpreted = json.loads(saved.read_text('utf8')) if saved.exists() else {}
        ready = instant(interpreted.get('available_at'))
        if ready is not None and ready <= at:
            summary = interpreted['summary']
            available = interpreted['available_at']
        else:
            # A short public caption can enter the already-authorized nightly call directly.
            text = row['text']
            summary = '公开原文摘录（非额外模型归纳）：'+text[:3000]
            if len(text)>3000:summary += '〔仅截取前3000字，非全文摘要〕'
            available = at.isoformat()
        summaries.append({k:row[k] for k in ('id','speaker','published_at','observed_at','url','visibility')}
                         | dict(summary=summary,available_at=available))
    path = save_packet(dict(day=day,available_at=at.isoformat(),source_cutoff=at.isoformat(),
                            public_summaries=summaries))
    return dict(day=day,status='context_ready',public_materials=len(summaries),model_calls=0,output=str(path))


def prices_known(at):
    path = WORK / 'tournament/midline19/bars.parquet'
    if not path.exists():
        return pd.DataFrame()
    frame = pd.read_parquet(path)
    known = pd.to_datetime(frame.observed_at, utc=True, errors='coerce') <= at
    return frame.loc[known & frame.day.le(at.date().isoformat())].drop_duplicates(['symbol', 'day']).set_index(['symbol', 'day'])


def label(bars, calendar, day, question):
    """Identical entry/horizon to the teacher historical study; absent data stays pending."""
    symbol, horizon, metric = targets(question)
    pos = calendar.index(day)
    if pos+horizon >= len(calendar):
        return None
    entry, end = calendar[pos+1], calendar[pos+horizon]
    try:
        op, end_px = float(bars.loc[(symbol, entry), 'open']), float(bars.loc[(symbol, end), 'close'])
        bo, be = float(bars.loc[('SH000300', entry), 'open']), float(bars.loc[('SH000300', end), 'close'])
        if not all(np.isfinite(v) and v > 0 for v in (op, end_px, bo, be)):
            return None
        if metric == 'closing_drawdown':
            dates = calendar[pos+1:pos+horizon+1]
            path = np.r_[op, bars.reindex([(symbol, d) for d in dates]).close.to_numpy(float)]
            if not np.isfinite(path).all() or (path <= 0).any():
                return None
            value = float(np.max(1-path/np.maximum.accumulate(path)))
            outcome = int(value > .05)
        else:
            value = end_px/op-1-(be/bo-1 if metric == 'excess' else 0)
            outcome = int(value > 0)
        return dict(outcome=outcome, value=value, entry_day=entry, end_day=end)
    except (KeyError, AttributeError, TypeError, ValueError):
        return None


def baseline(bars, calendar, day, question):
    horizon = targets(question)[1]
    stop = calendar.index(day)-horizon
    outcomes = []
    for signal in reversed(calendar[:max(0, stop)]):
        answer = label(bars, calendar, signal, question)
        if answer:
            outcomes.append(answer['outcome'])
        if len(outcomes) == 250:
            break
    return float(np.mean(outcomes)) if outcomes else .5, len(outcomes)


def mapped_probability(prior, score, base):
    if len(prior) < 30 or len({x[0] for x in prior}) < 2:
        return base, 'baseline_under_30_or_constant_score'
    fit = IsotonicRegression(increasing='auto', out_of_bounds='clip', y_min=.02, y_max=.98)
    fit.fit([x[0] for x in prior], [x[1] for x in prior])
    return float(fit.predict([score])[0]), 'isotonic_ascending' if fit.increasing_ else 'isotonic_descending'


def prior_scores(db, speaker, question, day, at):
    result = {}
    history = OUT / 'historical-cases.csv'
    if history.exists():
        frame = pd.read_csv(history)
        frame = frame.loc[frame.speaker.eq(speaker) & frame.question_id.eq(question)
                          & frame.status.eq('mature') & frame.end_day.lt(day)]
        for row in frame.to_dict('records'):
            ids = str(row['material_ids']).split(',')
            clocks = []
            for material in ids:
                path = OUT / 'signals' / (material + '.json')
                if path.exists():
                    clocks.append(instant(json.loads(path.read_text('utf8')).get('available_at')))
            if len(clocks) == len(ids) and all(t and t <= at for t in clocks):
                result[row['day']] = (float(row['literal_score']), int(row['outcome']))
    for old_day, y, note, resolved in db.execute("""SELECT q.day,q.outcome,f.note,q.resolved_at
        FROM questions q JOIN forecasts f USING(mode,qid) WHERE q.mode='forward'
        AND q.template=? AND f.forecaster_id=? AND q.status='resolved' AND q.resolve_date<?""",
        ('teacher_' + question, IDS[speaker], day)):
        if instant(resolved) and instant(resolved) < at:
            result[old_day] = (float(json.loads(note)['literal_score']), int(y))
    return list(result.values())


def settle(db, day, at, bars, calendar):
    count = 0
    for qid, signal, raw in db.execute("""SELECT qid,day,rule FROM questions WHERE mode='forward'
        AND status='open' AND resolve_date<=? AND template LIKE 'teacher_%'""", (day,)).fetchall():
        rule = json.loads(raw)
        if not rule.get('_teacher_question'):
            continue
        answer = label(bars, calendar, signal, rule['teacher_question'])
        if answer is None:
            continue
        count += db.execute("""UPDATE questions SET status='resolved',outcome=?,resolved_at=?,resolution_note=?
            WHERE mode='forward' AND qid=? AND status='open'""",
            (answer['outcome'], at.isoformat(), compact(answer), qid)).rowcount
    return count


def publish(db, day, at, materials, bars, calendar):
    """No model call here: use the single saved interpretation per material."""
    groups = defaultdict(list)
    summaries = []
    for material in materials:
        path = OUT / 'signals' / (material['id'] + '.json')
        if not path.exists():
            continue
        r = json.loads(path.read_text('utf8'))
        if instant(r.get('available_at')) is None or instant(r['available_at']) > at:
            continue
        summaries.append({k: material[k] for k in ('id', 'speaker', 'published_at', 'observed_at', 'url', 'visibility')}
                         | dict(summary=r['summary'], available_at=r['available_at']))
        applicable = {s['question_id'] for s in r['signals'] if s['applicable']}
        for signal in r['signals']:
            if signal['applicable']:
                question = canonical_question(signal['question_id'])
                if question != signal['question_id'] and question in applicable:
                    continue
                groups[material['speaker'], question].append(dict(signal, material_id=material['id']))
    issued = written = 0
    output = []
    for (speaker, question), readings in sorted(groups.items()):
        score = float(np.mean([r['literal_score'] for r in readings]))
        subject, horizon, metric = targets(question)
        pos = calendar.index(day)
        if pos+horizon >= len(calendar):
            continue
        qid = f'{day}:teacher:teacher_{question}:{subject}'
        existing = db.execute("SELECT base_rate FROM questions WHERE mode='forward' AND qid=?", (qid,)).fetchone()
        base, base_n = (float(existing[0]), None) if existing else baseline(bars, calendar, day, question)
        prior = prior_scores(db, speaker, question, day, at)
        probability, mapping = mapped_probability(prior, score, base)
        note = dict(literal_score=score, context_score=float(np.mean([r['score'] for r in readings])),
                    mapping=mapping, prior_n=len(prior), base_n=base_n,
                    material_ids=[r['material_id'] for r in readings], historical_mapping_reference=True)
        if not existing:
            rule = dict(_teacher_question=True, teacher_question=question, subject=subject, metric=metric,
                        signal_day=day, horizon=horizon, fee=0., price_basis='raw_index', benchmark='SH000300')
            family = 'state' if question.startswith('hs300_') else 'sector'
            db.execute("""INSERT INTO questions(mode,qid,day,created_at,family,template,subject,text,rule,
                features,horizon_days,resolve_date,base_rate,status) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'open')""",
                ('forward', qid, day, at.isoformat(), family, 'teacher_'+question, subject, QUESTIONS[question],
                 compact(rule), '{}', horizon, calendar[pos+horizon], base))
            db.execute("INSERT INTO forecasts VALUES('forward',?,?,?,?,?,0)",
                       (qid, 'baseline', base, at.isoformat(), compact(dict(prior_n=base_n))))
            issued += 1
            written += 1
        written += db.execute("INSERT OR IGNORE INTO forecasts VALUES('forward',?,?,?,?,?,0)",
                              (qid, IDS[speaker], probability, at.isoformat(), compact(note))).rowcount
        output.append(dict(qid=qid, speaker=speaker, question=question, probability=probability, **note))
    alert = [r['literal_score'] for (sp, q), group in groups.items()
             if sp == '李大霄' and q == 'hs300_drawdown_gt5_20d' for r in group]
    packet = dict(day=day, available_at=at.isoformat(), source_cutoff=day+'T20:10:00+08:00',
                  public_summaries=summaries, forecasts=output, li_alert=max(alert) if alert else None,
                  missing=[s for s in IDS if not any(r['speaker'] == s for r in summaries)])
    return issued, written, packet


def daily():
    at = datetime.now(TZ)
    calendar = _calendar()
    day = (at.date()-timedelta(days=int(at.hour < 9))).isoformat()
    if day not in calendar or not released(day):
        return dict(status='teacher_forward_not_released', day=day)
    start, end = closing_window(day)
    if not start <= at < end:
        return dict(status='outside_teacher_publication_window', day=day)
    with closing(sqlite3.connect(DB, timeout=90)) as db:
        if not db.execute("SELECT 1 FROM daily_runs WHERE mode='forward' AND day=?", (day,)).fetchone():
            return dict(status='core_not_published', day=day)
        rows = materials_for(day, calendar)
        sys.path.insert(0, str(WORK/'j-brain'))
        for row in rows:
            interpret(row)
        at = datetime.now(TZ)
        if at >= end:
            return dict(status='missed_deadline_after_interpretation', day=day)
        bars = prices_known(at)
        with db:
            db.execute('BEGIN IMMEDIATE')
            db.executemany('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',
                           [(name, 'human', 'interpret20.1', 'Literal-score calibration; historical readings are reference only')
                            for name in IDS.values()])
            settled = settle(db, day, at, bars, calendar)
            issued, written, packet = publish(db, day, at, rows, bars, calendar)
            db.execute("UPDATE daily_runs SET issued=issued+?,forecasts=forecasts+?,resolved=resolved+? WHERE mode='forward' AND day=?",
                       (issued, written, settled, day))
        path = save_packet(packet)
        if issued or written or settled:
            backup_forward(db, day)
    return dict(day=day, materials=len(rows), issued=issued, forecasts=written, resolved=settled,
                missing=packet['missing'], output=str(path))


if __name__ == '__main__':
    print(compact(context() if sys.argv[1:] == ['context'] else daily()))
