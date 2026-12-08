"""Local dated label sources. KPL wins a day; zt-ladder is an explicit fallback.

No network, supplier strategy scores, next-day premium or assumed constituents.
Historical labels describe the close, with their real local acquisition clock.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import hashlib
import json

import pandas as pd

TZ=timezone(timedelta(hours=8))
KPL='KPL'
EXTRA='zt_ladder_THS_extra'
MAIN='zt_ladder_EM_pool_THS_reasons'
SOURCE_KIND='dated_mixed_KPL_THS_tags_not_full_constituents'


def aware(value):
    t=datetime.fromisoformat(value) if isinstance(value,str) else value
    if t.tzinfo is None:raise ValueError('A timezone-aware cutoff is required')
    return t.astimezone(TZ)


def mtime(path):return datetime.fromtimestamp(Path(path).stat().st_mtime,TZ)


def reason_tokens(value):
    # THS reason_type uses literal +. Keep all other text and raw reason intact.
    return sorted({s.strip() for s in str(value or '').split('+') if s.strip()})


def row(day,code,name,tags,raw,provider,available,**fields):
    return dict(code=str(code),name=name,tags=tags,tags_raw=raw,
        supplier_reason_raw=raw,supplier_reason_excerpt=str(raw or '')[:240],
        provider=provider,membership_day=day,source_available_at=available,
        historical_effective_after_close=day+'T15:00:00+08:00',
        board_label=None,source_time_raw_index6=None,first_limit_time=None,
        first_limit_time_status='not used across heterogeneous supplier time fields',**fields)


def history_packet(work,cutoff,through,tokenize):
    root=work/'trader/data/sources/tushare_channel/packages/kpl_list'
    path=root/'data.parquet';meta_path=root/'source.json'
    meta=json.loads(meta_path.read_text('utf8'))
    ready=max(aware(meta['local_verified_at']),mtime(path),mtime(meta_path))
    if ready>cutoff:return {},None
    df=pd.read_parquet(path,columns=['trade_date','ts_code','name','theme','lu_desc','status'])
    df['day']=pd.to_datetime(df.trade_date).dt.strftime('%Y-%m-%d')
    df=df.loc[df.day.le(through)]
    source=dict(path=str(path),metadata=str(meta_path),available_at=ready.isoformat(),
        archive_sha256=meta['source']['expected_sha256'],provider=KPL,
        scope='retrospective KPL close labels, not complete constituents')
    packets={}
    for day,g in df.groupby('day',sort=True):
        rows={}
        for r in g.itertuples():
            raw='' if pd.isna(r.theme) else str(r.theme)
            item=row(day,str(r.ts_code)[:6],r.name,tokenize(raw),raw,KPL,source['available_at'])
            item.update(board_label=r.status,supplier_reason_raw=r.lu_desc,
                supplier_reason_excerpt=str(r.lu_desc or '')[:240])
            rows[item['code']]=item
        packets[day]=dict(day=day,rows=rows,groups=[],provider=KPL,source=source)
    return packets,source


def extra_packets(root,cutoff,through):
    """Reuse the validated pinned release; verify only local input identity."""
    path=root/'manifest.json';validation=root/'validation.json'
    if not path.exists():return {}
    meta=json.loads(path.read_text('utf8'));checked=json.loads(validation.read_text('utf8'))
    checks_path=root/'row-check.csv'
    checks=pd.read_csv(checks_path,dtype={'code':str})
    price_checks={(r.day,r.code):bool(r.price_available) for r in checks.itertuples()}
    base=max(mtime(path),mtime(validation),mtime(checks_path),aware(checked['checked_at']),aware(meta['archive_created_at']))
    packets={}
    for record in meta['records']:
        raw_path=root/'raw'/Path(record['entry']['path']).name
        stamp=raw_path.stem;day=f'{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}'
        ready=max(base,aware(record['observed_at']),mtime(raw_path))
        if day>through or ready>cutoff:continue
        raw=raw_path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
        if sha!=record['local_sha256'] or not record['git_blob_verified']:
            raise ValueError('Validated THS local raw-file identity changed')
        source=dict(manifest=str(path),path=str(raw_path),validation=str(validation),provider=EXTRA,
            available_at=ready.isoformat(),observed_at=record['observed_at'],sha256=sha,
            git_blob_sha=record['entry']['sha'],upstream_commit=meta['upstream_commit'],
            original_published_at=None,scope='retrospective THS close reason observations; not KPL or full constituents')
        rows={}
        for r in json.loads(raw):
            code=str(r['code'])
            if code in rows:raise ValueError('Duplicate THS code in a day')
            rows[code]=row(day,code,r.get('name'),reason_tokens(r.get('reason')),r.get('reason'),EXTRA,
                source['available_at'],supplier_board_count_raw=r.get('height'),
                supplier_board_count_semantics='M in N days M boards; not a continuous streak',
                supplier_first_time_raw=r.get('time'),supplier_limit_type_raw=r.get('type'),
                source_validation_price_available=price_checks[(day,code)])
        packets[day]=dict(day=day,rows=rows,groups=[],provider=EXTRA,source=source)
    return packets


def main_packet(day,cutoff,adapter):
    packet=adapter.read_snapshot(day,cutoff)
    if not packet:return None
    path=Path(packet['source_path']);raw_path=path.parent/'raw.json'
    ready=max(aware(packet['available_at']),mtime(path),mtime(raw_path))
    if ready>cutoff:return None
    source=dict(manifest=str(path),path=str(raw_path),provider=MAIN,
        available_at=ready.isoformat(),sha256=hashlib.sha256(raw_path.read_bytes()).hexdigest(),
        original_published_at=None,scope='zt-ladder EM sealed pool with THS reasons; not KPL or full constituents')
    rows={}
    # Read only this whitelist of same-day stock facts. Never forward whole JSON.
    for group in packet['data'].get('rows',[]):
        for r in group['stocks']:
            if r.get('broken'):continue
            code=str(r['code'])
            if code in rows:raise ValueError('Duplicate zt-ladder code in a day')
            rows[code]=row(day,code,r.get('name'),reason_tokens(r.get('reason')),r.get('reason'),MAIN,
                source['available_at'],supplier_board_count_raw=r.get('boards'),
                supplier_board_count_semantics='supplier boards; continuous height is independently derived',
                supplier_first_time_raw=r.get('firstTime'))
    return dict(day=day,rows=rows,groups=[],provider=MAIN,source=source)


def select_day(kpl=None,main=None,extra=None):
    return next((p for p in (kpl,main,extra) if p is not None),None)


def annotate_heights(packet,frame):
    """Retain every supplier row; absent comparable price/height stays unknown."""
    codes={s[2:]:s for s in frame.index}
    for code,item in packet['rows'].items():
        r=frame.loc[codes[code]] if code in codes else None
        valid=item.get('source_validation_price_available') is not False and r is not None and pd.notna(r['close']) and r['close']>0 and pd.notna(r['prev_close']) and r['prev_close']>0 and r['amount']>0
        h=r['board_height'] if valid else None
        item['daily_board_height']=int(h) if h is not None and pd.notna(h) and h>=0 else None
        item['daily_price_status']='comparable' if valid else 'unknown'
        item['board_height_basis']='existing native daily consecutive limit-up derivation'
