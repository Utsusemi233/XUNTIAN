"""Archive official AKShare results and their HTTP bodies in an isolated environment."""
from datetime import datetime, timezone, timedelta
import json
from pathlib import Path

TZ = timezone(timedelta(hours=8))
ROOT = Path(__file__).resolve().parents[2] / 'daily_snapshots'
POOL_FUNCTIONS = {
    'limit_up': 'stock_zt_pool_em', 'broken': 'stock_zt_pool_zbgc_em',
    'limit_down': 'stock_zt_pool_dtgc_em', 'strong': 'stock_zt_pool_strong_em',
    'yesterday_limit': 'stock_zt_pool_previous_em',
}


def collect(day, kinds):
    import akshare as ak
    from akshare.utils import http
    now = datetime.now(TZ)
    datetime.strptime(day, '%Y-%m-%d')
    if day > now.date().isoformat():
        raise ValueError('Future day')
    if day != now.date().isoformat() and {'concepts', 'popularity'}.intersection(kinds):
        raise ValueError('Live source cannot be archived as a historical snapshot')
    folder = ROOT / day / 'akshare' / now.strftime('%Y%m%dT%H%M%S%f%z')
    folder.mkdir(parents=True, exist_ok=False)
    entries = []
    for kind in kinds:
        if kind in POOL_FUNCTIONS:
            function, params = POOL_FUNCTIONS[kind], {'date': day.replace('-', '')}
        elif kind == 'concepts':
            function, params = 'stock_board_concept_name_em', {}
        elif kind == 'popularity':
            function, params = 'stock_hot_rank_em', {}
        elif kind == 'dragon_tiger':
            function, params = 'stock_lhb_detail_em', {'start_date': day.replace('-', ''), 'end_date': day.replace('-', '')}
        else:
            raise ValueError('Unknown source kind')
        entry = {'kind': kind, 'function': function, 'params': params, 'raw_responses': [],
                 'requested_at': datetime.now(TZ).isoformat()}
        original = http.request

        def record(method, url, **kwargs):
            kwargs.setdefault('timeout', 20)
            response = original(method, url, **kwargs)
            observed = datetime.now(TZ).isoformat()
            name = f'{kind}-http-{len(entry["raw_responses"]):03d}.body'
            (folder / name).write_bytes(response.content)
            entry['raw_responses'].append({'url': url, 'status': response.status_code,
                                           'observed_at': observed, 'file': name})
            return response

        try:
            http.request = record
            frame = getattr(ak, function)(**params)
            entry.update(status='available' if len(frame) else 'empty_unverified',
                         rows=len(frame), columns=list(frame.columns), file=kind+'.json')
            (folder / entry['file']).write_text(frame.to_json(orient='records', force_ascii=False, date_format='iso'), encoding='utf-8')
        except Exception as exc:
            entry.update(status='failed', error_type=type(exc).__name__)
        finally:
            http.request = original
        entry['available_at'] = datetime.now(TZ).isoformat()
        entries.append(entry)
    meta = {'day': day, 'package': 'akshare', 'package_version': ak.__version__, 'entries': entries,
            'storage': '结果表按官方库原字段保存；raw_responses仅覆盖经akshare.utils.http取得的响应，其他传输入口未捕获HTTP正文。'}
    (folder/'manifest.json').write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'path': str(folder), 'entries': [{k: e.get(k) for k in ('kind', 'status', 'rows', 'error_type')} for e in entries]}


def read_snapshot(day, kind, as_of):
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    if day > cutoff.date().isoformat():
        return None
    for path in sorted((ROOT/day/'akshare').glob('*/manifest.json'), reverse=True):
        meta = json.loads(path.read_text('utf-8'))
        for entry in meta['entries']:
            if entry['kind'] != kind or entry['status'] != 'available':
                continue
            if datetime.fromisoformat(entry['available_at']) > cutoff:
                continue
            return {'available_at': entry['available_at'], 'source_path': str(path),
                    'rows': json.loads((path.parent/entry['file']).read_text('utf-8'))}
    return None


def context(day, as_of):
    from .members import context as member_context
    result = {'day': day, 'sources': {}, 'counts': {},
              'scope': 'AKShare调用的东方财富数据；与连板天梯同源，不是独立投票。龙虎榜按上榜原因可能同股多行，未使用上榜后收益或自动成功率解读。'}
    for kind in (*POOL_FUNCTIONS, 'concepts', 'dragon_tiger', 'popularity'):
        packet = read_snapshot(day, kind, as_of)
        if not packet:
            continue
        result['sources'][kind] = {k: packet[k] for k in ('available_at', 'source_path')}
        result['counts'][kind] = len(packet['rows'])
        if kind == 'concepts':
            result['concept_leaders'] = [{k: row.get(k) for k in ('板块名称', '板块代码', '涨跌幅', '上涨家数', '下跌家数')}
                                         for row in packet['rows'][:8]]
        elif kind == 'popularity':
            result['popularity'] = [{k: row.get(k) for k in ('当前排名', '代码', '股票名称')}
                                     for row in packet['rows'][:10]]
        elif kind == 'dragon_tiger':
            rows = sorted(packet['rows'], key=lambda r: -(r.get('龙虎榜净买额') or 0))
            result['dragon_tiger_net_buy'] = [{k: row.get(k) for k in ('代码', '名称', '上榜日', '龙虎榜净买额', '上榜原因')}
                                             for row in rows[:10]]
    result['concept_members'] = member_context(day, as_of,
        [r['板块代码'] for r in result.get('concept_leaders',[])])
    result['status'] = 'available' if result['sources'] else 'not_available_at_cutoff'
    return result


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--day', required=True)
    parser.add_argument('--kinds', nargs='+', required=True)
    args = parser.parse_args()
    print(json.dumps(collect(args.day, args.kinds), ensure_ascii=False))
