"""Bounded mootdx captures and receipt-time reads for the existing paper driver."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from importlib.metadata import version
import json
from pathlib import Path
import re
from unittest.mock import patch

TZ = timezone(timedelta(hours=8))
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]/'daily_snapshots'


def _now():
    return datetime.now(TZ)


def _write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def _symbol(value):
    value = value.upper().strip()
    if re.fullmatch(r'(SH|SZ)\d{6}', value):
        return value
    if re.fullmatch(r'\d{6}\.(SH|SZ)', value):
        return value[-2:]+value[:6]
    raise ValueError('Use explicit SH/SZ security, e.g. 510300.SH')


def _sdk(folder):
    # mootdx imports config at package import and otherwise creates ~/.mootdx.
    # Scope its SDK state to this capture, before any constructor can scan hosts.
    with patch.object(Path, 'home', return_value=folder):
        from mootdx import config
        from mootdx.consts import CONFIG, HQ_HOSTS
        from mootdx.quotes import Quotes
    seed = folder/'.mootdx/config.json'
    seed.parent.mkdir(parents=True, exist_ok=True)
    _write(seed, CONFIG)
    return config, Quotes, HQ_HOSTS, seed


def _quote_rows(raw, received):
    from tdxpy.helper import get_security_coefficient, get_security_type
    rows = []
    for item in raw:
        market, code = int(item['market']), item['code']
        symbol = ('SH' if market == 1 else 'SZ')+code
        try:
            security_type = get_security_type(market, code)
        except NotImplementedError:
            security_type = None
        rows.append(dict(symbol=symbol, last_price=item['price'], previous_close=item['last_close'],
            open=item['open'], high=item['high'], low=item['low'],
            bid_price1=item['bid1'], ask_price1=item['ask1'],
            volume_native=item['vol'], amount_native=item['amount'],
            source_clock_raw=item.get('servertime'), supplier_time=None, supplier_date=None,
            source_date_proven=False, received_at=received.isoformat(),
            quote_date_status='missing_source_date; do not fill from receipt date or another endpoint',
            post_close_observation=received.timetz().replace(tzinfo=None)>=time(15),
            auction_price_verified=False, decoder_security_type=security_type,
            decoder_price_coefficient=get_security_coefficient(market, code),
            price_coefficient_recognized=security_type is not None,
            price_decode_empirically_verified=False,
            quantity_units='native SDK values, sample comparison required'))
    return rows


def _bar_rows(raw, symbol, received):
    rows = []
    for item in raw:
        stamp = datetime.strptime(item['datetime'], '%Y-%m-%d %H:%M').replace(tzinfo=TZ)
        rows.append(dict(symbol=symbol, supplier_time=stamp.isoformat(), received_at=received.isoformat(),
            **{k:item[k] for k in ('open', 'high', 'low', 'close')},
            volume_native=item['vol'], amount_native=item['amount'], interval_minutes=1,
            source_age_seconds=(received-stamp).total_seconds(),
            prior_source_day=stamp.date()<received.date(),
            post_close_observation=received.timetz().replace(tzinfo=None)>=time(15),
            adjustment='native bars; no mootdx adjust/qfq/hfq call',
            auction_price_verified=False))
    return rows


def capture(symbols=('510300.SH','600000.SH','000001.SZ'), count=300, servers=None, timeout=3):
    """One quote batch + native 1m bars; at most two official listed servers.

    No best-IP sweep, heartbeat, automatic retries, orders, or scheduling.
    """
    symbols = list(dict.fromkeys(_symbol(s) for s in symbols))
    if not symbols or not 1<=count<=800:
        raise ValueError('Explicit symbols and a native count from 1 to 800 required')
    if not 0<timeout<=15:
        raise ValueError('timeout must be within 0..15 seconds')
    now = _now()
    folder = ROOT/now.date().isoformat()/'mootdx'/now.strftime('%Y%m%dT%H%M%S%f%z')
    folder.mkdir(parents=True, exist_ok=False)
    manifest = dict(captured_at=now.isoformat(), symbols=symbols, package='mootdx',
        package_version=version('mootdx'), transport_version=version('tdxpy'), frequency=8,
        requested_bars=count, servers=[], entries=[], status='in_progress')
    config, Quotes, hosts, seed = _sdk(folder)
    from mootdx.utils import get_stock_market
    if any(get_stock_market(s[2:]) != (1 if s.startswith('SH') else 0) for s in symbols):
        raise ValueError('Explicit exchange conflicts with mootdx security-market mapping')
    selected = [tuple(s) for s in servers] if servers is not None else [tuple(hosts[0]),tuple(hosts[6])]
    if not 1<=len(selected)<=2 or any(s not in map(tuple, hosts) for s in selected):
        raise ValueError('Choose one or two entries from installed mootdx.consts.HQ_HOSTS')
    import tdxpy.base_socket_client as socket_module
    original_socket = socket_module.TrafficStatSocket
    original_conf, original_settings = config.CONF, deepcopy(config.settings)
    active = dict(job='connect', server=None)
    wire, connections, decoded, wire_errors = [], [], {}, []

    class RecordedSocket(original_socket):
        def connect(self, address):
            event = dict(server=list(address), requested_at=_now().isoformat())
            connections.append(event)
            try:
                result = super().connect(address)
            except Exception as exc:
                event.update(status='failed', error_type=type(exc).__name__, error=str(exc),
                             errno=getattr(exc,'errno',None), winerror=getattr(exc,'winerror',None))
                raise
            else:
                event['status'] = 'connected'
                return result
            finally:
                event['observed_at'] = _now().isoformat()

        def recv(self, size, flags=0):
            try:
                body = super().recv(size, flags)
            except Exception as exc:
                wire_errors.append(dict(operation='recv', requested_bytes=size,
                    error_type=type(exc).__name__, error=str(exc), observed_at=_now().isoformat(), **active))
                raise
            name = f'wire-{len(wire):03d}.bin'
            (folder/name).write_bytes(body)
            wire.append(dict(file=name, bytes=len(body), sha256=sha256(body).hexdigest(),
                             received_at=_now().isoformat(), **active))
            return body

    def job(client, kind, selected_symbols):
        key = f'{kind}-{len(manifest["entries"]):03d}'
        entry = dict(kind=kind, symbols=selected_symbols, requested_at=_now().isoformat())
        active['job'] = key
        manifest['entries'].append(entry)
        method = 'get_security_quotes' if kind=='quotes' else 'get_security_bars'
        underlying = getattr(client.client, method)

        def record(*args, **kwargs):
            raw = underlying(*args, **kwargs)
            received = _now()
            _write(folder/(key+'-sdk.json'), raw)
            decoded[key] = (raw or [], received)
            return raw

        try:
            with patch.object(client.client, method, record):
                frame = client.quotes([s[2:] for s in selected_symbols]) if kind=='quotes' else client.bars(
                    symbol=selected_symbols[0][2:], frequency=8, start=0, offset=count)
            raw, received = decoded[key]
            rows = _quote_rows(raw, received) if kind=='quotes' else _bar_rows(raw, selected_symbols[0], received)
            frame.to_json(folder/(key+'-mootdx.json'), orient='records', force_ascii=False)
            _write(folder/(key+'.json'), rows)
            entry.update(status='available_sample' if rows else 'empty_unverified', rows=len(rows),
                available_at=received.isoformat(), data_file=key+'.json', sdk_file=key+'-sdk.json',
                data_sha256=sha256((folder/(key+'.json')).read_bytes()).hexdigest())
            if kind=='quotes':
                returned = {r['symbol'] for r in rows}
                entry['missing_symbols'] = sorted(set(selected_symbols)-returned)
                entry['unexpected_symbols'] = sorted(returned-set(selected_symbols))
                if rows and (entry['missing_symbols'] or entry['unexpected_symbols']):
                    entry['status'] = 'partial_sample'
            if kind=='minutes' and rows:
                entry.update(interval_minutes=1, earliest=min(r['supplier_time'] for r in rows),
                             latest=max(r['supplier_time'] for r in rows))
        except Exception as exc:
            entry.update(status='failed', error_type=type(exc).__name__, error=str(exc),
                         available_at=_now().isoformat())
            raise

    try:
        config.CONF = str(seed)
        socket_module.TrafficStatSocket = RecordedSocket
        client = None
        for name, ip, port in selected:
            active.update(job='connect', server=[ip,port])
            attempt = dict(name=name, ip=ip, port=port, requested_at=_now().isoformat())
            manifest['servers'].append(attempt)
            try:
                client = Quotes.factory(market='std', server=(ip,port), bestip=False, timeout=timeout,
                                        heartbeat=False, auto_retry=False, raise_exception=False)
                if client.client.closed:
                    client.close()
                    client = None
                    raise ConnectionError('SDK reported an unconnected socket; see original connect event')
                client.client.raise_exception = True
                attempt['status'] = 'connected'
                break
            except Exception as exc:
                attempt.update(status='failed', error_type=type(exc).__name__, error=str(exc))
                attempt['failure_stage'] = 'protocol_setup' if connections and connections[-1]['status']=='connected' else 'tcp_connect'
            finally:
                attempt['available_at'] = _now().isoformat()
        if client is None:
            manifest['status'] = 'connection_failed'
        else:
            try:
                job(client, 'quotes', symbols)
                for symbol in symbols:
                    job(client, 'minutes', [symbol])
                manifest['status'] = ('available_samples' if all(e['status']=='available_sample' for e in manifest['entries'])
                                      else 'partial_or_empty')
            except Exception:
                manifest['status'] = 'partial_or_failed'
            finally:
                client.client.raise_exception = False
                client.close()
    finally:
        socket_module.TrafficStatSocket = original_socket
        config.CONF, config.settings = original_conf, original_settings
        manifest.update(available_at=_now().isoformat(), wire=wire, wire_errors=wire_errors, connections=connections,
                        live_session_validated=False, auction_price_verified=False)
        _write(folder/'manifest.json',manifest)
    return dict(path=str(folder/'manifest.json'), status=manifest['status'],
                servers=manifest['servers'], entries=manifest['entries'])


def read(day, kind, as_of, symbol=None):
    """Latest actually received archive, including connection failure; no network."""
    cutoff = datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None:
        raise ValueError('as_of requires timezone')
    if kind not in ('quotes', 'minutes'):
        raise ValueError('kind must be quotes or minutes')
    if symbol:
        symbol = _symbol(symbol)
    packets = []
    for path in (ROOT/day/'mootdx').glob('*/manifest.json'):
        manifest = json.loads(path.read_text('utf8'))
        if datetime.fromisoformat(manifest['available_at'])>cutoff:
            continue
        for entry in manifest['entries']:
            if entry['kind']!=kind or (symbol and symbol not in entry['symbols']):
                continue
            rows = json.loads((path.parent/entry['data_file']).read_text('utf8')) if entry.get('data_file') else []
            if symbol:
                rows = [r for r in rows if r['symbol']==symbol]
            packets.append(dict(status=entry['status'], available_at=entry['available_at'],
                                source_path=str(path), metadata=entry, rows=rows))
        if manifest['status']=='connection_failed' and (not symbol or symbol in manifest['symbols']):
            packets.append(dict(status='connection_failed', available_at=manifest['available_at'],
                                source_path=str(path), metadata=manifest, rows=[]))
    return max(packets,key=lambda p:p['available_at']) if packets else None


def public_backup(day, symbol, as_of):
    """Read the already existing Sina/Tencent receipts; never freshen old samples."""
    from ..live_market import read as public_read
    return dict(sina_quote=public_read(day,'quotes',as_of,provider='sina',symbol=symbol),
                tencent_quote=public_read(day,'quotes',as_of,provider='tencent',symbol=symbol),
                sina_minutes=public_read(day,'minutes',as_of,provider='sina',symbol=symbol,interval=1))


if __name__=='__main__':
    result = capture()
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result['status']=='available_samples' else 1)
