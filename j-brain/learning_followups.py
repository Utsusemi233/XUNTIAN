"""Consume the market owner's completed observations; no fetching or grading."""
from datetime import datetime
import json
from pathlib import Path

from data_pipeline import HERE, TZ, stamp
from learning_notes import daily_path

SOURCE=HERE.parent/'trader/data/forecast_paths/followups/results.jsonl'


def number(value):
    return '缺' if value is None else f'{value:.4f}'.rstrip('0').rstrip('.')


def limit(value, kind):
    if kind in ('index','board_index'):return '指数不适用'
    return '未知' if value is None else '是' if value else '否'


def consume(book, *, through=None, source=SOURCE, records=None):
    if records is None and not source.exists():return dict(status='awaiting_market_delivery',appended=0)
    now=datetime.now(TZ);count=0;objects=0;days=set()
    rows=records if records is not None else (json.loads(line) for line in source.read_text('utf-8-sig').splitlines())
    for row in rows:
        candidate=row['candidate'];day=candidate['published_at'][:10]
        if through and day>through:continue
        path=daily_path(book,day)
        if not path.exists():continue
        formed=row.get('formed_at')
        if not formed or stamp(formed)>now:continue
        token=f"<!-- j-market-followup:{candidate['id']}:{formed} -->"
        body=path.read_text('utf-8-sig')
        if token in body:continue
        if not row.get('objects'):
            if f"<!-- j-market-followup:{candidate['id']}:" not in body:continue
            old_title=f"### 后续行情观察｜{candidate['id']}"
            body=body.replace(old_title,f"### 已撤销的行情观察｜{candidate['id']}\n**对象映射已撤销；本段价格不再作为原判断的后续走势。**")
            reasons='；'.join(dict.fromkeys(g.get('status','对象未确认') for g in row.get('object_gaps',[])))
            body+='\n\n'+token+f"\n### 后续行情更正｜{candidate['id']}\n整理/可用时间：{now.isoformat()}；行情材料形成于{formed}。\n原对象：{candidate.get('target')}。当前没有可靠行情对象；旧映射撤销，后续走势仍待定位。\n依据：{reasons}。不由旧板块价格判个股结果，未生成命中或收益。\n"
            path.write_text(body,'utf8');count+=1;days.add(day)
            continue
        lines=['',token,f"### 后续行情观察｜{candidate['id']}",
            f"整理/可用时间：{now.isoformat()}；行情材料形成于{formed}。",
            f"原发言：{candidate['published_at']}；原对象：{candidate.get('target')}；原期限：{candidate.get('horizon')}。",
            '消息ID：'+', '.join(candidate.get('source_ids',[])),
            '以下复用行情线的原数值。原句提及证券不等于已核为预判对象；固定3交易日窗不自动取代原期限，未生成命中或收益。']
        for obj in row['objects']:
            kind=obj['kind'];lines+=['',f"**{obj['id']}｜{kind}**"]
            for item in obj.get('sessions',[]):
                offset=item['offset']
                if offset not in (0,1,3):continue
                if item.get('status')!='available':
                    lines.append(f"- D+{offset} {item['day']}：{item.get('status','缺数据')}。");continue
                if offset==0:
                    close=item.get('after_message_close')
                    lines.append(f"- 当日 {item['day']}：发言后收盘{number(close)}；收盘涨停{limit(item.get('closed_at_limit_up'),kind) if close is not None else '无发言后收盘'}；日线没有发言后完整高低，整日高低只属背景。")
                    if close is None:lines.append('  原句晚于当日收盘或收盘缺失，不把已过的收盘改成未来结果。')
                else:
                    lines.append(f"- D+{offset} {item['day']}：高{number(item.get('after_message_high'))}，低{number(item.get('after_message_low'))}，收{number(item.get('after_message_close'))}；收盘涨停{limit(item.get('closed_at_limit_up'),kind)}，触及涨停{limit(item.get('touched_limit_up'),kind)}。")
            period=obj.get('next_three_sessions',{})
            lines.append('后3交易日合计观察：'+', '.join(period.get('dates',[]))+
                f"；高{number(period.get('high'))}、低{number(period.get('low'))}、第3日收{number(period.get('close_on_third_session'))}；期间收盘涨停{limit(period.get('any_close_at_limit_up'),kind)}。")
            lines.append('完成状态：'+period.get('status','缺数据')+'。')
            objects+=1
        for item in row.get('observed_intraday_sources',[]):
            lines.append(f"已有分钟栏 {item.get('symbol')} {item.get('native_interval_minutes')}分钟：已观测高{number(item.get('high'))}、低{number(item.get('low'))}、末栏收{number(item.get('last_observed_close'))}；不是完整发言后极值证明。")
        lines.append('来源：trader/data/forecast_paths/followups/results.jsonl；原生粒度、复权及取得钟沿该条原元数据。')
        with path.open('ab') as handle:handle.write(('\n'.join(lines)+'\n').encode('utf8'))
        count+=1;days.add(day)
    return dict(status='market_observations_consumed',appended=count,objects=objects,days=len(days),
                available_at=now.isoformat())
