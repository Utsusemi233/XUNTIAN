"""Answer existing P1 state/industry questions with the observed supply rule."""
from bisect import bisect_right
from collections import defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import sqlite3
import sys

import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from tournament import DB,TZ,_stamp
from forward_ops import require_window
from p1_phase import released
from features import AMOUNTS,INDEX,CSRC_TO_INDEX,build,denominators,industry_lookup
from rule_supply import _instant

ID='rule-supply'
VERSION='supply-est.1'
TEMPLATES=('hs300_positive_5d','chinext_beats_hs300_5d','index_beats_hs300_20d','index_beats_hs300_60d')
LIVE=HERE/'live'


def live_denominators(day, market, prices):
    """Last observed free shares, repriced at the signal close; unmapped stocks stay missing."""
    with np.load(HERE/'free-float-stock-values.npz') as source:
        days=source['days'].astype(str);symbols=source['symbols'].astype(str)
        values=source['free_float_yuan'][days<=day];days=days[days<=day]
    positions=np.where(np.isfinite(values)&(values>0),np.arange(len(days))[:,None],-1).max(axis=0)
    shares={}
    for j,i in enumerate(positions):
        if i<0:continue
        _,price=prices.before(symbols[j],days[i])
        if np.isfinite(price) and price>0:shares[symbols[j]]=values[i,j]/price
    frame=market.frame(day)
    raw=frame.close/frame.factor
    free=pd.Series(shares,dtype=float).reindex(frame.index)*raw
    scope=frame.industry.astype(str).str[:3].map(CSRC_TO_INDEX)
    rows=[]
    for name in ('market',*INDEX):
        mask=pd.Series(True,index=frame.index) if name=='market' else scope.eq(name)
        known=free[mask & np.isfinite(raw) & raw.gt(0)]
        rows.append(dict(day=day,scope=name,observed_free_float_yuan=known.sum(min_count=1),
            price_observed=int((mask & raw.gt(0)).sum()),free_covered=int(known.notna().sum())))
    return rows


def prepare(day, market, clock=lambda:datetime.now(TZ)):
    """Fetch only the new session; previous live captures and all missing dates retain their scope."""
    from event_source import prepare_forward,events_for,HISTORY_END
    from plan_amounts import Prices,process_plans,planned,deduplicate_plan_documents
    require_window(day,clock())
    LIVE.mkdir(exist_ok=True)
    target=LIVE/f'{day}.json'
    if not target.exists():
        prepare_forward(day)
        events=events_for(day,_stamp(clock()),'forward')
        plans=[dict(id=e['id'],symbol=e['symbol'],category=e['category'],title=e['source']['title'],
                    day=e['source'].get('notice_date') or e['source']['disclosure_at'][:10],
                    disclosure_at=e['source']['disclosure_at'],url=e['source']['url'])
               for e in events if e['category'] in ('减持','回购','增持') and planned(e['source']['title'])]
        historical=Prices()
        market.frame(day)  # Populate linked closing frames before the document workers share them.
        class CurrentPrices:
            def before(self,symbol,cutoff):
                # The historical price adapter cannot see newly captured sessions.
                for candidate in reversed(market.calendar[:bisect_right(market.calendar,cutoff)]):
                    if candidate<=historical.days[-1]:break
                    if market.ready(candidate):
                        f=market.frame(candidate)
                        if symbol in f.index:
                            p=float(f.loc[symbol,'close']/f.loc[symbol,'factor'])
                            if np.isfinite(p) and p>0:return candidate,p
                return historical.before(symbol,cutoff)
        prices=CurrentPrices()
        rows=process_plans(plans,prices=prices,calendar=market.calendar,workers=4)
        denominator=live_denominators(day,market,historical)
        at=clock();require_window(day,at)
        batch=dict(day=day,observed_at=_stamp(at),plans=json.loads(pd.DataFrame(rows).to_json(orient='records')),
                   denominators=json.loads(pd.DataFrame(denominator).to_json(orient='records')),
                   denominator_method='last_observed_free_shares_times_signal_close')
        temp=target.with_suffix('.tmp');temp.write_text(json.dumps(batch,ensure_ascii=False,allow_nan=False),encoding='utf8');temp.replace(target)
    history=pd.read_csv(HERE/'plan-amounts.csv.gz',dtype={'id':str})
    all_plans=[history];denominator=[denominators()]
    covered={d for d in market.calendar if '2020-08-01'<=d<=HISTORY_END.isoformat()}
    batches={}
    for path in sorted(LIVE.glob('*.json')):
        batch=json.loads(path.read_text('utf8'))
        if batch['day']>day or _instant(batch['observed_at'])>clock():continue
        covered.add(batch['day']);batches[batch['day']]=batch
        all_plans.append(pd.DataFrame(batch['plans']))
        denominator.append(pd.DataFrame(batch['denominators']))
    calendar=[d for d in market.calendar if '2020-08-03'<=d<=day]
    combined=pd.concat(all_plans,ignore_index=True)
    if 'duplicate_plan_of' in combined:combined=combined[combined.duplicate_plan_of.fillna('').eq('')]
    combined=deduplicate_plan_documents(combined)
    frame=build(combined,
        pd.concat(denominator,ignore_index=True).drop_duplicates(['day','scope'],keep='last'),
        calendar,industry_lookup(),coverage_end=day,covered_days=covered)
    for captured,batch in batches.items():
        frame.loc[frame.day.eq(captured),'available_at']=batch['observed_at']
        if batch.get('features'):
            # Keep the originally used live bins, including cold-start questions without a forecast.
            frame=pd.concat([frame[~frame.day.eq(captured)],pd.DataFrame(batch['features'])],ignore_index=True)
    if 'features' not in batches[day]:
        batches[day]['features']=json.loads(frame[frame.day.eq(day)].to_json(orient='records'))
        temp=target.with_suffix('.tmp');temp.write_text(json.dumps(batches[day],ensure_ascii=False,allow_nan=False),encoding='utf8');temp.replace(target)
    path=LIVE/'features.parquet';temp=path.with_suffix('.tmp.parquet');frame.to_parquet(temp,index=False);temp.replace(path)
    return frame


def replay_labels():
    state=pd.read_csv(HERE/'state-replay.csv.gz')
    sector=pd.read_csv(HERE/'sector-replay-availability.csv.gz')
    sector['resolved_at']=sector.resolve_date+'T20:10:00+08:00'
    return pd.concat([state,sector],ignore_index=True)


def answer(db, day, features, labels, now, clock=lambda:datetime.now(TZ)):
    """Same cells as replay; future labels and already-written forecasts are never consumed/replaced."""
    require_window(day,now)
    at=_stamp(now)
    history=defaultdict(lambda:[0,0])
    for row in labels.to_dict('records'):
        resolved=_instant(row.get('resolved_at'))
        if row.get('status')!='resolved' or resolved is None or resolved>=now or row.get('supply_band') not in ('low','middle','high'):
            continue
        y=row.get('outcome')
        if y not in (0,1):continue
        cell=(row['family'],row['template'],row['supply_band'])
        history[cell][0]+=1;history[cell][1]+=int(y)
    previous={(r['day'],r['scope']):r for r in features[features.variant.eq('with_est')].to_dict('records')}
    for old,family,template,subject,y,raw in db.execute("""SELECT q.day,q.family,q.template,q.subject,q.outcome,f.note
        FROM questions q LEFT JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid AND f.forecaster_id=?
        WHERE q.mode='forward' AND q.status='resolved' AND q.resolved_at<?""",(ID,at)):
        if template not in TEMPLATES:continue
        if raw:
            note=json.loads(raw)
            if note.get('version')!=VERSION:continue
            band=note['band']
        else:
            row=previous.get((old,'market' if family=='state' else subject),{})
            band=row.get('supply_band')
        if band not in ('low','middle','high'):continue
        cell=(family,template,band);history[cell][0]+=1;history[cell][1]+=int(y)
    lookup={r['scope']:r for r in features[features.day.eq(day)&features.variant.eq('with_est')].to_dict('records')}
    marks=','.join('?' for _ in TEMPLATES)
    questions=db.execute(f"""SELECT q.qid,q.family,q.template,q.subject,q.created_at FROM questions q
        LEFT JOIN forecasts f ON f.mode=q.mode AND f.qid=q.qid AND f.forecaster_id=?
        WHERE q.mode='forward' AND q.day=? AND q.status='open' AND q.template IN ({marks}) AND f.qid IS NULL""",
        (ID,day,*TEMPLATES)).fetchall()
    predictions=[];missing=0
    for qid,family,template,subject,created in questions:
        row=lookup.get('market' if family=='state' else subject)
        if not row or row['supply_band'] not in ('low','middle','high') or _instant(created)>now or _instant(row['available_at'])>now:
            missing+=1;continue
        n,hits=history[(family,template,row['supply_band'])]
        if not n:missing+=1;continue
        p=min(.98,max(.02,hits/n))
        note=json.dumps(dict(version=VERSION,variant='with_est',scope=row['scope'],band=row['supply_band'],history_n=n,
            quantified_plans=int(row['quantified_count']),missing_amounts=int(row['missing_amount_count']),
            estimated_plans=int(row['estimated_count']),window_valid_days=int(row['window_valid_days']),
            scope_kind=row['scope_kind']),ensure_ascii=False)
        predictions.append((qid,p,note))
    made=clock();require_window(day,made)
    if made<now:raise ValueError('预测时钟早于输入截止')
    at=_stamp(made)
    with db:
        db.execute('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',(ID,'rule',VERSION,
            '可量化公告小计含股数估值／可观察自由流通市值；行业CSRC代理；固定250日20/80分档'))
        added=0
        for qid,p,note in predictions:
            added+=db.execute("INSERT OR IGNORE INTO forecasts VALUES('forward',?,'rule-supply',?,?,?,0)",(qid,p,at,note)).rowcount
        db.execute("UPDATE daily_runs SET forecasts=forecasts+? WHERE mode='forward' AND day=?",(added,day))
    return dict(day=day,forecaster=ID,forecasts=added,unavailable=missing)


def main(clock=lambda:datetime.now(TZ)):
    now=clock()
    with closing(sqlite3.connect(DB,timeout=90)) as db:
        day=db.execute("SELECT max(day) FROM daily_runs WHERE mode='forward' AND issued>0 AND day<=?",
                       (now.date().isoformat(),)).fetchone()[0]
        if not day:return dict(status='core_not_published',day=now.date().isoformat())
        if not released(day):return dict(status='P1等待日期或P0验收',day=day)
        require_window(day,now)
        from market import Market
        features=prepare(day,Market('forward'),clock=clock)
        return answer(db,day,features,replay_labels(),clock(),clock=clock)


if __name__=='__main__':print(json.dumps(main(),ensure_ascii=False))
