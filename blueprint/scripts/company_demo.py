"""Run the source-backed public company case without modifying its inputs."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.company import run_company_case


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', required=True)
    parser.add_argument('--sources', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--cutoff', required=True)
    parser.add_argument('--availability-mode', choices=('system_acquired', 'public_reconstruction'), default='system_acquired')
    args = parser.parse_args(argv)
    payload = json.loads(Path(args.case).read_text(encoding='utf-8'))
    sources = json.loads(Path(args.sources).read_text(encoding='utf-8'))
    generated_at = datetime.now(timezone.utc).isoformat()
    output = run_company_case(payload['case'], sources, cutoff=args.cutoff, generated_at=generated_at,
                              sensitivities=payload.get('sensitivities', []), availability_mode=args.availability_mode)
    target = Path(args.output)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Inputs and previous outputs are retained. The caller chooses a new destination.
    with target.open('x', encoding='utf-8') as stream:
        json.dump(output, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    statuses = [output['base']['status'], *[row['result']['status'] for row in output['sensitivities']]]
    print(json.dumps(dict(output=str(target), statuses=statuses, generated_at=generated_at), ensure_ascii=False))
    return 0 if all(value == 'computed' for value in statuses) else 2


if __name__ == '__main__':
    raise SystemExit(main())
