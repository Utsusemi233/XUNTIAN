"""Supp11: paired daily summaries, three-repeat noise and buy-type attribution."""
from pathlib import Path
from collections import defaultdict
import csv,json,math
from observation import atomic_json


def benchmark_at(root,through,symbol):
    import pandas as pd
    if symbol=='SH510300':
        from model_six_sources import DAILY
        f=pd.read_parquet(DAILY);f=f.loc[f.symbol.eq(symbol)]
    else:
        path=Path(root)/'benchmarks'/(symbol+'.parquet')
        if not path.exists():return dict(status='missing_source')
        f=pd.read_parquet(path)
    sample=f.loc[f.day.between('2026-01-05',through)].sort_values('day')
    if sample.empty or sample.iloc[-1].day!=through:return dict(status='missing_through_day',through=through)
    base=float(sample.iloc[0].prev_close);peak=base;dd=0.
    for v in sample.close:peak=max(peak,v);dd=max(dd,1-v/peak)
    return dict(through=through,net_return=float(sample.iloc[-1].close/base-1),max_drawdown=float(dd),scope='未复权收盘价格收益，不含分红及费用')


def closed(root):
    from model_replay_runtime import committed_days
    return [json.loads((Path(root)/'days'/f'{day}.json').read_text('utf8')) for day in committed_days(root)]


def performance(days,initial_equity=1e7):
    equity=initial_equity;peak=initial_equity;dd=0.;failed=trades=0
    for row in days:
        equity=row['equity']['equity'];peak=max(peak,equity);dd=max(dd,1-equity/peak);failed+=bool(row.get('session_error'));trades+=len(row['trades'])
    return dict(sessions=len(days),through=days[-1]['equity']['day'] if days else None,net_return=equity/initial_equity-1,max_drawdown=dd,trades=trades,failed_days=failed,failure_rate=failed/len(days) if days else None)


def buy_type(trade):
    if trade['side']=='sell':return '持仓卖出'
    if trade.get('price_trigger',{}).get('reason')=='超预期追入':return '超预期追入'
    text=trade.get('entry_type','')+' '+trade.get('reason','')
    if '回封' in text:return '换手回封'
    if '超预期' in text and any(w in text for w in ('追','突破')):return '超预期追入'
    if any(w in text for w in ('主升','领头','表率')):return '主升/领头板'
    if '分歧' in text or '低吸' in text:return '分歧低吸'
    return '其它/未明确'


def attribution(days):
    # Carry actual FIFO cost incl. buy fees. Sales transfer marked P&L from
    # the originating buy class to the sell class; class sums equal net P&L.
    lots=defaultdict(list);rows=defaultdict(lambda:dict(trades=0,buys=0,sells=0,fees=0.,allocated_net_pnl=0.,sale_realized_net_pnl=0.,origin_realized_net_pnl=0.,unrealized_net_pnl=0.))
    for label in ('主升/领头板','换手回封','分歧低吸','超预期追入','持仓卖出','其它/未明确'):rows[label]
    for day in days:
        for trade in day['trades']:
            category=buy_type(trade);r=rows[category];r['trades']+=1;r['fees']+=trade.get('fee',0.)
            key=(trade['symbol'],trade.get('sleeve'));qty=trade['quantity']
            if trade['side']=='buy':
                r['buys']+=1;lots[key].append(dict(quantity=qty,unit_cost=(trade['notional']+trade['fee'])/qty,category=category))
            else:
                r['sells']+=1;remaining=qty;cost=0.
                while remaining>1e-6 and lots[key]:
                    lot=lots[key][0];take=min(lot['quantity'],remaining);cost+=take*lot['unit_cost'];remaining-=take;lot['quantity']-=take
                    rows[lot['category']]['origin_realized_net_pnl']+=take*((trade['notional']-trade['fee'])/qty-lot['unit_cost'])
                    if lot['quantity']<=1e-6:lots[key].pop(0)
                if remaining>1e-6:r.setdefault('warnings',[]).append('卖出来源成本缺口，不能据此归类完整净收益')
                pnl=trade['notional']-trade['fee']-cost;r['sale_realized_net_pnl']+=pnl;r['allocated_net_pnl']+=pnl
    if days:
        marks={p['symbol']:p['mark'] for p in days[-1]['positions']}
        for (symbol,sleeve),items in lots.items():
            for lot in items:
                pnl=lot['quantity']*(marks[symbol]-lot['unit_cost']);r=rows[lot['category']];r['unrealized_net_pnl']+=pnl;r['allocated_net_pnl']+=pnl
    total=sum(r['allocated_net_pnl'] for r in rows.values());nav=days[-1]['equity']['equity']-1e7 if days else 0.
    for label,row in rows.items():row['economic_pnl_by_origin_buy_type']=row['origin_realized_net_pnl']+row['unrealized_net_pnl'] if label!='持仓卖出' else None
    return dict(classes=rows,allocated_total=total,net_asset_pnl=nav,unallocated_corporate_or_cost_adjustments=nav-total,scope='allocated列：卖出计实现盈亏、买型计未卖出浮盈亏，可加总；economic列：按原买型归集已卖和未卖盈亏，另列卖出实现盈亏只作观察、不能重复相加。原成交标签优先，理由细分领头/回封/超预期；分红送转与FIFO差异另列。')


def noise(tasks):
    repeats=[(t['name'],closed(t['root'])) for t in tasks if t.get('noise_repeat')]
    result=dict(status='running',required_sessions=20,repeats={name:performance(days) for name,days in repeats})
    if len(repeats)!=3:return result
    maps=[{r['equity']['day']:r for r in days} for _,days in repeats];common=sorted(set.intersection(*(set(m) for m in maps)))
    divergences=[]
    for day in common:
        daily=[]
        for _,days in repeats:
            i=next(i for i,r in enumerate(days) if r['equity']['day']==day);previous=days[i-1]['equity']['equity'] if i else 1e7
            daily.append(days[i]['equity']['equity']/previous-1)
        divergences.append(dict(day=day,returns=daily,spread=max(daily)-min(daily),trade_counts=[len(m[day]['trades']) for m in maps]))
    result.update(common_sessions=len(common),largest_divergences=sorted(divergences,key=lambda r:r['spread'],reverse=True)[:8],completed=all(len(days)==20 for _,days in repeats),scope='三次独立新账、新模型调用；相同市场包、提示词、引擎、初始资金。修复前失败日不回写，不把跨版本旧胆大账当第四次重复。')
    if result['completed']:
        returns=[v['net_return'] for v in result['repeats'].values()];result.update(status='complete',return_range=max(returns)-min(returns),conclusion=f'三次20日净收益范围{min(returns):+.2%}至{max(returns):+.2%}，极差{max(returns)-min(returns):.2%}；单次优劣结论须结合此波动。')
    return result


def refresh(config,out):
    out=Path(out);snapshot={};attributions={}
    for task in config['tasks']:
        if task.get('frozen'):continue
        days=closed(task['root']);snapshot[task['name']]=performance(days);attributions[task['name']]=attribution(days)
        n=task.get('baseline_sessions',0);recent=days[n:];initial=days[n-1]['equity']['equity'] if n else 1e7
        snapshot[task['name']]['post_repair']=performance(recent,initial) if not task.get('noise_repeat') else None
        runtime_warnings=Path(task['root'])/'runtime-warnings.jsonl'
        snapshot[task['name']]['serialization_warning_events']=len(runtime_warnings.read_text('utf8').splitlines()) if runtime_warnings.exists() else 0
    atomic_json(out/'三臂及重复实验进度.json',snapshot);atomic_json(out/'按买型成绩.json',attributions);atomic_json(out/'三次20日噪声.json',noise(config['tasks']))
    # Existing comparison retains the actual same-date price benchmark.
    from model_environment_report import report
    report(Path(config['environment_root']))
    import pandas as pd
    from model_six_sources import DAILY
    etf=pd.read_parquet(DAILY);etf=etf.loc[etf.symbol.eq('SH510300')].sort_values('day')
    benchmark={}
    for task in config['tasks']:
        if task.get('frozen') or task.get('noise_repeat'):continue
        p=snapshot[task['name']];through=p['through']
        if not through:continue
        sample=etf.loc[etf.day.between('2026-01-05',through)]
        values=[float(sample.iloc[0].prev_close),*map(float,sample.close)];peak=values[0];dd=0.
        for v in values:peak=max(peak,v);dd=max(dd,1-v/peak)
        benchmark[task['name']]=dict(through=through,net_return=values[-1]/values[0]-1,max_drawdown=dd,scope='510300同期收盘价格收益，不假造交易笔数或费用')
    mechanical={};account=Path(__file__).resolve().parent/'daily_exam_v2/board-classes-v2/rolling/account';equity_path=account/'equity.csv'
    if equity_path.exists():
        eq=pd.read_csv(equity_path);fills=pd.read_csv(account/'trades.csv');common=sorted(set.intersection(*(set(r['equity']['day'] for r in closed(t['root'])) for t in config['tasks'] if not t.get('frozen') and not t.get('noise_repeat'))))
        if common:
            end=common[-1];sample=eq.loc[eq.day.between('2026-01-05',end)];prior=eq.loc[eq.day.lt('2026-01-05')].iloc[-1].equity;peak=prior;dd=0.
            for value in sample.equity:peak=max(peak,value);dd=max(dd,1-value/peak)
            mechanical=dict(through=end,net_return=float(sample.iloc[-1].equity/prior-1),max_drawdown=float(dd),trades=int(fills.day.between('2026-01-05',end).sum()),source=str(account),scope='直接复用已完成滚动考试的同期权益变化，未从1000万另开机械账户，保留其跨年持仓')
    arms={k:v for k,v in snapshot.items() if not k.startswith('noise')}
    small={t['name']:benchmark_at(out,snapshot[t['name']]['through'],'SH512100') for t in config['tasks'] if not t.get('frozen') and not t.get('noise_repeat') and snapshot.get(t['name'],{}).get('through')}
    atomic_json(out/'三臂与510300.json',dict(arms=arms,benchmark=benchmark,smallcap_512100=small,mechanical_existing=mechanical))
    checkpoints=out/'checkpoints';checkpoints.mkdir(exist_ok=True)
    for label,p in arms.items():
        n=p['sessions'];path=checkpoints/f'{n}日-{label}.json'
        if n and n%20==0 and not path.exists():atomic_json(path,dict(arm=label,performance=p,benchmark=benchmark.get(label),all_arms=arms,noise=noise(config['tasks']),note='各臂截止日期分别列出，不把不同日期结果冒充同期'))
    atomic_json(out/'report-status.json',dict(status='ok'))


def phase_style(out):
    import pandas as pd
    here=Path(__file__).resolve().parent;phase=pd.read_csv(here/'style_feedback/market_phase/by_day.csv');feedback=pd.read_parquet(here/'style_feedback/by_day.parquet')
    metrics=dict(yesterday_limit_premium='涨停接力次日收盘',first_board_next_premium='首板次日收盘',strong_ma5_next_return='主升MA5次日价格反馈',tail_next_high_amplitude='尾盘次日最高价机会',floor_rebound_t1_price_return='地板反核次日收盘')
    rows=[];details=[]
    for metric,label in metrics.items():
        f=feedback[['day',metric,metric+'__n',metric+'__cohort_day']].rename(columns={'day':'feedback_day',metric:'return',metric+'__n':'stock_observations',metric+'__cohort_day':'day'})
        joined=f.merge(phase[['day','phase_label']],on='day',how='left',validate='many_to_one');joined=joined.loc[joined['return'].notna()&joined.stock_observations.gt(0)&joined.phase_label.notna()]
        joined['period']=joined.apply(lambda r:'2021–2023训练期' if '2021-01-01'<=r.day<='2023-12-31' and r.feedback_day<='2023-12-31' else '2024年以后' if r.day>='2024-01-01' else None,axis=1);joined=joined.loc[joined.period.notna()];joined['style']=label
        details.extend(joined.to_dict('records'))
        for period in ('2021–2023训练期','2024年以后'):
            for stage in ('冰点','启动','主升','高潮','退潮','修复'):
                g=joined.loc[joined.period.eq(period)&joined.phase_label.eq(stage)];n=len(g)
                rows.append(dict(period=period,phase=stage,style=label,mean_next_return=float(g['return'].mean()) if n else None,win_rate_day_feedback_positive=float(g['return'].gt(0).mean()) if n else None,session_samples=n,stock_observations=int(g.stock_observations.sum()),stock_weighted_return=float((g['return']*g.stock_observations).sum()/g.stock_observations.sum()) if n else None))
    out=Path(out);out.mkdir(parents=True,exist_ok=True);pd.DataFrame(rows).to_csv(out/'情绪周期×打法.csv',index=False,encoding='utf-8-sig');pd.DataFrame(details).to_csv(out/'情绪周期×打法逐日拼接.csv',index=False,encoding='utf-8-sig')
    scope='按cohort_day对齐信号日的情绪阶段，不能把次日结果与次日阶段错配；胜率分母为交易日，指该日该打法平均价格反馈>0，非个股胜率。股次加权均值另列。尾盘最高价是机会，所有反馈不冒充扣费可成交净收益。训练组不纳入2024才成熟的结果，2024以后仅检验，不调阈值。'
    warning='已退出环境官选打法依据：本表是价格机会代理，未验证买入可成交；正式替代见可成交打法/说明.md。'
    atomic_json(out/'情绪周期×打法.json',dict(cells=rows,model_calls=0,phase_rows=len(phase),feedback_rows=len(feedback),scope=scope,decision_eligible=False,superseded_reason=warning))
    table=['# 旧价格代理：情绪周期 × 打法','',warning,'',scope,'','|阶段|打法|训练均收益/日胜率/日样本|2024以后均收益/日胜率/日样本|','|---|---|---|---|']
    def cell(r):return f"{r['mean_next_return']:+.2%} / {r['win_rate_day_feedback_positive']:.1%} / {r['session_samples']}" if r['session_samples'] else '缺样本'
    for stage in ('冰点','启动','主升','高潮','退潮','修复'):
        for label in metrics.values():
            pair=[next(r for r in rows if r['phase']==stage and r['style']==label and r['period']==p) for p in ('2021–2023训练期','2024年以后')];table.append('|'+stage+'|'+label+'|'+cell(pair[0])+'|'+cell(pair[1])+'|')
    (out/'情绪周期×打法.md').write_text('\n'.join(table)+'\n',encoding='utf8');return dict(cells=len(rows),phase_rows=len(phase),feedback_rows=len(feedback),model_calls=0)
