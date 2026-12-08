"""One frozen, local LoRA candidate and matched historical-development comparison.

No downloading, corpus construction, provider call or promotion happens here.
Torch/Transformers/PEFT are lazy imports from the explicitly prepared runtime.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET

from .contracts import ContractError, parse_timestamp
from .text_tasks import (ANSWER_FIELDS, INSTRUCTION, PROMPT_VERSION, build_instruction_sample,
                         encode_sample, render_prompt, split_by_event_time)
from .text_inference import SCHEMA, validate_response, score_response


REPOSITORY='Qwen/Qwen2.5-0.5B-Instruct'
REVISION='7ae557604adf67be50417f59c2c2f167def9a775'
WEIGHT_SHA256='fdf756fa7fcbe7404d5c60e26bff1a0c8b8aa1f72ced49e7dd0210fe288fb7fe'
TOKENIZER_SHA256='c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539'
TRAINING_PROMPT_VERSION='chat-evidence-focus-native30m4-schema-local-lora-v2'
PROJECTION_RULE={'version':TRAINING_PROMPT_VERSION,'preceding_minutes':30,'preceding_messages':4,
                 'focus_and_native_ancestor_chains':True,'selection_uses':'sample.input_only',
                 'order':'event_at_then_original_input_order','truncate_text':False,
                 'transport_xml':'whole_inline_quote_XML_to_literal_body_and_quote_fields'}
FIELD_RULES=('只返回符合schema的单个JSON对象，不加Markdown或思维过程。focus作者只取原条稳定author_id；'
 '只沿同群原生明确references找到被引原条及其稳定作者，不能按邻句猜。没有确认对象或UNAVAILABLE时，'
 'quoted_source_id/quoted_author_id为null、reference_status为not_confirmed。'
 'claim_type区分focus本人条件/自述/问题/一般发言，被引内容不自动成为本人观点。'
 'conditions保留focus本人触发条件的原文短语；reported_action只保留已明确自述发生的本人操作原文短语，'
 '否定、未发生、未来可能或仅有条件时为null。execution_verified始终null。unknowns列简短缺项。')
RAW_FIELDS={'id','kind','author_id','author_name','event_at','acquired_at','generated_at',
            'available_at','text','group_id'}
REFERENCE_FIELDS={'source_id','native_message_id','quoted_author_id','quoted_author_name',
                  'quoted_author_uin','quoted_text','quoted_content','content','text','status',
                  'reference_status','available_at','acquired_at','generated_at'}
NATIVE_QUOTE_FIELDS={'content','messageId','referencedMessageId','senderName','senderUin','timestamp','status'}


def now():return datetime.now(timezone.utc).isoformat()


def digest(value):
    raw=value if isinstance(value,bytes) else json.dumps(value,ensure_ascii=False,sort_keys=True,
                                                       separators=(',',':'),allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def file_sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(8*1024*1024),b''):h.update(block)
    return h.hexdigest()


def save(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.'+path.name,
                                     suffix='.tmp',delete=False) as f:
        name=Path(f.name);json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write('\n');f.flush();os.fsync(f.fileno())
    os.replace(name,path)


def checked_json(path,expected_sha256):
    if not isinstance(expected_sha256,str) or not re.fullmatch('[a-fA-F0-9]{64}',expected_sha256):
        raise ContractError('Explicit frozen file SHA256 required')
    raw=Path(path).read_bytes()
    if digest(raw)!=expected_sha256.lower():raise ContractError('Frozen input bytes mismatch: '+str(path))
    return json.loads(raw.decode('utf-8-sig'))


def project_transport_text(text):
    """Keep literal utterance/quote text; omit the full XML transport wrapper."""
    match=re.fullmatch(r'(.*)\n\[引用\] ([^\n]*?):[ \t]*((?:<\?xml\b.*?\?>\s*)?<msg\b.*)',text,re.S)
    if match:body,author,xml=match.groups()
    elif re.match(r'\s*(?:<\?xml\b.*?\?>\s*)?<msg\b',text,re.S):body,author,xml='',None,text
    else:return text,None,None
    try:root=ET.fromstring(xml)
    except ET.ParseError:
        return text,None,{'status':'xml_parse_failed_original_kept','original_text_sha256':digest(text.encode())}
    app=root.find('appmsg')
    if root.tag!='msg' or app is None:return text,None,None
    quote={'quoted_author_label':author}
    for tag in ('title','des','content','type'):
        value=app.find(tag)
        if value is not None and ''.join(value.itertext()):quote[tag]=''.join(value.itertext())
    quote['text_status']='available' if any(quote.get(k) for k in ('title','des','content')) else 'UNAVAILABLE'
    audit={'status':'whole_transport_xml_omitted','original_text_sha256':digest(text.encode()),
           'literal_body_sha256':digest(body.encode()),'transport_xml_sha256':digest(xml.encode()),
           'literal_quote_fields':sorted(quote),'literal_body_preserved':True}
    return body,quote,audit


def project_context(material):
    """Fixed focus/ancestor/30m4 projection using only the B07 visible input."""
    sources=material['sources'];indexed={row['id']:row for row in sources}
    if len(indexed)!=len(sources):raise ContractError('Projection requires unique native source IDs')
    focus=indexed[material['focus_source_id']]
    order={row['id']:i for i,row in enumerate(sources)}
    def key(row):return parse_timestamp(row['event_at']),order[row['id']]
    def same_group(row):
        return (focus.get('group_id') is not None and row.get('group_id')==focus['group_id']
                and row['id'].split(':',1)[0]==focus['id'].split(':',1)[0])
    def resolve(ref):
        identity=ref.get('source_id');parent=indexed.get(identity)
        if ref.get('status')=='UNAVAILABLE' or ref.get('reference_status')=='UNAVAILABLE':
            return None,'native_reference_unavailable'
        if not identity:return None,'native_source_id_unknown'
        if parent is None:return None,'target_absent_from_input'
        if not same_group(parent):return None,'different_group_or_platform'
        return identity,'resolved_same_group'
    selected=set();unknown=[]
    def chain(identity):
        pending=[identity];added=[]
        while pending:
            current=pending.pop()
            if current in selected:continue
            selected.add(current);added.append(current)
            for ref in indexed[current].get('references',[]):
                parent,status=resolve(ref)
                if parent is not None:pending.append(parent)
                else:unknown.append({'from_source_id':current,'source_id':ref.get('source_id'),
                                     'native_message_id':ref.get('native_message_id'),'reason':status})
        return added
    focus_chain=chain(focus['id'])
    preceding=sorted((row for row in sources if same_group(row) and row.get('kind')=='chat_message'
                      and key(row)<key(focus)
                      and key(focus)[0]-key(row)[0]<=timedelta(minutes=30)),key=key)[-4:]
    neighbors=[row['id'] for row in preceding];neighbor_ancestors=[]
    for identity in neighbors:neighbor_ancestors.extend(chain(identity))
    projected={k:deepcopy(material[k]) for k in ('input_cutoff','focus_source_id')}
    projected['sources']=[];transport_audits=[]
    for original in sorted((indexed[i] for i in selected),key=key):
        row={k:deepcopy(v) for k,v in original.items() if k in RAW_FIELDS}
        row['text'],quote,transport=project_transport_text(original['text'])
        if quote is not None:row['transport_quote']=quote
        if transport is not None:transport_audits.append({'source_id':original['id'],**transport})
        row['references']=[]
        for ref in original.get('references',[]):
            clean={k:deepcopy(v) for k,v in ref.items() if k in REFERENCE_FIELDS}
            raw=ref.get('raw')
            if isinstance(raw,dict):
                quote={k:deepcopy(v) for k,v in raw.items() if k in NATIVE_QUOTE_FIELDS}
                if 'content' not in raw:
                    texts=[x['text'] for x in raw.get('previewElements',[]) if isinstance(x,dict) and 'text' in x]
                    if texts:quote['preview_text']=deepcopy(texts)
                if quote:clean['native_quote']=quote
            clean['resolution_status']=resolve(ref)[1]
            row['references'].append(clean)
        if 'reference_observations' in original:
            row['reference_observations']=[{k:deepcopy(v) for k,v in item.items()
                if k in REFERENCE_FIELDS or k=='reason'} for item in original['reference_observations']]
        projected['sources'].append(row)
    report={'original_input_sha256':digest(material),'projected_input_sha256':digest(projected),
            'original_source_ids':[r['id'] for r in sources],
            'projected_source_ids':[r['id'] for r in projected['sources']],
            'focus_ancestor_source_ids':[i for i in focus_chain if i!=focus['id']],
            'preceding_source_ids':neighbors,
            'preceding_ancestor_source_ids':[i for i in neighbor_ancestors if i not in neighbors],
            'excluded_source_ids':[r['id'] for r in sources if r['id'] not in selected],
            'unresolved_references':unknown,'transport_text_projection':transport_audits,
            'projection_rule':deepcopy(PROJECTION_RULE)}
    return projected,report


def prompt_sample(sample):
    """Shared train/base/adapter projection; labels and grouping cannot select rows."""
    if sample['versions']['prompt']!=PROMPT_VERSION:raise ContractError('Unsupported original prompt version')
    projected,_=project_context(sample['input'])
    value={'id':sample['id'],'versions':deepcopy(sample['versions']),'input':projected,
           'instruction':INSTRUCTION+'\n'+FIELD_RULES+'\nschema='+json.dumps(SCHEMA,ensure_ascii=False,sort_keys=True)}
    return value


def training_prompt(sample):return render_prompt(prompt_sample(sample))


def validate_protocol(protocol):
    if (protocol.get('base_model')!=REPOSITORY or protocol.get('revision')!=REVISION
            or protocol.get('training_prompt_version')!=TRAINING_PROMPT_VERSION
            or protocol.get('projection_rule')!=PROJECTION_RULE):
        raise ContractError('Frozen base/revision/training prompt mismatch')
    if protocol.get('required_partition_counts')!={'train':42,'development':14}:
        raise ContractError('This B23 run requires all frozen 42 train and 14 development cases')
    for key,lower,upper in [('max_length',1,5120),('batch_size',1,1),('gradient_accumulation_steps',1,64),
                            ('max_optimizer_steps',1,64),('epochs',1,1),('lora_r',1,64)]:
        if type(protocol.get(key)) is not int or not lower<=protocol[key]<=upper:
            raise ContractError('Unsupported bounded training parameter: '+key)
    if protocol.get('target_modules')!=['q_proj','v_proj'] or protocol.get('dtype')!='bfloat16':
        raise ContractError('This local candidate uses explicit q/v ordinary bf16 LoRA')
    if protocol.get('optimizer')!='AdamW' or protocol.get('lr_schedule')!='constant':
        raise ContractError('Explicit AdamW constant-rate candidate required')
    for key in ('learning_rate','lora_alpha','gradient_clip_norm'):
        if type(protocol.get(key)) not in (int,float) or not math.isfinite(protocol[key]) or protocol[key]<=0:
            raise ContractError('Positive finite parameter required: '+key)
    for key in ('weight_decay','lora_dropout'):
        if type(protocol.get(key)) not in (int,float) or not math.isfinite(protocol[key]) or protocol[key]<0:
            raise ContractError('Nonnegative finite parameter required: '+key)
    if protocol['lora_dropout']>=1 or type(protocol.get('seed')) is not int:
        raise ContractError('Invalid dropout or seed')
    comparison=protocol.get('comparison',{})
    if (comparison.get('do_sample') is not False or comparison.get('max_new_tokens')!=512
            or type(comparison.get('max_input_tokens')) is not int
            or protocol['max_length'] not in (4096,5120)
            or comparison['max_input_tokens']!=protocol['max_length']-512):
        raise ContractError('Frozen greedy 512-token comparison budget required')
    return protocol


def validate_partitions(samples,partitions,*,frozen_at):
    """Use B07 connected components, retaining root's historical holdout split."""
    indexed={s['id']:s for s in samples}
    if len(indexed)!=len(samples):raise ContractError('Duplicate sample ID')
    if set(partitions)!={'train','development'} or not all(partitions[k] for k in partitions):
        raise ContractError('Explicit nonempty train and historical development partitions required')
    flat=[identity for ids in partitions.values() for identity in ids]
    if len(flat)!=len(set(flat)) or set(flat)!=set(indexed):
        raise ContractError('Partitions must cover each frozen sample once')
    for sample in samples:
        spec={'id':sample['id'],'source_ids':sample['source_refs'],'focus_source_id':sample['input']['focus_source_id'],
              'input_cutoff':sample['input_cutoff'],'answer':sample['target'],
              'answer_generated_at':sample['answer_generated_at'],'answer_available_at':sample['answer_available_at'],
              'event_family':sample['event_family'],'same_source_groups':sample['same_source_groups'],
              'versions':sample['versions'],'exposure':sample['exposure']}
        rebuilt=build_instruction_sample(spec,sample['source_artifacts'])
        if rebuilt['input']!=sample['input'] or sample['instruction']!=INSTRUCTION:
            raise ContractError('Frozen sample input differs from B07 raw projection: '+sample['id'])
        if parse_timestamp(rebuilt['available_at'])>parse_timestamp(frozen_at):
            raise ContractError('Sample/annotation not yet available at freeze: '+sample['id'])
    components=split_by_event_time(samples,train_cutoff=frozen_at)['components']
    roles={identity:role for role,ids in partitions.items() for identity in ids}
    for component in components:
        if len({roles[i] for i in component['sample_ids']})!=1:
            raise ContractError('Source/event/origin-connected component crosses partitions: '+','.join(component['sample_ids']))
    return {'components':components,'sample_sha256':{s['id']:digest(s) for s in samples},
            'partitions':deepcopy(partitions),'evaluation_scope':'historical_development_only',
            'independent_future_evaluation':False}


def load_corpus(path,expected_sha256):
    manifest=checked_json(path,expected_sha256)
    if not manifest.get('frozen_at') or not manifest.get('sample_files') or not isinstance(manifest.get('partitions'),dict):
        raise ContractError('Frozen corpus needs frozen_at/sample_files/partitions')
    samples=[]
    for ref in manifest['sample_files']:
        p=Path(ref['path']);p=p if p.is_absolute() else Path(path).parent/p
        if file_sha(p)!=ref['sha256']:raise ContractError('Frozen corpus file hash mismatch: '+str(p))
        text=p.read_text(encoding='utf-8-sig')
        value=json.loads(text) if text.lstrip().startswith('[') else [json.loads(line) for line in text.splitlines() if line.strip()]
        if not isinstance(value,list):raise ContractError('Corpus files must contain B07 sample arrays/JSONL')
        samples.extend(value)
    partitions=manifest['partitions']
    if 'historical_development_holdout' in partitions:
        if any(ids for role,ids in partitions.items() if role not in ('train','historical_development_holdout')):
            raise ContractError('B23 never consumes independent future evaluation')
        partitions={'train':partitions['train'],'development':partitions['historical_development_holdout']}
        manifest={**manifest,'original_partition_names':list(manifest['partitions']),'partitions':partitions}
    audit=validate_partitions(samples,partitions,frozen_at=manifest['frozen_at'])
    if manifest.get('group_manifest'):
        ref=manifest['group_manifest'];p=Path(ref['path']);p=p if p.is_absolute() else Path(path).parent/p
        groups=checked_json(p,ref['sha256'])
        roles={i:role for role,ids in partitions.items() for i in ids}
        for component in groups['components']:
            members=component['sample_ids']
            if len({roles[i] for i in members if i in roles})>1:
                raise ContractError('Frozen B22 event/origin/near-duplicate component crosses partitions')
        audit['frozen_group_manifest_sha256']=ref['sha256']
    for name in ('projection_coverage','adjudication'):
        if manifest.get(name):
            ref=manifest[name];p=Path(ref['path']);p=p if p.is_absolute() else Path(path).parent/p
            manifest['_'+name]=checked_json(p,ref['sha256']);audit[name+'_sha256']=ref['sha256']
    return samples,manifest,audit


def verify_base(provenance_path):
    metadata=json.loads(Path(provenance_path).read_text(encoding='utf-8'))
    if (metadata.get('status')!='complete' or metadata.get('repository')!=REPOSITORY
            or metadata.get('revision')!=REVISION or metadata.get('license')!='apache-2.0'):
        raise ContractError('Fixed public base is not complete/qualified')
    base=Path(metadata['local_path'])
    hashes={r['file']:r['sha256'] for r in metadata['files']}
    if hashes.get('model.safetensors')!=WEIGHT_SHA256 or hashes.get('tokenizer.json')!=TOKENIZER_SHA256:
        raise ContractError('Base weight/tokenizer identity mismatch')
    for name,expected in hashes.items():
        if file_sha(base/name)!=expected:raise ContractError('Base file hash mismatch: '+name)
    return {'repository':REPOSITORY,'revision':REVISION,'local_path':str(base.resolve()),'file_sha256':hashes,
            'identity_sha256':digest(hashes)}


def validate_adapter_identity(record,base_identity,protocol_sha256):
    if (record.get('base_identity')!=base_identity or record.get('protocol_sha256')!=protocol_sha256
            or record.get('training_prompt_version')!=TRAINING_PROMPT_VERSION):
        raise ContractError('Adapter/base/protocol identity mismatch')


def encode_training(samples,tokenizer,protocol):
    rows=[]
    for sample in samples:
        projected=prompt_sample(sample);projected['target']=deepcopy(sample['target'])
        encoded=encode_sample(projected,tokenizer,max_length=protocol['max_length'],eos_token_id=151645,pad_token_id=151643)
        encoded.update(prompt_sha256=digest(training_prompt(sample).encode('utf-8')),sample_sha256=digest(sample),
                       training_prompt_version=TRAINING_PROMPT_VERSION)
        if encoded['status']=='encoded':
            audit_encoding(encoded)
        rows.append(encoded)
    return rows


def require_development_prompts(samples,tokenizer,protocol):
    rows=[{'sample_id':s['id'],'prompt_tokens':len(tokenizer.encode(training_prompt(s),add_special_tokens=False)),
           'prompt_sha256':digest(training_prompt(s).encode())} for s in samples]
    for row in rows:row['eligible']=row['prompt_tokens']<=protocol['comparison']['max_input_tokens']
    if not rows or not all(row['eligible'] for row in rows):
        lengths=[row['prompt_tokens'] for row in rows]
        raise ContractError('INCOMPLETE_HISTORICAL_DEVELOPMENT_PROMPTS_BEFORE_TRAINING: '+
                            json.dumps({'count':len(rows),'lengths':sorted(set(lengths)),
                                        'budget':protocol['comparison']['max_input_tokens']}))
    return rows


def require_full_coverage(encoded,partitions,protocol):
    expected=protocol['required_partition_counts']
    if {role:len(ids) for role,ids in partitions.items()}!=expected:
        raise ContractError('Frozen partition counts must remain all 42 train and 14 development cases')
    by_id={row['id']:row for row in encoded};wanted=[i for ids in partitions.values() for i in ids]
    if len(encoded)!=len(by_id) or set(wanted)!=set(by_id):
        raise ContractError('Complete encoding must cover each frozen case exactly once')
    excluded=[{'id':r['id'],'status':r['status'],'prompt_tokens':r['prompt_tokens'],
               'required_tokens':r['required_tokens']} for r in encoded
              if r['status']!='encoded' or r['prompt_tokens']>protocol['comparison']['max_input_tokens']]
    if excluded:raise ContractError('PARTIAL_B23_BATCH_FORBIDDEN: '+json.dumps(excluded))
    steps=math.ceil(len(partitions['train'])/protocol['gradient_accumulation_steps'])
    if protocol['max_optimizer_steps']<steps:
        raise ContractError('Optimizer step cap would omit frozen training cases')
    return {'partition_counts':expected,'complete_encoded':len(encoded),'exclusions':[],
            'required_optimizer_steps':steps,'all_inputs_fit_common_budget':True}


def verify_frozen_projection(samples,manifest,protocol,encoded,corpus_sha256):
    if (protocol.get('corpus_manifest_sha256')!=corpus_sha256
            or protocol.get('projection_coverage_sha256')!=manifest.get('projection_coverage',{}).get('sha256')):
        raise ContractError('Frozen corpus/protocol/coverage binding mismatch')
    coverage=manifest['_projection_coverage']
    if (coverage['selected_rule']!=PROJECTION_RULE or coverage['max_length']!=protocol['max_length']
            or coverage['max_input_tokens']!=protocol['comparison']['max_input_tokens']):
        raise ContractError('Frozen projection rule or token budget mismatch')
    expected={r['id']:r for r in coverage['rows']};actual={r['id']:r for r in encoded}
    reviewed={r['id']:r for r in manifest['_adjudication']['rows']}
    if set(expected)!=set(actual) or set(reviewed)!=set(actual):raise ContractError('Frozen coverage/review IDs differ')
    for sample in samples:
        row=actual[sample['id']];gold=expected[sample['id']]
        ids=[r['id'] for r in prompt_sample(sample)['input']['sources']]
        if (row['prompt_sha256']!=gold['prompt_sha256'] or ids!=gold['source_ids']
                or row['prompt_tokens']!=gold['prompt_tokens'] or row['target_tokens']!=gold['target_tokens']
                or row['required_tokens']!=gold['total'] or reviewed[sample['id']]['accepted_target']!=sample['target']):
            raise ContractError('Frozen reviewed prompt/target/complete encoding mismatch: '+sample['id'])
    return {'verified_cases':len(actual),'projection_coverage_sha256':manifest['projection_coverage']['sha256'],
            'all_prompt_source_ids_and_complete_lengths_match':True}


def audit_encoding(row):
    ids,labels,mask=row['input_ids'],row['labels'],row['attention_mask']
    if len(ids)!=len(labels) or len(ids)!=len(mask):raise ContractError('Loss tensor lengths differ')
    active=[i for i,m in enumerate(mask) if m]
    prompt=active[:row['prompt_tokens']];target=active[row['prompt_tokens']:]
    if (not target or any(labels[i]!=-100 for i in prompt)
            or any(labels[i]!=-100 for i,m in enumerate(mask) if not m)
            or any(labels[i]!=ids[i] for i in target) or labels[target[-1]]!=151645):
        raise ContractError('Actual prompt/padding/target/EOS loss mask invalid')
    return {'prompt_labels_masked':True,'padding_labels_masked':True,
            'supervised_target_tokens':len(target),'eos_supervised':True}


def causal_masked_loss(logits,labels):
    import torch.nn.functional as F
    return F.cross_entropy(logits[:,:-1,:].float().reshape(-1,logits.shape[-1]),
                           labels[:,1:].reshape(-1),ignore_index=-100)


@contextmanager
def run_lock(directory):
    path=Path(directory)/'writer.lock';fd=os.open(path,os.O_CREAT|os.O_RDWR)
    locked=False
    try:
        if os.fstat(fd).st_size==0:os.write(fd,b' ')
        os.lseek(fd,0,os.SEEK_SET)
        try:
            if os.name=='nt':
                import msvcrt;msvcrt.locking(fd,msvcrt.LK_NBLCK,1)
            else:
                import fcntl;fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError as error:raise FileExistsError('ORIGINAL_TRAINING_RUN_STILL_OWNS_LOCK') from error
        locked=True;yield
    finally:
        if locked:
            os.lseek(fd,0,os.SEEK_SET)
            if os.name=='nt':
                import msvcrt;msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
            else:
                import fcntl;fcntl.flock(fd,fcntl.LOCK_UN)
        os.close(fd)


def offline_environment(directory):
    root=Path(directory)/'cache'
    for key,name in [('HF_HOME','hf'),('TORCH_HOME','torch'),('CUDA_CACHE_PATH','cuda')]:
        path=root/name;path.mkdir(parents=True,exist_ok=True);os.environ[key]=str(path)
    os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
                      WANDB_DISABLED='true',TOKENIZERS_PARALLELISM='false',CUBLAS_WORKSPACE_CONFIG=':4096:8')


def gpu_ready():
    import torch
    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported():raise RuntimeError('BF16_CUDA_DEVICE_REQUIRED')
    result=subprocess.run(['nvidia-smi','--query-compute-apps=pid,process_name','--format=csv,noheader'],
                          capture_output=True,text=True,check=True)
    for line in result.stdout.splitlines():
        parts=line.split(',',1)
        if len(parts)==2 and 'python' in parts[1].lower() and int(parts[0])!=os.getpid():
            raise RuntimeError('GPU_OTHER_PYTHON_PROCESS_ACTIVE:'+parts[0].strip())
    free,total=torch.cuda.mem_get_info()
    if free<6*1024**3:raise RuntimeError('GPU_FREE_MEMORY_INSUFFICIENT_FOR_FROZEN_CANDIDATE')
    return {'device':torch.cuda.get_device_name(0),'free_bytes':free,'total_bytes':total,
            'bf16':True,'torch':torch.__version__,'cuda':torch.version.cuda}


def load_tokenizer(base):
    from transformers import AutoTokenizer
    tokenizer=AutoTokenizer.from_pretrained(base['local_path'],local_files_only=True,trust_remote_code=False)
    tokenizer.backend_tokenizer.no_truncation();tokenizer.backend_tokenizer.no_padding()
    if (tokenizer.eos_token_id,tokenizer.pad_token_id)!=(151645,151643):raise ContractError('Fixed B07 EOS/PAD mismatch')
    return tokenizer


def load_model(base):
    import torch
    from transformers import AutoModelForCausalLM
    return AutoModelForCausalLM.from_pretrained(base['local_path'],local_files_only=True,
                trust_remote_code=False,torch_dtype=torch.bfloat16,attn_implementation='sdpa').to('cuda:0')


def _adapter_fingerprint(model):
    from peft import get_peft_model_state_dict
    h=hashlib.sha256()
    for name,tensor in sorted(get_peft_model_state_dict(model).items()):
        h.update(name.encode());h.update(str(tensor.dtype).encode());h.update(str(tuple(tensor.shape)).encode())
        h.update(tensor.detach().contiguous().cpu().view(__import__('torch').uint8).numpy().tobytes())
    return h.hexdigest()


def _input_tensor(prompt,tokenizer,device):
    import torch
    ids=tokenizer.encode(prompt,add_special_tokens=False)
    return torch.tensor([ids],dtype=torch.long,device=device)


def initialize_lora(base,protocol):
    from peft import LoraConfig,TaskType,get_peft_model
    model=load_model(base);model.config.use_cache=False
    config=LoraConfig(task_type=TaskType.CAUSAL_LM,inference_mode=False,r=protocol['lora_r'],
        lora_alpha=protocol['lora_alpha'],lora_dropout=protocol['lora_dropout'],
        target_modules=protocol['target_modules'],bias='none',revision=REVISION)
    model=get_peft_model(model,config)
    if protocol.get('gradient_checkpointing'):
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant':False})
        model.enable_input_require_grads()
    if any(p.requires_grad and 'lora_' not in n for n,p in model.named_parameters()):
        raise RuntimeError('NON_LORA_TRAINABLE_PARAMETERS')
    return model


def memory_preflight(*,corpus_manifest,corpus_sha256,protocol_path,protocol_sha256,base_provenance,output):
    """One real longest-shape backward, independent initialization, zero optimizer steps."""
    protocol=validate_protocol(checked_json(protocol_path,protocol_sha256))
    samples,manifest,_=load_corpus(corpus_manifest,corpus_sha256)
    output=Path(output);output.mkdir(parents=True,exist_ok=False);offline_environment(output)
    state={'status':'preflighting','pid':os.getpid(),'started_at':now(),'corpus_sha256':corpus_sha256,
           'protocol_sha256':protocol_sha256,'seed':protocol['seed']+1,'candidate_seed':protocol['seed'],
           'optimizer_steps':0,'generation_calls':0,'training_started':False}
    save(output/'state.json',state)
    with run_lock(output):
        try:
            import torch
            random.seed(state['seed']);torch.manual_seed(state['seed']);torch.cuda.manual_seed_all(state['seed'])
            torch.set_num_threads(4);state['device']=gpu_ready();torch.cuda.reset_peak_memory_stats()
            base=verify_base(base_provenance);state['base_identity']=base
            tokenizer=load_tokenizer(base);encoded=encode_training(samples,tokenizer,protocol)
            state['coverage']=require_full_coverage(encoded,manifest['partitions'],protocol)
            state['frozen_projection']=verify_frozen_projection(samples,manifest,protocol,encoded,corpus_sha256)
            longest=max(encoded,key=lambda r:r['required_tokens'])
            state.update(sample_id=longest['id'],sequence_tokens=longest['required_tokens'])
            save(output/'state.json',state)
            model=initialize_lora(base,protocol);model.train();before=_adapter_fingerprint(model)
            inputs={k:torch.tensor([longest[k]],dtype=torch.long,device='cuda:0') for k in ('input_ids','labels','attention_mask')}
            with torch.autocast('cuda',dtype=torch.bfloat16):result=model(**inputs)
            if not torch.isfinite(result.loss):raise RuntimeError('NONFINITE_PREFLIGHT_LOSS')
            state['loss']=float(result.loss.detach());result.loss.backward();torch.cuda.synchronize()
            state.update(peak_cuda_allocated_bytes=torch.cuda.max_memory_allocated(),
                         peak_cuda_reserved_bytes=torch.cuda.max_memory_reserved(),
                         free_cuda_bytes=torch.cuda.mem_get_info()[0],
                         parameter_fingerprint_unchanged=before==_adapter_fingerprint(model),
                         gradients_finite=all(bool(torch.isfinite(p.grad).all()) for p in model.parameters() if p.grad is not None))
            if not state['parameter_fingerprint_unchanged'] or not state['gradients_finite']:
                raise RuntimeError('PREFLIGHT_PARAMETER_OR_GRADIENT_FAILURE')
            state.update(status='complete',completed_at=now(),forward_backward_complete=True)
            save(output/'state.json',state);print(json.dumps(state,ensure_ascii=False),flush=True)
            del result,inputs,model;gc.collect();torch.cuda.empty_cache()
            return state
        except Exception as error:
            state.update(status='failed',failed_at=now(),error=type(error).__name__+': '+str(error))
            try:
                state.update(peak_cuda_allocated_bytes=torch.cuda.max_memory_allocated(),
                             peak_cuda_reserved_bytes=torch.cuda.max_memory_reserved(),free_cuda_bytes=torch.cuda.mem_get_info()[0])
            except Exception:pass
            save(output/'state.json',state);raise


def run_training(*,corpus_manifest,corpus_sha256,protocol_path,protocol_sha256,
                 base_provenance,output,memory_preflight_path=None):
    """Explicit frozen inputs only. Existing runs are never overwritten/restarted."""
    protocol=validate_protocol(checked_json(protocol_path,protocol_sha256))
    samples,manifest,partition_audit=load_corpus(corpus_manifest,corpus_sha256)
    output=Path(output)
    output.mkdir(parents=True,exist_ok=False)
    (output/'implementation.py').write_bytes(Path(__file__).read_bytes())
    offline_environment(output)
    state={'status':'preparing','pid':os.getpid(),'started_at':now(),'output':str(output.resolve()),
           'corpus_manifest':str(Path(corpus_manifest).resolve()),'corpus_sha256':corpus_sha256,
           'protocol_path':str(Path(protocol_path).resolve()),'protocol_sha256':protocol_sha256,
           'implementation_sha256':file_sha(output/'implementation.py'),
           'training_prompt_version':TRAINING_PROMPT_VERSION,'optimizer_steps':0,'promotion':False}
    save(output/'state.json',state)
    started=time.monotonic()
    with run_lock(output):
        try:
            base=verify_base(base_provenance);state['base_identity']=base
            save(output/'partition_audit.json',partition_audit);save(output/'protocol.json',protocol)
            import torch
            random.seed(protocol['seed']);torch.manual_seed(protocol['seed']);torch.cuda.manual_seed_all(protocol['seed'])
            torch.set_num_threads(4)
            state['device']=gpu_ready();torch.cuda.reset_peak_memory_stats()
            tokenizer=load_tokenizer(base)
            indexed={s['id']:s for s in samples}
            encoded_all=encode_training(samples,tokenizer,protocol);save(output/'encoded_all.json',encoded_all)
            coverage=require_full_coverage(encoded_all,manifest['partitions'],protocol)
            save(output/'complete_coverage.json',coverage)
            state['frozen_projection']=verify_frozen_projection(samples,manifest,protocol,encoded_all,corpus_sha256)
            if memory_preflight_path is None:raise ContractError('Completed longest-shape memory preflight required')
            preflight=json.loads(Path(memory_preflight_path).read_text(encoding='utf-8'))
            if (preflight.get('status')!='complete' or not preflight.get('forward_backward_complete')
                    or preflight.get('optimizer_steps')!=0 or preflight.get('generation_calls')!=0
                    or preflight.get('corpus_sha256')!=corpus_sha256 or preflight.get('protocol_sha256')!=protocol_sha256
                    or preflight.get('base_identity')!=base or preflight.get('seed')==protocol['seed']
                    or preflight.get('sequence_tokens')!=max(r['required_tokens'] for r in encoded_all)):
                raise ContractError('Memory preflight does not match this frozen run')
            state.update(memory_preflight_sha256=file_sha(memory_preflight_path),memory_preflight_pid=preflight['pid'],
                         seed=protocol['seed'],seed_reset_after_independent_preflight=True)
            by_id={r['id']:r for r in encoded_all}
            encoded=[by_id[i] for i in manifest['partitions']['train']]
            save(output/'encoded_train.json',encoded);accepted=list(encoded)
            dev=[indexed[i] for i in manifest['partitions']['development']]
            dev_audit=require_development_prompts(dev,tokenizer,protocol)
            save(output/'development_prompt_audit.json',dev_audit)
            random.Random(protocol['seed']).shuffle(accepted)
            model=initialize_lora(base,protocol)
            trainable=[(n,p) for n,p in model.named_parameters() if p.requires_grad]
            if not trainable or any('lora_' not in n for n,p in trainable):raise RuntimeError('NON_LORA_TRAINABLE_PARAMETERS')
            state.update(trainable_parameter_count=sum(p.numel() for _,p in trainable),
                         trainable_names=[n for n,p in trainable],adapter_before_sha256=_adapter_fingerprint(model),
                         status='training',accepted_train_ids=[r['id'] for r in accepted],
                         rejected_train_ids=[r['id'] for r in encoded if r['status']!='encoded'])
            save(output/'state.json',state)
            optimizer=torch.optim.AdamW([p for _,p in trainable],lr=protocol['learning_rate'],
                weight_decay=protocol['weight_decay'],betas=(0.9,0.999),eps=1e-8)
            model.train();logs=[];accum=protocol['gradient_accumulation_steps']
            for begin in range(0,len(accepted),accum):
                if state['optimizer_steps']>=protocol['max_optimizer_steps']:break
                group=accepted[begin:begin+accum];optimizer.zero_grad(set_to_none=True);losses=[]
                for row in group:
                    inputs={k:torch.tensor([row[k]],dtype=torch.long,device='cuda:0') for k in ('input_ids','attention_mask','labels')}
                    with torch.autocast('cuda',dtype=torch.bfloat16):result=model(**inputs)
                    if not torch.isfinite(result.loss):raise RuntimeError('NONFINITE_TRAINING_LOSS')
                    if not logs and not losses:
                        shifted=inputs['labels'][:,1:];active=shifted!=-100
                        selected=result.logits[:,:-1,:].detach()[active].float().cpu()
                        target=shifted[active].detach().cpu()
                        manual=torch.nn.functional.cross_entropy(selected,target).item()
                        audit={'model_loss':result.loss.detach().float().item(),'selected_supervised_ce':manual,
                               'absolute_difference':abs(manual-result.loss.detach().float().item()),
                               'supervised_tokens':int(active.sum().item()),'sample_id':row['id'],
                               'mask':audit_encoding(row)}
                        if audit['absolute_difference']>1e-4:raise RuntimeError('ACTUAL_MODEL_LOSS_MASK_MISMATCH')
                        save(output/'actual_loss_audit.json',audit)
                        del selected,target
                    losses.append(result.loss.detach().float().item());(result.loss/len(group)).backward()
                    del inputs,result
                norm=torch.nn.utils.clip_grad_norm_([p for _,p in trainable],protocol['gradient_clip_norm'])
                optimizer.step();state['optimizer_steps']+=1
                checkpoint=output/'checkpoints'/f"step-{state['optimizer_steps']:04d}"
                model.save_pretrained(checkpoint,safe_serialization=True,save_embedding_layers=False)
                row={'step':state['optimizer_steps'],'sample_ids':[r['id'] for r in group],
                     'mean_microbatch_loss':sum(losses)/len(losses),'microbatch_losses':losses,
                     'supervised_tokens':sum(r['target_tokens'] for r in group),'gradient_norm_before_clip':float(norm),
                     'elapsed_seconds':time.monotonic()-started,'at':now()}
                logs.append(row);save(output/'loss.json',logs)
                state.update(elapsed_seconds=time.monotonic()-started,peak_cuda_allocated_bytes=torch.cuda.max_memory_allocated(),
                             peak_cuda_reserved_bytes=torch.cuda.max_memory_reserved(),last_checkpoint=str(checkpoint.resolve()))
                save(output/'state.json',state);print(json.dumps({'stage':'train',**row},ensure_ascii=False),flush=True)
            model.eval();state['adapter_after_sha256']=_adapter_fingerprint(model)
            if state['adapter_after_sha256']==state['adapter_before_sha256']:raise RuntimeError('LORA_PARAMETERS_DID_NOT_CHANGE')
            adapter=output/'adapter';model.save_pretrained(adapter,safe_serialization=True,save_embedding_layers=False)
            identity={'base_identity':base,'protocol_sha256':protocol_sha256,'corpus_sha256':corpus_sha256,
                      'training_prompt_version':TRAINING_PROMPT_VERSION,
                      'files':{p.name:file_sha(p) for p in adapter.iterdir() if p.is_file()},
                      'optimizer_steps':state['optimizer_steps'],'saved_at':now()}
            save(output/'adapter_identity.json',identity)
            # A forward-only reload probe, not a second generation attempt.
            eligible_ids={r['sample_id'] for r in dev_audit if r['eligible']}
            probe=next(s for s in dev if s['id'] in eligible_ids)
            probe_input=_input_tensor(training_prompt(probe),tokenizer,'cuda:0')
            with torch.no_grad():logits=model(input_ids=probe_input).logits[:,-1,:].float().cpu()
            from safetensors.torch import save_file
            save_file({'logits':logits},str(output/'reload_probe.safetensors'))
            save(output/'reload_probe.json',{'sample_id':probe['id'],'prompt_sha256':digest(training_prompt(probe).encode()),
                  'logits_file_sha256':file_sha(output/'reload_probe.safetensors'),'generation_calls':0})
            del logits,probe_input,model,optimizer;gc.collect();torch.cuda.empty_cache()
            state.update(status='training_complete',training_completed_at=now(),elapsed_seconds=time.monotonic()-started)
            save(output/'state.json',state)
            comparison=compare_local(samples,manifest,protocol,base,identity,output)
            state.update(status='complete',completed_at=now(),elapsed_seconds=time.monotonic()-started,
                         comparison_summary=comparison,peak_cuda_allocated_bytes=torch.cuda.max_memory_allocated(),
                         peak_cuda_reserved_bytes=torch.cuda.max_memory_reserved())
            save(output/'state.json',state)
            return state
        except Exception as error:
            state.update(status='failed',failed_at=now(),error=type(error).__name__+': '+str(error),elapsed_seconds=time.monotonic()-started)
            save(output/'state.json',state);raise


def compare_local(samples,manifest,protocol,base,adapter_identity,output):
    """One generation per arm/case. Invalid JSON is scored, never repaired/retried."""
    import torch
    from peft import PeftModel
    from safetensors.torch import load_file
    output=Path(output)
    # Caller has the actual frozen protocol-file SHA, not a reserialized surrogate.
    state=json.loads((output/'state.json').read_text(encoding='utf-8'))
    validate_adapter_identity(adapter_identity,base,state['protocol_sha256'])
    for name,expected in adapter_identity['files'].items():
        if file_sha(output/'adapter'/name)!=expected:raise ContractError('Saved adapter bytes changed: '+name)
    config=json.loads((output/'adapter/adapter_config.json').read_text(encoding='utf-8'))
    if Path(config['base_model_name_or_path']).resolve()!=Path(base['local_path']).resolve() or config.get('revision')!=REVISION:
        raise ContractError('PEFT adapter configuration does not bind fixed local base')
    indexed={s['id']:s for s in samples};dev=[indexed[i] for i in manifest['partitions']['development']]
    tokenizer=load_tokenizer(base)
    rows=json.loads((output/'comparison.json').read_text(encoding='utf-8')) if (output/'comparison.json').exists() else []
    completed={(r['arm'],r['sample_id']) for r in rows}
    if len(completed)!=len(rows):raise ContractError('Duplicate saved comparison generation')
    for row in rows:
        sample=indexed[row['sample_id']]
        if (row['status']!='generated' or row['prompt_sha256']!=digest(training_prompt(sample).encode())
                or row['output_sha256']!=digest(row['output'].encode())):
            raise ContractError('Existing comparison record changed or incomplete')
    if len(dev)!=protocol['required_partition_counts']['development']:
        raise ContractError('Partial development comparison forbidden')
    require_development_prompts(dev,tokenizer,protocol)
    for arm in ('base','adapter'):
        pending=[s for s in dev if (arm,s['id']) not in completed]
        if not pending:continue
        model=load_model(base)
        if arm=='adapter':
            model=PeftModel.from_pretrained(model,str(output/'adapter'),is_trainable=False,local_files_only=True)
        model.eval();model.config.use_cache=True
        if arm=='adapter':
            # The saved forward-only probe was made with use_cache=False.
            # Matching it is distinct from both arms' cache-enabled generation.
            model.config.use_cache=False
            probe=json.loads((output/'reload_probe.json').read_text(encoding='utf-8'));sample=indexed[probe['sample_id']]
            ids=_input_tensor(training_prompt(sample),tokenizer,'cuda:0')
            with torch.no_grad():actual=model(input_ids=ids).logits[:,-1,:].float().cpu()
            expected=load_file(str(output/'reload_probe.safetensors'))['logits']
            error=(actual-expected).abs().max().item()
            loaded_fingerprint=_adapter_fingerprint(model)
            save(output/'reload_check.matched-settings.json',{'sample_id':sample['id'],'max_abs_logit_error':error,
                 'argmax_equal':bool(actual.argmax()==expected.argmax()),'generation_calls':0,
                 'probe_use_cache':False,'generation_use_cache_both_arms':True,
                 'reloaded_parameter_fingerprint':loaded_fingerprint,
                 'saved_parameter_fingerprint':state['adapter_after_sha256']})
            if loaded_fingerprint!=state['adapter_after_sha256']:raise RuntimeError('RELOADED_ADAPTER_PARAMETERS_CHANGED')
            if error>0.02 or actual.argmax()!=expected.argmax():raise RuntimeError('RELOADED_ADAPTER_INFERENCE_MISMATCH')
            model.config.use_cache=True
            del ids,actual,expected
        for sample in pending:
            prompt=training_prompt(sample);ids=_input_tensor(prompt,tokenizer,'cuda:0')
            request={'sample_id':sample['id'],'arm':arm,'prompt_sha256':digest(prompt.encode()),
                     'input_sha256':digest(prompt_sample(sample)['input']),
                     'parameters':{**protocol['comparison'],'eos_token_id':151645,'pad_token_id':151643,
                                   'training_prompt_version':TRAINING_PROMPT_VERSION},'target_included':False,
                     'base_identity_sha256':base['identity_sha256'],'classification':'historical_development_only'}
            folder=output/'comparison'/arm/('sample-'+digest(sample['id'].encode())[:20])
            folder.mkdir(parents=True,exist_ok=False)
            save(folder/'request.json',request);(folder/'prompt.txt').write_text(prompt,encoding='utf-8')
            start=time.monotonic();generated_at=now()
            if ids.shape[1]>protocol['comparison']['max_input_tokens']:
                raise ContractError('Partial development comparison forbidden: '+sample['id'])
            else:
                with torch.no_grad():generated=model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),
                    do_sample=False,max_new_tokens=protocol['comparison']['max_new_tokens'],
                    eos_token_id=151645,pad_token_id=151643,temperature=None,top_p=None,top_k=None)
                tokens=generated[0,ids.shape[1]:].tolist();visible=list(tokens)
                if visible and visible[-1]==151645:visible.pop()
                text=tokenizer.decode(visible,skip_special_tokens=False,clean_up_tokenization_spaces=False)
                raw_text=tokenizer.decode(tokens,skip_special_tokens=False,clean_up_tokenization_spaces=False)
                checked_at=now();validation=validate_response(text,sample,generated_at=checked_at)
                scores=score_response(validation,sample['target'])
                parsed=validation['parsed'] if isinstance(validation['parsed'],dict) else {}
                row={**request,'status':'generated','output':text,'output_sha256':digest(text.encode()),
                     'generated_token_ids':tokens,'raw_decoded':raw_text,'validation':validation,'scores':scores,
                     'field_exact':{k:k in parsed and parsed[k]==sample['target'][k] for k in sorted(ANSWER_FIELDS)},
                     'generated_at':checked_at,'elapsed_seconds':time.monotonic()-start,
                     'stopping_reason':'eos' if tokens and tokens[-1]==151645 else 'max_new_tokens'}
            save(folder/'result.json',row);rows.append(row);save(output/'comparison.json',rows)
            print(json.dumps({'stage':'compare','arm':arm,'sample_id':sample['id'],'status':row['status'],
                              'all_critical_correct':(row.get('scores') or {}).get('all_critical_correct')},ensure_ascii=False),flush=True)
            del ids
        del model;gc.collect();torch.cuda.empty_cache()
    for identity in manifest['partitions']['development']:
        paired=[r for r in rows if r['sample_id']==identity]
        if len(paired)!=2 or paired[0]['prompt_sha256']!=paired[1]['prompt_sha256']:
            raise RuntimeError('BASE_ADAPTER_INPUT_PAIR_MISMATCH')
    summary={'scope':'historical_development_only','independent_future_evaluation':False,'promotion':False,'arms':{}}
    for arm in ('base','adapter'):
        group=[r for r in rows if r['arm']==arm]
        summary['arms'][arm]={'cases':len(group),'generated':sum(r['status']=='generated' for r in group),
            'accepted_outputs':sum(bool((r.get('validation') or {}).get('accepted_output')) for r in group),
            'all_critical_correct_B13':sum(bool((r.get('scores') or {}).get('all_critical_correct')) for r in group),
            'field_exact_counts':{k:sum(bool((r.get('field_exact') or {}).get(k)) for r in group) for k in sorted(ANSWER_FIELDS)}}
    save(output/'comparison_summary.json',summary)
    return summary


def resume_comparison(*,corpus_manifest,corpus_sha256,protocol_path,protocol_sha256,base_provenance,output):
    """Continue saved training without an optimizer or repeated generations."""
    output=Path(output);protocol=validate_protocol(checked_json(protocol_path,protocol_sha256))
    samples,manifest,_=load_corpus(corpus_manifest,corpus_sha256)
    state=json.loads((output/'state.json').read_text(encoding='utf-8'))
    if state.get('status')!='failed' or not state.get('training_completed_at') or state.get('optimizer_steps')!=11:
        raise ContractError('Resume expects the existing completed training and failed comparison')
    if state['protocol_sha256']!=protocol_sha256 or state['corpus_sha256']!=corpus_sha256:
        raise ContractError('Resume frozen inputs differ')
    encoded=json.loads((output/'encoded_all.json').read_text(encoding='utf-8'))
    require_full_coverage(encoded,manifest['partitions'],protocol)
    verify_frozen_projection(samples,manifest,protocol,encoded,corpus_sha256)
    base=verify_base(base_provenance)
    if base!=state['base_identity']:raise ContractError('Resume base differs')
    identity=json.loads((output/'adapter_identity.json').read_text(encoding='utf-8'))
    with run_lock(output):
        previous=output/'state.before-comparison-resume.json'
        with previous.open('xb') as f:f.write((output/'state.json').read_bytes())
        state['previous_failure']={'failed_at':state.pop('failed_at',None),'error':state.pop('error',None)}
        (output/'resume-implementation.py').write_bytes(Path(__file__).read_bytes())
        state.update(status='resuming_comparison',original_training_pid=state['pid'],pid=os.getpid(),resume_started_at=now())
        state['resume_implementation_sha256']=file_sha(output/'resume-implementation.py')
        save(output/'state.json',state);offline_environment(output)
        try:
            import torch
            torch.set_num_threads(4);random.seed(protocol['seed']);torch.manual_seed(protocol['seed']);torch.cuda.manual_seed_all(protocol['seed'])
            gpu_ready();torch.cuda.reset_peak_memory_stats()
            summary=compare_local(samples,manifest,protocol,base,identity,output)
            state.update(status='complete',completed_at=now(),comparison_summary=summary,
                         elapsed_seconds=(datetime.now(timezone.utc)-parse_timestamp(state['started_at'])).total_seconds(),
                         reload_validation_path='reload_check.matched-settings.json',
                         peak_cuda_allocated_bytes=max(state['peak_cuda_allocated_bytes'],torch.cuda.max_memory_allocated()),
                         peak_cuda_reserved_bytes=max(state['peak_cuda_reserved_bytes'],torch.cuda.max_memory_reserved()))
            save(output/'state.json',state);return state
        except Exception as error:
            state.update(status='failed',failed_at=now(),error=type(error).__name__+': '+str(error))
            save(output/'state.json',state);raise


def score_strict_output(validation,sample,reviewed):
    """Root-reviewed exact eight fields and literal Unicode-offset span F1."""
    critical=sorted(ANSWER_FIELDS-{'unknowns'})
    valid=bool(validation.get('valid_json') and validation.get('required_fields_and_types'))
    parsed=validation.get('parsed') if isinstance(validation.get('parsed'),dict) else {}
    target=sample['target']
    if reviewed['accepted_target']!=target:raise ContractError('Strict score target differs from root adjudication')
    exact={k:valid and k in parsed and parsed[k]==target[k] for k in critical}
    focus=next(r for r in sample['input']['sources'] if r['id']==sample['input']['focus_source_id'])
    own=focus['text'].split('\n[引用]',1)[0];spans={}
    for field in ('conditions','reported_action'):
        gold=reviewed['spans'][field]
        for item in gold:
            if own[item['start']:item['end']]!=item['text']:raise ContractError('Root span not in literal focus body')
        prediction=parsed.get(field);values=prediction if isinstance(prediction,list) else [prediction] if isinstance(prediction,str) else []
        predicted=[];mapping_valid=valid
        for text in values:
            start=own.find(text) if isinstance(text,str) and text else -1
            if start<0:mapping_valid=False
            else:predicted.append({'text':text,'start':start,'end':start+len(text)})
        g={i for s in gold for i in range(s['start'],s['end'])}
        p={i for s in predicted for i in range(s['start'],s['end'])}
        f1=(2*len(p&g)/(len(p)+len(g)) if p or g else 1.0) if mapping_valid else 0.0
        span_exact=bool(exact[field] and predicted==gold)
        spans[field]={'ordered_span_exact':span_exact,'character_f1':f1,'gold_positive':bool(g),
                      'prediction_mapping_valid':mapping_valid,'gold':gold,'predicted':predicted,
                      'mapping':'first literal occurrence in focus own text; no gold-guided alignment'}
        exact[field]=span_exact
    return {'valid_json':bool(validation.get('valid_json')),'valid_nine_field_schema':valid,
            'valid_source_association':bool(validation.get('valid_source_association')),
            'field_exact':exact,'eight_fields_and_structure':bool(all(exact.values()) and validation.get('accepted_output')),
            'unknowns_literal_exact':bool(valid and parsed.get('unknowns')==target['unknowns']),
            'spans':spans,'invalid_json_or_schema_scored_wrong':not valid}


def evaluate_saved_comparison(*,output,corpus_manifest,corpus_sha256,protocol_path,protocol_sha256):
    """Score retained outputs only; never generate, repair, train or alter labels."""
    output=Path(output);samples,manifest,_=load_corpus(corpus_manifest,corpus_sha256)
    protocol=validate_protocol(checked_json(protocol_path,protocol_sha256))
    state=json.loads((output/'state.json').read_text(encoding='utf-8'))
    if state['corpus_sha256']!=corpus_sha256 or state['protocol_sha256']!=protocol_sha256:
        raise ContractError('Saved comparison belongs to another frozen run')
    original=output/'comparison.json';rows=json.loads(original.read_text(encoding='utf-8'))
    indexed={s['id']:s for s in samples};reviews={r['id']:r for r in manifest['_adjudication']['rows']}
    expected={(arm,i) for arm in ('base','adapter') for i in manifest['partitions']['development']}
    if len(rows)!=28 or {(r['arm'],r['sample_id']) for r in rows}!=expected:
        raise ContractError('Strict evaluation requires all 14 matched pairs exactly once')
    scored=[]
    for row in rows:
        if row['status']!='generated':raise ContractError('Incomplete generation in retained pair')
        sample=indexed[row['sample_id']]
        if digest(training_prompt(sample).encode())!=row['prompt_sha256'] or digest(row['output'].encode())!=row['output_sha256']:
            raise ContractError('Saved prompt/output bytes do not match the frozen case')
        scored.append({'arm':row['arm'],'sample_id':row['sample_id'],'prompt_sha256':row['prompt_sha256'],
             'output_sha256':row['output_sha256'],'strict':score_strict_output(row['validation'],sample,reviews[sample['id']]),
             'B13_containment':row['scores'],'event_family':sample['event_family'],
             'gold_claim_type':sample['target']['claim_type'],'gold_reference_status':sample['target']['reference_status']})
    def aggregate(group):
        fields=sorted(ANSWER_FIELDS-{'unknowns'})
        spans={}
        for field in ('conditions','reported_action'):
            positive=[r for r in group if r['strict']['spans'][field]['gold_positive']]
            spans[field]={'all_cases':len(group),
                'macro_character_f1_all':sum(r['strict']['spans'][field]['character_f1'] for r in group)/len(group) if group else None,
                'positive_cases':len(positive),
                'macro_character_f1_positive':sum(r['strict']['spans'][field]['character_f1'] for r in positive)/len(positive) if positive else None,
                'ordered_span_exact':sum(r['strict']['spans'][field]['ordered_span_exact'] for r in group),
                'unmappable_or_invalid_predictions':sum(not r['strict']['spans'][field]['prediction_mapping_valid'] for r in group)}
        return {'cases':len(group),'valid_json':sum(r['strict']['valid_json'] for r in group),
            'valid_nine_field_schema':sum(r['strict']['valid_nine_field_schema'] for r in group),
            'valid_source_association':sum(r['strict']['valid_source_association'] for r in group),
            'eight_fields_exact_and_structure':sum(r['strict']['eight_fields_and_structure'] for r in group),
            'field_exact_counts':{f:sum(r['strict']['field_exact'][f] for r in group) for f in fields},
            'unknowns_literal_exact':sum(r['strict']['unknowns_literal_exact'] for r in group),
            'B13_containment_all_critical':sum(r['B13_containment']['all_critical_correct'] for r in group),
            'span_metrics':spans}
    arms={}
    for arm in ('base','adapter'):
        group=[r for r in scored if r['arm']==arm]
        arms[arm]={'all':aggregate(group),'by_event':{event:aggregate([r for r in group if r['event_family']==event]) for event in sorted({r['event_family'] for r in group})},
                   'by_claim_type':{kind:aggregate([r for r in group if r['gold_claim_type']==kind]) for kind in sorted({r['gold_claim_type'] for r in group},key=str)}}
    report={'generated_at':now(),'original_comparison_sha256':file_sha(original),'corpus_sha256':corpus_sha256,
            'protocol_sha256':protocol_sha256,'scope':'14 historical development inputs; 28 retained single generations',
            'arms':arms,'cases':scored,'new_generation_calls':0,'promotion':False,
            'span_policy':'Unicode focus-body offsets; ordered literal span exact; first literal occurrence; malformed JSON/schema or unmappable span scores zero. Both valid empty spans F1=1; no positive cases means positive F1=null.',
            'limits':['unknowns literal agreement is not semantic accuracy','no independent future evaluation',
                      'reported-action spans include nonfinancial self-reports and do not certify financial execution']}
    save(output/'strict_evaluation.json',report)
    return report
