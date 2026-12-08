"""Read Claude/Owner rules; preserve the version used by each decision."""
from datetime import datetime, timedelta
from pathlib import Path
import re

from tournament import TZ
from trader.teaching_context import read_teaching_context
from trader import policy29

HERE=Path(__file__).resolve().parent
GUIDE=HERE.parent/'notes/蓝图3.0/巡天蓝图3.0_执行指南.md'
RULES=HERE/'守则.md'
TEACHING=HERE/'带教/J解读本.md'
DIRECTIVES=HERE.parent/'notes/测试设计/总监督指令.md'
START='2026-11-06'  # #25-B brings the first paper decision forward to tonight.


def owner_comment(markdown):
    match=re.search(r'(?:^|\n)## Owner 批注[ \t]*\r?\n(.*?)(?=\r?\n## 编译说明[ \t]*(?:\r?\n|$)|\Z)',markdown,re.S)
    if not match:return ''
    # Remove only our own placeholder, never paraphrase the Owner's writing.
    note='\n'.join(line for line in match[1].splitlines()
        if line.strip()!='（待 Owner 填写）').strip('\r\n')
    return note if note.strip() else ''


def teaching(cutoff,*,daily_dir=None,day=None,collect=False,keywords=(),max_chars=18000):
    """Read the two-layer J sources and visible Owner annotations, never append.

    collect remains a caller-compatible argument; the producer alone writes
    the essence/archive. Owner's own plan annotations remain literal inputs.
    """
    result=read_teaching_context(TEACHING,cutoff,decision_day=day)
    day=day or cutoff.astimezone(TZ).date().isoformat()
    body=result['body'];notes=[];sources=[];seen=set()
    if daily_dir is not None:
        for path in sorted(Path(daily_dir).glob('????-??-??*.md')):
            source=path.name[:10]
            if source>day:continue
            available=datetime.fromtimestamp(path.stat().st_mtime,TZ)
            if available>cutoff:continue
            note=owner_comment(path.read_text('utf-8-sig'))
            if not note or note in seen or note in body:continue
            seen.add(note)
            notes.append(f'## Owner 原文批注 · {source}\n\n'+note)
            sources.append(dict(source_day=source,path=str(path),available_at=available.isoformat(),included_bytes=len(note.encode('utf8'))))
    if notes:body+='\n\n'+'\n\n'.join(notes)
    result.update(body=body,status='read_before_decision' if body else result['status'],
        collected_daily_comments=0,visible_daily_comments=len(notes),owner_comment_sources=sources)
    result['projection'].update(included_bytes=len(body.encode('utf8')),projected_chars=len(body),
        owner_comment_bytes=sum(r['included_bytes'] for r in sources))
    return result


def text():
    if RULES.exists():return RULES.read_text('utf-8-sig'),str(RULES)
    source=GUIDE.read_text('utf-8-sig')
    start=re.search(r'^## 3\.',source,re.M).start()
    end=re.search(r'^## 6\.',source,re.M).start()
    return source[start:end].strip(),str(GUIDE)+' 第3–5节（Claude尚未写入守则）'


def version(db,day,*,rehearsal=False,now=None):
    now=now or datetime.now(TZ)
    db.execute('''CREATE TABLE IF NOT EXISTS trader_rule_versions(
        version TEXT PRIMARY KEY, effective_from TEXT, body TEXT, source TEXT)''')
    body,source=text()
    if '# 巡天交易员守则 v2' in body and (rehearsal or day>=policy29.EFFECTIVE):
        identifier='screenplay-v2-20261109'
        with db:db.execute('INSERT OR IGNORE INTO trader_rule_versions VALUES(?,?,?,?)',
            (identifier,policy29.EFFECTIVE,body,source))
        return dict(version=identifier,effective_from=policy29.EFFECTIVE,body=body,source=source)
    approved=DIRECTIVES.read_text('utf-8-sig') if DIRECTIVES.exists() else ''
    heading='### 二、交易规则（回测、纸面撮合、每日预案都按这一节执行）'
    if heading in approved:
        if not db.execute('SELECT 1 FROM trader_rule_versions LIMIT 1').fetchone():
            with db:db.execute('INSERT INTO trader_rule_versions VALUES(?,?,?,?)',('v1-'+START,START,body,source))
        body=approved.split(heading,1)[1].split('### 三、',1)[0].strip()
        source=str(DIRECTIVES)+' #29重写版第二节'
        with db:
            db.execute('INSERT OR IGNORE INTO trader_rule_versions VALUES(?,?,?,?)',
                (policy29.VERSION,policy29.EFFECTIVE,body,source))
        if rehearsal or day>=policy29.EFFECTIVE:
            row=db.execute('SELECT version,effective_from,body,source FROM trader_rule_versions WHERE version=?',(policy29.VERSION,)).fetchone()
            return dict(zip(('version','effective_from','body','source'),row))
        previous=db.execute('SELECT version,effective_from,body,source FROM trader_rule_versions WHERE effective_from<=? ORDER BY rowid DESC LIMIT 1',(day,)).fetchone()
        if previous:return dict(zip(('version','effective_from','body','source'),previous))
        body,source=text()
    last=db.execute('SELECT version,effective_from,body,source FROM trader_rule_versions ORDER BY rowid DESC LIMIT 1').fetchone()
    if last is None or last[2]!=body:
        count=db.execute('SELECT count(*) FROM trader_rule_versions').fetchone()[0]+1
        effective=START if last is None else max(START,(now.date()+timedelta(days=7-now.weekday())).isoformat())
        identifier=f'v{count}-{now.date().isoformat()}'
        with db:db.execute('INSERT INTO trader_rule_versions VALUES(?,?,?,?)',(identifier,effective,body,source))
    if rehearsal:
        row=db.execute('SELECT version,effective_from,body,source FROM trader_rule_versions ORDER BY rowid DESC LIMIT 1').fetchone()
    else:
        row=db.execute('SELECT version,effective_from,body,source FROM trader_rule_versions WHERE effective_from<=? ORDER BY rowid DESC LIMIT 1',(day,)).fetchone()
    if row is None:raise ValueError('该日尚无生效守则')
    return dict(zip(('version','effective_from','body','source'),row))
