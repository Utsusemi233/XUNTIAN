"""Read-only historical rule-supply replay over existing question labels."""
from __future__ import annotations
from collections import Counter,defaultdict
from datetime import datetime,timezone,timedelta
import heapq,json,sqlite3,sys
from pathlib import Path
import pandas as pd
import numpy as np
from rule_supply import supply_band

HERE=Path(__file__).resolve().parent;TOURNAMENT=HERE.parent
sys.path.insert(0,str(TOURNAMENT))
from scoreboard import _metrics

def stamp(value):
    if not value:return None
    try:x=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    except (ValueError,TypeError):return None
    return (x.replace(tzinfo=timezone(timedelta(hours=8))) if x.tzinfo is None else x).timestamp()

def feature_input(path,index_column=None):
    """Load only explicitly complete, independently supplied PIT observations."""
    if not path.exists():return {}
    frame=pd.read_csv(path)
    keys=['day'] if index_column is None else [index_column,'day']
    if frame.duplicated(keys).any():raise ValueError('duplicate feature input keys')
    required={'day','available_at','numerator_complete','denominator_complete',
              'sell_upper_yuan','buyback_lower_yuan','increase_lower_yuan','free_float_yuan'}
    if index_column:required.add(index_column)
    if not required.issubset(frame.columns):raise ValueError('feature input missing required columns')
    if index_column is None:return {r['day']:r for r in frame.to_dict('records')}
    out=defaultdict(dict)
    for row in frame.to_dict('records'):out[row[index_column]][row['day']]=row
    return dict(out)

def main(variant='with_est'):
    suffix='' if variant=='with_est' else '-disclosed'
    coverage=pd.read_csv(HERE/'free-float-market-coverage.csv')
    inventory=pd.read_csv(HERE/'observed-plan-inventory.csv.gz',dtype={'id':str})
    parts=inventory.dropna(subset=['usable_session','amount_yuan']).groupby(['usable_session','category','source']).agg(
        observed_documents=('id','nunique'),observed_subtotal_yuan=('amount_yuan','sum')).reset_index()
    parts.to_csv(HERE/'observed-daily-subtotals.csv.gz',index=False,encoding='utf-8-sig')
    # Available amount observations are partial samples, never a complete daily sum.
    # The market subtotal also excludes unpriced/unmapped stocks, whose values are unknown.
    market=coverage.rename(columns={'covered_subtotal_yuan':'observed_free_float_subtotal_yuan'}).copy()
    for k in ('sell_upper_yuan','buyback_lower_yuan','increase_lower_yuan','free_float_yuan','net_supply'):
        market[k]=np.nan
    market['numerator_complete']=False;market['denominator_complete']=False
    market['unavailability']='全市场三类拟议金额未齐；自由流通市值仅为有行情股票覆盖小计'
    market.to_csv(HERE/'market-features-availability.csv',index=False,encoding='utf-8-sig')
    observed_path=HERE/'observed-features.parquet'
    observed=None
    if observed_path.exists():
        observed=pd.read_parquet(observed_path)
        observed=observed[observed.variant.eq(variant)]
        feature_rows={r['day']:r for r in observed[observed.scope.eq('market')].to_dict('records')}
        market=observed[observed.scope.eq('market')]
        market.to_csv(HERE/f'market-features{suffix}.csv.gz',index=False,encoding='utf-8-sig')
    else:
        feature_rows=feature_input(HERE/'market-features-input.csv.gz')
    if not feature_rows:feature_rows={r['day']:r for r in market.to_dict('records')}
    price=TOURNAMENT.parent/'handoff/claude/daily_ohlc.npz'
    with np.load(price) as z:calendar=z['days'].tolist()
    db=sqlite3.connect(f'file:{(TOURNAMENT/"tournament.sqlite").as_posix()}?mode=ro',uri=True);db.row_factory=sqlite3.Row
    sector_counts=db.execute("""select horizon_days,count(*) from questions
        where mode='replay' and family='sector' and horizon_days in (20,60) group by horizon_days""").fetchall()
    questions=db.execute("""select q.qid,q.day,q.created_at,q.family,q.template,q.subject,q.horizon_days,
        q.resolve_date,q.status,q.outcome,q.resolved_at,b.prob as baseline_prob from questions q
        left join forecasts b on b.mode=q.mode and b.qid=q.qid and b.forecaster_id='baseline'
        where q.mode='replay' and q.family='state' and q.template in
        ('hs300_positive_5d','chinext_beats_hs300_5d') order by q.created_at,q.qid""").fetchall()
    db.close()
    history=defaultdict(lambda:[0,0]);mature=[];sequence=0;out=[];bands={}
    for item in questions:
        q=dict(item);created=stamp(q['created_at'])
        if created is None:continue
        while mature and mature[0][0]<created:
            _,_,cell,y=heapq.heappop(mature);history[cell][0]+=1;history[cell][1]+=y
        cachekey=(q['day'],q['created_at'])
        if cachekey not in bands:bands[cachekey]=supply_band(calendar,q['day'],feature_rows,q['created_at'])
        band,detail=bands[cachekey];cell=(q['family'],q['template'],'market',band)
        n,hits=history[cell] if band is not None else (0,0)
        prob=min(.98,max(.02,hits/n)) if n else None
        reason='ok' if prob is not None else ('no_same_bin_mature_labels' if band is not None else detail)
        out.append({**q,'variant':variant,'supply_band':band,'band_percentile':detail if band is not None else None,
                    'probability':prob,'history_n':n,'status_rule':reason})
        resolved=stamp(q['resolved_at'])
        if band is not None and q['status']=='resolved' and q['outcome'] in (0,1) and resolved is not None:
            sequence+=1;heapq.heappush(mature,(resolved,sequence,cell,int(q['outcome'])))
    result=pd.DataFrame(out)
    result.to_csv(HERE/f'state-replay{suffix}.csv.gz',index=False,encoding='utf-8-sig')
    metrics=[]
    for template,g in result.groupby('template'):
        eligible=g[(g.status=='resolved') & g.probability.notna() & g.baseline_prob.notna() & g.outcome.isin([0,1])]
        pairs=[(r.resolve_date,(r.probability-r.outcome)**2,(r.baseline_prob-r.outcome)**2,r.probability,r.outcome)
               for r in eligible.itertuples()]
        value=_metrics(pairs)
        last_day=max((r.resolve_date for r in eligible.itertuples()),default='')
        last40={d for d in calendar if d<=last_day}
        last40=set(sorted(last40)[-40:])
        recent=_metrics([p for p in pairs if p[0] in last40])
        metrics.append(dict(template=template,questions=len(g),resolved=int((g.status=='resolved').sum()),
                            forecasts=int(g.probability.notna().sum()),reason_counts=dict(Counter(g.status_rule)),
                            n=value['n'],skill=value['skill'],skill_ci95=value['skill_ci95'],
                            ci_unavailable_reason=value['ci_unavailable_reason'],
                            last40={k:recent[k] for k in ('n','skill','skill_ci95')}))
    # #11-III exists separately in the owner's parquet, not the tournament DB.
    sector=[]
    sector_path=TOURNAMENT/'p1_history/long_replay.parquet'
    if sector_path.exists():
        frame=pd.read_parquet(sector_path,columns=['day','family','template','subject','horizon_days','resolve_date','status','outcome','baseline'],
                              filters=[('family','==','sector')])
        frame=frame[frame.template.isin(['index_beats_hs300_20d','index_beats_hs300_60d'])].copy()
        index_features=feature_input(HERE/'index-features-input.csv.gz','index_symbol')
        if observed is not None:
            index_features={scope:{r['day']:r for r in group.to_dict('records')}
                            for scope,group in observed[~observed.scope.eq('market')].groupby('scope')}
        # CSRC sector subtotals are explicit predictors of native index returns, not index constituents.
        history=defaultdict(lambda:[0,0]);mature=[];sequence=0;cache={};rows=[]
        for q in frame.sort_values(['day','template','subject']).to_dict('records'):
            created=q['day']+'T20:10:00+08:00';instant=stamp(created)
            while mature and mature[0][0]<instant:
                _,_,cell,y=heapq.heappop(mature);history[cell][0]+=1;history[cell][1]+=y
            scope=index_features.get(q['subject'])
            if scope is None:band,detail=None,'index_constituent_free_float_and_complete_supply_unavailable'
            else:
                cachekey=(q['day'],q['subject'])
                if cachekey not in cache:cache[cachekey]=supply_band(calendar,q['day'],scope,created)
                band,detail=cache[cachekey]
            cell=(q['family'],q['template'],'industry',band)
            n,hits=history[cell] if band is not None else (0,0)
            prob=min(.98,max(.02,hits/n)) if n else None
            reason='ok' if prob is not None else ('no_same_bin_mature_labels' if band is not None else detail)
            rows.append({**q,'variant':variant,'created_at':created,'supply_band':band,'band_percentile':detail if band is not None else None,
                         'history_n':n,'status_rule':reason,'probability':prob})
            if band is not None and q['status']=='resolved' and q['outcome'] in (0,1) and q['resolve_date']:
                resolved=stamp(str(q['resolve_date'])+'T20:10:00+08:00')
                if resolved is not None:
                    sequence+=1;heapq.heappush(mature,(resolved,sequence,cell,int(q['outcome'])))
        frame=pd.DataFrame(rows)
        frame.to_csv(HERE/('sector-replay-availability.csv.gz' if not suffix else 'sector-replay-disclosed.csv.gz'),index=False,encoding='utf-8-sig')
        for template,g in frame.groupby('template'):
            pairs=g[(g.status=='resolved') & g.probability.notna() & g.baseline.notna() & g.outcome.isin([0,1])].copy()
            skill=ci=None;months=0;ci_reason='no_pairs'
            if len(pairs):
                pairs['loss']=(pairs.probability-pairs.outcome)**2
                pairs['base_loss']=(pairs.baseline-pairs.outcome)**2
                sums=pairs.groupby(pairs.resolve_date.str[:7])[['loss','base_loss']].sum().to_numpy()
                months=len(sums);base=sums[:,1].sum()
                if base>0:
                    skill=float(1-sums[:,0].sum()/base)
                    ci_reason='fewer_than_three_months'
                    if months>=3:
                        rng=np.random.default_rng(20261105);draws=sums[rng.integers(months,size=(2000,months))].sum(axis=1)
                        ci_reason='zero_baseline_in_resample'
                        if (draws[:,1]>0).all():
                            ci=[float(v) for v in np.quantile(1-draws[:,0]/draws[:,1],[.025,.975])];ci_reason=None
                else:ci_reason='zero_baseline_brier'
            sector.append(dict(template=template,questions=len(g),resolved=int((g.status=='resolved').sum()),
                               signal_days=int(g.day.nunique()),indices=int(g.subject.nunique()),forecasts=int(g.probability.notna().sum()),
                               n=len(pairs),months=months,skill=skill,skill_ci95=ci,
                               ci_unavailable_reason=ci_reason))
    any_scored=any(x['n'] for x in metrics+sector)
    report={'status':'scored_available_pairs' if any_scored else 'incomplete_inputs','variant':variant,'states':metrics,'sector_parquet':sector,
            'sector_20_60_questions_in_main_db':{str(r[0]):r[1] for r in sector_counts},
            'note':('Observed quantified-plan subtotals, not complete market supply; CSRC industry proxies predict native indices. '
                    'Fixed 250-session window, percentile of available observations; missing amounts are excluded and counted. '
                    'Current missing subtotal gives no forecast. Labels must mature strictly before prediction.'
                    if observed is not None else 'Complete-input compatibility path; missing amounts are not zero.')}
    (HERE/f'replay{suffix}-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False),flush=True)
    return report


def publish_states(db_path=TOURNAMENT/'tournament.sqlite'):
    frame=pd.read_csv(HERE/'state-replay.csv.gz')
    frame=frame[frame.probability.notna()]
    added=0
    with sqlite3.connect(db_path,timeout=90) as db:
        db.execute('INSERT OR IGNORE INTO forecasters VALUES(?,?,?,?)',
            ('rule-supply','rule','supply-est.1','可量化公告小计含股数估值／可观察自由流通市值；固定250日20/80分档'))
        for r in frame.itertuples():
            note=json.dumps(dict(version='supply-est.1',variant='with_est',scope='market',
                band=r.supply_band,history_n=r.history_n,observed_scope=True),ensure_ascii=False)
            added+=db.execute("INSERT OR IGNORE INTO forecasts VALUES('replay',?,'rule-supply',?,?,?,0)",
                (r.qid,float(r.probability),r.created_at,note)).rowcount
    return dict(forecaster='rule-supply',added=added)

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--variant',choices=('with_est','disclosed','both'),default='both')
    parser.add_argument('--publish',action='store_true')
    args=parser.parse_args()
    for variant in (('disclosed','with_est') if args.variant=='both' else (args.variant,)):main(variant)
    if args.publish:print(json.dumps(publish_states(),ensure_ascii=False))
