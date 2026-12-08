"""Bounded 20-stock x 20-session comparison using already archived references.

Only named CSV members are extracted; no full archives or network requests.
"""
from __future__ import annotations

from datetime import datetime
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
import subprocess

import pandas as pd

from .adapter import _catalog, _check_size, _normalize
from .catalog import HERE, CATALOG, TZ
from .validate import WORK

START, END = '2026-08-10', '2026-09-04'
OUT = HERE/'benchmark-20x20-20261106'
RAW5 = WORK/'private/research/j-skill-export-20261105/raw-baostock-5m'


def select():
    mentions = pd.read_csv(WORK/'handoff/claude/j_minutes_mentions.csv')
    first = mentions.groupby('code').date_local.min()
    candidates = []
    for symbol, first_day in first.items():
        path = RAW5/(symbol+'.json.gz')
        if first_day >= START or not path.exists():
            continue
        with gzip.open(path, 'rt', encoding='utf8') as f:
            raw = json.load(f)
        if raw['error'] or raw['adjustflag'] != '3':
            continue
        ref = pd.DataFrame(raw['rows'], columns=raw['fields'])
        ref = ref.loc[ref.date.between(START, END)]
        counts = ref.groupby('date').size()
        if len(counts) == 20 and counts.eq(48).all():
            candidates.append(dict(symbol=symbol, first_mention=first_day,
                reference_path=str(path), reference_sha256=sha256(path.read_bytes()).hexdigest(),
                reference_received_at=raw['fetched_at']))
    # Fixed symbol ordering, selected by coverage rather than comparison outcome.
    selected = candidates[:20]
    if len(selected) != 20:
        raise ValueError('Insufficient pre-window mentioned names with twenty archived reference sessions')
    days = sorted(ref.date.unique())
    catalog = _catalog(str(CATALOG))
    archives = {a['declared_date']: a for a in catalog['cross_daily_archives']}
    missing = [d for d in days if d not in archives]
    if missing:
        raise ValueError('Missing local day archives: '+repr(missing))
    return dict(start=START, end=END, selected=selected, days=days,
        pool='J/group mentioned by 2026-08-07, before the entire comparison window',
        selection='first 20 by explicit symbol among archived BaoStock-complete names; no outcome selection',
        eligible_names=len(candidates), sampled_market_scope_only=True), archives


def run(resume=False):
    plan, archives = select()
    OUT.mkdir(exist_ok=True)
    plan_path = OUT/'plan.json'
    if plan_path.exists():
        previous=json.loads(plan_path.read_text('utf8'))
        if not resume or any(previous[k]!=v for k,v in plan.items()):
            raise FileExistsError('Existing original plan/results must be resumed with unchanged inputs')
        plan=previous
    else:
        plan['started_at'] = datetime.now(TZ).isoformat()
        plan_path.write_text(json.dumps(plan,ensure_ascii=False,indent=2),encoding='utf8')
    references = {}
    for item in plan['selected']:
        with gzip.open(item['reference_path'],'rt',encoding='utf8') as f:
            raw=json.load(f)
        ref=pd.DataFrame(raw['rows'],columns=raw['fields'])
        ref=ref.loc[ref.date.between(START,END)].copy()
        ref['timestamp']=pd.to_datetime(ref.time.str[:14],format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
        for k in ('open','high','low','close','volume','amount'):
            ref[k]=pd.to_numeric(ref[k])
        references[item['symbol']]=ref
    records=[]
    for day in plan['days']:
        entry=archives[day]
        _check_size(entry)
        target=OUT/day
        target.mkdir(exist_ok=resume)
        completed=target/'comparison.json'
        if completed.exists():
            saved=json.loads(completed.read_text('utf8'))
            if len(saved)!=20:
                raise ValueError('Incomplete saved day')
            for r in saved:
                if sha256(Path(r['sample_file']).read_bytes()).hexdigest()!=r['sample_sha256']:
                    raise ValueError('Saved sample changed')
            records.extend(saved)
            continue
        members=['1min/'+i['symbol'].lower()+'.csv' for i in plan['selected']]
        command=['C:/Windows/System32/tar.exe','-xf',entry['path'],'-C',str(target),*members]
        process=subprocess.run(command,capture_output=True,timeout=90)
        received=datetime.now(TZ).isoformat()
        if process.returncode:
            (target/'extract-error.txt').write_text(process.stderr.decode('utf8',errors='replace'),encoding='utf8')
            raise RuntimeError('Selected extraction failed: '+day)
        for item in plan['selected']:
            symbol=item['symbol']
            member='1min/'+symbol.lower()+'.csv'
            body=(target/member).read_bytes()
            lo=pd.Timestamp(day,tz=TZ); hi=lo+pd.Timedelta(days=1)
            frame=_normalize(pd.read_csv(io.BytesIO(body)),symbol,lo,hi,entry['path']+'!'+member,20,'cross_2026').drop(columns='_priority')
            sample=target/(symbol+'.csv')
            frame.to_csv(sample,index=False,encoding='utf-8-sig')
            # 09:30 is retained in the sample, and never rolled into 09:35.
            regular=frame.loc[frame.timestamp.dt.strftime('%H:%M').ne('09:30')]
            aggregate=regular.set_index('timestamp').resample('5min',closed='right',label='right').agg(
                open=('open','first'),high=('high','max'),low=('low','min'),close=('close','last'),
                volume=('volume_native','sum'),amount=('amount_native','sum'),bars=('code','count'))
            aggregate=aggregate.loc[aggregate.bars>0]
            ref=references[symbol].loc[references[symbol].date.eq(day)]
            joined=aggregate.reset_index().merge(ref,on='timestamp',suffixes=('_local','_bs'))
            differences={k:(joined[k+'_local']-joined[k+'_bs']).abs() for k in ('open','high','low','close')}
            price_bad=pd.DataFrame(differences).gt(1e-7).any(axis=1)
            oc_good=bool((differences['open']<=1e-7).all() and (differences['close']<=1e-7).all())
            volume_delta=(joined.volume_local*100-joined.volume_bs).abs()
            amount_delta=(joined.amount_local-joined.amount_bs).abs()
            # Size calibration tolerates the observed integer-lot rounding only.
            volume_good=bool((volume_delta<=500).all())
            amount_good=bool((amount_delta<=1).all())
            grid_good=bool(len(aggregate)==len(ref)==len(joined)==48 and aggregate.bars.eq(5).all() and not frame.timestamp.duplicated().any())
            finite=bool(frame[['open','high','low','close','volume_native','amount_native']].notna().all().all())
            basis_good=grid_good and oc_good and volume_good and amount_good and finite
            blocked=[dict(start_exclusive=(t-pd.Timedelta(minutes=5)).isoformat(),end_inclusive=t.isoformat(),reason='BaoStock_5m_price_disagreement')
                     for t in joined.loc[price_bad,'timestamp']]
            record=dict(**item,day=day,family='cross_2026',rows=len(frame),
                reference_bars=len(ref),matched_bars=len(joined),five_rows_per_interval=bool(aggregate.bars.eq(5).all()),
                exact_price_cells={k:int(v.le(1e-7).sum()) for k,v in differences.items()},
                max_price_delta={k:float(v.max()) for k,v in differences.items()},
                exact_all_price_bars=int((~price_bad).sum()),max_volume_delta_shares=float(volume_delta.max()),
                max_amount_delta_yuan=float(amount_delta.max()),zero_volume_bars=int(frame.volume_native.eq(0).sum()),
                raw_basis_and_labels_qualified=basis_good,blocked_intervals=blocked,
                sample_file=str(sample),sample_sha256=sha256(sample.read_bytes()).hexdigest(),
                source_archive=entry['path'],source_archive_bytes=entry['bytes'],source_member=member,
                source_member_sha256=sha256(body).hexdigest(),extracted_at=received)
            records.append(record)
        (target/'comparison.json').write_text(json.dumps(records[-20:],ensure_ascii=False,indent=2),encoding='utf8')
        print(day,'20 symbols done',flush=True)
    total_bars=sum(r['matched_bars'] for r in records)
    summary=dict(start=START,end=END,stocks=20,sessions=20,stock_days=len(records),matched_5m_bars=total_bars,
        exact_price_cells={k:sum(r['exact_price_cells'][k] for r in records) for k in ('open','high','low','close')},
        exact_all_price_bars=sum(r['exact_all_price_bars'] for r in records),
        raw_basis_and_labels_qualified_stock_days=sum(r['raw_basis_and_labels_qualified'] for r in records),
        zero_volume_1m_bars=sum(r['zero_volume_bars'] for r in records),completed_at=datetime.now(TZ).isoformat(),
        prices_restored_with_factors=False,pre_April_restoration_validation=False,
        note='Post-April J/group candidate sample; this does not establish the unidentified JQ export adjustment anchor.')
    (OUT/'result.json').write_text(json.dumps(dict(summary=summary,records=records),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def review_auction_amount():
    """Separate the retained 09:30 auction quantity from regular-minute labels.

    Original comparisons remain immutable. This explains first-5m quantity
    differences, without shifting/removing the auction row or changing OHLC.
    """
    original=json.loads((OUT/'result.json').read_text('utf8'))
    reviewed=[]
    for old in original['records']:
        frame=pd.read_csv(old['sample_file'])
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        regular=frame.loc[frame.timestamp.dt.strftime('%H:%M').ne('09:30')]
        a=regular.set_index('timestamp').resample('5min',closed='right',label='right').agg(
            volume=('volume_native','sum'),amount=('amount_native','sum'),bars=('code','count'))
        a=a.loc[a.bars>0]
        auction=frame.loc[frame.timestamp.dt.strftime('%H:%M').eq('09:30')]
        first=pd.Timestamp(old['day']+'T09:35:00',tz=TZ)
        a.loc[first,'volume']+=auction.volume_native.sum()
        a.loc[first,'amount']+=auction.amount_native.sum()
        with gzip.open(old['reference_path'],'rt',encoding='utf8') as f:raw=json.load(f)
        ref=pd.DataFrame(raw['rows'],columns=raw['fields'])
        ref=ref.loc[ref.date.eq(old['day'])].copy()
        ref['timestamp']=pd.to_datetime(ref.time.str[:14],format='%Y%m%d%H%M%S').dt.tz_localize(TZ)
        ref['volume']=pd.to_numeric(ref.volume);ref['amount']=pd.to_numeric(ref.amount)
        joined=a.reset_index().merge(ref,on='timestamp',suffixes=('_local','_bs'))
        vd=(joined.volume_local*100-joined.volume_bs).abs()
        ad=(joined.amount_local-joined.amount_bs).abs()
        reviewed.append(dict(symbol=old['symbol'],day=old['day'],auction_rows=len(auction),
            max_volume_delta_shares=float(vd.max()),max_amount_delta_yuan=float(ad.max()),
            volume_bars_within_600_shares=int(vd.le(600).sum()),amount_exact_bars=int(ad.le(1e-7).sum()),
            auction_volume_native=float(auction.volume_native.sum()),auction_amount_yuan=float(auction.amount_native.sum())))
    summary=dict(stock_days=len(reviewed),bars=sum(r['matched_bars'] for r in original['records']),
        volume_bars_within_600_shares=sum(r['volume_bars_within_600_shares'] for r in reviewed),
        amount_exact_bars=sum(r['amount_exact_bars'] for r in reviewed),
        method='Keep all native labels; quantity comparison adds separate 09:30 auction quantity only to BaoStock 09:35 total; OHLC untouched.',
        reviewed_at=datetime.now(TZ).isoformat())
    path=OUT/'auction-quantity-review.json'
    if path.exists():raise FileExistsError(path)
    path.write_text(json.dumps(dict(summary=summary,records=reviewed),ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(summary,ensure_ascii=False))
    return summary


if __name__=='__main__':
    run()
