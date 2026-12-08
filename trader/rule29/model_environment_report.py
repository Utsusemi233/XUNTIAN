"""Paired policy comparison; queued replay audit/auction follow the experiment."""
from pathlib import Path
from datetime import datetime
import argparse,json,sys,time
HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE),str(WORK/'j-brain')]
from observation import atomic_json
from model_environment_exam import ROOT


def equity_metrics(days):
    peak=1e7;dd=0.;failures=warnings=trades=0;value=1e7
    for day in days:
        value=day['equity']['equity'];peak=max(peak,value);dd=max(dd,1-value/peak)
        failures+=bool(day.get('session_error'));warnings+=day.get('review',{}).get('warnings_count',0);trades+=len(day['trades'])
    return dict(sessions=len(days),net_return=value/1e7-1,equity=value,max_drawdown=dd,failed_days=failures,warnings=warnings,trades=trades)


def exposure_attribution(hidden,visible,bundle):
    """Reference only actual, feasible control fills; never assume a limit fills."""
    names={a:i for i,a in enumerate(bundle['symbols'])};dates={d:i for i,d in enumerate(bundle['days'])};saved=missed=0.;details=[]
    for a,z in zip(hidden,visible):
        day=a['equity']['day'];bought={}
        for trade in a['trades']:
            if trade['side']!='buy':continue
            row=bought.setdefault(trade['symbol'],dict(quantity=0.,cost=0.,orders=[]));row['quantity']+=trade['quantity'];row['cost']+=trade['quantity']*trade['price'];row['orders'].append(trade['order_id'])
        positions=lambda d:{s:sum(p['quantity'] for p in d.get('positions',[]) if p['symbol']==s) for s in {p['symbol'] for p in d.get('positions',[])}}
        ha,za=positions(a),positions(z)
        for symbol,fill in bought.items():
            less=min(fill['quantity'],max(0.,ha.get(symbol,0)-za.get(symbol,0)))
            if not less or symbol not in names:continue
            t=dates[day];j=names[symbol];close=float(bundle['data']['close'][t,j]/bundle['data']['factor'][t,j]);entry=fill['cost']/fill['quantity'];pnl=less*(close-entry)
            saved+=max(0.,-pnl);missed+=max(0.,pnl)
            details.append(dict(day=day,symbol=symbol,less_exposure_shares=less,executable_control_price=entry,control_order_ids=fill['orders'],close=close,prudence_gain_yuan=max(0.,-pnl),missed_gain_yuan=max(0.,pnl)))
    return dict(prudence_gain_yuan=saved,missed_gain_yuan=missed,details=details,scope='按无环境官版真实成交价，较其少持的当日买入份额至收盘价格归因；费用与其他持仓影响另在净值差体现，不把未穿价/封死单假设成交')


def report(root=ROOT,final=False):
    from model_replay_runtime import committed_days
    root=Path(root);common=[day+'.json' for day in sorted(set(committed_days(root/'hidden'))&set(committed_days(root/'visible')))]
    if not common:
        result=dict(status='final_incomplete' if final else 'waiting_first_pair',sessions=0,noninferior=False,production_enforcement_allowed=False)
        if final:(root/'comparison').mkdir(exist_ok=True);atomic_json(root/'comparison/latest.json',result)
        return result
    sides=[[json.loads((root/arm/'days'/day).read_text('utf8')) for day in common] for arm in ('hidden','visible')]
    from model_exam_minutes import named_bundle
    bundle=named_bundle();a,z=map(equity_metrics,sides);attribution=exposure_attribution(*sides,bundle)
    comparable=sum('2026-01-05'<=d<='2026-11-06' for d in bundle['days'])
    invariant=[]
    for day in common:
        pa=json.loads((root/'hidden/inputs'/day).read_text('utf8'));pz=json.loads((root/'visible/inputs'/day).read_text('utf8'))
        if pa['key']['candidate_symbols']!=pz['key']['candidate_symbols']:invariant.append(day+':候选不同')
        if pa['sources']['controlled_market']['sha256']!=pz['sources']['controlled_market']['sha256']:invariant.append(day+':市场不同')
    valid=len(common)==comparable and not invariant and not a['failed_days'] and not z['failed_days']
    not_inferior=valid and z['net_return']>=a['net_return'] and z['max_drawdown']<=a['max_drawdown']
    result=dict(status='final' if final else 'running',sessions=len(common),through=common[-1][:10],expected_sessions=comparable,hidden=a,visible=z,net_difference_yuan=z['equity']-a['equity'],attribution=attribution,protocol_violations=invariant,valid_complete_comparison=valid,noninferior=not_inferior,production_enforcement_allowed=not_inferior,gate='完整同日样本、零技术失败、同候选同市场；环境官净收益不低且最大回撤不高，才允许建议正式强制接入')
    path=root/'comparison';path.mkdir(exist_ok=True);atomic_json(path/'latest.json',result)
    input_quality(root,common,sides)
    if len(common)%20==0 or final:
        checkpoint=path/f'{len(common)}日同日对照.json'
        if not checkpoint.exists():
            atomic_json(checkpoint,result)
            line=f"{len(common)}日截至{result['through']}：无环境官{a['net_return']:+.2%}/有环境官{z['net_return']:+.2%}，少亏价格归因¥{attribution['prudence_gain_yuan']:.2f}、错过¥{attribution['missed_gain_yuan']:.2f}；净值差¥{result['net_difference_yuan']:.2f}，技术失败{a['failed_days']}/{z['failed_days']}，正式强制接入={not_inferior}。"
            with (path/'checkpoints.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(conclusion=line,path=str(checkpoint)),ensure_ascii=False)+'\n')
            print(line,flush=True)
    return result


def input_quality(root,common,sides):
    """Descriptive weekly byte/recognition/missed-opportunity observations."""
    import csv,statistics
    daily=[];weekly={};correlations={}
    for arm,days in zip(('hidden','visible'),sides):
        for filename,closed in zip(common,days):
            day=filename[:10];calls=[]
            for path in (root/arm/'calls').glob(day+'-*.json'):
                record=json.loads(path.read_text('utf8'))
                if record.get('status')=='complete' and record.get('model')=='mimo-v2.6-pro':calls.append(record['input_bytes'])
            if not calls:continue
            matched=any(not row.get('invalid') for row in closed.get('review',{}).get('recognition',[]))
            cost=closed.get('cowardice',{}).get('opportunity_yuan',0.)
            row=dict(day=day,arm=arm,mean_pro_input_bytes=sum(calls)/len(calls),recognition_matched_proxy=int(matched),cowardice_price_opportunity_yuan=cost,pro_calls=len(calls));daily.append(row)
            week=datetime.fromisoformat(day).strftime('%G-W%V');weekly.setdefault((arm,week),[]).append(row)
        sample=[r for r in daily if r['arm']==arm];x=[r['mean_pro_input_bytes'] for r in sample]
        correlations[arm]={}
        for field in ('recognition_matched_proxy','cowardice_price_opportunity_yuan'):
            y=[r[field] for r in sample];correlations[arm][field]=statistics.correlation(x,y) if len(x)>=10 and len(set(x))>1 and len(set(y))>1 else None
    if daily:
        with (root/'comparison/输入字节与质量.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(daily[0]));writer.writeheader();writer.writerows(daily)
    rows=[dict(arm=arm,week=week,sessions=len(values),mean_input_bytes=sum(r['mean_pro_input_bytes'] for r in values)/len(values),recognition_match_rate_proxy=sum(r['recognition_matched_proxy'] for r in values)/len(values),cowardice_price_opportunity_yuan=sum(r['cowardice_price_opportunity_yuan'] for r in values)) for (arm,week),values in weekly.items()]
    atomic_json(root/'comparison/输入周报.json',dict(weeks=rows,correlations=correlations,scope='各臂内描述相关，不用于重新校准阈值；认法成立代理不是叙事真伪，懦弱成本代理不当可实现净利润'))


def watch(root=ROOT):
    root=Path(root);ended={'failed','complete','complete_with_errors','stopped_attention','bounded_segment_complete'}
    while True:
        statuses=[json.loads((root/arm/'worker-status.json').read_text('utf8')) if (root/arm/'worker-status.json').exists() else {} for arm in ('hidden','visible')]
        try:
            finished=all(r.get('status') in ended for r in statuses);result=report(root,finished)
            atomic_json(root/'controller-status.json',dict(status='experiment_finished' if finished else 'running',workers=statuses,sessions=result['sessions'],stage5='queued_after_comparison'))
            if finished:
                # Priority 5 executes only after priority 3 has produced its
                # final result, including a failed/non-deployable conclusion.
                from model_environment_followup import run
                followup=run(root/'followup','2026-11-10')
                while followup['auction'].get('status')=='pending_next_session_close':
                    atomic_json(root/'controller-status.json',dict(status='waiting_next_session_close',stage5=followup));time.sleep(900)
                    from model_environment_followup import auction
                    followup['auction']=auction(root/'followup','2026-11-10')
                atomic_json(root/'controller-status.json',dict(status='complete',comparison=result.get('noninferior',False),stage5=followup));return
        except Exception as exc:
            atomic_json(root/'controller-error.json',dict(type=type(exc).__name__,message=str(exc)))
            if all(r.get('status') in ended for r in statuses):return
        time.sleep(30)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,default=ROOT);p.add_argument('--watch',action='store_true');args=p.parse_args();watch(args.root) if args.watch else print(json.dumps(report(args.root),ensure_ascii=False))
