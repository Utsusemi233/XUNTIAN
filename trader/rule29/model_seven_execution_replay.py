"""Faithful execution replay; previous paid records are immutable reuse sources."""
from pathlib import Path
import sys,json,argparse
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import model_seven_exam as exam
from observation import atomic_json

ROOT=HERE/'daily_exam_v2/model-v31-real-supp7-execution-v2'

def run(resume=False):
    original=exam.ROOT
    if not json.loads((original/'first-batch-selfcheck.json').read_text('utf8'))['passed']:raise ValueError('First-batch gate not passed')
    ROOT.mkdir(exist_ok=True)
    config=ROOT/'reuse-source.json';expected=dict(root=str(original.resolve()),cost_roots=[str(HERE/'daily_exam_v2/model-v31-real-supp7-execution')],reason='原执行转写遗漏撤单/误加限价触发及AND/OR；保留原账，以相同经济输入复用原答卷，输入变化重新推演')
    if config.exists() and json.loads(config.read_text('utf8'))!=expected:raise ValueError('Replay source changed')
    if not config.exists():atomic_json(config,expected)
    from shutil import copyfile
    if not (ROOT/'first-batch-selfcheck.json').exists():copyfile(original/'first-batch-selfcheck.json',ROOT/'first-batch-selfcheck.json')
    exam.ROOT=ROOT
    return exam.run(resume)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--resume-ended-account',action='store_true');args=parser.parse_args()
    print(json.dumps(run(args.resume_ended_account),ensure_ascii=False))
