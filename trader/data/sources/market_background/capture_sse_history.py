"""Capture missing historical SSE ETF shares using the installed AKShare source."""
from __future__ import annotations
from datetime import datetime,timezone,timedelta
from hashlib import sha256
import json,time
from pathlib import Path
import akshare as ak
from akshare.utils import http
from .history import CAL
from .enrich import RUN
TZ=timezone(timedelta(hours=8))
TARGETS={'510300','510050','510500','588000','588200','588170'}


def capture():
    folder=RUN/'sse_etf_shares';folder.mkdir(exist_ok=True)
    days=[x.replace('-','') for x in CAL.read_text(encoding='utf-8-sig').splitlines() if '2026-07-17'<=x<='2026-11-03']
    original=http.get;entries=[];start=datetime.now(TZ)
    progress={'status':'running','started_at':start.isoformat(),'expected_days':len(days),'entries':entries}
    manifest=folder/'batch-manifest.json'
    def save():
        tmp=folder/'batch-manifest.tmp';tmp.write_text(json.dumps(progress,ensure_ascii=False,indent=2)+'\n',encoding='utf8');tmp.replace(manifest)
    save()
    try:
        for day in days:
            existing=folder/(day+'.meta.json')
            if existing.exists():
                prior=json.loads(existing.read_text(encoding='utf8'))
                if prior.get('status')!='ok':progress['stop_reason']='previous_failure';break
                entries.append(prior);save();continue
            entry={'day':day,'requested_at':datetime.now(TZ).isoformat(),'requests':[]}
            def wrapped(*args,**kwargs):
                r=original(*args,**kwargs);body=r.content;(folder/(day+'.body')).write_bytes(body)
                entry['requests'].append({'url':r.url,'http_status':r.status_code,
                    'observed_at':datetime.now(TZ).isoformat(),'sha256':sha256(body).hexdigest()})
                return r
            http.get=wrapped
            try:
                d=ak.fund_etf_scale_sse(date=day); received=datetime.now(TZ)
                selected=d[d['基金代码'].astype(str).isin(TARGETS)].copy()
                actual=set(selected['基金代码'].astype(str)); dates=set(selected['统计日期'].astype(str))
                expected_date=day[:4]+'-'+day[4:6]+'-'+day[6:]
                if actual!=TARGETS or len(selected)!=len(TARGETS) or dates!={expected_date}:
                    entry.update(status='incomplete_or_date_mismatch',returned_codes=sorted(actual),returned_dates=sorted(dates))
                else:
                    selected.to_json(folder/(day+'.json'),orient='records',force_ascii=False,date_format='iso')
                    entry.update(status='ok',rows=len(d),target_rows=len(selected))
                entry['observed_at']=received.isoformat()
            except Exception as error:
                entry.update(status='request_or_parse_error',error_type=type(error).__name__,observed_at=datetime.now(TZ).isoformat())
            finally:http.get=original
            existing.write_text(json.dumps(entry,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
            entries.append(entry);progress['updated_at']=datetime.now(TZ).isoformat();save()
            print(json.dumps({'day':day,'status':entry['status'],'completed':len(entries)},ensure_ascii=False),flush=True)
            if entry['status']!='ok':progress['stop_reason']=entry['status'];break
            time.sleep(1)
    finally:http.get=original
    progress['status']='complete' if len(entries)==len(days) and all(e['status']=='ok' for e in entries) else 'partial'
    progress['finished_at']=datetime.now(TZ).isoformat();save()
    return {'manifest':str(manifest),'status':progress['status'],'completed':len(entries),'expected':len(days),'stop_reason':progress.get('stop_reason')}


if __name__=='__main__':print(json.dumps(capture(),ensure_ascii=False),flush=True)
