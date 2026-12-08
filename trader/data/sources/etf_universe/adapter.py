"""Build a source-linked, explicitly incomplete ETF classification snapshot."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import tarfile

import pandas as pd

HERE = Path(__file__).resolve().parent
PACKAGES = Path('D:/ADownload/baidu/tushare_15000_history_by_api_packages_20260627')
LIVE_INDEX = HERE / 'probes/20261106/index_basic.parquet'
PROBES = HERE / 'probes/20261106/probe_summary.json'
TZ = timezone(timedelta(hours=8))
TICKER = re.compile(r'\d{6}\.(?:SH|SZ)\Z')


def _clean(value):
    if value is None or pd.isna(value):
        return None
    value = str(value).strip()
    return value if value and value.lower() not in ('nan', 'none', 'nat') else None


def _date(value):
    value = _clean(value)
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y%m%d').date().isoformat() if re.fullmatch(r'\d{8}', value) else date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _category(value):
    value = _clean(value) or ''
    if '行业指数' in value:
        return 'industry'
    if value == '主题指数':
        return 'theme'
    if value in ('规模指数', '综合指数', '市值指数'):
        return 'broad'
    if value in ('策略指数', '风格指数', '成长指数', '价值指数', '因子指数'):
        return 'strategy_or_style'
    if value == '债券指数':
        return 'bond_index'
    return 'other_or_unknown'


def _norm_name(value):
    value = _clean(value) or ''
    value = re.sub(r'[\s（）()\-—_·、，,]', '', value).lower()
    return value.removesuffix('指数')


def _archive(name):
    path = PACKAGES / name / (name + '.tar.gz')
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    expected = path.with_name(path.name + '.sha256').read_text(encoding='utf8').split()[0].lower()
    if digest != expected:
        raise ValueError('archive checksum mismatch: ' + name)
    frames = []
    with tarfile.open(path, 'r:gz') as archive:
        for member in archive.getmembers():
            if not member.isfile() or not member.name.endswith('.parquet'):
                continue
            if name == 'fund_basic' and not (member.name.endswith('market=E.parquet') or member.name.endswith('snapshot=20260715_0.parquet')):
                continue
            data = pd.read_parquet(io.BytesIO(archive.extractfile(member).read()))
            data['_source_member'] = member.name
            data['_coverage_through'] = '2026-07-15' if 'snapshot=20260715' in member.name else None
            frames.append(data)
    return frames, {'archive':str(path), 'sha256':digest, 'sidecar_verified':True,
                    'archive_mtime':datetime.fromtimestamp(path.stat().st_mtime,TZ).isoformat(),
                    'source_timestamps_note':'_downloaded_at 为包内原字段，未提供时区；文件修改时间不等于上游发布时刻。'}


def _source_date(row):
    """Seller download time is a date-level coverage bound, not a timezone claim."""
    given = _clean(row.get('_coverage_through'))
    if given:
        return given
    raw = _clean(row.get('_downloaded_at'))
    return _date(raw[:10]) if raw else None


def _latest(frames):
    data = pd.concat(frames, ignore_index=True)
    data['_order'] = data['_downloaded_at'].fillna('').astype(str)
    return data.sort_values('_order', kind='stable').drop_duplicates('ts_code', keep='last')


def _index_metadata(frames):
    combined = pd.concat(frames, ignore_index=True)
    combined['_order'] = combined['_downloaded_at'].fillna('').astype(str)
    grouped = defaultdict(list)
    for row in combined.sort_values('_order', kind='stable').to_dict('records'):
        code = _clean(row.get('ts_code'))
        if code:
            grouped[code].append(row)
    return grouped


def _publisher_matches(left, right):
    left, right = _clean(left), _clean(right)
    return bool(left and right and (left in right or right in left))


def _match_index(code, index_map, index_info):
    if not code:
        return None, 'missing_tracking_index', None
    if code in index_map:
        return code, 'exact_code', None
    # Different exchange suffixes are accepted only with both an independently
    # observed ETF-index name and publisher match. Never join on bare code alone.
    if '.' not in code or code.rsplit('.',1)[1] not in ('CSI','SH','SZ'):
        return None, 'unmatched', None
    info = index_info.get(code)
    if not info:
        return None, 'unmatched_no_index_identity', None
    base = code.rsplit('.',1)[0]
    names = {_norm_name(info.get('indx_name')), _norm_name(info.get('indx_csname'))} - {''}
    options = []
    for suffix in ('CSI','SH','SZ'):
        candidate = base + '.' + suffix
        for row in index_map.get(candidate, []):
            if _norm_name(row.get('name')) in names and _publisher_matches(info.get('pub_party_name'),row.get('publisher')):
                options.append(candidate)
    options = sorted(set(options))
    if len(options) != 1:
        return None, 'ambiguous_alias' if options else 'unmatched_alias_identity', None
    return options[0], 'alias_name_and_publisher', {
        'etf_index_name':_clean(info.get('indx_name')), 'etf_index_short_name':_clean(info.get('indx_csname')),
        'etf_index_publisher':_clean(info.get('pub_party_name')), 'etf_index_member':_clean(info.get('_source_member'))}


def _classify(etf_type, fund_type, index_class, conflict):
    if etf_type == 'QDII' or fund_type == 'QDII':
        return 'qdii'
    if fund_type in ('货币型', '货币市场型'):
        return 'money'
    if fund_type in ('债券型', '短期理财债券型'):
        return 'bond'
    if fund_type == 'REITs':
        return 'reits'
    if fund_type == '商品型':
        return 'commodity'
    if fund_type != '股票型':
        return 'unverified_or_other_fund'
    if etf_type != '纯境内':
        return 'unverified_etf_type'
    if conflict:
        return 'index_category_conflict'
    return {'industry':'equity_industry', 'theme':'equity_theme', 'broad':'equity_broad',
            'strategy_or_style':'equity_strategy_or_style'}.get(index_class, 'unmatched_or_other_index')


def _current_basics(folder):
    """Read successful SH/SZ partitions; the unfiltered reseller result was capped at 1,000."""
    folder = Path(folder)
    frames, evidence = {}, {}
    requests = [('etf_basic-SH','etf_basic',{'list_status':'L','exchange':'SH'}),
                ('etf_basic-SZ','etf_basic',{'list_status':'L','exchange':'SZ'}),
                ('fund_basic','fund_basic',{'market':'E','status':'L'}),
                ('etf_index','etf_index',{'limit':1000,'offset':0})]
    for label, api, selection in requests:
        meta = json.loads((folder/(label+'.meta.json')).read_text('utf8'))
        if meta.get('status') != 'ok' or meta.get('api') != api or meta.get('selection') != selection:
            raise ValueError('Current metadata request incomplete: '+label)
        path = folder/(label+'.parquet')
        frame = pd.read_parquet(path)
        if frame.empty or frame.ts_code.duplicated().any():
            raise ValueError('Empty or duplicate current metadata: '+label)
        if api == 'etf_basic':
            if len(frame)>=1000 or not frame.exchange.eq(selection['exchange']).all() or not frame.list_status.eq('L').all():
                raise ValueError('ETF partition truncated or filter not honoured: '+label)
        if api == 'fund_basic' and not (frame.market.eq('E') & frame.status.eq('L')).all():
            raise ValueError('Fund filters not honoured')
        frame['_source_member'] = str(path)
        frame['_downloaded_at'] = meta['observed_at']
        frame['_coverage_through'] = meta['observed_at'][:10]
        frames[label] = frame
        evidence[label] = {**meta,'data':str(path)}
    etfs = pd.concat([frames['etf_basic-SH'],frames['etf_basic-SZ']],ignore_index=True)
    if etfs.ts_code.duplicated().any():
        raise ValueError('ETF exchange partitions overlap')
    indices = []
    for metadata_path in sorted(folder.glob('index_basic-*.meta.json')):
        meta = json.loads(metadata_path.read_text('utf8'))
        if meta.get('status') != 'ok' or meta.get('api') != 'index_basic':
            continue
        path = metadata_path.with_name(metadata_path.name.replace('.meta.json','.parquet'))
        frame = pd.read_parquet(path)
        if frame.empty or frame.ts_code.duplicated().any():
            raise ValueError('Empty or duplicate index metadata: '+path.name)
        if meta['selection'].get('ts_code') and not frame.ts_code.eq(meta['selection']['ts_code']).all():
            raise ValueError('Index symbol filter not honoured')
        if meta['selection'].get('market') and not frame.market.eq(meta['selection']['market']).all():
            raise ValueError('Index market filter not honoured')
        frame['_source_member'] = str(path)
        frame['_downloaded_at'] = meta['observed_at']
        frame['_coverage_through'] = meta['observed_at'][:10]
        indices.append(frame)
        evidence[path.stem] = {**meta,'data':str(path)}
    return etfs, frames['fund_basic'], frames['etf_index'], indices, evidence


def _issuer_classifications(folder, index_info, index_map):
    """Use issuer categories only after matching an independently named index.

    HSI series codes are not unique index identities (HSI includes subindexes),
    so match the full name and price-index type, not the series code alone.
    """
    if folder is None:
        return {}, {}
    folder = Path(folder)
    result, evidence = {}, {}
    for label, issuer in [('hsi-indexes', 'hsi'), ('cni-industry-page1', 'cni')]:
        path = folder / (label + '.json')
        meta = json.loads((folder / (label + '.meta.json')).read_text('utf8'))
        raw = json.loads(path.read_text('utf8'))
        if meta['status'] != 200:
            raise ValueError('Issuer response failed: ' + label)
        evidence[label] = dict(meta, data=str(path), sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if issuer == 'hsi':
            if raw.get('code') != '0':
                raise ValueError('HSI metadata response failed')
            rows = raw['data']
            for code, info in index_info.items():
                if not code.endswith('.HI') or '恒生' not in (_clean(info.get('pub_party_name')) or ''):
                    continue
                name = _norm_name(info.get('indx_name'))
                matches = [r for r in rows if r.get('indexType') == 'PI' and _norm_name(r.get('indexName')) == name]
                if len(matches) != 1:
                    continue
                row = matches[0]
                if _category(row.get('categoryName')) == 'other_or_unknown':
                    continue
                result[code] = dict(category=row['categoryName'], name=row['indexName'],
                    publisher='恒生指数有限公司', pub_date=_date(info.get('pub_date')),
                    match='issuer_full_name_price_index', issuer_index_code=row['indexCode'],
                    series_code=row['indexSeriesCode'], url=meta['url'], observed_at=meta['observed_at'])
        else:
            if raw.get('code') != 200:
                raise ValueError('CNI metadata response failed')
            for row in raw['data']['rows']:
                if str(row.get('indextype')) != '201':
                    continue
                names = {_norm_name(row.get('indexname')), _norm_name(row.get('indexfullcname'))} - {''}
                for code, versions in index_map.items():
                    if code.split('.')[0] != str(row['indexcode']):
                        continue
                    latest = versions[-1]
                    if _norm_name(latest.get('name')) not in names:
                        continue
                    result[code] = dict(category='行业指数', name=row['indexfullcname'],
                        publisher='深圳证券信息有限公司', pub_date=_date(latest.get('list_date')),
                        match='issuer_code_and_name', issuer_index_code=str(row['indexcode']),
                        series_code=None, url=meta['url'], observed_at=meta['observed_at'])
    return result, evidence


def build(live_dir=None, issuer_dir=None):
    observed = datetime.now(TZ)
    etf_frames, etf_source = _archive('etf_basic')
    fund_frames, fund_source = _archive('fund_basic')
    index_frames, index_source = _archive('index_basic')
    info_frames, info_source = _archive('etf_index')
    current_evidence = None
    current_codes = set()
    current_through = None
    if live_dir is not None:
        live_etfs, live_funds, live_info, live_indices, current_evidence = _current_basics(live_dir)
        etf_frames.append(live_etfs); fund_frames.append(live_funds); info_frames.append(live_info)
        index_frames.extend(live_indices)
        current_codes = set(live_etfs.ts_code)
        current_through = min(x['observed_at'][:10] for x in current_evidence.values())
    live_meta = None
    if LIVE_INDEX.is_file() and PROBES.is_file():
        probes = json.loads(PROBES.read_text(encoding='utf8'))
        live_meta = next((p for p in probes if p.get('api') == 'index_basic' and p.get('status') == 'ok'), None)
        if live_meta:
            live = pd.read_parquet(LIVE_INDEX)
            live['_source_member'] = str(LIVE_INDEX)
            live['_downloaded_at'] = live_meta['observed_complete_at']
            live['_coverage_through'] = live_meta['observed_complete_at'][:10]
            index_frames.append(live)
    funds = {r['ts_code']:r for r in _latest(fund_frames).to_dict('records')}
    info = {r['ts_code']:r for r in _latest(info_frames).to_dict('records')}
    index_map = _index_metadata(index_frames)
    issuer_map, issuer_evidence = _issuer_classifications(issuer_dir, info, index_map)
    etfs = _latest(etf_frames).to_dict('records')
    ignored = Counter()
    output = []
    for etf in etfs:
        code = _clean(etf.get('ts_code'))
        if not code or not TICKER.fullmatch(code):
            ignored['off_exchange_or_nonstandard_code'] += 1
            continue
        fund = funds.get(code) or {}
        tracked = _clean(etf.get('index_code'))
        matched, method, alias_evidence = _match_index(tracked, index_map, info)
        index_rows = index_map.get(matched, [])
        index_row = index_rows[-1] if index_rows else {}
        categories = sorted({_clean(x.get('category')) for x in index_rows if _clean(x.get('category'))})
        classes = {_category(c) for c in categories} - {'other_or_unknown'}
        conflict = len(classes) > 1
        current_class = _category(index_row.get('category'))
        issuer = issuer_map.get(tracked) or issuer_map.get(matched)
        if issuer:
            current_class = _category(issuer['category'])
        etf_type, fund_type = _clean(etf.get('etf_type')), _clean(fund.get('fund_type'))
        etf_date, fund_date = _date(etf.get('list_date')), _date(fund.get('list_date'))
        coverage = [x for x in (_source_date(etf), _source_date(fund)) if x]
        record = {
            'ts_code':code, 'fund_name':_clean(etf.get('csname')), 'official_fund_name':_clean(fund.get('name')),
            'list_date':etf_date, 'fund_list_date':fund_date, 'delist_date':_date(fund.get('delist_date')),
            'list_date_conflict':bool(etf_date and fund_date and etf_date != fund_date),
            'etf_list_status':_clean(etf.get('list_status')), 'fund_status':_clean(fund.get('status')),
            'fund_type':fund_type, 'etf_type':etf_type, 'fund_market':_clean(fund.get('market')),
            'tracking_index_code':tracked, 'tracking_index_name':_clean(etf.get('index_name')),
            'matched_index_code':matched, 'index_match_method':method,
            'index_name':_clean(index_row.get('name')), 'index_publisher':_clean(index_row.get('publisher')),
            'index_category':_clean(index_row.get('category')), 'index_list_date':_date(index_row.get('list_date')) or (issuer['pub_date'] if issuer else None),
            'index_categories_seen':json.dumps(categories,ensure_ascii=False), 'index_category_conflict':conflict,
            'issuer_category_verified':bool(issuer), 'issuer_category':issuer['category'] if issuer else None,
            'issuer_classification_evidence':json.dumps(issuer,ensure_ascii=False) if issuer else None,
            'index_alias_evidence':json.dumps(alias_evidence,ensure_ascii=False) if alias_evidence else None,
            'index_source_member':_clean(index_row.get('_source_member')),
            'index_source_downloaded_at':_clean(index_row.get('_downloaded_at')),
            'etf_source_member':_clean(etf.get('_source_member')), 'etf_source_downloaded_at':_clean(etf.get('_downloaded_at')),
            'fund_source_member':_clean(fund.get('_source_member')), 'fund_source_downloaded_at':_clean(fund.get('_downloaded_at')),
            'verified_through':min(coverage) if len(coverage)==2 else None,
            'current_list_observed_on':current_through,
            'in_current_returned_list':code in current_codes if current_evidence else None,
            'classification':_classify(etf_type, fund_type, current_class, conflict and not issuer),
        }
        output.append(record)
    output.sort(key=lambda row:row['ts_code'])
    dest = HERE / 'snapshots' / observed.strftime('%Y%m%dT%H%M%S%f%z')
    dest.mkdir(parents=True,exist_ok=False)
    catalog = dest / 'catalog.parquet'
    table = pd.DataFrame(output)
    table.to_parquet(catalog,index=False)
    unresolved = table.loc[((~table.index_match_method.isin(['exact_code','alias_name_and_publisher'])) |
                           table.index_category_conflict) & ~table.issuer_category_verified |
                           table.classification.isin(['unverified_or_other_fund','unverified_etf_type'])]
    unresolved_path = dest/'unmatched_or_uncertain.csv'
    unresolved.to_csv(unresolved_path,index=False,encoding='utf-8-sig')
    # The information becomes available after the catalog and manifest exist.
    available = datetime.now(TZ) + timedelta(seconds=10)
    manifest = {'built_started_at':observed.isoformat(), 'available_at':available.isoformat(),
                'sources':{'etf_basic':etf_source,'fund_basic':fund_source,'index_basic':index_source,'etf_index':info_source},
                'live_index_probe':live_meta, 'current_basic_queries':current_evidence,
                'issuer_classification_sources':issuer_evidence,
                'current_listed_codes':len(current_codes) if current_evidence else None,
                'catalog':str(catalog),
                'catalog_sha256':hashlib.sha256(catalog.read_bytes()).hexdigest(),
                'unmatched_or_uncertain_file':str(unresolved_path),
                'unmatched_or_uncertain_rows':len(unresolved),
                'unmatched_or_uncertain_sha256':hashlib.sha256(unresolved_path.read_bytes()).hexdigest(),
                'rows':len(output), 'classification_counts':dict(Counter(r['classification'] for r in output)),
                'index_match_counts':dict(Counter(r['index_match_method'] for r in output)), 'ignored_counts':dict(ignored),
                'limitations':['ETF 和基金基础数据取自卖家历史包，更新分片标注截至 2026-07-15；覆盖并非当前完整市场。',
                               '11 月 6 日实时 ETF/基金查询容量失败；指数请求返回 8000 行，分页完整性未验证。',
                               '分类及上市状态是后取得的截面，用于历史日期为回溯构造，不能声称历史时点已知或无幸存偏差。',
                               '一只 ETF 对应一个证券代码；重复跟踪同一行业指数的产品仍是多只 ETF，不代表行业等权。']}
    if current_evidence:
        manifest['limitations'][:2] = [
            '当前ETF按沪深两个查询分区返回，基金状态已更新；未在当前名单的旧产品不当作当前上市。',
            '通道未提供交易所全量总数；指数分类未匹配及冲突仍保留，尚不能宣称完整行业ETF池。']
    path=dest/'manifest.json'
    path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(TZ) >= available:
        raise RuntimeError('catalog build exceeded its availability bound')
    pointer = HERE/'current.json'
    temporary = HERE/'current.tmp'
    temporary.write_text(json.dumps({'snapshot':dest.name},ensure_ascii=False)+'\n',encoding='utf8')
    temporary.replace(pointer)
    return {'rows':len(output), 'classification_counts':manifest['classification_counts'],
            'index_match_counts':manifest['index_match_counts'],'ignored_counts':dict(ignored),
            'available_at':available.isoformat(),'manifest':str(path)}


def _eligibility(row, target):
    current_day = row.get('current_list_observed_on')
    if current_day and target >= current_day and row.get('in_current_returned_list') is False:
        return 'absent_from_current_returned_list'
    listing, fund_listing, delisting = row.get('list_date'),row.get('fund_list_date'),row.get('delist_date')
    if not listing or not fund_listing or row.get('list_date_conflict'):
        return 'unknown_listing_date'
    if target < listing:
        return 'not_yet_listed'
    if delisting and target >= delisting:
        return 'delisted'
    if row.get('etf_list_status') == 'P' or row.get('fund_status') not in ('L','D'):
        return 'unconfirmed_listing_status'
    if row.get('etf_list_status') in ('L','D') and row.get('fund_status') != row.get('etf_list_status'):
        return 'listing_status_conflict'
    if (row.get('etf_list_status') == 'D' or row.get('fund_status') == 'D') and not delisting:
        return 'unknown_delisting_date'
    if row.get('etf_list_status') not in ('L','D'):
        return 'unconfirmed_listing_status'
    index_start = row.get('index_list_date')
    if not index_start or target < index_start:
        return 'index_not_known_for_date'
    through = row.get('verified_through')
    return 'eligible_snapshot' if through and target <= through else 'provisional_stale_listing_status'


def industry_etfs(day, as_of=None):
    """Return known and stale-provisional industry ETF rows separately.

    This is retrospective filtering against one observed snapshot, not a
    point-in-time reconstruction of index membership or classification.
    """
    target = date.fromisoformat(day).isoformat()
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of or datetime.now(TZ)
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError('as_of requires timezone')
    available = []
    for path in (HERE/'snapshots').glob('*/manifest.json'):
        packet = json.loads(path.read_text(encoding='utf8'))
        timestamp = datetime.fromisoformat(packet['available_at'])
        if timestamp <= cutoff:
            available.append((timestamp,packet))
    if not available:
        return {'day':target,'status':'not_available_at_cutoff','eligible':[],'provisional':[], 'excluded':[]}
    manifest = max(available,key=lambda pair:pair[0])[1]
    data = pd.read_parquet(manifest['catalog'])
    rows = data.loc[data.classification.eq('equity_industry')].to_dict('records')
    groups = {'eligible':[],'provisional':[],'excluded':[]}
    for row in rows:
        row = {k:(None if pd.isna(v) else v) for k,v in row.items()}
        state = _eligibility(row,target)
        row['eligibility'] = state
        key = 'eligible' if state == 'eligible_snapshot' else 'provisional' if state == 'provisional_stale_listing_status' else 'excluded'
        groups[key].append(row)
    return {'day':target,'as_of':cutoff.isoformat(),
            'status':'current_listing_classification_incomplete' if manifest.get('current_basic_queries') else 'retrospective_incomplete',
            'source_available_at':manifest['available_at'], 'eligible':groups['eligible'],
            'provisional':groups['provisional'], 'excluded':groups['excluded'],
            'limitations':manifest['limitations']}


if __name__ == '__main__':
    parser=argparse.ArgumentParser(); sub=parser.add_subparsers(dest='command',required=True)
    b=sub.add_parser('build');b.add_argument('--live-dir',type=Path);b.add_argument('--issuer-dir',type=Path)
    p=sub.add_parser('filter');p.add_argument('--day',required=True);p.add_argument('--as-of')
    p.add_argument('--output',type=Path)
    args=parser.parse_args()
    result=build(args.live_dir,args.issuer_dir) if args.command=='build' else industry_etfs(args.day,args.as_of)
    if args.command=='filter' and args.output:
        rows=result['eligible']+result['provisional']
        pd.DataFrame(rows).to_csv(args.output,index=False,encoding='utf-8-sig')
    if args.command=='filter':
        result={k:v for k,v in result.items() if k not in ('eligible','provisional','excluded')} | {
            'eligible_count':len(result['eligible']),'provisional_count':len(result['provisional']),
            'excluded_count':len(result['excluded']),'output':str(args.output) if args.output else None}
    print(json.dumps(result,ensure_ascii=False))
