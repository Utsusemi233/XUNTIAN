"""Find bounded receipt candidates for one image hash; never open images.

Recorded flags and text are leads for reading the original observation, not
new visual coverage or the hash-bound QQ reuse certificate.
"""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess

WORKSPACE=Path(__file__).resolve().parents[1]
LOOKUP_HOME=WORKSPACE/'private/supervision'
SCHEMA='VISUAL_OBSERVATION_LOOKUP_V1'
MAX_FILE_BYTES=4*1024*1024
EXCLUDES=('!**/baseline/**','!**/notes_before/**','!**/*待读*.json')
FLAGS=('actuallyViewed','actually_opened','actual_visual_read_this_turn',
       'actual_visual_read','viewed','viewedThisTurn','viewed_this_turn',
       'pixelsRead','target_visual_read','actual_view_in_this_turn')
TEXT_FIELDS=('note','read_scope','observation','finding','interpretation','semantic_status',
             'scope','path','viewed_file','group','group_key','shard','local_id','source_time_local')
_SHARED=None


def shared_tools():
    global _SHARED
    if _SHARED is None:
        modules=[]
        for name in ('prepare_wechat_actor_read','prepare_chat_read'):
            path=Path(__file__).with_name(name+'.py')
            module=importlib.util.module_from_spec(importlib.util.spec_from_file_location('_visual_'+name,path))
            module.__spec__.loader.exec_module(module)
            modules.append(module)
        _SHARED=modules
    return _SHARED


def signature(path):
    stat=path.stat()
    return stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns


def pointer(parts):
    return ''.join('/'+str(part).replace('~','~0').replace('/','~1') for part in parts)


def digest_input(value):
    if type(value) is not str or not re.fullmatch('[0-9a-fA-F]{64}',value):
        raise ValueError('ONE_SHA256_REQUIRED')
    return value.lower()


def context_fields(node):
    clean=shared_tools()[0].clean
    fields={key:node[key] for key in FLAGS if key in node and type(node[key]) in (bool,str,int)}
    for key in TEXT_FIELDS:
        value=node.get(key)
        if type(value) is str:
            text=clean(value)
            fields[key]=text[:400]+('[文字截断]' if len(text)>400 else '')
        elif type(value) in (int,float,bool):
            fields[key]=value
    return fields


def find_receipt_matches(path,wanted):
    """Retain nearby literal fields; do not infer that a flag certifies a view."""
    wanted=digest_input(wanted)
    path=Path(path)
    before=signature(path)
    if before[0]>MAX_FILE_BYTES:raise ValueError('RECEIPT_EXCEEDS_SIZE_LIMIT')
    raw=path.read_bytes()
    if before!=signature(path) or len(raw)>MAX_FILE_BYTES:raise ValueError('RECEIPT_CHANGED_OR_TOO_LARGE')
    value=json.loads(raw.decode('utf-8-sig'))
    if isinstance(value,dict) and value.get('schema')==SCHEMA:return []
    receipt_sha=hashlib.sha256(raw).hexdigest()
    found={}
    stack=[(value,(),[])]
    while stack:
        node,parts,ancestors=stack.pop()
        if isinstance(node,dict):
            lineage=(ancestors+[(parts,node)])[-3:]
            for key,item in node.items():
                if isinstance(item,str) and item.lower()==wanted:
                    # A file/asset child often carries SHA while its parent
                    # carries the actual observation flag. Group those hits.
                    flagged=[(at,obj) for at,obj in lineage if any(k in obj for k in FLAGS)]
                    anchor=flagged[-1][0] if flagged else parts
                    identity=pointer(anchor)
                    candidate=found.setdefault(identity,{
                        'receipt':str(path.resolve()),'receiptSHA256':receipt_sha,
                        'observationPointer':identity,'matchingFields':[],
                        'contexts':[{'pointer':pointer(at),'fields':context_fields(obj)} for at,obj in reversed(lineage)],
                        'isReuseCertificate':False,'pixelsReadThisRun':False})
                    candidate['matchingFields'].append(pointer(parts+(key,)))
                elif isinstance(item,(dict,list)):
                    stack.append((item,parts+(key,),lineage))
        elif isinstance(node,list):
            for index,item in enumerate(node):
                if isinstance(item,(dict,list)):stack.append((item,parts+(index,),ancestors))
    return list(found.values())


def lookup(root,wanted,limit=20,max_files=30):
    root=Path(root).resolve(strict=True)
    wanted=digest_input(wanted)
    if not root.is_dir() or not root.is_relative_to(LOOKUP_HOME.resolve()):
        raise ValueError('EXPLICIT_SUPERVISION_RECEIPT_ROOT_REQUIRED')
    if type(limit) is not int or not 1<=limit<=100 or type(max_files) is not int or not 1<=max_files<=200:
        raise ValueError('BOUNDED_RESULT_AND_FILE_LIMIT_REQUIRED')
    command=['rg','--files-with-matches','--fixed-strings','--ignore-case','--glob','*.json',
             '--max-filesize',str(MAX_FILE_BYTES)]
    for pattern in EXCLUDES:command+=['--glob',pattern]
    command+=['--',wanted,str(root)]
    run=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',timeout=10,check=False)
    if run.returncode not in (0,1):raise ValueError('RECEIPT_DISCOVERY_FAILED')
    if len(run.stdout)>1024*1024:raise ValueError('DISCOVERY_OUTPUT_TOO_LARGE')
    paths=sorted(set(run.stdout.splitlines()))
    candidates=[];errors=[];examined=0;matches=0
    for name in paths[:max_files]:
        path=Path(name)
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            errors.append({'path':name,'reason':'OUTSIDE_ROOT_OR_LINK'});continue
        examined+=1
        try:items=find_receipt_matches(path,wanted)
        except (OSError,ValueError,RecursionError) as error:
            errors.append({'path':name,'reason':type(error).__name__});continue
        matches+=len(items)
        candidates.extend(items[:max(0,limit-len(candidates))])
    return {'schema':SCHEMA,'status':'CANDIDATES_ONLY_NOT_NEW_LEARNING','root':str(root),'sha256':wanted,
        'limits':{'maxFiles':max_files,'maxMatches':limit,'maxFileBytes':MAX_FILE_BYTES,'discoverySeconds':10},
        'discovery':{'matchingFiles':len(paths),'examinedFiles':examined,'omittedFiles':max(0,len(paths)-max_files),
            'excludedGlobs':list(EXCLUDES),'sourceScopeComplete':False},
        'candidateCount':len(candidates),'omittedMatches':max(0,matches-len(candidates)),
        'candidates':candidates,'errors':errors,'noMatchProvesNeverViewed':False,
        'pixelsReadThisRun':False,'learningCoverageChanged':False,'reuseCertificateCreated':False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--max-files',type=int,default=30)
    parser.add_argument('--out',type=Path)
    args=parser.parse_args(argv)
    if args.out is not None:
        output=args.out
        if not output.is_absolute() or not output.resolve().is_relative_to(WORKSPACE.resolve()):
            raise ValueError('NEW_WORKSPACE_OUTPUT_REQUIRED')
        if output.exists() or output.is_symlink():raise FileExistsError('OUTPUT_ALREADY_EXISTS')
    result=lookup(args.root,args.sha256,args.limit,args.max_files)
    if args.out is None:print(json.dumps(result,ensure_ascii=False,allow_nan=False))
    else:
        shared_tools()[1].write_new_bytes(args.out,(json.dumps(result,ensure_ascii=False,allow_nan=False)+'\n').encode())
        print(json.dumps({'out':str(args.out),'candidateCount':result['candidateCount'],
            'errors':len(result['errors']),'omittedFiles':result['discovery']['omittedFiles'],
            'pixelsReadThisRun':False,'reuseCertificateCreated':False},ensure_ascii=False))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
