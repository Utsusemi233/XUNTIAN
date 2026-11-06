"""Dated learning notes. Prices are retrospective evidence, never trading input."""
from datetime import datetime
import json
from pathlib import Path
import re

from data_pipeline import HERE, TZ, stamp


def daily_path(book, day):
    return Path(book).parent/'逐日'/f'{day}.md'


def namespace_archive(body):
    return re.sub(r'\b([JM])(\d+)\b(?!:\d{2})',lambda m:f'旧档局部号{m[2]}({m[1]})',body,flags=re.ASCII)


def teaching_for_history(body, day):
    """Old local ref numbers and subsequently filled outcomes are not new sources."""
    selected=[]
    for section in re.split(r'(?=^## )',body,flags=re.M):
        heading=section.split('\n',1)[0]
        if re.match(r'## (?:方法卡|阶段框架|量能与卖法|黑话速查|Owner.*纠正)',heading):selected.append(section)
        elif match:=re.match(r'## (\d{1,2})/(\d{1,2})新增',heading):
            date=f'{day[:4]}-{int(match[1]):02}-{int(match[2]):02}'
            if date<day:selected.append(section)
    return '旧带教仅供理解方法；旧档局部号不能作为本次source_refs。事后行情案例与命中统计不进入历史解读输入。\n'+namespace_archive('\n'.join(selected))


def market_context(day):
    path=HERE.parent/'tournament/env_features.parquet'
    if not path.exists():return None
    import pandas as pd
    frame=pd.read_parquet(path)
    dates=frame['date'].astype(str).str[:10]
    row=frame.loc[dates==day]
    if row.empty:return None
    fields=['date','breadth','up_count','down_count','broken_limit_rate','max_height',
            'turnover_yuan','turnover_change_5d','industry_top3','concept_top3','source_observed_at']
    # pandas serialisation converts missing values to null instead of inventing a clock.
    return json.loads(row[[c for c in fields if c in row]].to_json(orient='records',date_format='iso'))[0]


def market_lines(day, result):
    view=result.get('market_view') or {}
    summary=(view.get('summary') if isinstance(view,dict) else str(view)) or result.get('summary','本日没有可归纳的J市场判断。')
    lines=['### J当天的市场观与环境对照','',summary]
    state=market_context(day)
    if not state:
        return lines+['环境表：本日无对应收盘行；情绪、主线一致性未定。','']
    parts=[]
    for key,label,scale,suffix in [('turnover_yuan','成交额',1e12,'万亿'),('turnover_change_5d','较5日',.01,'%'),
            ('breadth','上涨家数占比',.01,'%'),('up_count','涨停',1,'家'),('down_count','跌停',1,'家'),
            ('max_height','最高板',1,'板'),('broken_limit_rate','炸板率',.01,'%')]:
        value=state.get(key)
        if value is not None:parts.append(f'{label}{value/scale:.2f}{suffix}')
    lines.append('环境表收盘格：'+'；'.join(parts)+'。')
    lines.append('对照：'+(view.get('comparison') if isinstance(view,dict) and view.get('comparison') else
        '本日旧解读未逐维核定一致性；以上列实际收盘数，不将行业涨幅榜等同于J的题材主线。'))
    clock=state.get('source_observed_at')
    lines.append('证据时点：'+('来源取得时间为'+str(clock) if clock else '来源取得时间为空')+'；本处为事后收盘对照，不倒作J发言时已知。')
    lines.append('题材竞争与集中度：共享环境行未给可比口径，暂不定档。')
    return lines+['']


def render(day, doc, source, title=None):
    result=doc['result'];lookup={r['ref']:r for r in source['items']};used={};noise={}
    lines=[title or f'## 历史逐日解读｜{day}（待确认）','',
        f"本日判断：{result.get('summary','')} 把握：中（语义待Owner带教）。",'',
        f"原J消息{source['j_original_messages']}条；输入J{source['j_input_messages']}条、同学{source['discussion_input_messages']}条。模型原答生成于{doc['generated_at']}；整理/可用时间：{datetime.now(TZ).isoformat()}。",'']
    lines+=market_lines(day,result)

    def refs(values, speaker=None):
        if isinstance(values,str):values=[values]
        accepted=[]
        for ref in dict.fromkeys(values or []):
            if ref not in lookup:raise ValueError('Unknown source ref '+ref)
            row=lookup[ref]
            if speaker and row['speaker']!=speaker:raise ValueError('Speaker mismatch '+ref)
            if re.fullmatch(r'[1.。…√✓\s]*',row['text'] or '') and not row.get('media'):
                noise[ref]=row;continue
            used[ref]=row;accepted.append(ref)
        return '、'.join(accepted) or '见碎片归档'

    for category,label in [('forecasts','马前炮'),('experiences','经验分享')]:
        lines += [f'### {label}','']
        for i,item in enumerate(result.get(category,[]),1):
            bound=refs(item.get('source_refs',[]),'J')
            lines += [f'**{i}. {item.get("status","待确认")}**｜依据：{bound}']
            if category=='forecasts':
                lines += [f"对象：{item.get('target','未明')}；主张：{item.get('claim','')}；期限：{item.get('horizon','未明')}；语气：{item.get('tone','未明')}。",
                    '解读：'+item.get('interpretation',''),
                    'J的推理链：'+reasoning_chain(item,lookup),
                    '后续走势：'+item.get('path_summary','尚未收到此条当日/次日/3交易日结构化行情；不判命中。')]
            else:lines.append(f"经验：{item.get('lesson','')}；改善的决定：{item.get('decision','')}；去向：{item.get('destination','待确认')}。")
            lines.append('')
        if not result.get(category):lines+=['本日未提取到。','']
    lines+=['### 决策过程','']
    for i,item in enumerate(result.get('processes',[]),1):
        lines.append(f"**过程{i}. {item.get('topic','')}｜待确认**｜依据：{refs(item.get('source_refs',[]))}")
        for field,label in [('selection','板块/标的'),('strength_volume','强弱/量能'),('entry','买点'),('holding_exit','持有/卖法'),('review','复盘')]:
            lines.append(label+'：'+str(item.get(field) or '未说明'))
        lines.append('')
    lines+=['### 同学讨论与J答','']
    for i,item in enumerate(result.get('discussions',[]),1):
        question=refs(item.get('question_refs',[]),'同学');answer=refs(item.get('answer_refs',[]),'J')
        lines+=[f'**{i}. 待确认**｜问：{question}；答：{answer}',
            item.get('interpretation','')+'；交易员应学：'+item.get('lesson','未说明')]
        if not item.get('answer_refs'):lines.append('本段没有明确J答复。')
        lines.append('')
    lines+=['### 本日黑话记录','']
    for item in result.get('slang',[]):
        lines.append(f"- {item.get('term','')}｜{refs(item.get('source_refs',[]))}：{item.get('meaning','语义保留本段原话，待确认；带教问题集中列在下方。')}")
    lines+=['','### 待带教（最多5条）','']
    questions=result.get('teaching_questions',result.get('unresolved',[]))
    count=0
    for item in questions:
        text=str(item.get('question') or item.get('issue') or item.get('note') or item.get('item') or item) if isinstance(item,dict) else str(item)
        if len(text.strip())<6:continue
        if count==5:break
        lines.append('- '+text)
        if isinstance(item,dict) and item.get('refs'):lines.append('依据：'+refs(item['refs']))
        count+=1
    if not count:lines.append('无新增待带教问题。')
    lines+=['','### 消化结论与修正','']
    lines+=['- '+s for s in result.get('decision_improvements',[])]
    for item in result.get('annotation_corrections',[]):
        lines.append('- '+item.get('correction','')+'｜依据：'+refs(item.get('source_refs',[])))
    lines+=['','### 转发与现状参考（不列为马前炮）','']
    reference_rows={}
    for item in result.get('references',[]):
        values=[r for r in item.get('source_refs',[]) if r in lookup]
        signature='|'.join(lookup[r]['text'] for r in values)
        if signature in reference_rows:continue
        reference_rows[signature]=True
        rows=[lookup[r] for r in values]
        lines.append('- '+item.get('interpretation',item.get('claim','转发参考。'))+'｜消息ID：'+', '.join(dict.fromkeys(s for r in rows for s in r['source_ids'])))
        for row in rows:
            if not row.get('forwarded') and len(row['text'])<400:used[row['ref']]=row
    lines+=['','### 原话索引（各条只保留一次）','']
    for ref,row in sorted(used.items(),key=lambda x:x[1]['published_at']):
        if ref in doc.get('reference_only_refs',[]):continue
        actor='（'+row['participant']+'）' if row.get('participant') and row['speaker']!='J' else ''
        text=row['text'] or '无文字，见媒体描述'
        if row.get('forwarded'):
            text='转发材料；仅作参考，摘要见上。'
        lines.append(f"- {row['published_at']}｜{row['speaker']}{actor}｜{ref}｜消息ID：{', '.join(row['source_ids'])}｜"+text.replace('\n','\n  '))
        for media in row.get('media',[]):lines.append('  '+media['kind']+'（非逐字原话）：'+media['text'])
    # Single-character replies stay archived even when no model category cited them.
    for row in source['items']:
        if row['speaker']=='J' and re.fullmatch(r'[1.。…√✓\s]+',row['text'] or '') and not row.get('media'):noise[row['ref']]=row
    if noise:
        lines+=['','碎片归档（不列待带教）：'+'；'.join(f"{r['ref']} {r['text']!r} 消息ID{','.join(r['source_ids'])}" for r in noise.values())]
    lines+=['','### 媒体缺口','']
    lines+=([f"- {r['published_at']} {r['kind']}；消息ID：{r['source_id']}" for r in source['missing_media']] or ['本日媒体索引无缺口记录。'])
    for row in doc.get('media_resolved_later',[]):
        lines.append(f"- 后来定位：{row['filename']}；消息ID：{row['source_id']}；可见时间：{row['resolved_at']}。原付费输入保持原样；原件定位不等于正文已学完。")
    if source.get('prior_reply_context_messages'):lines+=['',f"输入另含{source['prior_reply_context_messages']}条跨日父消息；保留原日期，不当本日新发言。"]
    return '\n'.join(lines)+'\n'


def reasoning_chain(item, lookup):
    """Later explanations are review evidence, not the original forecast's reason."""
    chain=item.get('reasoning_chain') or '原话未给理由。'
    support=[lookup[r] for r in item.get('source_refs',[]) if r in lookup]
    cited=set(item.get('reasoning_source_refs',[]))|set(re.findall(r'\b[JM]\d+\b(?!:\d{2})',chain,flags=re.ASCII))
    cutoff=max((stamp(r['published_at']) for r in support),default=None)
    if cited and (cutoff is None or any(r not in lookup or stamp(lookup[r]['published_at'])>cutoff for r in cited)):
        return '原话未给理由（模型混入后来的解释或未定位引用，留作复盘，不倒作发言时已明说）。'
    return chain
