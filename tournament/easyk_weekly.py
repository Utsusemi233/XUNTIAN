"""Weekly public EasyK review ingestion; no authentication or paid endpoints.

`weekly()` is a standalone hook for the existing scheduler. Historical reviews
are observations after the fact, never backdated forecasts. No production
tournament question is inserted until a compatible 10-session resolver exists.
"""
from __future__ import annotations
import argparse
import json
import re
import time
from datetime import date, datetime, time as daytime, timedelta, timezone
from html.parser import HTMLParser
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests

TZ=timezone(timedelta(hours=8))
BASE='https://easyk.work'
ROOT=Path(__file__).resolve().parent
DATA=ROOT/'easyk'
STATE=DATA/'weekly-events.json'
ISSUERS=ROOT.parent/'private/research/all-a-event-comparison/source/cninfo-stock.json'
HEADERS={'User-Agent':'XuntianResearch/1.0 (public weekly review)', 'Accept':'text/html'}
PAUSE_SECONDS=.5


class SourceError(RuntimeError):pass


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack=[];self.sections=[];self.current=None;self.links=[];self.published=None
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs);classes=set((attrs.get('class') or '').split());self.stack.append((tag,classes))
        if tag=='meta' and attrs.get('property')=='article:published_time':self.published=attrs.get('content','')[:10]
        if tag=='a' and re.fullmatch(r'/articles/weekly-review-\d{4}-\d{2}-\d{2}',attrs.get('href') or ''):
            self.links.append(urljoin(BASE,attrs['href']))
        if tag=='section' and 'review-case' in classes:
            self.current={'site_case_id':attrs.get('id'),'name':'','factor_pack':'','asset':'','trigger_date':None,'entry_date':None}
        if self.current is not None and tag=='time':
            names=set().union(*(c for _,c in self.stack))
            if 'review-chart-trigger-key' in names:self.current['trigger_date']=attrs.get('datetime')
            if 'review-chart-entry-key' in names:self.current['entry_date']=attrs.get('datetime')
    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs);self.handle_endtag(tag)
    def handle_endtag(self,tag):
        if tag=='section' and self.current is not None:
            self.sections.append(self.current);self.current=None
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                self.stack=self.stack[:i];break
    def handle_data(self,text):
        if self.current is None:return
        names=set().union(*(c for _,c in self.stack))
        if 'review-case-source' in names and 'review-case-number' not in names:self.current['factor_pack']+=text
        if 'review-case-title' in names and 'review-trigger-suffix' not in names:self.current['name']+=text
        if 'review-chart-asset' in names:self.current['asset']+=text


def parse_article(html,url,observed):
    parser=Page();parser.feed(html)
    if not parser.published or not parser.sections:raise SourceError('article missing publication date or cases')
    date.fromisoformat(parser.published)
    if date.fromisoformat(parser.published)>observed.date():raise SourceError('article publication date is later than observation')
    result=[]
    for row in parser.sections:
        name=row['name'].strip();match=re.match(r'^[【〖](利多|利空)[】〗]\s*(.+)$',name)
        if not match or not row['factor_pack'].strip() or not row['asset'].strip() or not row['trigger_date'] or not row['entry_date']:
            raise SourceError('article case missing required fields')
        date.fromisoformat(row['trigger_date']);date.fromisoformat(row['entry_date'])
        result.append({'event_name':match.group(2).strip(),'factor_pack':row['factor_pack'].strip(),
          'asset':row['asset'].strip(),'direction':match.group(1),'trigger_date':row['trigger_date'],
          'entry_date':row['entry_date'],'source_url':url,'source_case_id':row['site_case_id'],
          'source_published_date':parser.published,'source_published_time_precision':'date_only',
          'observed_at':observed.isoformat(),'label':'事后公开、可能经过挑选'})
    return result


def identity(row):
    return '|'.join(row[k] for k in ('event_name','factor_pack','asset','direction','trigger_date','entry_date'))


@lru_cache(maxsize=128)
def asset_mapping(name):
    if name=='沪深300':return {'symbol':'SH000300','status':'same_as_benchmark'}
    if name=='创业板指':return {'symbol':'SZ399006','status':'index_local'}
    if name=='科创50':return {'symbol':'SH000688','status':'index_local'}
    if 'ETF' in name.upper() or 'LOF' in name.upper():return {'symbol':None,'status':'fund_name_not_unique'}
    if not ISSUERS.exists():return {'symbol':None,'status':'issuer_directory_missing'}
    rows=json.loads(ISSUERS.read_text(encoding='utf-8-sig')).get('stockList',[])
    codes={str(r.get('code')) for r in rows if r.get('category')=='A股' and r.get('zwjc')==name}
    if len(codes)!=1:return {'symbol':None,'status':'not_a_unique_a_share_name'}
    code=codes.pop()
    if re.fullmatch(r'6\d{5}',code):symbol='SH'+code
    elif re.fullmatch(r'(00|30)\d{4}',code):symbol='SZ'+code
    elif re.fullmatch(r'[489]\d{5}',code):symbol='BJ'+code
    else:return {'symbol':None,'status':'unsupported_security_code'}
    return {'symbol':symbol,'status':'issuer_directory_match_requires_time_check'}


def prepare_record(row):
    row=dict(row);row['mapping']=asset_mapping(row['asset'])
    observed=datetime.fromisoformat(row['observed_at'])
    entry=date.fromisoformat(row['entry_date'])
    before_entry=observed < datetime.combine(entry,daytime(9,15),TZ)
    row['probability_proxy']=.65 if row['direction']=='利多' else .35
    row['probability_semantics']='public absolute direction is proxied to relative-to-HS300 direction; equivalence not established'
    row['timing_status']='observed_before_entry_deadline' if before_entry else 'retrospective_after_entry'
    if before_entry:row['label']='入场前实收；公开回顾可能经过挑选'
    row['gate_eligible']=before_entry and row['mapping']['status']=='index_local'
    row['question_status']=('requires_10_session_engine_integration' if row['gate_eligible'] else
                            'needs_point_in_time_mapping' if before_entry else 'historical_reference_only')
    return row


def build_output(state):
    seen={};references={}
    for article in state['articles'].values():
        for row in article['records']:
            key=identity(row)
            references.setdefault(key,[]).append({'source_url':row['source_url'],'source_case_id':row['source_case_id'],
                              'source_published_date':row['source_published_date'],'observed_at':row['observed_at']})
            if key not in seen or row['observed_at']<seen[key]['observed_at']:seen[key]=row
    records=[]
    for key,row in seen.items():
        item=prepare_record(row);item['source_references']=references[key]
        item['earliest_listed_publication_date']=min(r['source_published_date'] for r in references[key])
        records.append(item)
    return {'schema':'easyk-public-events-v1','generated_at':datetime.now(TZ).isoformat(),
            'articles':len(state['articles']),'article_cases':sum(len(a['records']) for a in state['articles'].values()),
            'distinct_events':len(records),'forward_timing_candidates':sum(r['timing_status']=='observed_before_entry_deadline' for r in records),
            'tournament_gate_eligible':sum(r['gate_eligible'] for r in records),
            'records':sorted(records,key=lambda r:(r['trigger_date'],r['event_name']))}


def _fetch(url):
    parsed=urlparse(url)
    if parsed.scheme!='https' or parsed.netloc!='easyk.work' or not (parsed.path=='/reviews' or re.fullmatch(r'/articles/weekly-review-\d{4}-\d{2}-\d{2}',parsed.path)):
        raise SourceError('URL outside the permitted public pages')
    try:
        response=requests.get(url,headers=HEADERS,timeout=(8,20),allow_redirects=False);response.raise_for_status()
        if response.status_code!=200:raise SourceError('public page redirected or unavailable')
        return response.text,datetime.now(TZ)
    except requests.RequestException as exc:raise SourceError('public page unavailable') from exc


def _check_robots():
    try:
        response=requests.get(BASE+'/robots.txt',headers=HEADERS,timeout=(8,20));response.raise_for_status()
        parser=RobotFileParser();parser.parse(response.text.splitlines())
        if not parser.can_fetch(HEADERS['User-Agent'],BASE+'/reviews') or not parser.can_fetch(HEADERS['User-Agent'],BASE+'/articles/weekly-review-2026-11-01'):
            raise SourceError('robots.txt does not permit public review ingestion')
    except requests.RequestException as exc:raise SourceError('robots.txt unavailable') from exc


def _write(path,obj):
    temporary=path.with_suffix(path.suffix+'.tmp')
    temporary.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    temporary.replace(path)


def backfill_august():
    """Add the two 2026 August reviews discovered on public index page two."""
    if not STATE.exists():raise SourceError('initial weekly backfill is required first')
    state=json.loads(STATE.read_text(encoding='utf8'))
    wanted={BASE+'/articles/weekly-review-2026-08-09', BASE+'/articles/weekly-review-2026-08-02'}
    missing=wanted-set(state['articles'])
    if not missing:return {'status':'already_collected','new_articles':0}
    _check_robots();html,_=_fetch(BASE+'/reviews?page=2');index=Page();index.feed(html)
    if not missing.issubset(set(index.links)):raise SourceError('August articles not found on public index page two')
    for url in index.links:
        if url not in missing:continue
        time.sleep(PAUSE_SECONDS);html,observed=_fetch(url);records=parse_article(html,url,observed)
        state['articles'][url]={'source_published_date':records[0]['source_published_date'],
                                'observed_at':observed.isoformat(),'records':records}
        _write(STATE,state)
    output=build_output(state);_write(DATA/'events.json',output)
    return {'status':'completed','new_articles':len(missing),'articles':output['articles'],
            'article_cases':output['article_cases'],'distinct_events':output['distinct_events'],
            'forward_timing_candidates':output['forward_timing_candidates'],
            'tournament_gate_eligible':output['tournament_gate_eligible'],'output':str(DATA/'events.json')}


def weekly(backfill=False):
    """Fetch new public review pages once per ISO week; return actual coverage."""
    DATA.mkdir(exist_ok=True)
    state=json.loads(STATE.read_text(encoding='utf8')) if STATE.exists() else {'articles':{},'last_weekly_success':None}
    now=datetime.now(TZ);week=f'{now.isocalendar().year}-W{now.isocalendar().week:02d}'
    if state['last_weekly_success']==week:
        return {'status':'already_collected_this_week','week':week,'new_articles':0}
    _check_robots()
    html,index_observed=_fetch(BASE+'/reviews');page=Page();page.feed(html)
    links=list(dict.fromkeys(page.links))[:12]
    if not links:raise SourceError('review index has no weekly article links')
    new=0
    for url in links:
        if url in state['articles']:continue
        time.sleep(PAUSE_SECONDS)
        html,observed=_fetch(url);records=parse_article(html,url,observed)
        state['articles'][url]={'source_published_date':records[0]['source_published_date'],
                                'observed_at':observed.isoformat(),'records':records}
        new+=1
        _write(STATE,state)
    # Backfill seeds the weekly cursor: the first ordinary scheduled call is next ISO week.
    output=build_output(state)
    _write(DATA/'events.json',output)
    state['last_weekly_success']=week;state['last_index_observed_at']=index_observed.isoformat()
    _write(STATE,state)
    return {'status':'completed','week':week,'new_articles':new,'articles':output['articles'],
            'article_cases':output['article_cases'],'distinct_events':output['distinct_events'],'forward_timing_candidates':output['forward_timing_candidates'],
            'tournament_gate_eligible':output['tournament_gate_eligible'],'output':str(DATA/'events.json')}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--backfill',action='store_true');parser.add_argument('--backfill-august',action='store_true');args=parser.parse_args()
    print(json.dumps(backfill_august() if args.backfill_august else weekly(backfill=args.backfill),ensure_ascii=False))
