"""Prepare or read one explicit QQ-export batch; never advance learning cursors.

No networking, collector, account, model call, source execution or global scan.
Preparation and first-frame extraction do not certify semantic reading.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
from datetime import datetime, timezone

MAX_BYTES=64*1024*1024
J_UID='u_y3zSTwG2cZaAx40SC9cebg'
J_UIN='2694425569'
IMAGE_FILE_SUFFIXES=frozenset({'.jpg','.jpeg','.jpe','.jfif','.png','.apng','.gif','.webp','.bmp','.tif','.tiff','.ico','.avif'})


def fingerprint(value):
    raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def bounded_bytes(path):
    path=Path(path)
    if path.stat().st_size>MAX_BYTES:raise ValueError('INPUT_EXCEEDS_64_MIB')
    raw=path.read_bytes()
    if len(raw)>MAX_BYTES:raise ValueError('INPUT_EXCEEDS_64_MIB')
    return raw


def write_new_bytes(path,raw):
    path=Path(path)
    if path.is_symlink():raise ValueError('OUTPUT_LINK_REJECTED')
    path=path.resolve();parent=path.parent.resolve(strict=True)
    if path.exists():raise FileExistsError('OUTPUT_ALREADY_EXISTS')
    fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',suffix='.tmp',dir=parent)
    temporary=Path(name).resolve()
    assert temporary.parent==parent and path.parent==parent
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        # A complete file becomes visible without replacing an existing name.
        os.link(temporary,path)
    finally:
        temporary.unlink(missing_ok=True)


def verified_prefix(messages,source,previous,cache):
    if previous is None:return 0,[],None
    path=Path(previous).resolve(strict=True);head=path;seen=set();visited=set();chain=[]
    while True:
        if path in visited:raise ValueError('COVERAGE_CHAIN_CYCLE')
        visited.add(path);raw=bounded_bytes(path);value=json.loads(raw)
        cache[path]=(value,fingerprint(raw))
        if value['source']['sha256']!=source['sha256']:raise ValueError('COVERAGE_SOURCE_MISMATCH')
        for item in value['actualParentContexts']:
            ordinal=item['ordinal']
            if type(ordinal) is not int or not 0<=ordinal<len(messages) or ordinal in seen:
                raise ValueError('COVERAGE_ORDINAL_INVALID_OR_OVERLAPPING')
            if fingerprint(messages[ordinal])!=item['fullOriginalMessageSHA256']:
                raise ValueError('COVERAGE_MESSAGE_HASH_MISMATCH')
            if str(messages[ordinal]['id'])!=str(item['id']):raise ValueError('COVERAGE_MESSAGE_ID_MISMATCH')
            seen.add(ordinal)
        chain.append(dict(path=str(path),sha256=fingerprint(raw),parents=len(value['actualParentContexts'])))
        ref=value.get('priorCoverage')
        if not ref:break
        path=Path(ref['path']).resolve(strict=True)
        if path in visited:raise ValueError('COVERAGE_CHAIN_CYCLE')
        if fingerprint(bounded_bytes(path))!=ref['sha256']:raise ValueError('COVERAGE_LINK_HASH_MISMATCH')
    first=cache[head][0];start=first['nextUnread']['ordinal']
    if type(start) is not int or seen!=set(range(start)):raise ValueError('COVERAGE_PREFIX_GAP')
    if start<len(messages) and str(messages[start]['id'])!=str(first['nextUnread']['id']):
        raise ValueError('NEXT_UNREAD_ID_MISMATCH')
    return start,chain,dict(path=str(head),sha256=cache[head][1])


def prior_media_view(coverage_path,sha256,cache,visited=None,expected_coverage_sha256=None):
    visited=set() if visited is None else visited
    path=Path(coverage_path).resolve()
    if path in visited or len(visited)>=32:return None
    visited.add(path)
    if path not in cache:
        # Only the verified parent chain may provide an unbound cache root.
        if expected_coverage_sha256 is None:return None
        try:
            raw=bounded_bytes(path);cache[path]=(json.loads(raw),fingerprint(raw))
        except (OSError,ValueError):return None
    value,digest=cache[path]
    if expected_coverage_sha256 is not None and digest!=expected_coverage_sha256:
        raise ValueError('MEDIA_COVERAGE_LINK_HASH_MISMATCH')
    for item in value.get('media',[]):
        if item.get('sha256')!=sha256:continue
        if item.get('actuallyViewed'):
            return dict(coverage=str(path),coverageSHA256=digest,scope=item.get('scope'),preview=item.get('preview'),path=item.get('path'))
        ref=item.get('reuse')
        if ref and ref.get('coverage'):
            expected=ref.get('coverageSHA256')
            if not isinstance(expected,str) or not re.fullmatch('[0-9a-f]{64}',expected):
                raise ValueError('MEDIA_COVERAGE_LINK_HASH_REQUIRED')
            found=prior_media_view(ref['coverage'],sha256,cache,visited,expected)
            if found:return found
    return None


def is_j(sender):
    uid=sender.get('uid')==J_UID;uin=str(sender.get('uin'))==J_UIN
    if sender.get('uid') and sender.get('uin') and uid!=uin:raise ValueError('J_IDENTITY_FIELDS_CONFLICT')
    return uid or uin


def _handoff_export(path):
    path=Path(path).resolve(strict=True);raw=bounded_bytes(path);value=json.loads(raw)
    messages=value['messages'];info=value.get('chatInfo') or {}
    if not isinstance(messages,list) or not messages:raise ValueError('NONEMPTY_MESSAGES_ARRAY_REQUIRED')
    if not isinstance(info,dict) or info.get('type')!='group' or not info.get('peerUid'):
        raise ValueError('CHAT_IDENTITY_REQUIRED')
    identifiers=[str(m['id']) for m in messages]
    if len(set(identifiers))!=len(identifiers):raise ValueError('SOURCE_MESSAGE_IDS_NOT_UNIQUE')
    source=dict(path=str(path),bytes=len(raw),sha256=fingerprint(raw),parents=len(messages))
    return messages,source,dict(type=info['type'],peerUid=str(info['peerUid']))


def _handoff_boundary(message):
    try:
        seq=str(message['seq'])
        if not re.fullmatch('[0-9]+',seq):raise ValueError()
        time=datetime.fromisoformat(message['time'].replace('Z','+00:00'))
        if time.utcoffset() is None:raise ValueError()
        return int(seq),time
    except (KeyError,TypeError,ValueError,AttributeError):
        raise ValueError('BOUNDARY_FIELDS_UNSUPPORTED') from None


def handoff_source(source_path,previous_coverage,output,allow_gap=False):
    """Carry verified overlap and media references, without reading new text."""
    head=Path(previous_coverage).resolve(strict=True);head_raw=bounded_bytes(head);previous=json.loads(head_raw)
    old,old_source,identity=_handoff_export(previous['source']['path'])
    if old_source!=previous['source']:raise ValueError('OLD_SOURCE_CHANGED')
    cache={};end,chain,_=verified_prefix(old,old_source,head,cache)
    if end!=len(old) or previous.get('sourceEOF') is not True:raise ValueError('OLD_SOURCE_NOT_FULLY_READ')
    messages,source,new_identity=_handoff_export(source_path)
    if source['sha256']==old_source['sha256']:raise ValueError('DIFFERENT_SOURCE_REQUIRED')
    if identity!=new_identity:raise ValueError('CHAT_IDENTITY_MISMATCH')
    old_positions={str(m['id']):i for i,m in enumerate(old)};mapping=[]
    for ordinal,message in enumerate(messages):
        identifier=str(message['id'])
        if identifier not in old_positions:continue
        if ordinal!=len(mapping):raise ValueError('CROSS_SOURCE_NON_PREFIX_OVERLAP')
        old_ordinal=old_positions[identifier];digest=fingerprint(message)
        if digest!=fingerprint(old[old_ordinal]):raise ValueError('CROSS_SOURCE_MESSAGE_CHANGED')
        mapping.append(dict(newOrdinal=ordinal,oldOrdinal=old_ordinal,id=identifier,fullOriginalMessageSHA256=digest))
    inherited=len(mapping)
    if [x['oldOrdinal'] for x in mapping]!=list(range(len(old)-inherited,len(old))):
        raise ValueError('CROSS_SOURCE_OVERLAP_NOT_SUFFIX')
    boundary=dict(status='EXACT_SUFFIX_PREFIX' if inherited else 'DISJOINT_FORWARD_EXPORT_GAP_UNKNOWN',
        inheritedParents=inherited,missingMessageCount=None)
    if inherited<len(messages):
        old_seq,old_time=_handoff_boundary(old[-1]);new_seq,new_time=_handoff_boundary(messages[inherited])
        # Exact overlap anchors source order; QQ system records may share a seq.
        if new_seq<old_seq or (new_seq==old_seq and not inherited) or new_time<old_time:
            raise ValueError('CROSS_SOURCE_NOT_FORWARD')
        edge=lambda m:{k:m[k] for k in ('id','seq','time')}
        boundary.update(oldTail=edge(old[-1]),firstUnread=edge(messages[inherited]),
            sequenceRelation='EQUAL_WITH_EXACT_OVERLAP' if new_seq==old_seq else 'INCREASING',
            sequenceSlotsBetween=max(new_seq-old_seq-1,0),elapsedSeconds=(new_time-old_time).total_seconds())
    if not inherited and not allow_gap:raise ValueError('CROSS_SOURCE_GAP_ACK_REQUIRED')
    # Only same-source chain entries nominate media. A referenced view proves
    # that one digest; its unrelated sibling records are outside this handoff.
    catalog={};roots=list(cache)
    if len(cache)>128:raise ValueError('MEDIA_COVERAGE_CATALOG_EXCEEDS_128_FILES')
    for path in roots:
        for item in cache[path][0].get('media',[]):
            digest=item.get('sha256')
            if not digest or digest in catalog:continue
            found=prior_media_view(path,digest,cache)
            if len(cache)>128:raise ValueError('MEDIA_COVERAGE_CATALOG_EXCEEDS_128_FILES')
            if found:catalog[digest]=dict(sha256=digest,actuallyViewed=False,
                scope='INHERITED_MEDIA_CATALOG_NOT_NEW_SOURCE_MESSAGE_RESOURCE',reuse=found)
    contexts=[dict(ordinal=i,id=str(m['id']),seq=str(m['seq']),fullOriginalMessageSHA256=fingerprint(m))
        for i,m in enumerate(messages[:inherited])]
    j=sum(is_j(m.get('sender') or {}) for m in messages[:inherited])
    systems=sum(bool(m.get('system')) for m in messages[:inherited])
    n=messages[inherited] if inherited<len(messages) else None
    next_unread=dict(ordinal=inherited,id=str(n['id']) if n else None,
        seq=str(n['seq']) if n else None,sourceTime=n['time'] if n else None,sourceEOF=n is None)
    value=dict(schema='CHAT_CROSS_SOURCE_HANDOFF_V1',source=source,priorCoverage=None,range=[0,inherited],
        actualParentContexts=contexts,actualParentsRead=inherited,actualNewParentsRead=0,carriedAlreadyReadParents=inherited,
        sameSourceContiguousParentsRead=inherited,sameSourceNonSystemParents=inherited-systems,
        sameSourceSystemParents=systems,sameSourceJParents=j,JParents=j,systemParents=systems,media=list(catalog.values()),
        crossSourceInheritance=dict(oldCoveragePath=str(head),oldCoverageSHA256=fingerprint(head_raw),oldSource=old_source,
            chatIdentity=identity,mapping=mapping,boundary=boundary,allowGapExplicit=bool(allow_gap),
            previousSameSourceChainFiles=len(chain),checkedCoverageFiles=len(cache)),
        nextUnread=next_unread,sourceEOF=n is None,historicalNotBlind=True,producerCursorTouched=False,
        globalProjectUniqueClaimed=False,newMediaViewsClaimed=0,createdUTC=datetime.now(timezone.utc).isoformat())
    write_new_bytes(output,json.dumps(value,ensure_ascii=False,indent=2).encode('utf-8'))
    return dict(output=str(Path(output).resolve()),sha256=fingerprint(bounded_bytes(output)),
        inheritedParents=inherited,newSemanticParentsRead=0,inheritedMediaCatalogEntries=len(catalog),
        boundary=boundary,nextUnread=next_unread,producerCursorTouched=False)


def prepare_read_batch(source_path,previous_coverage,media_root,output,limit=120):
    if type(limit) is not int or not 1<=limit<=500:raise ValueError('BATCH_LIMIT_1_TO_500_REQUIRED')
    source_path=Path(source_path).resolve(strict=True);raw=bounded_bytes(source_path)
    messages=json.loads(raw)['messages']
    if not isinstance(messages,list):raise ValueError('MESSAGES_ARRAY_REQUIRED')
    source=dict(path=str(source_path),bytes=len(raw),sha256=fingerprint(raw),parents=len(messages))
    cache={};start,chain,prior=verified_prefix(messages,source,previous_coverage,cache)
    if start>=len(messages):raise ValueError('NO_UNREAD_PARENTS')
    stop=min(start+limit,len(messages));root=Path(media_root).resolve(strict=True)
    prior_views={}
    for path,(value,_) in list(cache.items()):
        for item in value.get('media',[]):
            digest=item.get('sha256')
            if digest and digest not in prior_views:
                found=prior_media_view(path,digest,cache)
                if found:prior_views[digest]=found
    rows=[];parents=[];media=[];other=[];ids={str(m['id']) for m in messages[:start]};batch_media={}
    for ordinal in range(start,stop):
        message=messages[ordinal];sender=message.get('sender') or {};content=message.get('content') or {}
        if not isinstance(sender,dict) or not isinstance(content,dict):raise ValueError('EXPORT_RECORD_SHAPE_UNSUPPORTED')
        identifier=str(message['id'])
        if identifier in ids:raise ValueError('PREVIOUS_OR_BATCH_MESSAGE_ID_OVERLAP')
        ids.add(identifier)
        row=dict(ordinal=ordinal,id=identifier,seq=str(message['seq']),sourceTime=message['time'],
            sender=sender.get('groupCard') or sender.get('name'),isJ=is_j(sender),system=bool(message.get('system')),
            text=content.get('text',''),elements=content.get('elements',[]),resources=content.get('resources',[]))
        rows.append(row);parents.append(dict(ordinal=ordinal,id=identifier,seq=row['seq'],fullOriginalMessageSHA256=fingerprint(message)))
        for ref in row['resources']:
            base=dict(ordinal=ordinal,seq=row['seq'],reference=ref)
            local=ref.get('localPath')
            file_image=(ref.get('type')=='file' and isinstance(local,str) and
                Path(local).suffix.lower() in IMAGE_FILE_SUFFIXES)
            if not local or (ref.get('type')!='image' and not file_image):
                other.append(dict(base,status='NON_IMAGE_OR_NO_PATH'));continue
            path=(root/local).resolve()
            if not path.is_relative_to(root):raise ValueError('MEDIA_PATH_ESCAPES_ROOT')
            if not path.is_file():other.append(dict(base,status='MISSING'));continue
            from PIL import Image
            b=bounded_bytes(path);native=re.sub('[^0-9a-f]','',Path(ref.get('filename','')).stem.lower())
            try:
                with Image.open(io.BytesIO(b)) as image:
                    properties=dict(format=image.format,size=list(image.size),frames=getattr(image,'n_frames',1))
            except (OSError,ValueError):other.append(dict(base,status='IMAGE_METADATA_UNREADABLE'));continue
            digest=fingerprint(b);item=dict(base,path=str(path),bytes=len(b),sha256=digest,md5=hashlib.md5(b).hexdigest(),
                nativeMd5MatchAfterFilenameNormalization=len(native)==32 and hashlib.md5(b).hexdigest()==native,
                actuallyViewed=False,actualNewViewNeeded=digest not in prior_views and digest not in batch_media,**properties)
            if digest in prior_views:item['reuse']=prior_views[digest]
            elif digest in batch_media:item['sameBatchFirstMediaIndex']=batch_media[digest]
            batch_media.setdefault(digest,len(media));media.append(item)
    payload=dict(source=source,priorCoverage=prior,verifiedCoverageChain=chain,verifiedPriorParents=start,
        preparedRange=[start,stop],contexts=parents,rows=rows,media=media,otherResources=other,
        preparedNotActuallyReadYet=True,producerCursorTouched=False,historicalNotBlind=True,globalProjectUniqueClaimed=False,
        createdUTC=datetime.now(timezone.utc).isoformat(),coverageFilesRead=len(cache))
    envelope=dict(schema='CHAT_READ_BATCH_V1',payload=payload,sha256=fingerprint(payload))
    write_new_bytes(output,json.dumps(envelope,ensure_ascii=False,indent=2).encode('utf-8'))
    return dict(output=str(Path(output).resolve()),batchSHA256=envelope['sha256'],range=[start,stop],parents=len(rows),
        J=sum(r['isJ'] for r in rows),systems=sum(r['system'] for r in rows),coverageFilesRead=len(cache),
        newMedia=[dict(index=i,seq=m['seq'],path=m['path'],format=m['format'],frames=m['frames']) for i,m in enumerate(media) if m['actualNewViewNeeded']],
        reusedReferences=sum('reuse' in m for m in media),preparedNotActuallyReadYet=True)


def load_read_batch(path):
    value=json.loads(bounded_bytes(path));payload=value['payload']
    if value.get('schema')!='CHAT_READ_BATCH_V1' or value.get('sha256')!=fingerprint(payload):raise ValueError('BATCH_INTEGRITY_FAILURE')
    source=payload['source']
    if fingerprint(bounded_bytes(source['path']))!=source['sha256']:raise ValueError('PREPARED_SOURCE_CHANGED')
    return payload


def read_batch_contexts(path,start,stop):
    payload=load_read_batch(path);lo,hi=payload['preparedRange']
    if not lo<=start<stop<=hi:raise ValueError('READ_RANGE_OUTSIDE_BATCH')
    allowed={'type','data','text','content','senderName','senderId','sender','name','seq','time','timestamp',
             'messageId','referencedMessageId','id','elements','previewElements',
             'title','summary','preview','messageCount','messages'}
    def safe(value):
        if isinstance(value,dict):return {k:safe(v) for k,v in value.items() if k in allowed}
        if isinstance(value,list):return [safe(v) for v in value]
        if isinstance(value,str):
            value=re.sub(r'https?://\S+','<URL省略>',value)
            return re.sub(r'(?i)(?:sk-|em_|mkt_)[A-Za-z0-9_-]{12,}','[认证串已隐藏]',value)
        return value
    def project_element(element):
        projected=safe(element)
        if element.get('type')=='forward':
            data=element.get('data');children=data.get('messages') if isinstance(data,dict) else None
            projected['forwardedContentBoundary']=dict(
                messagesShape='PRESENT_LIST' if isinstance(children,list) else 'ABSENT_OR_UNSUPPORTED',
                projectedChildren=len(children) if isinstance(children,list) else None,
                senderIdentityVerified=False,childrenCountedAsParents=False,nestedMediaPrepared=False,
                projectionIsNotLearningCoverage=True)
        return projected
    for row in payload['rows']:
        if start<=row['ordinal']<stop:
            result={k:row[k] for k in ('ordinal','id','seq','sourceTime','sender','isJ','system','text')}
            result['sender']=safe(result['sender'])
            result['text']=safe(result['text'])
            result['repliesOrForwards']=[project_element(e) for e in row['elements'] if e.get('type') in ('reply','forward')]
            yield result


def preview_first_frame(batch_path,index,output):
    payload=load_read_batch(batch_path)
    if type(index) is not int or not 0<=index<len(payload['media']):raise ValueError('MEDIA_INDEX_INVALID')
    item=payload['media'][index];raw=bounded_bytes(item['path'])
    if fingerprint(raw)!=item['sha256']:raise ValueError('PREPARED_MEDIA_CHANGED')
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as image:
        image.seek(0);buffer=io.BytesIO();image.convert('RGBA').save(buffer,format='PNG')
    b=buffer.getvalue();write_new_bytes(output,b)
    return dict(path=str(Path(output).resolve()),sha256=fingerprint(b),sourceMediaIndex=index,sourceSHA256=item['sha256'],
        frameIndex=0,actuallyViewed=False,learningCoverageNotChanged=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    prepare=sub.add_parser('prepare');prepare.add_argument('--source',required=True);prepare.add_argument('--previous')
    prepare.add_argument('--media-root',required=True);prepare.add_argument('--out',required=True);prepare.add_argument('--limit',type=int,default=120)
    handoff=sub.add_parser('handoff');handoff.add_argument('--source',required=True);handoff.add_argument('--previous',required=True)
    handoff.add_argument('--out',required=True);handoff.add_argument('--allow-gap',action='store_true')
    read=sub.add_parser('read');read.add_argument('batch');read.add_argument('start',type=int);read.add_argument('stop',type=int)
    preview=sub.add_parser('preview');preview.add_argument('batch');preview.add_argument('--index',type=int,required=True);preview.add_argument('--out',required=True)
    args=parser.parse_args()
    if args.command=='prepare':
        print(json.dumps(prepare_read_batch(args.source,args.previous,args.media_root,args.out,args.limit),ensure_ascii=False))
    elif args.command=='handoff':
        print(json.dumps(handoff_source(args.source,args.previous,args.out,args.allow_gap),ensure_ascii=False))
    elif args.command=='read':
        for row in read_batch_contexts(args.batch,args.start,args.stop):print(json.dumps(row,ensure_ascii=False))
    else:print(json.dumps(preview_first_frame(args.batch,args.index,args.out),ensure_ascii=False))
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except (OSError,ValueError,KeyError,TypeError) as error:
        print(json.dumps(dict(error=type(error).__name__,reason=str(error)),ensure_ascii=False));raise SystemExit(2)
