"""Replay the eleven failed days through production compilation, without API."""
from pathlib import Path
import argparse,json,sqlite3
from types import SimpleNamespace
from model_eight_exam import EightAccount
from model_exam_minutes import named_bundle
from model_exam_input import restore_and_validate
from model_six_exam import context,transform
from model_real_exam import BOOK


def run(root,*,account_type=EightAccount,minimum_successful=10):
    root=Path(root);bundle=named_bundle();a=account_type.__new__(account_type)
    a.out=root/'conversion-regression';(a.out/'checks').mkdir(parents=True,exist_ok=True)
    a.b=bundle;a.names={v:i for i,v in enumerate(bundle['symbols'])};a.daily_warnings={}
    with sqlite3.connect((root/'training.sqlite').resolve().as_uri()+'?mode=ro',uri=True) as db:
        states=[json.loads(r[0]) for r in db.execute("SELECT state FROM history WHERE id=? AND kind IN ('INIT','CLOSE') ORDER BY seq",(BOOK,))]
    results=[]
    for error in map(json.loads,(root/'errors.jsonl').read_text('utf8').splitlines()):
        day=error['day'];f=json.loads((root/'inputs'/f'{day}.json').read_text('utf8'));p=f['payload'];key=f['key'];a.active_day=day
        a.s=next(state for state in reversed(states) if not state['close_days'] or state['close_days'][-1]<day)
        a.input=SimpleNamespace(fact_registry=f['sources']['facts'],constants={});a.session_payload=p;a.session_context=context(p);a.plan_key=key
        text=(root/'narratives'/f'{day}-narrative-{a.version}-0.md').read_text('utf8');accepted=None;errors=[];used=None
        for path in sorted((root/'calls').glob(day+f'-convert-{a.version}-0-*.json')):
            record=json.loads(path.read_text('utf8'))
            if record.get('status')!='complete':continue
            try:
                raw=a.compile_answer(record['response'],text,key,p)
                accepted=restore_and_validate(raw,key,a.s,key['decision_at'],candidate_types=False,allow_uncompiled=True,story_limit=None,partial_conditions=True,require_reasons=False);used=path.name;break
            except (ValueError,KeyError,TypeError,AttributeError,IndexError) as exc:errors.append(type(exc).__name__+':'+str(exc))
        revisions={}
        if accepted:
            for path in sorted((root/'calls').glob(day+'-*-convert-context*.json')):
                record=json.loads(path.read_text('utf8'));prose=record['payload'].get('原文','');identity=path.name.replace('-repair','')
                if record.get('status')!='complete':continue
                try:
                    raw=a.normalize_conversion(record['response'],prose,revision=True);a.revision_probabilities(raw,prose)
                    raw=transform(raw,prose,a.input.fact_registry,key,p)
                    if {v['id'] for v in raw['scenarios']}!={v['id'] for v in accepted['scenarios']}:raise ValueError('Revision identities changed')
                    revisions[identity]=dict(ok=True,source=path.name)
                except (ValueError,KeyError,TypeError,AttributeError,IndexError) as exc:
                    if not revisions.get(identity,{}).get('ok'):revisions[identity]=dict(ok=False,error=type(exc).__name__+':'+str(exc))
        result=dict(day=day,ok=bool(accepted) and all(r['ok'] for r in revisions.values()),night_ok=bool(accepted),source=used,errors=errors,revisions=revisions)
        results.append(result);print(json.dumps(result,ensure_ascii=False),flush=True)
    report=dict(samples=len(results),successful=sum(r['ok'] for r in results),minimum_successful=minimum_successful,passed=sum(r['ok'] for r in results)>=minimum_successful,api_calls=0,results=results)
    (a.out/'regression.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');return report

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('root',type=Path);p.add_argument('--bold',action='store_true');p.add_argument('--minimum-successful',type=int,default=10);args=p.parse_args()
    from model_nine_exam import NineAccount
    report=run(args.root,account_type=NineAccount if args.bold else EightAccount,minimum_successful=args.minimum_successful)
    print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False));raise SystemExit(0 if report['passed'] else 1)
