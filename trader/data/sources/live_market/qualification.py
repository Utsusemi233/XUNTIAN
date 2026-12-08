"""Receipt-confirmed native minute bars; no price repair or synthetic volume."""
from collections import defaultdict
from datetime import datetime,timedelta
from pathlib import Path
import json,math

HERE=Path(__file__).resolve().parent
CERTIFICATE=HERE/'qualification-20261109/clock-volume.json'
FIELDS=('open','high','low','close','volume','amount_raw')

def minute_receipts(day,cutoff,symbols,*,root=None):
    from .adapter import ROOT
    root=Path(root or ROOT);wanted={s.upper() for s in symbols};rows=defaultdict(list)
    for path in sorted((root/day/'live_market').glob('*/manifest.json')):
        meta=json.loads(path.read_text('utf8'))
        for entry in meta['entries']:
            if entry.get('kind')!='minutes' or entry.get('provider')!='sina' or entry.get('status')!='ok_sample' or entry.get('interval_minutes')!=1 or entry.get('adjustment')!='unadjusted':continue
            if not entry.get('data_file') or datetime.fromisoformat(entry['available_at'])>cutoff:continue
            if not wanted.intersection(s.upper() for s in entry['symbols']):continue
            for row in json.loads((path.parent/entry['data_file']).read_text('utf8')):
                if row['symbol'].upper() not in wanted or row['supplier_time'][:10]!=day:continue
                if datetime.fromisoformat(row['received_at'])>cutoff:continue
                rows[(row['symbol'].upper(),row['supplier_time'])].append(dict(row,source_path=str(path),available_at=entry['available_at']))
    return rows

def signature(row):return tuple(row.get(k) for k in FIELDS)

def verified_events(day,cutoff,symbols,limits,*,certificate=None,root=None):
    path=Path(certificate or CERTIFICATE)
    if not path.exists():return [],dict(status='no_clock_volume_qualification')
    cert=json.loads(path.read_text('utf8'))
    if cert.get('day')!=day or cert.get('label_basis')!='end' or datetime.fromisoformat(cert['qualified_at'])>cutoff:return [],dict(status='qualification_not_current')
    eligible={s:proof for s,proof in cert['symbols'].items() if proof.get('eligible') and s in {a.upper() for a in symbols}}
    receipts=minute_receipts(day,cutoff,eligible,root=root);events=[]
    for (symbol,label),rows in sorted(receipts.items()):
        end=datetime.fromisoformat(label);start=end-timedelta(minutes=1)
        if start<datetime.fromisoformat(cert['qualified_at']) or (cutoff-end).total_seconds()>180:continue
        if not ('09:30'<=start.strftime('%H:%M')<'11:30' or '13:00'<=start.strftime('%H:%M')<'14:57'):continue
        unique={r['received_at']:r for r in rows if datetime.fromisoformat(r['received_at'])>=end}
        mature=sorted(unique.values(),key=lambda r:r['received_at'])
        if len(mature)<2 or (datetime.fromisoformat(mature[-1]['received_at'])-end).total_seconds()<30 or signature(mature[-2])!=signature(mature[-1]):continue
        row=mature[-1]
        successors=[(datetime.fromisoformat(stamp),r['available_at']) for (asset,stamp),received in receipts.items() if asset==symbol and datetime.fromisoformat(stamp)>end for r in received if datetime.fromisoformat(stamp)<=datetime.fromisoformat(r['received_at'])<=cutoff]
        if not successors:continue
        if any(not isinstance(row.get(k),(int,float)) or not math.isfinite(row[k]) or row[k]<=0 for k in ('open','high','low','close','volume')):continue
        event=dict(symbol=symbol,day=day,kind='minute',interval_minutes=1,start_at=start.isoformat(),end_at=end.isoformat(),
            supplier_time=label,observed_at=max(*[r['available_at'] for r in mature[-2:]],min(r[1] for r in successors)),source=row['source_path'],price_basis='unadjusted',
            can_match=True,volume_shares=row['volume'],volume_native=row['volume'],volume_unit='shares_verified_against_quote_amount_and_volume',
            bar_low=row['low'],bar_high=row['high'],
            confirmed_by=min(r[0] for r in successors).isoformat(),qualification_ref=str(path),
            stability_receipts=[r['source_path'] for r in mature[-2:]],tick=.001 if symbol.startswith(('SH51','SH56','SH58','SZ15','SZ16')) else .01,
            **{k:row[k] for k in ('open','high','low','close')})
        if eligible[symbol].get('index_observation_only') or not eligible[symbol].get('share_units_checked'):
            event.update(can_match=False,match_exclusion='completed_bar_observation_only',traded_bar=True,volume_unit='native_index_volume_observation_only')
        bands=limits.get(symbol,{})
        if bands:
            event.update(bands,upper_limit=bands['upper'],lower_limit=bands['lower'])
            event['observed_at']=max(event['observed_at'],bands['limits_observed_at'])
            event.update(at_limit_up=row['close']>=bands['upper']-event['tick']*.5,at_limit_down=row['close']<=bands['lower']+event['tick']*.5)
        if row.get('amount_raw') is not None:
            try:amount=float(row['amount_raw'])
            except (TypeError,ValueError):amount=None
            if amount is not None and math.isfinite(amount) and amount>=0:event['bar_amount_yuan']=amount
        # Recognition consumes cumulative turnover, whereas execution consumes
        # the single native bar's share volume. A missing bar leaves it unknown.
        amounts={}
        for (asset,stamp),history in receipts.items():
            if asset!=symbol or stamp>label:continue
            candidates=sorted((r for r in history if datetime.fromisoformat(r['received_at'])>=datetime.fromisoformat(stamp)),key=lambda r:r['received_at'])
            if len({r['received_at'] for r in candidates})<2 or (datetime.fromisoformat(candidates[-1]['received_at'])-datetime.fromisoformat(stamp)).total_seconds()<30 or signature(candidates[-2])!=signature(candidates[-1]):continue
            value=candidates[-1].get('amount_raw')
            try:value=float(value)
            except (TypeError,ValueError):continue
            if math.isfinite(value) and value>=0:amounts[stamp]=value
        expected=[]
        for begin,finish in [('09:30','11:30'),('13:00','14:57')]:
            clock=datetime.fromisoformat(day+'T'+begin+':00+08:00')+timedelta(minutes=1)
            stop=min(end,datetime.fromisoformat(day+'T'+finish+':00+08:00'))
            while clock<=stop:expected.append(clock.isoformat());clock+=timedelta(minutes=1)
        if expected and all(stamp in amounts for stamp in expected):event.update(amount_yuan=sum(amounts[stamp] for stamp in expected),amount_is_cumulative=True)
        events.append(event)
    return events,dict(status='receipt_confirmed_native_minutes' if events else 'waiting_for_two_stable_receipts_after_admission',
                       qualified_at=cert['qualified_at'],eligible_symbols=sorted(eligible),qualified_bars=len(events),qualification_ref=str(path))
