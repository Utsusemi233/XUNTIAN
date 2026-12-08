"""B31 finite prepare / isolated inference / anonymous export / private scoring."""
from pathlib import Path
import argparse,json,subprocess,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xuntian.text_forward_models import (prepare_run,run_arm,anonymize,score_run,checked_json,ARMS,gate_authorization)

def main():
    p=argparse.ArgumentParser(description=__doc__);subs=p.add_subparsers(dest='operation',required=True)
    q=subs.add_parser('prepare');q.add_argument('--authorization',type=Path,required=True)
    q.add_argument('--authorization-sha256',required=True);q.add_argument('--output',type=Path,required=True)
    for operation in ('infer-pair','infer-arm','anonymize','score'):
        q=subs.add_parser(operation);q.add_argument('--job',type=Path,required=True);q.add_argument('--job-sha256',required=True)
        if operation.startswith('infer'):q.add_argument('--execute-real',action='store_true',required=True)
        if operation=='infer-arm':q.add_argument('--arm',choices=ARMS,required=True)
        if operation=='score':
            q.add_argument('--gold',type=Path,required=True);q.add_argument('--gold-sha256',required=True)
            q.add_argument('--blind-dispositions',type=Path);q.add_argument('--blind-dispositions-sha256')
    args=p.parse_args()
    if args.operation=='prepare':result=prepare_run(args.authorization,args.authorization_sha256,args.output)
    elif args.operation=='infer-arm':
        rows=run_arm(args.job,args.job_sha256,args.arm)
        result={'arm':args.arm,'rows':len(rows),'generation_failed':sum(r['status']=='generation_failed' for r in rows)}
        print(json.dumps(result,ensure_ascii=False));return int(bool(result['generation_failed']))
    elif args.operation=='infer-pair':
        job=checked_json(args.job,args.job_sha256);out=Path(job['output_directory'])
        gate_authorization(job['authorization']['path'],job['authorization']['sha256'])
        order=json.loads((out/'private-map/arm_order.json').read_text(encoding='utf-8'))
        if sorted(order)!=sorted(ARMS):raise ValueError('Invalid pre-created arm order')
        statuses=[]
        for arm in order:
            # The model process receives the label-free job, its hash and arm only.
            process=subprocess.run([sys.executable,'-I','-B','-X','utf8',str(Path(__file__).resolve()),
                'infer-arm','--job',str(args.job),'--job-sha256',args.job_sha256,'--arm',arm,'--execute-real'])
            statuses.append({'arm':arm,'returncode':process.returncode})
        result={'arm_processes':statuses}
        print(json.dumps(result,ensure_ascii=False));return int(any(r['returncode'] for r in statuses))
    elif args.operation=='anonymize':result=anonymize(args.job,args.job_sha256)
    else:
        dispositions=checked_json(args.blind_dispositions,args.blind_dispositions_sha256) if args.blind_dispositions else None
        report=score_run(args.job,args.job_sha256,args.gold,args.gold_sha256,blind_dispositions=dispositions)
        result={'report':str(Path(args.job).parent/'private-score/report.json'),
                'export_denominator':report['export_denominator'],'scoring_denominator':report['frozen_score_denominator'],
                'arms':report['arms']}
    print(json.dumps(result,ensure_ascii=False));return 0

if __name__=='__main__':raise SystemExit(main())
