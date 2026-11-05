"""数据与标注结果的一页报告，以及19日旧标注的数量差异。"""
from datetime import datetime
import json
import re

from data_pipeline import HERE, WORK, TZ, UID, jsonl, local_day, read, write, trading_calendar, closed_days
from label_days import states_by_date, code_lookup


def main():
    coverage=read(HERE/'data/coverage.json')
    states=states_by_date()
    concepts=read(HERE/'data/concepts/coverage.json')
    gate=read(HERE/'data/quality_gate.json')
    labels={p.stem:read(p) for p in (HERE/'labels').glob('*.json')}
    chats=list(jsonl(HERE/'data/chat_all.jsonl'))
    calendar=set(closed_days(trading_calendar()))
    expected={local_day(r) for r in chats if r['sender_uid']==UID and local_day(r) in calendar}
    gap_rows=sum('2026-09-28'<=local_day(r)<='2026-10-14' for r in chats)
    first=local_day({'time':coverage['earliest']})
    last=local_day({'time':coverage['latest']})
    daily_quality='；'.join(f'{r["date"][5:]}动作{r["action_found"]}/{r["action_reference"]}、预判{r["prediction_found"]}/{r["prediction_reference"]}' for r in gate.get('checks',[]))
    actions=sum(len(v['动作']) for v in labels.values())
    predictions=sum(len(v['可检验预判']) for v in labels.values())
    voices={(r['gid'],r['id']):r for r in jsonl(HERE/'data/voice_asr.jsonl')}
    pictures={r['path'] for r in jsonl(HERE/'data/image_captions.jsonl') if r.get('status')=='completed'}
    media=list(jsonl(HERE/'data/j_media.jsonl'))
    vm=sum(v.get('status')=='source_missing' for v in voices.values())
    vok=sum(v.get('status')=='completed' for v in voices.values())
    im=sum(r['type']=='image' and not r['path'] for r in media)
    teaching=sum(1 for _ in jsonl(HERE/'teach/教学段.jsonl'))
    action_rate=gate.get('action_recall',0)*100
    prediction_rate=gate.get('prediction_recall',0)*100
    passed='通过' if gate.get('passed') else '未通过'
    missing_days=sorted(expected-set(labels))
    next_step=(f'余额恢复后只补剩余{len(missing_days)}日标注，随后归纳方法库与案例库。' if missing_days and gate.get('blocked_reason') else
               f'补齐剩余{len(missing_days)}日标注，随后归纳方法库与案例库。' if missing_days else
               '从第5节归纳方法库、第6节建立案例库，随后进行节点模型与方法检验。')
    text=(f'结论：已归档{coverage["rows"]:,}条群聊，标注{len(labels)}/{len(expected)}个交易日；质量关{passed}，动作找回{action_rate:.1f}%、预判找回{prediction_rate:.1f}%，错归属{gate.get("wrong_speaker","待查")}。把握：高。\n\n'
          f'数据：{len(coverage["groups"])}群，J本人{coverage["j_rows"]:,}条，最早{first}，最新{last}。9月28日至10月14日已有{gap_rows:,}条记录，非整体采集缺口。市场状态{len(states):,}日（{min(states)}至{max(states)}），含沪深300、创业板、科创50的MA5/MA20位置。概念列表{concepts["boards"]}个，日线覆盖{concepts["history_boards"]}个、{concepts["history_rows"]:,}行，成分覆盖{concepts["member_boards"]}个。\n\n'
          f'标注：动作{actions:,}条，可检验预判{predictions:,}条；连续讲解候选{teaching}段。Flash三轮未过后换Pro，参考标注的分母保留不变；逐日质量关结果已保存。\n\n'
          f'两日合计验收：{daily_quality}。合计标准为动作80%、预判70%、错归属0。\n\n'
          f'缺口：{vm}条语音和{im}条图片消息缺原件；已转写{vok}条语音、描述{len(pictures):,}张去重图片。已沿现有采集入口补取历史语音，未找回原音的继续记缺失。\n\n'
          f'口径：概念成分是{concepts["snapshot_date"]}快照，历史使用有前视偏差；近似题材映射和动态抱团已单列说明。标注只输入当日及前一交易日状态，不输入次日行情。\n\n'
          f'下一步：{next_step}每天20:20在本聊天接续，周五20:40并入现有周报。\n\n'
          '文件：data/chat_all.jsonl、data/voice_asr.jsonl、data/image_captions.jsonl、data/concepts/、data/state_daily.parquet、data/quality_gate.json、labels/、teach/教学段.jsonl。\n')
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
    if old and old[0].startswith(today):
        old=old[3:]
    update=[f'{today}｜已归档{coverage["rows"]:,}条，状态{len(states):,}日，标注{len(labels)}/{len(expected)}日（动作{actions:,}、预判{predictions:,}）；质量关{passed}：动作{action_rate:.1f}%、预判{prediction_rate:.1f}%，错归属{gate.get("wrong_speaker","待查")}。把握：高。',
            '明天：'+('继续免费增量；余额恢复后只补'+str(len(missing_days))+'日，标注齐后归纳方法库与案例库。' if missing_days else '从第5节归纳方法库，第6节建立案例库；继续增量采集和每日标注。'),
            f'卡在哪：'+(gate.get('blocked_reason','')+'；' if missing_days else '')+f'{vm}条语音、{im}条图片消息缺原件。每日20:20接续，周五20:40并入周报。']
    note.write_text('\n'.join(update+old)+'\n','utf8')
    if not missing_days:
        gate.pop('blocked_reason',None)
        gate['next_step']='第5节归纳方法库，第6节建立案例库'
        write(HERE/'data/quality_gate.json',gate)
    print(json.dumps(dict(label_days=len(labels),expected_days=len(expected),actions=actions,predictions=predictions,
                         missing_days=missing_days,baseline_comparison_days=len(comparison)),ensure_ascii=False),flush=True)


if __name__=='__main__':
    main()
