"""Index literal KPL HTTP request constructors from the recovered app source.

This is a static navigation aid, not an executable list of safe requests.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re

SOURCE=Path('E:/Xuntian-Compute/kpl-source-20261106/market-business-src/sources')
SNAPSHOTS=Path(__file__).resolve().parent.parent/'daily_snapshots'
TZ=timezone(timedelta(hours=8))
CONSTRUCTOR=re.compile(r'(?:mo0\.b\(\)\.[ad]|j00\.D1)\(\s*"([^"\r\n]+)"\s*,\s*"([^"\r\n]+)"')
DYNAMIC=re.compile(r'(?:mo0\.b\(\)\.[ad]|j00\.D1)\(\s*([^,\n]+),\s*([^,\n)]+)')
LOCAL_CONSTRUCTOR=re.compile(r'(?<![\w.])(?:D1|s0)\(\s*"([^"\r\n]+)"\s*,\s*"([^"\r\n]+)"')
LOCAL_DYNAMIC=re.compile(r'(?<![\w.])(?:D1|s0)\(\s*([^,\n]+),\s*([^,\n)]+)')
METHOD=re.compile(r'^\s*(?:public|private|protected)\s+(?:static\s+)?[^;\n{}]+?\s+(\w+)\([^;\n{}]*\)\s*(?:throws\s+[^{}]+)?\{',re.M)
HOST=re.compile(r'ApiConfig\.(API_[A-Z_]+)')
PARAM=re.compile(r'\.put\(\s*"([A-Za-z][A-Za-z0-9_]*)"\s*,')
SENSITIVE={'token','userid','deviceid','cookie','authorization','password'}


def inventory(source=SOURCE):
    items=defaultdict(list)
    unresolved=[]
    java_files=list(source.rglob('*.java'))
    for path in java_files:
        content=path.read_text(encoding='utf8',errors='replace')
        methods=list(METHOD.finditer(content))
        dynamic_index=0
        dynamic_matches=list(DYNAMIC.finditer(content))
        constructor_matches=list(CONSTRUCTOR.finditer(content))
        # The request-helper class invokes its own constructors without a class prefix.
        if path.relative_to(source).as_posix()=='defpackage/j00.java':
            dynamic_matches+=[m for m in LOCAL_DYNAMIC.finditer(content)
                              if not any(f.start()<=m.start()<f.end() for f in methods)]
            constructor_matches+=list(LOCAL_CONSTRUCTOR.finditer(content))
        for match in sorted(dynamic_matches,key=lambda m:m.start()):
            if match.group(1).lstrip().startswith('"') and match.group(2).lstrip().startswith('"'):continue
            while dynamic_index+1<len(methods) and methods[dynamic_index+1].start()<match.start():
                dynamic_index+=1
            method=methods[dynamic_index] if methods and methods[dynamic_index].start()<match.start() else None
            end=methods[dynamic_index+1].start() if method and dynamic_index+1<len(methods) else len(content)
            context=content[method.start():end] if method else ''
            def candidates(expr):
                expr=expr.strip()
                if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',expr):return []
                return sorted(set(re.findall(r'\b'+re.escape(expr)+r'\s*=\s*"([A-Za-z][A-Za-z0-9_]+)"',context)))
            unresolved.append({'file':path.relative_to(source).as_posix(),
                               'line':content.count('\n',0,match.start())+1,
                               'controller_expression':match.group(1).strip(),
                               'action_expression':match.group(2).strip(),
                               'controller_literal_candidates':candidates(match.group(1)),
                               'action_literal_candidates':candidates(match.group(2))})
        m_index=0
        for match in sorted(constructor_matches,key=lambda m:m.start()):
            while m_index+1<len(methods) and methods[m_index+1].start()<match.start():
                m_index+=1
            method=methods[m_index] if methods and methods[m_index].start()<match.start() else None
            end=methods[m_index+1].start() if method and m_index+1<len(methods) else len(content)
            context=content[method.start():end] if method else content[match.start():match.end()]
            params=sorted({p for p in PARAM.findall(context) if p.lower() not in SENSITIVE})
            items[match.group(1),match.group(2)].append({
                'file':path.relative_to(source).as_posix(),
                'line':content.count('\n',0,match.start())+1,
                'method':method.group(1) if method else None,
                'api_hosts':sorted(set(HOST.findall(context))),
                'put_keys':params,
            })
    records=[{'controller':c,'action':a,'callsites':sites}
             for (c,a),sites in sorted(items.items())]
    return {'source':str(source),'java_files':len(java_files),
            'constructor_patterns':['mo0.b().a/d with literal controller and action',
                                    'j00.D1 with literal controller and action',
                                    'unqualified D1/s0 inside defpackage/j00.java'],
            'limitations':'静态字面量索引；动态参数、其他构造方式、Socket和反编译失败的方法不在统计中。每项仍须从调用方核对用途、主机和参数。',
            'unique_endpoints':len(records),'callsites':sum(len(x['callsites']) for x in records),
            'dynamic_callsites':unresolved,'endpoints':records}


def coverage(inventory_dir, snapshots=SNAPSHOTS):
    """Link recorded requests to the static catalogue without changing raw data."""
    data=json.loads((inventory_dir/'interfaces.json').read_text(encoding='utf8'))
    known={(x['controller'],x['action']) for x in data['endpoints']}
    groups=defaultdict(list)
    for manifest in snapshots.glob('*/kpl*/*/manifest.json'):
        try:packet=json.loads(manifest.read_text(encoding='utf8'))
        except (OSError,ValueError):continue
        for entry in packet.get('entries',[]):
            params=entry.get('request_params') or entry.get('parameters') or {}
            pair=(params.get('c'),params.get('a'))
            if not all(isinstance(v,str) and v for v in pair):continue
            groups[pair].append({'kind':entry.get('kind'),'status':entry.get('status'),
                'observed_at':entry.get('observed_at'),'manifest':str(manifest),
                'errcode':entry.get('errcode'),
                'counts':entry.get('collection_counts',entry.get('row_counts',entry.get('row_count')))})
    rows=[{'controller':c,'action':a,'in_static_index':(c,a) in known,'observations':values}
          for (c,a),values in sorted(groups.items())]
    now=datetime.now(TZ)
    result={'generated_at':now.isoformat(),'static_index':str(inventory_dir/'interfaces.json'),
            'observation_sources':str(snapshots),'distinct_observed_actions':len(rows),
            'matched_static_actions':sum(x['in_static_index'] for x in rows),
            'limitations':'状态沿用各采集器原始记录；同一动作不同参数、历史日期和空响应须分别阅读，不等于接口全量覆盖。',
            'endpoints':rows}
    out=inventory_dir/('coverage_'+now.strftime('%Y%m%dT%H%M%S%f%z')+'.json')
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    return {'path':str(out),'distinct_observed_actions':len(rows),
            'matched_static_actions':result['matched_static_actions']}


def main():
    p=argparse.ArgumentParser();p.add_argument('--source',type=Path,default=SOURCE)
    p.add_argument('--coverage-from',type=Path)
    args=p.parse_args()
    if args.coverage_from:
        print(json.dumps(coverage(args.coverage_from),ensure_ascii=False));return
    data=inventory(args.source)
    now=datetime.now(TZ)
    dest=SNAPSHOTS/now.date().isoformat()/'kpl_inventory'/now.strftime('%Y%m%dT%H%M%S%f%z')
    dest.mkdir(parents=True,exist_ok=False)
    output=dest/'interfaces.json'
    output.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    summary={'observed_at':now.isoformat(),'source':str(args.source),
             'unique_endpoints':data['unique_endpoints'],'callsites':data['callsites'],
             'dynamic_callsites':len(data['dynamic_callsites']),
             'java_files':data['java_files'],'inventory_file':output.name,
             'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}
    (dest/'manifest.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    print(json.dumps({'path':str(dest),**summary},ensure_ascii=False))


if __name__=='__main__':main()
