"""Tables for the completed, immutable v31 model account and J comparison."""
from pathlib import Path
from datetime import datetime
import json
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
ROLLING=HERE/'daily_exam_v2/board-classes-v2/rolling'


def j_comparison(root,days):
    records=[json.loads(s) for s in (HERE.parent/'带教/剧本库.jsonl').read_text('utf8').splitlines() if s]
    rows=[]
    for r in records:
        if r.get('record_type')!='script_instance':continue
        day=r.get('intended_session')
        if day not in days:continue
        quotes=r.get('source_quotes',[])
        if not quotes or any(q.get('published_at','9999')>day+'T09:30:00+08:00' for q in quotes):continue
        plan=json.loads((root/'plans'/f'{day}.json').read_text('utf8'))
        result=json.loads((root/'days'/f'{day}.json').read_text('utf8'))
        review=r.get('branch_review',{})
        rows.append(dict(day=day,J_instance=r['instance_id'],J_first_at=r.get('source_first_at'),J_last_at=r.get('source_latest_at'),
            J_premise=r.get('premise'),J_recognition=r.get('recognition'),J_action=r.get('action'),J_invalidation=r.get('invalidation'),
            J_retrospective_branch=review.get('settled_result') or review.get('result'),
            J_source_ids=json.dumps([q.get('source_id',q.get('source_ids')) for q in quotes],ensure_ascii=False),
            model_signal_day=plan['signal_day'],model_stance=plan['answer']['stance'],
            model_scenarios=json.dumps([dict(id=b['id'],p=b['probability'],premise=b['premise']) for b in plan['answer']['scenarios']],ensure_ascii=False),
            model_matched=json.dumps(result['review']['matched_branches'],ensure_ascii=False),
            model_fills=result['review']['executed_fills'],model_day_return=result['review']['account_day_return'],
            judgment_scope='J为C线回顾裁决；模型列为代码认法与本账结果，不拼接J账户收益或合成共同胜率'))
    table=pd.DataFrame(rows);table.to_csv(root/'同日J剧本对照.csv',index=False,encoding='utf-8-sig')
    return table


def write(root):
    root=Path(root);s=json.loads((root/'summary.json').read_text('utf8'))
    e=pd.read_csv(root/'equity.csv');e['quarter']=pd.to_datetime(e.day).dt.to_period('Q').astype(str)
    try:tr=pd.read_csv(root/'trades.csv')
    except pd.errors.EmptyDataError:tr=pd.DataFrame(columns=['day','side'])
    control=pd.read_csv(ROLLING/'季度成绩.csv').set_index('quarter')
    mech=json.loads((ROLLING/'account/summary.json').read_text('utf8'))
    benchmark=json.loads((ROLLING/('510300-'+mech['end'])/'summary.json').read_text('utf8'))
    if s['start']!=mech['start'] or s['end']!=mech['end']:raise ValueError('Full comparison requires identical exam dates')
    rows=[];prior=1e7
    for quarter,g in e.groupby('quarter',sort=True):
        q=control.loc[quarter];nav=g.equity.to_numpy();peak=np.maximum.accumulate(np.r_[prior,nav])[1:]
        trades=tr.loc[tr.day.between(g.day.iloc[0],g.day.iloc[-1])]
        ret=float(nav[-1]/prior-1)
        rows.append(dict(quarter=quarter,model_return=ret,mechanical_return=float(q.net_return),hold510300_return=float(q.benchmark_net_return),
            model_drawdown=float(np.max(1-nav/peak)),buy_fills=int(trades.side.eq('buy').sum()),sell_fills=int(trades.side.eq('sell').sum()),
            model_excess_mechanical=ret-float(q.net_return),model_excess_hold=ret-float(q.benchmark_net_return)))
        prior=float(nav[-1])
    pd.DataFrame(rows).to_csv(root/'季度成绩.csv',index=False,encoding='utf-8-sig')
    comparison=j_comparison(root,set(e.day));secondary=[]
    for day in e.day:
        r=json.loads((root/'days'/f'{day}.json').read_text('utf8'))
        for log in r.get('matching_history',[]):
            probabilities=r.get('market_probabilities_by_version',{}).get(log.get('version'),{})
            if log['branch'] not in probabilities or probabilities[log['branch']]>=max(probabilities.values()):continue
            orders=[o for o in r['orders'] if o.get('screenplay_id')==log['version'] and o.get('screenplay_branch')==log['branch']]
            secondary.append(dict(day=day,version=log['version'],branch=log['branch'],recognized_at=log['at'],
                probability=probabilities[log['branch']],preplanned_actions=len(orders),fills=sum(o['status']=='filled' for o in orders)))
    pd.DataFrame(secondary).to_csv(root/'次分支应对.csv',index=False,encoding='utf-8-sig')
    probes=HERE.parent/'backtest/blind-dev/compact-v31/pro-thinking-131k/scores.json'
    probe=json.loads(probes.read_text('utf8')) if probes.exists() else None
    win_mech=s['net_return']>mech['net_return'];win_hold=s['net_return']>benchmark['total_return']
    outcome='同时跑赢机械版与持有510300' if win_mech and win_hold else '未同时跑赢机械版与持有510300'
    text=['# v31模型交易员历史考试','',
        f"{outcome}：{s['sessions']}交易日，模型累计{s['net_return']:+.2%}、年化{s['annualized_return']:+.2%}、最大回撤{s['max_drawdown']:.2%}，{s['buy_fills']}买/{s['sell_fills']}卖。",'',
        f"2024-01-02—2026-10-30，同一千万模拟账户跨季连续。模型较机械版的累计收益差为{(s['net_return']-mech['net_return'])*100:+.2f}个百分点；持有510300对照见下表。此前机械考试已看过1次；关思考版28日对照存档在model-v31-nothink，本次遵补充三从1/2开思考重跑，格式修正与中断接续沿本轮同一账，不重新选参数。",'',
        '| 季度 | 模型 | 冻结机械版 | 持有510300 | 模型回撤 | 模型买/卖 |',
        '| --- | ---: | ---: | ---: | ---: | ---: |']
    for r in rows:text.append(f"| {r['quarter']} | {r['model_return']:+.2%} | {r['mechanical_return']:+.2%} | {r['hold510300_return']:+.2%} | {r['model_drawdown']:.2%} | {r['buy_fills']}/{r['sell_fills']} |")
    text+=['',f"机械版累计{mech['net_return']:+.2%}、年化{mech['annualized_return']:+.2%}、回撤{mech['max_drawdown']:.2%}；持有510300累计{benchmark['total_return']:+.2%}、年化{benchmark['annual_return']:+.2%}、回撤{benchmark['maximum_drawdown']:.2%}。",'',
        '模型采用现行v31的5%试错、15%正反馈、30%主升核心连续验证、同题材60%台阶；机械对照固定为②的原12%/30%版本。差异含判断与仓位制度的共同影响，不能单独归因于模型择时。单股同时受前5日日均额2%容量限制，总仓位100%、不加杠杆。', '',
        '每个市场剧本覆盖3–5只写明买型和卖法的个股，候选卡与实际订单分列；防守分支可以处理已有持仓的持有、减仓或退出。空账户仍须在至少一个分支写出条件机会，不把所有分支空仓等待作为默认。', '',
        '本场晚间剧本、盘中重评、补项与复盘均固定mimo-v2.6-pro、thinking=enabled，输出预算131072 tokens、超时300秒；原48000预算探针无正式答案保留为不可评分记录。先完成3交易日完整输出小测，再沿同一账继续全量；每次原始usage与reasoning_tokens留档，20日调用成本单列。当前官方兼容接口未列独立思考预算参数。漏写新买型时仅让同一模型补该标签，原选股、价格、仓位、认法和卖法保留。', '',
        f"T+1违规{s['T1_violations']}、成交价/时钟违规{s['price_or_clock_violations']}；缺分钟来源{s['missing_source_stockdays']}个证券日，期末陈旧估值{len(s['ending_stale_marks'])}只。严格后续栏一价位穿价、封板不可成交、实际费用与0.1%滑点沿原账本；结果属于历史原生来源下的保守研究撮合。",'',
        f"2024—2025匿名投影抹去日期/证券与题材名、价格归一，2026直接回放。2025-12只是此前事实探针形成的工作切分月，不是已证实的模型训练截止月；2026结果同样保留资料污染不确定性。"]
    if probe:text.append(f"紧凑开发探针复用原50日期/目标、5选1基准20%：年月{probe['month_correct']}/50、代码{probe['stock_correct']}/50，单侧p={probe['month_p']:.4f}/{probe['stock_p']:.4f}；{probe['interpretation']}。")
    text+=['',f"同日J对照{len(comparison)}条、{comparison.day.nunique() if len(comparison) else 0}个交易日，见同日J剧本对照.csv。只纳入明确绑定考试交易日且原话在当日开盘前已发表的场景；J常在盘前更新，模型主稿在前一收盘后形成，两者信息钟各自列出。J当日及后来原话都不进入模型答卷。",'',
        f"模型代码认法命中的低概率次分支{len(secondary)}例，其中原有动作{sum(r['preplanned_actions']>0 for r in secondary)}例、至少一笔成交{sum(r['fills']>0 for r in secondary)}例，详见次分支应对.csv。这是预先写出的可观察条件分支，不能和C线对J自然语言场景的回顾裁决直接混算胜率。",'',
        '逐日计划见plans/，付费调用原输入/回复/用量见calls/，当日认法、执行、账户盈亏和未成交价格机会见days/及daily-reconciliation.csv。后一个交易日晚间的Pro还会解释上一日认法与剧情判断，保留在该日计划的yesterday_review；最后一日的Pro判读见final-review.json，均与客观账分开。未成交正向机会包括缺源、封板和容量等原因，不等同可兑现懦弱净收益。', '',
        '通用守则与方法在2026年形成并事后用于历史回放；此报告评价该端点、该资料覆盖与该执行版本，前向交易另按真实取得钟检验。']
    (root/'历史大考报告.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    return dict(conclusion=outcome,quarters=len(rows),J_comparison_rows=len(comparison),path=str(root/'历史大考报告.md'))
