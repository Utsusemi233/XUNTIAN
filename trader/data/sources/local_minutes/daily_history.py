"""Read mature local daily prices, keeping stock, ETF and index sources distinct."""
from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from hashlib import sha256
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .catalog import TZ
from .forecast_paths import WORK,BRAIN,ETF,OUT
from .adapter import symbol_id

BUNDLE=WORK/'handoff/claude/daily_ohlc.npz'
FORWARD=WORK/'private/research/market-patterns-20261105/forward/observations'
BOARD_HISTORY=BRAIN/'data/concepts/history.parquet'
ETF_BARS=WORK/'tournament/midline19/bars.parquet'
ETF_LIMITS=WORK/'tournament/midline19/etf_daily.parquet'
EXTRA_INDICES=WORK/'private/research/jj-skill-building/20261031_全群盘面与模式转变/market/mx_indices'
SHANGHAI_INDEX_SUPPLEMENT=WORK/'trader/data/sources/local_minutes/index_supplement/SH000001_20260903_20260916/daily.csv'
SHANGHAI_INDEX_SUPPLEMENTS=(SHANGHAI_INDEX_SUPPLEMENT,
    WORK/'trader/data/sources/local_minutes/index_supplement/SH000001_20260917/daily.csv')
FOLLOWUP_GAP_ROWS=OUT.parent/'followups/data-gaps/20261107_j_new_paths/daily.csv'


def number(value):
    try:
        value=float(value)
        return value if np.isfinite(value) else None
    except (ValueError,TypeError):return None


def signature(paths):
    """mtime is only a cache invalidation signal, never a publication clock."""
    return sha256(json.dumps([(str(p),p.stat().st_size,p.stat().st_mtime_ns) if p.exists() else (str(p),None,None)
        for p in paths],ensure_ascii=False).encode()).hexdigest()


class DailyHistory:
    def __init__(self):
        self.bundle=np.load(BUNDLE,allow_pickle=False)
        self.days=[str(x) for x in self.bundle['days']]
        self.symbols={str(s):i for i,s in enumerate(self.bundle['symbols'])}
        self.dates={d:i for i,d in enumerate(self.days)}
        provider=Path(json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'))['provider'])
        self.calendar_file=provider/'calendars/day_future.txt'
        self.calendar=sorted(set(self.calendar_file.read_text('utf-8-sig').splitlines())|set(self.days))
        self.arrays={};self.forward={}
        for p in sorted(FORWARD.glob('*.json.gz')):
            with gzip.open(p,'rt',encoding='utf8') as f:raw=json.load(f)
            day=raw.get('day');observed=raw.get('observed_at')
            if not day or not observed or not raw.get('session'):continue
            if pd.Timestamp(observed)<pd.Timestamp(day+'T15:00:00+08:00'):continue
            if day not in self.forward or observed>self.forward[day][1]['observed_at']:self.forward[day]=(p,raw)
        self.boards=pd.read_parquet(BOARD_HISTORY)
        self.boards['date']=self.boards.date.astype(str)
        self.board_names={code:sorted(set(g['name'].dropna())) for code,g in self.boards.groupby('code')}
        self.etf=pd.read_parquet(ETF_BARS)
        self.etf_limits=pd.read_parquet(ETF_LIMITS)
        self.indices=json.loads((BRAIN/'data/index_daily.json').read_text('utf8'))
        self.index_rows={(r['symbol'],r['session']):r for r in self.indices}
        self.supplement_index_rows={}
        for path in SHANGHAI_INDEX_SUPPLEMENTS:
            if not path.exists():continue
            supplement=pd.read_csv(path,dtype=str,encoding='utf-8-sig')
            for row in supplement.to_dict('records'):
                key=(row['symbol'],row['day'])
                if key[0]!='SH000001' or key in self.supplement_index_rows:raise ValueError('ambiguous Shanghai index supplement')
                self.supplement_index_rows[key]=(path,row)
        self.extra_index_rows={};extra_paths=sorted(EXTRA_INDICES.glob('*_raw.json'))
        for path in extra_paths:
            doc=json.loads(path.read_text('utf-8-sig'))
            if not doc.get('success'):continue
            tables=doc.get('data',{}).get('data',{}).get('searchDataResultDTO',{}).get('dataTableDTOList',[])
            for table in tables:
                if '指数' not in table.get('entityName',''):continue
                code=symbol_id(table['code']);columns={name:key for key,name in table.get('nameMap',{}).items()}
                raw=table.get('rawTable',{})
                if not all(name in columns for name in ('开盘价','最高价','最低价','收盘价')):continue
                for i,day in enumerate(raw.get('headName',[])):
                    row={field:raw[columns[name]][i] for field,name in [('open','开盘价'),('high','最高价'),('low','最低价'),('close','收盘价')]}
                    self.extra_index_rows[(code,day)]=(path,row)
        self.etf_symbols={str(r).split('.')[1]+str(r).split('.')[0] for r in pd.read_parquet(ETF)['ts_code']}
        self.gap_rows={}
        if FOLLOWUP_GAP_ROWS.exists():
            frame=pd.read_csv(FOLLOWUP_GAP_ROWS,dtype=str,encoding='utf-8-sig').astype(object).where(lambda f:pd.notna(f),None)
            for row in frame.to_dict('records'):
                key=(row['symbol'],row['day'])
                if key in self.gap_rows:raise ValueError('Duplicate explicit followup price key')
                self.gap_rows[key]=row
                if row['kind']=='etf':self.etf_symbols.add(row['symbol'])
        self.files=[BUNDLE,self.calendar_file,BOARD_HISTORY,ETF_BARS,ETF_LIMITS,BRAIN/'data/index_daily.json',OUT/'coverage.jsonl',
            BRAIN/'data/concepts/j_aliases.json',BRAIN/'data/concepts/boards.parquet',ETF,*SHANGHAI_INDEX_SUPPLEMENTS,*extra_paths,*[p for p,_ in self.forward.values()]]
        self.version=signature(self.files)

    def key_version(self,keys):
        # An explicit gap fill must not invalidate every already-known price.
        rows=[self.gap_rows[k] for k in sorted(set(keys)) if k in self.gap_rows]
        return sha256(json.dumps(dict(base=self.version,rows=rows),sort_keys=True).encode()).hexdigest() if rows else self.version

    def close(self):self.bundle.close()

    def field(self,name):
        if name not in self.arrays:self.arrays[name]=self.bundle[name]
        return self.arrays[name]

    def kind(self,symbol):
        if symbol.startswith('BK'):return 'board_index'
        if symbol in self.etf_symbols:return 'etf'
        if symbol.startswith('SH000') or symbol.startswith('SZ399'):return 'index'
        return 'stock'

    def _result(self,symbol,day,values,path,kind,*,received=None,basis='unadjusted_yuan',limit_basis=None):
        vals={k:number(values.get(k)) for k in ('open','high','low','close','upper','volume')}
        valid=all(vals[k] is not None and vals[k]>0 for k in ('open','high','low','close'))
        valid=valid and vals['low']<=min(vals['open'],vals['close'])+.0001 and vals['high']>=max(vals['open'],vals['close'])-.0001
        upper=vals['upper'];activity=vals['volume'] is None or vals['volume']>0
        tick=number(values.get('tick'))
        tolerance=tick/2+.000001 if tick is not None and tick>0 else .0051 if kind=='stock' else .000001
        limits_applicable=kind in ('stock','etf')
        limit_known=limits_applicable and upper is not None and upper>0 and valid
        closed=bool(activity and abs(vals['close']-upper)<=tolerance) if limit_known else None
        touched=bool(activity and vals['high']>=upper-tolerance) if limit_known else None
        source=dict(path=str(path),native_interval='1d',price_basis=basis,
            upstream_received_at=received,historical_first_publication_proven=False,
            row_sha256=sha256(json.dumps(dict(symbol=symbol,day=day,values=vals),sort_keys=True).encode()).hexdigest())
        return dict(symbol=symbol,day=day,kind=kind,status='available' if valid else 'invalid_or_missing_daily_price',
            **{k:v for k,v in vals.items() if k!='volume'},volume_native=vals['volume'],closed_at_limit_up=closed,touched_limit_up=touched,
            limit_status='known_reference' if limit_known else 'not_applicable_to_index' if not limits_applicable else 'limit_price_unavailable',
            limit_reference=limit_basis,source=source)

    @lru_cache(maxsize=10000)
    def bar(self,symbol,day):
        row=self.gap_rows.get((symbol,day))
        if row and row['status']!='available':
            return dict(symbol=symbol,day=day,kind=row['kind'],status=row['status'],
                open=None,high=None,low=None,close=None,upper=None,volume_native=None,
                closed_at_limit_up=None,touched_limit_up=None,limit_status='no_applicable_traded_price',
                reason=row.get('reason'),listing_date=row.get('listing_date'),
                source=dict(path=row['source_file'],receipt_path=row.get('receipt_path'),
                    upstream_received_at=row.get('upstream_received_at'),available_at=row['available_at'],
                    historical_first_publication_proven=False,native_interval='1d'))
        result=self._base_bar(symbol,day)
        if result['status']=='available' or not row:return result
        result=self._result(symbol,day,row,row['source_file'],row['kind'],
            received=row.get('upstream_received_at'),basis=row['price_basis'])
        result['source'].update(available_at=row['available_at'],receipt_path=row.get('receipt_path'),
            source_name=row['source_name'],supplement_file=str(FOLLOWUP_GAP_ROWS))
        return result

    def _base_bar(self,symbol,day):
        kind=self.kind(symbol)
        if kind=='board_index':
            f=self.boards.loc[self.boards.code.eq(symbol)&self.boards.date.eq(day)]
            if len(f):
                r=f.iloc[-1].to_dict();r['volume']=r.get('成交量')
                return self._result(symbol,day,r,BOARD_HISTORY,kind,basis='native_board_index_points')
        elif kind in ('etf','index'):
            f=self.etf.loc[self.etf.symbol.eq(symbol)&self.etf.day.eq(day)]
            if len(f):
                r=f.iloc[-1].to_dict();limit=self.etf_limits.loc[self.etf_limits.symbol.eq(symbol)&self.etf_limits.day.eq(day)]
                if len(limit):r.update(upper=limit.iloc[-1].get('upper'),tick=limit.iloc[-1].get('tick'))
                return self._result(symbol,day,r,ETF_BARS,kind,received=r.get('observed_at'),
                    basis='unadjusted_yuan' if kind=='etf' else 'native_index_points',
                    limit_basis='existing etf_daily upper; no rule inferred' if len(limit) else None)
            r=self.index_rows.get((symbol,day))
            if r:return self._result(symbol,day,r,BRAIN/'data/index_daily.json',kind,basis='native_index_points')
            extra=self.extra_index_rows.get((symbol,day))
            if extra:return self._result(symbol,day,extra[1],extra[0],kind,basis='native_index_points_MX_archived_rawTable')
            supplement=self.supplement_index_rows.get((symbol,day)) if kind=='index' else None
            if supplement:
                path,row=supplement
                result=self._result(symbol,day,row,path,kind,
                    received=row['upstream_received_at'],basis='native_index_points')
                result['source'].update(available_at=row['available_at'],source_name=row['source_name'],
                    source_path=row['source_path'],receipt_path=row['receipt_path'])
                return result
        else:
            if day in self.forward:
                p,batch=self.forward[day];r=batch.get('quotes',{}).get(symbol)
                if r:
                    source_time=str(r.get('source_time') or '')
                    if source_time[:8]!=day.replace('-',''):
                        return dict(symbol=symbol,day=day,kind=kind,status='stale_source_day',source=dict(path=str(p),upstream_received_at=batch['observed_at'],source_time=source_time))
                    return self._result(symbol,day,r,p,kind,received=batch['observed_at'],limit_basis='same-day archived quote upper')
            if symbol in self.symbols and day in self.dates:
                t,c=self.dates[day],self.symbols[symbol];factor=number(self.field('factor')[t,c])
                if factor is not None and factor>0:
                    r={k:number(self.field(k)[t,c]) for k in ('open','high','low','close','volume')}
                    r={k:(v/factor if v is not None and k!='volume' else v) for k,v in r.items()}
                    r['upper']=number(self.field('upper_yuan')[t,c])
                    return self._result(symbol,day,r,BUNDLE,kind,limit_basis='existing historical limit reference upper_yuan; missing rules remain unknown')
        return dict(symbol=symbol,day=day,kind=kind,status='local_daily_gap',source=None)
