"""Isolated mechanics example: real historical bars, synthetic rejection only."""
from contextlib import closing
from datetime import datetime,timedelta
import json,sqlite3
from pathlib import Path

from market import Market
from p1_rejected import rejected_questions,resolve_rejected

ROOT=Path(__file__).resolve().parent
DAY='2024-01-02'

def main():
    with closing(sqlite3.connect(f'file:{(ROOT/"tournament.sqlite").as_posix()}?mode=ro',uri=True)) as real:
        original=real.execute("""select qid,day,subject,family,created_at from questions
            where mode='replay' and day=? and family in ('stock','event') order by qid limit 1""",(DAY,)).fetchone()
    if original is None:raise RuntimeError('no source question')
    qid,day,symbol,family,created=original
    finished=datetime.fromisoformat(created)+timedelta(minutes=1)
    issued=finished+timedelta(minutes=1)
    with closing(sqlite3.connect(':memory:')) as demo:
        demo.execute('create table questions(mode,qid,day,subject,family,created_at)')
        demo.execute('create table p1_model_calls(day,forecaster_id,finished_at,status,rejected_json)')
        demo.execute('insert into questions values(?,?,?,?,?,?)',('demo',qid,day,symbol,family,created))
        explicit=json.dumps([{'qid':qid,'symbol':symbol}],ensure_ascii=False)
        for model in ('llm-generic','llm-calm'):
            demo.execute('insert into p1_model_calls values(?,?,?,?,?)',(day,model,finished.isoformat(),'complete',explicit))
        market=Market('replay')
        drafts=rejected_questions(demo,market,day,issued.isoformat(),('llm-generic','llm-calm'),source_mode='demo')
        if len(drafts)!=1:raise RuntimeError(f'expected one deduplicated draft, got {len(drafts)}')
        result=resolve_rejected(market,drafts[0]['rule']['resolve_day'],drafts[0]['rule'])
    output={'kind':'isolated_mechanics_demo','source':'historical replay question and local price bars',
            'model_rejection':'synthetic test input, not an actual model response or model performance',
            'database':'in-memory only; source tournament opened read-only',
            'source_qid':qid,'synthetic_call_finished_at':finished.isoformat(),
            'synthetic_issued_at':issued.isoformat(),'draft':drafts[0],'settlement_example':result}
    (ROOT/'p1_rejected_demo.json').write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    print(json.dumps({'drafts':len(drafts),'symbol':symbol,'entry':drafts[0]['rule']['entry_day'],
                      'resolve':drafts[0]['rule']['resolve_day'],'settlement_example':result,
                      'model_calls':0,'kind':output['kind']},ensure_ascii=False))

if __name__=='__main__':main()
