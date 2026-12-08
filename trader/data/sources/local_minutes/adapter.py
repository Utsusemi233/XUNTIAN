"""Read explicit local security/date windows without extracting whole datasets."""
from __future__ import annotations

from functools import lru_cache
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess
import tarfile
import zipfile

import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from .catalog import CATALOG, TZ, footer_identity


def symbol_id(value):
    value = value.upper().strip()
    if re.fullmatch(r'(SH|SZ|BJ)\d{6}', value):
        return value
    m = re.fullmatch(r'(\d{6})\.(SH|SZ|BJ|XSHG|XSHE)', value)
    if m:
        return {'XSHG': 'SH', 'XSHE': 'SZ'}.get(m[2], m[2])+m[1]
    raise ValueError('Use an explicit market symbol, e.g. SH600000 or 600000.XSHG')


@lru_cache(maxsize=1)
def _catalog(path):
    return json.loads(Path(path).read_text('utf8'))


def _check_size(entry):
    if Path(entry['path']).stat().st_size != entry['bytes']:
        raise ValueError('Local archive changed; build a new catalog before reading')


def _checked_zip(entry):
    _check_size(entry)
    archive = zipfile.ZipFile(entry['path'])
    central = '\n'.join(f'{i.filename}|{i.file_size}|{i.CRC}' for i in archive.infolist())
    if sha256(central.encode()).hexdigest() != entry['central_sha256']:
        archive.close()
        raise ValueError('Local ZIP members changed; build a new catalog before reading')
    return archive


def _window(start, end):
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    lo = lo.tz_localize(TZ) if lo.tzinfo is None else lo.tz_convert(TZ)
    hi = hi.tz_localize(TZ) if hi.tzinfo is None else hi.tz_convert(TZ)
    hi += pd.Timedelta(days=1) if len(str(end)) == 10 else pd.Timedelta(nanoseconds=1)
    if hi <= lo:
        raise ValueError('End precedes start')
    return lo, hi


@lru_cache(maxsize=4)
def _cross_archive_members(path,size):
    result=subprocess.run(['C:/Windows/System32/tar.exe','-tf',path],capture_output=True,timeout=60)
    if result.returncode:raise ValueError(result.stderr.decode('utf8',errors='replace')[:500])
    return result.stdout.decode('utf-8-sig').splitlines()


def _cross_member(symbol,members):
    pattern=re.compile(r'(?:^|/)1min/'+re.escape(symbol.lower())+r'\.csv$',re.IGNORECASE)
    found=[name for name in members if pattern.search(name.replace('\\','/'))]
    if len(found)>1:raise ValueError('Multiple native 1m members for '+symbol)
    return found[0] if found else None


def _parquet_window(file, code, lo, hi):
    pf = pq.ParquetFile(file)
    names = pf.schema.names
    time_column = next(n for n in ('time', 'datetime') if n in names)
    code_column = next(n for n in ('code', 'order_book_id') if n in names)
    selected = []
    for i in range(pf.num_row_groups):
        rg = pf.metadata.row_group(i)
        use = True
        for name, lower, upper in ((code_column, code, code),
                                   (time_column, lo.tz_localize(None), hi.tz_localize(None))):
            stat = rg.column(names.index(name)).statistics
            if stat and stat.has_min_max:
                if name == code_column:
                    use &= stat.min <= lower <= stat.max
                else:
                    use &= pd.Timestamp(stat.max) >= lower and pd.Timestamp(stat.min) < upper
        if use:
            selected.append(i)
    if not selected:
        return pd.DataFrame(), []
    table = pf.read_row_groups(selected)
    stamp_type = table.schema.field(time_column).type
    lower = lo.tz_localize(None).ceil(stamp_type.unit)
    upper = hi.tz_localize(None).ceil(stamp_type.unit)
    mask = pc.and_(pc.equal(table[code_column], code), pc.and_(
        pc.greater_equal(table[time_column], pa.scalar(lower, type=stamp_type)),
        pc.less(table[time_column], pa.scalar(upper, type=stamp_type))))
    return table.filter(mask).to_pandas(), selected


def _normalize(frame, symbol, lo, hi, source, priority, family):
    if frame.empty:
        return frame
    frame = frame.copy()
    frame = frame.rename(columns={'开盘': 'open', '最高': 'high', '最低': 'low', '收盘': 'close',
        '成交量': 'volume', '成交额': 'amount', 'time': 'datetime', 'money': 'amount'})
    if '日期' in frame and '时间' in frame:
        frame['datetime'] = frame['日期'].astype(str)+' '+frame['时间'].astype(str)
    stamp = pd.to_datetime(frame['datetime'])
    stamp = stamp.dt.tz_localize(TZ) if stamp.dt.tz is None else stamp.dt.tz_convert(TZ)
    frame['timestamp'] = stamp
    frame = frame.loc[(stamp >= lo) & (stamp < hi)].copy()
    frame['code'] = symbol
    frame['volume_native'] = pd.to_numeric(frame['volume'], errors='raise')
    frame['amount_native'] = pd.to_numeric(frame['amount'], errors='raise')
    frame['source_file'] = source
    frame['source_family'] = family
    frame['_priority'] = priority
    keep = ['timestamp', 'code', 'open', 'high', 'low', 'close', 'volume_native',
            'amount_native', 'source_file', 'source_family', '_priority']
    if 'paused' in frame:
        keep.append('paused')
    return frame[keep]


def read_window(symbol, start, end, family='jq', as_of=None, catalog_path=CATALOG):
    """Return frame, duplicate/conflict audit and actual local observation clock.

    Families are explicit: jq (outer + missing-only backfill), jq_outer,
    jq_backfill, gm, csv_native, cross_2026. They are never silently mixed.
    Prices/quantities remain native; no corporate-action or minute-grid repair.
    """
    if family not in ('jq', 'jq_outer', 'jq_backfill', 'gm', 'csv_native', 'cross_2026'):
        raise ValueError('Unknown local source family')
    symbol = symbol_id(symbol)
    native_code = symbol[2:]+'.'+{'SH': 'XSHG', 'SZ': 'XSHE', 'BJ': 'XBSE'}[symbol[:2]]
    lo, hi = _window(start, end)
    catalog = _catalog(str(catalog_path))
    archive_meta = {entry['path']:entry for entry in catalog['archives']}
    packet = dict(status='empty_window', symbol=symbol, family=family,
                  first_observed_by_adapter_at=catalog['first_observed_by_adapter_at'],
                  sources=[], errors=[], frame=pd.DataFrame(), duplicates=pd.DataFrame(), conflicts=pd.DataFrame(),
                  timezone='UTC+08:00 inferred from market labels; source timestamps are naive',
                  adjustment='native_source_adjustment_unverified',
                  quantity_units='native values; see sample-specific empirical unit checks',
                  label_semantics='native minute labels preserved, including any 09:30 or missing minutes')
    if as_of is not None:
        cutoff = pd.Timestamp(as_of)
        if cutoff.tzinfo is None:
            raise ValueError('as_of requires timezone')
        if cutoff < pd.Timestamp(catalog['first_observed_by_adapter_at']):
            packet['status'] = 'not_available_at_cutoff'
            return packet
    frames = []

    def add(frame, source, priority, details):
        normalized = _normalize(frame, symbol, lo, hi, source, priority, family)
        packet['sources'].append(dict(source_file=source, selected_rows=len(normalized), **details))
        if not normalized.empty:
            frames.append(normalized)

    if family in ('jq', 'jq_outer'):
        for entry in catalog['parquet']:
            groups = entry['row_groups']
            if not any(g.get('code_min', '') <= native_code <= g.get('code_max', '\uffff') and
                       g.get('time_max', '9999') >= str(lo.tz_localize(None)) and
                       g.get('time_min', '') < str(hi.tz_localize(None)) for g in groups):
                continue
            path = Path(entry['path'])
            if path.stat().st_size != entry['bytes'] or footer_identity(path) != entry['footer_sha256']:
                raise ValueError('Local Parquet changed; refresh its catalog before reading')
            frame, selected = _parquet_window(path, native_code, lo, hi)
            add(frame, str(path), 20, dict(row_groups_read=selected, footer_sha256=entry['footer_sha256']))

    if family in ('jq', 'jq_backfill'):
        for entry in catalog['backfill_members']:
            if native_code not in entry['codes']:
                continue
            if pd.Timestamp(entry['declared_end']).date() < lo.date() or pd.Timestamp(entry['declared_start']).date() >= hi.date():
                continue
            with _checked_zip(archive_meta[entry['archive']]) as z:
                body = z.read(entry['member'])
            frame, selected = _parquet_window(io.BytesIO(body), native_code, lo, hi)
            add(frame, entry['archive']+'!'+entry['member'], 10,
                dict(member_sha256=sha256(body).hexdigest(), row_groups_read=selected,
                     archive_sidecar_used_only_to_select_candidate=True))

    if family in ('jq', 'gm', 'csv_native'):
        for entry in catalog['archives']:
            wanted = 'jq_zip' if family == 'jq' else family
            if entry['family'] != wanted or not any(lo.date().isoformat() <= d < hi.date().isoformat()
                                                    or (d == hi.date().isoformat() and hi.hour != 0)
                                                    for d in entry['declared_dates']):
                continue
            with _checked_zip(entry) as z:
                for item in z.infolist():
                    name = item.filename
                    if name.startswith('__MACOSX/') or item.is_dir():
                        continue
                    if wanted == 'jq_zip':
                        dates = re.findall(r'20\d{2}-\d{2}-\d{2}', name)
                        if (not name.endswith('.parquet') or not Path(name).name.startswith('batch_')
                                or not dates or not lo.date().isoformat() <= dates[-1] <= hi.date().isoformat()):
                            continue
                        body = z.read(item)
                        frame, selected = _parquet_window(io.BytesIO(body), native_code, lo, hi)
                        add(frame, entry['path']+'!'+name, 20,
                            dict(member_sha256=sha256(body).hexdigest(), row_groups_read=selected))
                    elif name.endswith('/'+symbol[2:]+'.'+symbol[:2]+'.csv'):
                        body = z.read(item)
                        add(pd.read_csv(io.BytesIO(body)), entry['path']+'!'+name, 20,
                            dict(member_sha256=sha256(body).hexdigest()))

    if family == 'csv_native':
        for entry in catalog['tar_archives']:
            _check_size(entry)
            # Stream the compressed archive; only selected CSV bodies enter memory.
            with tarfile.open(entry['path'], 'r|gz') as archive:
                for item in archive:
                    if item.isfile() and item.name.endswith('/'+symbol[2:]+'.'+symbol[:2]+'.csv'):
                        dates = re.findall(r'20\d{2}-\d{2}-\d{2}', item.name)
                        if dates and lo.date().isoformat() <= dates[-1] <= hi.date().isoformat():
                            body = archive.extractfile(item).read()
                            add(pd.read_csv(io.BytesIO(body)), entry['path']+'!'+item.name, 20,
                                dict(member_sha256=sha256(body).hexdigest()))

    if family == 'cross_2026':
        from .cross_2026_view import material_entries,native_material
        archives={e['declared_date']:e for e in catalog['cross_daily_archives']}
        reused=set()
        for material in material_entries(symbol,lo,hi):
            entry=archives.get(material['day'])
            if not entry or material.get('source_archive')!=entry['path']:continue
            reused.add(material['day'])
            details=dict(source_file=entry['path']+'!'+str(material.get('source_member')),
                status=material['status'],observed_at=material.get('extracted_at'))
            if material['status']!='available_native_unverified':
                packet['sources'].append(details);continue
            if as_of is not None and pd.Timestamp(as_of)<pd.Timestamp(material['extracted_at']):
                packet['sources'].append(dict(details,status='not_available_at_cutoff'));continue
            frame=native_material(material)
            frame=frame.loc[frame.timestamp.ge(lo)&frame.timestamp.lt(hi)].copy()
            frame['_priority']=20;frames.append(frame)
            packet['sources'].append(dict(details,selected_rows=len(frame),cache_file=material['member_path'],
                member_sha256=material['member_sha256'],native_resolution_minutes=1))
        for entry in catalog['cross_daily_archives']:
            if not lo.date().isoformat() <= entry['declared_date'] <= (hi-pd.Timedelta(nanoseconds=1)).date().isoformat():
                continue
            if entry['declared_date'] in reused:continue
            _check_size(entry)
            member=_cross_member(symbol,_cross_archive_members(entry['path'],entry['bytes']))
            if member is None:
                packet['errors'].append(dict(source_file=entry['path'],error='native_1m_member_absent',symbol=symbol));continue
            result = subprocess.run(['C:/Windows/System32/tar.exe', '-xOf', entry['path'], member],
                                    capture_output=True, timeout=60)
            if result.returncode:
                packet['errors'].append(dict(source_file=entry['path']+'!'+member,
                                             error=result.stderr.decode('utf8', errors='replace')[:500]))
                continue
            add(pd.read_csv(io.BytesIO(result.stdout)), entry['path']+'!'+member, 20,
                dict(member_sha256=sha256(result.stdout).hexdigest()))

    if not frames:
        if any(s.get('status')=='not_available_at_cutoff' for s in packet['sources']):packet['status']='not_available_at_cutoff'
        return packet
    frame = pd.concat(frames, ignore_index=True)
    key = ['code', 'timestamp']
    duplicate = frame.duplicated(key, keep=False)
    packet['duplicates'] = frame.loc[duplicate].copy()
    values = ['open', 'high', 'low', 'close', 'volume_native', 'amount_native']
    if duplicate.any():
        variants = frame.loc[duplicate].groupby(key, dropna=False)[values].nunique(dropna=False)
        conflict_keys = variants.index[(variants > 1).any(axis=1)]
        packet['conflicts'] = frame.loc[pd.MultiIndex.from_frame(frame[key]).isin(conflict_keys)].copy()
    # Declared outer-before-backfill policy; same-priority ties retain last source row.
    frame = frame.sort_values('_priority', kind='stable').drop_duplicates(key, keep='last')
    packet['frame'] = frame.sort_values('timestamp').drop(columns='_priority').reset_index(drop=True)
    packet['status'] = 'conflicts_present' if not packet['conflicts'].empty else 'available_for_research'
    packet['duplicate_rows_removed'] = sum(len(f) for f in frames)-len(frame)
    packet['conflict_rows'] = len(packet['conflicts'])
    packet['merge_policy'] = 'outer rows preferred; backfill fills absent keys; all conflicting values retained in conflicts'
    result = packet['frame']
    valid = result[['open', 'high', 'low', 'close']].notna().all(axis=1)
    ordering = ((result.low <= result[['open', 'close']].min(axis=1)) &
                (result[['open', 'close']].max(axis=1) <= result.high))
    packet['audit'] = dict(null_price_rows=int((~valid).sum()),
        ohlc_ordering_violations=int((valid & ~ordering).sum()),
        negative_volume_rows=int((result.volume_native < 0).sum()),
        zero_volume_rows=int((result.volume_native == 0).sum()),
        actual_first=result.timestamp.min().isoformat(), actual_last=result.timestamp.max().isoformat(),
        daily_rows={str(day):len(g) for day,g in result.groupby(result.timestamp.dt.date)})
    return packet
