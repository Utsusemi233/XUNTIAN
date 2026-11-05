"""J 群聊合并、媒体索引和仅用当日及以前行情的市场状态。"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3

HERE = Path(__file__).resolve().parent
WORK = HERE.parent
PRIVATE = WORK / 'private'
RAW = PRIVATE / 'notebook_working/D_证券比赛/J神认知链研究库/01_原始资料'
CONT = PRIVATE / 'research/jj-skill-building/20261031_全群盘面与模式转变/continuations'
DB = PRIVATE / 'data_feeds/qq/validation-20261022T153728Z/messages.sqlite'
PROFILE = json.loads((PRIVATE/'research/speaker-edge-20261105/j/coverage.json').read_text('utf-8-sig'))
IDENTITY = PROFILE['identity']
UID, UIN = IDENTITY['uid'], str(IDENTITY['uin'])
GROUPS = set(PROFILE['groups'])
TZ = timezone(timedelta(hours=8))


def read(path):
    return json.loads(Path(path).read_text('utf-8-sig'))


def write(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+'\n', 'utf8')


def jsonl(path):
    if Path(path).exists():
        with Path(path).open(encoding='utf-8-sig') as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def stamp(value):
    t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError('消息时间缺少时区')
    return t


def local_day(row):
    return stamp(row['time']).astimezone(TZ).date().isoformat()


def trading_calendar():
    import numpy as np
    with np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:
        days=set(str(d) for d in z['days'])
    cache=read(PRIVATE/'research/market-patterns-20261105/market-cache.json')
    path=Path(cache['provider'])/'calendars/day_future.txt'
    if path.exists():
        days.update(path.read_text('utf-8-sig').splitlines())
    return sorted(days)


def closed_days(days,now=None):
    now=now or datetime.now(TZ)
    today=now.astimezone(TZ).date().isoformat()
    return sorted(d for d in days if d<today or (d==today and now.astimezone(TZ).hour>=15))


def refresh_indices():
    import akshare as ak
    import requests
    original=requests.sessions.Session.request
    def bounded(self,method,url,**kwargs):
        kwargs.setdefault('timeout',15)
        return original(self,method,url,**kwargs)
    requests.sessions.Session.request=bounded
    target=closed_days(trading_calendar())[-1]
    path=HERE/'data/index_daily.json'
    records=read(path) if path.exists() else []
    merged={(r['symbol'],r['session']):r for r in records}
    for symbol in ('SH000300','SZ399006','SH000688'):
        last=max((day for sym,day in merged if sym==symbol),default='')
        if last>=target:
            continue
        frame=ak.stock_zh_index_daily(symbol=symbol.lower())
        frame=frame.rename(columns={'date':'session'})
        frame['session']=frame['session'].astype(str);frame['symbol']=symbol
        for row in json.loads(frame.to_json(orient='records')):
            if row['session']<=target:
                merged[(symbol,row['session'])]=row
    write(path,list(merged.values()))
    print(json.dumps(dict(indices=3,through=target,rows=len(merged))),flush=True)


def forward_rows(last_day,days):
    """Reuse the tournament's actual closing observations and availability checks."""
    import importlib.util
    import numpy as np
    folder=PRIVATE/'research/market-patterns-20261105/forward/observations'
    candidates={p.name[:10] for p in folder.glob('*.json.gz') if p.name[:10]>=last_day}
    eligible=sorted(candidates & set(closed_days(days)))
    if not eligible:
        return []
    spec=importlib.util.spec_from_file_location('jbrain_tournament_market',WORK/'tournament/market.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    market=module.Market(mode='forward')
    output=[]
    for day in eligible:
        if not market.ready(day):
            continue
        f=market.frame(day);s=market.stats(day);active=module._active(f);up=module._limits(f)
        touched=active&(f['upper']>0)&(f['high']>=f['upper']-f['factor']*.0051)
        position=market.calendar.index(day)
        premium=promotion=np.nan
        if position and market.ready(market.calendar[position-1]):
            prior=market.frame(market.calendar[position-1]);prior_up=module._limits(prior)
            pool=f.reindex(prior.index[prior_up]);valid=module._active(pool)&(pool['prev_close']>0)
            if valid.any():
                premium=float((pool.loc[valid,'close']/pool.loc[valid,'prev_close']-1).mean())
            multi=f.reindex(prior.index[prior_up&(prior['board_height']>=2)])
            known=module._active(multi)&(multi['upper']>0)
            if known.any():
                promotion=float(module._limits(multi)[known].mean())
        output.append(dict(date=day,up_count=s['up_count'],down_count=s['down_count'],
            valid_stock_count=s['stock_count'],limit_observed_count=s['limit_count'],turnover_yuan=s['turnover'],
            broken_limit_rate=float((touched&~up).sum()/touched.sum()) if touched.any() else np.nan,
            breadth=s['breadth'],max_height=s['max_height'],yesterday_limit_mean_return=premium,
            yesterday_multiboard_promotion=promotion,data_source='tournament_close'))
    return output


def exports():
    return (sorted((RAW/'01_聊天原始JSON').glob('*.json')) +
            sorted((RAW/'2026-09-27_周末双群').glob('*.json')) +
            sorted(CONT.glob('*/qq/*/original_export.json')) +
            sorted(Path('E:/XUNTIAN/originals/notebook/QQ_original_exports').glob('group_J*.json')) +
            sorted(DB.parent.joinpath('qce_exports').glob('group_J*.json')))


def ingest():
    data = HERE/'data'
    data.mkdir(exist_ok=True)
    for directory in ('labels', 'teach', 'methods', 'cases', 'node', 'tests', 'brain', 'reports'):
        (HERE/directory).mkdir(exist_ok=True)
    rows = {}
    conflicts = set()
    original_text = {}
    sources = []
    media = defaultdict(dict)
    # The delivered all-member corpus includes additional explicitly collected exports.
    for p in (data/'chat_all.jsonl', WORK/'handoff/claude/chat_all.jsonl'):
        for row in jsonl(p):
            rows[(str(row['gid']), str(row['id']))] = row
    files = exports()
    loaded = []
    for p in files:
        obj = read(p)
        gid = str(obj['chatInfo']['peerUid'])
        info = obj['chatInfo']
        label = str(info.get('name', info.get('peerName', '')))
        if gid not in GROUPS and ('J神' not in label and '高冲' not in label):
            continue
        GROUPS.add(gid)
        loaded.append((p, gid, obj['messages']))
    with sqlite3.connect(DB.as_uri()+'?mode=ro', uri=True) as con:
        for gid, payload in con.execute('SELECT gid,payload FROM versions ORDER BY firstCollectedAt'):
            if str(gid) in GROUPS:
                loaded.append((DB, str(gid), [json.loads(payload)]))

    def take(gid, msg, source):
        mid = str(msg['id'])
        elements = (msg.get('content') or {}).get('elements', [])
        sender = msg.get('sender') or {}
        text = ''.join(str(e.get('data', {}).get('text', '')) for e in elements if e.get('type') == 'text').strip()
        types = [e.get('type') for e in elements]
        reply = next((e.get('data', {}).get('referencedMessageId', e.get('data', {}).get('messageId'))
                      for e in elements if e.get('type') == 'reply'), None)
        attachments = []
        for e in elements:
            typ = e.get('type')
            if typ not in ('image', 'audio', 'video', 'file'):
                continue
            value = e.get('data') or {}
            attachments.append(dict(type=typ, filename=value.get('filename'), localPath=value.get('localPath'),
                                    url=value.get('url'), subType=value.get('subType'), duration=value.get('duration')))
        row = dict(gid=gid, id=mid, time=stamp(msg['time']).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z'),
                   sender_uid=sender.get('uid'), sender_name=sender.get('name'), text=text,
                   reply_to_id=str(reply) if reply else None,
                   media_type=[a['type'] for a in attachments], media_path=[],
                   forwarded='forward' in types, recalled=bool(msg.get('recalled')), system=bool(msg.get('system')))
        key = (gid, mid)
        old = rows.get(key)
        # The handoff flattens @ mentions and attachment markers into text.
        # Compare native text elements only against other native exports.
        if key in original_text and original_text[key] and text and original_text[key] != text:
            conflicts.add(key)
        if text:
            original_text[key] = text
        # Readable original text beats an empty/recalled export; latest DB may add media metadata.
        if old and old.get('text') and not text:
            row['text'] = old['text']
        rows[key] = row
        if attachments and sender.get('uid') == UID and str(sender.get('uin', UIN)) == UIN:
            for a in attachments:
                a['source'] = str(source)
                media[key][(a['type'], a['filename'])] = a

    for path, gid, messages in loaded:
        for msg in messages:
            take(gid, msg, path)
        if path != DB:
            sources.append(dict(path=str(path), gid=gid, rows=len(messages)))

    # Resolve only explicitly referenced local assets. No download of historical links.
    wanted = {a['filename'] for values in media.values() for a in values.values() if a['filename']}
    found = defaultdict(list)
    roots = [RAW, PRIVATE/'qq_media/H978/resources',
             Path('E:/XUNTIAN/originals/notebook/QQ_original_exports/resources'),
             DB.parent/'qce_exports/resources']
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob('*'):
            if p.is_file() and (p.name in wanted or p.name.split('_',1)[-1] in wanted):
                found[p.name].append(str(p))
    manifest = []
    for key, values in media.items():
        paths = []
        for a in values.values():
            source = Path(a['source'])
            candidates = []
            if a.get('localPath'):
                loc = Path(a['localPath'])
                candidates += [loc] if loc.is_absolute() else [source.parent/loc, source.parent/'resources'/loc]
                candidates += [PRIVATE/'qq_media/H978/resources'/loc]
            filename = a.get('filename') or ''
            matches = [str(p) for p in candidates if p.is_file()]
            matches += [p for name, ps in found.items() if filename and (name == filename or name.endswith('_'+filename)) for p in ps]
            a['path'] = next(iter(dict.fromkeys(matches)), None)
            if a['path']:
                paths.append(a['path'])
            row = rows[key]
            manifest.append(dict(gid=key[0], id=key[1], time=row['time'], text=row['text'], **a))
        rows[key]['media_path'] = list(dict.fromkeys(paths))
    ordered = sorted(rows.values(), key=lambda r: (r['time'], r['gid'], r['id']))
    for row in ordered:
        row.setdefault('media_type', [])
        row.setdefault('media_path', [])
        row['text_conflict'] = (row['gid'], row['id']) in conflicts
    with (data/'chat_all.jsonl').open('w', encoding='utf8') as f:
        for row in ordered:
            f.write(json.dumps(row, ensure_ascii=False)+'\n')
    with (data/'j_media.jsonl').open('w', encoding='utf8') as f:
        for row in manifest:
            f.write(json.dumps(row, ensure_ascii=False)+'\n')
    count = Counter(r['gid'] for r in ordered)
    coverage = []
    for gid in sorted(count):
        group = [r for r in ordered if r['gid'] == gid]
        gap = [r for r in group if '2026-09-28' <= local_day(r) <= '2026-10-14']
        coverage.append(dict(gid=gid, rows=len(group), start=local_day(group[0]), end=local_day(group[-1]),
                             gap_window_rows=len(gap), gap_days_present=sorted({local_day(r) for r in gap})))
    summary = dict(rows=len(ordered), j_rows=sum(r['sender_uid'] == UID for r in ordered),
                   earliest=ordered[0]['time'], latest=ordered[-1]['time'], groups=coverage,
                   conflicting_text_rows=len(conflicts), media=dict(Counter(r['type'] for r in manifest)),
                   media_local=dict(Counter(r['type'] for r in manifest if r['path'])), sources=sources)
    write(data/'coverage.json', summary)
    print(json.dumps({k:v for k,v in summary.items() if k != 'sources'}, ensure_ascii=False), flush=True)


def state_table():
    import numpy as np
    import pandas as pd
    with np.load(WORK/'handoff/claude/daily_ohlc.npz', allow_pickle=False) as bundle:
        z = {k:bundle[k] for k in ('days','symbols','open','high','low','close','volume','factor','upper','lower','amount')}
    days = z['days'].astype(str)
    close, high = z['close'], z['high']
    valid = np.ones(close.shape, bool)
    for k in ('open', 'high', 'low', 'close', 'volume'):
        valid &= np.isfinite(z[k]) & (z[k] > 0)
    tol = np.abs(z['factor'])*.0051
    known_up = valid & (z['upper'] > 0) & np.isfinite(z['upper'])
    known_down = valid & (z['lower'] > 0) & np.isfinite(z['lower'])
    up = known_up & (np.abs(close-z['upper']) <= tol)
    down = known_down & (np.abs(close-z['lower']) <= tol)
    touched = known_up & (high >= z['upper']-tol)
    prev = np.full_like(close, np.nan)
    prev[1:] = close[:-1]
    comparable = valid & np.isfinite(prev) & (prev > 0)
    symbols = z['symbols'].astype(str)
    shsz = np.array([s.startswith(('SH', 'SZ')) for s in symbols])
    turnover = np.where(valid & shsz, z['amount'], 0).sum(axis=1, dtype=float)
    out = pd.DataFrame({'date': days, 'up_count': up.sum(1), 'down_count': down.sum(1),
                        'valid_stock_count': valid.sum(1), 'limit_observed_count': known_up.sum(1),
                        'turnover_yuan': turnover})
    denom = touched.sum(1)
    out['broken_limit_rate'] = np.divide((touched & ~up).sum(1), denom, out=np.full(len(days), np.nan), where=denom>0)
    out['breadth'] = np.divide((comparable & (close>prev)).sum(1), comparable.sum(1), out=np.full(len(days), np.nan), where=comparable.sum(1)>0)
    out['turnover_change_5d'] = out.turnover_yuan/out.turnover_yuan.shift(5)-1
    heights = np.zeros(close.shape[1], dtype=np.int16)
    maxh, premium, promotion = [], [], []
    for t in range(len(days)):
        heights = np.where(up[t], heights+1, 0)
        maxh.append(int(heights.max()))
        yesterday = up[t-1] if t else np.zeros(close.shape[1], bool)
        eligible = yesterday & comparable[t]
        premium.append(float(np.mean(close[t,eligible]/prev[t,eligible]-1)) if eligible.any() else np.nan)
        multi = yesterday.copy()
        # Yesterday's 2+ board cohort, rather than all yesterday limit-up names.
        if t>=2:
            multi &= up[t-2]
        else:
            multi[:] = False
        multi &= known_up[t]
        promotion.append(float(up[t,multi].mean()) if multi.any() else np.nan)
    out['max_height'] = maxh
    out['yesterday_limit_mean_return'] = premium
    out['yesterday_multiboard_promotion'] = promotion
    out['data_source']='daily_ohlc'
    calendar=trading_calendar()
    fresh=forward_rows(str(days[-1]),calendar)
    if fresh:
        out=pd.concat([out,pd.DataFrame(fresh)],ignore_index=True).drop_duplicates('date',keep='last').sort_values('date')
    visible=closed_days(calendar)
    visible=[d for d in visible if d>=str(days[0])]
    out=out.set_index('date').reindex(visible).rename_axis('date').reset_index()
    out['data_source']=out['data_source'].fillna('unavailable')
    out['turnover_change_5d']=out.turnover_yuan/out.turnover_yuan.shift(5)-1
    index_days=out.date.to_numpy()
    sources = [PRIVATE/'research/market-patterns-20261105/grid/inputs/hs300-daily.json',
               WORK/'tournament/chinext-history.json',
               PRIVATE/'research/speaker-edge-20261105/scoring/market-v1/extra-index.daily.json',
               HERE/'data/index_daily.json']
    series = defaultdict(dict)
    for path in sources:
        if not path.exists():
            continue
        records = read(path)
        if isinstance(records, dict):
            records = records.get('rows', [])
        for r in records:
            day = r.get('session', r.get('day', r.get('date')))
            sym = r.get('symbol')
            if day and sym and r.get('close') is not None:
                series[sym][day] = r['close']
    for sym, short in [('SH000300','hs300'), ('SZ399006','chinext'), ('SH000688','star50')]:
        values = pd.Series(series.get(sym, {}), dtype=float).reindex(index_days)
        for window in (5,20):
            out[f'{short}_vs_ma{window}'] = (values/values.rolling(window, min_periods=window).mean()-1).to_numpy()
    hist = HERE/'data/concepts/history.parquet'
    out['concept_top3'] = '[]'
    out['concept_membership_lookahead'] = True
    concept_coverage=HERE/'data/concepts/coverage.json'
    coverage=read(concept_coverage) if concept_coverage.exists() else {}
    out['concept_universe_partial']=coverage.get('history_boards',0)<coverage.get('boards',1)
    if hist.exists():
        df = pd.read_parquet(hist)
        streaks = Counter()
        for day, group in df.groupby('date', sort=True):
            best = group.sort_values(['change_pct','code'], ascending=[False,True]).head(3)
            current = set(best.code)
            streaks = Counter({code:streaks[code]+1 for code in current})
            values = [dict(code=r.code, name=r.name, change_pct=r.change_pct, consecutive_top3=streaks[r.code]) for r in best.itertuples()]
            out.loc[out.date == day, 'concept_top3'] = json.dumps(values, ensure_ascii=False)
    out = out.loc[(out.date >= '2020-08-01') & (out.date <= datetime.now(TZ).date().isoformat())]
    out.to_parquet(HERE/'data/state_daily.parquet', index=False)
    stats = dict(rows=len(out), start=out.date.min(), end=out.date.max(),
                 null_counts=out.isna().sum().astype(int).to_dict(),
                 concept_days=int((out.concept_top3 != '[]').sum()))
    write(HERE/'data/state_coverage.json', stats)
    print(json.dumps(stats, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('command', choices=['ingest', 'state','indices'])
    args = p.parse_args()
    {'ingest':ingest,'state':state_table,'indices':refresh_indices}[args.command]()
