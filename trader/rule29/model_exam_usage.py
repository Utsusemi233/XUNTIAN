"""Price recorded Pro/Flash usage and report each twenty-session checkpoint."""
from pathlib import Path
import json
from observation import atomic_json

SOURCE='https://mimo.mi.com/models/zh-CN/mimo-v2.6-pro'
PRICES=dict(CNY=dict(cached=.025,input=3.,output=6.),USD=dict(cached=.0036,input=.435,output=.87))
MODEL_PRICES={'mimo-v2.6-pro':PRICES,'mimo-v2.6-flash':dict(CNY=dict(cached=.02,input=1.,output=2.),USD=dict(cached=.0028,input=.14,output=.28))}
SOURCES={model:'https://mimo.mi.com/models/zh-CN/'+model for model in MODEL_PRICES}

def cost_folders(root):
    pending=[Path(root)];folders=[];seen=set()
    while pending:
        folder=pending.pop();key=str(folder.resolve()).casefold()
        if key in seen:continue
        seen.add(key);folders.append(folder);config=folder/'reuse-source.json'
        if config.exists():
            source=json.loads(config.read_text('utf8'))
            pending.extend(Path(p) for p in [source['root'],*source.get('cost_roots',[])])
    return folders


def write(root,through,sessions=20,*,performance=None):
    root=Path(root);rows=[]
    if performance and 'trigger_rate' in performance:
        from model_execution_stats import refresh
        daily=refresh(root,through)
        if daily:
            planned=sum(s['planned_buys'] for _,s in daily);triggered=sum(s['triggered_buys'] for _,s in daily)
            performance=dict(performance,planned_buys=planned,triggered_buys=triggered,trigger_rate=triggered/planned if planned else 0.)
    config=root/'reuse-source.json';folders=cost_folders(root)
    paths=sorted(p for folder in folders for p in (folder/'calls').glob('*.json'));seen=set()
    for path in paths:
        r=json.loads(path.read_text('utf8'))
        identity=r.get('logical_identity',path.stem)
        if 'status' not in r or identity[:10]>through:continue
        origin=str(Path(r.get('reused_from',path)).resolve()).casefold()
        if origin in seen:continue
        seen.add(origin)
        usage=r.get('usage') or r.get('details',{}).get('usage') or {}
        rows.append(dict(id=path.stem,status=r['status'],model=r.get('model','mimo-v2.6-pro'),usage=usage))
        first=usage.get('first_runaway') or r.get('details',{}).get('first_runaway')
        if first:rows.append(dict(id=path.stem+'/first_runaway',status='runaway_output',model=r.get('model','mimo-v2.6-pro'),usage=first.get('usage',{})))
    priced=[r for r in rows if r['model'] in MODEL_PRICES and all(k in r['usage'] for k in ('prompt_tokens','completion_tokens','total_tokens'))]
    known=[r['usage'] for r in priced]
    tokens={k:sum(u[k] for u in known) for k in ('prompt_tokens','completion_tokens','total_tokens')}
    cached=sum((u.get('prompt_tokens_details') or {}).get('cached_tokens') or 0 for u in known)
    unknown_cache=sum((u.get('prompt_tokens_details') or {}).get('cached_tokens') is None for u in known)
    reasoning=[(u.get('completion_tokens_details') or {}).get('reasoning_tokens') for u in known]
    costs={currency:0. for currency in PRICES};by_model={}
    for r in priced:
        usage=r['usage'];hit=(usage.get('prompt_tokens_details') or {}).get('cached_tokens') or 0
        cost={currency:((usage['prompt_tokens']-hit)*p['input']+hit*p['cached']+usage['completion_tokens']*p['output'])/1e6 for currency,p in MODEL_PRICES[r['model']].items()}
        model=by_model.setdefault(r['model'],dict(calls=0,total_tokens=0,cost={c:0. for c in costs}))
        model['calls']+=1;model['total_tokens']+=usage['total_tokens']
        for currency,value in cost.items():costs[currency]+=value;model['cost'][currency]+=value
    result=dict(through=through,sessions=sessions,calls=len(rows),calls_per_day=len(rows)/sessions,**tokens,
        cached_tokens=cached,reasoning_tokens=sum(v for v in reasoning if v is not None),
        unknown_usage_calls=len(rows)-len(known),unknown_reasoning_calls=sum(v is None for v in reasoning),unknown_cache_calls=unknown_cache,
        tokens_per_day=tokens['total_tokens']/sessions,cost=costs,cost_per_day={k:v/sessions for k,v in costs.items()},
        price_per_million=MODEL_PRICES,price_source=SOURCES,prices_checked='2026-11-08',by_model=by_model,performance=performance,
        scope='本账户截至该日的全部记录，含Pro改写、Flash格式重试与盘中复盘；独立探针另计。思考已在completion_tokens内，不重复加价。按分模型官网牌价估算，未知用量不记零费用，非账户扣费对账。')
    if unknown_cache:result['scope']+=f'{unknown_cache}次缓存详情未返回，输入部分按未命中价格估算。'
    if config.exists():result['scope']+='包含本次执行修正前对照根的调用开销；按HTTP原记录路径去重复用副本，不重复计费。'
    atomic_json(root/f'{sessions}日调用成本.json',result)
    line=f"前{sessions}交易日平均每天{result['calls_per_day']:.2f}次调用、{result['tokens_per_day']:,.0f} tokens，按11/08记录的MiMo牌价约¥{result['cost_per_day']['CNY']:.3f}/日（美元价${result['cost_per_day']['USD']:.3f}/日）；思考合计{result['reasoning_tokens']:,} tokens。"
    if result['unknown_usage_calls'] or result['unknown_reasoning_calls']:line+=f"另有{result['unknown_usage_calls']}次用量未返回、{result['unknown_reasoning_calls']}次思考数未知。"
    detail=line
    if performance:
        line=f"截至{through}累计{sessions}交易日：收益{performance['net_return']:+.2%}、最大回撤{performance['max_drawdown']:.2%}、成交{performance['trades']}笔，MiMo已知用量按牌价估算¥{costs['CNY']:.3f}。"
        if result['unknown_usage_calls']:line+=f"另有{result['unknown_usage_calls']}次调用用量未知。"
        if 'trigger_rate' in performance:line+=f"触发率{performance['trigger_rate']:.2%}，同期510300价格收益{performance['benchmark_510300']:+.2%}。"
        if 'default_completion_ratio' in performance:
            line+=f"计划/触发/成交{performance['planned_buys']}/{performance['triggered_buys']}/{performance['filled_buys']}，默认补齐{performance['default_completion_ratio']:.2%}，错误跳过{performance['failed_days']}日。"
        if 'warnings_count' in performance:line+=f"警告{performance['warnings_count']}条。"
    (root/f'{sessions}日调用成本.md').write_text(line+'\n\n'+(detail+'\n\n' if performance else '')+result['scope']+'\n\n[Pro官方价格]('+SOURCES['mimo-v2.6-pro']+') / [Flash官方价格]('+SOURCES['mimo-v2.6-flash']+')\n',encoding='utf8')
    companion=root/'comparison-config.json'
    if companion.exists():
        try:
            from model_nine_comparison import compare
            compare(companion)
        except Exception as exc:
            atomic_json(root/f'{sessions}日并排汇总错误.json',dict(error_type=type(exc).__name__,message=str(exc)))
    return dict(conclusion=line,path=str(root/f'{sessions}日调用成本.md'))
