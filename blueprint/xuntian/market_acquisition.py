"""Immutable local Qlib captures and first-observed price-version receipts.

The capture clock is sampled here, never supplied by a caller. It is a
conservative local availability bound, not proof of an earlier download.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from .market import load_qlib_daily, session_at, timestamp, validate_calendar


SCHEMA='QLIB_LOCAL_ACQUISITION_V1'


def _now():return datetime.now(timezone.utc).isoformat()
def _sha(raw):return hashlib.sha256(raw).hexdigest()
def _canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def _write(path,value):
    with path.open('xb') as stream:
        stream.write(_canonical(value));stream.flush();os.fsync(stream.fileno())
def _read(path):return json.loads(path.read_text('utf-8-sig'))


@contextmanager
def _writer(store):
    """One first-version registrar; OS releases the lock on process exit."""
    with (store/'writer.lock').open('a+b') as stream:
        if stream.tell()==0:stream.write(b'0');stream.flush()
        stream.seek(0)
        if os.name=='nt':
            import msvcrt
            msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream,fcntl.LOCK_UN)


def _scope(symbols,start,end):
    if not symbols or len(set(symbols))!=len(symbols) or any(not re.fullmatch(r'[A-Z]{2}\d{6}',s) for s in symbols):
        raise ValueError('distinct explicit Qlib symbols required')
    if start>end:raise ValueError('invalid acquisition date range')
    return dict(symbols=list(symbols),start=start,end=end)


def _row_version(row):
    # Hash the original reader's value/quality projection, excluding all clocks.
    # Whole original file bytes/SHA remain independently bound in each receipt.
    value={k:v for k,v in row.items() if k!='available_at'}
    return _sha(_canonical(value))


def _safe(store,relative):
    target=(store/relative).resolve()
    if not target.is_relative_to(store.resolve()):raise ValueError('acquisition path escapes store')
    return target


def _verify_capture(store,reference):
    path=_safe(store,reference['path']);raw=path.read_bytes()
    if _sha(raw)!=reference['sha256']:raise ValueError('acquisition receipt SHA mismatch')
    receipt=json.loads(raw)
    if receipt.get('schema')!=SCHEMA:raise ValueError('unsupported acquisition receipt')
    if path!=store/'captures'/receipt['id']/'receipt.json':raise ValueError('capture identity/path mismatch')
    if timestamp(receipt['started_at'])>timestamp(receipt['captured_at']):raise ValueError('acquisition clock reversed')
    for file in receipt['files']:
        target=_safe(store,'captures/'+receipt['id']+'/raw/'+file['path'])
        if file['sha256'] is None:
            if target.exists():raise ValueError('originally absent source file appeared in immutable capture')
        elif _sha(target.read_bytes())!=file['sha256']:
            raise ValueError('captured original bytes changed: '+file['path'])
    scope=receipt['scope'];raw_provider=path.parent/'raw'
    loaded=load_qlib_daily(raw_provider,scope['symbols'],start=scope['start'],end=scope['end'])
    versions=[dict(symbol=r['symbol'],session=r['session'],sha256=_row_version(r)) for r in loaded['rows']]
    if versions!=receipt['row_versions']:raise ValueError('original byte-to-price version derivation changed')
    return receipt,loaded


def acquire_daily(provider,symbols,*,start,end,store):
    """Capture once. Repeated identical price versions retain their first receipt."""
    scope=_scope(symbols,start,end);provider=Path(provider).resolve();store=Path(store).resolve()
    store.mkdir(parents=True,exist_ok=True)
    with _writer(store):
        started=_now()
        calendar_raw=(provider/'calendars/day.txt').read_bytes()
        calendar=validate_calendar(calendar_raw.decode('utf-8-sig').splitlines())
        if session_at(calendar[-1])>timestamp(started):
            raise ValueError('unclosed/future observed calendar; no future price capture')
        identity=uuid4().hex;directory=store/'captures'/identity;raw_root=directory/'raw';raw_root.mkdir(parents=True)
        names=['calendars/day.txt']+[f'features/{s.lower()}/{f}.day.bin' for s in symbols for f in ('open','high','low','close','volume')]
        files=[]
        for name in names:
            original=provider/name;target=raw_root/name
            data=calendar_raw if name=='calendars/day.txt' else original.read_bytes() if original.is_file() else None
            files.append(dict(path=name,source_uri=original.as_uri(),bytes=len(data) if data is not None else None,
                sha256=_sha(data) if data is not None else None))
            if data is not None:
                target.parent.mkdir(parents=True,exist_ok=True)
                with target.open('xb') as stream:stream.write(data)
        loaded=load_qlib_daily(raw_root,symbols,start=start,end=end)
        captured=_now()
        if timestamp(captured)<timestamp(started):raise ValueError('acquisition wall clock reversed')
        versions=[dict(symbol=r['symbol'],session=r['session'],sha256=_row_version(r)) for r in loaded['rows']]
        receipt=dict(schema=SCHEMA,id=identity,started_at=started,captured_at=captured,source_provider=str(provider),
            source_first_download_at=None,clock_basis='actual completion of this immutable local capture; earlier download unknown',
            scope=scope,files=files,row_versions=versions,producer_sha256=_sha(Path(__file__).read_bytes()))
        _write(directory/'receipt.json',receipt)
        reference=dict(path=f'captures/{identity}/receipt.json',sha256=_sha((directory/'receipt.json').read_bytes()))
        first=store/'first-seen';first.mkdir(exist_ok=True)
        verified={};availability=[]
        for row,version in zip(loaded['rows'],versions):
            if not row['observed']:
                availability.append(dict(version,first_receipt=None));continue
            pointer=first/(version['sha256']+'.json')
            if pointer.exists():
                prior=_read(pointer)['receipt'];key=prior['sha256']
                if key not in verified:verified[key]=_verify_capture(store,prior)[0]
                original=verified[key]
                if version not in original['row_versions']:raise ValueError('first receipt does not contain this price version')
                if timestamp(original['captured_at'])>timestamp(captured):raise ValueError('first-version clock would move backwards')
            else:
                prior=reference;_write(pointer,dict(row_version_sha256=version['sha256'],receipt=prior))
            availability.append(dict(version,first_receipt=prior))
        # Bind the first-version references to this capture. Replay never consults
        # the mutable registrar, even after later acquisitions or index loss.
        _write(directory/'availability.json',availability)
        clock_reference=dict(path=f'captures/{identity}/availability.json',
            sha256=_sha((directory/'availability.json').read_bytes()))
        ref_path=directory/'reference.json';_write(ref_path,dict(store=str(store),receipt=reference,availability=clock_reference))
    return ref_path


def load_acquired_daily(reference_file,*,symbols,start,end):
    """Read-only replay from immutable originals. Review time is not a price clock."""
    ref=_read(Path(reference_file));store=Path(ref['store']).resolve()
    receipt,loaded=_verify_capture(store,ref['receipt'])
    if receipt['scope']!=_scope(symbols,start,end):raise ValueError('acquisition scope differs from frozen input')
    availability_raw=_safe(store,ref['availability']['path']).read_bytes()
    if _sha(availability_raw)!=ref['availability']['sha256']:raise ValueError('availability manifest SHA mismatch')
    availability=json.loads(availability_raw)
    if [{k:v for k,v in x.items() if k!='first_receipt'} for x in availability]!=receipt['row_versions']:
        raise ValueError('availability manifest does not match captured price versions')
    cache={ref['receipt']['sha256']:receipt};output=[]
    for row,version in zip(loaded['rows'],availability):
        row=dict(row,available_at=None,row_version_sha256=version['sha256'],availability_reason='not_observed')
        if row['observed']:
            first=version['first_receipt']
            if first is None:raise ValueError('observed version has no first acquisition receipt')
            key=first['sha256']
            if key not in cache:cache[key]=_verify_capture(store,first)[0]
            earliest=cache[key]
            identity={k:v for k,v in version.items() if k!='first_receipt'}
            if identity not in earliest['row_versions']:raise ValueError('first receipt does not contain this price version')
            if timestamp(earliest['captured_at'])>timestamp(receipt['captured_at']):
                raise ValueError('first price-version receipt is later than selected capture')
            row.update(available_at=earliest['captured_at'],availability_reason='first_recorded_local_price_version',
                first_acquisition_receipt=dict(store=str(store),**first),
                source_first_download_at=None)
        output.append(row)
    return dict(rows=output,calendar=loaded['calendar'],metadata=dict(schema=SCHEMA,
        acquisition_reference=str(Path(reference_file).resolve()),reference_sha256=_sha(Path(reference_file).read_bytes()),
        receipt_sha256=ref['receipt']['sha256'],captured_at=receipt['captured_at'],source_first_download_at=None,
        availability_manifest=ref['availability'],
        price_clock='persisted first local observation of identical price version',review_clock='set only by evaluation caller',
        source_provider=receipt['source_provider'],original_files=receipt['files']))


def load_unreceipted_daily(provider,symbols,*,start,end):
    """Old files have values but no proved availability; mtime is not evidence."""
    loaded=load_qlib_daily(provider,symbols,start=start,end=end)
    for row in loaded['rows']:
        row.update(available_at=None,availability_reason='unreceipted_legacy_provider',row_version_sha256=_row_version(row))
    loaded['metadata'].update(source_first_download_at=None,availability_basis='unknown; no persisted acquisition receipt',
        legacy_provider=True,price_clock=None)
    return loaded
