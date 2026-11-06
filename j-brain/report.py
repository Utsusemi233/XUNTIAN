"""数据与标注结果的一页报告，以及19日旧标注的数量差异。"""
from datetime import datetime
from collections import Counter
import json
import re

from data_pipeline import HERE, WORK, TZ, UID, jsonl, local_day, read, write, trading_calendar, closed_days
from label_days import states_by_date, code_lookup


def main():
    coverage=read(HERE/'data/coverage.json')
    states=states_by_date()
    concepts=read(HERE/'data/concepts/coverage.json')
    gate=read(HERE/'data/quality_gate.json')
    chats=list(jsonl(HERE/'data/chat_all.jsonl'))
    calendar=set(closed_days(trading_calendar()))
    expected={local_day(r) for r in chats if r['sender_uid']==UID and local_day(r) in calendar}
    # Weekend teaching can be delivered daily without inflating the trading-day denominator.
    labels={p.stem:read(p) for p in (HERE/'labels').glob('*.json') if p.stem in expected}
    gap_rows=sum('2026-09-28'<=local_day(r)<='2026-10-14' for r in chats)
    first=local_day({'time':coverage['earliest']})
    last=local_day({'time':coverage['latest']})
    batch_model=gate.get('batch_model',gate.get('model'))
    quality=gate if gate.get('model')==batch_model else gate.get('previous_pro_check',{})
    quality_scope=('复用既有普通Pro两日对照：动作16/18、预判8/9、错归属0；本次续补未重测。'
                   if quality is not gate else '；'.join(f'{r["date"][5:]}动作{r["action_found"]}/{r["action_reference"]}、预判{r["prediction_found"]}/{r["prediction_reference"]}' for r in gate.get('checks',[])))
    actions=sum(len(v['动作']) for v in labels.values())
    predictions=sum(len(v['可检验预判']) for v in labels.values())
    voices={(r['gid'],r['id']):r for r in jsonl(HERE/'data/voice_asr.jsonl')}
    pictures={r['path'] for r in jsonl(HERE/'data/image_captions.jsonl') if r.get('status')=='completed'}
    media=list(jsonl(HERE/'data/j_media.jsonl'))
    vm=sum(v.get('status')=='source_missing' for v in voices.values())
    vok=sum(v.get('status')=='completed' for v in voices.values())
    im=sum(r['type']=='image' and not r['path'] for r in media)
    teaching=sum(1 for _ in jsonl(HERE/'teach/教学段.jsonl'))
    action_rate=quality.get('action_recall',0)*100
    prediction_rate=quality.get('prediction_recall',0)*100
    model_days=Counter(v.get('model','未知') for v in labels.values())
    resumed=sorted(day for day,v in labels.items() if v.get('model')=='mimo-v2.6-pro')
    parts=[part for p in (HERE/'data/label_parts').glob('*.json') for part in read(p).get('parts',[]) if part.get('model')=='mimo-v2.6-pro']
    errors=[(p.stem,f) for p in (HERE/'data/label_parts').glob('*.json') for f in read(p).get('failures',[]) if f.get('model')=='mimo-v2.6-pro']
    reported=[p['usage'] for p in parts if p.get('usage')]+[f['usage'] for _,f in errors if f.get('usage')]
    tokens={key:sum(u.get(key,0) for u in reported) for key in ('prompt_tokens','completion_tokens','total_tokens')}
    usage_text=f'普通Pro已保存{len(parts)}个成功分段、记录{len(errors)}次分段失败；{len(reported)}/{len(parts)+len(errors)}次返回用量，已报告输入{tokens["prompt_tokens"]:,}、输出{tokens["completion_tokens"]:,}、合计{tokens["total_tokens"]:,} tokens（含失败）。'
    if len(reported)<len(parts)+len(errors):
        usage_text+=f'另有{len(parts)+len(errors)-len(reported)}次未返回用量，不能按零计。'
    filtered=sorted({day for day,f in errors if f.get('finish_reason')=='content_filter'})
    failure_text='、'.join(f'{day}第{f["part"]}段（{f.get("finish_reason") or f["reason"]}）' for day,f in sorted(errors,key=lambda x:(x[0],x[1]['part']))) or '无'
    if errors and all(f.get('finish_reason')=='content_filter' for _,f in errors):
        failure_text='、'.join(f'{day}（第{f["part"]}段）' for day,f in sorted(errors,key=lambda x:(x[0],x[1]['part'])))+'；均为接口内容过滤'
    passed='通过' if gate.get('passed') else '未通过'
    missing_days=sorted(expected-set(labels))
    unfiltered_missing=sorted(set(missing_days)-set(filtered))
    needs_balance='402' in gate.get('blocked_reason','')
    if filtered and not needs_balance:
        gate['blocked_reason']=f'{len(filtered)}日出现接口内容过滤，已停止并保留成功分段'+(f'；其余{len(unfiltered_missing)}日待补' if unfiltered_missing else '；其余原缺失日期已完成')
    next_step=(f'余额恢复后只补剩余{len(missing_days)}日标注，随后归纳方法库与案例库。' if missing_days and needs_balance else
               f'{len(filtered)}日过滤段留待处理，不自动重试；基于已完成标注继续归纳方法库和案例库。' if missing_days and filtered and not unfiltered_missing else
               f'顺序续补其余{len(unfiltered_missing)}日；{len(filtered)}日过滤段已记入全局接续，不自动重试。' if missing_days and filtered else
               f'补齐剩余{len(missing_days)}日标注，随后归纳方法库与案例库。' if missing_days else
               '从第5节归纳方法库、第6节建立案例库，随后进行节点模型与方法检验。')
    gate['next_step']=next_step
    write(HERE/'data/quality_gate.json',gate)
    text=(f'结论：完整标注{len(labels)}/{len(expected)}日，本轮普通Pro续补{len(resumed)}日，{len(filtered)}日遇接口内容过滤；既有普通Pro质量对照动作{action_rate:.1f}%、预判{prediction_rate:.1f}%，错归属0。把握：高。\n\n'
          f'数据：{len(coverage["groups"])}群共{coverage["rows"]:,}条，J本人{coverage["j_rows"]:,}条，{first}至{last}；9月28日至10月14日有{gap_rows:,}条，非整体缺口。共享市场状态{len(states):,}日（{min(states)}至{max(states)}）；概念{concepts["boards"]}个，日线{concepts["history_rows"]:,}行，成分覆盖{concepts["member_boards"]}个。\n\n'
          f'标注：动作{actions:,}条，可检验预判{predictions:,}条；连续讲解候选{teaching}段。按实际模型保存：'+ '、'.join(f'{model} {count}日' for model,count in sorted(model_days.items()))+'。旧45日保留，本轮仅普通Pro续补。\n\n'
          f'质量：{quality_scope}合计标准为动作80%、预判70%、错归属0。历史高速Pro结果另存于原质量文件，不算普通Pro验收。\n\n'
          f'续补成功：'+('、'.join(resumed) or '暂无')+'。分段失败：'+failure_text+'。其余未完成：'+('、'.join(unfiltered_missing) or '无')+'。\n\n'
          f'用量：'+usage_text+gate.get('resume_note','')+'\n\n'
          f'缺口与口径：{vm}条语音、{im}条图片消息缺原件；已转写{vok}条语音、描述{len(pictures):,}张图片。概念成分为{concepts["snapshot_date"]}快照，历史使用有前视偏差；标注只输入当日及前一交易日状态，不输入次日行情。\n\n'
          f'下一步：{next_step}现有20:20任务先做today标注，P1放行后去重接human-j；输入时间缺证据或未在出题前固定则弃答，不回填历史时间。周五20:40并入原周报。\n\n'
          '文件：data/quality_gate.json、data/label_parts/、labels/、teach/教学段.jsonl；市场状态取../tournament/env_features.parquet。\n')
    (HERE/'reports/数据与标注.md').write_text(text,'utf8')
    baseline={}
    for p in (WORK/'handoff/claude/j-daily').glob('*.json'):
        for day,value in read(p).items():
            if day in states and isinstance(value,dict) and day not in ('2026-08-03','2026-08-04'):
                baseline[day]=value
    compared=sum(day in labels for day in baseline)
    lines=[f'结论：旧标注已比对{compared}/{len(baseline)}个交易日，数量和动作差异逐日列出；质量分数只来自8月3日、4日。把握：高。','',
           '| 日期 | 动作旧/新 | 预判旧/新 | 主要差异 |','|---|---:|---:|---|']
    comparison=[]
    names=code_lookup()
    for new in labels.values():
        for item in new['动作']:
            if item.get('stock') and item.get('code'):
                names.setdefault(item['stock'],item['code'])
    def target(item):
        name=str(item.get('stock') or '').replace('板块:','').replace('板块：','').strip()
        code=str(item.get('code') or names.get(name) or '')
        match=re.search(r'\d{6}',code)
        return match.group() if match else '*' if name in ('','多只') else name.replace('板块','')
    for day,old in sorted(baseline.items()):
        new=labels.get(day)
        old_a,old_p=len(old.get('动作',[])),len(old.get('可检验预判',[]))
        na,np=(len(new['动作']),len(new['可检验预判'])) if new else ('待标','待标')
        differences=[]
        for item in old.get('动作',[]) if new else []:
            candidates=[x for x in new['动作'] if target(x)==target(item)] if new else []
            same=[x for x in candidates if x.get('action')==item.get('action')]
            description=None
            if not candidates:
                description=f'{item.get("stock") or "多只"}旧{item.get("action")}未列'
            elif not same:
                description=f'{item.get("stock") or "多只"}：{item.get("action")}→'+('/'.join(sorted({str(x.get('action')) for x in candidates})))
            elif all(x.get('action_date',day)!=item.get('action_date',day) for x in same):
                description=f'{item.get("stock") or "多只"}新记'+('/'.join(sorted({str(x.get('action_date')) for x in same})))
            if description:
                differences.append(dict(description=description,reference=item,new_candidates=candidates))
        note='；'.join(x['description'] for x in differences[:2]) or ('数量有差异，见逐项对照' if new else '待标')
        lines.append(f'| {day[5:]} | {old_a}/{na} | {old_p}/{np} | {note} |')
        comparison.append(dict(date=day,old_actions=old_a,new_actions=na,old_predictions=old_p,new_predictions=np,differences=differences))
    lines+=['','差异是待核对项，不能直接当成对错；新标注增加全群上下文、媒体和跨日追述。表内只摘前两项，逐项原话与候选保存在数据文件。',
            '','文件：data/label_comparison.json、labels/、../handoff/claude/j-daily/。']
    (HERE/'reports/旧标注差异.md').write_text('\n'.join(lines)+'\n','utf8')
    write(HERE/'data/label_comparison.json',comparison)
    today=datetime.now(TZ).date().isoformat()
    note=HERE/'进度.md'
    old=note.read_text('utf8').splitlines() if note.exists() else []
    same_today=bool(old and old[0].startswith(today))
    previous_head=old[:3]
    if old and old[0].startswith(today):
        old=old[3:]
    update=[f'{today}｜已归档{coverage["rows"]:,}条，状态{len(states):,}日，标注{len(labels)}/{len(expected)}日（动作{actions:,}、预判{predictions:,}）；质量关{passed}：动作{action_rate:.1f}%、预判{prediction_rate:.1f}%，错归属{gate.get("wrong_speaker","待查")}。把握：高。',
            '明天：'+next_step,
            f'卡在哪：'+(gate.get('blocked_reason','')+'；' if missing_days else '')+f'{vm}条语音、{im}条图片消息缺原件。20:20当日标注后按P1放行条件接human-j，周五20:40周报。']
    book=WORK/'trader/带教/J解读本.md'
    cursor=re.search(r'^历史消化进度：.*$',book.read_text('utf-8-sig'),re.M) if book.exists() else None
    if cursor:
        data=f'；数据：归档{coverage["rows"]:,}条、完整标注{len(labels)}/{len(expected)}日'
        if same_today and len(previous_head)==3 and ('历史' in previous_head[0] or '累计' in previous_head[0]):
            update=[previous_head[0].split('；数据：',1)[0]+data,*previous_head[1:]]
        else:
            update[0]=f'{today}｜'+cursor[0]+data
            update[1]='明天/接着：沿精华顶部历史游标继续逐日核读，复用已付费响应；过滤旧日不自动重试。'
    note.write_text('\n'.join(update+old)+'\n','utf8')
    if not missing_days:
        gate.pop('blocked_reason',None)
        gate['next_step']='第5节归纳方法库，第6节建立案例库'
        write(HERE/'data/quality_gate.json',gate)
    print(json.dumps(dict(label_days=len(labels),expected_days=len(expected),actions=actions,predictions=predictions,
                         missing_days=missing_days,baseline_comparison_days=len(comparison)),ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
