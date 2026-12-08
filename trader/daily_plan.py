"""Render the existing daily decision as Markdown and a mobile-sized PNG.

Pure local presentation: no additional model request and no independent order.
"""
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tournament import TZ
from trader.rules import owner_comment
from trader import policy29

LABELS = {'core': '持续持仓', 'medium': '中线', 'short': '短线', 'trial': '自主机会'}
ACTIONS = {'buy': '买入', 'add': '加仓', 'reduce': '减仓', 'sell': '卖出', 'hold': '持有'}
ETF_NAMES = {'SH510300': '沪深300ETF', 'SH515080': '红利ETF'}
FONT = 'C:/Windows/Fonts/msyh.ttc'
BOLD = 'C:/Windows/Fonts/msyhbd.ttc'


def clauses(rows):
    ops={'gte':'≥','lte':'≤','gt':'>','lt':'<','eq':'='}
    names={'price':'现价','gap_pct':'较昨收涨跌幅','volume_shares':'成交量','amount_yuan':'成交额',
        'open':'开盘价','high':'已观测高点','low':'已观测低点','previous_close':'昨收','promoted':'晋级','broken_board':'炸板','return_from_entry':'较成本涨跌幅'}
    names.update(at_limit_up='封涨停',at_limit_down='封跌停',limit_up_count='已发生涨停数',limit_down_count='已发生跌停数')
    names.update(auction_price='竞价价',auction_amount_yuan='竞价成交额(元)',auction_gap_pct='竞价涨跌幅',auction_amount_ratio='竞价额比')
    names.update(native_auction_received='已收到原生竞价',observed_5m_drawdown='五分钟内相对已见高点涨跌幅',observed_5m_low='五分钟内已见最低价',amount_progress_ratio='量能进度',opening_proxy_price='首栏开盘代理价',opening_proxy_amount='首栏成交额（元）')
    def member(row):
        def target(p):
            if 'value_field' in p:return names.get(p['value_field'],p['value_field'])
            return f"{p['value']:.2%}" if (p['field'].endswith('gap_pct') or p['field']=='observed_5m_drawdown') else str(p['value'])
        predicates='且'.join(names.get(p['field'],p['field'])+ops[p['op']]+
            target(p) for p in row['conditions'])
        return ('全市场' if row['symbol']=='$market' else row['symbol'])+' '+predicates
    def clause(r):
        if 'any_of' in r:return '（'+' 或 '.join(clause(child) for child in r['any_of'])+'）'
        window=r['at']+'–'+r['until']
        if r.get('clock_only'):return window+' 时段内排单'
        if r.get('mode')=='ever':window+=' 内曾满足'
        if r.get('duration_minutes'):window+=f" 连续{r['duration_minutes']}分钟"
        return window+' '+('以下至少'+str(r['count_at_least'])+'只满足：'+'、'.join(member(m) for m in r['members'])
                            if 'members' in r else member(r))
    return '；'.join(clause(r) for r in rows)


def execution_text(action):
    ex=action.get('execution')
    if not ex:return '时段：'+{'open':'开盘'}.get(action.get('execution_window','open'),action.get('execution_window'))
    if action.get('submission_window'):
        start,end=action['submission_window']
        text=f"触发时段：{start}–{end}，{ex['end']}未成交撤单"
    else:
        text=f"时段：{ex['start']}–{ex['end']}"
    if ex.get('limit_price') is not None:text+=f"；限价{ex['limit_price']:g}元"
    dynamic=(ex.get('limit_price_ref') or {}).get('field')=='trigger_price'
    if dynamic:
        point=action.get('original_buy_point')
        anchor=f'{point:g}元' if point is not None else '预案所列参考价'
        text+=f'。触发时按现价上浮1%设置买入限价，以涨停价为上限，按报价档向下取整。超预期追入条件为认法成立且现价已越过原买点{anchor}，一级试错目标10%'
    names={'price':'现价','open':'开盘价','high':'最高价','low':'最低价','previous_close':'昨收',
        'gap_pct':'较昨收涨跌幅','return_from_entry':'较买入价涨跌幅','volume_shares':'成交量（股）',
        'amount_yuan':'成交额（元）','mainline_state':'主线状态','promoted':'晋级','broken_board':'炸板'}
    names.update(mainline_strength_rank='主线实时强度排名',mainline_turnover_rank='主线实时成交占比排名')
    operators={'gte':'≥','lte':'≤','gt':'>','lt':'<','eq':'='}
    def predicate(p):
        if 'field' not in p:return clauses([p])
        target=p.get('value_field',p.get('value'))
        return names.get(p['field'],p['field'])+operators[p['op']]+str(names.get(target,target))
    if ex.get('when'):
        text+=('。原买点路径须同时满足' if dynamic else '；全部满足：')+'、'.join(predicate(p) for p in ex['when'])
    if ex.get('unresolved_text'):text+='；待明确：'+str(ex['unresolved_text'])
    if ex.get('basis'):text+='；盘面依据：'+ex['basis']
    for key,label in (('valid_when','有效条件全部满足'),('void_when','任一成立即作废')):
        if ex.get(key):text+='；'+label+'：'+'、'.join(predicate(p) for p in ex[key])
    return text


def exits(action):
    values={**action.get('exit_rules',{}),**{k:action[k] for k in
        ('stop_loss_pct','take_profit_pct','max_holding_sessions') if action.get(k) is not None}}
    lines=[]
    if values.get('stop_loss_pct') is not None:
        lines.append(f"成本回撤{abs(values['stop_loss_pct']):.0%}退出")
    if values.get('take_profit_pct') is not None:
        lines.append(f"盈利{values['take_profit_pct']:.0%}退出")
    if values.get('close_below') is not None:
        lines.append(f"收盘低于{values['close_below']:.3f}退出")
    if values.get('close_above') is not None:
        lines.append(f"收盘高于{values['close_above']:.3f}退出")
    if values.get('close_below_field'):
        lines.append('收盘跌破'+values['close_below_field'].upper()+'退出')
    if values.get('max_holding_sessions'):
        lines.append(f"最多持有{values['max_holding_sessions']}个交易日")
    return action.get('exit_plan') or ('；'.join(lines) if lines else action.get('stop_loss','')+'；'+action.get('take_profit',''))


def today_j(context):
    if any(r.get('source_day')==context['day'] and r.get('status')=='read' and context['day'] in r.get('j_source_days',[])
           for r in context.get('owner_teaching',{}).get('daily_notes',[])):return True
    materials = context.get('materials', {})
    rows = materials.get('public_summaries', []) + materials.get('sanitized_summaries', [])
    for r in rows:
        if r.get('speaker') != 'J':
            continue
        at = datetime.fromisoformat(r['published_at'].replace('Z', '+00:00')).astimezone(TZ)
        if at.date().isoformat() == context['day']:
            return True
    return False


def received_group(context):
    teaching=context.get('owner_teaching',{})
    if teaching.get('essence',{}).get('status')=='read' or any(r.get('status')=='read' and r.get('has_j_material')
        for r in teaching.get('daily_notes',[])):return True
    for r in context.get('materials',{}).get('sanitized_summaries',[]):
        at=datetime.fromisoformat(r['published_at'].replace('Z','+00:00')).astimezone(TZ)
        if (at.date().isoformat()==context['day'] or r.get('newly_received')) and r.get('speaker') in ('J','会员群汇总','靳卫萍'):
            return True
    return today_j(context)


def sections(context, answer, result):
    if answer.get('screenplay'):return screenplay_sections(context,answer,result)
    plan = answer.get('daily_plan', {}); actions = answer['actions']
    review = plan.get('review') or ' '.join(answer['diary'])
    environment=context.get('environment_report', '当日环境未提供。')
    cell=(context.get('environment_cell') or '').split('|')
    if len(cell)==3 and ('False' in environment or 'True' in environment):
        environment=f'情绪：{cell[0]}；沪深300在60日{cell[1]}；主线：'+('尚未形成。' if cell[2]=='无主线' else '已形成。')
    if context.get('rule29',{}).get('status')=='observed' and len(cell)==3:
        environment=f'日终情绪：{cell[0]}；沪深300在60日{cell[1]}。主线按下方新规则分参数观察。'
    parts = [('今日复盘', [environment, review])]
    reference=context.get('environment',{}).get('risk_reference',{})
    if reference.get('signals'):
        names={'trend':'趋势','diffusion':'扩散','emotion':'情绪','external':'外部'}
        values=reference['signals']['values']
        parts[0][1].append('环境参考：'+'、'.join(names[k]+('亮灯' if v is True else '未亮灯' if v is False else '缺数据') for k,v in values.items())+'。')
        components=reference.get('components',{})
        if context.get('rule29',{}).get('status')!='observed':
            mainlines=context.get('active_cards',[])
            short_names=[str(c.get('theme','')).split('：',1)[0]+' '+str(c.get('status',c.get('state','待识别'))) for c in mainlines[:3]]
            parts[0][1].append('量能：'+str(components.get('volume_regime','缺当日档位'))+'；观察主线：'+
                ('、'.join(short_names) if short_names else '待识别')+('等。' if len(mainlines)>3 else '。'))
    elif policy29.active(context):parts[0][1].append('缺当日四项环境参考，未沿用旧日读数。')
    packet=context.get('rule29',{})
    if packet.get('status')=='observed':
        volume=packet.get('volume_reference',{});ratio=volume.get('turnover_ratio60')
        lines=['日终量能：'+str(volume.get('volume_regime','待判'))+
            (f"，两市成交额为此前60日中位数的{ratio:.2f}倍。" if ratio is not None else '，缺成交额比例。')]
        strength=packet.get('kpl_strength',[])
        if strength:lines.append('开盘啦原生强度前三：'+'、'.join(f"{r['name']} {r['strength']:g}" for r in strength[:3])+'；未据此补造题材成分。')
        rows=[c for c in context.get('candidates',[]) if c.get('source_id')=='rule29:'+context['day']+':proposals']
        label='证监会行业代理' if packet.get('source_kind')=='dated_CSRC_proxy_not_KPL_theme' else 'KPL标签' if packet.get('source_kind')=='dated_KPL_tags_not_full_constituents' else '已标注来源的'
        observation=packet.get('kind') in ('rule29-kpl-close-observation-v1','rule29-mixed-tag-close-observation-v2')
        if observation:
            coverage=packet.get('coverage',{})
            lines.append(f"日期标签观察：当日{coverage.get('reason_groups_today',0)}个复盘组、{coverage.get('reason_stock_rows_today',0)}只上榜股；纳入{packet.get('observed_leader_count',0)}只去重观察股。")
            choice=packet.get('parameter_selection') or {}
            if packet.get('selected_parameter'):
                lines.append('生产参数：'+str(packet['selected_parameter'])+'，训练截至'+str(choice.get('train_end','来源见输入'))+'；采用该训练折已存选择。')
                lines.append(f"已测规则买点{packet.get('rule_ready_count',0)}个；缺少主线状态或买型的股票继续观察。")
            else:lines.append('主线状态、买入类型和当前参数尚未确认，规则交易员不据此新开仓。')
            if packet.get('excluded_leader_count'):lines.append(f"按Owner范围排除{packet['excluded_leader_count']}只家电观察股。")
            lines.append('已知标签子集不代表全板块；KPL与THS按各自实际来源解释。')
        else:
            lines.append(f"{label}日终提案：{packet.get('raw_proposal_count',0)}条参数记录合并为{packet.get('merged_candidate_count',0)}个证券/买型观察项；当前参数"+
                (str(packet['selected_parameter'])+'。' if packet.get('selected_parameter') else '未选定，规则交易员不据此新开仓。'))
        labels={r['symbol']:r.get('name',r['symbol']) for r in context.get('universe',[])}
        if rows:lines.append('观察例：'+'；'.join(labels.get(c['symbol'],c['symbol'])+' '+c['entry_type']+'／'+c['mainline_state'] for c in rows[:3])+'。')
        lines.append('主升趋势：分歧减半、退潮退出；分歧低吸：反包/冲高退出，等待天数随选参。日终退出事实用于下次计划。')
        for row in packet.get('held_exit_facts',[])[:3]:
            lines.append('持仓退出观察：'+labels.get(row['symbol'],row['symbol'])+'，'+
                ('日终主线'+row['state']['state'] if row.get('state') else '缺原买入参数对应的日终状态')+'。')
        lines.append('收盘包不代表盘中新状态。' if observation else '上述行业代理与KPL日终标签考试分开；收盘包不代表盘中新状态。')
        parts.append(('新规则日终观察',lines))
    j = (plan.get('j_today') or '已收到当日J摘要；本次决定未另作概述。') if today_j(context) else '当日J摘要尚未到达，未据此判断。'
    if policy29.active(context) and not today_j(context) and context.get('materials',{}).get('new_since'):
        j='本次没有新增的当日J摘要；已读内容保留在旧预案和解读本。'
    opportunity = plan.get('opportunity') or ('短线没有当前环境可用招式，继续观察。' if not any(
        c.get('sleeve') == 'short' and c.get('eligible') for c in context.get('candidates', [])) else '候选及退出条件见下方计划。')
    parts.append(('J 与方法机会', [j, opportunity]))
    teaching=context.get('owner_teaching',{})
    layered_teaching=teaching.get('projection',{}).get('mode')=='essence_plus_three_calendar_days'
    if layered_teaching:
        essence=teaching.get('essence',{})
        note='J精华：'+('已读' if essence.get('status')=='read' else
            '超过20KB，等待精华版' if essence.get('status')=='essence_exceeds_20KB' else '本次尚不可用')
        daily=teaching.get('daily_notes',[])
        note+='；逐日：'+'、'.join(r['source_day']+('已读' if r.get('status')=='read' else '缺可用笔记') for r in daily)+'。'
        parts[-1][1].append(note)
    if policy29.active(context):
        candidates=context.get('candidates',[])
        parts[-1][1].append(f"候选观察池：{sum(c.get('kind')=='stock' for c in candidates)}只个股、{sum(c.get('kind')=='etf' for c in candidates)}只ETF；不等于买入信号。")
    learning=plan.get('group_learning',[])[:5] if received_group(context) else []
    carried=sorted({r['source_day'] for r in context.get('materials',{}).get('sanitized_summaries',[])
                    if r.get('newly_received') and r.get('source_day') and r['source_day']!=context['day']})
    lines=[f'{i}. {line}' for i,line in enumerate(learning,1)] or [
        '本次未收到群摘要，暂未提炼学习条目。' if not received_group(context) else '本次未提炼出可列的学习条目。']
    if carried:lines.insert(0,'补收原话日期：'+'、'.join(carried)+'；不作为当日新观点。')
    parts.append(('本次群材料与J带教学习' if layered_teaching else '本次收到的群学习' if carried else '今天群里学到什么',lines))
    held = context.get('account', {}).get('positions', [])
    for sleeve in ('core', 'medium', 'short', 'trial'):
        rows = [a for a in actions if a['sleeve'] == sleeve]
        if sleeve == 'trial' and not rows:
            continue
        lines = []
        summary = plan.get(sleeve)
        if summary:
            lines.append(summary)
        if not rows and not summary:
            positions = [p for p in held if p['sleeve'] == sleeve]
            lines.append('维持现有持仓，无新增订单。' if positions else
                '观察，不下单。' if sleeve == 'short' else '保持空仓，等待符合条件的机会。')
        for a in rows:
            asset = next((r.get('name') for r in context.get('universe',[]) if r['symbol']==a['symbol'] and r.get('name')),
                ETF_NAMES.get(a['symbol'], a['symbol']))
            lines += [f"{asset} · {ACTIONS[a['action']]} · 目标{a['target_weight']:.0%}。{a['reason']}",
                '退出：' + exits(a), '等待：' + a['waiting_for']]
            if a.get('entry_type'):lines.insert(len(lines)-2,'买入类型：'+a['entry_type']+'；'+execution_text(a))
            if a.get('etf_reason'):lines.append('ETF原因：'+a['etf_reason'])
            if a.get('deviation_reason'):lines.append('自主判断：'+a['deviation_reason'])
        title = '短线' if sleeve == 'short' and rows else LABELS[sleeve]
        parts.append((title, lines))
    if plan.get('waiting_for'):
        parts.append(('关键等待', [plan['waiting_for']]))
    if context.get('yesterday'):
        reflection = [answer['yesterday_reflection']]
        if plan.get('yesterday_right'):
            reflection.append('对：' + plan['yesterday_right'])
        if plan.get('yesterday_wrong'):
            reflection.append('错：' + plan['yesterday_wrong'])
    else:
        reflection = ['没有昨日预案可评。']
    parts.append(('昨日预案对错', reflection))
    limits = result.get('limits_at_decision', {})
    caps = ' / '.join(f"{LABELS[s].split(' / ')[0].replace('观察','')}{limits[s]:.0%}" for s in ('core', 'medium', 'short', 'trial') if s in limits)
    parts.append(('执行条件', [f"计划于{result['execute_day']}开盘执行，当前尚未成交。",
        ('当前仓位上限：' + caps + '。') if caps else '按账户当前风控上限裁剪。',
        '高开超过招式上限不买，涨停买单作废；退出条件在收盘检查、下一开盘执行。']))
    if policy29.active(context):
        parts[-1]=('执行条件',[f"计划执行日：{result['execute_day']}；当前尚未成交。",
            '单股≤12%、单主线≤30%；股票金额≤前五日日均成交额2%；全部T+1。',
            '11/9起逐次核对条件有效与作废；实时1分钟未就绪时仅按实际收到的竞价成交、开盘和收盘价执行。09:15缺行情则等待。佣金沿用纸面费率，另计印花税和0.1%滑点。'])
    return parts


def screenplay_sections(context,answer,result):
    def actions(rows):
        return '；'.join(ACTIONS[a['action']]+a['symbol']+f"至{a['target_weight']:.1%}，"+execution_text(a) for a in rows) or '等待，不下新单。'
    names={r['symbol']:r['name'] for r in context.get('universe',[]) if r.get('name')}
    recon=context.get('screenplay_reconciliation',{})
    if recon.get('plan_id'):
        status={'observed_conditions_matched':'认法成立','later_invalidated':'命中后失效',
            'invalid_before_match':'命中前已失效','not_matched':'已评行情未命中',
            'conditions_met_not_activated':'条件成立但分支未启用','insufficient_observations':'缺可判定行情'}
        execution_labels={'executed':'已执行','T+1':'T+1受限','missing_data':'缺数据','human_nonexecution':'人为未执行','rejected_or_unfilled':'拒绝或未成交'}
        pnl=str(round(recon['pnl'],2))+'元' if recon.get('pnl') is not None else recon.get('valuation','缺')
        review=['实际剧本：'+('、'.join(recon['matched']) or '无已确认分支'),
            '认法：'+'；'.join(k+' '+status.get(v,v) for k,v in recon.get('recognition_assessment',{}).items()),
            '执行：'+'；'.join(execution_labels[k]+str(len(v))+'笔' for k,v in recon['execution'].items()),
            '盈亏：'+pnl+'；懦弱成本估算：'+('暂无可估记录' if recon.get('cowardice_cost') is None else str(recon['cowardice_cost'])+'元')]
        if recon.get('order_design_review'):review.append(recon['order_design_review'])
        gap=recon.get('exposure_gap')
        if gap:review.append(gap.get('line') or gap['status'])
        comparison=recon.get('sell_comparison') or {}
        if 'samples' in comparison:
            delta=comparison['difference']
            amount=f'{delta:+,.2f} 元' if delta is not None else '待核'
            review.append(f"原卖法与新卖法逐单对照：当日新减旧 {amount}，累计 {comparison['samples']}/20 笔。")
            for order in comparison['orders']:
                d=order['difference']
                review.append(f"{order['order_id']} {order['symbol']}，差额 "+(f'{d:+,.2f} 元' if d is not None else '待核'))
        for r in (recon.get('sell_comparison') or {}).get('rows',[]):
            corrected=r['corrected']
            difference=f"{r['difference']:+,.2f} 元" if r['difference'] is not None else '待核'
            marked=f"{corrected['pnl']:,.2f} 元" if corrected['pnl'] is not None else '待核'
            review.append(f"{r['symbol']} {r['quantity']:g} 股，原卖法 {r['original']['price']:g} 元成交，盈亏 {r['original']['pnl']:,.2f} 元；修正卖法{corrected['action']}，盈亏 {marked}，差额 {difference}。")
        for r in recon.get('order_review',[]):
            obstacle=r.get('obstacle') or {}
            why='第'+str(obstacle['step'])+'步 '+obstacle['reason']+' '+str(obstacle['evidence']) if obstacle else r.get('classification','')
            pnl='待核' if r.get('pnl') is None else f"{r['pnl']:,.2f} 元"
            review.append(f"{r['order_id']} {r.get('symbol','')} {r['status']}，成交 {r['quantity']:g} 股，盈亏 {pnl}。{r.get('buy_reason') or ''} {why}")
        for r in recon.get('environment_horizons',[]):
            review.append(f"{r['来源日']} {r['尺度']} · {r['原判断']['盯谁']}：{r['结论']}。")
        for r in recon.get('positions_by_order',[]):
            pnl='待核' if r['day_pnl'] is None else f"{r['day_pnl']:,.2f} 元"
            review.append(f"{r['order_id']} · {r['symbol']} 短线，余 {r['remaining_quantity']:g} 股，当日损益 {pnl}，买入理由：{r['buy_reason'] or '原回执缺理由'}。")
        if 'prudence_benefit' in recon:
            def amount(value):return '待核' if value is None else f'{value:,.2f}'
            review.append('| 懦弱成本（元） | 谨慎收益（元） |\n|---:|---:|\n'
                          f"| {amount(recon.get('cowardice_cost'))} | {amount(recon['prudence_benefit'])} |")
        auction=recon.get('auction_0925')
        if auction:
            review.extend(f"09:25 {s} 竞价价 {r['price']:g} 元，成交额 {r['amount_yuan']:,} 元。" for s,r in sorted(auction['rows'].items()))
            if auction['missing']:review.append('09:25 缺竞价实收：'+'、'.join(auction['missing']))
        assessment=recon.get('pro_review',{})
        if assessment.get('summary'):review.append('交易员复盘：'+assessment['summary'])
        elif assessment:review.append('交易员复盘状态：'+assessment['status'])
        if recon.get('week'):
            week=recon['week'];review.append(f"本周并列：亏损{week['loss']:.2f}元；懦弱成本估算{week['cowardice_cost']:.2f}元；未能估算{week['cost_unestimated']}项。")
            quality=week.get('pro_input_quality',{})
            if quality.get('rows'):
                def coefficient(key):
                    return str(quality[key]) if quality.get(key) is not None else '样本不足或无变异'
                review.append(f"本周签发推演输入与当日市场剧本认对、懦弱成本的相关系数分别为 {coefficient('recognition_r')}、{coefficient('cost_r')}（{len(quality['rows'])} 个有字节记录的交易日）。")
    else:review=['无上一份已执行剧本；旧预案不回填剧本。']
    narrative=answer.get('narrative','')
    if narrative:
        story=answer.get('author_story') or [line for line in narrative.splitlines() if line.strip()][:5]
        if any(line not in narrative for line in story):raise ValueError('今天的故事须逐字来自推演')
    else:
        story=[r['fact']+'；资金身份/意图推测：'+r['inference'] for r in answer['story']]
    parts=[('先对账',review),
        ('今天的故事',story),
        ('看多与看空',['看多：'+'；'.join(answer['bullish']),'看空：'+'；'.join(answer['bearish'])]),
        ('立场',[answer['stance']])]
    audit=answer.get('compile_report',{})
    if answer.get('environment_officer'):
        env=answer['environment_officer']
        lines=[k+'：'+('、'.join(v) if isinstance(v,list) else '，'.join(str(a)+' '+str(b) for a,b in v.items())
               if isinstance(v,dict) else v) for k,v in env.get('opinion',{}).items()]
        parts.insert(1,('环境官 · 打法参考',lines or ['本次无合格意见，交易员独立推演。']))
    notes=[]
    if audit:
        notes.append(f"市场分支编译 {audit['compiled']}/{audit['total']}。")
    if 'automatic_orders' in audit:
        counts='、'.join(f"{b['id']} {b['orders']}笔" for b in audit['branches'] if not b['holding'])
        shared='，跨支共用单按编号去重' if audit.get('branch_links',0)>audit['automatic_orders'] else ''
        notes.append(f"自动条件单 {audit['automatic_orders']} 笔（{counts}{shared}），认法成立后排单。")
    if 'complete_branches' in audit:
        notes.append(f"全部认法及备选路径可执行 {audit['complete_branches']}/{audit['total']}。")
    if audit.get('default_policy'):
        notes.append(audit['default_policy'])
    for r in audit.get('review_orders',[]):
        notes.append(f"订单{r['id']} · 买价 {r['price']:g}，压力 {r['pressure']:g}，支撑 {r['support']:g}，空间 {r['space_pct']:.2f}%，赔率 {r['reward_risk']:.2f}。{r['note']}")
    for s in answer['scenarios']:
        lines=['前提：'+s['premise'],'认法：'+(clauses(s['recognition']) or s.get('uncompiled_reason','留人工判断')),
            '失效：'+(clauses(s.get('invalidations',[])) or '认法时段内前提未成立，不执行。')]
        if s.get('candidates'):
            lines.append('候选：'+'、'.join(names.get(code,code) for code in s['candidates']))
        notes.extend(s['id']+' 人工参考：'+q for q in s.get('manual_reference',[]))
        if s.get('compiler_notes'):
            notes.extend(s['id']+' · '+q for q in s['compiler_notes'])
        for action in s['actions']:
            if action['action'] in ('buy','add'):
                symbol=action['symbol']
                label=' '.join(filter(None,(names.get(symbol),symbol)))
                if action.get('ticket_id'):label='订单'+action['ticket_id']+' · '+label
                if action.get('defaulted_fields'):label+='（默认补齐：'+'、'.join(action['defaulted_fields'])+'）'
                lines.append(f"{label} · {action['entry_type']} · {ACTIONS[action['action']]}至{action['target_weight']:.1%}。"
                             +execution_text(action)+'。卖法：'+exits(action))
                if action.get('holding_cycle'):
                    lines.append(action['holding_cycle']+'，买入理由：'+str(action.get('buy_reason') or action['reason']))
            else:
                lines.append(actions([action]))
        if not s['actions']:lines.append('等待，不下新单。')
        parts.append(('剧本 '+s['id']+f" · {s['probability']:g}%",lines))
    for p in answer['holding_branches']:
        position_lines=[p['entry_premise']] if p.get('entry_premise') else []
        if context['day']>='2026-11-12':
            for lot in context.get('account',{}).get('lots',[]):
                if (lot['symbol'],lot['sleeve'])==(p['symbol'],p['sleeve']):
                    origin=lot.get('origin',{})
                    position_lines.append(f"{origin.get('id','原单')} 短线 {lot['quantity']:g} 股，买入理由：{origin.get('buy_reason') or origin.get('reason') or '原回执缺理由'}。")
        for key,label in (('expected','符合预期'),('better','超预期'),('worse','不及预期')):
            path=p[key]
            outcome=path.get('plan_text') or actions(path['actions'])
            position_lines.append(label+'：'+clauses(path['recognition'])+' → '+outcome)
        parts.append(('持仓 '+p['symbol'],position_lines))
    if not answer['holding_branches']:
        cash=context.get('account',{}).get('cash')
        parts.append(('持仓',['持股 0 只。'+(f'纸面现金 {cash:,.2f} 元。' if cash is not None else '')]))
    parts.append(('对不上号',[answer['unmatched']['plan'],'出现什么就买：'+answer['unmatched']['buy_when'],
        '10:00、13:30、14:40仍无剧本匹配时，各最多一次Pro修订；修订写理由，T+1照旧。']))
    if context['day']>='2026-11-12':
        parts[-1][1].append('当日最高连板首次确认开板，另核其他高位股，全天最多加一次修订。')
    notes.extend([f"计划执行日：{result['execute_day']}；认法后才排条件单。",
        'KPL强度后置，不作实时认法。资金身份是推测。缺实时分钟时仅用实际收到的竞价成交、开盘和收盘价。'])
    notes.extend(audit.get('notes',[]))
    parts.append(('编译说明',notes))
    return parts


def wrap(text, font, width):
    lines = []
    for paragraph in str(text).splitlines() or ['']:
        line = ''
        for char in paragraph:
            if line and font.getlength(line + char) > width:
                lines.append(line); line = char
            else:
                line += char
        lines.append(line)
    return lines


def render(path, day, execute_day, parts, *, rehearsal=False):
    width = 1080; margin = 62; body_width = width - margin * 2 - 44
    body_font = ImageFont.truetype(FONT, 31)
    heading_font = ImageFont.truetype(BOLD, 36)
    title_font = ImageFont.truetype(BOLD, 58)
    small_font = ImageFont.truetype(FONT, 26)
    laid_out = []
    for title, paragraphs in parts:
        lines = [wrap(p, body_font, body_width) for p in paragraphs if p]
        height = 72 + sum(len(x) * 47 + 15 for x in lines) + 18
        laid_out.append((title, lines, height))
    height = 255 + sum(h + 22 for _, _, h in laid_out) + 92
    canvas = Image.new('RGB', (width, height), '#F3F1EB')
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width, 214), fill='#172C38')
    draw.text((margin, 30), '巡天每日预案', font=title_font, fill='#FAFAF6')
    draw.text((margin, 116), f'{day} 收盘后  →  {execute_day} 计划', font=small_font, fill='#D1DEDF')
    draw.text((margin, 158), '排版样例 · 非正式预案' if rehearsal else '纸面交易 · 计划尚未成交', font=small_font, fill='#DFC48A')
    y = 245
    for title, paragraphs, block_height in laid_out:
        draw.rounded_rectangle((margin - 18, y, width - margin + 18, y + block_height), radius=17, fill='#FFFFFF')
        draw.rounded_rectangle((margin, y + 24, margin + 6, y + 63), radius=3, fill='#AD873D')
        draw.text((margin + 23, y + 18), title, font=heading_font, fill='#172C38')
        cursor = y + 76
        for lines in paragraphs:
            for line in lines:
                draw.text((margin + 22, cursor), line, font=body_font, fill='#29343C')
                cursor += 47
            cursor += 15
        y += block_height + 22
    draw.text((margin, y + 15), '巡天金融研究所  /  同一决定 · 同一纸面账', font=small_font, fill='#62727C')
    canvas.save(path)


def publish(context, answer, result, destination, *, rehearsal=False):
    destination = Path(destination); destination.mkdir(parents=True, exist_ok=True)
    day = context['day']; parts = sections(context, answer, result)
    suffix='-'+context['revision'] if context.get('revision') else ''
    md, png = destination / f'{day}{suffix}.md', destination / f'{day}{suffix}.png'
    prior=md.read_text('utf8') if md.exists() else ''
    owner=owner_comment(prior)
    # Regenerating an image from the saved decision must not erase the Owner's note.
    parts.insert(len(parts)-1 if parts and parts[-1][0]=='编译说明' else len(parts),('Owner 批注',[owner or '（待 Owner 填写）']))
    lines = [f'# 巡天每日预案 · {day}', '', f"计划执行日：{result['execute_day']}。纸面计划尚未成交。", '']
    if answer.get('screenplay'):lines += [f'[手机长图]({png.name})','']
    if rehearsal:
        lines += ['排版/链路样例，不是正式预案。', '']
    if answer.get('narrative'):
        narrative=destination/f'{day}{suffix}-推演.md'
        original=answer['narrative'].rstrip()+'\n'
        if not narrative.exists() or narrative.read_text('utf8')!=original:
            narrative.write_text(original,encoding='utf8')
        label='Pro 中文推演（两份原文节选）' if answer.get('compile_report',{}).get('holding_author_receipt') else 'Pro 中文推演原文'
        lines.extend([f'[{label}]({narrative.name})',''])
    for title, paragraphs in parts:
        lines += ['## ' + title, '', '\n\n'.join(paragraphs), '']
    md.write_text('\n'.join(lines), encoding='utf8')
    render(png, day, result['execute_day'], parts, rehearsal=rehearsal)
    return dict(markdown=str(md), image=str(png))
