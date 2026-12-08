"""Small screenplay inputs, observable branches, and the existing paper book."""
from contextlib import closing
from datetime import datetime, time, timezone, timedelta
from pathlib import Path
from os.path import commonprefix
import copy
import json
import re
import sqlite3
import tempfile

from . import conditions, policy29, screenplay_conditions
TZ=timezone(timedelta(hours=8))

HERE=Path(__file__).resolve().parent
BOOK='trader-xuntian-v1'
LIMIT=15_000
REVISION_LIMIT=3_000
CHECKPOINTS=('10:00','13:30','14:40')
KEYS=('今日事实','隔夜外围','指数量能护盘银行','打法反馈','前三题材','持仓成本','昨日剧本对账','J当日市场观','守则v2','形成法一页版','条件模板')
FIELDS=conditions.FIELDS-{'mainline_strength_rank','mainline_turnover_rank','mainline_state'}
SYSTEM='''顶层JSON:story:[{fact,inference}]≤5、bullish:[理由,理由]、bearish:[理由,理由]、stance、scenarios、holding_branches、unmatched、revision_reason。common+columns/rows。scenarios:[{id,probability,premise,recognition,invalidations,actions}]。2–3个大盘/题材剧本，概率和100。每支3–5只front股各5–12%。actions二维数组，勿设orders。列:[symbol,sleeve,"buy"或"add",买型,仓位小数,题材,起时,止时,限价元,when,自主理由,卖法]。账本short/medium/trial/core；买型五选一：分歧低吸、尾盘买/低吸套利、主升趋势、打板/接力、中线好价格。when只写[{field,op,value}]。认法和失效:[{at,until,symbol,conditions:[{field,op,value}]}]，时刻HH:MM；认法全中、失效任一撤。field用实时price/open/high/low/previous_close/gap_pct，op=gte/lte/gt/lt/eq；涨跌幅用小数。守T+1，卖法按买点，禁固定亏损线。holding_branches逐仓{symbol,sleeve,expected,better,worse}，含recognition/actions，动作{symbol,sleeve,action,target_weight,reason,execution:{type,start,end,when,basis}}。unmatched:{plan,buy_when}，revision_reason。'''
REVISION_SYSTEM='''未匹配剧本，只据输入修订。输出JSON：story:[{fact,inference}]≤5句，bullish/bearish各≥2理由，stance一句，scenarios:[{id,probability,premise,recognition,invalidations,actions}]≤3且概率和100，holding_branches逐仓{symbol,sleeve,expected,better,worse}，三支含recognition/actions，unmatched:{plan,buy_when}，revision_reason写改变与理由。认法/失效为{at,until,symbol,conditions:[{field,op,value}]}数组，时刻HH:MM；认法全满足，每剧本≥1失效、任一满足作废。actions为对象数组，字段沿action_fields；涨跌幅/target_weight为小数，补reason、execution.basis、exit_plan、deviation_reason，ETF补etf_reason。T+1，单股12%、主线30%、五日均额2%容量不变。禁KPL后置强度/资金身份猜测作认法；未知不补。'''


def compact(value):return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':'))


def _table(rows):
    """Share equal columns without removing row facts or changing their values."""
    keys=list(dict.fromkeys(k for row in rows for k in row))
    common={k:rows[0][k] for k in keys if len(rows)>1 and k in rows[0] and all(k in r and r[k]==rows[0][k] for r in rows)}
    columns=[k for k in keys if k not in common]
    return dict(**(dict(common=common) if common else {}),columns=columns,rows=[[r.get(k) for k in columns] for r in rows])


def model_input(data):
    """Eleven items for the model; canonical dictionaries stay local for execution."""
    def source_names(value):
        if isinstance(value,list):return [source_names(v) for v in value]
        if isinstance(value,dict):
            return {k:Path(v).name if k=='source' and isinstance(v,str) and not v.startswith('http') and ('/' in v or '\\' in v) else source_names(v) for k,v in value.items()}
        return value
    result=source_names(copy.deepcopy(data))
    # Source rows keep numeric nulls on disk. The trader sees explicit gaps.
    overnight=result['隔夜外围']
    market=result['指数量能护盘银行']
    if overnight and 'rows' in overnight:
        indices={r.get('instrument') for r in overnight['rows']}
        for name in ('纳斯达克','费城半导体指数','韩国综合指数'):
            if name not in indices:
                overnight['rows'].append(dict(instrument=name,market_date=None,close_points=None,change_pct=None))
    def missing(value):
        if value is None:return '缺'
        if isinstance(value,dict):return {k:missing(v) for k,v in value.items()}
        if isinstance(value,list):return [missing(v) for v in value]
        return value
    for item in (result['隔夜外围'],result['指数量能护盘银行'].get('bank'),result['指数量能护盘银行'].get('margin')):
        if item and isinstance(item.get('rows'),list):
            rows=item.pop('rows')
            for row in rows:row.pop('observed_at',None)
            item.update(_table(rows))
    support=result['指数量能护盘银行'].get('support')
    if support and 'columns' in support:
        rows=[dict(zip(support['columns'],r)) for r in support['rows']]
        for row in rows:row.pop('observed_at',None)
        support.update(_table(rows))
    for value in result['指数量能护盘银行']['turnover'].values():value.pop('observed_at',None)
    market['null']='缺'
    market.pop('identity',None)  # The ETF definition already says no buyer identity.
    for view in (market.get('bank'),market.get('support'),market['turnover'].get('reported')):
        if view and view.get('source')=='同第2项source文件':
            view.pop('source');market['background_source']='第2项source文件'
    for view in (market.get('bank'),market.get('support'),market.get('margin')):
        if view and view.get('source')=='同第3项daily_source文件':view.pop('source')
    margin=market.get('margin')
    if margin and margin.get('common',{}).get('day')==margin.get('day') and 'day' in margin:
        margin['common'].pop('day')
        if not margin['common']:margin.pop('common')
    feedback=result['打法反馈']
    if 'values' in feedback:
        fields=('values','n','metric_kind','missing','unknown_classification')
        metrics=list(dict.fromkeys(k for field in fields for k in feedback.get(field,{})))
        rows=[dict(metric=k,value=feedback['values'].get(k),n=feedback.get('n',{}).get(k),
            unclassified=feedback.get('unknown_classification',{}).get(k),
            note=[feedback[field][k] for field in ('metric_kind','missing') if k in feedback.get(field,{})]) for k in metrics]
        for field in fields:feedback.pop(field,None)
        feedback.update(_table(rows))
        descriptions={
            'prior-limit-up proxy, fixed prior MA5, daily price feedback':'前涨停代理、事前固定MA5',
            'closing reference to next high opportunity, not realized profit':'收盘至次高机会，非实得',
            'confirmed first boards; unresolved height is separately reported':'首板已确认；待核另列',
            'supplier reported rate; denominator unknown':'供应商申报；分母未知',
            'requires_genuine_source_minute_event_and_complete_cohort; synthetic_OHLC_not_a_path':'需真分钟完整样本；OHLC非路径',
            'fractions except first_board_count/limit_down_count; high amplitude is opportunity, not realized profit':'收益为小数，首板/跌停为只；次高振幅仅机会非实得',
            'post-close descriptive feedback; daily proxies are not executions':'日终描述；日线代理非成交',
            'matured_next_close_price_proxy_on_observed_fixed_buy_crosses':'已观察固定买价穿越，次收成熟价代理',
            'no_matured_observed_reaction_price_cohort':'无成熟的已观察翘板价格样本',
        }
        def brief(value):
            if isinstance(value,str):return descriptions.get(value,value)
            if isinstance(value,list):return [brief(v) for v in value]
            if isinstance(value,dict):return {k:brief(v) for k,v in value.items()}
            return value
        result['打法反馈']=brief(feedback)
        labels=dict(first_board_count='首板数',limit_down_count='跌停数',broken_board_rate='炸板率',
            floor_rebound_success_rate='地天成功率',yesterday_limit_premium='昨涨停溢价',multiboard_promotion_rate='多板晋级',
            first_board_next_premium='首板次日溢价',strong_ma5_next_return='强MA5次日收益',tail_next_high_amplitude='尾盘至次高振幅')
        for row in result['打法反馈']['rows']:row[0]=labels.get(row[0],row[0])
        if feedback.get('scope')=='post-close descriptive feedback; daily proxies are not executions':
            result['打法反馈'].pop('scope',None)
            result['打法反馈']['units']='小数（首板/跌停只）；日线代理与翘板价反馈非成交/净收益'
        # Short field names preserve every coverage/count value in the new feed.
        view=result['打法反馈']
        coverage=view.pop('floor_coverage',None)
        if coverage is not None:
            names=dict(cohort_count='cohort',source_readable_count='readable',complete_path_count='complete',missing_count='missing')
            view['真分钟覆盖']={names.get(k,k):v for k,v in coverage.items()}
        reaction=view.get('reaction_feedback')
        if isinstance(reaction,dict):
            names=dict(sample_count='n',cohort_count='cohort',missing_count='missing',sell_price_cross_count='sell_cross',
                exit_path_missing_count='exit_gap',daily_touch_candidate_count='daily_touch',
                signal_source_readable_count='signal_readable',source_unobserved_touch_count='source_no_touch')
            view['reaction_feedback']={names.get(k,k):v for k,v in reaction.items()}
            if reaction.get('unit')=='fraction':view['reaction_feedback'].pop('unit')  # units applies to all price feedback.
            rule=view.get('cohort_rule','')
            if reaction.get('cohort_day')==view.get('signal_day') and 'premium/MA5/tail: signal_day' in rule:
                view['reaction_feedback'].pop('cohort_day')
                view['cohort_rule']=rule.replace('premium/MA5/tail: signal_day','premium/MA5/tail/reaction: signal_day')
    themes=result['前三题材']
    fronts=[row for theme in themes for row in theme['front']]
    day=result['今日事实'].get('day') if isinstance(result.get('今日事实'),dict) else None
    source_format=f'close:{day}:{{symbol}}'
    shared_source=bool(fronts) and all(row.get('source_id')==source_format.format(symbol=row['symbol']) for row in fronts)
    front_columns=list(dict.fromkeys(k for row in fronts for k in row if not (shared_source and k=='source_id')))
    for theme in themes:theme['front']=[[row.get(k) for k in front_columns] for row in theme['front']]
    result['前三题材']=dict(_table(themes),front_columns=front_columns) if themes else []
    if shared_source:result['前三题材']['source_id_format']=source_format
    positions=result['持仓成本']['positions']
    plan_templates=[];plan_indexes={};entries=[]
    for holding,position in enumerate(positions):
        for plan in position.get('entry_plans',[]):
            reference={k:plan[k] for k in ('id','quantity','cost','decided_at','day') if k in plan}
            body={k:v for k,v in plan.items() if k not in reference}
            for field in ('recognition','invalidations'):
                for clause in body.get(field,[]):
                    if clause.get('symbol')==position['symbol']:clause['symbol']='$holding'
            key=compact(body)
            if key not in plan_indexes:
                plan_indexes[key]=len(plan_templates);plan_templates.append(body)
            entries.append(dict(reference,holding=holding,plan=plan_indexes[key]))
        position.pop('entry_plans',None)
    if plan_templates:
        inherited_cost=all('cost' in entry and entry['cost']==positions[entry['holding']].get('cost') for entry in entries)
        if inherited_cost:
            for entry in entries:entry.pop('cost')
        result['持仓成本']['entry_plans']=_table(entries)
        result['持仓成本']['entry_plan_templates']=_table(plan_templates)
        result['持仓成本']['entry_plan_format']='逐笔entry_plans的holding/plan分别为positions/entry_plan_templates从0起行号；$holding为对应symbol。'
        if inherited_cost:result['持仓成本']['entry_plan_format']+='逐笔cost同持仓。'
    # Rehearsals with several lots repeat the same year/month in every purchase date.
    dates=[day for row in positions for day in row.get('buy_days',[])]
    if len(dates)>=6 and all(isinstance(day,str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}',day) for day in dates):
        months={day[:7] for day in dates}
        if len(months)==1:
            for row in positions:
                if 'buy_days' in row:row['buy_days']=[int(day[-2:]) for day in row['buy_days']]
            result['持仓成本']['buy_days_month']=months.pop()
    result['持仓成本']['positions']=_table(positions) if positions else []
    abnormal=result['持仓成本'].get('abnormal',{})
    if abnormal.get('status')=='closed_session_fields':
        abnormal.pop('status');abnormal.pop('as_of',None);abnormal.pop('actual_live_quote_clock',None)
        abnormal.pop('source',None);abnormal.pop('intraday_recognition_usable',None)
        abnormal['meaning']=abnormal['meaning'].replace('无实时钟，禁盘中认法。','')
        restarts={v['on'] for row in abnormal.get('rows',[]) for v in row[3:] if isinstance(v,dict) and v.get('status')=='公布后待重算' and v.get('on')}
        if len(restarts)==1:
            abnormal['restart_on']=next(iter(restarts))
            for row in abnormal['rows']:
                for i in range(3,len(row)):
                    if isinstance(row[i],dict) and row[i].get('status')=='公布后待重算':row[i]='公布后待重算'
    selection=result['条件模板']
    selection.pop('assessed',None)
    selection.pop('budget',None)  # The full local input records the projection decision.
    if selection.pop('budget_proxy_research',False):
        selection.pop('research_source',None)
        for template in selection['templates']:template.pop('research',None)
    history_columns=('rank','group','primary','settled','secondary_with_plan','pending','condition_note')
    histories=[t['evening_history'] for t in selection['templates'] if t.get('evening_history')]
    if histories:
        selection['history_columns']=history_columns
        selection['history_meaning']='主分支/已判与事前有应对次分支/已判分列；小样本，非收益或买点。'
        if len({h['available_at'] for h in histories})==1:
            selection['history_available_at']=histories[0]['available_at']
        for template in selection['templates']:
            if template.get('evening_history'):
                history=template['evening_history']
                template['evening_history']=[history.get(k) for k in history_columns]
                if 'history_available_at' not in selection:template['history_available_at']=history['available_at']
    if selection.get('research_source'):
        selection['research_source']['meaning']='部分代理非完整J/可成交净收益；跨日样本相关。'
        selection['research_source']['period']='–'.join(v.replace('-','') for v in selection['research_source']['period'])
    visible_ids={q['source_id'] for theme in data['前三题材'] for q in theme['front'] if q.get('source_id')}
    applied=[]
    application_brief={
        '小仓位；未给比例':'小仓，比例未知', '留仓位；未给比例':'留仓，比例未知',
        '光伏有延续梯队，本次回落可能是分歧，并非已确认首次大分歧。':'光伏延续梯队回落疑分歧，首次性未证。',
        '看SZ002578守住已知昨低4.88且SH600207出现实际承接回流。':'看SZ002578守昨低4.88及SH600207实际承接回流。',
        '认法后才拟先手；未确认不按主线加仓。':'认法后拟先手，未确认不按主线加仓。',
        '核心失守且无同组承接，则放弃分歧回流解释。':'核心失守且同组无承接即放弃。',
        '强度下降也可能是退潮；仅观察组，未证新催化。':'观察组强度回落或为退潮，新催化未证。',
        '银行与科技分化，节点尚待验证。':'银行科技分化，节点待证。',
        '看两者实际强弱是否继续分化。':'看两者实际分化能否延续。',
        '未认法不提前当科技买点。':'未认法不作科技买点。',
        '两者转为同向则重估。':'同向则重估。',
        '分化不证明因果，且非实时。':'分化非因果，非实时。',
        '弱市需区分快跌和慢跌。':'弱市区分快/慢跌。',
        '以实际路径确认，不能预设单边。':'实路径确认，不预设单边。',
        '快慢两分支分别拟低吸，未匹配等待。':'快/慢分拟低吸，未配等待。',
        '出现与预设相反路径则作废。':'反向路径作废。',
        '光伏的SZ002578可作候选核心，回封后或有低身位跟随。':'光伏SZ002578候选核心，回封或有低位跟随。',
        '须见SZ002578实际封回及SH603381、SH600207承接；昨日形态不触发明日订单。':'须见SZ002578实际封回与SH603381、SH600207承接，昨日形态不触发订单。',
        '仅在跟随仍可买且结构有效时拟分支，封死不追。':'跟随可买且结构有效才拟分支，封死不追。',
        '核心不封回或跟随不响应，则放弃补票解释。':'核心不封回或跟随不响应即放弃。',
        '同标签不证明同催化链；高身位易兑现，跟随当前已涨停。':'同标签未证同催化链；高位易兑现，跟随已涨停。',
        '已有可卖先手，可预设高开减、回落接的分支。':'可卖先手：预设高开减/回落接。',
        '实际高开且出现回落机会才认法；只用已有可卖仓位。':'实际高开有回落机会才认法，只用可卖先手。',
        '先减后接遵守T+1；未高开不执行这条分支。':'先减后接，T+1；未高开不执行。',
        '不高开或结构破坏则放弃，不自动低吸。':'未高开或结构破坏则弃，不自动低吸。',
    }
    application_brief.update({
        '核心失守且无同组承接，则放弃分歧回流解释。':'核心失守且无同组承接。',
        '快慢两分支分别拟低吸，未匹配等待。':'快/慢分别拟低吸。',
        '出现与预设相反路径则作废。':'反向路径。',
        '仅在跟随仍可买且结构有效时拟分支，封死不追。':'可买且结构有效才跟随，封死不追。',
        '核心不封回或跟随不响应，则放弃补票解释。':'核心不封回或跟随无响应。',
        '已有可卖先手，可预设高开减、回落接的分支。':'可卖先手高开减/回落接。',
        '先减后接遵守T+1；未高开不执行这条分支。':'先减后接，T+1；未高开不执行。',
        '银行与科技分化，节点尚待验证。':'银科分化，节点待证。',
        '看两者实际强弱是否继续分化。':'看实际分化延续。',
        '认法后才拟先手；未确认不按主线加仓。':'认法先手，未证不按主线加仓。',
        '未认法不提前当科技买点。':'科技买点须认法。',
        '两者转为同向则重估。':'同向重估。',
        '弱市需区分快跌和慢跌。':'弱市分快/慢跌。',
        '须见SZ002578实际封回及SH603381、SH600207承接；昨日形态不触发明日订单。':'见SZ002578实际封回且SH603381/SH600207承接；昨形态不触发订单。',
    })
    for template in selection['templates']:
        if template.get('application'):
            template={**{k:v for k,v in template.items() if k not in ('premise','recognition','action','invalidation','application','unconfirmed')},**template['application']}
            if template.get('position')=='原话未给比例':template['position']=None
            if template['match_status'] in ('背景支持，认法待核','有据假设，待认法'):template['match_status']='巡天候选，未认法'
            # The selection status already attributes all applications to Xuntian.
            template['premise']=template['premise'].removeprefix('巡天假设：')
            template['recognition']=template['recognition'].removeprefix('未来')
            for key in ('premise','recognition','action','invalidation','position'):
                template[key]=application_brief.get(template.get(key),template.get(key))
            evidence=[]
            for line in template['evidence']:
                if line.startswith('行情ID：'):
                    missing_ids=[s for s in line.split('：',1)[1].split('、') if s not in visible_ids]
                    if missing_ids:evidence.append('行情ID：'+'、'.join(missing_ids))
                else:evidence.append(line)
            template['evidence']=[re.sub(r'股票样本量比60日中位数=([\d.]+)，仅量能背景。',r'量比60日中位=\1，仅背景。',line)
                .replace('来源事由标签：','事由：').replace('；非已确认新催化。','；催化未证。')
                .replace('同复盘组低身位：SH603381、SH600207。','同复盘组低位见认法两股。')
                .replace('开5.01、低4.88、收5.01；日线支持开板后收回，无分钟时刻。','开/收5.01、低4.88；日线开板收回，分钟钟未知。') for line in evidence]
            template['counterevidence']=[application_brief.get(line,line) for line in template.get('counterevidence',[])]
        if template.get('research'):
            r=template['research']
            key=template['template_id'].split('-')[-1].zfill(2)
            if key=='03':
                template['research']=f"核心证券日{r['n']}，观{r['observed']}缺{r['missing']}；次收价小数{r['result']}；首次/二分/仓位加仓未知。"
            elif key=='06':
                a,b=r['result']['银行跌科技涨→'],r['result']['银行涨科技跌→']
                template['research']=f"指数对日{r['n']}，观{r['observed']}缺{r['missing']}；次日科技涨：银跌科涨{a[0]}/{a[1]}，银涨科跌{b[0]}/{b[1]}；盘中幅度/加速/买点未定，非节点胜率/因果。"
            elif key=='08':template['research']='未知：快慢跌/14:40低点需盘中，阴线不足。'
            elif key=='17':template['research']='未知：回封原生序/跟随资格失效缺。'
            elif key=='20':
                high=r['result'];counts=high['counts']
                template['research']=f"昨涨停证券日{r['n']}，观{r['observed']}缺{r['missing']}；完整观测高开{high['high_open_n']}：下探收低{counts['下探且收盘仍低于开盘']}、收回{counts['下探后收盘回到开盘或以上']}、未破开盘{counts['日内未跌破开盘价']}；先手成本/再吸价时点未定，最低价非成交。"
            else:template['research']=[r.get(k) for k in ('unit','n','observed','missing','result','gap')]
        ids=template.get('source_ids',[])
        if ids and all(isinstance(s,str) and len(s.split(':'))==2 and all(p.isdigit() for p in s.split(':')) for s in ids):
            groups={}
            for source_id in ids:
                group,message=source_id.split(':');groups.setdefault(group,[]).append(message)
            encoded=[]
            for group,messages in groups.items():
                plain=','.join(messages);prefix=commonprefix(messages) if len(messages)>1 else ''
                shared=prefix+'['+','.join(m[len(prefix):] for m in messages)+']'
                encoded.append(group+':'+(shared if len(shared)<len(plain) else plain))
            template['source_ids']=';'.join(encoded);selection['source_id_form']='群:前缀[尾,...];否则群:消息,...'
        applied.append(template)
    selection['templates']=_table(applied) if applied else []
    if applied and selection.get('status','').endswith('未来认法未成立'):
        common=selection['templates'].get('common',{})
        if common.get('match_status')=='巡天候选，未认法':common.pop('match_status')
    j=[]
    for line in result['J当日市场观'] or []:
        match=re.fullmatch(r'- (\S+)｜J｜(.+)',line)
        if not match:break
        j.append(dict(published_at=match[1],text=match[2]))
    else:
        if j:result['J当日市场观']=_table(j)
    def numbers(value,key=None):
        if isinstance(value,dict):
            item={k:numbers(v,k) for k,v in value.items()}
            if 'estimated_cny' in item.get('columns',[]):
                i=item['columns'].index('estimated_cny')
                for row in item['rows']:
                    if isinstance(row[i],str) and re.fullmatch(r'-?\d+\.\d+',row[i]):row[i]=row[i].rstrip('0').rstrip('.')
            return item
        if isinstance(value,list):return [numbers(v,key) for v in value]
        if isinstance(value,float) and value.is_integer() and len(str(int(value)))<len(str(value)):return int(value)
        return value
    result['隔夜外围']=missing(overnight)
    for key in ('support','margin'):
        market[key]=missing(market.get(key))
    return numbers(result)


def bounded(system,payload,limit):
    text=compact(payload)
    if len(system.encode())+len(text.encode())>limit:raise ValueError(f'实际system+user输入超过{limit} UTF-8字节')
    return text


def enabled(context):return context.get('revision') in ('v2','v3','v4') or context['day']>='2026-11-09'


def _file(path,cutoff):
    if not path.exists() or datetime.fromtimestamp(path.stat().st_mtime,TZ)>cutoff:return None
    return path.read_text('utf-8-sig')


def training_fact(cutoff,path=None):
    """The existing training result is research evidence, with its actual file clock."""
    root=HERE/'rule29/daily_exam_v2/entry-audit'
    paths=[path] if path else [root/'account-training-p00-tick-correction/summary.json',root/'account-training-p00-exit-source-update/summary.json',
        root/'account-training-p00-chain-source-update/summary.json',HERE/'rule29/daily_exam_v2/account-training-five-types-v1/summary.json']
    reports={'account-training-p00-exit-source-update':'补源对照.md','account-training-p00-chain-source-update':'资金链补源对照.md',
        'account-training-five-types-v1':'训练成绩.md'}
    versions=[]
    for candidate in paths:
        text=_file(candidate,cutoff)
        if text is None:continue
        row=json.loads(text);available=datetime.fromtimestamp(candidate.stat().st_mtime,TZ)
        if candidate.parent.name in reports:
            report=candidate.with_name(reports[candidate.parent.name])
            if not report.exists():continue
            available=max(available,datetime.fromtimestamp(report.stat().st_mtime,TZ))
        if available<=cutoff and datetime.fromisoformat(row['source_cutoff'])<=cutoff:versions.append((available,candidate,row))
    if not versions:return None
    available,path,row=max(versions,key=lambda v:v[0])
    if path.parent.name=='account-training-five-types-v1':
        types={r['buy_type']:r for r in row['buy_type_results']}
        relay=types['打板/接力'];ice=types['冰点修复首板']
        return dict(path=str(path.relative_to(HERE.parent)).replace('\\','/'),available_at=available.isoformat(),
            fact=f"固定项目解释,2021-23已见训练{row['sessions']}日;同账户含库存扣费净{row['net_return']:.2%},MDD{row['max_drawdown']:.2%};打板/接力净贡献{relay['net_contribution']/10000:.2f}万元;冰点修复首板{ice['eligible']}预案/{ice['triggers']}触发;非J本人/前向成绩.")
    if path.parent.name=='account-training-p00-chain-source-update':
        prior=next((r for _,p,r in versions if p.parent.name=='account-training-p00-tick-correction'),None)
        background=f"旧{prior['net_return']:.6%}仅背景;" if prior else ''
        report=path.with_name(reports[path.parent.name]).read_text('utf8')
        delivery=re.search(r'本账实际消费本(\d+)批次(\d+)个有路径窗口',report)
        used=f'{delivery[1]}批{delivery[2]}窗/次日退' if delivery else '新增退出窗数未载'
        classes=row['remaining_source_classifications']
        official=classes['official_suspension'];provider=classes['provider_reported_suspension']
        unresolved=row['missing_source_stockdays']-official-provider
        return dict(path=str(path.relative_to(HERE.parent)).replace('\\','/'),available_at=available.isoformat(),
            fact=f"固定p00已见2021-23训练{row['sessions']}日,{row['buy_fills']}买/{row['sell_fills']}卖;含库存净{row['net_return']:.6%},MDD{row['max_drawdown']:.6%},费{row['fees']:.2f}元.{used};请求窗未释{unresolved},停牌{official+provider}(官{official}/供{provider}).五买型未齐,公司行为/旧数量假设局限;{background}未证获利,非J/前向.")
    if path.parent.name=='account-training-p00-exit-source-update':
        prior=next((r for _,p,r in versions if p.parent.name=='account-training-p00-tick-correction'),None)
        background=f"旧{prior['net_return']:.6%}仅背景；" if prior else ''
        change='现金链变'
        if prior:
            closed=len({p['symbol'] for p in prior['ending_positions']}-{p['symbol'] for p in row['ending_positions']})
            extra=row['buy_fills_by_type']['分歧低吸']-prior['buy_fills_by_type']['分歧低吸']
            change=f'{closed}旧长仓全退，现金链变/增{extra}低吸'
        fact=f"固定p00已见2021–23补源训练{row['sessions']}日，{row['buy_fills']}买/{row['sell_fills']}卖；已知价含库存净{row['net_return']:.5%}、MDD{row['max_drawdown']:.5%}、费{row['fees']:.2f}元。{change}；未知分钟窗{row['remaining_source_classifications']['unexplained_source_gap']}、五买型未齐；{background}非完整策略/获利证据/J本人/前向。"
        return dict(path=str(path.relative_to(HERE.parent)).replace('\\','/'),available_at=available.isoformat(),
            fact=fact.translate(str.maketrans('，；。、',',;.,')))
    stale=sum(p['market_value'] for p in row.get('ending_stale_marks',[]))
    return dict(path=str(path.relative_to(HERE.parent)).replace('\\','/'),available_at=available.isoformat(),
        fact=f"2021–23已见训练固定p00：{row['sessions']}日、买{row['buy_fills']}/卖{row['sell_fills']}；已知价含库存净{row['net_return']:.6%}、回撤{row['max_drawdown']:.6%}、费{row['fees']:.2f}元。五买型未齐；缺分钟{row['missing_source_stockdays']}证券日、两旧价库存{stale/10000:.3f}万元。机械实现无获利证明，非J本人/前向成绩。")


def style_feedback(context,cutoff):
    from .rule29.feedback import read_latest
    result=copy.deepcopy(context.get('style_feedback') or read_latest(cutoff) or dict(status='未知：打法反馈尚未交付'))
    result.pop('research_fact',None)
    fact=training_fact(cutoff)
    if fact:result['research_fact']=fact
    return result


def template_research(selection,day,cutoff,path=None):
    """Annotate already selected templates; statistics never select or reorder them."""
    path=path or HERE/'rule29/template-history/scorecard.json'
    text=_file(path,cutoff)
    if text is None:return selection
    packet=json.loads(text);ready=max(datetime.fromtimestamp(path.stat().st_mtime,TZ),datetime.fromisoformat(packet['available_at']))
    if ready>cutoff or datetime.fromisoformat(packet['source_cutoff'])>cutoff or packet['through']>day:return selection
    result=copy.deepcopy(selection);lookup={r['template_id']:r for r in packet['templates']}
    for template in result['templates']:
        key='J-script-'+template['template_id'].split('-')[-1].zfill(2);row=lookup.get(key)
        if row is None:continue
        value=row.get('mean_close_price_return')
        if key=='J-script-06':
            value={k:[v['up'],v['n']] for k,v in row['conditional_next_technology_up'].items()}
        elif key=='J-script-20':
            high=row['observed_high_open_branches'];value=dict(high_open_n=high['n'],counts=high['counts'])
        template['research']=dict(unit=row['statistical_unit'],n=row['cohort_count'],observed=row['observed_outcomes'],
            missing=row['missing_outcomes'],result=value,gap=row['missing_full_premise'])
    result['research_source']=dict(path=str(path.relative_to(HERE.parent)).replace('\\','/'),available_at=ready.isoformat(),
        period=[packet['first_day'],packet['through']],meaning='部分代理，完整J前提资格未知；次收价小数/计数，非节点胜率、因果或可成交净收益；跨日样本相关。')
    return result


def entry_plans(lots,cutoff):
    """Read the trader's recorded expectations, never relabel them market facts."""
    plans=[]
    for lot in lots:
        origin=lot.get('origin',{})
        if origin.get('decided_at') and datetime.fromisoformat(origin['decided_at'])>cutoff:continue
        current=lot.get('exit_origin',origin)
        if current.get('decided_at') and datetime.fromisoformat(current['decided_at'])>cutoff:current=origin
        evidence=origin.get('execution',{}).get('basis') or origin.get('reason')
        context=origin.get('screenplay_context',{})
        plan={k:copy.deepcopy(origin[k]) for k in ('id','decided_at','entry_type','source_refs') if origin.get(k)}
        if evidence:plan['basis']=evidence
        if cutoff.date().isoformat()>='2026-11-12':
            plan.update(holding_cycle='短线',buy_reason=origin.get('buy_reason') or origin.get('reason') or evidence)
        if origin.get('exit_levels'):plan['exit_levels']=copy.deepcopy(origin['exit_levels'])
        for key in ('exit_plan','exit_conditions'):
            if current.get(key):plan[key]=copy.deepcopy(current[key])
        for key in ('day','premise','recognition','invalidations'):
            if context.get(key):plan[key]=copy.deepcopy(context[key])
        if not any(k in plan for k in ('entry_type','basis','exit_plan','exit_conditions','premise')):continue
        plans.append(dict(quantity=lot['quantity'],cost=lot['cost']/lot['quantity'] if lot['quantity'] else None,**plan))
    return plans


def holding_positions(account,cutoff):
    rows=[]
    for p in account.get('positions',[]):
        lots=[l for l in account.get('lots',[]) if (l['symbol'],l['sleeve'])==(p['symbol'],p['sleeve'])]
        qty=sum(l['quantity'] for l in lots)
        row=dict(symbol=p['symbol'],sleeve=p['sleeve'],quantity=qty,
            cost=sum(l['cost'] for l in lots)/qty if qty else None,market_value=p.get('market_value'),
            buy_days=sorted({l['buy_day'] for l in lots}))
        plans=entry_plans(lots,cutoff)
        if plans:row['entry_plans']=plans
        rows.append(row)
    return rows


def _optional(path,day,cutoff):
    raw=_file(path,cutoff)
    if raw is None:return None
    row=json.loads(raw)
    if row.get('day',row.get('signal_day',row.get('market_day')))!=day:return None
    if row.get('available_at') and datetime.fromisoformat(row['available_at'])>cutoff:return None
    return row


def _snapshot_background(day,cutoff):
    from .data.sources.market_background.reader import read_latest,read_history
    x=read_latest(cutoff)
    if not x:return {}
    source=str(Path(x['details_path']).relative_to(HERE))
    overseas=[dict(instrument=r['index'],market_date=r['day'],close_points=r['close'],
        change_pct=r['change_pct'],observed_at=r['observed_at']) for r in x['overseas']]
    if x['market_day']!=day:return dict(overnight=dict(rows=overseas,source=source,available_at=x['available_at']))
    bank=[dict(symbol=r['code'],name=r['index'],market_date=r['day'],close_points=r['close'],
        change_pct=r['change_pct'],observed_at=r['observed_at']) for r in x['bank_tech']]
    fields=('symbol','day','estimated_cny','status','observed_at')
    flows=[[r.get(k) for k in fields] for r in x['etf_share_estimates']]
    margin=dict(x['margin'],source=source)
    date=margin.get('day')
    if date:
        history=read_history(cutoff,date,date)
        if history is not None:
            frame=history['margin'];rows=[]
            for r in frame.loc[frame.exchange_id.isin(['SSE','SZSE'])].to_dict('records'):
                rows.append(dict(exchange=r['exchange_id'],day=date,balance_yuan=r['rzrqye'],
                    observed_at=r['observed_at'],source=r['source']))
            margin=dict(day=date,rows=rows,shsz_total_yuan=sum(r['balance_yuan'] for r in rows) if {r['exchange'] for r in rows}=={'SSE','SZSE'} else None,
                current_day_status=x['margin'].get('nov6'),source=str(Path(history['manifest_path']).relative_to(HERE)),
                available_at=history['available_at'])
    return dict(overnight=dict(rows=overseas,source=source,available_at=x['available_at']),
        bank_technology=dict(rows=bank,source='同第2项source文件'),
        etf_share_proxy=dict(columns=fields,rows=flows,definition=x['etf_estimate_definition'],source='同第2项source文件'),
        market_turnover_reported=dict(x['turnover'],source='同第2项source文件'),margin=margin)


def background(day,cutoff):
    from .data.sources.market_background.reader import read_daily
    result=_snapshot_background(day,cutoff)
    daily=read_daily(cutoff,day,day)
    if daily is None or daily['frame'].empty:return result
    frame=daily['frame'];row=frame.astype(object).where(frame.notna(),None).iloc[-1].to_dict()
    source=str(Path(daily['path']).relative_to(HERE))
    overseas=[dict(instrument=name,market_date=row.get(key+'_day'),close_points=row.get(key+'_close'),
        change_pct=row.get(key+'_change_pct'),observed_at=row.get(key+'_available_at'))
        for key,name in (('nasdaq','纳斯达克'),('semiconductor','费城半导体指数'),('kospi','韩国综合指数'))]
    bank=[dict(symbol=symbol,name=name,market_date=day,close_points=row.get(key+'_close'),
        change_pct=row.get(key+'_change_pct'),observed_at=row.get(key+'_available_at'))
        for key,symbol,name in (('bank','SZ399986','银行'),('technology','SH000993','科技'))]
    fields=('symbol','day','share_change','estimated_cny','status','observed_at')
    flows=[[('SZ' if symbol.startswith('15') else 'SH')+symbol,day,row.get('etf_'+symbol+'_share_change'),
        row.get('etf_'+symbol+'_estimated_cny'),row.get('etf_'+symbol+'_status') or '未知',row.get('etf_'+symbol+'_available_at')]
        for symbol in ('510300','510050','510500','159915','588000','588200','588170')]
    margin=[dict(exchange=exchange,day=day,balance_yuan=row.get('margin_'+key+'_yuan'),
        observed_at=row.get('margin_'+key+'_available_at')) for key,exchange in (('sse','SSE'),('szse','SZSE'))]
    result.setdefault('overnight',dict(rows=overseas,source=source,available_at=daily['available_at']))
    result.update(bank_technology=dict(rows=bank,source='同第3项daily_source文件'),
        etf_share_proxy=dict(columns=fields,rows=flows,definition='份额变化×当日净值估算金额，非资金身份/真实买入；未知留空',source='同第3项daily_source文件'),
        margin=dict(day=day,rows=margin,shsz_total_yuan=row.get('margin_total_yuan'),
            current_day_status='同日余额，缺一所则总额未知',source='同第3项daily_source文件'),
        daily_background=dict(day=day,available_at=daily['available_at'],source=source))
    return result


def abnormal_background(symbols,day,cutoff):
    """Only requested holdings/fronts; closed-day estimates cannot recognize a trade."""
    from .data.sources.abnormal_moves import read_scenario_fields
    symbols=sorted(set(symbols))
    raw=read_scenario_fields(symbols,market_day=day,as_of=cutoff)
    result=dict(market_day=day,as_of=cutoff.isoformat(),available_at=raw.get('available_at'),
        source='abnormal_moves/read_scenario_fields',status=raw['status'],
        intraday_recognition_usable=False,actual_live_quote_clock=None)
    if raw['status']!='closed_session_fields':return dict(result,missing_symbols=symbols)
    def window(value):
        status=value.get('status','unknown')
        if status=='awaiting_next_session_after_publication':
            return dict(status='公布后待重算',on=value.get('counter_restarts_on'))
        if status!='source_backed_closed_price_estimate':
            return dict(status=status,**{k:value[k] for k in ('gap_reasons','gap_span') if k in value})
        return [round(value[side][key],2) if conditions.numeric(value.get(side,{}).get(key)) else None
            for side in ('up','down') for key in ('price_headroom_pct','distance_pp')]
    rows=[]
    for r in raw['rows']:
        if r['status']=='not_applicable_or_unmapped_instrument':
            rows.append([r['symbol'],r['benchmark'],dict(status=r['status']),None,None,None]);continue
        counts=r.get('event_counts_10d') or dict(status='unknown',gaps=r.get('gaps',[]));distances=r['price_distances']
        count=([counts.get(k) for k in ('up','down','required')] if 'up' in counts and not counts.get('status')
            else {k:counts[k] for k in ('status','counter_restarts_on','required','gaps') if k in counts})
        rows.append([r['symbol'],r['benchmark'],count]+[window(distances.get(k) or r.get('diagnostic_gaps',{}).get(k,{})) for k in ('ordinary','severe_10d','severe_30d')])
    return dict(result,columns=['symbol','benchmark','公布10日','普通3日','严重10日','严重30日'],rows=rows,
        missing_symbols=raw['missing_symbols'],
        meaning='公布10日[上,下,门槛]属官方档案；各窗[上价%,上距pp,下价%,下距pp]为收盘估计非官方距离，保留2位、指数静止；价%是价格空间，pp是距累计偏离门槛的百分点。无实时钟，禁盘中认法。')


def closed_rotation_note(context,cutoff):
    """Reuse the dated supplier recap, never a live or J-authored signal."""
    content=context.get('public_sources',{}).get('kpl_content',{})
    received=content.get('sources',{}).get('sentiment_live_news',{}).get('observed_at')
    if content.get('day')!=context['day'] or not received or datetime.fromisoformat(received)>cutoff:return None
    rows=content.get('features',{}).get('sentiment_live_news',{}).get('rows',[])
    for row in rows:
        comment=row.get('raw',{}).get('comment','')
        if any(s.strip().startswith('市场全天弱势轮动') for s in re.split(r'[。！？\n]',comment)):
            return 'KPL日终：弱势轮动，非实时'
    return None


def observed_theme_groups(context):
    packet=context.get('rule29',{});universe={r['symbol']:r for r in context.get('universe',[])}
    stocks={r['symbol']:r for r in packet.get('stock_observations',[])}
    result=[]
    confirmed=context.get('day','')>='2026-11-12'
    boards=packet.get('kpl_strength',[])
    for rank,board in enumerate(boards if confirmed else boards[:3],1):
        group=next((g for g in packet.get('limit_review_groups',[]) if g.get('board_id')==board['code']),{})
        codes=[s for s in stocks if s[2:] in group.get('observed_stock_codes',[]) and s in universe][:3]
        if confirmed:
            if not codes:continue
            board=dict(board,source_rank=rank)
        result.append((board,group,[(stocks[s],universe[s]) for s in codes]))
        if len(result)==3:break
    return result


def abnormal_symbols(context):
    account=context['account']
    return sorted({p['symbol'] for p in account.get('positions',[])}|
        {o['symbol'] for o in account.get('orders',[]) if o.get('status')=='pending'}|
        {q['symbol'] for _,_,rows in observed_theme_groups(context) for _,q in rows})


def trader_applications(context,cutoff):
    """Evidence-backed applications by Xuntian, independent of today's teacher names."""
    result={};refill=[];day=context['day'];volume=context.get('rule29',{}).get('volume_reference',{})
    for board,group,rows in observed_theme_groups(context):
        rows=[(s,q) for s,q in rows if q.get('source_id') and s.get('daily') and
            (not s.get('membership_source_available_at') or datetime.fromisoformat(s['membership_source_available_at'])<=cutoff)]
        ranked=sorted(rows,key=lambda r:r[0].get('current_daily_board_height') or 0,reverse=True)
        if not ranked:continue
        leader,quote=ranked[0];height=leader.get('current_daily_board_height') or 0;daily=leader['daily']
        peers=[s for s,_ in ranked[1:] if 0<(s.get('current_daily_board_height') or 0)<height]
        if not peers:continue
        symbol=leader['symbol'];others='、'.join(s['symbol'] for s in peers)
        curve=group.get('native_strength_curve') or {};points=sorted([p for p in curve.get('last5',[])
            if p['day']<=day and p.get('source_available_at') and datetime.fromisoformat(p['source_available_at'])<=cutoff],key=lambda p:p['day'])
        ma=leader.get('moving_average_raw',{}).get('10');close=daily.get('close_raw')
        recovered=[s for s in peers if all(conditions.numeric(s['daily'].get(k)) for k in ('open_raw','close_raw','day_return'))
            and s['daily']['close_raw']>s['daily']['open_raw'] and s['daily']['day_return']>0
            and s['daily']['open_raw']<s['daily']['close_raw']/(1+s['daily']['day_return'])]
        turning=len(points)>=3 and points[-1]['day']==day and all(conditions.numeric(p.get('value')) for p in points[-3:]) and points[-3]['value']<points[-2]['value'] and points[-1]['value']<points[-2]['value']
        if '分歧到二分' not in result and turning and recovered and conditions.numeric(ma) and conditions.numeric(close) and close>ma:
            peer=recovered[0]['symbol'];low=daily.get('low_raw')
            result['分歧到二分']=dict(
                application=dict(premise=f'巡天假设：{board["name"]}有延续梯队，本次回落可能是分歧，并非已确认首次大分歧。',
                    recognition=f'未来看{symbol}守住已知昨低{low}且{peer}出现实际承接回流。',
                    action='认法后才拟先手；未确认不按主线加仓。',invalidation='核心失守且无同组承接，则放弃分歧回流解释。'),
                evidence=[f'{symbol}{height}板且在MA10上；{peer}低开形态后收涨；板块强度{points[-3]["value"]:.0f}→{points[-2]["value"]:.0f}→{points[-1]["value"]:.0f}。'],
                counterevidence=['强度下降也可能是退潮；仅观察组，未证新催化。'],
                unconfirmed=['首次/主线属性是巡天待证解释；既有业务材料不是新增催化。'])
            ratio=volume.get('turnover_ratio60')
            if conditions.numeric(ratio):result['分歧到二分']['evidence'].append(f'股票样本量比60日中位数={ratio:.2f}，仅量能背景。')
            reason=leader.get('supplier_reason_raw')
            if reason:result['分歧到二分']['evidence'].append('来源事由标签：'+reason.split('；',1)[0][:24]+'；非已确认新催化。')
            if recovered[0].get('financial',{}).get('not_dragging') is False:
                result['分歧到二分']['counterevidence'].append(f'{peer}业绩不合格，仅观察承接。')
        # A known limit-up close, equal opening price and lower intraday low support
        # opening at the limit, opening the board, then closing back; no minute is inferred.
        if height and all(conditions.numeric(daily.get(k)) for k in ('open_raw','low_raw','close_raw')) and daily['open_raw']==close and daily['low_raw']<close:
            refill.append((len(peers),dict(
                application=dict(premise=f'巡天假设：{board["name"]}的{symbol}可作候选核心，回封后或有低身位跟随。',
                    recognition=f'未来须见{symbol}实际封回及{others}承接；昨日形态不触发明日订单。',
                    action='仅在跟随仍可买且结构有效时拟分支，封死不追。',invalidation='核心不封回或跟随不响应，则放弃补票解释。'),
                evidence=[f'{symbol}{height}板：开{daily["open_raw"]}、低{daily["low_raw"]}、收{close}；日线支持开板后收回，无分钟时刻。',f'同复盘组低身位：{others}。'],
                counterevidence=['同标签不证明同催化链；高身位易兑现，跟随当前已涨停。'],
                unconfirmed=['当前核心与联动属于巡天假设；不能沿用历史股票、日期或买点。'])))
    if refill:result['补票']=max(refill,key=lambda r:r[0])[1]
    return result


def assess_templates(context,external,cutoff,*,path=None):
    """Keep method-source ambiguity separate from our own dated applications."""
    path=Path(path) if path else HERE/'带教/剧本库.jsonl'
    if not path.exists():return []
    templates=[]
    for line in path.read_text('utf-8-sig').splitlines():
        if not line.strip():continue
        t=json.loads(line)
        if t.get('record_type')!='template':continue
        times=[t.get('template_formed_at'),t.get('interpretation_available_at'),t.get('source_latest_at')]
        times.extend(q.get('published_at') for q in t.get('source_quotes',[]))
        if any(not v or datetime.fromisoformat(v)>cutoff for v in times):continue
        templates.append(t)
    day=context['day'];env=context.get('environment',{})
    bank=next((r for r in external.get('bank_technology',{}).get('rows',[]) if r['symbol']=='SZ399986' and r['market_date']==day),{})
    tech=next((r for r in external.get('bank_technology',{}).get('rows',[]) if r['symbol']=='SH000993' and r['market_date']==day),{})
    gaps={
        '周五新题材':['本轮新启动、催化、位置和股性证据不足；日期本身不产生机会'],
        '周五拉、周一一字':['轮动市、传媒周五拉与周末发酵未确认'],
        '分歧到二分':['当前延续结构、分歧与回流证据不足'],
        '一周节奏':['尚无支持本周节奏的对应事实；历史周路径仅例示'],
        '跷跷板':['科技与情绪抱团的竞争关系、抱团对象未确认'],
        '银行节点':['缺同日银行与科技分化观察'],
        '救市只托':['只有救市且无进攻理由未确认；ETF份额不能证明资金身份'],
        '单边下跌日':['弱势背景未确认'],
        '急杀后企稳':['次早消息扰动及落地预期缺当时来源'],
        '地板反核/翘板':['当前候选的触跌停/连续地板及回升证据不足，历史案例不限定对象'],
        '弱转强':['当前节点/核心假设及相对事前预期的转强证据不足'],
        '抱团瓦解':['抱团对象、资历、板块支撑和指数未见底判断未确认'],
        '抱团出货':['穿越叙事、异动监管期限和具体对象未确认'],
        '解套剧本':['当前追入参考价与后续价格检验尚未对齐，不要求老师当天点名'],
        '政策底到市场底':['当时可见的政策出手原文及次日涨停对照缺失'],
        '对标历史节点':['环境与结构可比口径未定义，不能仅凭图形相似'],
        '补票':['当前核心回封与同方向跟随证据不足，历史案例不限定对象'],
        '第二个加强题材':['现有事件不能直接等同第一/第二加强，尚缺可反证的顺序解释'],
        '焚诀':['大跌中表态、轮动未涨方向或新催化未确认；普通上涨不作替代'],
        '高开砸再吸':['已有被拉先手的成本、上涨与可卖仓位未确认'],
    }
    evidence={name:[] for name in gaps};pending={name:[] for name in gaps};excluded={}
    rotation=closed_rotation_note(context,cutoff)
    if rotation:
        for name in ('周五拉、周一一字','焚诀'):evidence[name].append(rotation)
        gaps['周五拉、周一一字']=['传媒方向整体拉升与周末发酵未确认；观察股上涨不等于整板走强']
        pending['周五拉、周一一字']=['周一一字及其他轮动方向开得差，须当时实际观察']
        gaps['焚诀']=['大跌表态的对象、轮动未涨方向或新催化未确认；弱势轮动描述不替代表态']
    friday=datetime.fromisoformat(day).weekday()==4
    for name in ('周五新题材','周五拉、周一一字'):
        if friday:evidence[name].append('交易日为周五；仅日期成立')
        else:excluded[name]='该交易日不是周五启动/拉升日'
    producer_states=context.get('rule29',{}).get('mainline_facts',[])
    starts=[r['name'] for r in producer_states if r.get('state')=='启动']
    if starts:evidence['周五新题材'].append('生产者启动标签：'+'、'.join(starts[:3])+'；作为巡天解释线索，非确认结论')
    if conditions.numeric(bank.get('change_pct')) and conditions.numeric(tech.get('change_pct')) and bank['change_pct']*tech['change_pct']<0:
        gaps['银行节点']=[]
        evidence['银行节点']=[f"第3项：同日银行{'涨' if bank['change_pct']>0 else '跌'}、科技{'涨' if tech['change_pct']>0 else '跌'}"]
        pending['银行节点']=['资金联动因果与明日节点未知']
    if conditions.numeric(env.get('hs300_vs_ma20')) and env['hs300_vs_ma20']<0 and conditions.numeric(tech.get('change_pct')) and tech['change_pct']<0:
        gaps['单边下跌日']=[];evidence['单边下跌日']=['第3项：沪深300在MA20下、科技跌']
        pending['单边下跌日']=['仅支持已见弱势背景；明日是否单边、快跌或慢跌未知']
    # These source lines support an assessment, not proof that other traders broke even.
    for line in context.get('owner_teaching',{}).get('body','').splitlines():
        match=re.fullmatch(r'- (\S+)｜J｜消息ID：([^｜]+)｜(.+)',line.strip())
        if not match:continue
        published,source_id,text=match.groups()
        if published[:10]!=day or datetime.fromisoformat(published)>cutoff:continue
        if '追高' in text and any(word in text for word in ('解套','不见得说亏多少')):
            evidence['解套剧本'].append('J当日判断 '+source_id+'：'+text)
    account=context.get('account',{});lots=account.get('lots',[])
    holdings=account.get('positions',[]) or lots
    if not holdings:
        excluded['高开砸再吸']='账户空仓，没有已持先手可做T'
        for name in ('跷跷板','抱团瓦解'):evidence[name].append('账户空仓，无已有利润垫；不能据此识别抱团')
    else:
        quotes={r['symbol']:r for r in context.get('universe',[])}
        stocks={r['symbol']:r for r in context.get('rule29',{}).get('stock_observations',[])}
        padding_counts=[0,0];t_positions=[];t_sources=[]
        for sleeve,symbol in sorted({(r['sleeve'],r['symbol']) for r in holdings}):
            held=[r for r in lots if (r['sleeve'],r['symbol'])==(sleeve,symbol) and r['buy_day']<=day and r['quantity']>0]
            qty=sum(r['quantity'] for r in held);cost=sum(r['cost'] for r in held)
            quote=quotes.get(symbol,{});close=quote.get('close');ret=stocks.get(symbol,{}).get('daily',{}).get('day_return')
            if not qty or not conditions.numeric(close):continue
            padding=close*qty>cost
            padding_counts[0 if padding else 1]+=1
            if padding and conditions.numeric(ret) and ret>0:
                gaps['高开砸再吸']=[]
                t_positions.append(sleeve+'/'+symbol)
                if quote.get('source_id') and quote['source_id'] not in t_sources:t_sources.append(quote['source_id'])
                pending['高开砸再吸']=['明日高开及回落低吸须实际观察；只能对上述先手做T，不能据模板开新仓']
        for name in ('跷跷板','抱团瓦解'):
            evidence[name].append(f'已核持仓利润垫：{padding_counts[0]}有、{padding_counts[1]}无，其余未知；数量成本见第6项，抱团身份未确认')
        if t_positions:
            all_held={r['sleeve']+'/'+r['symbol'] for r in holdings}
            scope='全部已持先手，见第6项' if len(t_positions)>1 and set(t_positions)==all_held else '已持先手：'+'、'.join(t_positions)
            evidence['高开砸再吸']=[scope,'当日上涨且高于成本，次交易日T+1可卖','行情ID：'+'、'.join(t_sources)]
    applications=trader_applications(context,cutoff)
    for name,app in applications.items():
        gaps[name]=[];evidence[name]=app['evidence'];pending[name]=app['unconfirmed']
    assessed=[]
    for t in templates:
        name=t['name'];missing=gaps.get(name,['该模板的背景前提尚无可用判断口径'])
        status='不适用' if name in excluded else '有据假设，待认法' if name in applications else '前提待核' if missing else '背景支持，认法待核'
        assessed.append({**{k:t[k] for k in ('template_id','name','premise','recognition','action','invalidation','template_formed_at')},
            'position':t.get('position'),'match_status':status,'evidence':evidence.get(name,[]),
            'unconfirmed':([excluded[name]] if name in excluded else missing)+pending.get(name,[]),
            'source_ids':[q['source_id'] for q in t['source_quotes']]})
        history=t.get('evening_history',{})
        if history.get('available_at') and datetime.fromisoformat(history['available_at'])<=cutoff:
            assessed[-1]['evening_history']=history
        if name in applications:assessed[-1].update(application=applications[name]['application'],counterevidence=applications[name]['counterevidence'])
        elif status=='背景支持，认法待核' and name in ('银行节点','单边下跌日'):
            assessed[-1]['application']=(dict(premise='巡天假设：银行与科技分化，节点尚待验证。',recognition='未来看两者实际强弱是否继续分化。',
                action='未认法不提前当科技买点。',invalidation='两者转为同向则重估。') if name=='银行节点' else
                dict(premise='巡天假设：弱市需区分快跌和慢跌。',recognition='未来以实际路径确认，不能预设单边。',action='快慢两分支分别拟低吸，未匹配等待。',invalidation='出现与预设相反路径则作废。'))
            assessed[-1]['counterevidence']=['分化不证明因果，且非实时。' if name=='银行节点' else '收盘弱不等于次日单边。']
        elif status=='背景支持，认法待核' and name=='高开砸再吸':
            assessed[-1]['application']=dict(premise='巡天假设：已有可卖先手，可预设高开减、回落接的分支。',
                recognition='未来实际高开且出现回落机会才认法；只用已有可卖仓位。',action='先减后接遵守T+1；未高开不执行这条分支。',invalidation='不高开或结构破坏则放弃，不自动低吸。')
    return assessed


def select_templates(context,external,cutoff,*,path=None):
    return template_selection(assess_templates(context,external,cutoff,path=path))['templates']


def template_selection(assessed):
    eligible=[r for r in assessed if r['match_status'] in ('背景支持，认法待核','有据假设，待认法')]
    if any(r.get('evening_history') for r in assessed):
        def priority(row):
            history=row.get('evening_history',{})
            if history.get('group')=='前五候选':return (0,history['rank'])
            return (2 if history.get('group')=='历史不灵，慎用' else 1,0)
        selected=sorted(eligible,key=priority)[:5]
        caution=','.join(r['template_id'].rsplit('-',1)[-1] for r in assessed
            if r.get('evening_history',{}).get('group')=='历史不灵，慎用')
        status='巡天候选，非J观点；'+('不足3条；' if len(selected)<3 else '')
        if caution:status+='历史不灵，慎用 '+caution+'；'
        return dict(templates=selected,assessed=len(assessed),status=status+'未来认法未成立')
    selected=eligible[:5]
    return dict(templates=selected,assessed=len(assessed),
        status='巡天假设，非J观点：有据候选不足3条，不补凑' if len(selected)<3 else '巡天有据候选，非J观点；原例仅出处，假设可反证，未来认法未成立')


def formation_page(method,day):
    page=method.split('## 一页版：',1)[1].split('## 逐步展开',1)[0].strip().strip('-').strip()
    if day>='2026-11-12':
        heading='## 补：游资读盘的三层'
        supplement=method.split(heading,1)[1].split('\n## ',1)[0]
        page+='\n\n'+heading+supplement
    return page


def build_input(context,cutoff):
    """Eleven items only; overflow stops locally rather than dropping holdings."""
    day=context['day'];env=context.get('environment',{});packet=context.get('rule29',{})
    from .inputs import _calendar
    execute_day=next(d for d in _calendar() if d>day)
    rule=_file(HERE/'守则.md',cutoff);method=_file(HERE/'带教/剧本形成法.md',cutoff)
    if not rule or not method:raise ValueError('守则v2或形成法尚未可用')
    clauses=re.findall(r'^\d+\. .+$',rule,re.M)
    if len(clauses)!=12:raise ValueError('守则v2须有12条原文')
    rule='# 巡天交易员守则 v2\n'+'\n'.join(clauses)
    page=formation_page(method,day)
    source='close:'+day
    facts={k:env.get(k) for k in ('breadth','max_height','above_ma20_ratio')}
    facts.update(limit_up_count=env.get('up_count'),limit_down_count=env.get('down_count'))
    volume=packet.get('volume_reference',{})
    themes=[]
    for board,group,observations in observed_theme_groups(context):
        front=[{k:q.get(k) for k in ('symbol','name','close','amount5_mean_yuan','source_id')} for _,q in observations]
        core=[q for s,q in observations if board['name'] in s.get('recognized_in_observed_tags',[])]
        themes.append(dict(name=board['name'],strength=board['strength'],timing='后置，不是实时',
            core=[dict(symbol=r['symbol']) for r in core[:1]],core_basis='标签子集；空=未知',front=front,
            front_basis='复盘观察股；源序非排名',source='rule29:'+day+':daily'))
        if 'source_rank' in board:
            themes[-1].update(source_rank=board['source_rank'],selection='有当日复盘成分及证券行情的板块中，按原强度排序')
    account=context['account'];positions=holding_positions(account,cutoff)
    if day>='2026-11-11':
        for p in positions:
            p['next_session_sellable']=sum(lot['quantity'] for lot in account['lots']
                if lot['symbol']==p['symbol'] and lot['sleeve']==p['sleeve'] and lot['buy_day']<execute_day)
            if account['known_equity'] and p.get('market_value') is not None:
                p['closing_weight']=p['market_value']/account['known_equity']
    external=context.get('screenplay_background') or background(day,cutoff)
    reported=external.get('market_turnover_reported',{})
    feedback=style_feedback(context,cutoff)
    facts.pop('broken_limit_rate',None)
    facts['supplier_broken_board_rate']=(feedback or {}).get('values',{}).get('broken_board_rate') if (feedback or {}).get('day')==day else None
    jbody=context.get('owner_teaching',{}).get('body','');jlines=[]
    if '当日预案选读' in jbody:
        section=jbody.split('当日预案选读',1)[1].split('<!-- j-market-followup',1)[0]
        jlines=[line.strip() for line in section.splitlines() if line.startswith('- '+day) and '｜J｜' in line and
            any(word in line.rsplit('｜',1)[-1] for word in ('市场','指数','企稳','往上','往下'))][:5]
    if not jlines:jlines=['未知：本次没有可用的J当日市场观。']
    jlines=[re.sub(r'｜消息ID：[^｜]+','',line) for line in jlines]
    selection=template_research(template_selection(assess_templates(context,external,cutoff)),day,cutoff)
    rotation=closed_rotation_note(context,cutoff)
    needed=abnormal_symbols(context)
    abnormal=abnormal_background(needed,day,cutoff)
    data=dict(zip(KEYS,[dict(day=day,execute_day=execute_day,cutoff=cutoff.isoformat(),numbers=facts,source=source,
        broken_rate_basis='供应商申报；分母未知',**(dict(market_note=rotation) if rotation else {})),
        external.get('overnight',dict(nasdaq=None,sox=None,kospi=None,status='缺')),
        dict(index={k:env.get(k) for k in ('hs300_vs_ma20','chinext_vs_ma20','star50_vs_ma20')},
            turnover=dict(reported=reported,stock_sample=dict(day=day,amount_yuan=volume.get('turnover_yuan'),ratio60=volume.get('turnover_ratio60'),scope='现有沪深活跃股票样本',source='rule29.volume_reference',observed_at=volume.get('source_observed_at'))),
            support=external.get('etf_share_proxy'),bank=external.get('bank_technology'),
            margin=external.get('margin'),identity='ETF份额代理不等于国家队真实持仓',
            **(dict(daily_source=external['daily_background']) if external.get('daily_background') else {})),
        feedback or dict(status='未知：打法反馈尚未交付'),themes,
        dict(cash=account['cash'],equity=account['known_equity'],positions=positions,abnormal=abnormal,
            constraints='单股12%、主线30%、股票金额≤前5日日均成交额2%；T+1；同一纸面费用与0.1%滑点；禁家电新仓',
            monitors=['SH000001','SH000300','SZ399006','SH000688']+[r['symbol'] for r in (external.get('bank_technology') or {}).get('rows',[])]),
        reconciliation_brief(context.get('screenplay_reconciliation')),
        jlines,rule,page,selection]))
    if day>='2026-11-09':
        data['持仓成本']['constraints']='立场定总仓，试错10%、浮盈确认20%、核心连续两日30%、同线≤70%；T+1，无杠杆，单股金额≤前五日日均成交额2%。'
        data['懦弱成本']=(context.get('screenplay_reconciliation') or {}).get('missed_profit',{}).get('line','昨天及最近5个交易日少赚金额待核。')
    return data


def reconciliation_brief(report):
    if not report or not report.get('plan_id'):return dict(status='无上一份已执行剧本，旧预案不回填剧本')
    auction=report.get('auction_0925')
    return {**{k:report.get(k) for k in ('day','plan_id','matched','recognition_assessment','pnl','valuation','cowardice_cost','prudence_benefit','cowardice_status','week')},
        **{k:report[k] for k in ('order_review','positions_by_order','environment_horizons','unpriced_cowardice_orders','exposure_gap','sell_comparison') if report.get(k)},
        **({'挂单归因':report['order_design_review']} if report.get('order_design_review') else {}),
        **({'auction_0925':dict(columns=['代码','竞价价(元)','竞价成交额(元)'],
            rows=[[s,r['price'],r['amount_yuan']] for s,r in sorted(auction['rows'].items())],missing=auction['missing'])} if auction else {}),
        'execution':{k:len(v) for k,v in report['execution'].items()}}


def clause_members(clauses):
    return screenplay_conditions.clause_members(clauses)


def symbols(plan):
    result=set()
    for branch in branches(plan):
        result.update(m['symbol'] for m in clause_members(branch.get('recognition',[])+branch.get('invalidations',[])) if m['symbol']!=screenplay_conditions.MARKET)
        result.update(a['symbol'] for a in branch.get('actions',[]))
        result.update(branch.get('candidates',[]))
    return result


def branches(plan):
    result=list(plan.get('scenarios',[]))
    for p in plan.get('holding_branches',[]):
        for label in ('expected','better','worse'):
            result.append(dict(p[label],id=p['sleeve']+':'+p['symbol']+':'+label,holding=(p['sleeve'],p['symbol'])))
    return result


def _clauses(rows,allowed,*,required=False):
    return screenplay_conditions.validate(rows,allowed,FIELDS,required)


def validation_context(context,data):
    allowed={p['symbol'] for p in data['持仓成本']['positions']}
    allowed.update(r['symbol'] for t in data['前三题材'] for r in t['core']+t['front'] if r.get('symbol'))
    account={k:context['account'].get(k) for k in ('positions','lots','known_equity','last_decision')}
    sources=list(context.get('rule29',{}).get('source_ids',[]))
    sources.extend(ref for p in data['持仓成本']['positions'] for plan in p.get('entry_plans',[]) for ref in plan.get('source_refs',[]))
    return dict(questions=[],active_cards=[],candidates=[],
        day=context['day'],policy_version=policy29.VERSION,account=account,
        universe=[r for r in context['universe'] if r['symbol'] in allowed],
        restrictions=context['restrictions'],materials={},rule29={'source_ids':list(dict.fromkeys(sources))})


def validate(body,context,data,*,daily=False,partial_conditions=False):
    from .decisions import validate as validate_actions
    if not isinstance(body,dict):raise ValueError('剧本须为JSON对象')
    story=body.get('story',[])
    if not isinstance(story,list) or not story or len(story)>5 and not partial_conditions or not all(isinstance(r,dict) and set(r)=={'fact','inference'} for r in story):raise ValueError('故事须≤5句并分开事实与推测')
    for key in ('bullish','bearish'):
        if not isinstance(body.get(key),list) or len(body[key])<2:raise ValueError('看多看空各至少两条理由')
    if not body.get('stance') or not body.get('revision_reason'):raise ValueError('缺立场或修订理由')
    body=copy.deepcopy(body)
    scenarios=body.get('scenarios',[])
    if daily:
        source_ids={r['symbol']:r['source_id'] for t in data['前三题材'] for r in t['front'] if r.get('source_id')}
        for scenario in scenarios:
            for i,row in enumerate(scenario.get('actions',[])):
                if not isinstance(row,list):continue
                if len(row)!=12 or row[0] not in source_ids:raise ValueError('买单须用12列及可见front股票')
                symbol,sleeve,action,entry,weight,theme,start,end,limit,when,reason,exit_plan=row
                scenario['actions'][i]=dict(symbol=symbol,sleeve=sleeve,action=action,entry_type=entry,
                    target_weight=weight,theme_id=theme,reason=reason,deviation_reason=reason,
                    source_refs=[source_ids[symbol]],exit_plan=exit_plan,
                    execution=dict(type='limit',start=start,end=end,limit_price=limit,when=when,basis=reason))
    if not 1<=len(scenarios)<=3 or len({r['id'] for r in scenarios})!=len(scenarios):raise ValueError('剧本须为1–3个不同编号')
    if any(not conditions.numeric(s.get('probability')) or not 0<=s['probability']<=100 for s in scenarios) or abs(sum(s['probability'] for s in scenarios)-100)>1e-8:raise ValueError('剧本概率之和须100')
    if any(not s.get('premise') for s in scenarios):raise ValueError('剧本缺前提')
    if daily:
        if len(scenarios)<2:raise ValueError('每日预案须有2–3个市场或题材剧本')
        stocks={r['symbol'] for r in context['universe'] if r.get('kind')=='stock' and not policy29.is_etf(r['symbol'])}
        for scenario in scenarios:
            buys=[a for a in scenario.get('actions',[]) if a.get('action') in ('buy','add')]
            completed=body.get('default_completion',{}).get('policy')=='v31-supp8'
            minimum=0 if scenario.get('default_no_buy') else 1 if completed else 3
            if not minimum<=len(stocks.intersection(a.get('symbol') for a in buys))<=(25 if completed else 5):
                raise ValueError(f"剧本 {scenario['id']} 须挂3–5只不同的候选个股")
            if any(not conditions.numeric(a.get('target_weight')) or not (0<a['target_weight']<=.12 if completed else .05<=a['target_weight']<=.12) for a in buys):
                raise ValueError('每日候选目标仓位须5–12%')
            if any('exit_plan' in a and not (isinstance(a['exit_plan'],str) and a['exit_plan'].strip()) for a in buys):
                raise ValueError('候选卖法不能为空')
    held={(p['sleeve'],p['symbol']) for p in context['account'].get('positions',[])}
    hs=body.get('holding_branches',[])
    if {(p['sleeve'],p['symbol']) for p in hs}!=held:raise ValueError('持仓三分支须逐只覆盖')
    if any(any(not p.get(k) for k in ('expected','better','worse')) for p in hs):raise ValueError('持仓缺符合/超/不及预期分支')
    if not body.get('unmatched',{}).get('plan') or not body['unmatched'].get('buy_when'):raise ValueError('对不上号须写出现什么就买')
    context=validation_context(context,data)
    allowed={r['symbol'] for r in context['universe']}|set(data['持仓成本']['monitors'])
    holds=[dict(symbol=p['symbol'],sleeve=p['sleeve'],action='hold',target_weight=p['market_value']/context['account']['known_equity'],
        reason='持仓按三分支执行',stop_loss='按剧本失效',take_profit='按剧本动作',waiting_for='认法确认') for p in context['account'].get('positions',[])]
    result=body
    for local_key in ('market_changes','changed_market_branches','revision_id'):
        result.pop(local_key,None)
    for b in branches(result):
        if partial_conditions and b.get('uncompiled') and not b.get('actions') and b.get('uncompiled_reason'):continue
        _clauses(b.get('recognition'),allowed,required=True);_clauses(b.get('invalidations',[]),allowed)
        if not b.get('holding') and not b.get('invalidations') and not (partial_conditions and not b.get('actions')) and body.get('default_completion',{}).get('policy')!='v31-supp8':raise ValueError('每个剧本须明确可观测失效条件')
        actions=b.get('actions')
        if not isinstance(actions,list):raise ValueError('剧本缺动作数组；等待写空数组')
        if any(a.get('symbol') not in allowed for a in actions):raise ValueError('动作不在本次输入名单')
        from .t_orders import normalize as normalize_t
        t_actions=[normalize_t(a) for a in actions if a.get('action')=='做T']
        if any((a['sleeve'],a['symbol']) not in held for a in t_actions):raise ValueError('做T须来自已有持仓')
        full=copy.deepcopy([a for a in actions if a.get('action')!='做T'])
        for a in full:
            if (data.get('今日事实') or {}).get('execute_day','')>='2026-11-12':
                from .order_review import short_cycle
                short_cycle(a)
            for k,v in dict(stop_loss='按剧本失效',take_profit='按剧本动作',waiting_for='等待认法',source_refs=[],references=[]).items():a.setdefault(k,v)
        keys={(a['sleeve'],a['symbol']) for a in full}
        full.extend(a for a in holds if (a['sleeve'],a['symbol']) not in keys)
        normalized=validate_actions(dict(actions=full,diary=['剧本初稿。','认法后执行。','未知继续等待。'],yesterday_reflection='先对账后写新剧本。'),context)['actions']
        for a in normalized:
            if any(p['field'] not in FIELDS for key in ('when','valid_when','void_when') for p in conditions.iter_predicates(a.get('execution',{}).get(key,[]))):
                raise ValueError('条件单也不得用KPL后置强度作实时认法')
        b['actions'][:]=[a for a in normalized if (a['sleeve'],a['symbol']) in keys]+t_actions
    result.update(actions=holds,diary=[r['fact']+'；推测：'+r['inference'] for r in story],
        yesterday_reflection='先核对上一份剧本的匹配、认法、执行和盈亏。',screenplay=True)
    return result


def install_state(s,answer,day,at,identity,validation):
    if (s.get('screenplay_plan') or {}).get('id')==identity:return
    for o in s['orders']:
        if o['status']=='pending' and o.get('screenplay_id'):o.update(status='superseded',reason='screenplay_revision')
    if not s.get('screenplay_plan') or s['screenplay_plan']['day']!=day:
        s['screenplay_start']={k:copy.deepcopy(v) for k,v in s.items() if not k.startswith('screenplay_')}
        s['screenplay_events']=[];s['screenplay_observations']={};s['screenplay_log']=[]
        s['screenplay_versions']=[]
    s['screenplay_plan']=dict(copy.deepcopy(answer),id=identity,day=day,installed_at=at)
    s.setdefault('screenplay_versions',[]).append(copy.deepcopy(s['screenplay_plan']))
    s['screenplay_validation']=validation
    s['screenplay_branch_state']={}


def _matches(clauses,observations,day,at,*,any_clause=False):
    return screenplay_conditions.match(clauses,observations,day,at,any_clause)


def branch_invalidation(b,state,observations,day,visible,position_policy):
    if state.get('invalid'):return True
    rules=b.get('invalidations',[])
    invalid=_matches(rules,observations,day,visible,any_clause=True)
    if rules and position_policy:
        last=max(c['until'] for c in screenplay_conditions.leaf_clauses(rules))
        if visible.strftime('%H:%M')==last and invalid is not None:
            state['invalidation_at_end']=invalid
        if visible.strftime('%H:%M')>last and 'invalidation_at_end' in state:
            return state['invalidation_at_end']
    return invalid


def check_pending_order(s,order,visible):
    plan=s.get('screenplay_plan') or {}
    if not order.get('screenplay_id') or order['execute_day']<'2026-11-11':return True
    branch_id=order['screenplay_branch']
    branch=next((b for b in branches(plan) if b['id']==branch_id),None)
    state=s.get('screenplay_branch_state',{}).get(branch_id,{})
    valid_plan=order['screenplay_id']==plan.get('id') and order['execute_day']==plan.get('day')
    invalid=(branch_invalidation(branch,state,s.get('screenplay_observations',{}),plan['day'],visible,
                                 plan.get('position_policy')) if branch and valid_plan else None)
    order['invalidation_check']=dict(branch=branch_id,at=visible.isoformat(),invalid=invalid)
    if invalid is True:
        order.update(status='void',reason='screenplay_invalidated',voided_at=visible.isoformat(),actual_quantity=0.)
    elif invalid is None:
        order['reason_pending']='screenplay_invalidation_data_missing'
    return invalid is False


def observe(ledger,s,event,visible,*,batch=None):
    from . import stance_positions
    plan=s.get('screenplay_plan')
    if not plan or plan['day']!=event['day']:
        executions=[o.get('execution',{}) for o in s.get('orders',[]) if o.get('status')=='pending' and o.get('execute_day')==event['day']]
        executions.extend(ex for p in s.get('t_plans',{}).values() if p['day']==event['day'] and p['status'] in ('pending','first_filled') for ex in p['request']['execution'].values())
        if not any(isinstance(row,dict) and ('conditions' in row or 'members' in row or 'any_of' in row) for ex in executions for role in ('when','valid_when','void_when','gates') for row in ex.get(role,[])):return
        plan=dict(day=event['day'],constant_fields={},scenarios=[],holding_branches=[])
        if s.get('screenplay_observation_day')!=event['day']:s['screenplay_observations']={};s['screenplay_events']=[]
    s['screenplay_observation_day']=event['day']
    if plan.get('narrative') and event.get('kind')=='quote':
        return  # Named minute gates use completed bars, or actual auction/open/close points.
    obs=s.setdefault('screenplay_observations',{})
    events=s.setdefault('screenplay_events',[])
    for item in batch if batch is not None else [event]:
        if item['day']!=plan['day'] or datetime.fromisoformat(item['end_at'])>visible:raise ValueError('行情批次含跨日或尚未走完的栏')
        from .recognition import observe as recognize_observation
        obs[item['symbol']]=recognize_observation(obs.get(item['symbol']),item,plan.get('constant_fields',{}).get(item['symbol']))
        if not any((e['symbol'],e['end_at'],e['kind'],e.get('can_match'))==(item['symbol'],item['end_at'],item['kind'],item.get('can_match')) for e in events):
            saved=copy.deepcopy(item)
            if batch:saved['batch_visible_at']=visible.isoformat()
            events.append(saved)
    states=s.setdefault('screenplay_branch_state',{});all_branches=branches(plan)
    recognized=[]
    for b in all_branches:
        state=states.setdefault(b['id'],{})
        if b.get('uncompiled'):
            state['recognition_status']='uncompiled'
            continue
        invalid=branch_invalidation(b,state,obs,plan['day'],visible,stance_positions.active(s))
        state['validity_status']='unknown' if invalid is None else 'invalid' if invalid else 'valid'
        if invalid is True:
            state['invalid']=True
            for evidence in s.get('core_validation_days',{}).values():
                if evidence.get(plan['day'],{}).get('branch')==b['id']:evidence.pop(plan['day'])
            for o in s['orders']:
                if o['status']=='pending' and o.get('screenplay_id')==plan['id'] and o.get('screenplay_branch')==b['id']:
                    o.update(status='void',reason='screenplay_invalidated',voided_at=visible.isoformat())
            for parent in s.get('t_plans',{}).values():
                if parent.get('screenplay_id')==plan['id'] and parent.get('screenplay_branch')==b['id'] and parent['status'] in ('pending','first_filled'):
                    parent.update(status='partial_cancelled' if parent['fills'] else 'cancelled',reason='screenplay_invalidated',closed_at=visible.isoformat())
        if state.get('invalid') or invalid is None:continue
        met=_matches(b['recognition'],obs,plan['day'],visible)
        if met is not None:state['recognition_evaluated']=True
        if met is True:
            state['conditions_seen']=True
            recognized.append(b)
    scenario_hits=[b for b in recognized if not b.get('holding')]
    if len(scenario_hits)>1:
        choice=plan.get('overlap_choice') or {}
        selected=choice.get('choose') if {b['id'] for b in scenario_hits}==set(choice.get('branches',[])) else None
        s['screenplay_match_status']='overlap_choice' if selected else 'ambiguous'
        recognized=[b for b in recognized if b.get('holding') or b['id']==selected]
    if plan['day']>='2026-11-13':
        # A broad hold range can still match after a confirmed pressure rejection.
        exits={b['holding'] for b in recognized if b.get('holding') and
               any(a['action'] in ('sell','reduce') for a in b['actions'])}
        recognized=[b for b in recognized if b.get('holding') not in exits or
                    any(a['action'] in ('sell','reduce') for a in b['actions'])]
    targets={}
    for b in recognized:
        for a in b['actions']:
            signature=(a['action'],compact({k:a[k] for k in ('sequence','quantity','execution')})) if a['action']=='做T' else (a['action'],a['target_weight'])
            targets.setdefault((a['sleeve'],a['symbol']),set()).add(signature)
    conflicting={key for key,values in targets.items() if len(values)>1}
    if conflicting:
        s['screenplay_match_status']='conflicting_actions'
        recognized=[b for b in recognized if not any((a['sleeve'],a['symbol']) in conflicting for a in b['actions'])]
    for b in recognized:
        if b.get('holding') and sum(x.get('holding')==b['holding'] for x in recognized)>1:continue
        state=states[b['id']]
        if state.get('activated'):continue
        if not b.get('holding') and any(states.get(x['id'],{}).get('activated') and not states[x['id']].get('invalid') for x in all_branches if not x.get('holding')):continue
        state.update(matched=True,activated=True,at=visible.isoformat())
        s['screenplay_log'].append(dict(branch=b['id'],at=visible.isoformat(),observations=copy.deepcopy(obs)))
        for i,a in enumerate(b['actions']):
            if a['action']=='做T':
                from .t_orders import install
                identity=plan['id']+':'+b['id']+':T:'+str(i)
                try:
                    parent=install(s,identity,visible.isoformat(),plan['day'],a)
                    parent.update(screenplay_id=plan['id'],screenplay_branch=b['id'])
                except ValueError as error:s['screenplay_log'].append(dict(branch=b['id'],at=visible.isoformat(),t_plan=identity,rejected=str(error)))
                continue
            order=dict(copy.deepcopy(a),id=plan['id']+':'+b['id']+':'+str(i),decision_id=plan['id'],
                screenplay_id=plan['id'],screenplay_branch=b['id'],execute_day=plan['day'],decided_at=visible.isoformat(),
                status='pending',rules_version='screenplay-v2',budget_equity=ledger._view(s,plan['day'])['known_equity'])
            if a.get('ticket_id'):
                order['id']=plan['id']+':'+a['ticket_id']
                previous=next((o for o in s['orders'] if o['id']==order['id']),None)
                if previous:
                    if previous.get('reason')!='screenplay_invalidated' or previous['status']!='void':continue
                    if plan.get('compiler_rule_day',plan['day'])<'2026-11-12':
                        previous.clear();previous.update(order)
                        continue
                    order['id']+=':'+b['id']
                    if any(o['id']==order['id'] or (o.get('ticket_id')==a['ticket_id'] and o.get('decision_id')==plan['id']
                           and o['status'] in ('pending','filled')) for o in s['orders']):continue
            if a['action'] in ('buy','add'):
                if plan.get('compiler_rule_day',plan['day'])>='2026-11-12':
                    order.update(holding_cycle='短线',buy_reason=a.get('reason'))
                order['screenplay_context']=dict(day=plan['day'],**{k:copy.deepcopy(b[k]) for k in
                    ('premise','recognition','invalidations') if b.get(k)})
            s['orders'].append(order)
    stance_positions.record_validations(s,[b for b in recognized if states[b['id']].get('activated')],plan['day'],visible.isoformat())
    stance_positions.checkpoint(ledger,s,visible)
    if plan.get('position_policy',{}).get('entry_price_rule'):
        from .entry_pricing import trigger
        trigger(s,batch if batch is not None else [event],visible)


def revision_input(s,at):
    plan=s['screenplay_plan'];bs=branches(plan)
    fields=('symbol','sleeve','action','target_weight','entry_type','theme_id','source_refs','execution')
    fields+=tuple(k for k in ('exit_plan','exit_conditions') if any(a.get(k) for b in bs for a in b['actions']))
    def brief_action(a):
        return [a.get(k) for k in fields]
    brief=[dict(**{k:b[k] for k in ('id','probability','premise','recognition','invalidations') if k in b},
        actions=[brief_action(a) for a in b['actions']]) for b in bs]
    used={}
    for branch in bs:
        for member in clause_members(branch.get('recognition',[])+branch.get('invalidations',[])):
            used.setdefault(member['symbol'],set()).update(p['field'] for p in member['conditions'])
    facts={symbol:dict(time=o['end_at'],facts={k:o['facts'].get(k) for k in used.get(symbol,set())})
        for symbol,o in s.get('screenplay_observations',{}).items() if symbol in used}
    entries={plan['id']+':'+b['id']+':'+str(i):(b['id'],i,a) for b in bs for i,a in enumerate(b['actions'])}
    holds=[]
    for lot in s['lots']:
        row=dict(symbol=lot['symbol'],sleeve=lot['sleeve'],quantity=lot['quantity'],
            cost=lot['cost']/lot['quantity'] if lot['quantity'] else None,buy_day=lot['buy_day'])
        plans=entry_plans([lot],at)
        reference=entries.get(lot.get('origin',{}).get('id'))
        if plans and reference and all(plans[0].get(k)==reference[2].get(k) for k in ('exit_plan','exit_conditions')):
            row['entry_ref']=dict(script=reference[0],action_index=reference[1])
        elif plans:
            if plans[0]['quantity']==row['quantity']:plans[0].pop('quantity')
            if plans[0].get('cost')==row['cost']:plans[0].pop('cost')
            if plans[0].get('day')==row['buy_day']:plans[0].pop('day')
            row['entry_plans']=plans
        holds.append(row)
    return dict(at=at.isoformat(),action_fields=fields,scripts=brief,market=facts,cash=s['cash'],
        missing=sorted(set(used)-set(facts)),holds=holds)


MARKET_REVISION_SYSTEM='''盘中均未匹配。只改未执行市场分支的前提、认法和失效，沿用其个股条件单、持仓和仓位。分支序号从0起，原条件行=[起,止,标的,条件组]，条件=[field,op,value]。报价带交易所时间，未列即未知。输出JSON {updates:[{index,premise,recognition,invalidations}],revision_reason}。两组条件均为[{at,until,symbol,conditions:[{field,op,value}]}]，时刻HH:MM，从当前时点起生效。只用列出的标的和可见依据；认法全满足，失效任一满足。证据不足可给空updates并说明理由。'''


def market_revision_input(state,at,*,review_active=False):
    """Reference the saved orders so their lot and exit details stay in the book."""
    scripts=state['screenplay_plan']['scenarios']
    payload=dict(at=at.isoformat(),branches=[],quotes={})
    watched=set()
    for index,branch in enumerate(scripts):
        branch_state=state.get('screenplay_branch_state',{}).get(branch['id'],{})
        active=branch_state.get('activated')
        if active and (not review_active or branch_state.get('invalid')):continue
        names=sorted(set(branch.get('candidates',[]))|{a['symbol'] for a in branch['actions']})
        gates=[c for key in ('recognition','invalidations') for c in branch[key]]
        monitors=sorted({m['symbol'] for m in clause_members(gates)})
        payload['branches'].append(dict(index=index,candidates=names,monitors=monitors))
        if active:payload['branches'][-1].update(activated=True,matched_at=branch_state.get('at'))
        watched.update(names+monitors)

    observations=state.get('screenplay_observations',{})
    for symbol in sorted(watched):
        obs=observations.get(symbol)
        if obs:
            fields={'price','gap_pct'}|{p['field'] for b in scripts for k in ('recognition','invalidations')
                    for c in clause_members(b[k]) if c['symbol']==symbol for p in c['conditions']}
            values={k:obs['facts'][k] for k in sorted(fields) if obs['facts'].get(k) is not None}
            if symbol==screenplay_conditions.MARKET:
                values['limit_count_missing']=obs['facts'].get('limit_count_missing','未知')
            payload['quotes'][symbol]=[obs['end_at'],values]
    for row in payload['branches']:
        branch=scripts[row['index']]
        row['premise']=branch['premise']
        for key in ('recognition','invalidations'):
            clauses=[copy.deepcopy(c) if 'clock_only' in c or 'any_of' in c or 'members' in c or 'mode' in c or 'duration_minutes' in c or any('value_field' in p for p in c['conditions']) else [c['at'],c['until'],c['symbol'],[[p['field'],p['op'],p['value']] for p in c['conditions']]]
                     for c in branch[key]]
            row[key]=clauses
    return payload


def market_revision_answer(body,payload,plan,point):
    updates=body.get('updates')
    if not isinstance(updates,list) or not isinstance(body.get('revision_reason'),str) or not body['revision_reason'].strip():
        raise ValueError('盘中修订须列出分支改动和理由')
    available={r['index']:r for r in payload['branches']}
    changes={};guards={}
    for update in updates:
        if isinstance(update,dict) and set(update)=={'index','invalidations'} and '模板23' in payload:
            index=update['index']
            row=available.get(index) if type(index) is int else None
            if not row or not row.get('activated'):raise ValueError('新增失效只用于已启动分支')
            conditions=update['invalidations']
            _clauses(conditions,set(row['candidates']+row['monitors']),required=True)
            if any(c['at']<point for c in screenplay_conditions.leaf_clauses(conditions)):raise ValueError('新增失效不得倒填')
            guards[plan['scenarios'][index]['id']]=conditions
            available.pop(index)
            continue
        if not isinstance(update,dict) or set(update)!={'index','premise','recognition','invalidations'}:
            raise ValueError('市场修订只接受分支序号、前提、认法和失效')
        index=update['index']
        if type(index) is not int or index not in available or not isinstance(update.get('premise'),str) or not update['premise'].strip():
            raise ValueError('修订须引用本次可改分支并写明前提')
        row=available.pop(index)
        if row.get('activated'):raise ValueError('已启动分支只可追加未来失效条件')
        symbols=set(row['candidates']+row['monitors'])
        change={'premise':update['premise']}
        for key in ('recognition','invalidations'):
            clauses=update[key]
            _clauses(clauses,symbols,required=True)
            if any(c['at']<point for c in screenplay_conditions.leaf_clauses(clauses)):raise ValueError('修订认法不能倒填到检查点之前')
            change[key]=clauses
        changes[plan['scenarios'][index]['id']]=change
    return dict(market_changes=changes,base_id=plan['id'],base_revision=plan.get('revision_id'),
                revision_reason=body['revision_reason'],**({'active_guards':guards} if guards else {}))


def revise(ledger,day,at,*,call,event=None):
    from . import decisions
    point=at.strftime('%H:%M')
    if (not event and point not in CHECKPOINTS) or day!=at.date().isoformat():return dict(status='outside_screenplay_checkpoint')
    with closing(sqlite3.connect(ledger.path)) as db:
        raw=db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()
    if not raw:return dict(status='no_screenplay')
    s=json.loads(raw[0]);plan=s.get('screenplay_plan')
    if event and s.get('known_at') and datetime.fromisoformat(s['known_at'])>at:
        s=ledger.snapshot(BOOK,at);plan=s.get('screenplay_plan')
    if not plan or plan['day']!=day:return dict(status='no_screenplay')
    if not event and any(s.get('screenplay_branch_state',{}).get(r['id'],{}).get('matched') and not s['screenplay_branch_state'][r['id']].get('invalid') for r in plan['scenarios']):return dict(status='screenplay_already_matched')
    slot='bellwether' if event else point
    purpose='screenplay-revision-'+slot;identity=day+':'+purpose
    with closing(sqlite3.connect(ledger.path)) as db:
        db.execute(decisions.SCHEMA)
        prior=db.execute('SELECT status,response_json,error FROM trader_model_calls WHERE purpose=? AND day=?',(purpose,day)).fetchone()
        if prior:
            if prior[0]!='complete':return dict(status=prior[0],reused=True,error=prior[2])
            answer=json.loads(prior[1])
        else:
            named=bool(plan.get('narrative'))
            if named:
                payload=market_revision_input(s,at,review_active=bool(event))
                if event:
                    payload['模板23']=event
                    payload['已匹配']=[{k:r[k] for k in ('branch','at')} for r in s.get('screenplay_log',[])]
            elif any(len(b['actions'])>1 for b in plan['scenarios']):
                # Legacy multi-order plans revise market gates by branch index.
                system=MARKET_REVISION_SYSTEM
                payload=market_revision_input(s,at)
                content=compact(payload)
            else:
                payload=revision_input(s,at)
                system=REVISION_SYSTEM
                content=compact(payload)
            with db:
                claimed=db.execute('INSERT OR IGNORE INTO trader_model_calls(purpose,day,requested_at,status,input_json) VALUES(?,?,?,?,?)',
                    (purpose,day,at.isoformat(),'started',compact(payload))).rowcount
            if not claimed:return dict(status='already_claimed',reused=True)
            try:
                if named:
                    from .named_screenplay import revise_market
                    answer,usage=revise_market(ledger.path.parent/'journal',day+'-'+slot.replace(':',''),payload,plan,point)
                else:
                    body,usage=decisions.measured_call(db,purpose,day,call,system,content)
                    if system==MARKET_REVISION_SYSTEM:
                        answer=market_revision_answer(body,payload,plan,point)
                    else:
                        data=s['screenplay_input'];context=s['screenplay_validation']
                        context=dict(context,account=ledger._view(s,day))
                        answer=validate(body,context,data)
                answer['made_at']=datetime.now(TZ).isoformat()
                with db:db.execute('UPDATE trader_model_calls SET status=?,response_json=?,usage_json=? WHERE purpose=? AND day=?',
                    ('complete',compact(answer),compact(usage),purpose,day))
            except Exception as error:
                failed_usage=decisions.failed_usage(db,purpose,day,error,locals().get('usage'))
                with db:db.execute('UPDATE trader_model_calls SET status=?,response_json=?,usage_json=?,error=? WHERE purpose=? AND day=?',
                    ('failed',compact(body) if 'body' in locals() else None,compact(failed_usage),str(error)[:600],purpose,day))
                return dict(status='failed',error=str(error))
    with ledger.write() as db:
        state=ledger._get(db,BOOK)
        installed=datetime.now(TZ).isoformat()
        if installed[:10]!=day or installed[11:19]>'15:00:00':return dict(status='revision_completed_after_session',reused=bool(prior))
        latest=db.execute("SELECT max(requested_at) FROM trader_model_calls WHERE day=? AND purpose LIKE 'screenplay-revision-%' AND status='complete'",(day,)).fetchone()[0]
        if latest and latest>at.isoformat() and 'market_changes' not in answer:return dict(status='superseded_by_later_revision',reused=bool(prior))
        if 'market_changes' in answer:
            current=state['screenplay_plan']
            if event and not answer['market_changes'] and not answer.get('active_guards'):
                return dict(status='complete',checkpoint=slot,reused=bool(prior),reason=answer['revision_reason'])
            if current.get('revision_id')==identity:return dict(status='complete',checkpoint=point,reused=True,reason=answer['revision_reason'])
            if (current['id'],current.get('revision_id'))!=(answer['base_id'],answer['base_revision']):
                return dict(status='superseded_by_later_revision',reused=bool(prior))
            statuses=state['screenplay_branch_state']
            if any(statuses.get(b['id'],{}).get('activated') and
                   ((not event and not statuses[b['id']].get('invalid')) or b['id'] in answer['market_changes']) for b in current['scenarios']):
                return dict(status='screenplay_matched_during_revision')
            for branch in current['scenarios']:
                if branch['id'] in answer['market_changes']:
                    branch.update(answer['market_changes'][branch['id']])
                    statuses.pop(branch['id'],None)
                if branch['id'] in answer.get('active_guards',{}) and not statuses.get(branch['id'],{}).get('invalid'):
                    branch['invalidations'].extend(answer['active_guards'][branch['id']])
            current.update(revision_id=identity,revision_reason=answer['revision_reason'],installed_at=installed,
                           changed_market_branches=list(answer['market_changes']))
            state['screenplay_versions'].append(copy.deepcopy(current))
        else:
            install_state(state,answer,day,installed,identity,state['screenplay_validation'])
        ledger._save(db,state,installed,'SCREENPLAY_REVISION')
    return dict(status='complete',checkpoint=point,reused=bool(prior),reason=answer['revision_reason'])


def evening_review(ledger,report,at,*,call):
    from . import decisions
    day=report['day']
    purpose='evening-review'
    system='根据纸面账本复盘当天剧本。用两句中文总结哪条认法有效或仍缺证据、下一次该等什么。仅输出 {"summary":"..."}，不得补造走势、成交或盈亏。'
    with closing(sqlite3.connect(ledger.path,timeout=30)) as db:
        db.execute(decisions.SCHEMA)
        state=json.loads(db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()[0])
        plan=state['screenplay_plan']
        payload=dict(accounting=reconciliation_brief(report),
                     scenarios=[{k:s[k] for k in ('id','premise','probability')} for s in plan['scenarios']],
                     recognition=report.get('recognition',[]))
        content=compact(payload)
        with db:
            claimed=db.execute('INSERT OR IGNORE INTO trader_model_calls(purpose,day,requested_at,status,input_json) VALUES(?,?,?,?,?)',
                (purpose,day,at.isoformat(),'started',content)).rowcount
        if not claimed:
            status,body,error=db.execute('SELECT status,response_json,error FROM trader_model_calls WHERE purpose=? AND day=?',(purpose,day)).fetchone()
            return dict(status=status,summary=json.loads(body)['summary']) if status=='complete' else dict(status=status,error=error)
        body=usage=None
        try:
            body,usage=decisions.measured_call(db,purpose,day,call,system,content)
            if not isinstance(body,dict) or not isinstance(body.get('summary'),str) or not body['summary'].strip():
                raise ValueError('复盘缺少文字结论')
            result=dict(status='complete',summary=body['summary'].strip())
        except Exception as error:
            usage=decisions.failed_usage(db,purpose,day,error,usage)
            result=dict(status='failed',error=str(error)[:600])
        with db:
            db.execute('UPDATE trader_model_calls SET status=?,response_json=?,usage_json=?,error=? WHERE purpose=? AND day=?',
                (result['status'],compact(body),compact(usage),result.get('error'),purpose,day))
    return result


def reconciliation(ledger,cutoff,*,day=None):
    """Compare missed or undersized decisions against the same executable book."""
    with closing(sqlite3.connect(ledger.path)) as db:
        raw=db.execute('SELECT state FROM books WHERE id=?',(BOOK,)).fetchone()
    s=json.loads(raw[0]) if raw else {}
    plan=s.get('screenplay_plan')
    if not plan or (day and plan['day']!=day):
        return dict(day=day,status='no_previous_screenplay',plan_id=None,matched=[],recognition_assessment={},
            execution={},pnl=None,cowardice_cost=None,prudence_benefit=None,cowardice_status='no_plan_to_assess')
    ids={p['id'] for p in s.get('screenplay_versions',[plan])}
    orders=[o for o in s['orders'] if o.get('screenplay_id') in ids]
    def bucket(o):
        reason=str(o.get('reason',o.get('reason_pending','')))+' '+str(o.get('prior_wait_reason',''))
        if o['status']=='filled':return 'executed'
        if 'T1' in reason or 'T_plus' in reason:return 'T+1'
        if any(word in reason for word in ('missing','unverified','not_qualified','fallback_auction_open_close_only')):return 'missing_data'
        if o.get('human_nonexecution') is True:return 'human_nonexecution'
        return 'rejected_or_unfilled'
    grouped={k:[o['id'] for o in orders if bucket(o)==k] for k in ('executed','T+1','missing_data','human_nonexecution','rejected_or_unfilled')}
    start=s.get('screenplay_start')
    close_marks=copy.deepcopy(s['marks'])
    for e in s.get('screenplay_events',[]):
        if e.get('point')=='close' and e.get('day')==plan['day'] and e.get('price') and e['observed_at']<=cutoff.isoformat():
            close_marks[e['symbol']]=dict(price=e['price'],day=e['day'],phase='close',known_at=e['observed_at'],source=e['source'])
    def missing_closes(lots):
        assets={lot['symbol'] for lot in lots}
        return sorted(symbol for symbol in assets if close_marks.get(symbol,{}).get('day')!=plan['day']
            or close_marks[symbol].get('phase') not in ('close','closing_auction'))
    missing=missing_closes(s['lots'])
    start_equity=ledger._view(start,plan['day'])['known_equity'] if start else None
    end_equity=ledger._view(dict(s,marks=close_marks),plan['day'])['known_equity'] if not missing else None
    pnl=round(end_equity-start_equity,2) if start_equity is not None and end_equity is not None else None
    result=dict(day=plan['day'],plan_id=plan['id'],matched=[r['branch'] for r in s.get('screenplay_log',[])],
        recognition=[dict(branch=r['branch'],at=r['at']) for r in s.get('screenplay_log',[])],
        execution=grouped,pnl=pnl,starting_equity=start_equity,ending_equity=end_equity,
        closing_marks={l['symbol']:close_marks[l['symbol']] for l in s['lots'] if l['symbol'] not in missing},
        valuation=('缺收盘价：'+'、'.join(missing)) if missing else '收盘权益差额',cowardice_cost=None,prudence_benefit=None,
        cowardice_status='no_explicit_human_nonexecution' if not grouped['human_nonexecution'] else 'pending_same_engine_estimate')
    result['recognition_assessment']={}
    def with_orders():
        if plan.get('compiler_rule_day',plan['day'])>='2026-11-12':
            from .order_review import attribute
            with closing(sqlite3.connect(ledger.path)) as db:
                receipts=[json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? AND day=? ORDER BY rowid',(BOOK,plan['day']))]
            attribute(s,result,receipts,close_marks)
            from .sell_reconciliation import exposure
            gap=exposure(s,result)
            if gap:result['exposure_gap']=gap
        return result
    if plan.get('author_call'):result['author_call']=plan['author_call']
    for branch in branches(plan):
        key=branch['id']
        state=s.get('screenplay_branch_state',{}).get(key,{})
        if state.get('matched'):
            outcome='later_invalidated' if state.get('invalid') else 'observed_conditions_matched'
        elif state.get('invalid'):outcome='invalid_before_match'
        elif state.get('conditions_seen'):outcome='conditions_met_not_activated'
        elif state.get('recognition_evaluated'):outcome='not_matched'
        else:outcome='insufficient_observations'
        result['recognition_assessment'][key]=outcome
    bold=bool(plan.get('position_policy'))
    correct={k for k,v in result['recognition_assessment'].items() if v=='observed_conditions_matched'}
    eligible=correct | ({k for k,v in result['recognition_assessment'].items() if v=='later_invalidated'}
                        if plan['day']>='2026-11-11' else set())
    if plan['day']=='2026-11-09' and ledger.mode=='paper':
        from .minute_reconciliation import reconcile
        return reconcile(ledger,s,result,close_marks,cutoff)
    if bold and not eligible and all(v!='insufficient_observations' for v in result['recognition_assessment'].values()):
        result.update(cowardice_cost=0.,prudence_benefit=0.,cowardice_status='no_confirmed_branch')
    if (grouped['human_nonexecution'] or bold and eligible) and start and s.get('screenplay_events'):
        # Copy the existing accounting inputs too (corporate actions, fees), not
        # just a list of prices. Only the temporary book is replayed.
        from .ledger import Ledger
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'books.sqlite';lock=Path(folder)/'lock';lock.mkdir()
            with closing(sqlite3.connect(ledger.path.as_uri()+'?mode=ro',uri=True)) as src,closing(sqlite3.connect(path)) as dst:
                src.backup(dst)
                with dst:dst.execute("UPDATE config SET value=? WHERE key='mode'",(json.dumps('rehearsal'),))
            trial=Ledger(path,ledger.calendar,mode='rehearsal',account_directory=lock)
            baseline=copy.deepcopy(start)
            baseline.update(screenplay_validation=s['screenplay_validation'],
                screenplay_observations={},screenplay_events=[],screenplay_log=[],screenplay_branch_state={})
            versions=iter(sorted(s.get('screenplay_versions',[plan]),key=lambda p:p['installed_at']));pending=next(versions,None)
            count=0;trial_trades=[]
            batches={}
            for e in s['screenplay_events']:
                visible=e.get('batch_visible_at',max(e['end_at'],e['observed_at']))
                batches.setdefault(visible,[]).append(e)
            if ledger.mode=='paper' and plan['day']>='2026-11-10':
                # The observation journal keeps recognition bars. Recover their
                # executable counterparts from the exact same live poll receipts.
                from .data.sources.live_market.native_minutes import polls
                observed={(e['source'],e['symbol'],e['end_at']):visible
                          for visible,items in batches.items() for e in items
                          if e.get('match_exclusion')=='completed_bar_observation_only'}
                saved={(e.get('source'),e['symbol'],e['end_at']) for e in s['screenplay_events'] if e.get('can_match')}
                watched={symbol for _,symbol,_ in observed}
                for _,items,_ in polls(plan['day'],cutoff,watched):
                    for item in items:
                        key=(item['source'],item['symbol'],item['end_at'])
                        if item.get('can_match') and key in observed and key not in saved:
                            batches[observed[key]].append(item)
                            saved.add(key)
            for visible,events in sorted(batches.items()):
                while pending and pending['installed_at']<=visible:
                    for o in baseline['orders']:
                        if o['status']=='pending' and o.get('screenplay_id') and o['screenplay_id']!=pending['id']:
                            o.update(status='superseded',reason='screenplay_revision')
                    baseline['screenplay_plan']=copy.deepcopy(pending)
                    if 'changed_market_branches' in pending:
                        for branch_id in pending['changed_market_branches']:baseline['screenplay_branch_state'].pop(branch_id,None)
                    else:baseline['screenplay_branch_state']={}
                    pending=next(versions,None)
                with trial.write() as db:trial._save(db,baseline,visible,'SCREENPLAY_COUNTERFACTUAL_START')
                # Retain real observation latency, including the rule that a
                # just-confirmed condition cannot fill in an earlier bar.
                replay=trial.settle_intraday(events,visible,portfolio_id=BOOK,replay=False)
                baseline=replay['portfolios'][BOOK];count+=len(replay['trades'])
                trial_trades.extend(replay['trades'])
            hypothetical=replay['portfolios'][BOOK]
            if bold:
                from .stance_positions import missed_buys
                with closing(sqlite3.connect(ledger.path)) as db:
                    actual_trades=[json.loads(r[0]) for r in db.execute('SELECT body FROM trades WHERE book=? AND day=?',(BOOK,plan['day']))]
                cost,rows=missed_buys(eligible,orders,hypothetical['orders'],actual_trades,trial_trades,close_marks,plan['day'])
                missing_orders=set(grouped['missing_data'])
                unpriced={o['id'] for o in orders if o['id'] in missing_orders and o.get('screenplay_branch') in eligible}
                filled={t['order_id'] for t in trial_trades if t['side']=='buy'}
                if unpriced-filled:cost=None
                result.update(cowardice_cost=cost,cowardice_status='same_engine_missing_buy_quantity_at_close' if cost is not None else '缺合格行情或收盘价，无法估算',
                              prudence_benefit=round(sum(v['prudence_benefit'] for v in rows.values()),2) if cost is not None else None,
                              missed_buys=rows,counterfactual_trades=count)
                return with_orders()
            if not missing and not missing_closes(hypothetical['lots']):
                # Same end marks for both paths; never substitute the day's high.
                hypothetical['marks']=close_marks
                difference=trial._view(hypothetical,plan['day'])['known_equity']-ledger._view(dict(s,marks=close_marks),plan['day'])['known_equity']
                result.update(cowardice_cost=max(0,difference),prudence_benefit=max(0,-difference),counterfactual_pnl_difference=difference,
                    cowardice_status='estimated_same_engine_same_fees_end_marks',
                    counterfactual_trades=count)
            else:result['cowardice_status']='missing_end_valuation'
    return with_orders()


def weekly(report,journal,day):
    monday=datetime.fromisoformat(day).date()-timedelta(days=datetime.fromisoformat(day).weekday())
    rows=[]
    for path in Path(journal).glob('*-screenplay-reconciliation.json'):
        if monday.isoformat()<=path.name[:10]<day:
            value=json.loads(path.read_text('utf8'))
            if value.get('plan_id'):rows.append(value)
    if report.get('plan_id'):rows.append(report)
    paired=[]
    for r in sorted(rows,key=lambda r:r.get('day','')):
        size=(r.get('author_call') or {}).get('input_bytes')
        if size is None:continue
        market=[v for k,v in r.get('recognition_assessment',{}).items() if ':' not in k]
        matched=1 if 'observed_conditions_matched' in market else (
            0 if market and 'insufficient_observations' not in market else None)
        paired.append(dict(day=r['day'],input_bytes=size,recognized=matched,cowardice_cost=r.get('cowardice_cost')))
    def correlation(metric):
        from statistics import correlation as pearson
        pairs=[(v['input_bytes'],v[metric]) for v in paired if v[metric] is not None]
        if len(pairs)<3:return None
        x,y=zip(*pairs)
        return round(pearson(x,y),4) if len(set(x))>1 and len(set(y))>1 else None
    return dict(loss=sum(max(0,-r['pnl']) for r in rows if r.get('pnl') is not None),
        pro_input_quality=dict(rows=paired,recognition_r=correlation('recognized'),cost_r=correlation('cowardice_cost')),
        prudence_benefit=sum(r['prudence_benefit'] for r in rows if r.get('prudence_benefit') is not None)
                        if any(r.get('prudence_benefit') is not None for r in rows) else None,
        cowardice_cost=sum(r['cowardice_cost'] for r in rows if r.get('cowardice_cost') is not None),
        cost_unestimated=sum(r.get('cowardice_cost') is None and bool(r.get('execution',{}).get('human_nonexecution')) for r in rows),
        first_day=monday.isoformat(),through=day)
