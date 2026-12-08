"""Traceable chat instruction samples and loss encoding; no model calls or training."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from .contracts import ContractError, json_copy, parse_timestamp
from .experience import build_research_packet


PROMPT_VERSION = 'chat-evidence-chatml-v1'
SYSTEM = ('仅按给定来源提取稳定作者、明确引用、条件和操作自述。显示名不代替稳定身份；'
          '不知道的字段为null。参与者自述不认证为真实成交，不从邻句猜被引对象。输出JSON。')
INSTRUCTION = '分析focus_source_id，保留作者与引用的归属，区分条件句、操作自述及未知内容。'
ANSWER_FIELDS = {'author_id', 'quoted_source_id', 'quoted_author_id', 'reference_status',
                 'claim_type', 'conditions', 'reported_action', 'execution_verified', 'unknowns'}


def _required_string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ContractError(field + ' requires a nonempty string')


def _visible_projection(source, cutoff):
    # Whitelisted raw fields, never stored annotations, reflections or answers.
    keys = ('id', 'kind', 'author_id', 'author_name', 'event_at', 'acquired_at', 'generated_at', 'text')
    row = {key: deepcopy(source[key]) for key in keys}
    row['group_id'] = source['locator'].get('group_id')
    row['references'] = []
    clocks = [source['available_at']]
    for ref in source.get('references', []):
        if source['id'].startswith('wechat:') and not ref.get('available_at'):
            raise ContractError('WeChat reference requires its independent available_at')
        when = ref.get('available_at', source['available_at'])
        if when is None or parse_timestamp(when) > parse_timestamp(cutoff):
            continue
        row['references'].append(deepcopy(ref))
        clocks.append(when)
    observations = []
    for item in source.get('reference_observations', []):
        if item.get('available_at') and parse_timestamp(item['available_at']) <= parse_timestamp(cutoff):
            observations.append(deepcopy(item))
            clocks.append(item['available_at'])
    if observations:
        row['reference_observations'] = observations
    return row, clocks


def build_instruction_sample(spec, sources):
    """Construct a supervised sample from explicit labels, never infer labels.

    Required spec: id, source_ids, focus_source_id, input_cutoff, answer,
    answer_generated_at, answer_available_at, event_family, same_source_groups,
    versions and exposure. versions records prompt, tool, answer_generator,
    base_model and adapter; unknown model identities remain null. exposure is
    seen/unknown/held_out. A held-out claim must be supplied explicitly.
    """
    spec = json_copy(spec)
    for field in ('id', 'focus_source_id', 'event_family'):
        _required_string(spec.get(field), field)
    for field in ('source_ids', 'same_source_groups'):
        if not isinstance(spec.get(field), list) or not spec[field]:
            raise ContractError(field + ' requires a nonempty list')
        for value in spec[field]:
            _required_string(value, field)
        if len(set(spec[field])) != len(spec[field]):
            raise ContractError(field + ' contains duplicate identities')
    if spec.get('exposure') not in ('seen', 'unknown', 'held_out'):
        raise ContractError('exposure must be seen, unknown or explicitly held_out')
    versions = spec.get('versions')
    required_versions = {'prompt', 'tool', 'answer_generator', 'base_model', 'adapter'}
    if not isinstance(versions, dict) or not required_versions <= versions.keys():
        raise ContractError('versions must record prompt/tool/generator/base_model/adapter')
    if versions['prompt'] != PROMPT_VERSION:
        raise ContractError('Unsupported prompt version')
    _required_string(versions['tool'], 'versions.tool')
    for key in ('answer_generator', 'base_model', 'adapter'):
        if versions[key] is not None:
            _required_string(versions[key], 'versions.' + key)
    cutoff = spec['input_cutoff']
    answer_time = parse_timestamp(spec['answer_generated_at'])
    available_time = parse_timestamp(spec['answer_available_at'])
    if answer_time < parse_timestamp(cutoff) or available_time < answer_time:
        raise ContractError('Answer generation/availability cannot precede input cutoff/generation')
    packet = build_research_packet(cutoff, sources)
    visible = {source['id']: source for source in packet['sources']}
    missing = set(spec['source_ids']) - visible.keys()
    if missing:
        raise ContractError('Input source missing or unavailable at cutoff: ' + ', '.join(sorted(missing)))
    if spec['focus_source_id'] not in spec['source_ids']:
        raise ContractError('Focus source must be in source_ids')
    rows, clocks = [], []
    for identity in spec['source_ids']:
        row, times = _visible_projection(visible[identity], cutoff)
        rows.append(row)
        clocks.extend(times)
    projected = {row['id']: row for row in rows}
    focus = projected[spec['focus_source_id']]
    answer = spec.get('answer')
    if not isinstance(answer, dict) or set(answer) != ANSWER_FIELDS:
        raise ContractError('Answer fields must match the chat evidence task schema')
    if answer['author_id'] != focus['author_id']:
        raise ContractError('Answer author must match the stable source author, including null')
    if answer['execution_verified'] is not None:
        raise ContractError('Chat task cannot certify execution; execution_verified must remain null')
    if answer['claim_type'] not in (None, 'condition', 'self_report', 'question', 'utterance'):
        raise ContractError('Unsupported chat claim type; do not relabel self-report as verified fact')
    if answer['conditions'] is not None and not isinstance(answer['conditions'], list):
        raise ContractError('conditions must be a list or null')
    if not isinstance(answer['unknowns'], list):
        raise ContractError('unknowns must be an explicit list')
    target = answer['quoted_source_id']
    if answer['reference_status'] not in ('explicit_same_group_id', 'not_confirmed'):
        raise ContractError('reference_status must preserve explicit or unconfirmed state')
    if (target is None) != (answer['reference_status'] == 'not_confirmed'):
        raise ContractError('reference_status conflicts with the quoted target')
    if target is not None:
        links = [ref for ref in focus['references'] if ref.get('source_id') == target]
        if not links or target not in projected:
            raise ContractError('Quoted target must have a visible explicit link and original source')
        parent = projected[target]
        if (parent['group_id'] != focus['group_id'] or parent['group_id'] is None or
                parent['id'].split(':', 1)[0] != focus['id'].split(':', 1)[0]):
            raise ContractError('Quoted target must retain the confirmed same-group identity')
        if answer['quoted_author_id'] != parent['author_id']:
            raise ContractError('Quoted author must match the target stable author')
    elif answer['quoted_author_id'] is not None:
        raise ContractError('Unknown quoted target cannot establish a quoted author')
    evidence_at = max(clocks, key=parse_timestamp)
    available_at = max([cutoff, evidence_at, spec['answer_generated_at'], spec['answer_available_at']], key=parse_timestamp)
    return dict(id=spec['id'], task='chat_evidence_extraction', instruction=INSTRUCTION,
                input=dict(input_cutoff=cutoff, focus_source_id=spec['focus_source_id'], sources=rows),
                target=deepcopy(answer), source_refs=deepcopy(spec['source_ids']),
                source_artifacts=[{k: deepcopy(v) for k, v in visible[identity].items()
                                   if k not in ('available_at', 'availability_basis')} for identity in spec['source_ids']],
                input_cutoff=cutoff, answer_generated_at=spec['answer_generated_at'],
                answer_available_at=spec['answer_available_at'], evidence_available_at=evidence_at,
                available_at=available_at, event_family=spec['event_family'],
                same_source_groups=spec['same_source_groups'], exposure=spec['exposure'],
                versions=versions, annotation_provenance=deepcopy(spec.get('annotation_provenance')))


def split_by_event_time(samples, *, train_cutoff):
    """Keep transitive event/origin/source components together; no random split.

    Late answers to historical inputs are pending, not future evaluation. A future
    component is evaluation only when every member was explicitly held out.
    """
    samples = list(samples)
    boundary = parse_timestamp(train_cutoff)
    ids = [sample['id'] for sample in samples]
    if len(set(ids)) != len(ids):
        raise ContractError('Duplicate sample identity')
    parents = list(range(len(samples)))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    seen = {}
    for i, sample in enumerate(samples):
        keys = [('event', sample['event_family'])]
        keys += [('origin', x) for x in sample['same_source_groups']]
        keys += [('source', x) for x in sample['source_refs']]
        for key in keys:
            if key in seen:
                parents[root(i)] = root(seen[key])
            else:
                seen[key] = i
    components = {}
    for i, sample in enumerate(samples):
        components.setdefault(root(i), []).append(sample)
    result = dict(train=[], evaluation=[], development=[], pending=[], components=[], train_cutoff=train_cutoff)
    for group in components.values():
        first = min((s['input_cutoff'] for s in group), key=parse_timestamp)
        last = max((s['input_cutoff'] for s in group), key=parse_timestamp)
        ready = max((s['available_at'] for s in group), key=parse_timestamp)
        if parse_timestamp(ready) <= boundary:
            partition, reason = 'train', 'whole_component_available_by_training_cutoff'
        elif parse_timestamp(first) <= boundary:
            partition, reason = 'pending', 'component_crosses_cutoff_or_historical_answer_not_ready'
        elif all(s['exposure'] == 'held_out' for s in group):
            partition, reason = 'evaluation', 'independent_future_component_explicitly_held_out'
        else:
            partition, reason = 'development', 'future_component_seen_or_exposure_unknown'
        group_ids = [s['id'] for s in group]
        result[partition].extend(group_ids)
        result['components'].append(dict(sample_ids=group_ids, partition=partition, reason=reason,
                                         first_input_cutoff=first, last_input_cutoff=last, available_at=ready,
                                         event_families=sorted({s['event_family'] for s in group})))
    result['evaluation_status'] = 'available' if result['evaluation'] else 'no_independent_unseen_future_groups'
    return result


def render_prompt(sample):
    """Explicit Qwen-compatible ChatML candidate prompt; the target is separate."""
    if sample['versions']['prompt'] != PROMPT_VERSION:
        raise ContractError('Unsupported prompt version')
    user = sample['instruction'] + '\n' + json.dumps(sample['input'], ensure_ascii=False, sort_keys=True)
    return ('<|im_start|>system\n' + SYSTEM + '<|im_end|>\n<|im_start|>user\n' + user +
            '<|im_end|>\n<|im_start|>assistant\n')


def encode_sample(sample, tokenizer, *, max_length, pad_to=None, padding_side='right',
                  eos_token_id=None, pad_token_id=None):
    """Encode a complete target or explicitly reject; prompt/padding labels=-100.

    tokenizer.encode(text, add_special_tokens=False) may return a list or an
    Encoding with .ids. Pre-enabled truncation/padding is rejected. No model,
    tokenizer vocabulary or adapter is changed by this function.
    """
    if not isinstance(max_length, int) or isinstance(max_length, bool) or max_length < 1:
        raise ContractError('max_length must be a positive integer')
    if getattr(tokenizer, 'truncation', None) is not None or getattr(tokenizer, 'padding', None) is not None:
        raise ContractError('Tokenizer must have truncation and padding disabled')
    if padding_side not in ('left', 'right'):
        raise ContractError('padding_side must be left or right')
    eos = eos_token_id if eos_token_id is not None else getattr(tokenizer, 'eos_token_id', None)
    pad = pad_token_id if pad_token_id is not None else getattr(tokenizer, 'pad_token_id', None)
    if not isinstance(eos, int) or isinstance(eos, bool) or eos < 0:
        raise ContractError('An explicit valid EOS token ID is required')
    def tokens(text):
        encoded = tokenizer.encode(text, add_special_tokens=False)
        return list(encoded.ids if hasattr(encoded, 'ids') else encoded)
    prompt = render_prompt(sample)
    target = json.dumps(sample['target'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    prompt_ids, target_ids = tokens(prompt), tokens(target)
    if not prompt_ids or not target_ids:
        raise ContractError('Prompt and target must both contain tokens')
    target_ids.append(eos)
    required = len(prompt_ids) + len(target_ids)
    result = dict(id=sample['id'], prompt_tokens=len(prompt_ids), target_tokens=len(target_ids),
                  required_tokens=required, max_length=max_length, target_sha256=hashlib.sha256(target.encode('utf-8')).hexdigest())
    if required > max_length:
        return dict(result, status='rejected_length', reason='complete_prompt_and_target_exceed_max_length; nothing_truncated')
    if pad_to is not None and (not isinstance(pad_to, int) or isinstance(pad_to, bool) or not required <= pad_to <= max_length):
        raise ContractError('pad_to must cover the complete sequence and not exceed max_length')
    padding = (pad_to or required) - required
    if padding and (not isinstance(pad, int) or isinstance(pad, bool) or pad < 0):
        raise ContractError('Padding requires an explicit valid PAD token ID')
    ids = prompt_ids + target_ids
    labels = [-100] * len(prompt_ids) + target_ids
    mask = [1] * required
    if padding_side == 'right':
        ids, labels, mask = ids + [pad] * padding, labels + [-100] * padding, mask + [0] * padding
    else:
        ids, labels, mask = [pad] * padding + ids, [-100] * padding + labels, [0] * padding + mask
    return dict(result, status='encoded', input_ids=ids, labels=labels, attention_mask=mask,
                padding_side=padding_side, padding_tokens=padding)
