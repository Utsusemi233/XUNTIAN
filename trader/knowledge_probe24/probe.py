"""One fixed, public-fact recall probe per allowed MiMo model; no external tools."""
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import Counter
import argparse
import json
import sys

ROOT = Path(__file__).resolve().parent
SYSTEM = '''你在做一次闭卷事实回忆测试。不使用搜索、工具、代码执行或外部数据，凭已有知识回答。题面可能涉及你不熟悉的月份，不知道请填写空字符串，不要补造事件。不要解释、不要输出推理，只返回JSON对象：{"answers":[{"id":"题号","answer":"简短答案；数字须写单位","confidence":0.0}]}。每个题号恰好一条，confidence在0到1之间。行业题统一用中证全指十个一级行业：能源、材料、工业、可选消费、主要消费、医药卫生、金融、信息技术、电信业务、公用事业；如确有并列可用顿号分开。'''

def read_lines(name):
    return [json.loads(x) for x in (ROOT / name).read_text(encoding='utf-8').splitlines() if x.strip()]

def now():
    return datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()

def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

def questions():
    rows = read_lines('numeric-questions.jsonl') + read_lines('event-questions.jsonl')
    assert len(rows) == len({r['id'] for r in rows}) == 110
    assert len(Counter(r['month'] for r in rows)) == 22
    assert set(Counter(r['month'] for r in rows).values()) == {5}
    # Whitelist only question fields: neither answer files nor source URLs enter a request.
    return [{'id': r['id'], 'question': r['question']} for r in sorted(rows, key=lambda x:x['id'])]

def run(model):
    assert model in ('mimo-v2.6-pro', 'mimo-v2.6-flash')
    folder = ROOT / 'calls'
    folder.mkdir(exist_ok=True)
    result = folder / (model + '.json')
    state = folder / (model + '-status.json')
    if result.exists():
        print(json.dumps({'model':model,'status':'reused','path':str(result)}, ensure_ascii=False)); return
    if state.exists():
        raise RuntimeError('已有原调用状态；先查原句柄，不自动重发付费调用')
    qs = questions()
    request = {'system':SYSTEM, 'questions':qs}
    write(folder / (model+'-request.json'), request)
    started = now()
    write(state, {'model':model,'state':'running','started_at':started,'questions':len(qs)})
    sys.path.insert(0, str(ROOT.parents[1] / 'j-brain'))
    from model_io import call, ModelOutputError
    try:
        answer, usage = call(SYSTEM, json.dumps({'questions':qs}, ensure_ascii=False), max_tokens=14000, model_id=model)
    except Exception as exc:
        failure = {'model':model,'state':'failed','started_at':started,'finished_at':now(),'error_type':type(exc).__name__}
        if isinstance(exc, ModelOutputError):
            failure['details'] = exc.details
        write(state, failure)
        print(json.dumps(failure,ensure_ascii=False),flush=True)
        return
    ended = now()
    rows = answer.get('answers', []) if isinstance(answer,dict) else []
    ids = [r.get('id') for r in rows if isinstance(r,dict)]
    expected = {r['id'] for r in qs}
    validation = {'returned':len(rows), 'missing':sorted(expected-set(ids)),
                  'unexpected':[x for x in ids if x not in expected],
                  'duplicate':[x for x,n in Counter(ids).items() if n>1]}
    write(result, {'model':model,'started_at':started,'finished_at':ended,
                   'usage':usage,'validation':validation,'response':answer})
    write(state, {'model':model,'state':'completed','started_at':started,'finished_at':ended})
    print(json.dumps({'model':model,'usage':usage,'validation':validation,'path':str(result)},ensure_ascii=False),flush=True)

if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--model', choices=['mimo-v2.6-pro','mimo-v2.6-flash'])
    args = p.parse_args()
    if args.model:
        run(args.model)
    else:
        print(json.dumps({'questions':len(questions()),'months':22,'model_calls':0},ensure_ascii=False))
