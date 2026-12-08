"""First historical scorecard of the 20 fixed J seeds, with explicit partial proxies.

Read-only local daily/KPL inputs and already-published floor observations. No
minute scan, account, model, fitting, or edits to J's library/formation method.
"""
from collections import Counter,defaultdict
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import copy2
import argparse
import csv
import json
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(HERE),str(WORK),str(WORK/'tournament')]
from market import Market,_active,_limits
from observation import TZ,atomic_json,clean,reason_packet,load_module,aware,file_time
from kpl_exam import tag_tokens
from observation_states import reconstruct
import tag_sources

OUT=HERE/'template-history'
LIBRARY=WORK/'trader/带教/剧本库.jsonl'
ACTIVE={1:'周五进入已批准启动状态的题材核心价格代理；催化、股性及新题材资格未知',
 3:'启动/主升后的首次已知分歧，前一日核心负收益且回踩收回MA5/10；尾盘回流认法未知',
 6:'日收盘银行/科技反向的既有背景代理；不等于已确认盘中节点',
 10:'前两交易日已连续收盘跌停，次日全部候选；复用既有触地/离板观察，不按当日触地预筛',
 14:'前收盘涨停强股，以该收盘价为解套参照；不是科技追高者真实成本',
 15:'只复核原话指定2022-03-16历史对标单例，不能据此生成政策底概率',
 20:'前收盘涨停强股的次日高开分支；已有可卖仓位和低吸价未知'}
GAPS={1:'强度够、催化、位置、股性与新题材资格未给通用判据；收盘确认不能证明周五已买',
 2:'轮动市、周末发酵、开得差及转向对象未定义；不能把一字反问写成必卖',
 3:'已走出/首次大分歧/二分回流仍有语义缺口；小仓位及确认加仓数值未给',
 4:'10/26个案的一周预估；日内加强回流认法未知，不能推广每个星期二',
 5:'科技高点、特别强、抱团及利润垫的通用识别与盘中配对未知',
 6:'拉/砸银行的盘中幅度、加速与科技买点未定义；日级反向只作背景',
 7:'救市资金身份、只托不攻、进攻理由及急杀/连续杀未定义',
 8:'快跌/慢跌与14:40低点须盘中序列；单根阴线不能代替',
 9:'消息扰动、急杀、10点企稳/11点买点需可得新闻与原生分钟',
 10:'辨识度/核心、小仓位、-8%个案不通用；闭合分钟事件只是既有研究代理',
 11:'弱、强、超预期的通用基准及节点/核心资格未知',
 12:'最弱/最老、抱团、科技连续强势与结束判据未定义',
 13:'穿越叙事、异动监管与出监管卖出的历史时钟/对象缺失',
 14:'科技大涨、追入者成本与解套对象未绑定；原始晚间同句形成时点仍缺',
 15:'政策出手的完整事件集、政策底/市场底认法及动作未定义',
 16:'环境可比性与相似度未定义；不能用后来图形选择历史对标',
 17:'龙头回封须原生盘中顺序，同题材其他股资格和失效未定义',
 18:'第一/第二加强的同频先后及失败出口未定义',
 19:'大跌表态、新催化、没涨和第一时间的通用阈值/时钟未定义',
 20:'先手库存与成本、下跌再吸价/时点未定义；不能用日内最低价成交'}
UNITS={1:'题材状态转换后的单核心-日',3:'首次代理分歧核心证券日',6:'银行科技指数对-日',
 10:'前夜两连地板候选-次日证券日',14:'前收盘涨停证券日',15:'指定事件的日期×制度描述行',20:'昨涨停候选的次日开盘识别证券日'}


def frozen_parquet(path):
    body=Path(path).read_bytes()
    return pd.read_parquet(BytesIO(body)),dict(path=str(path),sha256=sha256(body).hexdigest(),bytes=len(body))


def band(value):return f'{int(round(float(value)))}%' if pd.notna(value) and value>0 else 'unknown'


def price_path(reference,row):
    """Opening/closing order is known; no intraday high-low order is invented."""
    if row is None or not all(pd.notna(row.get(k)) and np.isfinite(row[k]) and row[k]>0 for k in ('open','high','low','close')):
        return dict(observed=False,path='missing_outcome_price')
    if not np.isfinite(reference) or reference<=0:return dict(observed=False,path='missing_reference')
    path='开盘已达参考价' if row['open']>=reference else '低开后日高到过参考价' if row['high']>=reference else '全日未达参考价'
    return dict(observed=True,path=path,open_return=float(row['open']/reference-1),close_return=float(row['close']/reference-1),
        close_direction='收盘高于参考' if row['close']>reference else '收盘低于参考' if row['close']<reference else '收盘等于参考')


def high_open_path(reference,row):
    if row is None or not np.isfinite(reference) or reference<=0 or pd.isna(row.get('open')) or not np.isfinite(row['open']) or row['open']<=0:
        return dict(observed=False,path='missing_open_recognition',recognized=None)
    recognized=bool(row['open']>reference)
    p=price_path(reference,row)
    if not p['observed']:return dict(p,recognized=recognized)
    if not recognized:return dict(p,recognized=False,path='未高开：认法未成立')
    path='日内未跌破开盘价' if row['low']>=row['open'] else '下探后收盘回到开盘或以上' if row['close']>=row['open'] else '下探且收盘仍低于开盘'
    return dict(p,recognized=True,path=path,close_from_open=float(row['close']/row['open']-1),
        low_from_open=float(row['low']/row['open']-1))


def load_packets(cutoff,through):
    sys.path.insert(0,str(WORK/'trader/data/kpl'));import collector
    historical,source=tag_sources.history_packet(WORK,cutoff,through,tag_tokens)
    extra=tag_sources.extra_packets(WORK/'trader/data/sources/zt_ladder/extra_history/20261106T164443Z',cutoff,through)
    adapter=load_module('rule29_template_zt',WORK/'trader/data/sources/zt_ladder/adapter.py');main={};current={}
    for folder in sorted(collector.SNAPSHOTS.iterdir()):
        if not folder.is_dir() or folder.name>through:continue
        if list((folder/'kpl').glob('*/reason*.json')):
            p=reason_packet(folder.name,cutoff,collector)
            if p:current[folder.name]=p
        if (folder/'zt_ladder').exists():
            p=tag_sources.main_packet(folder.name,cutoff,adapter)
            if p:main[folder.name]=p
    packets={d:tag_sources.select_day(current.get(d) or historical.get(d),main.get(d),extra.get(d)) for d in sorted(set(historical)|set(current)|set(main)|set(extra))}
    return packets,source


def aggregate(rows):
    f=pd.DataFrame(rows);output=[]
    for (tid,year,regime),g in f.groupby(['template_id','year','band'],dropna=False,sort=True):
        if tid=='J-script-15':
            output.append(dict(template_id=tid,year=str(year),band=regime,statistical_unit=UNITS[15],
                specified_event_count=1,observation_day_count=int(g.signal_day.nunique()),regime_observation_rows=len(g),
                cohort_count=None,observed_outcomes=None,missing_outcomes=None,branches={},branch_proportions=None,
                descriptive_daily_counts=g[['signal_day','limit_up_count','active_stock_count']].to_dict('records')))
            continue
        known=g.loc[g.observed.eq(True)];recognized=g.loc[g.recognized.eq(True)] if 'recognized' in g else known
        counts=known.path.value_counts().to_dict()
        output.append(dict(template_id=tid,year=str(year),band=regime,statistical_unit=UNITS[int(tid[-2:])],cohort_count=len(g),observed_outcomes=len(known),missing_outcomes=len(g)-len(known),
            recognized_count=len(recognized) if tid=='J-script-20' else None,branches=counts,
            branch_proportions={k:int(v)/len(known) for k,v in counts.items()} if len(known) else {},
            close_positive_rate=float(known.close_return.gt(0).mean()) if 'close_return' in known and known.close_return.notna().any() else None,
            mean_close_price_return=float(known.close_return.mean()) if 'close_return' in known and known.close_return.notna().any() else None,
            mean_open_price_return=float(known.open_return.mean()) if 'open_return' in known and known.open_return.notna().any() else None,
            high_open_branch_counts=recognized.loc[recognized.observed.eq(True)].path.value_counts().to_dict() if tid=='J-script-20' else None,
            mean_high_open_close_from_open=float(recognized.close_from_open.mean()) if tid=='J-script-20' and len(recognized) else None,
            floor_price_cross_n=int(g.entry_price_cross.eq(True).sum()) if tid=='J-script-10' else None,
            floor_t1_price_feedback_n=int(g.next_close_price_feedback.notna().sum()) if tid=='J-script-10' else None,
            mean_floor_t1_price_feedback=float(g.next_close_price_feedback.mean()) if tid=='J-script-10' and g.next_close_price_feedback.notna().any() else None))
    return clean(output)


def run(out=OUT):
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    if (out/'scorecard.json').exists():return json.loads((out/'scorecard.json').read_text('utf8'))
    cutoff=datetime.now(TZ);raw=LIBRARY.read_bytes();templates=[r for r in map(json.loads,raw.decode('utf8').splitlines()) if r.get('record_type')=='template']
    assert len(templates)==20 and len({r['template_id'] for r in templates})==20
    atomic_json(out/'template-snapshot.json',dict(source=str(LIBRARY),source_sha256=sha256(raw).hexdigest(),read_at=cutoff.isoformat(),templates=templates))
    defs=dict(formed_at=cutoff.isoformat(),source_cutoff=cutoff.isoformat(),scope='2020 onward retrospective descriptive scores, not same-day J comparison or a vintage forecast',
        clock='premise uses close s or explicitly recognized open d; result uses later prices. J template formed in 2026, not backdated to 2020.',
        fixed_parameters=dict(startup_confirmation=2,retreat_share_drop=.2,reversal_sessions=2,arbitrage_deadline='10:00',volume_bands=[.8,1.3],N_entry_gate=None),
        approved_primitive_reuse='existing short-label state reconstruction, prior-known core, MA5/10, literal sign/price equality, original two-floor minimum; no fitted thresholds',
        partial_proxies=ACTIVE,full_premise_gaps=GAPS,price_definitions=dict(
            standard='close s reference; next open already reaches it / lower open then next high reaches it / all next-session high below it; close direction separately',
            high_open='known prior closing-limit cohort; at next open recognize open>prior close, then low<open and close>=open vs close<open; no minimum-price fill',
            floor='all stocks with the two preceding completed closing floors. Day d not touched / existing complete native success or failure / no closed floor / unknown; never select premise by d low',
            bank='existing bank/tech sign-divergence background at close; next technology close up/flat/down, no claim of a causal tradable node'),
        source_missing='source gaps and missing semantic qualifiers stay unknown, not zero/mismatches; observed rates are conditional subsets',
        actors='does not require J to name the stock on the historical day',models=0,new_accounts=0,rolling_exams=0,parameter_searches=0,new_minute_scans=0)
    atomic_json(out/'definitions.json',defs)
    m=Market(mode='forward',as_of=cutoff);days=[d for d in sorted(set(m.days)|set(m._obs)) if d>='2020-01-01' and m.ready(d)];di={d:i for i,d in enumerate(days)}
    def frame(d):return m._historical_frame(d) if d in m._dates and d not in m._obs else m.frame(d)
    events,event_source=frozen_parquet(HERE/'style_feedback/floor-history/events.parquet')
    feedback,feedback_source=frozen_parquet(HERE/'style_feedback/by_day.parquet');feedback=feedback.loc[feedback.day.le(days[-1])]
    event_map={(r.symbol,r.day):r._asdict() for r in events.itertuples(index=False)}
    rows=[];missing=Counter();source_days=Counter();first_known_down=second_known_down=set();prev_down=prev_prev_down=set();prev_frame=None
    def add(tid,signal,symbol,regime,result,*,recognition=None,theme=None,unit='stock_session'):
        nextday=days[di[signal]+1] if di[signal]+1<len(days) else None
        rows.append(dict(template_id=f'J-script-{tid:02}',signal_day=signal,recognition_day=recognition or signal,outcome_day=nextday,
            symbol=symbol,theme=theme,year=(recognition or signal)[:4],band=regime,unit=unit,statistical_unit=UNITS[tid],full_template_match=None,**result))
    for n,day in enumerate(days):
        f=frame(day);active=_active(f);up=_limits(f);current_known=set(f.index[active&f.lower.gt(0)]);down=set(f.index[_limits(f,'lower')])
        nextday=days[n+1] if n+1<len(days) else None;after=frame(nextday) if nextday else None
        missing['J14_upper_limit_unknown_stockdays']+=int((active&~f.upper.gt(0)).sum())
        # No outcome filter: every known closing limit contributes, even if future prices are absent.
        for symbol in f.index[up]:
            target=after.loc[symbol] if after is not None and symbol in after.index else None;ref=float(f.loc[symbol,'close'])
            result=price_path(ref,target) if nextday else dict(observed=False,path='not_matured')
            add(14,day,symbol,band(f.loc[symbol,'band']),result)
            result=high_open_path(ref,target) if nextday else dict(observed=False,path='not_matured',recognized=None)
            add(20,day,symbol,band(target['band']) if target is not None else band(f.loc[symbol,'band']),result,recognition=nextday)
            if nextday is None:rows[-1]['recognition_day']=None
        if n>=2:
            possible=prev_down&prev_prev_down
            missing['J10_previous_floor_classification_unknown']+=len(prev_down-second_known_down)
            for symbol in sorted(possible):
                r=f.loc[symbol] if symbol in f.index else None;regime=band(r['band']) if r is not None else 'unknown';ev=event_map.get((symbol,day))
                valid=r is not None and symbol in current_known
                if not valid:result=dict(observed=False,path='missing_day_price_or_lower_limit')
                elif r['low']>r['lower']+abs(r['factor'])*.0051:result=dict(observed=True,path='当日未触地')
                elif ev is None:result=dict(observed=False,path='missing_existing_event_row')
                elif ev.get('complete_path')==True:
                    path='确认闭合地板且收盘离板成功' if ev.get('floor_success')==True else '确认闭合地板但收盘未成功' if ev.get('observed_closed_floor')==True else '完整原生未出现闭合地板'
                    result=dict(observed=True,path=path)
                else:result=dict(observed=False,path='触地但缺完整可判原生路径')
                if ev:
                    result.update(entry_price_cross=bool(pd.notna(ev.get('first_buy_price_cross_at'))),
                        next_close_price_feedback=ev.get('floor_rebound_t1_price_return'),existing_event_status=ev.get('path_status'),source_readable=ev.get('source_readable'),
                        feedback_maturity=ev.get('price_feedback_matures_at'))
                    if pd.notna(result['feedback_maturity']) and pd.Timestamp(result['feedback_maturity'])>pd.Timestamp(cutoff):result['next_close_price_feedback']=None
                # The premise is known at d-1 close; d path is the outcome.
                add(10,days[n-1],symbol,regime,result,recognition=day)
                rows[-1]['outcome_day']=day
        prev_prev_down=prev_down;prev_down=down;second_known_down=first_known_down;first_known_down=current_known
        if day in ('2022-03-16','2022-03-17'):
            for value,g in f.loc[active].groupby('band'):
                add(15,day,'market',band(value),dict(observed=True,path='指定对标日期涨停数量',limit_up_count=int(up.reindex(g.index).sum()),active_stock_count=len(g)),unit='specified_date_regime')
                rows[-1].update(outcome_day=day,observation_day=day,case_id='specified_reference_2022-03-16')
        if (n+1)%250==0:print(json.dumps(dict(stage='daily_partial_patterns',day=day,rows=len(rows))),flush=True)
    packets,tag_source=load_packets(cutoff,days[-1]);last=frame(days[-1]);symbols=list(dict.fromkeys([*m.symbols,*last.index]));seen_divergence=set();last_cb=-2
    def collect(n,day,latest,facts,results,metrics,leaders,returns,up,valid):
        nonlocal last_cb,seen_divergence
        if n!=last_cb+1:seen_divergence=set()
        last_cb=n;source_days[packets[day]['provider']]+=1
        for tag,scenarios in results.items():
            chosen=scenarios[0]
            if chosen['state'] in ('观察','退潮') or chosen['previous_state'] in ('观察','退潮'):seen_divergence.discard(tag)
            if chosen['confirmation'] not in ('observed','observed_proxy'):missing['tag_state_incomplete_pooldays']+=1;continue
            tid=None;symbol=None
            if chosen['state']=='启动' and chosen['state_changed'] and pd.Timestamp(day).day_of_week==4:tid=1;symbol=symbols[leaders[tag]]
            first=chosen['state']=='分歧' and chosen['previous_state'] in ('启动','主升') and tag not in seen_divergence
            if first:
                seen_divergence.add(tag);candidate=facts[tag].get('previous_leader_symbol')
                if candidate:
                    f=frame(day);r=f.loc[candidate];k=di[day];closes=[]
                    for d in days[max(0,k-9):k+1]:
                        q=frame(d);closes.append(float(q.loc[candidate,'close']) if candidate in q.index else np.nan)
                    means=[np.mean(closes[-x:]) if len(closes)>=x and np.isfinite(closes[-x:]).all() else np.nan for x in (5,10)]
                    touch=any(np.isfinite(v) and r['low']<=v<=r['close'] for v in means)
                    if r['close']<r['prev_close'] and touch:tid=3;symbol=candidate
                else:missing['J03_prior_core_unknown_first_divergence']+=1
            if tid:
                f=frame(day);r=f.loc[symbol];nextday=days[di[day]+1] if di[day]+1<len(days) else None;after=frame(nextday) if nextday else None
                target=after.loc[symbol] if after is not None and symbol in after.index else None
                add(tid,day,symbol,band(r['band']),price_path(float(r['close']),target) if nextday else dict(observed=False,path='not_matured'),theme=tag)
    reconstruct(m,packets,days,last,{},[],on_day=collect)
    # Reuse the already-delivered bank/technology history, not the data producer.
    from trader.data.sources.market_background.reader import HISTORIES
    bank_source=None
    for path in HISTORIES:
        if path.exists():
            spec=json.loads(path.read_text('utf8'))
            if datetime.fromisoformat(spec['available_at'])<=cutoff:
                bankdata,bank_source=frozen_parquet(spec['bank_tech_path']);bank_source['manifest']=str(path);break
    if bank_source:
        pivot=bankdata.pivot(index='day',columns='symbol',values='return_pct');close=bankdata.pivot(index='day',columns='symbol',values='close')
        for day in days:
            if day not in pivot.index or not {'SZ399986','SH000993'}<=set(pivot.columns):missing['J06_missing_pair_days']+=1;continue
            b,t=pivot.loc[day,['SZ399986','SH000993']]
            if not np.isfinite([b,t]).all():missing['J06_missing_pair_days']+=1;continue
            if b*t>=0:continue
            nextday=days[di[day]+1] if di[day]+1<len(days) else None;value=pivot.loc[nextday,'SH000993'] if nextday in pivot.index else np.nan
            result=dict(observed=bool(pd.notna(value)),path=('银行跌科技涨→' if b<0 else '银行涨科技跌→')+('次日科技涨' if value>0 else '次日科技跌' if value<0 else '次日科技平') if pd.notna(value) else 'missing_next_technology',
                close_return=float(value/100) if pd.notna(value) else None)
            add(6,day,'SZ399986/SH000993','指数无个股涨跌幅制度',result,unit='paired_index_session')
    data=pd.DataFrame(rows);data.to_parquet(out/'observations.parquet',index=False)
    split=aggregate(rows);atomic_json(out/'year-band-statistics.json',split)
    flat=[{**{k:v for k,v in r.items() if k not in ('branches','branch_proportions')},'branches':json.dumps(r['branches'],ensure_ascii=False),'branch_proportions':json.dumps(r['branch_proportions'],ensure_ascii=False)} for r in split]
    pd.DataFrame(flat).to_csv(out/'year-band-statistics.csv',index=False,encoding='utf-8-sig')
    # Reuse actual p00 action outcomes, as explicitly separate mechanical comparators.
    root=HERE/'daily_exam_v2/entry-audit/account-training-p00-chain-source-update';trades=json.loads((root/'trades.json').read_text('utf8'));orders={r['id']:r for r in json.loads((root/'orders.json').read_text('utf8'))}
    action=[]
    for b in trades:
        if b['side']!='buy':continue
        card=orders[b['order_id']]['training_setup']['card_id'];tid={'divergence_dip':3,'floor_rebound_arbitrage':10}.get(card)
        if tid is None:continue
        sells=[t for t in trades if t['side']=='sell' and t['origin_order_id']==b['order_id']];f=frame(b['day'])
        action.append(dict(template_id=f'J-script-{tid:02}',year=b['day'][:4],band=band(f.loc[b['symbol'],'band']),symbol=b['symbol'],entry_day=b['day'],
            origin_order_id=b['order_id'],sell_fills=len(sells),net_realized_pnl=sum(t['pnl'] for t in sells),fees=b['fee']+sum(t['fee'] for t in sells),
            scope='existing fixed-p00 mechanical comparison; not full J-template actions or a new independent account'))
    pd.DataFrame(action).to_csv(out/'reused-action-results.csv',index=False,encoding='utf-8-sig')
    score=[]
    for template in templates:
        tid=template['template_id'];number=template['seed_number'];g=data.loc[data.template_id.eq(tid)];observed=g.loc[g.observed.eq(True)]
        score.append(dict(template_id=tid,name=template['name'],status='指定个案，非通用前提' if number==15 else '部分代理有实数' if number in ACTIVE and len(g) else '缺机械前提或必要来源',
            statistical_unit=UNITS.get(number,'机械前提未定义，统计单位待定'),
            operation=ACTIVE.get(number),cohort_count=len(g) if number in ACTIVE else None,observed_outcomes=len(observed) if number in ACTIVE else None,
            missing_outcomes=len(g)-len(observed) if number in ACTIVE else None,full_template_qualified_count=None,full_premise_unknown_count=len(g) if number in ACTIVE else None,
            branch_counts={str(k):int(v) for k,v in observed.path.value_counts().items()},mean_close_price_return=float(observed.close_return.mean()) if 'close_return' in observed and observed.close_return.notna().any() else None,
            missing_full_premise=GAPS[number],source_ids=[q['source_id'] for q in template['source_quotes']],source_latest_at=template['source_latest_at'],
            template_formed_at=template['template_formed_at'],historical_exam_eligible=False))
        if number==15:
            score[-1].update(cohort_count=None,observed_outcomes=None,missing_outcomes=None,full_premise_unknown_count=None,
                branch_counts={},specified_event_count=1,observation_day_count=int(g.signal_day.nunique()),regime_observation_rows=len(g),
                descriptive_limit_up_by_day={d:int(h.limit_up_count.sum()) for d,h in g.groupby('signal_day')})
    publication=datetime.now(TZ).isoformat()
    result=dict(formed_at=publication,available_at=publication,source_cutoff=cutoff.isoformat(),through=days[-1],first_day=days[0],market_sessions=len(days),
        template_count=len(templates),templates=score,unknown_source_denominators=dict(missing),tag_source_days=dict(source_days),tag_days_missing=len(set(days)-set(packets)),
        sources=dict(template_library=dict(path=str(LIBRARY),sha256=sha256(raw).hexdigest()),floor_events=event_source,feedback=feedback_source,bank_technology=bank_source,kpl_history=tag_source),
        models=0,new_account_runs=0,new_fits=0,new_minute_scans=0,full_template_net_performance_claimed=False)
    atomic_json(out/'scorecard.json',result)
    selection=dict(available_at=publication,through=days[-1],role='historical partial-pattern context only; trader must still check full premise',
        templates=[{k:r.get(k) for k in ('template_id','name','status','statistical_unit','cohort_count','observed_outcomes','missing_outcomes','mean_close_price_return','missing_full_premise','specified_event_count','observation_day_count','regime_observation_rows','descriptive_limit_up_by_day')} for r in score])
    atomic_json(out/'selection-summary.json',selection)
    lines=['# 剧本模板历史成绩首版','',f"20模板；{days[0]}—{days[-1]}共{len(days)}日。仅部分前提可机械表达；下表数量是代理/个案观察，完整J前提仍未知。历史模板在2026年形成，本版为事后操作定义的描述统计，不是同天跟J考试。",'',
        '| 模板 | 状态 | 代理候选/已观测/缺结果 | 主要已观测分支 | 仍缺 |','| --- | --- | ---: | --- | --- |']
    for r in score:
        counts='1指定事件/2观察日/8制度行' if r['template_id']=='J-script-15' else '待定义' if r['cohort_count'] is None else f"{r['cohort_count']}/{r['observed_outcomes']}/{r['missing_outcomes']}"
        branches='；'.join(f'{k} {v}' for k,v in r['branch_counts'].items()) or '—'
        if r['template_id']=='J-script-15':branches='；'.join(f'{d}涨停{n}家' for d,n in r['descriptive_limit_up_by_day'].items())
        lines.append(f"| {r['template_id']} {r['name']} | {r['status']} | {counts} | {branches} | {r['missing_full_premise']} |")
    lines += ['', '操作定义逐条写于definitions.json及scorecard.json。股票按前提/认法当日实际5%/10%/20%/30%制度分列，指数标为不适用；年份和制度实数见year-band-statistics.csv。未知、未成熟与已知零分开。九列反馈及已交反馈阶梯直接复用作背景，没有据它新造环境格，也没有用次日结果选前提。',
        '', '价格结果是收盘参考到后来开盘/最高/收盘的路径或机会，不证明盘中认法成立、限价成交、仓位或净收益。高开分支在开盘才识别；反核前提用已完成的两次地板，次日是否触地是结果而非预筛。完整原生源缺口沿既有事件表，未重扫分钟或7944增量。',
        '', f"reused-action-results.csv复用{root.name}实际账的固定p00机械动作，分歧低吸{sum(r['template_id']=='J-script-03' for r in action)}笔、地板套利{sum(r['template_id']=='J-script-10' for r in action)}笔；它们不等同完整J模板，也不外推全部价格代理。其余模板动作净收益留空。",
        '', '周五启动代理缺新题材/催化/股性，分歧代理缺二分回流/仓位，银行反向不是盘中节点，解套参考不是所有追高者真实成本；指定2022-03-16只是对标单例。普通尾盘、冰点修复、中线好价格等既有缺口继续保留。原J库、形成法、Claude规则及发布预案均未改。',
        '', '本次交付20模板状态、6类部分代理实数及1个指定对标事件；完整前提、反馈覆盖与净动作仍有缺口，附表五第2节尚未全项完成。','']
    (out/'首版成绩.md').write_text('\n'.join(lines),encoding='utf8')
    return result


def read_selection(as_of,out=OUT):
    """Gate this mixed-version published lookup by its real file clock."""
    path=Path(out)/'selection-summary.json'
    packet=json.loads(path.read_text('utf8'));ready=max(aware(packet['available_at']),file_time(path))
    if ready>aware(as_of):return None
    packet['available_at']=ready.isoformat();return packet


def refresh_published_sources(out=OUT):
    """Join fixed J10 keys and the accepted account; never invoke run/Market scan."""
    out=Path(out);formed=datetime.now(TZ)
    floor=HERE/'style_feedback/floor-history';account=HERE/'daily_exam_v2/entry-audit/account-training-p00-chain-source-update'
    event_body=(floor/'events.parquet').read_bytes();event_sha=sha256(event_body).hexdigest()
    account_summary=json.loads((account/'summary.json').read_text('utf8'));account_sha=sha256((account/'summary.json').read_bytes()).hexdigest()
    update_path=out/'published-input-refresh.json'
    if update_path.exists():
        saved=json.loads(update_path.read_text('utf8'))
        if saved['event_sha256']==event_sha and saved['account_summary_sha256']==account_sha:return saved
    source=json.loads((floor/'run.json').read_text('utf8'))
    from feedback import read_latest
    packet=read_latest(formed,compact_input=False)
    assert packet is not None
    source_ready=max(aware(packet['available_at']),aware(source['available_at']),file_time(floor/'events.parquet'))
    assert source_ready<=formed
    original=pd.read_parquet(out/'observations.parquet');data=original.copy(deep=True)
    cohort=data.loc[data.template_id.eq('J-script-10')]
    assert len(cohort)==11298 and not cohort.duplicated(['symbol','outcome_day']).any()
    events=pd.read_parquet(BytesIO(event_body));assert len(events)==81828
    fields=['complete_path','floor_success','observed_closed_floor','path_status','source_readable','first_buy_price_cross_at','floor_rebound_t1_price_return','price_feedback_matures_at']
    before4321_path=floor/'exit-4321-before/floor-events.parquet'
    before4321=pd.read_parquet(before4321_path,columns=['symbol','day']+fields).set_index(['symbol','day'])
    current=events.set_index(['symbol','day']);assert current.index.equals(before4321.index)
    counts4321={c:int((~(before4321[c].eq(current[c])|(before4321[c].isna()&current[c].isna()))).sum()) for c in fields}
    assert not any(counts4321.values()),'4321 delivery unexpectedly changed J10 input fields'
    for i,row in cohort.iterrows():
        key=(row.symbol,row.outcome_day)
        if key not in current.index:continue
        ev=current.loc[key]
        if row.path not in ('当日未触地','missing_day_price_or_lower_limit'):
            complete=ev.complete_path==True
            path=('确认闭合地板且收盘离板成功' if ev.floor_success==True else
                  '确认闭合地板但收盘未成功' if ev.observed_closed_floor==True else '完整原生未出现闭合地板') if complete else '触地但缺完整可判原生路径'
            data.at[i,'observed']=bool(complete);data.at[i,'path']=path
        values=dict(entry_price_cross=bool(pd.notna(ev.first_buy_price_cross_at)),next_close_price_feedback=ev.floor_rebound_t1_price_return,
                    existing_event_status=ev.path_status,source_readable=ev.source_readable,feedback_maturity=ev.price_feedback_matures_at)
        if pd.notna(values['feedback_maturity']) and pd.Timestamp(values['feedback_maturity'])>pd.Timestamp(formed):values['next_close_price_feedback']=None
        for key,value in values.items():data.at[i,key]=value
    changed_cols=['observed','path','entry_price_cross','next_close_price_feedback','existing_event_status','source_readable','feedback_maturity']
    differences={c:~(original[c].eq(data[c])|(original[c].isna()&data[c].isna())) for c in changed_cols}
    changed_mask=pd.concat(differences.values(),axis=1).any(axis=1)
    changed_n=int(changed_mask.sum());assert not (changed_mask&~data.template_id.eq('J-script-10')).any()
    pd.testing.assert_frame_equal(original.loc[original.template_id.ne('J-script-10')],data.loc[data.template_id.ne('J-script-10')],check_exact=True)
    changed_counts={c:int(mask.sum()) for c,mask in differences.items()}
    keys=['template_id','signal_day','recognition_day','outcome_day','symbol','theme','year','band','full_template_match']
    pd.testing.assert_frame_equal(original[keys],data[keys],check_exact=True)
    score=json.loads((out/'scorecard.json').read_text('utf8'));selection=json.loads((out/'selection-summary.json').read_text('utf8'))
    old_score=next(r for r in score['templates'] if r['template_id']=='J-script-10').copy()
    new_score=next(r for r in score['templates'] if r['template_id']=='J-script-10')
    updated=data.loc[data.template_id.eq('J-script-10')];known=updated.loc[updated.observed.eq(True)]
    if changed_n:
        branches={str(k):int(v) for k,v in known.path.value_counts().items()}
        success=branches.get('确认闭合地板且收盘离板成功',0);closed=success+branches.get('确认闭合地板但收盘未成功',0)
        feedback=updated.next_close_price_feedback.dropna()
        new_score.update(observed_outcomes=len(known),missing_outcomes=len(updated)-len(known),branch_counts=branches,
            observed_branch_proportions={k:v/len(known) for k,v in branches.items()},
            closed_floor_success=dict(events=closed,success=success,rate=success/closed if closed else None),
            price_cross_observations=int(updated.entry_price_cross.eq(True).sum()),
            matured_t1_price_feedback=dict(n=len(feedback),mean=float(feedback.mean()) if len(feedback) else None,positive=int(feedback.gt(0).sum())))
        for row in selection['templates']:
            if row['template_id']=='J-script-10':
                for key in set(row)&set(new_score):row[key]=new_score[key]
    # Reuse the old action regimes; only two newly filled plans need individual
    # existing daily-band lookups. No daily return or template is recomputed.
    old_actions=pd.read_csv(out/'reused-action-results.csv');bands={(r.symbol,r.entry_day):r.band for r in old_actions.itertuples()}
    trades=json.loads((account/'trades.json').read_text('utf8'));orders={r['id']:r for r in json.loads((account/'orders.json').read_text('utf8'))}
    action=[];lookups=[];market=None
    for buy in trades:
        if buy['side']!='buy':continue
        card=orders[buy['order_id']]['training_setup']['card_id'];tid={'divergence_dip':3,'floor_rebound_arbitrage':10}.get(card)
        if tid is None:continue
        key=buy['symbol'],buy['day']
        if key not in bands:
            if market is None:market=Market(mode='forward',as_of=formed)
            bands[key]=band(market._historical_frame(key[1]).loc[key[0],'band'])
            lookups.append(dict(symbol=key[0],day=key[1],band=bands[key]))
        sells=[r for r in trades if r['side']=='sell' and r.get('origin_order_id')==buy['order_id']]
        action.append(dict(template_id=f'J-script-{tid:02}',year=buy['day'][:4],band=bands[key],symbol=buy['symbol'],entry_day=buy['day'],
            origin_order_id=buy['order_id'],sell_fills=len(sells),net_realized_pnl=sum(r['pnl'] for r in sells),fees=buy['fee']+sum(r['fee'] for r in sells),
            account_version=account.name,scope='accepted fixed-p00 mechanical comparator; different premises from J proxies; not J-template effectiveness'))
    action_table=pd.DataFrame(action)
    grouped=action_table.groupby(['template_id','year','band']).agg(positions=('origin_order_id','size'),sell_fills=('sell_fills','sum'),net_realized_pnl=('net_realized_pnl','sum'),fees=('fees','sum')).reset_index()
    action_totals=action_table.groupby('template_id').agg(positions=('origin_order_id','size'),sell_fills=('sell_fills','sum'),net_realized_pnl=('net_realized_pnl','sum'),fees=('fees','sum')).to_dict('index')
    by_type=pd.read_csv(account/'by-buy-type.csv').set_index('card_id')
    for tid,card in [('J-script-03','divergence_dip'),('J-script-10','floor_rebound_arbitrage')]:
        assert action_totals[tid]['positions']==by_type.loc[card,'buy_fills']
        assert abs(action_totals[tid]['net_realized_pnl']-by_type.loc[card,'realized_net_pnl'])<.001
        assert abs(action_totals[tid]['fees']-by_type.loc[card,'fees'])<.001
    names=['scorecard.json','selection-summary.json','首版成绩.md','reused-action-results.csv','reused-action-year-band.csv']
    if changed_n:names+=['observations.parquet','year-band-statistics.json','year-band-statistics.csv']
    archive=out/('before-published-refresh-'+formed.strftime('%Y%m%dT%H%M%S'));archive.mkdir()
    identities={name:sha256((out/name).read_bytes()).hexdigest() for name in names}
    for name in names:copy2(out/name,archive/name)
    protected={name:sha256((out/name).read_bytes()).hexdigest() for name in ('definitions.json','template-snapshot.json')}
    if changed_n:
        data.to_parquet(out/'observations.parquet',index=False)
        split=json.loads((out/'year-band-statistics.json').read_text('utf8'));new_split=aggregate(updated.to_dict('records'))
        assert {r['template_id'] for r in new_split}=={'J-script-10'}
        retained=[r for r in split if r['template_id']!='J-script-10']
        first=next(i for i,r in enumerate(split) if r['template_id']=='J-script-10')
        split=retained[:first]+new_split+retained[first:];atomic_json(out/'year-band-statistics.json',split)
        text=(out/'year-band-statistics.csv').read_bytes().decode('utf-8-sig');lines=text.splitlines(keepends=True);header=next(csv.reader([lines[0]]))
        records=[dict(r,branches=json.dumps(r['branches'],ensure_ascii=False),branch_proportions=json.dumps(r['branch_proportions'],ensure_ascii=False)) for r in new_split]
        replacement=pd.DataFrame(records).reindex(columns=header).to_csv(index=False,header=False,lineterminator='\r\n' if lines[0].endswith('\r\n') else '\n')
        first=next(i for i,line in enumerate(lines) if line.startswith('J-script-10,'))
        kept=[line for line in lines if not line.startswith('J-script-10,')]
        (out/'year-band-statistics.csv').write_text(''.join(kept[:first])+replacement+''.join(kept[first:]),encoding='utf-8-sig',newline='')
    action_table.to_csv(out/'reused-action-results.csv',index=False,encoding='utf-8-sig');grouped.to_csv(out/'reused-action-year-band.csv',index=False,encoding='utf-8-sig')
    publication=datetime.now(TZ).isoformat()
    provenance=dict(available_at=publication,source_available_at=source_ready.isoformat(),source_cutoff=source['source_cutoff'],
        fixed_J10_candidates=11298,changed_observation_rows=changed_n,changed_fields=changed_counts,
        exit4321_consumed_field_changes=counts4321,scope='fixed-key J10 fields and accepted mechanical actions only; other19 and original definitions reused')
    score.setdefault('initial_available_at',score['available_at']);score['available_at']=publication
    score['published_input_refresh']=provenance;score['sources']['floor_events']=dict(path=str(floor/'events.parquet'),sha256=event_sha,bytes=len(event_body),available_at=source_ready.isoformat())
    score['sources']['mechanical_actions']=dict(path=str(account),summary_sha256=account_sha,trades_sha256=sha256((account/'trades.json').read_bytes()).hexdigest(),
        orders_sha256=sha256((account/'orders.json').read_bytes()).hexdigest(),scope='accepted account; not J templates',totals=clean(action_totals))
    selection['available_at']=publication;selection['published_input_refresh']=provenance
    selection['mechanical_action_comparison']=score['sources']['mechanical_actions']
    atomic_json(out/'scorecard.json',score);atomic_json(out/'selection-summary.json',selection)
    rows=(out/'首版成绩.md').read_text('utf8').splitlines()
    a3,a10=action_totals['J-script-03'],action_totals['J-script-10'];s=new_score['closed_floor_success'];fb=new_score['matured_t1_price_feedback']
    for i,line in enumerate(rows):
        if line.startswith('| J-script-10 '):rows[i]=f"| J-script-10 {new_score['name']} | {new_score['status']} | 11298/{new_score['observed_outcomes']}/{new_score['missing_outcomes']} | 未触地{new_score['branch_counts'].get('当日未触地',0)}；闭合地板成功{s['success']}/{s['events']}={s['rate']:.2%}；完整但无闭合事件{new_score['branch_counts'].get('完整原生未出现闭合地板',0)}；缺可判结果{new_score['missing_outcomes']} | {new_score['missing_full_premise']} |"
        elif line.startswith('reused-action-results.csv'):rows[i]=f"reused-action-results.csv改用已验收{account.name}实际账：2021—2023固定p00机械低吸{a3['positions']}笔、净{a3['net_realized_pnl']:,.2f}元；地板套利{a10['positions']}笔、净{a10['net_realized_pnl']:,.2f}元。它们含不同财务/量能/核心前提，不是J03/J10模板的真实效果，不贴到价格代理上。旧版本留在{archive.name}。"
        elif line.startswith('反核连续两地板代理另有'):rows[i]=f"反核固定两地板代理现有{new_score['price_cross_observations']}次后续固定参考价穿越、{fb['n']}个成熟次日收盘价格反馈，均值{fb['mean']:.2%}；仍不是已实现净利。机械动作对照分别是26笔低吸和5笔地板套利，前提与30个首分歧片段和11298个两地板候选不同，不将机械净额归为模板效果。"
    rows+=['',f"本次已发布来源消费：只更新固定J10的{changed_n}行。4321退出增量对八个消费字段变化均为0；这些相关变化来自此前尚未消费的入场来源增量。原源事件81828、J10候选11298保持，其他19模板逐项值及所有操作定义不变。来源最早可读{source_ready.isoformat()}，本次统计在{publication}后发布；实际读取取available_at与文件钟较晚值，可用read_selection(as_of)检查。无分钟重扫、采集、模型、账户、搜索或考试。",'']
    (out/'首版成绩.md').write_text('\n'.join(rows),encoding='utf8')
    for name,digest in protected.items():assert sha256((out/name).read_bytes()).hexdigest()==digest
    old_templates=json.loads((archive/'scorecard.json').read_text('utf8'))['templates']
    assert [r for r in old_templates if r['template_id']!='J-script-10']==[r for r in score['templates'] if r['template_id']!='J-script-10']
    result=dict(formed_at=publication,event_sha256=event_sha,account_summary_sha256=account_sha,archive=str(archive),old_file_sha256=identities,
        before4321_sha256=sha256(before4321_path.read_bytes()).hexdigest(),**provenance,old_J10=old_score,new_J10=new_score,
        mechanical_action_totals=clean(action_totals),new_band_lookups=lookups,other19_template_values_unchanged=True,
        other_observation_rows_unchanged=True,definitions_and_snapshot_unchanged=protected,minute_scans=0,new_accounts=0,models=0,parameter_searches=0,exams=0)
    atomic_json(update_path,result);return result


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--refresh-published-sources',action='store_true');args=parser.parse_args()
    result=refresh_published_sources() if args.refresh_published_sources else run()
    keys=('changed_observation_rows','changed_fields','mechanical_action_totals','archive') if args.refresh_published_sources else ('template_count','first_day','through','market_sessions','tag_days_missing','tag_source_days','unknown_source_denominators')
    print(json.dumps({k:result[k] for k in keys},ensure_ascii=False),flush=True)
