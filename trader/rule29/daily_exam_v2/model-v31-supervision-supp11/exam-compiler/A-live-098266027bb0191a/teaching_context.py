"""Read the J essence and exactly three dated notes, without writing either.

The window is the signal day and two preceding calendar days. Missing dates
stay missing; older archive chapters are never substituted. A file modified
after the decision cutoff cannot reconstruct its earlier contents.
"""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import re

TZ=timezone(timedelta(hours=8))
ESSENCE_MAX_BYTES=20_000
STAMP=r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})'
AVAILABLE=re.compile(r'(?:整理于|整理/可用时间[：:]|实际可用时间[：:]|可见时间[：:]|收录时间[：:]|观察结果可用时间[：:])\s*('+STAMP+')')
QUOTE_TIME=re.compile(r'^\s*-\s*('+STAMP+r')(?=[｜|\s])',re.M)
J_QUOTE_TIME=re.compile(r'^\s*-\s*('+STAMP+r')[｜|]\s*J[｜|]',re.M)


def _time(value):
    at=datetime.fromisoformat(value.replace('Z','+00:00')) if isinstance(value,str) else value
    if at.tzinfo is None:raise ValueError('Teaching cutoff needs an actual timezone')
    return at


def _visible(body,cutoff):
    return all(_time(value)<=cutoff for pattern in (AVAILABLE,QUOTE_TIME) for value in pattern.findall(body))


def project_teaching(body,cutoff,*,available_at,keywords=(),max_chars=18000,decision_day=None):
    """Compatibility entry point for an already-read essence snapshot.

    Old keyword/history selection and character budgets no longer apply.
    Oversized books are not shortened or returned under another field.
    """
    cutoff,available_at=_time(cutoff),_time(available_at)
    size=len(body.encode('utf8'))
    status=('not_available_at_this_cutoff' if available_at>cutoff else
        'essence_exceeds_20KB' if size>ESSENCE_MAX_BYTES else
        'content_not_yet_visible' if not _visible(body,cutoff) else
        'empty' if not body.strip() else 'read')
    text=body if status=='read' else ''
    return dict(body=text,status=status,source_bytes=size,source_chars=len(body),
        included_bytes=len(text.encode('utf8')),projected_chars=len(text),essence_limit_bytes=ESSENCE_MAX_BYTES)


def _read(path,cutoff,*,source_id,source_day=None,essence=False):
    row=dict(id=source_id,path=str(path),source_day=source_day,status='missing',source_bytes=0,included_bytes=0,has_j_material=False,j_source_days=[])
    if not path.exists():return '',row
    stat=path.stat();available=datetime.fromtimestamp(stat.st_mtime,TZ)
    row.update(source_bytes=stat.st_size,available_at=available.isoformat(),clock_basis='actual_file_modified_at')
    if available>cutoff:row['status']='not_available_at_this_cutoff';return '',row
    if essence and stat.st_size>ESSENCE_MAX_BYTES:
        row['status']='essence_exceeds_20KB';return '',row
    body=path.read_text('utf-8-sig')
    stat=path.stat();available=datetime.fromtimestamp(stat.st_mtime,TZ)
    row.update(available_at=available.isoformat(),source_bytes=stat.st_size)
    if available>cutoff:row['status']='not_available_at_this_cutoff';return '',row
    if essence and len(body.encode('utf8'))>ESSENCE_MAX_BYTES:
        row['status']='essence_exceeds_20KB';return '',row
    if not _visible(body,cutoff):row['status']='content_not_yet_visible';return '',row
    if not body.strip():row['status']='empty';return '',row
    quote_days=sorted({_time(t).astimezone(TZ).date().isoformat() for t in J_QUOTE_TIME.findall(body)})
    row.update(status='read',included_bytes=len(body.encode('utf8')),has_j_material=bool(quote_days),j_source_days=quote_days)
    return body,row


def read_teaching_context(path,cutoff,*,keywords=(),max_chars=18000,decision_day=None):
    """Shared read-only consumer for trader, plan and existing J-learning callers."""
    path=Path(path);cutoff=_time(cutoff)
    day=datetime.fromisoformat(decision_day).date() if decision_day else cutoff.astimezone(TZ).date()
    if day>cutoff.astimezone(TZ).date():raise ValueError('Teaching signal day is after cutoff')
    days=[(day-timedelta(days=i)).isoformat() for i in (2,1,0)]
    body,essence=_read(path,cutoff,source_id='J:essence',essence=True)
    parts=[body] if body else [];daily=[]
    for date in days:
        text,row=_read(path.parent/'逐日'/f'{date}.md',cutoff,source_id='J:daily:'+date,source_day=date)
        daily.append(row)
        if text:parts.append(f'## 本次逐日选读 · {date}\n\n本篇归档日：{date}；原话按各自标注日期解释，历史引用不作当日新观点。\n\n'+text)
    text='\n\n'.join(parts)
    return dict(body=text,status='read_before_decision' if text else 'awaiting_dated_teaching',
        essence=essence,daily_notes=daily,missing_days=[r['source_day'] for r in daily if r['status']!='read'],
        projection=dict(mode='essence_plus_three_calendar_days',decision_day=day.isoformat(),
            requested_days=days,essence_limit_bytes=ESSENCE_MAX_BYTES,
            essence_source_bytes=essence['source_bytes'],essence_included_bytes=essence['included_bytes'],
            daily_included_bytes=sum(r['included_bytes'] for r in daily),
            source_bytes=essence['source_bytes']+sum(r['source_bytes'] for r in daily),
            included_bytes=len(text.encode('utf8')),projected_chars=len(text)),
        usage='Owner纠正优先；模型/Claude的待确认条目仍待确认。精华中的历史例子不作今日新观点。逐日窗口以信号日为锚，缺日不补旧章节；后来补齐的行情结果不得倒灌早于该文件实际可用时间的决定。')
