"""Archive verified opening uncross observations for the production paper book."""
from datetime import datetime,timedelta,timezone
from decimal import Decimal,InvalidOperation
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

TZ=timezone(timedelta(hours=8))
SECURITY=re.compile(r'(?:(?:SH(?:60|68|51|56|58)|SZ(?:00|30|15|16))\d{4}|BJ\d{6})')


def native_result(row,day,provider,source,cutoff):
    """Before continuous trading, a positive executed turnover at the single opening price."""
    symbol=row.get('symbol','').upper()
    if not SECURITY.fullmatch(symbol) or provider not in ('tencent','sina'):return None
    try:
        stamp=datetime.fromisoformat(row['supplier_time'])
        received=datetime.fromisoformat(row['received_at'])
    except (KeyError,TypeError,ValueError):return None
    if stamp.tzinfo is None or received.tzinfo is None:return None
    uncross=datetime.fromisoformat(day+'T09:25:00+08:00')
    continuous=uncross+timedelta(minutes=5)
    if not uncross<=stamp<=received<=cutoff or not received<continuous:return None
    try:
        price,opening,shares,yuan=(Decimal(str(row[k])) for k in ('last_price','open','volume_raw','amount_raw'))
        if provider=='tencent':shares*=100
        if not all(v.is_finite() and v>0 for v in (price,opening,shares,yuan)):return None
        if price!=opening or shares!=shares.to_integral_value() or abs(yuan-price*shares)>1:return None
    except (KeyError,InvalidOperation,TypeError,ValueError):return None
    prior=row.get('previous_close')
    try:prior=float(prior)
    except (TypeError,ValueError):prior=None
    if prior is not None and (not math.isfinite(prior) or prior<=0):prior=None
    return dict(symbol=symbol,day=day,kind='auction_result',end_at=uncross.isoformat(),
                supplier_time=stamp.isoformat(),observed_at=received.isoformat(),provider=provider,source=str(source),
                price=float(price),auction_price=float(price),amount_yuan=float(yuan),auction_amount_yuan=float(yuan),
                previous_close=prior,open=float(price),bar_amount_yuan=float(yuan),interval_minutes=0,
                volume_shares=int(shares),auction_price_verified=True,
                method='precontinuous_single_price_executed_turnover',
                can_match=False,match_exclusion='auction_observation_only',price_basis='unadjusted')


def tencent_row(symbol,fields,received):
    # Tencent field 35 carries price / traded lots / turnover in yuan.
    if len(fields)<=35:return None
    triplet=fields[35].split('/')
    if len(triplet)!=3 or fields[2]!=symbol[-6:]:return None
    try:
        if Decimal(triplet[0])!=Decimal(fields[3]) or Decimal(triplet[1])!=Decimal(fields[6]):return None
        stamp=datetime.strptime(fields[30],'%Y%m%d%H%M%S').replace(tzinfo=TZ)
        return dict(symbol=symbol,last_price=fields[3],open=fields[5],volume_raw=triplet[1],amount_raw=triplet[2],
                    previous_close=float(fields[4]),supplier_time=stamp.isoformat(),received_at=received.isoformat())
    except (InvalidOperation,ValueError):return None


def archive(day,symbols,cutoff,journal,*,source_root=None):
    from .data.sources.live_market.adapter import ROOT
    destination=Path(journal)/f'{day}-auction-0925.json'
    wanted={s for s in symbols if SECURITY.fullmatch(s)}
    records={}
    opening=destination.with_name(f'{day}-opening.json')
    for file,key in ((destination,'rows'),(opening,'auction_0925')):
        if not file.is_file():continue
        saved=json.loads(file.read_text('utf8'))
        if saved.get('day')!=day:continue
        if file==destination:wanted.update(saved.get('missing',[]));wanted.update(saved.get(key,{}))
        for symbol,event in saved.get(key,{}).items():
            if symbol in wanted and datetime.fromisoformat(event['observed_at'])<=cutoff:
                if symbol not in records or event['observed_at']<records[symbol]['observed_at']:records[symbol]=event
    base=(Path(source_root) if source_root else ROOT)/day/'live_market'
    for path in sorted(base.glob(day.replace('-','')+'T092*/manifest.json')):
        try:packet=json.loads(path.read_text('utf8'))
        except (FileNotFoundError,json.JSONDecodeError):continue
        for entry in packet['entries']:
            if entry.get('kind')!='quotes' or not entry.get('data_file') or datetime.fromisoformat(entry['available_at'])>cutoff:continue
            provider=entry['provider']
            if provider=='sina':rows=json.loads((path.parent/entry['data_file']).read_text('utf8'))
            elif provider=='tencent':
                rows=[]
                for http in entry.get('http',[]):
                    if http['status']!=200:continue
                    body=(path.parent/http['file']).read_bytes().decode('gb18030')
                    for symbol,raw in re.findall(r'v_((?:sh|sz|bj)\d{6})="([^"]*)";',body):
                        row=tencent_row(symbol,raw.split('~'),datetime.fromisoformat(http['received_at']))
                        if row:rows.append(row)
            else:continue
            for row in rows:
                symbol=row['symbol'].upper()
                if symbol not in wanted:continue
                event=native_result(row,day,provider,path,cutoff)
                if event and (symbol not in records or event['observed_at']<records[symbol]['observed_at']):records[symbol]=event
    missing=sorted(wanted-set(records))
    report=dict(day=day,time='09:25',as_of=cutoff.isoformat(),amount_unit='CNY',rows=records,missing=missing,
                status='partial' if records and missing else 'complete' if records else 'missing')
    destination.parent.mkdir(exist_ok=True,parents=True)
    with NamedTemporaryFile(dir=destination.parent,suffix='.tmp',delete=False,mode='w',encoding='utf8') as tmp:
        json.dump(report,tmp,ensure_ascii=False,indent=2,allow_nan=False)
    Path(tmp.name).replace(destination)
    return report
