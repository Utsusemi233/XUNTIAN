"""Only information visible at the decision cutoff enters a trader prompt."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime
import gzip
import json
import math
from pathlib import Path
import re
import sqlite3

import pandas as pd

from scoreboard import _instant, _forecast, _metrics
from tournament import ROOT, DB, TZ, _calendar
from .data.context import build as public_source_context
from . import policy29

HERE=Path(__file__).resolve().parent
OBS=ROOT.parent/'private/research/market-patterns-20261105/forward/observations'
ETFS={'SH510300':'沪深300ETF','SH515080':'中证红利ETF'}
# Explicitly stopped stocks from the Owner's instruction, including both Hisense listings.
EXCLUDED={'SZ000333','SZ000921','SH600060','SH600336','SH600261'}
ENV_KEYS=('breadth','up_count','down_count','max_height','broken_limit_rate',
          'above_ma20_ratio','yesterday_limit_mean_return','yesterday_promotion_rate',
          'turnover_change_5d','hs300_vs_ma20','chinext_vs_ma20','star50_vs_ma20',
          'industry_top3')
EXTERNAL_KEYS=('cn10y_pct','usdcny_fix','dr007_pct','hs300_etf_510300_nav_yi',
               'hs300_equity_bond_spread_pp','vix_close','sp500_return','shsz_margin_change',
               'if_front_basis','im_front_basis','ust10y_pct','brent_close','cn_us_10y_spread_pp')


def read_db(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)


def observed_packet(day,cutoff,folder=OBS):
    for path in sorted(Path(folder).glob(day+'T*.json.gz'),reverse=True):
        with gzip.open(path,'rt',encoding='utf-8') as stream:packet=json.load(stream)
        if packet['day']==day and packet.get('session') and _instant(packet['observed_at'])<=cutoff:
            return packet
    raise ValueError('缺少截止时点内的真实收盘包：'+day)


def recent_scores(db,cutoff,calendar):
    end=bisect_right(calendar,cutoff.date().isoformat())
    if not end:return []
    first=calendar[max(0,end-40)]
    query="""SELECT q.mode,q.family,q.template,q.day,q.created_at,q.resolve_date,q.resolved_at,q.outcome,
        f.forecaster_id,f.prob,f.made_at,b.prob,b.made_at
        FROM questions q JOIN forecasts f USING(mode,qid)
        JOIN forecasts b ON b.mode=q.mode AND b.qid=q.qid AND b.forecaster_id='baseline'
        WHERE q.mode IN ('replay','forward') AND q.status='resolved' AND q.resolve_date BETWEEN ? AND ?"""
    groups=defaultdict(list)
    modes=defaultdict(set)
    for mode,family,template,day,created,due,settled,y,name,p,made,base,base_at in db.execute(
            query,(first,cutoff.date().isoformat())):
        if mode=='replay' and name!='baseline' and not name.startswith(('rule-','ml-')):continue
        at=_instant(settled);created=_instant(created)
        pos=bisect_right(calendar,day)
        if at is None or created is None or not created<at<cutoff or y not in (0,1) or pos==len(calendar):continue
        deadline=_instant(calendar[pos]+'T09:15:00+08:00')
        p,error=_forecast(p,made,deadline,at,cutoff)
        base,base_error=_forecast(base,base_at,deadline,at,cutoff)
        if error or base_error:continue
        key=(family,template,name)
        groups[key].append((due,(p-y)**2,(base-y)**2,p,y));modes[key].add(mode)
    result=[]
    for (family,template,name),pairs in sorted(groups.items()):
        value=_metrics(pairs)
        result.append(dict(family=family,template=template,forecaster_id=name,
            **{k:value[k] for k in ('n','skill','skill_ci95','brier','ece','calibrated')},
            sample_modes=sorted(modes[family,template,name])))
    return result


def today_questions(db,day,cutoff):
    """No forecast notes or free-form source text: those can contain private group quotes."""
    query="""SELECT q.qid,q.family,q.template,q.subject,q.horizon_days,q.base_rate,q.created_at,
        f.forecaster_id,f.prob,f.made_at
        FROM questions q JOIN forecasts f USING(mode,qid)
        WHERE q.mode='forward' AND q.day=? ORDER BY q.qid,f.forecaster_id"""
    questions={}
    for qid,family,template,subject,horizon,base,created,name,p,made in db.execute(query,(day,)):
        created,made=_instant(created),_instant(made)
        if created is None or made is None or not created<=made<=cutoff:continue
        if not isinstance(p,(int,float)) or not math.isfinite(p) or not 0<=p<=1:continue
        q=questions.setdefault(qid,dict(qid=qid,family=family,template=template,subject=subject,
            horizon_days=horizon,baseline=base,probabilities={}))
        q['probabilities'][name]=float(p)
    return list(questions.values())


def environment(day,cutoff):
    from env_features import read_env_features
    path=ROOT/'env_features.parquet'
    if not path.exists():return {}
    f=read_env_features(path);f=f.loc[f.date.eq(day)]
    if len(f)!=1:return {}
    row=f.iloc[0]
    seen=_instant(row.get('source_observed_at'))
    if seen is None or seen>cutoff:return {}
    out={}
    for key in ENV_KEYS+EXTERNAL_KEYS:
        value=row.get(key)
        if value is None or pd.isna(value):continue
        # External series carry their own visibility fields when present.
        if key in EXTERNAL_KEYS:
            available=_instant(row.get(key+'__available_at'))
            if available is None or available>cutoff:continue
        out[key]=value.item() if hasattr(value,'item') else value
    return out


def _material_keys(row):
    # The first saved decision omitted derivative IDs/clocks. Its exact saved
    # content still identifies already-used J material without a new ledger.
    keys={('content',row.get('speaker'),row.get('published_at'),row.get('url'),
           row.get('summary',''),json.dumps(row.get('metrics',[]),ensure_ascii=False,sort_keys=True))}
    if row.get('id'):keys.add(('id',row.get('speaker'),str(row['id'])))
    return keys


def _material_history(day,cutoff,decision_db):
    after=None;used=set()
    if decision_db is None or not Path(decision_db).exists():return after,used
    with closing(read_db(decision_db)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='trader_model_calls'").fetchone():
            return after,used
        for requested,raw,response in db.execute("SELECT requested_at,input_json,response_json FROM trader_model_calls WHERE purpose IN ('daily','daily-v2','daily-v3','daily-v4') AND status='complete' AND day<=?",(day,)):
            saved=json.loads(raw);answer=json.loads(response or '{}')
            completed=_instant(answer.get('made_at') or requested)
            boundary=_instant(saved.get('information_cutoff') or requested)
            if completed is None or boundary is None or completed>cutoff or boundary>cutoff:continue
            after=max(after,boundary) if after else boundary
            materials=saved.get('materials',{})
            for field in ('public_summaries','sanitized_summaries'):
                for row in materials.get(field,[]):used.update(_material_keys(row))
    return after,used


def public_materials(day,cutoff,*,decision_db=None,folder=None):
    after,used=_material_history(day,cutoff,decision_db)
    folder=Path(folder) if folder is not None else HERE/'teacher-signals'
    accepted=[];derived=[];alert=None
    for path in sorted(folder.glob('????-??-??.json')):
        if path.stem>cutoff.astimezone(TZ).date().isoformat() or (after is None and path.stem!=day):continue
        packet=json.loads(path.read_text('utf-8-sig'))
        if packet.get('day')!=path.stem:continue
        public_visible=[]
        for field in ('public_summaries','sanitized_summaries'):
            for r in packet.get(field,[]):
                published=_instant(r.get('published_at'));observed=_instant(r.get('observed_at'));ready=_instant(r.get('available_at'))
                if any(t is None or t>cutoff for t in (published,observed,ready)):continue
                is_public=field=='public_summaries'
                if is_public:
                    if r.get('visibility')!='public' or not str(r.get('url','')).startswith('https://'):continue
                    public_visible.append(r)
                elif (r.get('visibility')!='sanitized_derivative' or r.get('contains_original_material')
                      or r.get('speaker') not in ('J','靳卫萍','会员群汇总')):continue
                # A summary arriving while the preceding model was running was
                # absent from that input too: use its input cutoff, not completion.
                if after is not None and max(published,observed,ready)<=after:continue
                keys=_material_keys(r)
                if keys & used:continue
                used.update(keys)
                item={k:r[k] for k in ('id','speaker','published_at','observed_at','available_at') if k in r}
                item.update(summary=r.get('summary',''),source_day=published.astimezone(TZ).date().isoformat(),
                            newly_received=True)
                if is_public:
                    item.update(url=r['url'],visibility='public');accepted.append(item)
                else:
                    # Keep source identities, attachments and local evidence private.
                    metrics=[]
                    for metric in r.get('metrics',[]):
                        value=metric.get('value')
                        if value is not None and (type(value) not in (int,float) or not math.isfinite(value)):continue
                        metrics.append(dict(name=metric['name'],value=value,unit=metric.get('unit')))
                    item.update(metrics=metrics,visibility='sanitized_derivative');derived.append(item)
        # This scalar has only packet-level clocks; do not backdate it or turn
        # a carried older Li opinion into the current day's risk indicator.
        packet_times=[_instant(packet.get(k)) for k in ('available_at','source_cutoff')]
        if (packet.get('day')==day and all(t is not None and t<=cutoff for t in packet_times)
                and len(public_visible)==len(packet.get('public_summaries',[]))
                and any(r['speaker']=='李大霄' and r['source_day']==day for r in accepted)):
            alert=packet.get('li_alert')
    return dict(public_summaries=accepted,sanitized_summaries=derived,li_alert=alert,
        new_since=after.isoformat() if after else None,
        usage='本次首次供交易员读取的材料；跨日、晚到及历史资料须按source_day标原话日期，不称今日新观点。群学习可用这些新收材料，今日J判断仅用原话日期为信号日的条目。',
        missing=[s for s in ('J','靳卫萍','李大霄') if not any(r['speaker']==s for r in accepted+derived)],
        private_material_policy='会员原件、图片、文件及逐字全文只留本地；仅发送本地脱敏摘要和指标数值，不含成员身份或联系方式。')


def decision_support(day,cutoff,*,excluded=None):
    """Join the existing producer outputs without inventing historical cards."""
    result=dict(environment_cell=None,environment_report='缺当日环境格。',candidates=[],
        active_cards=[],short_ready=False,missing=[])
    path=HERE/'env/labels.parquet'
    if path.exists():
        frame=pd.read_parquet(path);frame=frame.loc[frame.day.eq(day)]
        if len(frame)==1:
            r=frame.iloc[0];at=_instant(r.get('source_observed_at'))
            if at is not None and at<=cutoff:
                mainline=json.loads(r['mainline_industries']) if isinstance(r['mainline_industries'],str) else r['mainline_industries']
                result.update(environment_cell=r['cell'],environment_report=
                    f"情绪：{r['emotion']}；沪深300在60日线{'上' if bool(r['above_ma60']) else '下'}；"
                    f"主线：{'、'.join(mainline) if mainline else '尚未形成'}。")
                if pd.notna(r.get('regime_id')):
                    result['policy_regime']={k:r.get(k) for k in ('regime_id','regime_name','regime_start_day')}
                    result['environment_report']+='制度期：'+str(r['regime_name'])+'。'
    if result['environment_cell'] is None:result['missing'].append('environment')
    for kind,path in [('cards',HERE/'cards/active.json'),('playbook',HERE/'playbook'/f'candidates-{day}.json')]:
        if not path.exists():result['missing'].append(kind);continue
        packet=json.loads(path.read_text('utf-8-sig'));at=_instant(packet.get('available_at'))
        if at is None or at>cutoff or packet.get('as_of',packet.get('day',day))>day:
            result['missing'].append(kind+'_not_yet_available');continue
        rows=packet.get('cards' if kind=='cards' else 'candidates',[])
        if packet.get('contains_private_jin_material') or any(r.get('contains_private_jin_material') for r in rows):
            raise ValueError('会员原件不能进入Pro；请由本地生产者提供明确分类的脱敏派生摘要')
        if kind=='cards':
            if len(rows)>8:raise ValueError('活动主线卡片超过8张')
            result['active_cards']=[r for r in rows if _instant(r.get('available_at',at.isoformat()))<=cutoff]
        else:
            if packet.get('day')!=day:raise ValueError('候选表不是本次信号日')
            result['candidates']=[r for r in rows if r.get('triggered',True)]
            result['short_ready']=bool(packet.get('exam_ready',False))
            result['index_context']=packet.get('index_context')
            result['missing'].extend(packet.get('missing_inputs',[]))
    from .rule29_context import read as read_rule29
    if excluded is None:
        excluded=EXCLUDED|{s for s,r in policy29.stock_metadata(cutoff).items() if r['industry'] in ('家用电器','家电')}
    packet=read_rule29(day,cutoff,root=HERE/'rule29/output',excluded=excluded)
    result['candidates'].extend(packet['candidates'])
    result['rule29']={k:v for k,v in packet.items() if k!='candidates'}
    result['missing'].extend(packet['missing'])
    return result


def qualify_candidates(support):
    """One eligibility decision is shared by the rule and model consumers."""
    candidates=[];cards=support.get('active_cards',[])
    for original in support.get('candidates',[]):
        c=dict(original);symbol=c['symbol'];sleeve=c['sleeve'];reasons=[]
        c['setup_description']=c.get('setup')
        c['setup']={'rule-j-goodprice':'goodprice','rule-j-capitulation':'capitulation'}.get(c['pattern_id'],c.get('setup'))
        c['kind']=c.get('kind',c.get('instrument_kind','etf' if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else 'stock'))
        if c['pattern_id'] in ('rule-li-defense','index-gates'):
            c['role']='allocation_switch' if c['pattern_id']=='rule-li-defense' else 'allocation_overlay'
        if symbol in EXCLUDED or c.get('industry') in ('家用电器','家电'):continue
        if c.get('policy_version')==policy29.VERSION:
            candidates.append(c);continue
        if not c.get('triggered',True):reasons.append('not_triggered')
        if c['kind'] in ('index_proxy','sector_index'):reasons.append('index_proxy_has_no_tradable_etf_mapping')
        if sleeve=='short' and not (support.get('short_ready') and c.get('usable') and c.get('env_cell')==support.get('environment_cell')):
            reasons.append('short_pattern_not_qualified')
        if sleeve=='medium':
            matches=[card for card in cards if card.get('active',True) and symbol in card.get('symbols',[]) and
                (not c.get('card_id') or c['card_id']==card['card_id'])]
            allowed=[card for card in matches if card.get('status',card.get('state'))=='参与' or
                (card.get('status',card.get('state'))=='等好价格' and c['setup']=='goodprice')]
            if allowed:c['card_id']=sorted(allowed,key=lambda card:card['card_id'])[0]['card_id']
            else:reasons.append('no_participating_or_triggered_goodprice_card')
        c['eligible']=not reasons;c['ineligible_reasons']=reasons;candidates.append(c)
    return dict(support,candidates=candidates)


def asset_context(day,cutoff,symbols):
    path=ROOT/'midline19/asset_features.parquet'
    if not path.exists():return []
    frame=pd.read_parquet(path);frame=frame.loc[frame.day.eq(day)&frame.symbol.isin(symbols)]
    fields=('goodprice','capitulation','prosperity','median_parent_yoy_pct','profit_coverage',
            'prosperity_reason','drawdown120','ma250_distance','volume5_to60')
    rows=[]
    for _,r in frame.iterrows():
        at=_instant(r.get('observed_at'))
        if at is None or at>cutoff:continue
        row={'symbol':r['symbol']}
        for key in fields:
            value=r.get(key)
            row[key]=None if value is None or pd.isna(value) else value.item() if hasattr(value,'item') else value
        rows.append(row)
    return rows


def build(day,cutoff,account,question_db=DB,history_db=DB,observation_dir=OBS,etf_quotes=None,support=None,decision_db=None):
    packet=observed_packet(day,cutoff,observation_dir)
    with closing(read_db(question_db)) as db:questions=today_questions(db,day,cutoff)
    if not questions and day<'2026-11-13':raise ValueError('当日尚无可引用的真实题号和概率')
    calendar=_calendar()
    with closing(read_db(history_db)) as db:scores=recent_scores(db,cutoff,calendar)
    quotes=packet['quotes']
    metadata=policy29.stock_metadata(cutoff)
    excluded=EXCLUDED|{s for s,r in metadata.items() if r['industry'] in ('家用电器','家电')}
    support=decision_support(day,cutoff,excluded=excluded) if support is None else support
    support=qualify_candidates(support)
    support['candidates']=policy29.candidates(support)
    support['candidates']=[c for c in support['candidates'] if c['symbol'] not in excluded]
    universe={}
    for q in questions:
        symbol=q['subject']
        if q['family'] not in ('stock','event','human','rejected') or not re.fullmatch(r'(SH|SZ|BJ)\d{6}',symbol):continue
        if symbol in excluded or symbol not in quotes:continue
        price=quotes[symbol].get('close')
        if price and price>0:
            universe[symbol]=dict(symbol=symbol,kind='stock',close=price,
                cap_yi=quotes[symbol].get('cap_yi'),horizons=sorted({x['horizon_days'] for x in questions if x['subject']==symbol and x['horizon_days'] is not None}))
    # The full-market turnover watchlist extends the question/rule selections.
    liquid=sorted(((s,q) for s,q in quotes.items() if s not in excluded and
        re.fullmatch(r'(SH|SZ|BJ)\d{6}',s) and not policy29.is_etf(s) and q.get('close',0)>0),
        key=lambda item:float(item[1].get('amount_yuan') or 0),reverse=True)[:100]
    for symbol,quote in liquid:
        universe.setdefault(symbol,dict(symbol=symbol,kind='stock',close=quote['close'],
            source='actual_market_close',selection='全市场成交额前100观察池'))
    additional={p['symbol'] for p in account.get('positions',[])}
    additional.update(s for c in support.get('active_cards',[]) for s in c.get('symbols',[]))
    additional.update(r['symbol'] for r in support.get('rule29',{}).get('leaders',[]))
    for symbol in additional:
        if symbol in excluded:continue
        quote=quotes.get(symbol) or (etf_quotes or {}).get(symbol)
        if symbol not in universe and quote:
            universe[symbol]=dict(symbol=symbol,kind='etf' if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else 'stock',close=quote.get('close'))
    for candidate in support.get('candidates',[]):
        symbol=candidate['symbol']
        if symbol in EXCLUDED or candidate.get('industry') in ('家用电器','家电'):continue
        quote=quotes.get(symbol) or (etf_quotes or {}).get(symbol)
        if symbol not in universe and quote:
            universe[symbol]=dict(symbol=symbol,kind=candidate.get('kind','stock'),close=quote.get('close'))
    etf_metadata,industry_benchmark,industry_actions=policy29.etf_context(day,cutoff,etf_quotes or {})
    for symbol,meta in etf_metadata.items():
        if meta['etf_eligible']:
            universe.setdefault(symbol,dict(symbol=symbol,kind='etf',close=etf_quotes[symbol]['close']))
        if symbol in universe:universe[symbol].update(meta)
    materials=public_materials(day,cutoff,decision_db=decision_db);env=environment(day,cutoff)
    env['li_alert']=materials['li_alert']
    env['jin_reference_indicators']=[m for r in materials['sanitized_summaries'] if r['speaker']=='靳卫萍' and r['source_day']==day for m in r['metrics']]
    env['risk_reference']=policy29.reference(day,cutoff)
    if support.get('rule29',{}).get('status')=='observed':
        env['rule29_volume_reference']=support['rule29'].get('volume_reference',{})
    capacity=policy29.liquidity(day,cutoff,universe,observation_dir,calendar)
    for s,row in universe.items():
        if s in metadata:row.update(metadata[s])
        row['source_id']='close:'+day+':'+s
        row['execution_supported']=s.startswith(('SH','SZ'))
        if s in capacity:row.update(capacity[s])
    # Observations are candidates for the model, not invented rule triggers.
    present={c['symbol'] for c in support['candidates']}
    for row in universe.values():
        if (row['kind']=='stock' or row.get('etf_eligible')) and row['symbol'] not in present:
            support['candidates'].append(dict(symbol=row['symbol'],kind=row['kind'],sleeve='medium',
                pattern_id='market-observation',watch_only=True,eligible=True,source_id=row['source_id']))
    stock_count=sum(c.get('kind')=='stock' for c in support['candidates'])
    etf_count=sum(c.get('kind')=='etf' for c in support['candidates'])
    if etf_count>stock_count:
        keep=stock_count
        support['candidates']=[c for c in support['candidates'] if c.get('kind')!='etf' or (keep:=keep-1)>=0]
    context=dict(day=day,information_cutoff=cutoff.isoformat(),price_day=day,account=account,
        policy_version=policy29.VERSION,stock_liquidity=capacity,
        industry_benchmark=industry_benchmark,industry_benchmark_actions=industry_actions,
        questions=questions,scoreboard=scores,
        universe=list(universe.values()),environment=env,materials=materials,
        public_sources=public_source_context(day,cutoff),
        asset_context=asset_context(day,cutoff,set(universe)),
        **support,
        restrictions=policy29.restrictions(excluded))
    if not questions:context['missing'].append('当日题库未发布，无可引用题号及概率')
    if context.get('rule29',{}).get('status')=='observed':
        from .rule29_context import closed_facts_for
        context['rule29']['held_exit_facts']=[dict(symbol=l['symbol'],origin_order_id=l['origin']['id'],
            **closed_facts_for(context,l.get('exit_origin',l['origin']))) for l in account.get('lots',[])]
    from . import rules
    context['owner_teaching']=rules.teaching(cutoff,daily_dir=HERE/'daily',day=day)
    return context
