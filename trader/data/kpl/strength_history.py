"""Archive and read native, paginated KPL board strength history."""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path

from . import collector, market_features as market


def _known_page(day, board, offset, size, cutoff):
    params = dict(market.SPECS['sector_strength_native']['params'],
                  StockID=board, Index=str(offset), st=str(size))
    candidates = [p for p in market._read_features(day, 'sector_strength_native', cutoff)
                  if p['metadata'].get('parameters') == params]
    usable = [p for p in candidates if p['status'] in ('ok_sample','empty_unverified')
              and str(p['metadata'].get('errcode')) == '0']
    return max(usable or candidates, key=lambda p:datetime.fromisoformat(p['available_at'])) if candidates else None


class PageIndex:
    """Reuse today's pages and remember earlier failures with identical parameters."""
    def __init__(self, day):
        self.day = day
        self.pages = {}
        self.failures = {}
        cutoff = datetime.now(market.TZ)
        for folder in sorted(market.ROOT.iterdir()):
            if not folder.is_dir() or folder.name > day:
                continue
            try:
                date.fromisoformat(folder.name)
            except ValueError:
                continue
            for packet in market._read_features(folder.name, 'sector_strength_native', cutoff):
                self._add(packet)

    @staticmethod
    def key(parameters):
        return tuple(sorted(parameters.items()))

    def _add(self, packet):
        key = self.key(packet['metadata']['parameters'])
        if packet['day'] == self.day:
            old = self.pages.get(key)
            usable = packet['status'] in ('ok_sample', 'empty_unverified')
            if old is None or (usable and old['status'] not in ('ok_sample', 'empty_unverified')) or (
                    usable == (old['status'] in ('ok_sample', 'empty_unverified'))
                    and packet['available_at'] > old['available_at']):
                self.pages[key] = packet
        if packet['status'] not in ('ok_sample', 'empty_unverified'):
            self.failures[key] = packet

    def get(self, parameters):
        key = self.key(parameters)
        return self.pages.get(key) or self.failures.get(key)

    def add_run(self, run):
        path = Path(run) / 'manifest.json'
        manifest = json.loads(path.read_text(encoding='utf8'))
        for entry in manifest['entries']:
            if entry['kind'] != 'sector_strength_native':
                continue
            raw = path.parent / entry['raw_file'] if entry.get('raw_file') else None
            self._add(dict(day=manifest['requested_day'], kind=entry['kind'],
                           available_at=entry['observed_at'], status=entry['status'],
                           metadata=entry, data=json.loads(raw.read_text(encoding='utf8')) if raw else None,
                           source_path=str(path)))


def capture_history(day, board, page_size=600, max_pages=20, *, selection_day=None, page_index=None):
    """Reuse observed pages and request only absent pages from the same live day."""
    date.fromisoformat(day)
    if day != datetime.now(market.TZ).date().isoformat():
        raise ValueError('history capture requires the actual current day')
    if not (len(board)==6 and board.isascii() and board.isdigit()):
        raise ValueError('board must be an observed six-digit identifier')
    if page_size <= 0 or page_size > 600 or max_pages <= 0:
        raise ValueError('invalid page size or limit')
    selection_day = selection_day or day
    date.fromisoformat(selection_day)
    if selection_day > day:
        raise ValueError('selection day is after capture day')
    sector = collector.read_sectors(selection_day, datetime.now(market.TZ).isoformat())
    choices = {str(r['code']):r for r in sector['rows']} if sector else {}
    if board not in choices:
        raise ValueError('board was not present in the archived selected-board ranking')
    pages, points, seen = [], [], set()
    end_observed = False
    failure = None
    offset = 0
    for _ in range(max_pages):
        params = dict(market.SPECS['sector_strength_native']['params'],
                      StockID=board, Index=str(offset), st=str(page_size))
        packet = page_index.get(params) if page_index else _known_page(day,board,offset,page_size,datetime.now(market.TZ).isoformat())
        if packet is None:
            run = market.capture(day,['sector_strength_native'],overrides={
                'sector_strength_native':{'StockID':board,'Index':str(offset),'st':str(page_size)}})
            if page_index:
                page_index.add_run(run['run'])
                packet = page_index.get(params)
            else:
                packet = _known_page(day,board,offset,page_size,datetime.now(market.TZ).isoformat())
        if not packet or packet['status'] not in ('ok_sample','empty_unverified'):
            failure = {'offset':offset,'status':packet['status'] if packet else 'missing_capture'}
            break
        data = packet['data'] or {}
        values = data.get('Info')
        if not isinstance(values,list):
            failure = {'offset':offset,'status':'unexpected_schema'}
            break
        pages.append({'offset':offset,'count':len(values),'observed_at':packet['available_at'],
                      'manifest_path':packet['source_path'], 'raw_file':packet['metadata'].get('raw_file'),
                      'sha256':packet['metadata'].get('sha256'), 'state_raw':data.get('State')})
        if not values:
            end_observed = True
            break
        for item in values:
            try:
                d, value = item.split(',',1)
                date.fromisoformat(d)
                if d > day:
                    raise ValueError('point is after capture day')
                if not Decimal(value).is_finite():
                    raise ValueError('nonfinite value')
            except (AttributeError, ValueError, InvalidOperation):
                failure = {'offset':offset,'status':'invalid_point'}
                break
            if d in seen:
                failure = {'offset':offset,'status':'overlapping_dates'}
                break
            seen.add(d)
            points.append({'date':d,'value_raw':value})
        if failure:
            break
        offset += len(values)
    points.sort(key=lambda p:p['date'])
    now = datetime.now(market.TZ)
    folder = market.ROOT/day/'kpl_strength_history'/now.strftime('%Y%m%dT%H%M%S%f%z')
    folder.mkdir(parents=True,exist_ok=False)
    csv_path = folder/'strength.csv'
    with csv_path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=['date','value_raw']);writer.writeheader();writer.writerows(points)
    available = datetime.now(market.TZ)+timedelta(seconds=10)
    nonzero = [p['date'] for p in points if Decimal(p['value_raw']) != 0]
    result={'day':day,'board':board,'board_name':choices[board]['name'], 'board_selection_day':selection_day,
            'board_selection_source':sector['source_path'],'board_selection_observed_at':sector['available_at'],
            'captured_at':now.isoformat(),'available_at':available.isoformat(),
            'status':('boundary_observed' if points else 'empty_unverified') if end_observed and not failure else 'partial',
            'rows':len(points),'earliest':points[0]['date'] if points else None,
            'latest':points[-1]['date'] if points else None,
            'first_nonzero':min(nonzero) if nonzero else None,
            'zero_count':len(points)-len(nonzero),'pages':pages,'failure':failure,
            'source_file':str(csv_path),'sha256':sha256(csv_path.read_bytes()).hexdigest(),
            'scope':'同一板块原生强度逐日原值；最早日期只适用于该板块和本次取得的页，零值含义未核实。历史日期不代表当时已取得。'}
    (folder/'manifest.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    if datetime.now(market.TZ)>=available:
        raise RuntimeError('history assembly exceeded its availability bound')
    return result


def read_history(day, board, as_of, start=None, end=None):
    cutoff=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None or cutoff.utcoffset() is None:
        raise ValueError('as_of requires timezone')
    for x in (day,start,end):
        if x:date.fromisoformat(x)
    if start and end and start>end:
        raise ValueError('start exceeds end')
    if day > cutoff.astimezone(market.TZ).date().isoformat():
        return None
    effective_end = min(day,end) if end else day
    candidates=[]
    for path in (market.ROOT/day/'kpl_strength_history').glob('*/manifest.json'):
        packet=json.loads(path.read_text(encoding='utf8'))
        if packet.get('board')==board and datetime.fromisoformat(packet['available_at'])<=cutoff:
            candidates.append((datetime.fromisoformat(packet['available_at']),packet))
    if not candidates:
        return None
    packet=max(candidates,key=lambda x:x[0])[1]
    with Path(packet['source_file']).open(encoding='utf-8-sig',newline='') as stream:
        rows=[r for r in csv.DictReader(stream) if (not start or r['date']>=start) and r['date']<=effective_end]
    return {'manifest':packet,'rows':rows}


if __name__=='__main__':
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('capture');p.add_argument('--day',required=True);p.add_argument('--board',required=True)
    r=sub.add_parser('read');r.add_argument('--day',required=True);r.add_argument('--board',required=True);r.add_argument('--as-of',required=True);r.add_argument('--start');r.add_argument('--end')
    args=parser.parse_args()
    out=capture_history(args.day,args.board) if args.command=='capture' else read_history(args.day,args.board,args.as_of,args.start,args.end)
    if args.command=='read' and out:
        out={'manifest':out['manifest'],'rows_returned':len(out['rows'])}
    print(json.dumps(out,ensure_ascii=False))
