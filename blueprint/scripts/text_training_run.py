"""Explicit B23 offline run; requires root-supplied frozen corpus/protocol hashes."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from xuntian.text_training import run_training,memory_preflight,resume_comparison


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--corpus-manifest',type=Path,required=True)
    parser.add_argument('--corpus-sha256',required=True)
    parser.add_argument('--protocol',type=Path,required=True)
    parser.add_argument('--protocol-sha256',required=True)
    parser.add_argument('--base-provenance',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--preflight-only',action='store_true')
    parser.add_argument('--resume-comparison',action='store_true')
    parser.add_argument('--memory-preflight',type=Path)
    args=parser.parse_args()
    if args.preflight_only and args.resume_comparison:parser.error('Choose one operation')
    runner=memory_preflight if args.preflight_only else resume_comparison if args.resume_comparison else run_training
    extra={} if args.preflight_only or args.resume_comparison else {'memory_preflight_path':args.memory_preflight}
    value=runner(corpus_manifest=args.corpus_manifest,corpus_sha256=args.corpus_sha256,
        protocol_path=args.protocol,protocol_sha256=args.protocol_sha256,
        base_provenance=args.base_provenance,output=args.output,**extra)
    print(json.dumps(value,ensure_ascii=False))


if __name__=='__main__':main()
