"""B31 root-frozen, label-separated evaluation. No database or training entry."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
from datetime import datetime,timezone
import hashlib,json,os,secrets
from pathlib import Path

from .contracts import ContractError,parse_timestamp
from .text_tasks import ANSWER_FIELDS
from .text_inference import validate_response,score_response
from .text_training import (TRAINING_PROMPT_VERSION,training_prompt,score_strict_output,
                           checked_json,file_sha,verify_base,validate_adapter_identity)

P=Path('E:/XUNTIAN/workspace/private/research/blueprint-20261105')
MATERIALS=P/'text-forward-evaluation'
TRAINING=P/'text-training'
MATERIAL_PROTOCOL_SHA='3e083bb238ded30d214493f8978c634350eefc06fe806d53bfd2401f0522a8ea'
GREEDY_PROTOCOL_SHA='4cee19629097e487f347f11b7b366b20447644425b37d632a4d000a3061e69f6'
BASE_IDENTITY_SHA='6dbb5b55e9f5ccc742e90425f88381f95e9930d0aa31bca8d85ae29aa329907f'
ADAPTER_SHA='c824fa6f69a6fe0d0c38919b1067efad39a9f106b3dbb037cdda30fdca1833c1'
MODEL_IDS={'base_identity_sha256':BASE_IDENTITY_SHA,'adapter_sha256':ADAPTER_SHA,
           'greedy_protocol_sha256':GREEDY_PROTOCOL_SHA,'projection_version':TRAINING_PROMPT_VERSION}
ARMS=('base','adapter')
CASE_FILES=('sample.json','prompt.txt','baseline.json','record.json','projected_input.json')
AUTH_KEYS={'kind','classification','window_index','not_before','reviewed_at','frozen_at','export',
           'qualification','gold_sha256','interface_sha256','models','run_directory'}

def now():return datetime.now(timezone.utc).isoformat()
def digest(raw):return hashlib.sha256(raw).hexdigest()
def canonical(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def save_new(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n');f.flush();os.fsync(f.fileno())
def ref_read(ref):return checked_json(ref['path'],ref['sha256'])

def gate_authorization(path,sha256,*,_clock=None):
    auth=checked_json(path,sha256)
    if set(auth)!=AUTH_KEYS or auth['kind']!='B31_ROOT_FROZEN_INFERENCE_V1':raise ContractError('Invalid label-free authorization contract')
    if auth['classification'] not in ('REAL_ROOT_FROZEN_WINDOW','SYNTHETIC_FIXTURE'):
        raise ContractError('Unknown run classification')
    if _clock is not None and auth['classification']!='SYNTHETIC_FIXTURE':raise ContractError('Real window has no clock override')
    protocol=checked_json(MATERIALS/'protocol.json',MATERIAL_PROTOCOL_SHA)
    if type(auth['window_index']) is not int or auth['window_index'] not in (1,2):raise ContractError('Unknown frozen B31 window')
    window=protocol['windows'][auth['window_index']-1]
    when=_clock or now()
    # This gate precedes reads of export, sample, prompt, qualification or model.
    if parse_timestamp(when)<max(parse_timestamp(window['read_after']),parse_timestamp(auth['not_before']),parse_timestamp(auth['frozen_at'])):
        raise ContractError('EARLY_RUN_NO_MATERIAL_OR_MODEL_OPEN')
    if not (parse_timestamp(window['read_after'])<=parse_timestamp(auth['not_before'])<=parse_timestamp(auth['reviewed_at'])<=parse_timestamp(auth['frozen_at'])):
        raise ContractError('Root review/freeze must follow fixed read_after')
    if auth['models']!=MODEL_IDS:raise ContractError('Frozen B23 model/projection identities differ')
    if len(auth['gold_sha256'])!=64:raise ContractError('Private gold byte commitment required, never a gold path')
    return auth,window,when

def tokenizer():
    # Reuse the material port's pinned CPU loader, including its existing
    # matching Python 3.14 extension path. No model or SQLite read is performed.
    import sys
    sys.path.insert(0,str(MATERIALS))
    try:
        from forward_materials import load_tokenizer
        return load_tokenizer()
    finally:sys.path.remove(str(MATERIALS))
def token_count(t,text):
    result=t.encode(text,add_special_tokens=False)
    return len(result.ids if hasattr(result,'ids') else result)

def prompt_text(raw):
    # Match Python text-mode reading of the upstream Windows export. The raw
    # file hash and the LF renderer hash are separate, never overwritten.
    return raw.decode('utf-8').replace('\r\n','\n').replace('\r','\n')

def read_prompt(case):
    raw=Path(case['prompt_path']).read_bytes()
    if digest(raw)!=case['prompt_file_sha256']:raise ContractError('Frozen prompt file bytes changed')
    text=prompt_text(raw)
    if digest(text.encode('utf-8'))!=case['prompt_sha256']:raise ContractError('Frozen rendered prompt changed')
    return raw,text

def prepare_run(authorization,authorization_sha256,output,*,_clock=None,_tokenizer=None):
    auth,window,when=gate_authorization(authorization,authorization_sha256,_clock=_clock)
    output=Path(output).resolve()
    if output!=Path(auth['run_directory']).resolve():raise ContractError('Run directory must be frozen by root')
    interface=checked_json(MATERIALS/'interface_manifest.json',auth['interface_sha256'])
    if auth['classification']=='REAL_ROOT_FROZEN_WINDOW':
        if _tokenizer is not None:raise ContractError('No real tokenizer override')
        for item in interface['bindings']:
            if file_sha(item['path'])!=item['sha256']:raise ContractError('Material/projection binding changed: '+item['path'])
    export=ref_read(auth['export']);qualification=ref_read(auth['qualification'])
    if export['protocol_sha256']!=MATERIAL_PROTOCOL_SHA or export['window']!=window:raise ContractError('Export is not the frozen window')
    if not parse_timestamp(window['read_after'])<=parse_timestamp(export['generated_at'])<=parse_timestamp(auth['reviewed_at']):
        raise ContractError('Export/review clock conflict')
    if qualification['kind']!='B31_ROOT_QUALIFICATION_V1' or qualification['export_sha256']!=auth['export']['sha256']:
        raise ContractError('Root qualification must bind exact export bytes')
    if qualification['reviewed_at']!=auth['reviewed_at'] or not all(qualification[k] is True for k in
        ('overlap_checked','event_membership_checked','native_identity_checked','verbatim_spans_checked')):
        raise ContractError('Completed root event/overlap/identity/verbatim review required')
    cases=export['cases'];qrows={x['id']:x for x in qualification['cases']}
    if len(cases)>24 or export['census']['selected_first_ids']!=len(cases):raise ContractError('Original export denominator changed')
    if len(qrows)!=len(qualification['cases']) or {x['id'] for x in cases}!=set(qrows):raise ContractError('Qualification must retain every selected ID')
    scoring=qualification['score_case_ids']
    if len(scoring)!=len(set(scoring)) or set(scoring)!={x['id'] for x in qualification['cases'] if x['decision']=='admit'}:
        raise ContractError('Scoring denominator is every root-admitted ID, including length/failure/abstention')
    output.mkdir(parents=True,exist_ok=False)
    t=_tokenizer or tokenizer();mapping=[];public=[]
    for record in cases:
        q=qrows[record['id']]
        if q['decision'] not in ('admit','reject','no_valid_event'):raise ContractError('Unknown qualification decision')
        if q['decision']=='admit' and q['independent'] is not True:raise ContractError('No independent credit without root confirmation')
        directory=Path(record['case_directory']).resolve()
        if not directory.is_relative_to(Path(auth['export']['path']).resolve().parent/'cases'):
            raise ContractError('Case files must belong to the frozen material export')
        if set(q['files'])!=set(CASE_FILES):raise ContractError('Root must freeze all five case files')
        for name,expected in q['files'].items():
            if file_sha(directory/name)!=expected:raise ContractError('Root-frozen material changed: '+name)
        sample=json.loads((directory/'sample.json').read_text(encoding='utf-8'))
        if 'target' in sample or sample['id']!=record['id']:raise ContractError('Label-bearing or wrong inference sample')
        raw=(directory/'prompt.txt').read_bytes();prompt=prompt_text(raw)
        if digest(prompt.encode('utf-8'))!=record['prompt_sha256'] or training_prompt(sample)!=prompt:
            raise ContractError('Original label-blind B23 prompt mismatch')
        count=token_count(t,prompt)
        if count!=record['prompt_tokens']:raise ContractError('Export tokenizer count changed')
        status='no_valid_event' if q['decision']=='no_valid_event' else 'rejected_qualification' if q['decision']=='reject' else 'overlength' if count>4608 else 'ready'
        alias='case-'+secrets.token_hex(8)
        public.append({'case_alias':alias,'ordinal':record['ordinal'],'prompt_path':str(directory/'prompt.txt'),
                       'prompt_file_sha256':digest(raw),'prompt_sha256':record['prompt_sha256'],'prompt_tokens':count,'pre_status':status})
        mapping.append({'case_alias':alias,'id':record['id'],'case_directory':str(directory),
                        'event_group_id':q.get('event_group_id'),'scored':record['id'] in scoring,
                        'blind_ids':{arm:'output-'+secrets.token_hex(12) for arm in ARMS}})
    save_new(output/'private-map/mapping.json',mapping)
    save_new(output/'private-map/root_qualification.json',qualification)
    arm_order=list(ARMS);secrets.SystemRandom().shuffle(arm_order)
    save_new(output/'private-map/arm_order.json',arm_order)
    job={'kind':'B31_LABEL_FREE_JOB_V1','classification':auth['classification'],'prepared_at':when,
         'authorization':{'path':str(Path(authorization).resolve()),'sha256':authorization_sha256},
         'models':MODEL_IDS,'generation':{'do_sample':False,'max_new_tokens':512,'max_input_tokens':4608,'use_cache':True},
         'cases':public,'output_directory':str(output),'export_denominator':len(cases),'scoring_denominator':len(scoring),
         'mapping_sha256':file_sha(output/'private-map/mapping.json'),
         'window_status':'NO_VALID_EVENT' if not cases or all(q['decision']=='no_valid_event' for q in qrows.values())
                         else 'NO_INDEPENDENT_QUALIFIED_CASE' if not scoring else 'ROOT_QUALIFIED',
         'gold_present':False,'maximum_generation_calls':2*sum(x['pre_status']=='ready' for x in public)}
    save_new(output/'public_job.json',job)
    return {'job_path':str(output/'public_job.json'),'job_sha256':file_sha(output/'public_job.json'),
            'export_denominator':len(cases),'scoring_denominator':len(scoring),'ready':sum(x['pre_status']=='ready' for x in public)}


class B23Generator:
    """Lazy local generation. Only prompts enter this object; no sample or gold."""
    def __init__(self,arm):self.arm=arm;self.model=None;self.generation_started=False
    def __call__(self,request):
        self.generation_started=False
        import torch
        from .text_training import load_model,load_tokenizer,offline_environment
        if self.model is None:
            offline_environment(Path(request['runtime_directory']))
            base=verify_base(TRAINING/'base-provenance.json')
            identity=json.loads((TRAINING/'run-01/adapter_identity.json').read_text(encoding='utf-8'))
            validate_adapter_identity(identity,base,GREEDY_PROTOCOL_SHA)
            if base['identity_sha256']!=BASE_IDENTITY_SHA:raise ContractError('Base identity mismatch')
            for name,expected in identity['files'].items():
                if file_sha(TRAINING/'run-01/adapter'/name)!=expected:raise ContractError('Adapter bytes changed')
            torch.set_num_threads(4);torch.manual_seed(20261105)
            self.t=load_tokenizer(base);self.model=load_model(base)
            if self.arm=='adapter':
                from peft import PeftModel
                self.model=PeftModel.from_pretrained(self.model,str(TRAINING/'run-01/adapter'),is_trainable=False,local_files_only=True)
            self.model.eval();self.model.config.use_cache=True
        ids=torch.tensor([self.t.encode(request['prompt'],add_special_tokens=False)],dtype=torch.long,device='cuda:0')
        if ids.shape[1]>4608:return {'status':'overlength','text':None,'model_called':False}
        self.generation_started=True
        with torch.no_grad():result=self.model.generate(input_ids=ids,attention_mask=torch.ones_like(ids),do_sample=False,
            max_new_tokens=512,eos_token_id=151645,pad_token_id=151643,temperature=None,top_p=None,top_k=None)
        tokens=result[0,ids.shape[1]:].tolist();visible=tokens[:-1] if tokens and tokens[-1]==151645 else tokens
        text=self.t.decode(visible,skip_special_tokens=False,clean_up_tokenization_spaces=False)
        return {'status':'generated','text':text,'model_called':True,'token_ids':tokens,
                'stopping_reason':'eos' if tokens and tokens[-1]==151645 else 'max_new_tokens'}


def run_arm(job_path,job_sha256,arm,*,_transport=None,_clock=None):
    job=checked_json(job_path,job_sha256)
    auth,_,when=gate_authorization(job['authorization']['path'],job['authorization']['sha256'],_clock=_clock)
    if job.get('gold_present') is not False or any(set(c)!={'case_alias','ordinal','prompt_path','prompt_file_sha256','prompt_sha256','prompt_tokens','pre_status'} for c in job['cases']):
        raise ContractError('Inference job may contain only prompts and neutral execution metadata')
    if arm not in ARMS or job['models']!=MODEL_IDS or job['classification']!=auth['classification']:
        raise ContractError('Wrong arm or frozen job identity')
    if job['generation']!={'do_sample':False,'max_new_tokens':512,'max_input_tokens':4608,'use_cache':True}:
        raise ContractError('B23 greedy parameters must remain unchanged')
    if (_transport is None)!=(auth['classification']=='REAL_ROOT_FROZEN_WINDOW'):
        raise ContractError('Synthetic fixture cannot load real weights; real run cannot inject a transport')
    if auth['classification']=='REAL_ROOT_FROZEN_WINDOW':
        interface=checked_json(MATERIALS/'interface_manifest.json',auth['interface_sha256'])
        # Check execution code/protocol only. Never open prior chat corpora,
        # sample.json, qualification contents or private gold in this process.
        for item in interface['bindings']:
            path=Path(item['path'])
            if path.suffix=='.py' or path==TRAINING/'protocol-root-v2-5120.json':
                if file_sha(path)!=item['sha256']:raise ContractError('Inference code/protocol binding changed')
    out=Path(job['output_directory'])
    if out.resolve()!=Path(auth['run_directory']).resolve():raise ContractError('Wrong authorized run directory')
    save_new(out/f'private-raw/{arm}/arm_claim.json',{'pid':os.getpid(),'started_at':when,'job_sha256':job_sha256})
    transport=_transport or B23Generator(arm);failed=False;results=[]
    for case in job['cases']:
        row={'case_alias':case['case_alias'],'arm':arm,'prompt_sha256':case['prompt_sha256'],'started_at':_clock or now()}
        status=case['pre_status']
        if status!='ready':response={'status':status,'text':None,'model_called':False}
        elif failed:response={'status':'not_run_after_generation_failure','text':None,'model_called':False}
        else:
            raw,prompt=read_prompt(case)
            save_new(out/f"private-raw/{arm}/{case['case_alias']}.attempt.json",{'pid':os.getpid(),'started_at':_clock or now(),
                'prompt_file_sha256':digest(raw),'prompt_sha256':case['prompt_sha256']})
            request={'prompt':prompt,'case_alias':case['case_alias'],'ordinal':case['ordinal'],
                     'runtime_directory':str(out/f'private-raw/{arm}/runtime'),'parameters':job['generation']}
            try:
                response=transport(request)
                if response['status'] not in ('generated','abstained','refused','overlength','generation_failed'):
                    raise ContractError('Unknown completion disposition')
            except Exception as error:
                response={'status':'generation_failed','text':None,'model_called':getattr(transport,'generation_started',None),
                          'error':type(error).__name__+': '+str(error)}
            failed=response['status']=='generation_failed'
        row.update(response);row['generated_at']=_clock or now()
        row['output_sha256']=digest(row['text'].encode('utf-8')) if row.get('text') is not None else None
        save_new(out/f"private-raw/{arm}/{case['case_alias']}.json",row);results.append(row)
    save_new(out/f'private-raw/{arm}/complete.json',{'completed_at':_clock or now(),'rows':len(results),
        'status':'failed' if failed else 'complete','dispositions':dict(Counter(r['status'] for r in results)),
        'model_calls_known':sum(r['model_called'] is True for r in results),'model_calls_unknown':sum(r['model_called'] is None for r in results)})
    return results

def receipt(out,arm,case):
    path=Path(out)/f"private-raw/{arm}/{case['case_alias']}.json"
    if not path.exists():return {'status':'generation_completion_unknown','text':None,'model_called':None}
    try:value=json.loads(path.read_text(encoding='utf-8'))
    except (ValueError,UnicodeError):return {'status':'corrupt_receipt','text':None,'raw_receipt_sha256':file_sha(path),'model_called':None}
    if value.get('prompt_sha256')!=case['prompt_sha256'] or (value.get('text') is not None and digest(value['text'].encode())!=value['output_sha256']):
        raise ContractError('Retained receipt does not match frozen prompt/output bytes')
    return value

def anonymize(job_path,job_sha256,*,_clock=None):
    job=checked_json(job_path,job_sha256);out=Path(job['output_directory'])
    gate_authorization(job['authorization']['path'],job['authorization']['sha256'],_clock=_clock)
    for arm in ARMS:
        if not (out/f'private-raw/{arm}/complete.json').exists():raise ContractError('Both arm terminal records required before blind export')
    mapping=checked_json(out/'private-map/mapping.json',job['mapping_sha256'])
    indexed={r['case_alias']:r for r in mapping}
    (out/'blind').mkdir(exist_ok=False)
    for case in job['cases']:
        if indexed[case['case_alias']]['scored']:
            raw,_=read_prompt(case)
            (out/'blind'/f"{case['case_alias']}.txt").write_bytes(raw)
        for arm in ARMS:
            row=receipt(out,arm,case)
            save_new(out/'blind'/f"{indexed[case['case_alias']]['blind_ids'][arm]}.json",{
                'blind_id':indexed[case['case_alias']]['blind_ids'][arm],'case_alias':case['case_alias'],
                'completion_status':row['status'],'text':row.get('text')})
    save_new(out/'blind/manifest.json',{'export_denominator':job['export_denominator'],'scoring_denominator':job['scoring_denominator'],
        'window_status':job['window_status'],'arm_mapping_present':False,'gold_present':False})
    return {'blind_directory':str(out/'blind'),'mapping_directory':str(out/'private-map')}


def score_run(job_path,job_sha256,gold_path,gold_sha256,*,blind_dispositions=None,_clock=None):
    """Private scoring process only; gold never enters run_arm/B23Generator."""
    job=checked_json(job_path,job_sha256);out=Path(job['output_directory'])
    auth,_,_=gate_authorization(job['authorization']['path'],job['authorization']['sha256'],_clock=_clock)
    for arm in ARMS:
        if not (out/f'private-raw/{arm}/complete.json').exists():raise ContractError('Both arm terminal records required before private gold is opened')
    if gold_sha256!=auth['gold_sha256']:raise ContractError('Gold must match root pre-generation commitment')
    gold=checked_json(gold_path,gold_sha256);qualification=ref_read(auth['qualification'])
    if not parse_timestamp(auth['reviewed_at'])<=parse_timestamp(gold['frozen_at'])<=parse_timestamp(auth['frozen_at']):
        raise ContractError('Private gold must be frozen before authorization/inference')
    golds={r['id']:r for r in gold['cases']}
    if set(golds)!=set(qualification['score_case_ids']) or len(golds)!=len(gold['cases']):
        raise ContractError('Gold must cover the entire root-frozen scoring denominator')
    mapping=checked_json(out/'private-map/mapping.json',job['mapping_sha256'])
    qrows={r['id']:r for r in qualification['cases']};indexed={r['case_alias']:r for r in mapping}
    for arm in ARMS:
        if not (out/f'private-raw/{arm}/complete.json').exists():raise ContractError('Both arm terminal records required before scoring')
    decisions={r['blind_id']:r['disposition'] for r in blind_dispositions or []}
    if any(v not in ('abstained','refused','answered','uncertain') for v in decisions.values()):raise ContractError('Unknown blind disposition')
    rows=[];baseline_rows=[]
    for case in job['cases']:
        bind=indexed[case['case_alias']];identity=bind['id'];q=qrows[identity]
        if bind['scored']!=(identity in golds):raise ContractError('Frozen denominator/mapping conflict')
        sample=None;review=None
        if bind['scored']:
            directory=Path(bind['case_directory'])
            for name,expected in q['files'].items():
                if file_sha(directory/name)!=expected:raise ContractError('Scoring source file changed: '+name)
            sample=json.loads((directory/'sample.json').read_text(encoding='utf-8'))
            gold_case=golds[identity]
            if gold_case['sample_sha256']!=q['files']['sample.json'] or gold_case['prompt_sha256']!=case['prompt_sha256']:
                raise ContractError('Private gold belongs to different input bytes')
            sample['target']=deepcopy(gold_case['target'])
            review={'accepted_target':gold_case['target'],'spans':gold_case['spans']}
            target_check=validate_response(canonical(gold_case['target']),sample,generated_at=gold['frozen_at'])
            if not target_check['accepted_output']:raise ContractError('Invalid root gold structure/source association')
            score_strict_output(target_check,sample,review) # validates literal gold offsets
            baseline=json.loads((directory/'baseline.json').read_text(encoding='utf-8'))
            fields=baseline['fields'];coverage=baseline['coverage'];covered={
                'author_id':coverage.get('author_id') is True,'quoted_source_id':coverage.get('quoted_source_id') is True,
                'quoted_author_id':coverage.get('quoted_author_id') is True,'reference_status':coverage.get('native_reference_status') is True}
            baseline_rows.append({'id':identity,'event_group_id':bind['event_group_id'],
                'covered':covered,'correct':{k:covered[k] and fields.get(k)==gold_case['target'][k] for k in covered},
                'semantic_abstained':['claim_type','conditions','reported_action'],
                'execution_verified_metadata_preserved':fields.get('execution_verified'),
                'execution_metadata_not_scored_as_model_null':True})
        for arm in ARMS:
            raw=receipt(out,arm,case);row={'id':identity,'arm':arm,'event_group_id':bind['event_group_id'],
                 'operational_status':raw['status'],'in_frozen_score_denominator':bind['scored'],
                 'blind_disposition':decisions.get(bind['blind_ids'][arm]),'strict':None,'B13_containment':None}
            if sample is not None:
                text=raw.get('text') if raw['status']=='generated' else None
                validation=validate_response(text,sample,generated_at=raw.get('generated_at',auth['frozen_at']))
                row.update(strict=score_strict_output(validation,sample,review),B13_containment=score_response(validation,sample['target']),validation=validation)
            rows.append(row)
    def aggregate(group):
        eligible=[r for r in group if r['in_frozen_score_denominator']];n=len(eligible)
        spans={}
        for f in ('conditions','reported_action'):
            positive=[r for r in eligible if r['strict']['spans'][f]['gold_positive']]
            spans[f]={'all_denominator':n,'positive_denominator':len(positive),
                'macro_f1_all':sum(r['strict']['spans'][f]['character_f1'] for r in eligible)/n if n else None,
                'macro_f1_positive':sum(r['strict']['spans'][f]['character_f1'] for r in positive)/len(positive) if positive else None,
                'ordered_span_exact':sum(r['strict']['spans'][f]['ordered_span_exact'] for r in eligible)}
        correct=sum(r['strict']['eight_fields_and_structure'] for r in eligible)
        return {'export_denominator':len(group),'frozen_score_denominator':n,
            'operational_dispositions':dict(Counter(r['operational_status'] for r in group)),
            'blind_semantic_dispositions':dict(Counter(r['blind_disposition'] or 'unreviewed' for r in group)),
            'strict_eight_correct':correct,'strict_eight_rate':correct/n if n else None,
            'strict_correct_yield_per_export':correct/len(group) if group else None,
            'valid_json':sum(r['strict']['valid_json'] for r in eligible),
            'valid_schema':sum(r['strict']['valid_nine_field_schema'] for r in eligible),
            'valid_source_association':sum(r['strict']['valid_source_association'] for r in eligible),
            'field_exact_counts':{f:sum(r['strict']['field_exact'][f] for r in eligible) for f in sorted(ANSWER_FIELDS-{'unknowns'})},
            'B13_containment_all_critical':sum(r['B13_containment']['all_critical_correct'] for r in eligible),
            'span_metrics':spans}
    baseline_metrics={}
    for f in ('author_id','quoted_source_id','quoted_author_id','reference_status'):
        covered=sum(r['covered'][f] for r in baseline_rows);correct=sum(r['correct'][f] for r in baseline_rows);n=len(baseline_rows)
        baseline_metrics[f]={'frozen_denominator':n,'covered':covered,'correct_when_covered':correct,
                             'full_denominator_correct_yield':correct/n if n else None,
                             'accuracy_when_covered':correct/covered if covered else None}
    report={'classification':job['classification'],'gold_sha256':gold_sha256,'job_sha256':job_sha256,
        'export_denominator':job['export_denominator'],'frozen_score_denominator':job['scoring_denominator'],
        'window_status':job['window_status'],'rows':rows,'baseline_rows':baseline_rows,'baseline_metadata_metrics':baseline_metrics,
        'arms':{arm:aggregate([r for r in rows if r['arm']==arm]) for arm in ARMS},
        'by_event':{event:{arm:aggregate([r for r in rows if r['arm']==arm and r['event_group_id']==event]) for arm in ARMS}
                    for event in sorted({r['event_group_id'] for r in rows if r['in_frozen_score_denominator']},key=str)},
        'baseline_semantic_abstention_denominator':len(baseline_rows),'new_model_calls':0,'promotion':False,
        'limits':['root qualification fixes independent cohort before outputs; operational full export retained',
                  'failure/refusal/abstention/length never removed from frozen scoring denominator',
                  'unstructured refusal text is not guessed; optional blind disposition is separate from mechanical scores',
                  'metadata baseline false execution marker is not converted into the model schema null',
                  'zero-event/positive denominators remain zero with null rates, not perfect accuracy']}
    save_new(out/'private-score/report.json',report)
    return report
