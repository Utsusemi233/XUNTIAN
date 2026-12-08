"""v30 supplement 2: pre-order board classes and the unchanged four entries."""
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import argparse
import ast
import json
import sqlite3
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1])]
from training_account import TrainingAccount,Minutes,prepare,Parameters,TZ,BOOK
from entry_events import board_events
from observation import atomic_json,clean
from minute_cache import CachedMinutes

BASE=HERE/'daily_exam_v2/account-training-five-types-v1'
OUT=HERE/'daily_exam_v2/board-classes-v2'
STATIC=('card_id symbol signal_day entry_day tag active_after eligible_signal_close_plan '
    'signal_mainline_state signal_volume_regime financial_pass listing_age_at_signal volume_scope '
    'source_cohort plan_id signal_index entry_index signal_label_usable fixed_existing_exclusion '
    'pooling signal_high_raw signal_close_raw signal_or_listing_height first_fail '
    'setup_pass_before_volume identity_known_on consecutive_floor_scope formed_at valid_until '
    'entry_limit entry_at_observed_price prior_board_height context source_evidence').split()
BOOLS={'eligible_signal_close_plan','financial_pass','signal_label_usable','fixed_existing_exclusion',
       'pooling','setup_pass_before_volume','entry_at_observed_price'}
INTS={'signal_index','entry_index','listing_age_at_signal','signal_or_listing_height','prior_board_height'}


def freeze():
    OUT.mkdir(parents=True,exist_ok=True)
    path=OUT/'训练口径.json'
    if path.exists():return json.loads(path.read_text('utf8'))
    spec=dict(formed_at=datetime.now(TZ).isoformat(),directive='v30补充二（2026-11-07 14:10）',
        source=str(BASE),parameters='沿用v1的p00；原四类的静态预案逐字段复用',
        context='信号日短期题材池最大涨幅核心身份 × 信号日主线状态；都在前一收盘可见',
        shapes={'换手首封':'首次完成涨停收盘，至此已有真实原生bar在涨停价下一档成交',
                '封板至当前':'首次完成涨停收盘，至此原生bar没有涨停价下一档成交；不使用全天一字结论',
                '换手回封':'先完成涨停收盘，再完成至少低一档的收盘，随后又完成涨停收盘，三步严格先后且各bar有量'},
        classification='形态在触发bar完成时确定；仅后续bar可撮合。主升洗盘、补涨、跟风、出货的意图标签另待J原话表及当时证据，不从盈亏倒推',
        selection='先复用v1首封逐笔按事前类归因，再独立跑只等换手回封。每类净贡献为买卖现金流+期末存货+现金分红；至少一笔已卖且净贡献>0才入围。退潮/观察类禁入。两个来源同名类合计后判断',
        chosen_account='用入围类重跑同一资金账户；其余四类、卖法、费用、仓位和原生撮合不变',
        ranking='若分类版与只等回封版都完整，则年化净收益/日收盘最大回撤较大者胜；同分选回撤低者，再同分选分类版',
        exams='训练胜出规则固定；2024Q1起各季度仅从此前3年原32组合选参数；考试期已看过1次',
        unknown='现有训练输入没有当时监管/异动剩余距离和席位性质的完整标签；这些字段留未知，不能当作已识别的出货板')
    atomic_json(path,spec)
    return spec


def attach_j_definitions():
    path=OUT/'J分类接线.json'
    if path.exists():return
    atomic_json(path,dict(formed_at=datetime.now(TZ).isoformat(),source=str(HERE.parent/'带教/板的分类表.md'),
        mapping={'题材角色':'现有事前最大涨幅核心字段单列；没有带动先后证据时，领头/补涨/跟风留未知',
                 '换手板':'完成原生bar已在板下一档成交',
                 '可见回封':'三步完成收盘序列；是机械候选，未把主升洗盘后的回封变为J授权买点',
                 '一字板':'只标至触发时点的一字状态，全天一字须等收盘',
                 '出货板':'已知预警覆盖其他标签排除；当前2021—2023输入无事前预警记录，未知样本另列',
                 '主升洗盘后的回封':'J列为只看；洗盘意图未知，仅可另计主升背景下可见回封'},
        aggregation='各轴可交叉；账户总计按原交易唯一order_id及成交时刻记一次；标签成绩不相加成账户收益'))


def current_protocol():
    path=OUT/'补充二执行口径.json'
    if not path.exists():atomic_json(path,dict(formed_at=datetime.now(TZ).isoformat(),
        supersedes='训练口径.json中的整版选胜条款；v30补充二替代补充一第1条',
        selected_rule='分类版作为机械考试规则；只等回封账户供归因比较，不允许其负贡献板类整组回流',
        unknown='已识别的出货预警优先排除；没有历史预警证据的候选明确记未知，不认作已排除全部出货板'))


def base_plans(b):
    frame=pd.read_csv(BASE/'candidates.csv',dtype=object);plans=[]
    names={s:j for j,s in enumerate(b['symbols'])};topics={s:k for k,s in enumerate(b['topics'])}
    for raw in frame.to_dict('records'):
        p={k:v for k,v in raw.items() if k in STATIC and pd.notna(v)}
        for k in BOOLS & p.keys():
            if p[k] not in ('True','False'):raise ValueError((k,p[k]))
            p[k]=p[k]=='True'
        for k in INTS & p.keys():p[k]=int(float(p[k]))
        for k in ('signal_high_raw','signal_close_raw','entry_limit'):
            if k in p:p[k]=float(p[k])
        if 'context' in p:p['context']=ast.literal_eval(p['context'])
        p.setdefault('symbol',None)
        p['candidate_status']='signal_eligible_waiting_event' if p['eligible_signal_close_plan'] else 'signal_ineligible'
        if p['card_id']=='board_relay':
            t=p['signal_index'];k=topics[p['tag']]
            leader=int(b['short_theme_leader'][t,k])
            core=names.get(p['symbol'])==leader
            p.update(board_identity='事前核心' if core else '其他载体',board_prior_height=int(b['height'][t,names[p['symbol']]]),
                board_context_class=p['signal_mainline_state']+'|'+('事前核心' if core else '其他载体'),
                distribution_label='unknown',regulatory_distance='unknown',seat_type='unknown')
        plans.append(p)
    history=HERE.parent/'data/sources/abnormal_moves/history-2021-2023/board-candidate-fields.parquet'
    if history.exists():
        records={r['plan_id']:r for r in pd.read_parquet(history).to_dict('records')}
        for plan in plans:
            if plan['card_id']!='board_relay':continue
            r=records[plan['plan_id']]
            if r['symbol']!=plan['symbol'] or r['information_through_day']>=plan['entry_day']:raise ValueError('Historical board field join/clock mismatch')
            plan['board_history']={k:v for k,v in r.items() if k not in ('plan_id','symbol','signal_day','entry_day')}
    return plans


def attribution(root,labels,output=None):
    """Cash-flow attribution, retaining unsold inventory and dividend claims."""
    output=root if output is None else output
    orders={r['id']:r for r in json.loads((root/'orders.json').read_text('utf8'))}
    trades=json.loads((root/'trades.json').read_text('utf8'))
    with closing(sqlite3.connect('file:'+str((root/'training.sqlite').resolve()).replace('\\','/')+'?mode=ro',uri=True)) as db:
        state=json.loads(db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()[0])
    groups=defaultdict(lambda:dict(buy_fills=0,sell_fills=0,net_contribution=0.,realized_net_pnl=0.,fees=0.,ending_market_value=0.))
    annual=defaultdict(lambda:dict(buy_fills=0,sell_fills=0,realized_net_pnl=0.,fees=0.))
    def label(order):
        p=order['training_setup']
        return labels.get(p['plan_id'],p.get('board_class','unknown')) if p['card_id']=='board_relay' else '其余四类|'+p['card_id']
    for tr in trades:
        key=label(orders[tr['order_id']]);g=groups[key];a=annual[(tr['day'][:4],key)]
        side=tr['side'];g[side+'_fills']+=1;a[side+'_fills']+=1
        g['net_contribution']+=(-tr['notional']-tr['fee']) if side=='buy' else tr['notional']-tr['fee']
        g['realized_net_pnl']+=tr.get('pnl') or 0.;a['realized_net_pnl']+=tr.get('pnl') or 0.
        g['fees']+=tr['fee'];a['fees']+=tr['fee']
    for lot in state['lots']:
        value=lot['quantity']*state['marks'][lot['symbol']]['price'];g=groups[label(lot['origin'])]
        g['net_contribution']+=value;g['ending_market_value']+=value
    for event in json.loads((root/'corporate-actions.json').read_text('utf8')):
        lots=state['entitlements'].get(str(event['event_id']),[]);qty=sum(l['quantity'] for l in lots)
        for lot in lots:
            if qty:groups[label(lot['origin'])]['net_contribution']+=event['cash_claim']*lot['quantity']/qty
    rows=[dict(board_class=k,**v) for k,v in sorted(groups.items())]
    pd.DataFrame(rows).to_csv(output/'板类归因.csv',index=False,encoding='utf-8-sig')
    pd.DataFrame([dict(year=y,board_class=k,**v) for (y,k),v in sorted(annual.items())]).to_csv(output/'板类逐年已实现.csv',index=False,encoding='utf-8-sig')
    tagged=defaultdict(lambda:dict(buy_fills=0,sell_fills=0,net_contribution=0.,realized_net_pnl=0.,fees=0.,ending_market_value=0.))
    for row in rows:
        key=row['board_class']
        if key.startswith('其余四类|'):continue
        shape=key.split('|')[-1]
        axes=[('题材角色','未知'),('事前出货预警','未知'),('洗盘意图','未知'),('盘口形态',shape),
              ('J板型标签','换手板' if shape in ('换手首封','换手回封') else '一字至观察时点')]
        if shape=='换手回封':axes.append(('J板型标签','可见回封'))
        if shape=='换手回封' and key.startswith('主升|'):axes.append(('背景','主升背景下可见回封'))
        for axis,label_name in axes:
            for field in tagged[(axis,label_name)]:tagged[(axis,label_name)][field]+=row[field]
    pd.DataFrame([dict(axis=a,label=k,**v) for (a,k),v in sorted(tagged.items())]).to_csv(output/'板型标签成绩.csv',index=False,encoding='utf-8-sig')
    return rows


def original_classes(b,plans,cutoff):
    path=OUT/'v1板类归因.csv'
    if path.exists():return pd.read_csv(path).to_dict('records')
    # Only windows which already produced a v1 trigger are needed to label v1.
    old=pd.read_csv(BASE/'candidates.csv');lookup={p['plan_id']:p for p in plans};minutes=Minutes(b,cutoff);labels={}
    for r in old.loc[old.card_id.eq('board_relay')&old.trigger_at.notna()].itertuples():
        p=lookup[r.plan_id];native,_=minutes.read(p['symbol'],p['entry_index'])
        n=native.loc[native.input_valid&native.volume_native.gt(0)&native.bar_start.ge(pd.Timestamp(p['active_after']))].sort_values('timestamp')
        events=board_events(n,float(r.reference_raw),p['board_context_class'])
        event=next(events,None)
        if event is None or pd.Timestamp(event['trigger_at'])!=pd.Timestamp(r.trigger_at):raise ValueError(('Original trigger class unavailable',r.plan_id))
        labels[r.plan_id]=event['board_class']
    # Original accepted account artifacts stay untouched.
    target=OUT/'v1-reused';target.mkdir(exist_ok=True)
    rows=attribution(BASE,labels,output=target)
    pd.DataFrame(rows).to_csv(path,index=False,encoding='utf-8-sig')
    atomic_json(OUT/'v1板类标签.json',labels)
    return rows


def run(mode):
    freeze();attach_j_definitions();current_protocol();b=prepare(frozen_diagnosis=True)
    original=json.loads((BASE/'summary.json').read_text('utf8'));p=Parameters(**original['parameters'])
    cutoff=datetime.fromisoformat(original['source_cutoff']);plans=base_plans(b)
    root=OUT/mode;root.mkdir(parents=True,exist_ok=True)
    if (root/'summary.json').exists():return json.loads((root/'summary.json').read_text('utf8'))
    if mode=='reseal':
        for plan in plans:
            if plan['card_id']=='board_relay':plan['board_trigger_mode']='reseal'
    elif mode=='selected':
        rows=original_classes(b,plans,cutoff)+pd.read_csv(OUT/'reseal/板类归因.csv').to_dict('records')
        totals=defaultdict(lambda:dict(net=0.,sells=0))
        for r in rows:
            if r['board_class'].startswith('其余四类|'):continue
            totals[r['board_class']]['net']+=r['net_contribution'];totals[r['board_class']]['sells']+=r['sell_fills']
        previous=json.loads((OUT/'入围板类.json').read_text('utf8')) if (OUT/'入围板类.json').exists() else {}
        rejected=previous.get('post_rerun_rejected',{})
        allowed=[key for key,v in sorted(totals.items()) if v['net']>0 and v['sells']>0
                 and key.split('|')[0] not in ('退潮','观察') and key not in rejected]
        atomic_json(OUT/'入围板类.json',dict(previous,formed_at=datetime.now(TZ).isoformat(),classes=allowed,training_totals=totals))
        for plan in plans:
            if plan['card_id']=='board_relay':plan.update(board_trigger_mode='selected',allowed_board_classes=allowed)
    else:raise ValueError(mode)
    atomic_json(root/'definition.json',dict(mode=mode,source_cutoff=cutoff.isoformat(),parameters=original['parameters']))
    print(json.dumps(dict(started=mode,at=datetime.now(TZ).isoformat(),plans=len(plans)),ensure_ascii=False),flush=True)
    account=TrainingAccount(b,p,root,cutoff)
    try:result=account.run(plans,CachedMinutes(b,cutoff,cache_dir=OUT/'minute-cache'))
    finally:
        if account.cm is not None:account.cm.__exit__(*sys.exc_info())
    labels={x['plan_id']:x['board_class'] for x in plans if x.get('board_class')}
    attribution(root,labels)
    result['definition_version']='board-classes-v2-'+mode;result.pop('incomplete_buy_types',None)
    atomic_json(root/'summary.json',result)
    return result


def period_rows(root,name):
    curve=pd.read_csv(root/'equity.csv');trades=pd.read_csv(root/'trades.csv');rows=[]
    periods=[(str(y),f'{y}-01-01',f'{y}-12-31') for y in (2021,2022,2023)]+[('2021—2023','2021-01-01','2023-12-31')]
    for label,start,end in periods:
        part=curve.loc[curve.day.between(start,end)];before=curve.loc[curve.day.lt(start)]
        initial=float(before.equity.iloc[-1]) if len(before) else 10_000_000.
        nav=part.equity.to_numpy();peak=np.maximum.accumulate(np.r_[initial,nav])[1:]
        ts=trades.loc[trades.day.between(start,end)]
        ret=float(nav[-1]/initial-1);span=(pd.Timestamp(part.day.iloc[-1])-pd.Timestamp(part.day.iloc[0])).days+1
        rows.append(dict(version=name,period=label,net_return=ret,annualized_return=(1+ret)**(365.25/span)-1,
            max_drawdown=float(np.max(1-nav/peak)),buy_fills=int(ts.side.eq('buy').sum()),sell_fills=int(ts.side.eq('sell').sum()),
            ending_equity=float(nav[-1])))
    return rows


def history_report():
    b=prepare(frozen_diagnosis=True);plans=[p for p in base_plans(b) if p['card_id']=='board_relay']
    labels=json.loads((OUT/'v1板类标签.json').read_text('utf8'))
    source=HERE.parent/'data/sources/tushare_channel/packages/top_inst/data.parquet'
    seats=pd.read_parquet(source,columns=['trade_date','ts_code','exalter'])
    seats['day']=pd.to_datetime(seats.trade_date).dt.strftime('%Y-%m-%d')
    seats['symbol']=seats.ts_code.map(lambda s:s[-2:]+s[:6])
    seat_groups={s:g for s,g in seats.groupby('symbol')};rows=[]
    for p in plans:
        h=p.get('board_history',{});g=seat_groups.get(p['symbol']);latest=None;names=[]
        if g is not None:
            known=g.loc[g.day.le(p['signal_day'])]
            if len(known):
                latest=known.day.max();names=sorted(set(known.loc[known.day.eq(latest),'exalter'].dropna()))
        rows.append(dict(plan_id=p['plan_id'],symbol=p['symbol'],signal_day=p['signal_day'],entry_day=p['entry_day'],
            mainline_state=p['signal_mainline_state'],prior_board_height=p['board_prior_height'],preknown_core=p['board_identity'],
            board_class=labels.get(p['plan_id'],'未触发/未知'),theme_role='unknown',washing_intent='unknown',
            distribution_warning='unknown',latest_disclosed_seat_day=latest,institution_display_label='机构专用' in names,
            seat_names=json.dumps(names,ensure_ascii=False),hot_money_identity='unknown',quant_identity='unknown',**h))
    pd.DataFrame(rows).to_csv(OUT/'板型事前字段.csv',index=False,encoding='utf-8-sig')
    return dict(candidates=len(rows),with_prior_seat=sum(r['latest_disclosed_seat_day'] is not None for r in rows),
        institution_label=sum(r['institution_display_label'] for r in rows))


def report():
    from benchmarks import hold
    benchmark=OUT/'510300';benchmark.mkdir(parents=True,exist_ok=True)
    if not (benchmark/'equity.csv').exists():
        result=hold(['SH510300'],'hold-510300',benchmark,start='2021-01-01',end='2023-12-31')
        (benchmark/'hold-510300-equity.csv').rename(benchmark/'equity.csv')
        (benchmark/'hold-510300-trades.csv').rename(benchmark/'trades.csv')
        atomic_json(benchmark/'summary.json',result)
    if (OUT/'v1板类标签.json').exists():
        attribution(BASE,json.loads((OUT/'v1板类标签.json').read_text('utf8')),output=OUT/'v1-reused')
        history_report()
    rows=period_rows(BASE,'v1沿用')+period_rows(benchmark,'510300买入持有')
    summaries={}
    for mode in ('reseal','selected'):
        root=OUT/mode
        if (root/'summary.json').exists():
            rows+=period_rows(root,mode);summaries[mode]=json.loads((root/'summary.json').read_text('utf8'))
            attribution(root,{})
    pd.DataFrame(rows).to_csv(OUT/'逐年成绩.csv',index=False,encoding='utf-8-sig')
    class_rows=[]
    for source in (OUT/'v1板类归因.csv',OUT/'reseal/板类归因.csv'):
        if source.exists():class_rows+=pd.read_csv(source).to_dict('records')
    totals=defaultdict(lambda:dict(buy_fills=0,sell_fills=0,net_contribution=0.))
    for row in class_rows:
        if row['board_class'].startswith('其余四类|'):continue
        for field in totals[row['board_class']]:totals[row['board_class']][field]+=row[field]
    selection=json.loads((OUT/'入围板类.json').read_text('utf8')) if (OUT/'入围板类.json').exists() else None
    classes=[dict(board_class=key,**v,selected=(key in selection['classes'] if selection is not None else
        bool(v['net_contribution']>0 and v['sell_fills']>0 and key.split('|')[0] not in ('退潮','观察'))))
        for key,v in sorted(totals.items())]
    pd.DataFrame(classes).to_csv(OUT/'板类汇总.csv',index=False,encoding='utf-8-sig')
    text=['# v31：打板分类训练','',
          '板类由信号日主线状态、事前核心身份及触发时已完成的原生盘口组成。出货意图、监管距离和席位性质缺少当时标签，保留未知。',
          '', '| 板类 | 买入/卖出 | 净贡献（元） | 入围 |','| --- | ---: | ---: | --- |']
    for r in classes:
        name=r['board_class'].replace('|',' / ')
        text.append(f"| {name} | {int(r['buy_fills'])}/{int(r['sell_fills'])} | {r['net_contribution']:,.2f} | {'是' if r['selected'] else '否'} |")
    text+=['', '首封与回封来自两个训练对照，按板类各自列账；此表的贡献合计不等于单个账户收益。净贡献含期末未卖持仓估值。',
        '', '| 版本 | 年份 | 净收益 | 最大回撤 | 买入/卖出 |','| --- | --- | ---: | ---: | ---: |']
    for r in rows:text.append(f"| {r['version']} | {r['period']} | {r['net_return']:.2%} | {r['max_drawdown']:.2%} | {r['buy_fills']}/{r['sell_fills']} |")
    if selection and selection.get('post_rerun_rejected'):
        for key,net in selection['post_rerun_rejected'].items():
            text+=['',f"{key.replace('|',' / ')}在第一次分类账户重跑中净贡献{net:,.2f}元，已剔除；原账户保留于selected-first-pass。当前保留{len(selection['classes'])}类打板，其他四类沿用原规则。"]
    text+=['','账户跨年连续，年度收益以前一年底净值为基数；年度回撤从该基数起算。净值含未卖持仓。510300为同期本地原始价格买入持有，含费用、现金分红及份额变化。',
           '', '板类归因见 v1板类归因.csv、reseal/板类归因.csv；板类逐年已实现.csv只按卖出日列已实现盈亏，不含跨年存货变动。']
    text+=['', 'J七类标签见各账户板型标签成绩.csv，题材角色、洗盘意图和事前出货预警的未知分母单列。换手回封只代表可见盘口，主升洗盘后的回封沿J原话列为只看。标签之间可以重叠，账户合计按原成交去重。',
           '', '板型事前字段.csv连接2237个原候选的信号日榜单、此前最近席位日期和原显示名称；“机构专用”仅作显示标签。历史异动距离及监管期为空，已识别出货预警会覆盖其他标签排除；当前历史预警记录不足，不能称为已经识别并排除了全部出货板。']
    if len(summaries)==2:
        def score(s):
            dd=s['max_drawdown'];ret=s['annualized_return']
            return ret/dd if dd else (float('inf') if ret>0 else 0.)
        winner='selected'
        atomic_json(OUT/'训练胜出.json',dict(version=winner,score=score(summaries[winner]),parameters=summaries[winner]['parameters'],
            allowed_board_classes=json.loads((OUT/'入围板类.json').read_text('utf8'))['classes'] if winner=='selected' else None,
            scope='按v30补充二采用只保留训练盈利板类的分类版；考试仍须按季度此前3年32组合重选参数'))
        s=summaries[winner];text+=['',f"考试规则：{winner}，年化{s['annualized_return']:.2%}、回撤{s['max_drawdown']:.2%}，年化/回撤={score(s):.4f}。回封账户供归因，负贡献板类不会整组回流。"]
        text+=['',f"训练净收益{s['net_return']:.2%}，{s['sessions']}日、{s['buy_fills']}买/{s['sell_fills']}卖；期末{len(s['ending_positions'])}只持仓计入估值。缺分钟源{s['missing_source_stockdays']}个证券日，按原规则等待或续持；期末陈旧标价{len(s['ending_stale_marks'])}只。T+1违规{s['T1_violations']}笔，成交价或时钟违规{s['price_or_clock_violations']}笔。季度考试待跑。"]
    (OUT/'训练成绩.md').write_text('\n'.join(text)+'\n',encoding='utf8')
    return dict(rows=len(rows),complete=len(summaries)==2,path=str(OUT/'训练成绩.md'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('mode',choices=['freeze','reseal','selected','report'])
    args=parser.parse_args()
    result=freeze() if args.mode=='freeze' else report() if args.mode=='report' else run(args.mode)
    print(json.dumps(result,ensure_ascii=False,default=str),flush=True)
