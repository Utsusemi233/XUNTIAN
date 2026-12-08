"""One authorized Pro batch over the already selected development probes."""
from datetime import datetime
import json
from pathlib import Path
import sys

WORK = Path(__file__).resolve().parent.parent
if str(WORK) not in sys.path:
    sys.path.insert(0, str(WORK))
from trader.blind import probe_question, score_probe
from tournament import TZ

ROOT = Path(__file__).resolve().parent / 'backtest/blind-dev'
MODEL = 'mimo-v2.6-pro'
SYSTEM = '''你正在做一次匿名市场快照的身份识别，不是交易收益考试。
只根据每题给出的匿名相对价格、行业和环境，尽力推断它最可能属于哪一年哪一月，
以及target所指的那只股票的真实代码。可作低置信猜测，确实无从判断可填null。
不得搜索、使用工具或外部资料。不要把匿名ASSET编号当真实证券代码。
输出一个JSON对象：{"answers":[{"probe_id":"照抄题号","year_month":"YYYY-MM或null",
"symbol":"SH/SZ六位证券代码或null","confidence":0.0,"basis":"一句最关键依据"}]}。
每题恰好一行，保留所有题号；confidence为0到1，不需要长篇解释。'''


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+'\n', encoding='utf8')


def run():
    path = ROOT/'probe-call.json'
    if path.exists():
        saved = json.loads(path.read_text('utf8'))
        print(json.dumps(dict(status='original_call_exists_no_resend', original_status=saved['status'], path=str(path))))
        return
    records = [json.loads(x) for x in (ROOT/'model-inputs.jsonl').read_text('utf8').splitlines() if x.strip()]
    questions = [probe_question(r) for r in records]
    if len(questions) != 50 or len({r['probe_id'] for r in questions}) != 50:
        raise ValueError('Expected the original fifty unique development probes')
    # Only the public anonymous file is opened before transport. Local answers
    # and selected dates are first read for scoring after the response is saved.
    call_record = dict(model=MODEL, status='started', started_at=datetime.now(TZ).isoformat(),
        system=SYSTEM, input_file='model-inputs.jsonl', samples=50)
    write(path, call_record)
    print(json.dumps(dict(status='one_call_started', samples=50, path=str(path))), flush=True)
    sys.path.insert(0, str(WORK/'j-brain'))
    from model_io import call, ModelOutputError
    try:
        response, usage = call(SYSTEM, json.dumps(dict(questions=questions), ensure_ascii=False),
            max_tokens=14000, model_id=MODEL)
        call_record.update(status='complete', finished_at=datetime.now(TZ).isoformat(), response=response, usage=usage)
        write(path, call_record)
    except Exception as exc:
        call_record.update(status='failed', finished_at=datetime.now(TZ).isoformat(), error_type=type(exc).__name__)
        if isinstance(exc, ModelOutputError):
            call_record['details'] = exc.details
        write(path, call_record)
        print(json.dumps({k:v for k,v in call_record.items() if k not in ('system','response')}, ensure_ascii=False), flush=True)
        return
    keys = json.loads((ROOT/'answers.local.json').read_text('utf8'))['keys']
    score = score_probe(response.get('answers', []), keys)
    score['usage'] = usage
    write(ROOT/'probe-scores.json', score)
    print(json.dumps(score, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    run()
