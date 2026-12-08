"""Read Owner-downloaded historical archives locally; no network or vendor code."""
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import tarfile

import pandas as pd
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
ROOT = Path('D:/ADownload/baidu/tushare_15000_history_by_api_packages_20260627')
OUT = HERE / 'packages'
TZ = timezone(timedelta(hours=8))
KEYS = {
    'kpl_list': ['trade_date', 'ts_code', 'tag'],
    'kpl_concept_cons': ['trade_date', 'ts_code', 'con_code'],
    'limit_list_d': ['trade_date', 'ts_code', 'limit'],
    'top_list': ['trade_date', 'ts_code', 'reason'],
    # Labels such as "机构专用" can denote several distinct seats. Preserve
    # each source occurrence, even when its displayed name/amounts coincide.
    'top_inst': ['trade_date', 'ts_code', 'reason', 'side', '_archive_member', '_archive_row'],
}


def import_archive(api, root=ROOT, out=OUT):
    keys = KEYS[api]
    archive = root / api / (api + '.tar.gz')
    sidecar = archive.with_name(archive.name + '.sha256')
    expected = sidecar.read_text('utf8').split()[0]
    stat = archive.stat()
    identity = dict(path=str(archive), bytes=stat.st_size, mtime_ns=stat.st_mtime_ns,
                    expected_sha256=expected)
    folder = out / api
    metadata = folder / 'source.json'
    if metadata.exists():
        previous = json.loads(metadata.read_text('utf8'))
        if previous['source'] == identity and (folder / 'data.parquet').exists():
            return dict(previous, reused=True)
    digest = hashlib.sha256()
    with archive.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError(f'{api}: archive does not match its SHA256 sidecar')
    parts = []
    with tarfile.open(archive, 'r:gz') as bundle:
        for member in bundle:
            if member.isfile() and member.name.endswith('.parquet'):
                # Read data in memory; never extract or run a bundled script.
                frame = pd.read_parquet(io.BytesIO(bundle.extractfile(member).read()))
                frame['_archive_member'] = member.name
                if api == 'top_inst':frame['_archive_row'] = range(len(frame))
                parts.append(frame)
    data = pd.concat(parts, ignore_index=True)
    raw_rows = len(data)
    business = [name for name in data if not name.startswith('_')]
    if api != 'top_inst':data = data.drop_duplicates(business)
    identical_duplicates = raw_rows - len(data)
    ambiguous = data.duplicated(keys, keep=False)
    conflicts = data.loc[ambiguous].copy()
    # Preserve ambiguous versions separately; do not pick a historical winner.
    data = data.loc[~ambiguous].copy()
    data['trade_date'] = data.trade_date.astype(str)
    pd.to_datetime(data.trade_date, format='%Y%m%d', errors='raise')
    data = data.sort_values(keys).reset_index(drop=True)
    now = datetime.now(TZ).isoformat()
    vendor_clocks = data.get('_downloaded_at', pd.Series(dtype=str)).dropna().astype(str)
    result = dict(api=api, source=identity, sha256_verified=True,
                  local_verified_at=now, parquet_shards=len(parts), raw_rows=raw_rows,
                  identical_duplicate_rows=identical_duplicates,
                  ambiguous_version_rows=len(conflicts), rows=len(data),
                  days=int(data.trade_date.nunique()), first_day=data.trade_date.min(),
                  last_day=data.trade_date.max(),
                  vendor_downloaded_min=vendor_clocks.min() if len(vendor_clocks) else None,
                  vendor_downloaded_max=vendor_clocks.max() if len(vendor_clocks) else None,
                  fields=list(data.columns), automatic_trader_use=False,
                  interpretation='供应商历史日终记录；trade_date不是本机可得时间，也不证明盘中可见。历史使用须遵守日终截止，当前题材不得倒填早年。',
                  data=str(folder / 'data.parquet'), conflicts=str(folder / 'conflicts.parquet'))
    if api in ('top_list', 'top_inst'):
        result.update(official_fields_url='https://tushare.pro/document/2?doc_id='+('106' if api=='top_list' else '107'),
                      availability_policy='仅供前一日及更早的盘后记录；历史归档不是发布时钟凭证，不用于上榜当日盘中。',
                      aggregation_warning='保留每个上榜原因/统计窗口；机构名可重复，买卖榜可包含相同席位，禁止直接跨原因或买卖榜求和。')
        if api == 'top_inst':
            result['same_display_label_rows']=int(data.duplicated(['trade_date','ts_code','reason','side','exalter'],keep=False).sum())
            result['seat_occurrences_preserved']=True
    folder.mkdir(parents=True, exist_ok=True)
    data.to_parquet(folder / 'data.parquet', index=False)
    conflicts.to_parquet(folder / 'conflicts.parquet', index=False)
    metadata.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf8')
    return result


def read_history(api, through_day, out=OUT):
    """Daily-close research view; caller supplies the historical signal date."""
    day = datetime.strptime(through_day, '%Y-%m-%d').strftime('%Y%m%d')
    folder = out / api
    meta = json.loads((folder / 'source.json').read_text('utf8'))
    frame = pd.read_parquet(folder / 'data.parquet', filters=[('trade_date', '<=', day)])
    return frame, meta


def read_dragon_history(api, decision_at, *, start_day=None, symbols=None, out=OUT):
    """Historical research: exclude the decision date's after-hours lists.

    Local receipt time remains in source.json. This is a historical data view,
    not proof that a later downloaded archive existed in a past live session.
    """
    if api not in ('top_list','top_inst'):raise ValueError('Not a dragon-tiger list')
    cutoff=datetime.fromisoformat(decision_at)
    if cutoff.tzinfo is None:raise ValueError('decision_at requires timezone')
    last_day=(cutoff.astimezone(TZ).date()-timedelta(days=1)).isoformat()
    folder=out/api
    meta=json.loads((folder/'source.json').read_text('utf8'))
    filters=[('trade_date','<=',last_day.replace('-',''))]
    if start_day is not None:filters.append(('trade_date','>=',datetime.strptime(start_day,'%Y-%m-%d').strftime('%Y%m%d')))
    if symbols is not None:
        filters.append(('ts_code','in',list(symbols)))
    frame=(pq.read_schema(folder/'data.parquet').empty_table().to_pandas() if symbols is not None and not symbols
           else pd.read_parquet(folder/'data.parquet',filters=filters))
    if api=='top_inst':
        known=frame[['buy','sell','net_buy']].notna().all(axis=1)
        frame['_amounts_consistent']=known & ((frame.net_buy-(frame.buy-frame.sell)).abs()<=.01001)
        meta=dict(meta,amount_usage='原生金额留作核对；_amounts_consistent为必要算术检查，不是来源放行。失败/缺值不得用作净流入特征，买卖列有倒置实证，不自动换列修正。')
    return frame,dict(meta,decision_at=cutoff.isoformat(),historical_last_included_day=last_day)


if __name__ == '__main__':
    for name in KEYS:
        result = import_archive(name)
        print(json.dumps({k: result[k] for k in ('api', 'rows', 'days', 'first_day', 'last_day',
                          'identical_duplicate_rows', 'ambiguous_version_rows', 'local_verified_at')}, ensure_ascii=False), flush=True)
