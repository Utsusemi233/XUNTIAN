"""Import public review cases; late observations have their own non-scoring mode."""
from bisect import bisect_left
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import sys

ROOT=Path(__file__).resolve().parent
TZ=timezone(timedelta(hours=8))
TEMPLATE='easyk_beats_hs300_10d'
START='2026-11-09'  # first regular weekly capture after the 11/5 bootstrap
INDICES={'科创50':'SH000688','沪深300':'SH000300','创业板指':'SZ399006'}


@lru_cache(maxsize=2)
def _extra_indices(path,mtime):
    raw=json.loads(path.read_text('utf8'))
    return {(r['session'],r['symbol']):r for r in (raw if isinstance(raw,list) else raw['rows'])}


def bar(m,day,symbol):
    if symbol in INDICES.values():
        data=m.index_bar(day,symbol)
        if not data:
            path=ROOT.parent/'j-brain/data/index_daily.json'
            if path.exists(): data=_extra_indices(path,path.stat().st_mtime_ns).get((day,symbol))
        return data
    if not m.ready(day):return None
    f=m.frame(day)
    if symbol in f.index and f.at[symbol,'volume']>0:return f.loc[symbol]
    return None


def settle(m,day,rule):
    first,last,s=rule['entry'],rule['end'],rule['symbol']
    if not (first and last and s) or day < last:return 'pending'
    obs=[]
    for symbol in (s,'SH000300'):
        a,b=bar(m,first,symbol),bar(m,last,symbol)
        if a is None or b is None:return 'pending'
        op,cl=a.get('open'),b.get('close')
        if not all(isinstance(n,(int,float)) or hasattr(n,'item') for n in (op,cl)):return 'pending'
        if not all(math.isfinite(n) and n>0 for n in (op,cl)):return 'pending'
        obs.append(cl/op)
    return int(obs[0]>obs[1])


def ingest(db,market,rows,now,bootstrap=False):
    # Existing cases keep their first observation/mode on subsequent weekly mentions.
    stamp=now.isoformat(timespec='microseconds');counts={}
    with db:
        db.execute("INSERT OR IGNORE INTO forecasters VALUES('ext-easyk','external','1','公开方向固定映射；仅入场前观察且映射明确的题进入前向')")
        for r in rows:
            key=[r[k] for k in ('event_name','factor_pack','asset','direction','trigger_date','entry_date')]
            qid='easyk:'+hashlib.sha256(json.dumps(key,ensure_ascii=False).encode()).hexdigest()
            if db.execute('SELECT 1 FROM questions WHERE qid=? AND mode IN (?,?)', (qid,'easyk-reference','forward')).fetchone():continue
            entry=r['entry_date']; at=datetime.fromisoformat(r['observed_at']).astimezone(TZ)
            if at>now or r['source_published_date']>at.date().isoformat():raise ValueError('invalid source clock')
            symbol=INDICES.get(r['asset'],r['mapping'].get('symbol'))
            ci=bisect_left(market.calendar,entry)
            local=bool(symbol and symbol!='SH000300' and ci<len(market.calendar) and market.calendar[ci]==entry)
            end=market.calendar[ci+9] if local and ci+9<len(market.calendar) else None
            deadline=datetime.combine(datetime.fromisoformat(entry).date(),time(9,15),TZ)
            mapping_verified=(r['asset'] in ('科创50','创业板指') or
                              r['mapping'].get('status')=='point_in_time_verified')
            live=bool(not bootstrap and at.date().isoformat()>=START and now<deadline and end and
                      at<deadline and r['source_published_date']<=entry and mapping_verified)
            mode='forward' if live else 'easyk-reference'
            reason=('入场前公开与本机入库' if live else '事后公开或映射/时点不可核验；不参与关口')
            rule=dict(metric='easyk_10d',entry=entry,end=end,symbol=symbol,benchmark='SH000300')
            y=settle(market,now.date().isoformat(),rule) if (not live and end) else 'pending'
            status='open' if live else ('resolved' if y in (0,1) else 'reference')
            p=.65 if r['direction']=='利多' else .35
            base=None
            if live:
                avg,n=db.execute("SELECT AVG(outcome),COUNT(outcome) FROM questions WHERE mode='forward' AND template=? AND status='resolved' AND resolved_at<?",(TEMPLATE,stamp)).fetchone()
                base=float(avg) if n else .5
            provenance={k:r[k] for k in ('event_name','factor_pack','asset','direction','trigger_date','source_url','source_case_id','source_published_date','observed_at')}
            provenance.update(reason=reason,gate_eligible=live,absolute_to_relative_proxy=True,mapping=symbol)
            db.execute('INSERT INTO questions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                       (mode,qid,now.date().isoformat(),stamp,'external',TEMPLATE,r['asset'],
                        f"{r['asset']}自{entry}开盘至第10个交易日收盘是否跑赢沪深300？",
                        json.dumps(rule,ensure_ascii=False),json.dumps(provenance,ensure_ascii=False),
                        10,end,base,status,y if y in (0,1) else None,stamp if y in (0,1) else None,reason))
            db.execute('INSERT INTO forecasts VALUES(?,?,?,?,?,?,0)',(mode,qid,'ext-easyk',p,stamp,reason))
            if live:db.execute('INSERT INTO forecasts VALUES(?,?,?,?,?,?,0)',(mode,qid,'baseline',base,stamp,'同模板已到期基础率；无前向历史用0.5'))
            counts[mode]=counts.get(mode,0)+1
    return counts


def main(action):
    from market import Market
    if action not in ('bootstrap','weekly'):raise ValueError(action)
    if action=='weekly':
        from easyk_weekly import weekly
        weekly()
    data=json.loads((ROOT/'easyk/events.json').read_text('utf8'))
    with sqlite3.connect(ROOT/'tournament.sqlite',timeout=60) as db:
        return ingest(db,Market('forward'),data['records'],datetime.now(TZ),bootstrap=action=='bootstrap')


if __name__=='__main__': print(json.dumps(main(sys.argv[1]),ensure_ascii=False))
