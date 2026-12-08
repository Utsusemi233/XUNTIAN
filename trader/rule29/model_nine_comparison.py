"""Matched-date original/bold checkpoints and explicit opportunity-cost estimate."""
from pathlib import Path
import json
from functools import lru_cache
from observation import atomic_json

def cowardice(plan,closed,b,t,nav):
    answer=plan['answer'];day=b['days'][t]
    matched={r['branch'] for r in closed.get('matching_history',[])}
    invalid={r['branch'] for r in closed.get('review',{}).get('recognition',[]) if r.get('invalid')}
    bought={};sold={};endqty={};details={};unknown=[]
    for trade in closed['trades']:
        symbol=trade['symbol'];target=bought if trade['side']=='buy' else sold
        target[symbol]=target.get(symbol,0)+trade['quantity']
    for position in closed.get('positions',[]):endqty[position['symbol']]=endqty.get(position['symbol'],0)+position['quantity']
    names={a:j for j,a in enumerate(b['symbols'])}
    for branch in answer.get('scenarios',[]):
        if branch['id'] not in matched or branch['id'] in invalid:continue
        for action in branch.get('actions',[]):
            if action.get('action') not in ('buy','add'):continue
            symbol=action['symbol'];ex=action['execution'];price=ex.get('limit_price')
            orders=[o for o in closed['orders'] if o.get('screenplay_branch')==branch['id'] and o['symbol']==symbol and o['action'] in ('buy','add')]
            observed=[o['execution'].get('limit_price') for o in orders if o['execution'].get('limit_price')]
            if observed:price=observed[0]
            if not price or symbol not in names:unknown.append(symbol);continue
            j=names[symbol];close=float(b['data']['close'][t,j]/b['data']['factor'][t,j])
            if not close>0:unknown.append(symbol);continue
            initial=max(0,endqty.get(symbol,0)-bought.get(symbol,0)+sold.get(symbol,0))
            missing=max(0.,action['target_weight']*nav/price-initial-bought.get(symbol,0))
            # Native-lot rounding and fees are not a discretionary missed buy.
            from trader.ledger import normal_limit_rule,native_symbol
            if missing<normal_limit_rule(native_symbol(symbol)).minimum:missing=0.
            opportunity=missing*max(0.,close-price)
            if opportunity>details.get(symbol,{}).get('opportunity_yuan',-1):details[symbol]=dict(symbol=symbol,branch=branch['id'],missing_shares=missing,reference_price=price,close=close,opportunity_yuan=opportunity)
    amount=sum(row['opportunity_yuan'] for row in details.values())
    return dict(opportunity_yuan=amount,equity_fraction=amount/nav if nav else None,unknown_symbols=sorted(set(unknown)),details=list(details.values()),scope='认法已匹配且未失效分支，目标少买股数×正向收盘价差；同股取最大不重复。含封死或容量限制，价格机会估计，非保证可实现净利润。')

@lru_cache(maxsize=1)
def market_bundle():
    from model_exam_minutes import named_bundle
    return named_bundle()

def metrics(root,n,b):
    root=Path(root);cost=json.loads((root/f'{n}日调用成本.json').read_text('utf8'))
    paths=sorted((root/'days').glob('????-??-??.json'))[:n]
    if len(paths)!=n:raise ValueError('Checkpoint lacks exact daily closes')
    peak=1e7;drawdown=0.;exposure=[];opportunity=0.;unknown=0;trades=0;prior=1e7;failed=warnings=0
    for path in paths:
        row=json.loads(path.read_text('utf8'));eq=row['equity'];value=eq['equity'];peak=max(peak,value);drawdown=max(drawdown,1-value/peak)
        failed+=bool(row.get('session_error'));warnings+=row.get('review',{}).get('warnings_count',0)
        exposure.append(eq['market_value']/value if value else 0);trades+=len(row['trades'])
        plan=json.loads((root/'plans'/path.name).read_text('utf8'));t=b['days'].index(path.stem)
        loss=cowardice(plan,row,b,t,prior);opportunity+=loss['opportunity_yuan'];unknown+=len(loss['unknown_symbols']);prior=value
    return dict(through=paths[-1].stem,sessions=n,net_return=prior/1e7-1,max_drawdown=drawdown,trades=trades,failed_days=failed,warnings_count=warnings,average_exposure=sum(exposure)/n,cowardice_yuan=opportunity,cowardice_unknown_stockdays=unknown,mimo_cny=cost['cost']['CNY'],unknown_usage_calls=cost['unknown_usage_calls'],benchmark_510300=cost['performance']['benchmark_510300'],benchmark_max_drawdown=cost['performance'].get('benchmark_max_drawdown'))

def compare(config):
    config=Path(config)
    if not config.exists():return []
    cfg=json.loads(config.read_text('utf8'));out=Path(cfg['out']);out.mkdir(parents=True,exist_ok=True)
    original=Path(cfg['original']);bold=Path(cfg['bold']);written=[]
    # Each version emits its own checkpoint even when the other version is
    # slower or independently stopped; dates are stated separately.
    for root,label,other in [(original,'原版',bold),(bold,'胆大版',original)]:
        for cost_path in root.glob('*日调用成本.json'):
            cost=json.loads(cost_path.read_text('utf8'));n=cost['sessions'];target=out/f'{n}日-{label}-进度.json'
            if n%20 or target.exists():continue
            performance=cost.get('performance') or {};peer_path=other/'progress.json'
            peer=json.loads(peer_path.read_text('utf8')) if peer_path.exists() else {}
            peer_through=peer.get('through') or peer.get('result',{}).get('through')
            peer_day=other/'days'/f'{peer_through}.json'
            peer_return=json.loads(peer_day.read_text('utf8'))['equity']['equity']/1e7-1 if peer_day.exists() else None
            peer_peak=1e7;peer_dd=0.;peer_trades=0
            for peer_file in sorted((other/'days').glob('????-??-??.json')):
                if not peer_through or peer_file.stem>peer_through:break
                row=json.loads(peer_file.read_text('utf8'));value=row['equity']['equity'];peer_peak=max(peer_peak,value);peer_dd=max(peer_dd,1-value/peer_peak);peer_trades+=len(row['trades'])
            current=f"{label}第{n}日截至{cost['through']}：收益{performance.get('net_return',0):+.2%}，回撤{performance.get('max_drawdown',0):.2%}，笔数{performance.get('trades',0)}，失败{performance.get('failed_days',0)}日，警告{performance.get('warnings_count',0)}条"
            peer_label='胆大版' if label=='原版' else '原版'
            peer_text=f"{peer_label}第{peer.get('sessions',0)}日截至{peer_through}，收益{peer_return:+.2%}，回撤{peer_dd:.2%}，笔数{peer_trades}" if peer_return is not None else f"{peer_label}第{peer.get('sessions',0)}日，尚无结算收益"
            line=current+'；'+peer_text+f"，失败{peer.get('failed_sessions',0)}日，警告{peer.get('warnings_count',0)}条（各自截止日期）。同期510300收益{performance.get('benchmark_510300',0):+.2%}，回撤{performance.get('benchmark_max_drawdown',0):.2%}，笔数/失败/警告不适用。"
            record=dict(conclusion=line,current_version=label,current=cost,peer_status=peer,peer_return=peer_return,scope='不同进度不冒充同期；两版同满20日另产出同期并排对照')
            atomic_json(target,record)
            with (out/'checkpoints.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(conclusion=line,path=str(target)),ensure_ascii=False)+'\n')
            print(line,flush=True);written.append(str(target))
    for n in range(20,204,20):
        target=out/f'{n}日并排对照.json'
        if target.exists():continue
        if not all((root/f'{n}日调用成本.json').exists() for root in (original,bold)):continue
        b=market_bundle();a=metrics(original,n,b);z=metrics(bold,n,b)
        if a['through']!=z['through']:raise ValueError('Comparison dates differ')
        result=dict(through=a['through'],sessions=n,原版=a,胆大版=z,benchmark_510300=a['benchmark_510300'],scope='平均仓位为逐日收盘市值/净值算术均值；懦弱成本为两版相同公式的匹配认法少买价格机会估计，非保证可实现净利；费用按已知用量估算，未知另列。')
        atomic_json(target,result)
        lines=[f"截至{a['through']}，累计{n}个交易日。",'', '| 版本 | 收益 | 最大回撤 | 笔数 | 失败天数 | 警告数 | 平均仓位 | 懦弱成本估计 | MiMo估算 | 用量未知调用 |','|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
        for label,r in [('原版',a),('胆大版',z)]:lines.append(f"| {label} | {r['net_return']:+.2%} | {r['max_drawdown']:.2%} | {r['trades']} | {r['failed_days']} | {r['warnings_count']} | {r['average_exposure']:.2%} | ¥{r['cowardice_yuan']:.2f} | ¥{r['mimo_cny']:.3f} | {r['unknown_usage_calls']} |")
        benchmark_dd=f"{a['benchmark_max_drawdown']:.2%}" if a['benchmark_max_drawdown'] is not None else '缺'
        lines.append(f"| 510300 | {a['benchmark_510300']:+.2%} | {benchmark_dd} | — | — | — | 100% | — | — | — |")
        lines.extend(['',f"同期510300价格收益：{a['benchmark_510300']:+.2%}。",'',result['scope']])
        (out/f'{n}日并排对照.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
        line=f"{n}日原版/胆大版：收益{a['net_return']:+.2%}/{z['net_return']:+.2%}，回撤{a['max_drawdown']:.2%}/{z['max_drawdown']:.2%}，笔数{a['trades']}/{z['trades']}，平均仓位{a['average_exposure']:.2%}/{z['average_exposure']:.2%}，懦弱成本估计¥{a['cowardice_yuan']:.2f}/¥{z['cowardice_yuan']:.2f}，MiMo¥{a['mimo_cny']:.3f}/¥{z['mimo_cny']:.3f}；510300{a['benchmark_510300']:+.2%}。"
        line+=f"失败天数{a['failed_days']}/{z['failed_days']}，警告数{a['warnings_count']}/{z['warnings_count']}；510300回撤{benchmark_dd}，笔数/失败/警告不适用。"
        with (out/'checkpoints.jsonl').open('a',encoding='utf8') as stream:stream.write(json.dumps(dict(conclusion=line,path=str(target)),ensure_ascii=False)+'\n')
        print(line,flush=True);written.append(str(target))
    return written
