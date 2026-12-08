"""Local minute source inventory: Parquet footers and archive directories only."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import zipfile

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
BASE = Path('D:/ADownload/baidu/闲鱼商品_A股1分钟数据_聚宽版')
CROSS = Path('D:/ADownload/baidu/【2】2026单年A股分钟日频-持续更新到年底')
TZ = timezone(timedelta(hours=8))
CATALOG = HERE / 'catalog.json'


def footer_identity(path):
    with Path(path).open('rb') as f:
        f.seek(-8, 2)
        tail = f.read(8)
        if tail[4:] != b'PAR1':
            raise ValueError('Not a complete Parquet footer')
        size = struct.unpack('<I', tail[:4])[0]
        f.seek(-size-8, 2)
        return sha256(f.read(size+8)).hexdigest()


def parquet_entry(path):
    pf = pq.ParquetFile(path)
    columns = {n: i for i, n in enumerate(pf.schema.names)}
    time_column = next(n for n in ('time', 'datetime') if n in columns)
    code_column = next(n for n in ('code', 'order_book_id') if n in columns)
    groups = []
    for i in range(pf.num_row_groups):
        group = pf.metadata.row_group(i)
        bounds = dict(index=i, rows=group.num_rows)
        for field, name in (('time', time_column), ('code', code_column)):
            stat = group.column(columns[name]).statistics
            if stat and stat.has_min_max:
                bounds[field+'_min'] = str(stat.min)
                bounds[field+'_max'] = str(stat.max)
        groups.append(bounds)
    return dict(path=str(path), bytes=path.stat().st_size,
                footer_sha256=footer_identity(path), rows=pf.metadata.num_rows,
                schema={f.name: str(f.type) for f in pf.schema_arrow},
                time_column=time_column, code_column=code_column, row_groups=groups)


def build_catalog(output=CATALOG):
    if Path(output).exists():
        raise FileExistsError('Keep the existing observation catalog; choose a new output path for a new scan')
    started = datetime.now(TZ).isoformat()
    files = [p for p in BASE.rglob('*') if p.is_file()]
    parquet = [parquet_entry(p) for p in sorted((BASE/'01_数据文件').glob('*.parquet'))]
    archives, backfill = [], []
    for path in sorted((BASE/'01_数据文件').rglob('*.zip')):
        with zipfile.ZipFile(path) as z:
            items = z.infolist()
            central = '\n'.join(f'{i.filename}|{i.file_size}|{i.CRC}' for i in items)
            family = ('backfill' if path.name == 'backfill_10y_parts.zip' else
                      'jq_zip' if path.name.startswith('jq_a_share') else
                      'gm' if '掘金GM' in path.name else 'csv_native')
            dates = sorted(set(re.findall(r'20\d{2}-\d{2}-\d{2}', '\n'.join(i.filename for i in items))))
            entry = dict(path=str(path), kind='zip', family=family, bytes=path.stat().st_size,
                         entry_count=len(items), central_sha256=sha256(central.encode()).hexdigest(),
                         member_bytes=sum(i.file_size for i in items),
                         declared_dates=dates, contains_parquet=any(i.filename.endswith('.parquet') for i in items))
            archives.append(entry)
            if family == 'backfill':
                by_name = {i.filename: i for i in items}
                for i in items:
                    if not i.filename.endswith('.json'):
                        continue
                    meta = json.loads(z.read(i))
                    member = i.filename[:-5]+'.parquet'
                    if member in by_name:
                        backfill.append(dict(archive=str(path), member=member,
                            bytes=by_name[member].file_size, crc=by_name[member].CRC,
                            metadata_member=i.filename, codes=meta.get('saved_codes', meta.get('codes', [])),
                            declared_start=meta.get('start_date'), declared_end=meta.get('end_date'),
                            declared_rows=meta.get('row_count'),
                            dropped_all_null_rows=meta.get('dropped_all_null_rows')))
    repair = BASE/'售后补充修复版_20260912/02_聚宽分钟版'
    checks = []
    for line in (repair/'SHA256SUMS.txt').read_text('utf8').splitlines():
        expected, name = line.split(maxsplit=1)
        path = repair/name.strip()
        actual = sha256(path.read_bytes()).hexdigest()
        checks.append(dict(path=str(path), expected_sha256=expected,
                           actual_sha256=actual, matches=expected==actual))
    groups = [g for p in parquet for g in p['row_groups']]
    result = dict(first_observed_by_adapter_at=started, scan_started_at=started,
        scan_completed_at=datetime.now(TZ).isoformat(), root=str(BASE), cross_root=str(CROSS),
        observation_basis='Complete local files observed; not seller saved_at or filesystem mtime',
        package_files=len(files), package_bytes=sum(p.stat().st_size for p in files),
        extensions=dict(Counter(p.suffix.lower() for p in files)),
        summary=dict(parquet_files=len(parquet), parquet_rows=sum(p['rows'] for p in parquet),
            parquet_row_groups=len(groups),
            footer_time_min=min(g['time_min'] for g in groups if 'time_min' in g),
            footer_time_max=max(g['time_max'] for g in groups if 'time_max' in g),
            footer_code_min=min(g['code_min'] for g in groups if 'code_min' in g),
            footer_code_max=max(g['code_max'] for g in groups if 'code_max' in g)),
        parquet=parquet, archives=archives, backfill_members=backfill,
        tar_archives=[dict(path=str(p), bytes=p.stat().st_size, family='csv_native')
                      for p in (BASE/'01_数据文件').rglob('*.tar.gz')],
        cross_daily_archives=[dict(path=str(p), declared_date=f'{p.stem[:4]}-{p.stem[4:6]}-{p.stem[6:8]}',
                                  bytes=p.stat().st_size)
                              for p in sorted((CROSS/'9.5日更新/2026/每日数据').glob('*.7z'))],
        repair_checks=checks,
        limits='Footer bounds are actual row-group statistics, not proof of every symbol/day. '
               'Archive-sidecar dates/codes are declared candidates until a member is read. '
               'No seller program was executed and no source file was modified.')
    Path(output).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    return {k: result[k] for k in ('first_observed_by_adapter_at', 'scan_completed_at', 'summary')}


if __name__ == '__main__':
    print(json.dumps(build_catalog(), ensure_ascii=False))
