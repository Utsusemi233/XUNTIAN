"""Connect existing J/classmate hypotheses to post-message source-native paths.

No model calls, new interpretations, hit labels, strategy or original-label writes.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime,timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import socket
import sys

import numpy as np
import pandas as pd

from .adapter import symbol_id
from .catalog import HERE,TZ
from .execution import read_execution_window
from .baostock_view import read_baostock_window,RAW

WORK=HERE.parents[3]
BRAIN=WORK/'j-brain'
OUT=WORK/'trader/data/forecast_paths/20261106'
CUTOFF='2026-11-06'
SDK='E:/XUNTIAN/workspace/private/notebook_working/D_证券比赛/J神认知链研究库/05_新版JSkill研究/2026-09-12_历史全市场研究版/data/sdk-deps'
ETF=WORK/'trader/data/sources/etf_universe/snapshots/20261106T232203838621+0800/catalog.parquet'
NAME_MASTER=Path('D:/ADownload/baidu/闲鱼商品_A股1分钟数据_聚宽版/售后补充修复版_20260912/02_聚宽分钟版/A股证券主表参考_2021_2025.csv')


def _read(path):
    body=Path(path).read_bytes()
    return body,sha256(body).hexdigest()


def _jsonl(path):
    body,digest=_read(path)
    return [json.loads(s) for s in body.decode('utf-8-sig').splitlines() if s.strip()],digest


def _write(path,value):
    Path(path).parent.mkdir(parents=True,exist_ok=True)
    Path(path).write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf8')


def identities():
    aliases=defaultdict(set);codes=defaultdict(set)
    table=pd.read_csv(WORK/'handoff/claude/j_mentioned_codes.csv')
    for row in table.to_dict('records'):
        for name in [row['name'],*str(row['匹配词']).split('/')]:
            if len(name.strip())>=2:aliases[name.strip()].add(row['code'])
        codes[row['code'][2:]].add(row['code'])
    with np.load(WORK/'handoff/claude/daily_ohlc.npz',allow_pickle=False) as z:
        for value in z['symbols']:
            symbol=str(value)
            if re.fullmatch(r'(SH|SZ|BJ)\d{6}',symbol):codes[symbol[2:]].add(symbol)
    if ETF.exists():
        for row in pd.read_parquet(ETF).to_dict('records'):
            try:symbol=symbol_id(row['ts_code'])
            except ValueError:continue
            codes[symbol[2:]].add(symbol)
            for key in ('fund_name','official_fund_name'):
                name=row.get(key)
                if isinstance(name,str) and name:aliases[name].add(symbol)
    if NAME_MASTER.exists():
        for row in pd.read_csv(NAME_MASTER).to_dict('records'):
            try:symbol=symbol_id(row['order_book_id'])
            except ValueError:continue
            name=row.get('symbol')
            if isinstance(name,str) and len(name.strip())>=2:aliases[name.strip()].add(symbol)
            codes[symbol[2:]].add(symbol)
    return {k:next(iter(v)) for k,v in aliases.items() if len(v)==1},{k:next(iter(v)) for k,v in codes.items() if len(v)==1}


def literal_securities(text,aliases,codes):
    matches=defaultdict(list)
    for name,code in aliases.items():
        if name=='机器人' and not re.search('300024|新松机器人|机器人公司|机器人股票',text):
            continue  # A sector noun alone does not identify SZ300024.
        if name in text:matches[code].append(name)
    for value in re.findall(r'(?<!\d)\d{6}(?!\d)',text):
        if value in codes:matches[codes[value]].append(value)
    # Exact index names are retained as explicit objects; BaoStock documents
    # that its history API does not provide index minute bars.
    if '上证指数' in text:matches['SH000001'].append('上证指数')
    return [dict(symbol=s,literals=sorted(set(names)),role='literal_mention_not_asserted_forecast_target') for s,names in sorted(matches.items())]


def period(record):
    """Resolve only literal calendar language; do not shift weekends to Monday."""
    pub=pd.Timestamp(record['published_at']);day=pub.date()
    raw=' / '.join(m['text'] for m in record['original_messages'])
    horizon=str(record.get('horizon') or '')
    ambiguous=bool(horizon and re.search('未指明|未说明|未明|不明|短期|当前阶段|本轮|这波|一段时间|至少|最起码|起码',horizon))
    evidence=[];dates=[]
    for token,offset in [('今天',0),('今日',0),('当天',0),('当日',0),('明天',1),('明早',1),('后天',2)]:
        if token in raw and (not horizon or token in horizon or token=='明早' and '明天早' in horizon):
            evidence.append(token);dates.append(day+timedelta(days=offset))
    if not dates and any(x in raw for x in ('下午','上午','尾盘','收盘')) and any(x in horizon for x in ('今天','今日','当日')):
        dates=[day];evidence=['原话盘中时段与既有当日标签']
    if not dates and ('本周' in raw or '下周' in raw):
        token='下周' if '下周' in raw else '本周'
        monday=day-timedelta(days=day.weekday())+timedelta(days=7 if token=='下周' else 0)
        dates=[monday+timedelta(days=i) for i in range(7)];evidence=[token]
    for date in re.findall(r'2026[-/]\d{1,2}[-/]\d{1,2}',raw):
        try:dates.append(pd.Timestamp(date).date());evidence.append(date)
        except ValueError:pass
    for weekday in re.findall(r'(?:下周|周)[一二三四五六日天]',horizon):
        if weekday not in raw:continue
        target='一二三四五六日'.index(weekday[-1].replace('天','日'))
        delta=(target-day.weekday())%7
        if weekday.startswith('下周'):delta=7-day.weekday()+target
        if delta or '今天' in raw or '本周' in raw:
            dates.append(day+timedelta(days=delta));evidence.append(weekday)
    if not dates or ambiguous:
        return dict(resolved=False,raw=horizon,evidence=[],days=[day.isoformat()],
            end=None,observation_only=True,note='Same publication day is a data-observation window only; no forecast horizon inferred')
    dates=sorted(set(d for d in dates if d>=day))
    phase='morning' if any(w in horizon for w in ('明早','早上','上午')) else 'afternoon' if '下午' in horizon else 'session'
    return dict(resolved=True,raw=horizon,evidence=sorted(set(evidence)),days=[d.isoformat() for d in dates],
        horizon_days=[d.isoformat() for d in dates],end=max(dates).isoformat() if dates else None,phase=phase,observation_only=False,
        note='Literal calendar dates; precise meaning and scoring remain with J owner')


def prepare():
    target=OUT/'candidates.jsonl'
    if target.exists():return [json.loads(s) for s in target.read_text('utf8').splitlines() if s.strip()]
    old,digest=_jsonl(BRAIN/'data/methods/马前炮候选.jsonl')
    peers,peer_digest=_jsonl(BRAIN/'data/methods/同学判断候选.jsonl')
    indexed={r['id']:dict(r,origin_file=str(BRAIN/'data/methods/马前炮候选.jsonl'),origin_sha256=digest) for r in old}
    label_count=prediction_count=0;label_sources=[]
    for path in sorted((BRAIN/'labels').glob('*.json')):
        body,checksum=_read(path);label=json.loads(body);label_count+=1
        label_sources.append(dict(path=str(path),sha256=checksum))
        for n,item in enumerate(label.get('可检验预判',[]),1):
            prediction_count+=1;key=f'J-{path.stem}-{n:03}'
            if key not in indexed:
                indexed[key]=dict(id=key,speaker='J',source_ids=item.get('source_ids',[]),
                    target=item.get('target'),claim=item.get('claim'),horizon=item.get('horizon'),
                    annotation_model=label.get('model'),origin_file=str(path),origin_sha256=checksum,
                    original_messages=[],published_at=None)
    for row in peers:
        indexed['peer-'+row['source_id']]=dict(id='peer-'+row['source_id'],speaker='同学',
            source_ids=[row['source_id']],published_at=row['published_at'],
            original_messages=[dict(published_at=row['published_at'],text=row['text'])],
            target=None,claim=None,horizon=None,origin_file=str(BRAIN/'data/methods/同学判断候选.jsonl'),origin_sha256=peer_digest)
    wanted={s for r in indexed.values() for s in r['source_ids']};native={}
    for line in (BRAIN/'data/chat_all.jsonl').open(encoding='utf-8-sig'):
        row=json.loads(line);key=row['gid']+':'+row['id']
        if key in wanted:native[key]=row
    aliases,codes=identities();result=[]
    for record in indexed.values():
        messages=[native[k] for k in record['source_ids'] if k in native]
        complete=len(messages)==len(record['source_ids']) and bool(messages)
        if messages:
            record['original_messages']=[dict(source_id=r['gid']+':'+r['id'],published_at=pd.Timestamp(r['time']).tz_convert(TZ).isoformat(),text=r.get('text','')) for r in messages]
            record['published_at']=max(pd.Timestamp(r['time']) for r in messages).tz_convert(TZ).isoformat()
        if not record['published_at']:
            record.update(source_status='missing_original_clock',securities=[],period=None);result.append(record);continue
        record['source_status']='complete' if complete else 'partial_original_sources'
        record['securities']=literal_securities(' / '.join(m['text'] for m in record['original_messages']),aliases,codes)
        record['period']=period(record)
        record['outcome']=None
        record['scoring_status']='not_scored_semantic_definition_owned_by_J'
        record['priority']='recent_1102_1106' if '2026-11-02'<=record['published_at'][:10]<=CUTOFF else 'existing_pending'
        result.append(record)
    result.sort(key=lambda r:(r.get('priority')!='recent_1102_1106',r.get('published_at') or '',r['id']))
    OUT.mkdir(parents=True,exist_ok=True)
    target.write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in result),encoding='utf8')
    _write(OUT/'input-summary.json',dict(captured_at=datetime.now(TZ).isoformat(),labels=label_count,label_predictions=prediction_count,
        existing_J_candidates=len(old),new_label_candidates=prediction_count-len(old),peer_candidates=len(peers),total=len(result),
        recent=sum(r.get('priority')=='recent_1102_1106' for r in result),original_source_ids=len(wanted),original_sources_found=len(native),
        source_label_files=label_sources,model_calls=0,original_files_modified=False))
    return result


def bounds(record,day):
    lo=pd.Timestamp(day+'T09:30:00',tz=TZ);hi=pd.Timestamp(day+'T15:00:00',tz=TZ)
    phase=record['period'].get('phase') if day in record['period'].get('horizon_days',[day]) else 'session'
    if phase=='morning':hi=pd.Timestamp(day+'T11:30:00',tz=TZ)
    if phase=='afternoon':lo=pd.Timestamp(day+'T13:00:00',tz=TZ)
    return max(lo,pd.Timestamp(record['published_at'])),hi


def requests():
    records=prepare();keys=defaultdict(lambda:dict(candidate_ids=[],fetch_eligible=False))
    resolved=OUT/'resolved-candidates.jsonl'
    corrected={r['id']:r for r in _jsonl(resolved)[0] if r.get('interpretation_correction')} if resolved.exists() else {}
    calendar_path=Path(json.loads((WORK/'private/research/market-patterns-20261105/market-cache.json').read_text('utf8'))['provider'])/'calendars/day_future.txt'
    calendar=set(calendar_path.read_text('utf-8-sig').splitlines())
    stored_days={};aliases,codes=identities()
    def archived_days(symbol):
        if symbol not in stored_days:
            path=RAW/(symbol+'.json.gz')
            frame,_=_bar_frame(path) if path.exists() else (pd.DataFrame(),{})
            days=set(frame.date) if len(frame) else set()
            for receipt in (OUT/'raw-baostock-5m').glob(symbol+'-*.json'):
                row=json.loads(receipt.read_text('utf8'))
                if row.get('rows') and row.get('error_code')=='0':days.add(row['start'])
            stored_days[symbol]=sorted(d for d in days if d<=CUTOFF)
        return stored_days[symbol]
    for r in records:
        if r['id'] in corrected:
            saved=corrected[r['id']]
            for key in ('target','claim','horizon','securities','interpretation','interpretation_correction','interpretation_history','available_at'):
                if key in saved:r[key]=saved[key]
        if r.get('published_at'):
            if not r.get('interpretation_correction'):
                r['securities']=literal_securities(' / '.join(m['text'] for m in r['original_messages']),aliases,codes)
            r['period']=period(r)
            if r['period']['resolved'] and r['period']['end']:
                first=pd.Timestamp(r['published_at']).date();last=pd.Timestamp(r['period']['end']).date()
                r['period']['days']=[(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)]
            elif r['period']['observation_only']:
                later={next((d for d in archived_days(s['symbol']) if d>r['published_at'][:10]),None) for s in r['securities']}
                r['period']['days']=sorted(set(r['period']['days'])|{d for d in later if d})
                r['period']['note']='Publication day and first already archived later session are observations, not an inferred forecast deadline; no new fetch for an unresolved horizon'
        if not r.get('period'):continue
        for security in r['securities']:
            for day in r['period']['days']:
                if day>CUTOFF or day not in calendar:continue
                lo,hi=bounds(r,day)
                if lo>=hi:continue
                key=(security['symbol'],day);entry=keys[key]
                entry['candidate_ids'].append(r['id'])
                entry['fetch_eligible'] |= r['period']['resolved'] and r['source_status']=='complete' and security['symbol']!='SH000001'
    plan=[dict(symbol=s,day=d,**v) for (s,d),v in sorted(keys.items(),key=lambda kv:(kv[0][1]<'2026-11-02',kv[0][1],kv[0][0]))]
    _write(OUT/'request-plan.json',dict(created_at=datetime.now(TZ).isoformat(),closed_through=CUTOFF,
        deduplication='one security/date request across all groups and candidates',requests=plan,calendar_file=str(calendar_path),
        identity_sources=[dict(path=str(p),sha256=sha256(p.read_bytes()).hexdigest()) for p in (WORK/'handoff/claude/j_mentioned_codes.csv',ETF,NAME_MASTER) if p.exists()],
        identity_note='Full names from the reference master establish identity only, never minute coverage; aliases only from the existing checked J mapping'))
    return records,plan


def _bar_frame(path):
    opener=gzip.open if path.suffix=='.gz' else open
    with opener(path,'rt',encoding='utf8') as f:raw=json.load(f)
    if raw.get('error') or raw.get('error_code','0')!='0':return pd.DataFrame(),raw
    frame=pd.DataFrame(raw['rows'],columns=raw['fields'])
    if len(frame):frame['date']=frame.date.astype(str)
    return frame,raw


def fetch_missing():
    _,plan=requests();needed=[];existing={}
    for r in plan:
        s,d=r['symbol'],r['day']
        if s not in existing:
            path=RAW/(s+'.json.gz')
            frame,_=_bar_frame(path) if path.exists() else (pd.DataFrame(),{})
            existing[s]=set(frame.date) if len(frame) else set()
        if not r['fetch_eligible'] or d in existing[s]:continue
        target=OUT/'raw-baostock-5m'/(s+'-'+d+'.json')
        if target.exists():continue  # Preserve both successes and failures; no repeated request.
        needed.append((s,d,target))
    if not needed:return dict(new_requests=0)
    sys.path.append(SDK)
    import baostock as bs
    socket.setdefaulttimeout(25)
    login=bs.login()
    if login.error_code!='0':raise RuntimeError(login.error_msg)
    consecutive=0
    try:
        for s,d,target in needed:
            raw=dict(symbol=s,kind='bars5',frequency='5',adjustflag='3',start=d,end=d,requested_at=datetime.now(TZ).isoformat(),source='BaoStock')
            try:
                q=bs.query_history_k_data_plus(s[:2].lower()+'.'+s[2:],'date,time,code,open,high,low,close,volume,amount,adjustflag',start_date=d,end_date=d,frequency='5',adjustflag='3')
                rows=[]
                while q.error_code=='0' and q.next():rows.append(q.get_row_data())
                raw.update(fields=q.fields,rows=rows,error_code=q.error_code,error_msg=q.error_msg)
            except Exception as exc:raw.update(fields=[],rows=[],error_code='exception',error_msg=type(exc).__name__+': '+str(exc))
            raw['received_at']=datetime.now(TZ).isoformat();_write(target,raw)
            print(s,d,'rows',len(raw['rows']),'error',raw['error_code'],flush=True)
            consecutive=consecutive+1 if raw['error_code']!='0' else 0
            if consecutive>=3:break
    finally:bs.logout()
    return dict(planned_missing=len(needed))


def _labels(day,step):
    return pd.DatetimeIndex([pd.Timestamp(day,tz=TZ)+pd.Timedelta(minutes=m)
        for lo,hi in ((570,690),(780,900)) for m in range(lo+step,hi+1,step)])


def publish():
    records,plan=requests();wanted={(r['symbol'],r['day']) for r in plan};assets=defaultdict(list)
    (OUT/'bars').mkdir(exist_ok=True)

    observed=datetime.now(TZ).isoformat();digests={}
    def add(frame,family,step,identity,price_basis,unit,received_at=None):
        if frame.empty:return
        frame=frame.copy()
        frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
        frame['bar_start']=frame.timestamp-pd.Timedelta(minutes=step)
        frame['interval_minutes']=step
        for (symbol,day),group in frame.groupby([frame.code,frame.timestamp.dt.date]):
            day=str(day)
            if (symbol,day) not in wanted:continue
            key=sha256((family+'|'+identity+'|'+price_basis+'|'+unit).encode()).hexdigest()[:12]
            path=OUT/'bars'/f'{symbol}-{day}-{family}-{key}.csv'
            group=group.sort_values('timestamp')
            group.to_csv(path,index=False,encoding='utf-8-sig')
            if identity not in digests:digests[identity]=sha256(Path(identity).read_bytes()).hexdigest() if Path(identity).exists() else None
            assets[(symbol,day)].append(dict(source_id=key,source_family=family,interval_minutes=step,
                window_file=str(path),sha256=sha256(path.read_bytes()).hexdigest(),upstream_identity=identity,
                upstream_sha256=digests[identity],upstream_received_at=received_at,derived_snapshot_observed_at=observed,
                historical_available_at_message_time_proven=False,
                upstream_source_files=sorted(set(group.source_file.dropna())) if 'source_file' in group else [],
                price_basis=price_basis,quantity_unit=unit,total_rows=len(group),
                duplicate_label_rows=int(group.timestamp.duplicated(keep=False).sum()),
                extra_labels=[t.isoformat() for t in pd.DatetimeIndex(group.timestamp).difference(_labels(day,step))]))

    # Preserve each existing 1m vendor and adjustment basis separately.
    existing=WORK/'handoff/claude/j_minutes_1m.csv.gz'
    frame=pd.read_csv(existing)
    frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
    for (source,basis,unit),group in frame.groupby(['source','adjustment','volume_unit'],dropna=False):
        add(group,'J_existing_1m_'+re.sub(r'[^A-Za-z0-9]','_',str(source)),1,str(existing),str(basis),str(unit))
    registry=json.loads((HERE/'qualified-windows.json').read_text('utf8'))
    for cert in registry['windows']:
        if (cert['symbol'],cert['day']) not in wanted:continue
        packet=read_execution_window(cert['symbol'],cert['day'],cert['day'],cert['family'])
        add(packet['frame'],'local_'+cert['family'],1,cert['sample_file'],'individually_qualified_raw_yuan','shares_or_empirically_calibrated_native',packet['first_observed_by_adapter_at'])
    by_symbol=defaultdict(list)
    for r in plan:by_symbol[r['symbol']].append(r['day'])
    for symbol,days in by_symbol.items():
        if symbol=='SH000001':continue
        packet=read_baostock_window(symbol,min(days),max(days))
        add(packet['frame'],'BaoStock_existing_5m',5,str(RAW/(symbol+'.json.gz')),'unadjusted_yuan','shares',packet.get('upstream_received_at'))
    for path in sorted((OUT/'raw-baostock-5m').glob('*.json')):
        raw=json.loads(path.read_text('utf8'))
        packet=read_baostock_window(raw['symbol'],raw['start'],raw['end'],reference_path=path)
        add(packet['frame'],'BaoStock_supplement_5m',5,str(path),'unadjusted_yuan','shares',packet.get('upstream_received_at'))

    coverage=[];receipt_index={}
    for path in sorted((OUT/'raw-baostock-5m').glob('*.json')):
        raw=json.loads(path.read_text('utf8'))
        receipt_index[(raw['symbol'],raw['start'])]=dict(path=str(path),sha256=sha256(path.read_bytes()).hexdigest(),
            requested_at=raw['requested_at'],received_at=raw['received_at'],error_code=raw['error_code'],
            error_msg=raw['error_msg'],rows=len(raw['rows']))
    calendar=set(Path(json.loads((OUT/'request-plan.json').read_text('utf8'))['calendar_file']).read_text('utf-8-sig').splitlines())
    for record in records:
        base={k:record.get(k) for k in ('id','speaker','published_at','source_ids','original_messages','target','claim','horizon','origin_file','origin_sha256','source_status','priority','scoring_status','annotation_model','generated_at','available_at','interpretation','interpretation_correction','interpretation_history')}
        base.update(period=record.get('period'),outcome=None)
        if not record['securities'] or not record.get('period'):
            coverage.append(dict(**base,symbol=None,status='no_literal_security' if record.get('period') else 'missing_original_clock',windows=[]))
            continue
        for security in record['securities']:
            symbol=security['symbol']
            for day in record['period']['days']:
                lo,hi=bounds(record,day);views=[]
                status='nontrading_literal_date' if day not in calendar else 'future_unclosed' if day>CUTOFF else 'no_post_message_session_bar' if lo>=hi else 'missing_market_window'
                if symbol=='SH000001' and lo<hi:status='index_minute_source_not_available'
                for asset in assets.get((symbol,day),[]):
                    frame=pd.read_csv(asset['window_file'])
                    frame['timestamp']=pd.to_datetime(frame.timestamp,utc=True).dt.tz_convert(TZ)
                    frame['bar_start']=pd.to_datetime(frame.bar_start,utc=True).dt.tz_convert(TZ)
                    step=asset['interval_minutes'];expected=_labels(day,step)
                    expected=expected[(expected-pd.Timedelta(minutes=step)>=lo)&(expected<=hi)]
                    post=frame.loc[frame.bar_start.ge(lo)&frame.timestamp.le(hi)&frame.timestamp.isin(_labels(day,step))]
                    missing=expected.difference(pd.DatetimeIndex(post.timestamp))
                    views.append(dict(**asset,post_message_rows=len(post),
                        first_after=post.timestamp.min().isoformat() if len(post) else None,
                        last_after=post.timestamp.max().isoformat() if len(post) else None,
                        expected_regular_rows=len(expected),missing_regular_labels=[t.isoformat() for t in missing],
                        lower_bound=lo.isoformat(),upper_bound=hi.isoformat(),
                        source_executable_rows=int(post.can_match.sum()) if 'can_match' in post else None))
                if any(v['post_message_rows'] for v in views):status='post_message_path_available'
                elif views:status='source_present_but_no_full_bar_after_message'
                coverage.append(dict(**base,**security,day=day,status=status,windows=views,
                    original_horizon_resolved=record['period']['resolved'],observation_only=record['period']['observation_only'],
                    supplementary_receipt=receipt_index.get((symbol,day)),
                    missing_source_note='No rows is not evidence of suspension; no alternative symbol or interval fabricated' if not views else None))
    (OUT/'resolved-candidates.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in records),encoding='utf8')
    (OUT/'coverage.jsonl').write_text(''.join(json.dumps(r,ensure_ascii=False)+'\n' for r in coverage),encoding='utf8')
    flat=[]
    for row in coverage:
        flat.append(dict(candidate_id=row['id'],speaker=row['speaker'],published_at=row['published_at'],
            source_ids='|'.join(row['source_ids']),target=row.get('target'),horizon=row.get('horizon'),symbol=row.get('symbol'),
            day=row.get('day'),status=row['status'],original_horizon_resolved=row.get('original_horizon_resolved'),
            granularity_minutes='|'.join(map(str,sorted({w['interval_minutes'] for w in row['windows'] if w['post_message_rows']}))),
            first_after=min((w['first_after'] for w in row['windows'] if w['first_after']),default=None),
            last_after=max((w['last_after'] for w in row['windows'] if w['last_after']),default=None),
            source_windows=len(row['windows']),outcome=None))
    df=pd.DataFrame(flat);df.to_csv(OUT/'coverage.csv',index=False,encoding='utf-8-sig')
    recent=df.loc[df.candidate_id.isin([r['id'] for r in records if r.get('priority')=='recent_1102_1106'])]
    recent.to_csv(OUT/'recent-1102-1106.csv',index=False,encoding='utf-8-sig')
    summary=dict(published_at=datetime.now(TZ).isoformat(),candidates=len(records),candidate_security_day_rows=len(coverage),
        literal_security_candidates=sum(any(s['role']=='literal_mention_not_asserted_forecast_target' for s in r['securities']) for r in records),
        resolved_security_candidates=sum(bool(r['securities']) for r in records),
        interpretation_corrections=sum(bool(r.get('interpretation_correction')) for r in records),deduplicated_requests=len(plan),
        candidates_with_paths=df.loc[df.status.eq('post_message_path_available'),'candidate_id'].nunique(),
        recent_candidates=recent.candidate_id.nunique(),recent_candidates_with_paths=recent.loc[recent.status.eq('post_message_path_available'),'candidate_id'].nunique(),
        statuses=df.status.value_counts().to_dict(),source_window_files=sum(len(v) for v in assets.values()),
        no_model_calls=True,no_hit_labels=True,original_files_modified=False,closed_through=CUTOFF,
        missing_label_dates_recent=['2026-11-02','2026-11-04'])
    _write(OUT/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def read_forecast_path(candidate_id,symbol=None):
    """Return the original utterance and separate, strictly post-message paths."""
    rows=[json.loads(s) for s in (OUT/'coverage.jsonl').read_text('utf8').splitlines() if s.strip()]
    selected=[r for r in rows if r['id']==candidate_id and (symbol is None or r.get('symbol')==symbol_id(symbol))]
    if not selected:raise KeyError(candidate_id)
    result=[]
    for row in selected:
        views=[]
        for window in row['windows']:
            path=Path(window['window_file']);body=path.read_bytes()
            if sha256(body).hexdigest()!=window['sha256']:raise ValueError('Published path snapshot changed')
            frame=pd.read_csv(path)
            for key in ('timestamp','bar_start'):frame[key]=pd.to_datetime(frame[key],utc=True).dt.tz_convert(TZ)
            frame=frame.loc[frame.bar_start.ge(pd.Timestamp(window['lower_bound']))&frame.timestamp.le(pd.Timestamp(window['upper_bound']))&frame.timestamp.isin(_labels(row['day'],window['interval_minutes']))].copy()
            views.append(dict(metadata=window,frame=frame))
        result.append(dict(candidate=row,paths=views,outcome=None))
    return result
