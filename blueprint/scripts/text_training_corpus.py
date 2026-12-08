"""B22 finite local corpus preparation. No model, network, collector or training."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sqlite3
import sys

BLUEPRINT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BLUEPRINT))
from xuntian.sources import read_qq_jsonl
from xuntian.contracts import validate_source_artifact, parse_timestamp
from xuntian.text_tasks import build_instruction_sample, encode_sample, split_by_event_time, PROMPT_VERSION

BASE = Path('E:/XUNTIAN/workspace/private/research/blueprint-20261105')
OUT = BASE / 'text-training-corpus'
QQ_DB = Path('E:/XUNTIAN/workspace/private/data_feeds/qq/validation-20261022T153728Z/messages.sqlite')
WX = Path('E:/XUNTIAN/workspace/private/data_feeds/wechat/wechat-20261031T182112343965+0800')
JJ = Path('E:/XUNTIAN/workspace/private/research/jj-skill-building/20261031_全群盘面与模式转变/JJ研究候选副本_1.2.95_微信引用接续/jj-skill/scripts/episodic_memory.py')
BOUNDARY = '2026-11-05T10:00:00+08:00'


def now():
    return datetime.now(timezone.utc).isoformat()


def canonical(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def save(name, value):
    with (OUT / name).open('x', encoding='utf-8') as f:
        json.dump(value, f, ensure_ascii=False, indent=2)


def read(name):
    return json.loads((OUT / name).read_text('utf-8-sig'))


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def prepare():
    """Export only declared historical context and native reference ancestors."""
    started = now()
    old = read('wechat_candidate_rows.json')['rows']
    plan = [
        dict(id='qq-market-robot', title='J群科技反弹与机器人交易讨论',
             qq_ranges=[[38108,38117],[38804,38812],[44090,44101],[44660,44674],[48847,48860]],
             focus_seq=[38113,38808,44096,44099,44671,44673,48855,48857]),
        dict(id='course-artifact-tools', title='课程摘要与完整版资料处理',
             ranges=[[89,112],[124,138]], focus_indices=[94,103,105,107,111,112,136,138]),
        dict(id='gold-add-position', title='黄金补仓与议息会议等待',
             ranges=[[359,367]], focus_indices=[361,362,364,365,366,367]),
        dict(id='active-fund-sales', title='券商推销主动基金及历史推销经历',
             ranges=[[886,905]], focus_indices=[886,888,891,892,894,898,905]),
        dict(id='election-ai-capex', title='美国大选与AI资本开支机制争论',
             ranges=[[884,885],[1244,1256],[1279,1280]], focus_indices=[884,885,1245,1246,1251,1252,1256,1279]),
        dict(id='policy-financing-tool', title='8000亿元政策性金融工具的用途讨论',
             ranges=[[1263,1278]], focus_indices=[1263,1264,1266,1270,1271,1272,1275,1277]),
        dict(id='graham-yield-ratio', title='全A格雷厄姆指标定义及数值讨论',
             ranges=[[2865,2871]], focus_indices=[2866,2867,2868,2869,2870]),
        dict(id='game-download-control', title='游戏下载空间与退款意向（非交易对照）',
             ranges=[[9178,9202]], focus_indices=[9178,9179,9185,9188,9189,9190]),
    ]
    save('selection_plan.json', dict(declared_at=started, policy='selection_policy.json', groups=plan,
        interpretation='Semantic topic components; ranges preserve every interleaved turn, not independent date groups.'))
    c = sqlite3.connect(QQ_DB.as_uri()+'?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA query_only=ON')
    qq = {}
    def fetch_qq(gid, native):
        key = (gid, native)
        if key in qq:
            return
        row = c.execute('SELECT * FROM versions WHERE gid=? AND id=? AND julianday(sourceTime)<julianday(?) '
            'AND julianday(firstCollectedAt)<julianday(?) ORDER BY julianday(firstCollectedAt),hash LIMIT 1',
            (gid,native,'2026-10-30T00:00:00+08:00','2026-10-30T00:00:00+08:00')).fetchone()
        if row is None:
            return
        row = dict(row)
        message = json.loads(row.pop('payload'))
        qq[key] = dict(row, message=message)
        for e in message['content'].get('elements',[]):
            if e.get('type')=='reply':
                ref=e.get('data',e);target=ref.get('referencedMessageId') or ref.get('messageId')
                if target:
                    fetch_qq(gid,str(target))
    qplan = plan[0]
    context_ids = []
    focus_ids = []
    for lo,hi in qplan['qq_ranges']:
        rows = c.execute('SELECT DISTINCT id,seq FROM versions WHERE gid=? AND seq BETWEEN ? AND ? '
            'AND julianday(sourceTime)<julianday(?) AND julianday(firstCollectedAt)<julianday(?) ORDER BY seq,id',
            ('860316836',lo,hi,'2026-10-30T00:00:00+08:00','2026-10-30T00:00:00+08:00')).fetchall()
        for row in rows:
            fetch_qq('860316836',row['id'])
            context_ids.append('qq:860316836:'+row['id'])
            if row['seq'] in qplan['focus_seq']:
                focus_ids.append('qq:860316836:'+row['id'])
    c.close()
    path = OUT/'qq_selected.jsonl'
    ordered = sorted(qq.values(),key=lambda x:(x['message']['time'],x['seq'],x['id']))
    with path.open('x',encoding='utf-8') as f:
        for row in ordered:
            f.write(canonical(row)+'\n')
    sources = read_qq_jsonl(path)
    for source,row in zip(sources,ordered):
        source['locator'].update(original_database_uri=QQ_DB.as_uri(),
            original_version_key=[row['gid'],row['id'],row['hash']],
            export_generated_at=now(), original_message_canonical_sha256=sha(canonical(row['message']).encode()),
            acquisition_clock_basis='versions.firstCollectedAt of earliest pre-Oct30 version; export clock is separate')
    qplan['source_ids']=[s['id'] for s in sources]
    qplan['focus_source_ids']=focus_ids
    qplan['context_source_ids']=list(dict.fromkeys(context_ids))
    qplan['input_cutoff']='2026-10-30T00:00:00+08:00'
    storage=module('b22_snapshot_storage', WX/'snapshot_storage.py')
    helper=module('b22_jj_memory', JJ)
    manifest=json.loads((WX/'manifest.json').read_text('utf-8-sig'))
    reference_at=manifest['created_at']
    assert parse_timestamp(reference_at)<parse_timestamp(BOUNDARY)
    recipe=storage.load_recipe(WX)
    wx_rows={};file_evidence=[]
    for entry in recipe['files']:
        if entry['path'] not in {'jsonl/weiping_chat.jsonl','jsonl/xueqiu_retail.jsonl','jsonl/yangshen.jsonl'}:
            continue
        raw=b''.join(storage.BlockStore().read(k)[0] for k in entry['chunks'])
        assert len(raw)==entry['bytes'] and sha(raw)==entry['sha256']
        file_evidence.append({k:entry[k] for k in ('path','bytes','sha256')})
        for line_no,line in enumerate(raw.decode('utf-8-sig').splitlines(),1):
            row=json.loads(line)
            # The complete old snapshot predates the absolute boundary; select no future event.
            if parse_timestamp(row['source_time_local'])>=parse_timestamp('2026-10-30T00:00:00+08:00'):
                continue
            native=str(row['server_id']) if row.get('server_id') not in (None,'',0,'0') else str(row['shard'])+':'+str(row['local_id'])
            row.update(platform='wechat',native_id=native,reference_available_at=reference_at)
            identity=helper.chat_message_id(row)
            row.update(original_jsonl_path=entry['path'],original_jsonl_line=line_no,
                       original_jsonl_sha256=entry['sha256'],canonical_id=identity)
            wx_rows[identity]=row
    selected={}
    def wxid(row):
        native=str(row['server_id']) if row.get('server_id') not in (None,'',0,'0') else str(row['shard'])+':'+str(row['local_id'])
        return helper.chat_message_id(dict(row,platform='wechat',native_id=native))
    def add_wx(identity, group_selected):
        if identity in group_selected or identity not in wx_rows:
            return
        row=wx_rows[identity]
        group_selected.add(identity);selected[identity]=row
        obs=helper.wechat_reference_observation(row)
        if obs:
            status,reply=helper.visible_wechat_reference(obs,row['group_id'])
            if reply:
                add_wx(reply['referencedMessageId'],group_selected)
    for group in plan[1:]:
        ids=set();context=[]
        for lo,hi in group['ranges']:
            for index in range(lo,hi+1):
                original=old[index];identity=wxid(original)
                assert identity in wx_rows,identity
                current=wx_rows[identity]
                assert current['content']==original['content'] and current['version_hash']==original['version_hash'],identity
                context.append(identity);add_wx(identity,ids)
        group['context_source_ids']=list(dict.fromkeys(context))
        group['source_ids']=sorted(ids,key=lambda x:(wx_rows[x]['source_ts'],wx_rows[x]['sort_seq'],x))
        group['focus_source_ids']=[wxid(old[i]) for i in group['focus_indices']]
        group['input_cutoff']=reference_at
    wxpath=OUT/'wechat_selected.jsonl'
    wxordered=sorted(selected.values(),key=lambda x:(x['source_ts'],x['group_id'],x['sort_seq'],x['canonical_id']))
    with wxpath.open('x',encoding='utf-8') as f:
        for row in wxordered:f.write(canonical(row)+'\n')
    wx_sha=sha(wxpath.read_bytes())
    for n,row in enumerate(wxordered,1):
        obs=helper.wechat_reference_observation(row)
        references=[];observations=[]
        if obs:
            status,reply=helper.visible_wechat_reference(obs,row['group_id']);observations.append(status)
            if reply:
                references.append(dict(source_id=reply['referencedMessageId'],quoted_author_name=reply.get('senderName'),
                                       available_at=reference_at))
        source=dict(id=row['canonical_id'],kind='chat_message',source_uri=wxpath.as_uri(),
            locator=dict(line_1based=n,file_sha256=wx_sha,group_id=row['group_id'],shard=row['shard'],
                local_id=row['local_id'],server_id=row['server_id'],version_hash=row['version_hash'],
                original_snapshot=str(WX),original_jsonl_path=row['original_jsonl_path'],
                original_jsonl_line=row['original_jsonl_line'],original_jsonl_sha256=row['original_jsonl_sha256'],
                reference_clock_basis='conservative upper bound: original snapshot manifest.created_at; first extraction unknown',
                snapshot_manifest_sha256=sha((WX/'manifest.json').read_bytes()),export_generated_at=now()),
            author_id='wechat:'+row['sender_username'] if row.get('sender_username') else None,
            author_name=row.get('sender_name') or None,event_at=row['source_time_local'],published_at=None,
            acquired_at=row['first_obtained_at'],generated_at=None,text=row['content'],source_refs=[],
            references=references,reference_observations=observations,
            coverage=dict(text='unchanged original exported content, including rendered quotes',image='not_read',
                audio='not_read',verification='chat statement only; quote observation separately timed'),
            source_type=row['msg_type'],media=json.loads(row.get('media_json') or '[]'))
        sources.append(validate_source_artifact(source))
    for s in sources:
        assert parse_timestamp(s['event_at'])<parse_timestamp('2026-10-30T00:00:00+08:00')
        assert parse_timestamp(s['acquired_at'])<parse_timestamp(BOUNDARY)
    save('sources.json',sources)
    save('resolved_plan.json',dict(groups=plan,prepared_at=now(),source_boundary=BOUNDARY,
        original_snapshot=str(WX),snapshot_created_at=reference_at,verified_jsonl_files=file_evidence,
        qq_original_database=str(QQ_DB),qq_query='gid/id or declared seq intervals; sourceTime and firstCollectedAt < 2026-10-30; earliest version',
        original_database_whole_file_hash=None,reason='live DB not copied or fully hashed; exact selected row keys/raw payload preserved',
        prepare_started_at=started))
    print(canonical(dict(sources=len(sources),qq=len(ordered),wechat=len(wxordered),groups=len(plan),
        focuses=sum(len(g['focus_source_ids']) for g in plan))))


def normalized(text):
    return ''.join(c.lower() for c in text if c.isalnum())


def near(a,b):
    if a==b and len(a)>=16:return True
    if min(len(a),len(b))<20 or min(len(a),len(b))/max(len(a),len(b))<.8:return False
    aa={a[i:i+3] for i in range(len(a)-2)};bb={b[i:i+3] for i in range(len(b)-2)}
    return len(aa&bb)/len(aa|bb)>=.85


def material_hashes(source):
    """Recorded attachment hashes, without opening or inferring media content."""
    result=set()
    def walk(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if (key.lower() in ('md5','sha256','hash') and isinstance(item,str)
                        and re.fullmatch(r'[0-9a-fA-F]{32}|[0-9a-fA-F]{64}',item)):
                    result.add(item.lower())
                else:
                    walk(item)
        elif isinstance(value,list):
            for item in value:walk(item)
    for field in ('resources','media'):walk(source.get(field))
    result.update(x.lower() for x in re.findall(r'(?i)md5(?:[=\"\s:]+|>)([0-9a-f]{32})',source['text']))
    return result


def build():
    from tokenizers import Tokenizer
    started=now();sources=read('sources.json');source_map={s['id']:s for s in sources}
    plan=read('resolved_plan.json')['groups'];labels=read('annotations.json')
    specs=[];review=[]
    for group in plan:
        for index,focus_id in enumerate(group['focus_source_ids'],1):
            identity='B22:'+group['id']+':'+str(index).zfill(2)
            label=labels[identity];focus=source_map[focus_id]
            refs=[r for r in focus.get('references',[]) if r.get('source_id') in group['source_ids']]
            target=refs[0]['source_id'] if len(refs)==1 else None
            unknowns=list(label['unknowns'])
            if target is None:
                unknowns.append('未确认原生同群引用目标；不由显示名、@或相邻消息补关联。' if '[引用]' in focus['text'] or '[回复消息]' in focus['text'] else '本条未提供可确认的原生引用目标。')
            if label['claim_type']=='self_report':unknowns.append('这是参与者操作自述；真实执行、成交价格及数量未独立核验。')
            answer=dict(author_id=focus['author_id'],quoted_source_id=target,
                quoted_author_id=source_map[target]['author_id'] if target else None,
                reference_status='explicit_same_group_id' if target else 'not_confirmed',
                claim_type=label['claim_type'],conditions=label['conditions'],reported_action=label['reported_action'],
                execution_verified=None,unknowns=list(dict.fromkeys(unknowns)))
            for span in (label['conditions'] or [])+([label['reported_action']] if label['reported_action'] else []):
                assert isinstance(span,str) and span in focus['text'],(identity,span)
                assert span in focus['text'].split('\n[引用]',1)[0],(identity,'quoted span labeled focus')
            spec=dict(id=identity,source_ids=group['source_ids'],focus_source_id=focus_id,
                input_cutoff=group['input_cutoff'],answer=answer,answer_generated_at=label['generated_at'],
                answer_available_at=label['available_at'],event_family='B22:'+group['id'],
                same_source_groups=['B22:'+group['id']],exposure='seen',
                versions=dict(prompt=PROMPT_VERSION,tool='B22-local-corpus-v1; original B07 build_instruction_sample/encode_sample',
                    answer_generator='Codex manual proposition annotation; pending root adjudication',base_model=None,adapter=None),
                annotation_provenance=dict(policy='selection_policy.json',annotator='current Codex worker',
                    status='proposal_pending_root_full_review',condition_scope=label['condition_scope'],
                    propositions=label['propositions'],unknown_reasons=answer['unknowns']))
            specs.append(spec)
            review.append(dict(id=identity,event_family=spec['event_family'],title=group['title'],
                focus_source_id=focus_id,author_id=focus['author_id'],author_name=focus['author_name'],
                raw_text=focus['text'],raw_quotes=[dict(source_id=r['source_id'],author_id=source_map[r['source_id']]['author_id'],
                    text=source_map[r['source_id']]['text']) for r in refs],
                raw_native_references=focus.get('references',[]),reference_observations=focus.get('reference_observations',[]),
                input_cutoff=spec['input_cutoff'],event_at=focus['event_at'],acquired_at=focus['acquired_at'],
                answer_generated_at=spec['answer_generated_at'],answer_available_at=spec['answer_available_at'],
                answer=answer,condition_scope=label['condition_scope'],propositions=label['propositions'],
                context_source_ids=group['source_ids'],locator=focus['locator'],review_status='pending_root'))
    assert len(labels)==len(specs)
    # Join semantic groups, shared native origins and substantive exact/near duplicates.
    parent=list(range(len(plan)));edges=[]
    def root(i):
        while parent[i]!=i:parent[i]=parent[parent[i]];i=parent[i]
        return i
    for i,a in enumerate(plan):
        for j in range(i):
            b=plan[j];shared=set(a['source_ids'])&set(b['source_ids']);matches=[]
            if not shared:
                for x in a['source_ids']:
                    for y in b['source_ids']:
                        if near(normalized(source_map[x]['text']),normalized(source_map[y]['text'])):matches.append([x,y])
            # Identical recorded media hashes also imply a common material origin.
            def media_hashes(g):
                return {h for sid in g['source_ids'] for h in material_hashes(source_map[sid])}
            media_shared=media_hashes(a)&media_hashes(b)
            if shared or matches or media_shared:
                parent[root(i)]=root(j);edges.append(dict(groups=[a['id'],b['id']],shared_source_ids=sorted(shared),
                    near_duplicate_pairs=matches,shared_recorded_media_md5=sorted(media_shared)))
    components={}
    for i,g in enumerate(plan):components.setdefault(root(i),[]).append(g)
    ordered=sorted(components.values(),key=lambda gs:min(parse_timestamp(source_map[sid]['event_at']) for g in gs for sid in g['focus_source_ids']))
    manifest_groups=[];partitions={'train':[],'historical_development_holdout':[],'future_evaluation':[]}
    for n,gs in enumerate(ordered):
        partition='historical_development_holdout' if n>=len(ordered)-2 else 'train'
        families={'B22:'+g['id'] for g in gs};ids=[s['id'] for s in specs if s['event_family'] in families]
        keys=sorted({sid for g in gs for sid in g['source_ids']})
        for s in specs:
            if s['event_family'] in families:s['same_source_groups'].append('B22:component:'+str(n+1))
        partitions[partition]+=ids
        manifest_groups.append(dict(id='B22:component:'+str(n+1),semantic_groups=[g['id'] for g in gs],
            titles=[g['title'] for g in gs],sample_ids=ids,source_ids=keys,partition=partition,
            first_focus_event_at=min((source_map[sid]['event_at'] for g in gs for sid in g['focus_source_ids']),key=parse_timestamp),
            last_focus_event_at=max((source_map[sid]['event_at'] for g in gs for sid in g['focus_source_ids']),key=parse_timestamp)))
    samples=[build_instruction_sample(s,sources) for s in specs]
    old_sources=json.loads((BASE/'text-tasks/sources.json').read_text('utf-8-sig'))
    overlap=sorted(set(source_map)&{s['id'] for s in old_sources})
    manifest=dict(generated_at=now(),source_boundary=BOUNDARY,components=manifest_groups,join_edges=edges,partitions=partitions,
        source_overlap_with_B07=overlap,prior_exposure=dict(B07='8 samples / 91 sources previously seen; ongoing QQ robot/market discussion may overlap semantic context even without source-ID overlap',
        B13='4 synthetic prompt tasks seen; excluded; quoted-condition metadiscourse failure informed predeclared policy',
        existing_history='All rows are historical seen development material; no independent future claims'),
        chronological_rule='Order whole connected components by first focus event; reserve last two complete components. Event intervals may overlap; this is group-ordered historical development, not a strict global event-time forward split.',
        scores=None,review_status='pending root full review and freeze')
    save('sample_specs.json',specs);save('samples.json',samples);save('review_table.json',review);save('group_manifest.json',manifest)
    tokenizer_dir=BASE/'text-tasks/tokenizer';provenance=json.loads((tokenizer_dir/'provenance.json').read_text('utf-8-sig'))
    for item in provenance['files']:assert sha((tokenizer_dir/item['file']).read_bytes())==item['sha256']
    tokenizer=Tokenizer.from_file(str(tokenizer_dir/'tokenizer.json'));tokenizer.no_padding();tokenizer.no_truncation()
    encoded=[];report=[]
    for sample in samples:
        row=encode_sample(sample,tokenizer,max_length=4096,eos_token_id=151645,pad_token_id=151643)
        if row['status']=='encoded':
            n=row['prompt_tokens'];target=canonical(sample['target'])
            assert row['labels'][:n]==[-100]*n and row['labels'][n:]==row['input_ids'][n:]
            assert row['labels'][-1]==151645
            assert tokenizer.decode(row['input_ids'][n:-1],skip_special_tokens=False)==target
            padded=encode_sample(sample,tokenizer,max_length=4096,pad_to=4096,eos_token_id=151645,pad_token_id=151643)
            assert all(label==-100 for label,mask in zip(padded['labels'],padded['attention_mask']) if mask==0)
            encoded.append(row)
        report.append({k:v for k,v in row.items() if k not in ('input_ids','labels','attention_mask')})
    with (OUT/'encoded.jsonl').open('x',encoding='utf-8') as f:
        for row in encoded:f.write(canonical(row)+'\n')
    core_split=split_by_event_time(samples,train_cutoff=now())
    save('encoding_report.json',dict(started_at=started,generated_at=now(),tokenizer=provenance,
        eos_token_id=151645,pad_token_id=151643,max_length=4096,pad_probe=4096,
        sample_count=len(samples),source_count=len(sources),connected_groups=len(ordered),
        encoded=len(encoded),rejected_length=len(samples)-len(encoded),rows=report,
        checks=dict(original_builder=True,source_boundary=True,json_nine_fields=True,stable_identity_and_quote=True,
            exact_verbatim_focus_spans=True,full_target_roundtrip=True,prompt_and_padding_labels_minus100=True),
        core_split_at_actual_now=core_split,metrics=read('selection_policy.json')['metrics_predeclared'],
        semantic_accuracy=None,model_training=False,model_requests=0))
    print(canonical(dict(samples=len(samples),sources=len(sources),components=len(ordered),encoded=len(encoded),
        rejected_length=len(samples)-len(encoded),partition_counts={k:len(v) for k,v in partitions.items()},
        max_required_tokens=max(x['required_tokens'] for x in report))))


def full_context():
    """Keep the original 4096 refusal and encode unchanged samples at 20480."""
    from tokenizers import Tokenizer
    started=now();initial=read('encoding_report.json')
    if 'initial_4096_probe' in initial:
        raise ValueError('Full-context encoding already exists; inspect its original result')
    samples=read('samples.json');specs=read('sample_specs.json');sources=read('sources.json')
    assert [build_instruction_sample(s,sources) for s in specs]==samples
    tokenizer_dir=BASE/'text-tasks/tokenizer'
    for item in initial['tokenizer']['files']:
        assert sha((tokenizer_dir/item['file']).read_bytes())==item['sha256']
    config=json.loads((tokenizer_dir/'config.json').read_text('utf-8-sig'))
    max_length=20480
    assert max_length<=config['max_position_embeddings']
    tokenizer=Tokenizer.from_file(str(tokenizer_dir/'tokenizer.json'));tokenizer.no_padding();tokenizer.no_truncation()
    output=[];rows=[]
    for sample in samples:
        encoded=encode_sample(sample,tokenizer,max_length=max_length,eos_token_id=151645,pad_token_id=151643)
        assert encoded['status']=='encoded',sample['id']
        n=encoded['prompt_tokens'];target=canonical(sample['target'])
        assert encoded['labels'][:n]==[-100]*n
        assert encoded['labels'][n:]==encoded['input_ids'][n:] and encoded['labels'][-1]==151645
        decoded=tokenizer.decode(encoded['input_ids'][n:-1],skip_special_tokens=False)
        assert decoded==target and json.loads(decoded)==sample['target']
        padded=encode_sample(sample,tokenizer,max_length=max_length,pad_to=max_length,eos_token_id=151645,pad_token_id=151643)
        assert all(label==-100 for label,mask in zip(padded['labels'],padded['attention_mask']) if mask==0)
        output.append(encoded)
        rows.append({k:v for k,v in encoded.items() if k not in ('input_ids','labels','attention_mask')})
    original=(OUT/'encoding_report.json').read_bytes()
    with (OUT/'encoding_report.4096.json').open('xb') as f:f.write(original)
    with (OUT/'encoded.full-context.jsonl').open('x',encoding='utf-8') as f:
        for row in output:f.write(canonical(row)+'\n')
    report=dict(initial)
    report.update(started_at=started,generated_at=now(),max_length=max_length,pad_probe=max_length,
        rows=rows,encoded=len(output),rejected_length=0,encoding_artifact='encoded.full-context.jsonl',
        initial_4096_probe=dict(path='encoding_report.4096.json',sha256=sha(original),encoded=initial['encoded'],
            rejected_length=initial['rejected_length'],encoding_artifact='encoded.jsonl'),
        length_change_reason='All source text/context and labels unchanged. 4096 rejects full prompts; 20480 covers max 18286 within pinned config max_position_embeddings=32768. No training run or new training configuration frozen.',
        configured_model_position_limit=config['max_position_embeddings'],training_configuration_status='root decision pending')
    (OUT/'encoding_report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(canonical(dict(samples=len(output),max_length=max_length,min_required=min(r['required_tokens'] for r in rows),
        max_required=max(r['required_tokens'] for r in rows),target_min=min(r['target_tokens'] for r in rows),
        target_max=max(r['target_tokens'] for r in rows),unchanged_samples_sha256=sha((OUT/'samples.json').read_bytes()))))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('action',choices=['prepare','build','full_context'])
    args=parser.parse_args();globals()[args.action]()
