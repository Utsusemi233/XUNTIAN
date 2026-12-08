"""Causal compact inputs and ID/price restoration for the isolated v31 exam."""
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import json
import random
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent;WORK=HERE.parents[1]
sys.path[:0]=[str(WORK),str(HERE)]
from trader import screenplay,conditions
from trader.blind import history_mode
from training_account import EXCLUDED,iso
from model_exam_support import compact
from template_history import load_packets,ACTIVE,GAPS
from kpl_exam import PAIRS

SYSTEM='''你是巡天模拟股票交易员。仅用输入的当时事实写下一交易日剧本。匿名回放不猜日期或真实代码，不借历史记忆补未来。来源缺项照常推演，事实与资金身份猜测分开。先外围、指数/量能、反馈、题材核心，再选股。两边理由各至少2条，不以空仓为默认答案。买点决定卖点；不设固定亏损线和回撤暂停。仓位试错单股5%；剧本已匹配且已有持仓盈利可加至15%；主升核心连续两次与两个交易日剧本验证才可到30%。同题材60%，总100%，五日日均成交额2%容量，T+1，真实限价后续越过一分钱、封死不成交，费用另加0.1%滑点。加仓写validation.basis和是哪一级。只选输入个股。
输出JSON：story:[{fact,inference}]1–5条，bullish:[理由,理由]，bearish:[理由,理由]，stance，scenarios（2–3个大盘/题材分支，概率合计100），holding_branches逐仓，unmatched:{plan,buy_when}，revision_reason。
每个scenario:{id,probability,premise,recognition,invalidations,actions}。recognition/invalidations是[{at:"09:30",until:"15:00",symbol:"输入代码",conditions:[{field,op,value}]}]；认法全中，失效任一中撤销；分支认法互斥以免同时中。至少一个认法和失效。可观察field仅price/open/high/low/previous_close/gap_pct/volume_shares/amount_yuan；op gte/lte/gt/lt/eq。价格用输入单位，涨幅小数。不要用题材状态或未知资金身份作盘中认法。
每分支actions挂3–5只不同候选，沿现有预案格式写12列数组：[symbol,sleeve,"buy"或"add",entry_type,target_weight,theme_id,start,end,limit_price,when,reason,exit_plan]。sleeve仅short/medium/trial，when为条件数组，reason兼作加仓验证依据。entry_type仅尾盘买/低吸套利、分歧低吸、主升趋势、打板/接力、中线好价格。新股目标只能0.05，已有股加仓只能0.15或0.30；持仓应对写对象{symbol,sleeve,action,target_weight,reason,execution:{type:"limit",start,end,limit_price,when:[],basis}}，可sell/reduce/hold。目标是总仓位，不是增量。挂计划不代表成交。
holding_branches每仓{symbol,sleeve,expected,better,worse}，三种各{recognition,actions}，等待用actions:[]，退出target_weight:0，需具体可计算的盘面认法和限价；不要只写自由文字卖法。卖法与原买型对应。unmatched写对不上号何时重新看、出现什么就买。有昨日对账时另写yesterday_review:{actual_scenario,recognition_verdict,basis,execution_verdict}；区分条件认法成立与故事判断成败，盈亏和未执行机会以输入账目为准。所有解释简明。'''


def scalar(value):return float(value) if np.isfinite(value) else None


class HistoricalInput:
    def __init__(self,b,cutoff):
        self.b=b;self.names={s:j for j,s in enumerate(b['symbols'])};self.topics={s:k for k,s in enumerate(b['topics'])}
        self.packets,_=load_packets(cutoff,b['days'][-1]);self.latest={};self.seen=-1
        self.feedback=pd.read_parquet(HERE/'style_feedback/by_day.parquet').set_index('day')
        bars=pd.read_parquet(WORK/'tournament/midline19/bars.parquet')
        self.index=bars.loc[bars.symbol.eq('SH000300')].sort_values('day').set_index('day')
        self.aliases={};self.topic_aliases={}
        self.fits=json.loads((HERE/'daily_exam_v2/board-classes-v2/rolling/fits.json').read_text('utf8'))

    def selected(self,day):
        match=next(f for f in self.fits if f['test_start']<=day<=f['test_end'])
        p=match['selected'];return PAIRS.index((p['startup_confirmation'],p['retreat_share_drop']))

    def build(self,s,state,nextday,review=None):
        b=self.b;D=b['data'];day=b['days'][s];pair=self.selected(nextday)
        for t in range(self.seen+1,s+1):
            for code,row in self.packets.get(b['days'][t],{}).get('rows',{}).items():
                symbol=('SH' if code.startswith(('5','6','9')) else 'BJ' if code.startswith(('4','8')) else 'SZ')+code
                if symbol in self.names:self.latest[symbol]=(t,row['tags'])
        self.seen=max(self.seen,s)
        membership={}
        for symbol,(seen,tags) in self.latest.items():
            if seen<s-2 or symbol in EXCLUDED:continue
            j=self.names[symbol]
            if not np.isfinite(D['close'][s,j]) or D['close'][s,j]<=0 or D['amount'][s,j]<=0:continue
            for tag in tags:
                if tag in self.topics:membership.setdefault(tag,[]).append(symbol)
        ranked=sorted(membership,key=lambda tag:(int(b['short_theme_rank'][s,self.topics[tag]]),tag))
        groups=[];stock_theme={}
        for tag in ranked:
            k=self.topics[tag]
            if b['short_theme_rank'][s,k]>=32767:continue
            leader=int(b['short_theme_leader'][s,k])
            selected=sorted(set(membership[tag]),key=lambda symbol:(self.names[symbol]!=leader,
                -int(b['height'][s,self.names[symbol]]),-float(D['amount'][s,self.names[symbol]])))
            selected=[symbol for symbol in selected if symbol not in stock_theme][:4]
            if not selected:continue
            groups.append(dict(theme=tag,state={0:'观察',1:'启动',2:'主升',3:'分歧',4:'退潮'}[int(b['revision_state'][pair,s,k])],
                rank=int(b['short_theme_rank'][s,k]),core=b['symbols'][leader] if leader>=0 else None,front=selected))
            stock_theme.update({symbol:tag for symbol in selected})
            if len(groups)==3:break
        if len(stock_theme)<3:
            valid=[j for j,symbol in enumerate(b['symbols']) if symbol not in EXCLUDED and symbol not in stock_theme
                and symbol.startswith(('SH','SZ')) and D['close'][s,j]>0 and D['close'][s-1,j]>0 and D['amount'][s,j]>0]
            fallback=sorted(valid,key=lambda j:-float(D['close'][s,j]/D['close'][s-1,j]-1))[:max(3-len(stock_theme),4)]
            front=[b['symbols'][j] for j in fallback]
            groups.append(dict(theme='缺题材标签的价格观察',state='缺',rank=None,core=None,front=front))
            stock_theme.update({symbol:'缺题材标签的价格观察' for symbol in front})
        held={l['symbol'] for l in state['lots']};assets=set(stock_theme)|held
        for symbol in sorted(assets):
            if symbol not in self.aliases:self.aliases[symbol]=f'ASSET_{len(self.aliases)+1:04d}'
        for tag in sorted(set(stock_theme.values())|{l['origin'].get('theme_id','未知') for l in state['lots']}):
            if tag not in self.topic_aliases:self.topic_aliases[tag]=f'THEME_{len(self.topic_aliases)+1:04d}'
        blind=history_mode(nextday)=='blind';ids={a:self.aliases[a] if blind else a for a in assets}
        themes={tag:self.topic_aliases[tag] if blind else tag for tag in self.topic_aliases}
        scales={}
        for asset in assets:
            j=self.names[asset];anchor=D['close'][s,j]/D['factor'][s,j]
            if not np.isfinite(anchor) or anchor<=0:anchor=state.get('marks',{}).get(asset,{}).get('price')
            if not anchor or not np.isfinite(anchor):raise ValueError('Missing held historical price anchor')
            scales[asset]=float(100/anchor) if blind else 1.
        nav=state['cash']+sum(l['quantity']*state['marks'].get(l['symbol'],{}).get('price',0) for l in state['lots'])+sum(c['amount'] for c in state['claims'].values())
        front=[]
        for symbol in sorted(stock_theme):
            j=self.names[symbol];scale=scales[symbol];raw=D['close'][s,j]/D['factor'][s,j]
            cap=np.mean(D['amount'][s-4:s+1,j])*.02/nav if s>=4 and np.isfinite(D['amount'][s-4:s+1,j]).all() else None
            front.append(dict(symbol=ids[symbol],theme=themes[stock_theme[symbol]],close=round(raw*scale,5),
                high=round(D['high'][s,j]/D['factor'][s,j]*scale,5),low=round(D['low'][s,j]/D['factor'][s,j]*scale,5),
                ma5=scalar(b['ma5'][s,j]/D['factor'][s,j]*scale),ma10=scalar(b['ma10'][s,j]/D['factor'][s,j]*scale),
                height=int(b['height'][s,j]),capacity_weight=scalar(cap) if cap is not None else None,
                recent_close=[round(float(D['close'][t,j]/D['factor'][s,j]*scale),4) if D['close'][t,j]>0 else None for t in range(s-4,s+1)]))
        positions=[]
        for symbol in sorted(held):
            lots=[l for l in state['lots'] if l['symbol']==symbol];q=sum(l['quantity'] for l in lots)
            cost=sum(l['cost'] for l in lots);mark=state['marks'][symbol]['price']
            positions.append(dict(symbol=ids[symbol],sleeve=lots[0]['sleeve'],weight=q*mark/nav,
                average_cost=cost/q*scales[symbol],mark=mark*scales[symbol],profit_price=mark/(cost/q)-1,
                mark_is_current=state['marks'][symbol].get('known_at','')[:10]==day,
                entry_type=lots[0]['origin'].get('entry_type'),exit_plan=lots[0]['origin'].get('exit_plan'),
                theme=themes.get(lots[0]['origin'].get('theme_id'),'缺'),sellable_weight=sum(l['quantity'] for l in lots if l.get('available_day',l['buy_day'])<=nextday and l['buy_day']<nextday)*mark/nav))
        selected_feedback={}
        if day in self.feedback.index:
            r=self.feedback.loc[day]
            fields=['first_board_count','limit_down_count','broken_board_rate','floor_rebound_success_rate','yesterday_limit_premium',
                'multiboard_promotion_rate','first_board_next_premium','strong_ma5_next_return','tail_next_high_amplitude','floor_rebound_t1_price_return']
            selected_feedback={k:scalar(r[k]) for k in fields if k in r}
        index=self.index.loc[self.index.index<=day].tail(20)
        basis=index['close_adj'] if 'close_adj' in index and index.close_adj.notna().all() else index['close']
        idx=[round(float(v/basis.iloc[-1]*100),4) for v in basis] if len(basis) else []
        market=dict(hs300_relative_closes=idx,turnover_ratio60=scalar(b['volume_ratio'][s]),
            native_theme_strength='缺；下列为历史标签成交额排名代理')
        floors=[]
        for t in (s-1,s):
            floors.append((D['lower'][t]>0)&(D['close'][t]>0)&(np.abs(D['close'][t]-D['lower'][t])<=D['factor'][t]*.0051))
        cards=[dict(id='J-script-03',name='分歧到二分',partial_premise_observed=any(g['state']=='分歧' for g in groups),
                price_proxy=ACTIVE[3],remaining_premise=GAPS[3]),
            dict(id='J-script-10',name='连续地板后的反核',partial_premise_observed=bool((floors[0]&floors[1]).any()),
                price_proxy=ACTIVE[10],remaining_premise=GAPS[10]),
            dict(id='J-script-20',name='先手高开兑现与低吸',partial_premise_observed=bool(held),
                price_proxy=ACTIVE[20],remaining_premise=GAPS[20])]
        for g in groups:
            g['theme']=themes[g['theme']];g['core']=ids.get(g['core']);g['front']=[ids[a] for a in g['front']]
        payload={'今日事实':dict(day=None if blind else day,stock_count=int((D['amount'][s]>0).sum()),
            up_count=int(((D['close'][s]>D['close'][s-1])&(D['amount'][s]>0)).sum())),
            '隔夜外围':'纳指、费半、KOSPI当时可得源缺；不补未来', '指数量能护盘银行':market,
            '打法反馈':dict(values=selected_feedback,scope='已成熟收盘价格代理；冲高幅度是机会，不是实现净利'),
            '前三题材':dict(groups=groups,front=front), '持仓成本':dict(cash_weight=state['cash']/nav,positions=positions),
            '昨日剧本对账':review or {}, 'J当日市场观':'独立答卷，J原话留作评分时同日对照',
            '守则v2':'按系统约定执行；买点决定卖点，先小仓、有正反馈再加，指标破坏按自己的剧本处理。',
            '形成法一页版':'先讲故事，区分事实推测；先外围→指数量能→已成熟打法反馈→题材核心；多空各两条；写前提、认法、动作、仓位、失效；逐仓三分支；未匹配写出现什么就买。',
            '条件模板':dict(candidates=cards,scope='沿既有三类部分价格代理挑条件候选；完整J前提缺项不自动定真；再按输入事实自主写明天剧本。')}
        if len((SYSTEM+compact(payload)).encode('utf8'))>15000:
            for row in front:row.pop('recent_close',None)
        if len((SYSTEM+compact(payload)).encode('utf8'))>15000 and not getattr(self,'automatic_trim',False):raise ValueError('Nightly payload exceeds 15KB; retain all holdings and reduce optional facts')
        key=dict(assets={v:k for k,v in ids.items()},themes={v:k for k,v in themes.items()},scales=scales,day=day,next_day=nextday,
            candidate_symbols=list(stock_theme),source_mode='blind' if blind else 'direct_with_contamination_uncertainty',pair=pair,
            alias_assets=deepcopy(self.aliases),alias_themes=deepcopy(self.topic_aliases))
        return payload,key


PRICE_FIELDS={'price','open','high','low','previous_close'}
from trader.recognition import FIELDS as RECOGNITION_FIELDS,PRICE_FIELDS as REFERENCE_PRICES
PRICE_FIELDS|=REFERENCE_PRICES


def restore_and_validate(body,key,state,at,*,candidate_types=True,allow_uncompiled=False,story_limit=5,partial_conditions=False,require_reasons=True):
    body=deepcopy(body);allowed=set(key['assets'].values());candidate=set(key['candidate_symbols'])
    if not isinstance(body.get('story'),list) or not body['story'] or story_limit is not None and len(body['story'])>story_limit or any(not isinstance(r,dict) or not r.get('fact') or 'inference' not in r for r in body['story']):raise ValueError('Story fact/inference required')
    if require_reasons and any(len(body.get(k,[]))<2 for k in ('bullish','bearish')):raise ValueError('Two bullish/bearish reasons required')
    if not body.get('stance') or not body.get('revision_reason') or not body.get('unmatched',{}).get('plan') or not body['unmatched'].get('buy_when'):raise ValueError('Missing stance/unmatched/revision reason')
    scenarios=body.get('scenarios',[])
    if not 2<=len(scenarios)<=3 or len({b['id'] for b in scenarios})!=len(scenarios) or abs(sum(b['probability'] for b in scenarios)-100)>1e-8:raise ValueError('Need 2–3 scenarios, unique IDs, probability sum100')
    actual_sleeves={symbol:{l['sleeve'] for l in state['lots'] if l['symbol']==symbol} for symbol in {l['symbol'] for l in state['lots']}}
    for h in body.get('holding_branches',[]):
        h['symbol']=key['assets'].get(h['symbol'],h['symbol'])
        existing=actual_sleeves.get(h['symbol'],set())
        if len(existing)==1:h['sleeve']=next(iter(existing))
    held={(l['symbol'],l['sleeve']) for l in state['lots']}
    if {(p['symbol'],p['sleeve']) for p in body.get('holding_branches',[])}!=held:raise ValueError('Holding branches must cover every actual holding')
    for b in screenplay.branches(body):
        is_holding='holding' in b
        if b.get('uncompiled'):
            if not allow_uncompiled or b.get('actions') or not b.get('uncompiled_reason'):raise ValueError('Uncompiled branch needs an explicit reason and no executable actions')
            continue
        if not b.get('recognition') or not is_holding and (not b.get('invalidations') and not partial_conditions or not b.get('premise')):raise ValueError('Missing branch premise/recognition/invalidation')
        for clauses in ('recognition','invalidations'):
            for c in b.get(clauses,[]):
                for member in screenplay.clause_members([c]):
                    member['symbol']=key['assets'].get(member['symbol'],member['symbol']);symbol=member['symbol']
                    extra={'SH000300','SZ399006','$market'}|({symbol} if symbol.startswith('$theme:') else set()) if partial_conditions else set()
                    if symbol not in allowed|extra:raise ValueError('Clause asset outside causal input')
                    for p in member.get('conditions',[]):
                        conditions.predicate(p)
                        if p['field'] not in {'price','open','high','low','previous_close','gap_pct','volume_shares','amount_yuan'}|({'open_gap_pct','high_gap_pct','low_gap_pct','at_limit_up','at_limit_down','limit_up_count','limit_down_count','ma5','ma10','upper_limit','lower_limit','touched_limit_up','theme_limit_up_count'}|RECOGNITION_FIELDS if partial_conditions else set()):raise ValueError('Non-observable recognition field')
                        if p['field'] in PRICE_FIELDS and 'value' in p:p['value']=round(float(p['value'])/float(key['scales'].get(symbol,1)),2)
            screenplay._clauses(b.get(clauses,[]),allowed,required=clauses=='recognition')
        actions=b.get('actions')
        if not isinstance(actions,list):raise ValueError('Branch action list required')
        for i,a in enumerate(actions):
            if isinstance(a,list):
                if len(a)==11 and conditions.numeric(a[3]):a=[*a[:3],None,*a[3:]]
                if len(a)!=12:raise ValueError('Candidate action needs exactly12 columns')
                symbol,sleeve,act,entry,weight,theme,start,end,limit,when,reason,exit_plan=a
                a=dict(symbol=symbol,sleeve=sleeve,action=act,entry_type=entry,target_weight=weight,theme_id=theme,reason=reason,exit_plan=exit_plan,
                    validation=dict(basis=reason),execution=dict(type='limit',start=start,end=end,limit_price=limit,when=when,basis=reason))
            if a.get('action')=='做T':
                from trader.t_orders import normalize as normalize_t,install
                if not partial_conditions or set(a)-{'symbol','sleeve','action','sequence','quantity','execution','reason'}:raise ValueError('Unsupported T action fields')
                a['symbol']=key['assets'].get(a['symbol'],a['symbol']);symbol=a['symbol']
                existing=actual_sleeves.get(symbol,set())
                if len(existing)==1:a['sleeve']=next(iter(existing))
                if symbol not in allowed or (symbol,a['sleeve']) not in held or key['scales'][symbol]!=1:raise ValueError('T requires named existing inventory')
                a=normalize_t(a);install(deepcopy(state),'validate-T',at,key['next_day'],a)
                actions[i]=a;continue
            if set(a)-({'symbol','sleeve','action','entry_type','target_weight','theme_id','reason','exit_plan','validation','execution'}|({'manual_reference','default_completion','deviation_reason','source_refs'} if partial_conditions else set())):raise ValueError('Action includes local execution-state fields')
            a['symbol']=key['assets'].get(a['symbol'],a['symbol']);symbol=a['symbol']
            existing=actual_sleeves.get(symbol,set())
            if len(existing)==1:a['sleeve']=next(iter(existing))
            if symbol not in allowed or a['action'] not in ('buy','add','sell','reduce','hold') or a['sleeve'] not in ('short','medium','trial','core'):raise ValueError('Unsupported action')
            prior=next((l['origin'] for l in state['lots'] if l['symbol']==symbol and l['sleeve']==a['sleeve']),None)
            if prior:
                for field in ('entry_type','exit_plan'):
                    if not a.get(field) and prior.get(field):a[field]=prior[field]
            bold=body.get('risk_policy',{}).get('version')=='v31-supp9'
            maximum=(.40 if bold else .30) if a['action'] in ('buy','add') else 1.
            if not conditions.numeric(a.get('target_weight')) or not 0<=a['target_weight']<=maximum:raise ValueError('Weight exceeds allowed action range')
            if a['action']=='sell' and a['target_weight']!=0:raise ValueError('Sell target must be zero')
            if a['action'] in ('buy','add'):
                if a.get('entry_type')=='低吸套利':a['entry_type']='尾盘买/低吸套利'
                if partial_conditions and a.get('entry_type') in ('打板','接力'):a['entry_type']='打板/接力'
                if partial_conditions and a.get('entry_type') in ('尾盘买','尾盘低吸'):a['entry_type']='尾盘买/低吸套利'
                existing={l['sleeve'] for l in state['lots'] if l['symbol']==symbol}
                if existing and a['sleeve'] not in existing:raise ValueError('Add must retain the existing holding sleeve')
                if symbol not in candidate and symbol not in {l['symbol'] for l in state['lots']}:raise ValueError('New buy not in visible front pool')
                if a.get('entry_type') not in conditions.ENTRY_TYPES or not a.get('exit_plan') or not a.get('reason'):raise ValueError('Buy type, sell plan and reason required')
                defaulted=body.get('default_completion',{}).get('policy')=='v31-supp8'
                if not bold and a['target_weight'] not in (.05,.15,.30) and not (defaulted and 0<a['target_weight']<=(.30 if prior else .05)):raise ValueError('Buy target must be an approved stage')
                if bold and a['action'] in ('buy','add') and not 0<a['target_weight']<=.40:raise ValueError('胆大版须按10/20/30–40%阶段及上限削减')
                if not bold and symbol not in {l['symbol'] for l in state['lots']} and a['target_weight']!=.05 and not (defaulted and 0<a['target_weight']<=.05):raise ValueError('New holding must start5%')
                space=a.get('validation',{}).get('space')
                a['validation']=dict(basis=a.get('validation',{}).get('basis') or a['reason'],known_at=at,**(dict(space=deepcopy(space)) if isinstance(space,dict) else {}))
            a['theme_id']=key['themes'].get(a.get('theme_id'),a.get('theme_id')) or next((l['origin'].get('theme_id') for l in state['lots'] if l['symbol']==symbol),'缺题材标签的价格观察')
            a.setdefault('reason','持仓按剧本应对');a.setdefault('references',[]);a.setdefault('source_refs',[])
            if a['action']=='hold':a['execution']=dict(type='market',start='09:15',end='15:00',when=[])
            ex=a.get('execution',{})
            if a['action']!='hold' and (ex.get('type')!='limit' or not ex.get('limit_price') and not ex.get('limit_price_ref')):raise ValueError('Explicit dated limit required')
            if ex.get('limit_price'):ex['limit_price']=round(float(ex['limit_price'])/float(key['scales'][symbol]),2)
            for field in ('when','valid_when','void_when'):
                for row in ex.get(field,[]):
                    wrapped=isinstance(row,dict) and ('conditions' in row or 'members' in row or 'any_of' in row)
                    for member in screenplay.clause_members([row]) if wrapped else [dict(symbol=symbol,conditions=[row])]:
                        own=key['assets'].get(member.get('symbol'),member.get('symbol'))
                        if wrapped:
                            member['symbol']=own
                            if own not in allowed|{'SH000300','SZ399006','$market'} and not own.startswith('$theme:'):raise ValueError('Order condition asset outside causal input')
                        for p in member.get('conditions',[]):
                            if p['field'] in PRICE_FIELDS and 'value' in p:p['value']=round(float(p['value'])/float(key['scales'].get(own,1)),2)
            a=conditions.normalize(a);actions[i]=a
        if not is_holding:
            if not candidate_types and isinstance(b.get('candidates'),list):
                b['candidates']=[key['assets'].get(a,a) for a in b['candidates']]
                if any(a not in allowed for a in b['candidates']):raise ValueError('Observed candidate outside input')
                candidates=set(b['candidates'])
            else:candidates={a['symbol'] for a in actions if not candidate_types or a.get('entry_type') in conditions.ENTRY_TYPES and a.get('exit_plan')}
            if body.get('default_completion',{}).get('policy')=='v31-supp8':
                if not b.get('default_no_buy') and not 1<=len(candidates)<=25:raise ValueError('默认补齐分支须有原输入候选')
            elif not 3<=len(candidates)<=5:raise ValueError('Each scenario needs3–5 stocks with buy type and sell plan')
            b['candidate_cards']=deepcopy(actions)
        # Hold is an instruction to leave inventory unchanged, not a competing
        # executable target against the stock's more specific add/sell branch.
        actions[:]=[a for a in actions if a['action']!='hold']
        for i,a in enumerate(actions):
            for prior in actions[:i]:
                if (a['symbol'],a['sleeve'])!=(prior['symbol'],prior['sleeve']):continue
                if '做T' in (a['action'],prior['action']):raise ValueError('T cannot share a branch target with another action')
                disjoint=prior['execution']['end']<=a['execution']['start'] or a['execution']['end']<=prior['execution']['start']
                if not partial_conditions or not disjoint or a['action'] not in ('buy','add') or prior['action'] not in ('buy','add') or a['target_weight']!=prior['target_weight']:raise ValueError('Duplicate branch targets require disjoint windows and identical buy target')
    if not partial_conditions and not state['lots'] and not any(a['action'] in ('buy','add') for b in scenarios for a in b['actions']) and not (allow_uncompiled and any(b.get('uncompiled') for b in scenarios)):
        raise ValueError('Empty account needs a conditional opportunity instead of all-branch default cash')
    return body
