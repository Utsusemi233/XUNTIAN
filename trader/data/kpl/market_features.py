"""Seven Owner-authorised KPL market features; credentials remain in login.py."""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
if __package__:
    from .login import authorized_post
    from . import collector as _collector
else:
    sys.path.insert(0, str(HERE))
    from login import authorized_post
    import collector as _collector

TZ = timezone(timedelta(hours=8))
ROOT = HERE.parent / 'daily_snapshots'
LIVE = 'https://apphwhq.longhuvip.com/w1/api/index.php'
HISTORY = 'https://apphis.longhuvip.com/w1/api/index.php'
COMMON = dict(PhoneOSNew='1', VerSion='6.2.20.2', apiv='w47', Red='0')
ZEN = 'https://github.com/zensu357/KPL-post/blob/main/开盘啦API接口文档.md'
LOWELL = 'https://github.com/LowellLee/kpl/blob/master/KPL接口.md'
LEGACY_LIVE = 'https://apphwshhq.longhuvip.com/w1/api/index.php'
NATIVE_LIVE = 'https://apphq.longhuvip.com/w1/api/index.php'
NATIVE_COMMON = dict(PhoneOSNew='1',VerSion='6.3.20.2',apiv='w48')
APK_SOURCE = 'E:/Xuntian-Compute/kpl-source-20261106/market-business-src/sources/'

SPECS = {
    'sector_auction': dict(name='板块竞价', url=LIVE, params=dict(a='GetBKJJ_W36',c='StockBidYiDong',PhoneOSNew='1',VerSion='5.20.0.8',apiv='w41'),
                           rows=['List1','List2','List3'], source=LOWELL, history=False),
    'morning_auction': dict(name='早盘竞价', url=LIVE, params=dict(a='MorningBiddingList',c='HomeDingPan',PhoneOSNew='1',VerSion='5.20.0.2',apiv='w41',Order='1',st='5',Index='0',PidType='0',Type='4'),
                            rows=['info'],source=LOWELL,history=False),
    'auction_changes_pc': dict(name='官网竞价异动',url='https://pchq.kaipanla.com/w1/api/index.php',params=dict(c='PCArrangeData',a='GetBidYiDongW6'),
                              rows=['List'],source='https://www.kaipanla.com/js/part/stockpick.js',history=False),
    'sector_new_high': dict(name='板块百日新高数',url=LIVE,params=dict(COMMON,a='GroupCount_w28',c='StockNewHigh',Type='0_0_0_0_0'),
                           rows=['List'],source=ZEN+'#43-百日新高饼图',history=False),
    'new_high_trend': dict(name='百日新高趋势',url=HISTORY,params=dict(COMMON,a='GetDayNewHigh_W28',c='StockNewHigh',st='360',Index='0',GroupID='ALL',Type='0_0_0_0_0'),
                          rows=['x'],source=ZEN+'#46-百日新高新高趋势',history=False),
    'sector_auction_history': dict(name='历史板块竞价',url=HISTORY,params=dict(a='GetBKJJ_W36',c='StockBidYiDong',PhoneOSNew='1',VerSion='5.21.0.2',apiv='w42'),
                                  rows=['List1','List2','List3'],source='https://github.com/jinhao2003/kaipanla-crawler/blob/main/kaipanla_crawler.py',history=True,day_param='Day'),
    'morning_auction_history': dict(name='历史早盘竞价',url=HISTORY,params=dict(a='MorningBiddingList',c='HisHomeDingPan',PhoneOSNew='1',VerSion='5.20.0.2',apiv='w41',Order='1',st='5',Index='0',PidType='0',Type='4'),
                                   rows=['info'],source=LOWELL,history=True,day_param='Date'),
    'auction_changes_history_pc': dict(name='官网历史竞价异动',url='https://pchis.kaipanla.com/w1/api/index.php',params=dict(c='PCArrangeData',a='GetBidYiDongW6'),
                                       rows=['List'],source='https://www.kaipanla.com/js/part/stockpick.js',history=True,day_param='Day'),
    'sector_auction_source_host': dict(name='板块竞价源码原主机样本',url=LEGACY_LIVE,params=dict(a='GetBKJJ_W36',c='StockBidYiDong',PhoneOSNew='1',VerSion='5.20.0.8',apiv='w41'),
                                      rows=['List1','List2','List3'],source=LOWELL,history=False),
    'morning_auction_source_host': dict(name='早盘竞价源码原主机样本',url=LEGACY_LIVE,params=dict(a='MorningBiddingList',c='HomeDingPan',PhoneOSNew='1',VerSion='5.20.0.2',apiv='w41',Order='1',st='5',Index='0',PidType='0',Type='4'),
                                       rows=['info'],source=LOWELL,history=False),
    'sector_new_high_source_host': dict(name='板块百日新高源码原主机样本',url=LEGACY_LIVE,params=dict(a='GroupCount_w28',c='StockNewHigh',PhoneOSNew='1',VerSion='5.20.0.8',apiv='w41',Type='0_0_0_0_0'),
                                       rows=['List'],source=LOWELL,history=False),
    'sector_strength_trend': dict(name='自建日级强度串接（非原生趋势）',url=None,params={},rows=['rows'],history=False,
                                  source='collector.read_sectors: complete RealRankingInfo snapshots',cached=True),
    'tail_chase': dict(name='尾盘抢筹',url=NATIVE_LIVE,params=dict(NATIVE_COMMON,c='StockBidYiDong',a='GetWPQC',Type='1',Order='1',Index='0',st='5'),
                      rows=['List'],history=False,source=APK_SOURCE+'defpackage/ox0.java:10933; FinalQuotaPresenter.U'),
    'tail_chase_history': dict(name='历史尾盘抢筹',url=HISTORY,params=dict(NATIVE_COMMON,c='StockBidYiDong',a='GetWPQC',Type='1',Order='1',Index='0',st='5'),
                              rows=['List'],history=True,day_param='Day',source=APK_SOURCE+'defpackage/ox0.java:10933; FinalQuotaPresenter.U'),
    'sector_overlay': dict(name='板块叠加',url=NATIVE_LIVE,params=dict(NATIVE_COMMON,c='ZhiShuRanking',a='PlateIntersection',Is_Main='0'),
                          rows=['StockID'],history=False,requires=['Plate'],source=APK_SOURCE+'defpackage/ox0.java:10268; PlateSuperposeActivity.Gb'),
    'sector_strength_native': dict(name='原生板块强度趋势',url=HISTORY,params=dict(NATIVE_COMMON,c='ZhiShuKLine',a='GetPlateStrength',Index='0',st='5'),
                                  rows=['Info'],history=False,requires=['StockID'],source=APK_SOURCE+'defpackage/ox0.java:G1; IndexQuotaKLinePresenter.R0; qg.P0'),
    'legacy_north_curve': dict(name='未采用的旧北向曲线候选',url=HISTORY,params=dict(NATIVE_COMMON,c='StockBidYiDong',a='SHGTKLineNewW24',Index='0',st='5'),
                             rows=['inflow'],history=False,requires=['StockID'],source=APK_SOURCE+'IndexQuotaKLineFragment.Rh gate41 -> IndexQuotaKLinePresenter.F0 -> ox0.i1 -> qg.z0'),
    'strong_bid_volume': dict(name='强势指标组的竞价成交量',url=HISTORY,params=dict(NATIVE_COMMON,c='StockLineData',a='GetBidVolKLine',Type='d',Index='0',st='5'),
                              rows=['Vol'],history=False,requires=['StockID'],source=APK_SOURCE+'PagerQuotationKLineFragment q1={8,1},Xj -> QuotationChartPresenter.p0 -> DataRepository.h0 -> px0.P -> j00.b0 -> sa.m'),
}
SPECS['strong_indicator']=dict(SPECS['strong_bid_volume'])
DAILY_KINDS=('sector_auction','morning_auction','strong_indicator','tail_chase',
             'sector_overlay','sector_strength_native','sector_new_high')
DAY_BOUND_KINDS={'sector_auction','morning_auction','tail_chase','sector_new_high',
                 'sector_auction_history','morning_auction_history','tail_chase_history'}
READ_ALIASES={'sector_auction':('sector_auction','sector_auction_history'),
              'morning_auction':('morning_auction','morning_auction_history'),
              'tail_chase':('tail_chase','tail_chase_history'),
              'strong_indicator':('strong_indicator','strong_bid_volume')}


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf8')


def _has_auth_keys(value):
    if isinstance(value,dict):
        return any(str(k).lower() in ('token','userid','access_token','authorization') or _has_auth_keys(v) for k,v in value.items())
    return isinstance(value,list) and any(_has_auth_keys(v) for v in value)


def _day(value):
    if isinstance(value,list):
        return [_day(v) for v in value]
    s=str(value)
    if len(s)==8 and s.isdigit():return s[:4]+'-'+s[4:6]+'-'+s[6:]
    return s if len(s)==10 and s[4]=='-' and s[7]=='-' else None


def classify(data, spec):
    counts={key:len(data[key]) for key in spec['rows'] if isinstance(data.get(key),list)}
    code=str(data.get('errcode','missing'))
    message=str(data.get('errmsg',data.get('msg','')))
    if code=='1001' or any(t in message.lower() for t in ['登录','login']):status='login_required'
    elif any(t in message.lower() for t in ['参数','parameter']):status='missing_or_invalid_parameters'
    elif code!='0':status='upstream_error'
    elif counts and sum(counts.values()):status='ok_sample'
    elif counts or any(isinstance(data.get(k),list) and not data[k] for k in ('list','List','PlateList')):status='empty_unverified'
    else:status='unexpected_schema'
    return dict(status=status,errcode=code,row_counts=counts,schema_match=bool(counts),message=message[:200])


def _strength_trend_sample(day):
    """Join existing native strength values; never substitute price or a new formula."""
    available_days=sorted(p.name for p in ROOT.iterdir() if p.is_dir() and p.name<=day)
    packets=[]
    for item_day in reversed(available_days):
        packet=_collector.read_sectors(item_day)
        if packet:
            packets.append(packet)
            if len(packets)==3:break
    if not packets:return dict(errcode='0',rows=[],coverage_days=[],sources=[])
    codes=[r['code'] for r in sorted(packets[0]['rows'],key=lambda r:r['strength'],reverse=True)[:3]]
    rows=[]
    for packet in reversed(packets):
        for row in packet['rows']:
            if row['code'] in codes:
                rows.append(dict(day=packet['day'],code=row['code'],name=row['name'],strength=row['strength'],
                                 source_available_at=packet['available_at']))
    return dict(errcode='0',rows=rows,selected_codes=codes,coverage_days=sorted(p['day'] for p in packets),
                construction='local join of native daily KPL strength, not a distinct native trend API',
                sources=[dict(day=p['day'],path=p['source_path'],available_at=p['available_at'],
                              sha256=sha256(Path(p['source_path']).read_bytes()).hexdigest()) for p in packets])


def capture(day, kinds, overrides=None, selection=None):
    date.fromisoformat(day)
    now=datetime.now(TZ)
    if day>now.date().isoformat():raise ValueError('Cannot capture a future day')
    run=ROOT/day/'kpl_features'/now.strftime('%Y%m%dT%H%M%S%f%z')
    run.mkdir(parents=True,exist_ok=False)
    manifest=dict(requested_day=day,captured_at=now.isoformat(),source='Owner-authorised KPL read-only session',
                  historical_clock='observed_at is actual receipt, not historical availability',entries=[])
    for kind in kinds:
        spec=SPECS[kind]
        if day!=now.date().isoformat() and not spec['history']:raise ValueError('Live feature cannot be archived as a historical observation')
        params=dict(spec['params']);params.update((overrides or {}).get(kind,{}))
        if any(k.lower() in ('token','userid','deviceid','authorization','access_token') for k in params):
            raise ValueError('Authentication is owned by login.authorized_post')
        if spec.get('day_param'):params[spec['day_param']]=day
        if any(not params.get(k) for k in spec.get('requires',[])):
            raise ValueError('Use real returned board/stock identifiers for required parameters')
        entry=dict(kind=kind,name=spec['name'],source_url=spec['url'],parameters=params,
                   expected_rows=spec['rows'],
                   parameter_source=spec['source'],scope='small_actual_sample_not_full_market',
                   requested_at=datetime.now(TZ).isoformat())
        if selection and kind in selection:entry['selection']=selection[kind]
        try:
            data=_strength_trend_sample(day) if spec.get('cached') else authorized_post(spec['url'],params)
            entry['observed_at']=datetime.now(TZ).isoformat()
            if _has_auth_keys(data):raise ValueError('Authentication-like fields in response; not archived')
            payload=json.dumps(data,ensure_ascii=False,allow_nan=False).encode('utf8')
            filename=kind+'.json';(run/filename).write_bytes(payload)
            entry.update(raw_file=filename,sha256=sha256(payload).hexdigest(),
                         response_keys=list(data),
                         server_day=_day(data.get('Day',data.get('day',data.get('Date',data.get('date'))))),
                         server_time=data.get('Time',data.get('time')))
            entry.update(classify(data,spec))
            if entry['status']=='ok_sample' and kind in DAY_BOUND_KINDS and entry['server_day']!=day:
                entry['status']='day_unverified'
        except Exception as error:
            # Authenticated transport exceptions are not printed or persisted.
            entry.update(status='request_or_parse_error',error_type=type(error).__name__,observed_at=datetime.now(TZ).isoformat())
        manifest['entries'].append(entry)
        write(run/'manifest.json',manifest)
    return dict(run=str(run),entries=[{k:e.get(k) for k in ('kind','status','errcode','row_counts','server_day','message','error_type')} for e in manifest['entries']])


def _read_features(day,kind,as_of):
    cutoff=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    candidates=[]
    for path in (ROOT/day/'kpl_features').glob('*/manifest.json'):
        manifest=json.loads(path.read_text('utf8'))
        for original in manifest['entries']:
            if original['kind'] not in READ_ALIASES.get(kind,(kind,)):continue
            if kind=='strong_indicator' and original.get('parameters',{}).get('a')!='GetBidVolKLine':continue
            entry=dict(original)
            available=datetime.fromisoformat(entry['observed_at'])
            raw_path=path.parent/entry['raw_file'] if entry.get('raw_file') else None
            if raw_path and not entry.get('requested_at'):
                # Initial captures recorded request start; receipt is bounded by raw write time.
                available=max(available,datetime.fromtimestamp(raw_path.stat().st_mtime,TZ))
                entry['availability_basis']='raw_file_write_time_for_initial_capture'
            if available>cutoff:continue
            data=json.loads(raw_path.read_text('utf8')) if raw_path else None
            if data is not None and kind in SPECS:
                expected=entry.get('expected_rows') or list(entry.get('row_counts',{})) or SPECS[kind]['rows']
                entry.update(classify(data,dict(rows=expected)))
                if entry['status']=='ok_sample' and kind in DAY_BOUND_KINDS and entry.get('server_day')!=day:
                    entry['status']='day_unverified'
            candidates.append(dict(day=day,kind=kind,available_at=available.isoformat(),status=entry['status'],
                                   metadata=entry,data=data,source_path=str(path)))
    return candidates


def read_feature(day,kind,as_of,parameters=None):
    candidates=[p for p in _read_features(day,kind,as_of)
                if all(str(p['metadata']['parameters'].get(k))==str(v) for k,v in (parameters or {}).items())]
    return max(candidates,key=lambda p:datetime.fromisoformat(p['available_at'])) if candidates else None


def _daily_selection(day,as_of):
    """Select identifiers from dated archives, without issuing a ranking request."""
    result={'boards':[],'stock':None}
    sectors=_collector.read_sectors(day,as_of)
    if sectors and sectors['day']==day:
        ranked=sorted(sectors['rows'],key=lambda r:(-float(r['strength']),str(r['code'])))
        result['board_source']={k:sectors[k] for k in ('available_at','source_path')}
        result['board_source']['scope']='complete archived sector ranking, sorted by supplier strength'
        result['boards']=[dict(code=str(r['code']),name=r['name'],strength=r['strength'],rank=i+1)
                          for i,r in enumerate(ranked[:3])]
    hot=_collector.read_snapshot(day,'hot_topics',as_of)
    if hot and hot['pages']:
        data=hot['pages'][0]
        if _day(data.get('Day'))==day:
            for row in data.get('List') or data.get('list') or []:
                if isinstance(row,list) and len(row)>=2 and len(str(row[0]))==6 and str(row[0]).isdigit():
                    result['stock']=dict(code=str(row[0]),name=row[1],source_kind='hot_topics',
                                         source_path=hot['source_path'],available_at=hot['available_at'],
                                         scope='first valid identifier in archived supplier hot-topic order')
                    break
    if not result['stock']:
        for kind,key in (('morning_auction','info'),('tail_chase','List')):
            packet=read_feature(day,kind,as_of)
            if not packet or packet['status']!='ok_sample' or packet['metadata'].get('server_day')!=day:continue
            for row in packet['data'].get(key,[]):
                if isinstance(row,list) and len(row)>=2 and len(str(row[0]))==6 and str(row[0]).isdigit():
                    result['stock']=dict(code=str(row[0]),name=row[1],source_kind=kind,
                                         source_path=packet['source_path'],available_at=packet['available_at'],
                                         scope='first valid identifier in archived first-page sample')
                    break
            if result['stock']:break
    return result


def capture_daily(day):
    """Reuse today's samples and capture only missing, bounded native selections."""
    date.fromisoformat(day)
    today=datetime.now(TZ).date().isoformat()
    if day>today:raise ValueError('Cannot capture a future day')
    if day!=today:return dict(day=day,status='archive_only_recovery',entries=[])
    entries=[]

    def ensure(kind,extra=None,chosen=None):
        params=dict(SPECS[kind]['params']);params.update(extra or {})
        cutoff=datetime.now(TZ).isoformat()
        existing=read_feature(day,kind,cutoff,params)
        if existing and existing['status']=='ok_sample':
            entries.append(dict(kind=kind,status='reused',parameters=params,
                                available_at=existing['available_at'],source_path=existing['source_path']))
        else:
            result=capture(day,[kind],{kind:extra or {}},{kind:chosen} if chosen else None)
            entries.append(dict(result['entries'][0],run=result['run'],parameters=params))

    for kind in ('sector_auction','morning_auction','tail_chase','sector_new_high'):
        ensure(kind)
    chosen=_daily_selection(day,datetime.now(TZ).isoformat())
    if chosen['stock']:
        ensure('strong_indicator',dict(StockID=chosen['stock']['code']),chosen['stock'])
    else:entries.append(dict(kind='strong_indicator',status='missing_stock_ranking'))
    boards=chosen['boards']
    if len(boards)>=2:
        ensure('sector_overlay',dict(Plate=','.join(b['code'] for b in boards[:2])),
               dict(boards=boards[:2],source=chosen['board_source']))
    else:entries.append(dict(kind='sector_overlay',status='missing_board_ranking'))
    for board in boards:
        ensure('sector_strength_native',dict(StockID=board['code']),
               dict(board=board,source=chosen['board_source']))
    if not boards:entries.append(dict(kind='sector_strength_native',status='missing_board_ranking'))
    complete=all(e['status'] in ('ok_sample','reused') for e in entries)
    return dict(day=day,status='ok_sample' if complete else 'partial',entries=entries,selection=chosen,
                scope='first pages, one stock, one leading-board pair and at most three native board curves')


def _provenance(packet):
    meta=packet['metadata']
    return dict(available_at=packet['available_at'],source_path=packet['source_path'],
                raw_file=meta.get('raw_file'),sha256=meta.get('sha256'),parameters=meta['parameters'],
                received_counts=meta.get('row_counts',{}),selection=meta.get('selection'))


def context(day,as_of):
    """Summarize verified native fields from archives only, bounded for one model call."""
    date.fromisoformat(day)
    cutoff=datetime.fromisoformat(as_of) if isinstance(as_of,str) else as_of
    if cutoff.tzinfo is None:raise ValueError('as_of requires timezone')
    if day>cutoff.astimezone(TZ).date().isoformat():raise ValueError('Signal day is after cutoff')
    output=dict(day=day,information_cutoff=cutoff.isoformat(),sources={},features={})

    def packet(kind):
        p=read_feature(day,kind,cutoff)
        if p:output['sources'][kind]=_provenance(p)
        output['features'][kind]=dict(status=p['status'] if p else 'not_available_at_cutoff')
        return p if p and p['status']=='ok_sample' else None

    for kind in DAILY_KINDS:
        if kind=='sector_strength_native':continue
        p=packet(kind)
        if not p:continue
        data=p['data'];feature=output['features'][kind]
        if kind in ('sector_auction','morning_auction','tail_chase','sector_new_high'):
            if p['metadata'].get('server_day')!=day:
                feature['status']='day_unverified';continue
        rows=[]
        if kind=='sector_auction':
            for group in ('List1','List2','List3'):
                for r in data.get(group,[]):
                    if isinstance(r,list) and len(r)>=5:
                        rows.append(dict(group=group,code=str(r[0]),name=r[1],change_value=r[2],
                                         change_amount_raw=r[3],yesterday_strength=r[4]))
            scope='supplier groups in original order; group meanings not assigned; shown first five'
        elif kind=='morning_auction':
            for r in data.get('info',[]):
                if isinstance(r,list) and len(r)>=17:
                    rows.append(dict(symbol=str(r[0]),name=r[1],limit_buy_amount_raw=r[4],auction_change_pct=r[5],
                                     auction_net_amount_raw=r[6],auction_turnover_rate=r[7],auction_amount_raw=r[8],
                                     themes=r[11],status_label=r[16]))
            scope='Index=0 first-page sample ordered by limit-buy amount; not the whole stock universe'
        elif kind=='tail_chase':
            for r in data.get('List',[]):
                if isinstance(r,list) and len(r)>=17:
                    rows.append(dict(symbol=str(r[0]),name=r[1],themes=r[4],chase_amount_raw=r[11],
                                     matched_amount_raw=r[12],chase_amplitude_raw=r[15],chase_ratio_raw=r[16]))
            scope='Index=0 first-page sample ordered by chase amount; native amplitude/ratio retained'
        elif kind=='strong_indicator':
            for d,v,n in zip(data.get('Date',[]),data.get('Vol',[]),data.get('ZJJE',[])):
                d=_day(d)
                if d and d<=day:rows.append(dict(day=d,auction_volume_raw=v,main_net_amount_raw=n))
            rows.sort(key=lambda r:r['day'])
            feature['symbol']=p['metadata']['parameters'].get('StockID')
            scope='only the bid-volume child of the strong-indicator group; native Vol units not converted'
        elif kind=='sector_overlay':
            rows=[dict(symbol=str(s),boards=str(b).split(',')) for s,b in
                  zip(data.get('StockID',[]),data.get('Plate',[]))]
            feature.update(selected_boards=p['metadata']['parameters']['Plate'].split(','),
                           supplier_total=data.get('Total'),complete_for_selected_pair=(
                               len(rows)==data.get('Total') and len(rows)==len(data.get('StockID',[]))))
            scope='one explicitly selected board pair; shown first five of returned intersections'
        else:
            rows=[dict(code=str(r[2]),name=r[0],counts_raw=r[1]) for r in data.get('List',[])
                  if isinstance(r,list) and len(r)>=3]
            scope='single supplier grouping response in original order; counts_raw preserved, shown first five'
        feature.update(rows=rows[:5],received_rows=len(rows),shown_rows=min(5,len(rows)),scope=scope)
        if not rows:feature['status']='no_verified_rows'

    curves=[];seen=set()
    for p in sorted(_read_features(day,'sector_strength_native',cutoff),
                    key=lambda p:datetime.fromisoformat(p['available_at']),reverse=True):
        code=p['metadata']['parameters'].get('StockID')
        if code in seen:continue
        seen.add(code)
        source_key='sector_strength_native:'+str(code)
        output['sources'][source_key]=_provenance(p)
        curve=dict(code=code,status=p['status'],source_key=source_key)
        if p['status']=='ok_sample':
            points=[]
            for value in p['data'].get('Info',[]):
                if not isinstance(value,str) or ',' not in value:continue
                d,strength=value.split(',',1);d=_day(d)
                try:strength=float(strength)
                except ValueError:continue
                if d and d<=day:points.append(dict(day=d,strength=strength))
            curve.update(points=sorted(points,key=lambda r:r['day'])[-5:],
                         received_points=len(p['data'].get('Info',[])))
            if not points:curve['status']='no_verified_rows'
        curves.append(curve)
        if len(curves)==3:break
    output['features']['sector_strength_native']=dict(
        status=('ok_sample' if any(c['status']=='ok_sample' for c in curves) else
                'unavailable' if curves else 'not_available_at_cutoff'),curves=curves,
        scope='at most three captured native cross-day strength curves, last five points; not intraday curves')
    available=sum(f['status']=='ok_sample' for f in output['features'].values())
    output['status']='available' if available==len(DAILY_KINDS) else 'partial' if available else 'not_available_at_cutoff'
    output['use']='供应商原始盘面线索；首批样本不外推全市场，强势指标仅竞价成交量子项；历史日期不等于当时已知。'
    return output


if __name__=='__main__':
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='command',required=True)
    c=sub.add_parser('capture');c.add_argument('--day',required=True);c.add_argument('--kinds',nargs='+',choices=list(SPECS),required=True)
    c.add_argument('--stock-id');c.add_argument('--board-id');c.add_argument('--plates',nargs='+')
    r=sub.add_parser('read');r.add_argument('--day',required=True);r.add_argument('--kind',required=True);r.add_argument('--as-of',required=True)
    args=parser.parse_args()
    if args.command=='capture':
        overrides={}
        for kind in args.kinds:
            if kind in ('strong_indicator','strong_bid_volume','legacy_north_curve') and args.stock_id:
                overrides[kind]=dict(StockID=args.stock_id)
            elif kind=='sector_strength_native' and args.board_id:
                overrides[kind]=dict(StockID=args.board_id)
            elif kind=='sector_overlay' and args.plates:
                overrides[kind]=dict(Plate=','.join(args.plates))
        result=capture(args.day,args.kinds,overrides)
    else:result=read_feature(args.day,args.kind,args.as_of)
    print(json.dumps(result,ensure_ascii=False))
