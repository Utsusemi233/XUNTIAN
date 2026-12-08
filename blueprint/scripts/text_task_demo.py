"""Export labelled development samples, whole-group splits and local token encoding."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.text_tasks import build_instruction_sample, encode_sample, split_by_event_time


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sources', required=True)
    parser.add_argument('--specs', required=True)
    parser.add_argument('--tokenizer-dir', required=True, help='Local pinned tokenizer/config/provenance only; no network loading')
    parser.add_argument('--output-dir', required=True, help='New directory, retained if a later step fails')
    parser.add_argument('--train-cutoff', required=True)
    parser.add_argument('--max-length', type=int, required=True)
    parser.add_argument('--pad-to', type=int)
    args = parser.parse_args(argv)
    from tokenizers import Tokenizer
    root = Path(args.output_dir)
    root.mkdir(parents=True, exist_ok=False)
    sources = json.loads(Path(args.sources).read_text(encoding='utf-8'))
    specs = json.loads(Path(args.specs).read_text(encoding='utf-8'))
    samples = [build_instruction_sample(spec, sources) for spec in specs]
    split = split_by_event_time(samples, train_cutoff=args.train_cutoff)
    directory = Path(args.tokenizer_dir)
    provenance = json.loads((directory/'provenance.json').read_text(encoding='utf-8'))
    for item in provenance['files']:
        if hashlib.sha256((directory/item['file']).read_bytes()).hexdigest() != item['sha256']:
            raise ValueError('Local tokenizer/config differs from pinned download: ' + item['file'])
    config = json.loads((directory/'tokenizer_config.json').read_text(encoding='utf-8'))
    # This candidate explicitly targets the pinned Qwen2.5 ChatML format.
    if provenance['repository'] != 'Qwen/Qwen2.5-0.5B-Instruct':
        raise ValueError('This demo prompt has not been checked for a different base family')
    tokenizer = Tokenizer.from_file(str(directory/'tokenizer.json'))
    tokenizer.no_padding()
    tokenizer.no_truncation()
    eos, pad = tokenizer.token_to_id(config['eos_token']), tokenizer.token_to_id(config['pad_token'])
    if eos is None or pad is None:
        raise ValueError('Pinned tokenizer does not contain the configured EOS/PAD')
    encoded = [encode_sample(sample, tokenizer, max_length=args.max_length, pad_to=args.pad_to,
                             eos_token_id=eos, pad_token_id=pad) for sample in samples]
    for sample, row in zip(samples, encoded):
        if row['status'] != 'encoded':
            continue
        target_ids = [label for label in row['labels'] if label != -100]
        target_text = tokenizer.decode(target_ids[:-1], skip_special_tokens=False)
        expected = json.dumps(sample['target'], ensure_ascii=False, sort_keys=True, separators=(',', ':'))
        if target_text != expected or target_ids[-1] != eos:
            raise ValueError('Target roundtrip failed: ' + row['id'])
        if any(label != -100 for label, mask in zip(row['labels'], row['attention_mask']) if not mask):
            raise ValueError('Padding unexpectedly participates in loss')
    def write_json(name, value):
        with (root/name).open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write('\n')
    def write_jsonl(name, rows):
        with (root/name).open('x', encoding='utf-8') as stream:
            for row in rows:
                stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + '\n')
    write_jsonl('samples.jsonl', samples)
    write_jsonl('encoded.jsonl', [row for row in encoded if row['status'] == 'encoded'])
    write_json('rejected.json', [row for row in encoded if row['status'] != 'encoded'])
    write_json('split.json', split)
    for partition in ('train', 'evaluation', 'development', 'pending'):
        selected = set(split[partition])
        write_jsonl(partition + '_encoded.jsonl', [row for row in encoded if row['id'] in selected and row['status'] == 'encoded'])
    summary = dict(generated_at=datetime.now(timezone.utc).isoformat(), sample_count=len(samples),
                   event_family_count=len({s['event_family'] for s in samples}), component_count=len(split['components']),
                   encoded_count=sum(row['status'] == 'encoded' for row in encoded),
                   rejected_count=sum(row['status'] != 'encoded' for row in encoded),
                   partitions={key: len(split[key]) for key in ('train', 'evaluation', 'development', 'pending')},
                   evaluation_status=split['evaluation_status'], tokenizer_repository=provenance['repository'],
                   tokenizer_revision=provenance['revision'], tokenizer_package_version=version('tokenizers'),
                   eos_token_id=eos, pad_token_id=pad, model_weights_present=False, adapter=None,
                   base_adapter_match='not_tested_no_causal_model_weights_or_adapter',
                   quantization=None, training_performed=False, model_calls=0,
                   code_sha256={name: hashlib.sha256((Path(__file__).resolve().parents[1]/name).read_bytes()).hexdigest()
                                for name in ('xuntian/text_tasks.py', 'scripts/text_task_demo.py')})
    write_json('summary.json', summary)
    print(json.dumps(dict(output_dir=str(root), **summary), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
