"""Owner-authorised reseller, using the pinned official PyPI Tushare library."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
import importlib.metadata
import json
import os
import re
import time
import winreg

import pandas as pd
import tushare as ts

HERE = Path(__file__).resolve().parent
DATA = HERE.parent.parent
HISTORY = DATA / 'history/tushare_channel'
VALIDATION = HERE / 'validation'
TZ = timezone(timedelta(hours=8))
ENDPOINT = 'https://datahubco.com/api/tushare'
SDK_SOURCE = 'https://pypi.org/project/tushare/1.4.29/'


def setting(name):
    value = os.environ.get(name)
    if not value:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment') as key:
                value = winreg.QueryValueEx(key, name)[0]
        except FileNotFoundError:
            value = None
    return value


def dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')
    temp.replace(path)


class Channel:
    def __init__(self, interval=.35):
        self._secret = setting('TUSHARE_TOKEN')
        if not self._secret:
            raise ValueError('TUSHARE_TOKEN is absent in process and user environment')
        endpoint = setting('TUSHARE_API_URL') or ENDPOINT
        if endpoint != ENDPOINT:
            raise ValueError('Configured endpoint does not match the authorised channel')
        self._api = ts.pro_api(self._secret, timeout=25)
        self._api._DataApi__http_url = ENDPOINT
        self.interval = interval
        self.last_call = 0.

    def clean_error(self, error):
        message = str(error).replace(self._secret, '[REDACTED]')
        message = re.sub(r'[;；]?\s*技术支持.*$', '', message)
        message = re.sub(r'(?i)((?:token|authorization|api[_-]?key|secret)[\s\"\x27:=]+)[^\s,}\"\x27]+', r'\1[REDACTED]', message)
        message = re.sub(r'[A-Za-z0-9_\-]{28,}', '[REDACTED]', message)
        return dict(error_type=type(error).__name__, message=message[:500])

    def fetch(self, api, label, *, folder=VALIDATION, fields='', reuse_empty=True, **params):
        """Cache returned data and public filters; never persist auth or request body."""
        folder = Path(folder)
        meta_path = folder / (label + '.meta.json')
        data_path = folder / (label + '.parquet')
        if meta_path.exists():
            meta = json.loads(meta_path.read_text('utf8'))
            if meta.get('status') in (('ok', 'empty') if reuse_empty else ('ok',)) and data_path.exists():
                return pd.read_parquet(data_path), meta
        # Earlier successful probes may have another label. Reuse their exact
        # public selection, including offset/limit, instead of sending it again.
        search_dirs = {VALIDATION, folder}
        for search in search_dirs:
            for candidate in search.rglob('*.meta.json') if search.exists() else []:
                cached = json.loads(candidate.read_text('utf8'))
                saved = candidate.with_name(candidate.name.replace('.meta.json', '.parquet'))
                if (cached.get('api') == api and cached.get('selection') == params and
                    cached.get('status') in (('ok', 'empty') if reuse_empty else ('ok',)) and saved.exists() and
                    cached.get('requested_fields', '') == fields):
                    return pd.read_parquet(saved), dict(cached, reused_from=str(saved))
        wait = self.interval - (time.monotonic() - self.last_call)
        if wait > 0:
            time.sleep(wait)
        meta = dict(api=api, selection=params, observed_at=datetime.now(TZ).isoformat(),
                    source='owner_authorised_tushare_reseller', endpoint=ENDPOINT,
                    sdk_version=importlib.metadata.version('tushare'), sdk_source=SDK_SOURCE, requested_fields=fields)
        try:
            self.last_call = time.monotonic()
            frame = self._api.query(api, fields=fields, **params)
            if len(frame) and 'trade_date' in params and 'trade_date' in frame:
                if not frame.trade_date.astype(str).eq(str(params['trade_date'])).all():
                    raise ValueError('Returned trade_date differs from the requested date; data rejected')
            # A malformed response must not turn an echoed credential into a data file.
            encoded = frame.to_json(orient='split', force_ascii=False, date_format='iso')
            if self._secret in encoded:
                raise ValueError('Response contained authentication material; output discarded')
            folder.mkdir(parents=True, exist_ok=True)
            frame.to_parquet(data_path, index=False)
            (folder / (label + '.json')).write_text(encoded, encoding='utf8')
            meta.update(status='empty' if frame.empty else 'ok', rows=len(frame), fields=frame.columns.tolist())
            dump(meta_path, meta)
            return frame, meta
        except Exception as error:
            meta.update(status='error', **self.clean_error(error))
            dump(meta_path, meta)
            return None, meta

    def paged(self, api, label, *, folder=VALIDATION, page_size=2000, **params):
        """Offset paging is verified against unique returned rows, not a row cap guess."""
        folder = Path(folder)
        frames = []
        fingerprints = set()
        for offset in range(0, 100000, page_size):
            frame, meta = self.fetch(api, label + f'-page-{offset}', folder=folder / 'pages',
                                     limit=page_size, offset=offset, **params)
            if frame is None:
                result = dict(api=api, status='incomplete', failed_offset=offset, **self.clean_error(Exception(meta.get('message', 'page unavailable'))))
                dump(folder / (label + '.meta.json'), result)
                return None, result
            fingerprint = sha256(frame.to_json(orient='split', index=False).encode()).hexdigest()
            if len(frame) and fingerprint in fingerprints:
                result = dict(api=api, status='incomplete', message='offset was ignored; repeated page')
                dump(folder / (label + '.meta.json'), result)
                return None, result
            fingerprints.add(fingerprint)
            frames.append(frame)
            if len(frame) < page_size:
                combined = pd.concat(frames, ignore_index=True)
                if combined.duplicated().any():
                    result = dict(api=api, status='incomplete', message='overlapping pagination rows')
                    dump(folder / (label + '.meta.json'), result)
                    return None, result
                result = dict(api=api, status='empty' if combined.empty else 'ok', rows=len(combined),
                              page_size=page_size, pages=len(frames), observed_at=datetime.now(TZ).isoformat(),
                              completion='last_page_shorter_than_verified_requested_page_size', selection=params)
                combined.to_parquet(folder / (label + '.parquet'), index=False)
                dump(folder / (label + '.meta.json'), result)
                return combined, result
        raise ValueError('Pagination did not terminate; collection not complete')


def brief(meta):
    return {k: meta[k] for k in ['api', 'status', 'rows', 'fields', 'error_type', 'message'] if k in meta}
