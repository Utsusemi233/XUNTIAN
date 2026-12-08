"""Bounded actor or group-window packets from existing exports; never collection.

Preserve versions and source/collection clocks. Text projections and media
references are preparation, not semantic or pixel learning coverage.
"""
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import re
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit
import xml.etree.ElementTree as ET

WORKSPACE=Path(__file__).resolve().parents[1]
SOURCE_HOME=WORKSPACE/'private/data_feeds/wechat'
GROUPS={'yangshen','xueqiu_retail','xiaomi_hstech','weiping_chat','weiping_share'}
TZ=timezone(timedelta(hours=8))
FIELDS=('group_key','group_id','shard','local_id','server_id','version_hash',
        'source_ts','source_time_local','sender_username','sender_name','msg_type','first_obtained_at')
PARENT_FIELDS=('group_key','group_id','shard','local_id','server_id')
MAX_MEDIA_INDEX_BYTES=32*1024*1024
MAX_ARTICLE_BYTES=8*1024*1024
AUTH_TOKEN_RE=re.compile(r'(?i)(?:sk-|em_|mkt_)[A-Za-z0-9_-]{12,}')

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def bound_time(value):
    if type(value) is not str:
        raise ValueError('EXPLICIT_LOCAL_DATE_OR_AWARE_TIME_REQUIRED')
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        return datetime.combine(date.fromisoformat(value),time(),TZ)
    stamp=datetime.fromisoformat(value)
    if stamp.utcoffset()!=timedelta(hours=8):
        raise ValueError('EXPLICIT_UTC_PLUS_08_WINDOW_REQUIRED')
    return stamp

def clean(text):
    text=re.sub(r'https?://[^\s<>]+','[链接未打开]',text or '')
    # Labels can touch a token: Chinese characters are also Unicode word
    # characters, so a word-boundary requirement leaves those shapes visible.
    return AUTH_TOKEN_RE.sub('[认证串已隐藏]',text)


def public_wechat_article_url(value):
    """Project public article identity; omit share tracking and private fields."""
    try:
        parts=urlsplit(value)
        if (parts.scheme not in ('http','https') or parts.hostname!='mp.weixin.qq.com' or
                parts.username is not None or parts.password is not None or
                parts.port not in (None,80 if parts.scheme=='http' else 443)):
            return None
        if re.fullmatch(r'/s/[A-Za-z0-9_-]{5,128}',parts.path):
            if not AUTH_TOKEN_RE.search(parts.path):
                return 'https://mp.weixin.qq.com'+parts.path
            return None
        if parts.path!='/s':
            return None
        patterns={'__biz':r'[A-Za-z0-9+/]+={0,2}','mid':r'\d{1,30}',
                  'idx':r'\d{1,3}','sn':r'[0-9a-fA-F]{32}'}
        identity={}
        for key,item in parse_qsl(parts.query,keep_blank_values=True):
            if key in patterns:
                if key in identity or not re.fullmatch(patterns[key],item):
                    return None
                identity[key]=item
        if set(identity)!=set(patterns):
            return None
        return 'https://mp.weixin.qq.com/s?'+urlencode([(k,identity[k]) for k in patterns])
    except ValueError:
        return None


def project_links(raw):
    """Read only this row's links_json; unresolved URLs stay in the source DB."""
    if raw is None:
        return None,{'status':'UNAVAILABLE_NOT_ZERO_LINKS'}
    evidence={'rawSHA256':sha(raw.encode('utf-8'))}
    try:
        values=json.loads(raw)
        if type(values) is not list or any(type(v) is not str for v in values):
            raise ValueError('STRING_LIST_REQUIRED')
    except (ValueError,TypeError):
        return None,dict(evidence,status='INVALID_LINKS_JSON')
    refs=[]
    for position,value in enumerate(values):
        canonical=public_wechat_article_url(value)
        refs.append({'sourcePosition':position,'sourceUrlSHA256':sha(value.encode('utf-8')),
                     'kind':'PUBLIC_WECHAT_ARTICLE' if canonical else 'UNPROJECTED_SOURCE_LINK',
                     'canonicalPublicUrl':canonical,'openedThisRun':False})
    return refs,dict(evidence,status='READ',declaredLinks=len(values))

def project_text(text,depth=0):
    text=text or ''
    start=re.search(r'<(?:\?xml\b|msg\b|appmsg\b)',text)
    if not start:
        unknown=re.search(r'<[!?/]?[A-Za-z_][^>]*>',text)
        return clean(text[:unknown.start()])+'[结构未展开]' if unknown else clean(text)
    prefix=clean(text[:start.start()])
    if depth>=2:
        return prefix+'[嵌套结构未展开]'
    try:
        node=ET.fromstring(text[start.start():])
    except ET.ParseError:
        return prefix+'[结构解析失败，原件保留未读]'
    selected=[]
    for tag in ('title','des'):
        for item in node.findall('.//'+tag):
            if item.text:
                selected.append(tag+': '+project_text(item.text,depth+1))
    for item in node.findall('.//refermsg/content'):
        if item.text:
            selected.append('引用: '+project_text(item.text,depth+1))
    body='\n'.join(dict.fromkeys(selected)) or '[无已选文本，原结构未读]'
    return (prefix+'\n' if prefix else '')+body

def stat_signature(path):
    st=path.stat()
    return (st.st_size,st.st_mtime_ns,st.st_ctime_ns)


class ArticleTextProjection(HTMLParser):
    """Extract the stored article container without rendering or following URLs."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.matches=0
        self.active=False
        self.closed=False
        self.root_tag=None
        self.depth=0
        self.suppressed=0
        self.parts=[]
        self.images=0
        self.links=0
        self.media=0

    def handle_starttag(self,tag,attrs):
        attributes=dict(attrs)
        if attributes.get('id')=='js_content':
            self.matches+=1
            if self.matches!=1 or tag in ('script','style','img','br','meta','link'):
                raise ValueError('ARTICLE_BODY_CONTAINER_AMBIGUOUS')
            self.active=True
            self.root_tag=tag
            self.depth=1
            return
        if not self.active:
            return
        if tag==self.root_tag:
            self.depth+=1
        if tag in ('script','style'):
            self.suppressed+=1
        if self.suppressed:
            return
        if tag=='img':
            self.images+=1
            self.parts.append('[图片引用，未看]')
        elif tag=='a':
            self.links+=1
        elif tag in ('video','audio','iframe','mpvideo','mp-common-videosnap','mp-common-videostream'):
            self.media+=1
            self.parts.append('[媒体引用，未打开]')
        if tag in ('p','div','section','article','li','br','h1','h2','h3','h4','tr'):
            self.parts.append('\n')

    def handle_endtag(self,tag):
        if not self.active:
            return
        if self.suppressed:
            if tag in ('script','style'):
                self.suppressed-=1
        else:
            if tag=='a':
                self.parts.append(' [链接未打开] ')
            if tag in ('p','div','section','article','li','h1','h2','h3','h4','tr'):
                self.parts.append('\n')
        if tag==self.root_tag:
            self.depth-=1
            if self.depth==0:
                self.active=False
                self.closed=True

    def handle_data(self,data):
        if self.active and not self.suppressed:
            self.parts.append(data)


def article_file(snapshot,asset,extension):
    if (type(asset) is not dict or type(asset.get('path')) is not str or
            type(asset.get('sha256')) is not str or not re.fullmatch('[0-9a-f]{64}',asset['sha256'])):
        raise ValueError('ARTICLE_FILE_IDENTITY_REQUIRED')
    root=(snapshot/'article_files').resolve(strict=True)
    candidate=snapshot/asset['path']
    path=candidate.resolve(strict=True)
    if (not root.is_relative_to(snapshot) or candidate.is_symlink() or
            not path.is_relative_to(root) or path.suffix.lower()!=extension or not path.is_file()):
        raise ValueError('ARTICLE_FILE_OUTSIDE_EXPECTED_DIRECTORY')
    before=stat_signature(path)
    if before[0]>MAX_ARTICLE_BYTES:
        raise ValueError('ARTICLE_FILE_TOO_LARGE')
    with path.open('rb') as stream:
        raw=stream.read(MAX_ARTICLE_BYTES+1)
    if len(raw)>MAX_ARTICLE_BYTES or before!=stat_signature(path):
        raise ValueError('ARTICLE_FILE_CHANGED_OR_TOO_LARGE')
    if sha(raw)!=asset['sha256']:
        raise ValueError('ARTICLE_FILE_HASH_MISMATCH')
    return raw,{'path':str(path),'bytes':len(raw),'sha256':sha(raw),'beforeAfterStatStable':True}


def prepare_article_read(snapshot,body_sha256):
    """Prepare one index-bound local HTML body; no download or learning claim."""
    snapshot=Path(snapshot).resolve(strict=True)
    if type(body_sha256) is not str or not re.fullmatch('[0-9a-fA-F]{64}',body_sha256):
        raise ValueError('ONE_ARTICLE_MARKDOWN_SHA256_REQUIRED')
    body_sha256=body_sha256.lower()
    index=snapshot/'articles.json'
    before=stat_signature(index)
    if before[0]>MAX_ARTICLE_BYTES:
        raise ValueError('ARTICLE_INDEX_TOO_LARGE')
    with index.open('rb') as stream:
        raw=stream.read(MAX_ARTICLE_BYTES+1)
    if len(raw)>MAX_ARTICLE_BYTES or before!=stat_signature(index):
        raise ValueError('ARTICLE_INDEX_CHANGED_OR_TOO_LARGE')
    entries=json.loads(raw.decode('utf-8-sig'))
    if type(entries) is not list:
        raise ValueError('ARTICLE_INDEX_LIST_REQUIRED')
    selected=[]
    for position,entry in enumerate(entries):
        if type(entry) is not dict or type(entry.get('local_files')) is not list:
            continue
        matching=[a for a in entry['local_files'] if type(a) is dict and
                  a.get('sha256')==body_sha256 and type(a.get('path')) is str and
                  Path(a['path']).suffix.lower()=='.md']
        if matching:
            selected.append((position,entry,matching))
    if len(selected)!=1 or len(selected[0][2])!=1:
        raise ValueError('ONE_ARTICLE_INDEX_MATCH_REQUIRED')
    position,entry,markdown=selected[0]
    if entry.get('body_obtained') is not True:
        raise ValueError('ARTICLE_BODY_NOT_RECORDED_OBTAINED')
    html=[a for a in entry['local_files'] if type(a) is dict and type(a.get('path')) is str
          and Path(a['path']).suffix.lower()=='.html']
    if len(html)!=1:
        raise ValueError('ONE_ARTICLE_HTML_REQUIRED')
    _,markdown_evidence=article_file(snapshot,markdown[0],'.md')
    html_raw,html_evidence=article_file(snapshot,html[0],'.html')
    parser=ArticleTextProjection()
    parser.feed(html_raw.decode('utf-8-sig'))
    parser.close()
    if parser.matches!=1 or not parser.closed or parser.active:
        raise ValueError('ARTICLE_BODY_CONTAINER_MISSING_OR_UNCLOSED')
    text=''.join(parser.parts).replace('\xa0',' ')
    text=re.sub(r'[ \t\r\f\v]+',' ',text)
    text=re.sub(r'\n[ \t]*\n+','\n\n',text).strip()
    text=clean(text)
    if not text:
        raise ValueError('ARTICLE_BODY_TEXT_EMPTY')
    source={k:clean(str(entry[k])) if isinstance(entry.get(k),str) else entry.get(k)
            for k in ('account_name','title','source_push_ts','source','obtained_at','asset_origin_snapshot')}
    return {'schema':'WECHAT_ARTICLE_READ_PACKET_V1','preparedAt':datetime.now(TZ).isoformat(),
        'status':'PREPARED_NOT_SEMANTIC_OR_PIXEL_LEARNING','snapshot':str(snapshot),
        'sourceIndex':{'path':str(index),'bytes':len(raw),'sha256':sha(raw),'recordPosition':position},
        'article':source,'markdown':markdown_evidence,'html':html_evidence,
        'visibleText':text,'visibleTextSHA256':sha(text.encode('utf-8')),
        'references':{'imagesNotOpened':parser.images,'linksNotOpened':parser.links,
                      'recognizedMediaNotOpened':parser.media,'recognizedTagsOnly':True},
        'projectionOnly':True,'browserRendered':False,'scriptsExecuted':False,
        'sourcePushClockMeaning':'exported push clock, not independently verified publication time',
        'semanticRead':False,'pixelsRead':False,'countsAreLearningCoverage':False}

def media_index(snapshot):
    path=snapshot/'media.json'
    if not path.is_file():
        return None,{'status':'MISSING_NOT_ZERO_AVAILABLE','path':str(path)}
    before=stat_signature(path)
    if before[0]>MAX_MEDIA_INDEX_BYTES:
        raise ValueError('MEDIA_INDEX_TOO_LARGE')
    raw=path.read_bytes()
    if before!=stat_signature(path) or len(raw)>MAX_MEDIA_INDEX_BYTES:
        raise ValueError('MEDIA_INDEX_CHANGED_OR_TOO_LARGE')
    body=json.loads(raw.decode('utf-8-sig'))
    if type(body) is not dict or type(body.get('available')) is not list:
        raise ValueError('MEDIA_INDEX_AVAILABLE_LIST_REQUIRED')
    index={}
    for asset in body['available']:
        if type(asset) is dict:
            key=tuple(asset.get(k) for k in PARENT_FIELDS)
            index.setdefault(key,[]).append(asset)
    return index,{'status':'READ','path':str(path),'bytes':len(raw),'sha256':sha(raw)}

def select_media(snapshot,row,index):
    if index is None:
        return None,None
    refs=[]
    rejected=0
    seen=set()
    for asset in index.get(tuple(row[k] for k in PARENT_FIELDS),[]):
        if (asset.get('version_hash')!=row['version_hash'] or
                asset.get('message_binding_status')!='MATCHED_CURRENT_MESSAGE_VERSION'):
            rejected+=1
            continue
        path=asset.get('path')
        digest=asset.get('sha256')
        if type(path) is not str or type(digest) is not str or not re.fullmatch('[0-9a-f]{64}',digest):
            rejected+=1
            continue
        resolved=(snapshot/path).resolve()
        if not resolved.is_relative_to((snapshot/'media').resolve()) or not resolved.is_file():
            rejected+=1
            continue
        if (str(resolved),digest) in seen:
            continue
        seen.add((str(resolved),digest))
        refs.append({k:asset.get(k) for k in ('path','sha256','width','height','quality','obtained_at',
            'status','message_binding_status','native_identity','asset_origin_snapshot')})
        refs[-1].update(absolutePath=str(resolved),assetBytesVerifiedThisRun=False,pixelsRead=False)
    return refs,rejected

def prepare_actor_read(snapshot,group,sender,start,end,limit=120):
    if group not in GROUPS or type(sender) is not str or not sender.strip():
        raise ValueError('EXPLICIT_CONFIGURED_WECHAT_GROUP_AND_ACTOR_REQUIRED')
    return _prepare_window_read(snapshot,group,sender,start,end,limit)


def prepare_context_read(snapshot,group,start,end,limit=120):
    """Keep all speakers in one explicit bounded window, not guessed parents."""
    if group not in GROUPS:
        raise ValueError('EXPLICIT_CONFIGURED_WECHAT_GROUP_REQUIRED')
    return _prepare_window_read(snapshot,group,None,start,end,limit)


def _prepare_window_read(snapshot,group,sender,start,end,limit):
    snapshot=Path(snapshot).resolve(strict=True)
    if type(limit) is not int or not 1<=limit<=300:
        raise ValueError('ROW_LIMIT_1_TO_300_REQUIRED')
    first,last=bound_time(start),bound_time(end)
    if not first<last:
        raise ValueError('POSITIVE_HALF_OPEN_WINDOW_REQUIRED')
    if (snapshot/'.snapshot-blocks.json').exists():
        trusted=Path(r'E:\XUNTIAN\workspace\private\runtime\financial-data-20261022T1343Z\WeChatGroupLearning\snapshot_storage.py')
        spec=importlib.util.spec_from_file_location('trusted_snapshot_storage',trusted)
        helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
        helper.ensure_materialized(snapshot)
    index,index_receipt=media_index(snapshot)
    db=snapshot/'messages.sqlite'
    before=stat_signature(db)
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True)) as con:
        con.row_factory=sqlite3.Row
        con.execute('PRAGMA query_only=ON')
        columns={r['name'] for r in con.execute('PRAGMA table_info(messages)')}
        links_column='links_json' if 'links_json' in columns else 'NULL AS links_json'
        query=('SELECT '+','.join(FIELDS)+',content,'+links_column+' FROM messages '
            'WHERE group_key=? AND source_ts>=? AND source_ts<?')
        params=[group,first.timestamp(),last.timestamp()]
        if sender is not None:
            query+=' AND sender_username=?'
            params.append(sender)
        query+=' ORDER BY source_ts,shard,local_id,version_hash LIMIT ?'
        source=con.execute(query,(*params,limit+1)).fetchall()
    if before!=stat_signature(db):
        raise ValueError('EXPORT_DATABASE_CHANGED_DURING_READ')
    if len(source)>limit:
        raise ValueError('ROW_LIMIT_EXCEEDED_NARROW_WINDOW_NO_SILENT_TRUNCATION')
    rows=[]
    for original in source:
        row={k:original[k] for k in FIELDS}
        row['visibleText']=project_text(original['content']) if row['msg_type'] in ('文本','文件/链接/卡片') else '[媒体占位，未读]'
        row['contentSHA256']=sha((original['content'] or '').encode('utf-8'))
        row['linkReferences'],row['linkEvidence']=project_links(original['links_json'])
        row['mediaReferences'],row['unresolvedMediaCandidates']=select_media(snapshot,row,index)
        row.update(projectionOnly=True,semanticRead=False,pixelsRead=False)
        rows.append(row)
    parents={(r['group_id'],str(r['server_id'])) if r['server_id'] not in (None,'','0',0) else
             (r['group_id'],r['shard'],r['local_id']) for r in rows}
    return {'schema':'WECHAT_ACTOR_READ_PACKET_V1' if sender is not None else 'WECHAT_CONTEXT_READ_PACKET_V1',
        'preparedAt':datetime.now(TZ).isoformat(),
        'status':'PREPARED_NOT_SEMANTIC_OR_PIXEL_LEARNING','snapshot':str(snapshot),
        'scope':{'group':group,'senderUsername':sender,'mode':'ACTOR_WINDOW' if sender is not None else 'GROUP_WINDOW_CONTEXT',
            'startInclusive':first.isoformat(),'endExclusive':last.isoformat(),
            'limit':limit,'order':'source_ts,shard,local_id,version_hash'},
        'databaseEvidence':{'path':str(db),'bytes':before[0],'mtimeNs':before[1],
            'beforeAfterStatStable':True,'fullDatabaseSHA256Computed':False,'sqliteMode':'ro&immutable=1'},
        'mediaIndex':index_receipt,'selectedVersions':len(rows),'distinctParentIdentities':len(parents),
        'countsAreLearningCoverage':False,'sourceClockMeaning':'exported message clock, not market timestamp',
        'firstObtainedMeaning':'export first-observed clock, not proof this researcher knew it then',
        'mediaBytesVerifiedThisRun':0,'rows':rows}

def write_packet(path,packet):
    """Reuse the existing non-overwriting, complete-file publisher unchanged."""
    path=Path(path)
    if path.resolve().is_relative_to(Path(packet['snapshot']).resolve()):
        raise ValueError('OUTPUT_MUST_NOT_MUTATE_SOURCE_EXPORT')
    writer_path=Path(__file__).with_name('prepare_chat_read.py')
    raw=writer_path.read_bytes()
    module=importlib.util.module_from_spec(importlib.util.spec_from_file_location('_wechat_packet_writer',writer_path))
    exec(compile(raw,str(writer_path),'exec'),module.__dict__)
    output=dict(packet,publisher={'path':str(writer_path),'sha256':sha(raw),'function':'write_new_bytes'})
    module.write_new_bytes(path,(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode())

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--snapshot',type=Path,required=True)
    parser.add_argument('--group',choices=sorted(GROUPS))
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--sender')
    mode.add_argument('--context',action='store_true',help='All speakers in the explicit group/time window')
    mode.add_argument('--article-body-sha256',help='Select one stored article by its indexed Markdown SHA256')
    parser.add_argument('--start')
    parser.add_argument('--end')
    parser.add_argument('--limit',type=int,default=120)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(argv)
    if args.article_body_sha256:
        if args.group or args.start or args.end or args.limit!=120:
            parser.error('Article mode uses one body hash; group/time/row-limit selectors are message-only')
    elif not args.group or not args.start or not args.end:
        parser.error('Message mode requires --group, --start and --end')
    snapshot=args.snapshot.resolve(strict=True)
    if snapshot.parent!=SOURCE_HOME.resolve() or not snapshot.name.startswith('wechat-'):
        raise ValueError('EXPLICIT_EXISTING_WECHAT_EXPORT_REQUIRED_NOT_LIVE_CLIENT')
    output=args.output
    if (not output.is_absolute() or not output.resolve().is_relative_to(WORKSPACE.resolve()) or
            output.resolve().is_relative_to(SOURCE_HOME.resolve())):
        raise ValueError('NEW_WORKSPACE_OUTPUT_OUTSIDE_EXPORTS_REQUIRED')
    if output.exists() or output.is_symlink():
        raise FileExistsError('OUTPUT_ALREADY_EXISTS')
    if args.article_body_sha256:
        packet=prepare_article_read(snapshot,args.article_body_sha256)
        write_packet(output,packet)
        print(json.dumps({'output':str(output),'articleTitle':packet['article']['title'],
            'textCharacters':len(packet['visibleText']),'references':packet['references'],
            'semanticRead':False,'pixelsRead':False},ensure_ascii=False))
        return 0
    packet=(prepare_context_read(snapshot,args.group,args.start,args.end,args.limit) if args.context else
            prepare_actor_read(snapshot,args.group,args.sender,args.start,args.end,args.limit))
    write_packet(output,packet)
    print(json.dumps({'output':str(output),'versions':packet['selectedVersions'],
        'parentIdentities':packet['distinctParentIdentities'],'mediaIndexStatus':packet['mediaIndex']['status'],
        'parentsWithReferences':sum(bool(row['mediaReferences']) for row in packet['rows']),
        'semanticRead':False,'pixelsRead':False},ensure_ascii=False))
    return 0

if __name__=='__main__':
    raise SystemExit(main())
