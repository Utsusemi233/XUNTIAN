"""Build private source packets from explicit local archive paths; no collection or model calls."""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from xuntian.contracts import parse_timestamp
from xuntian.experience import ResearchStore
from xuntian.sources import read_qq_jsonl, read_video_index


def run_source_demo(qq_jsonl, video_dir, annotations, output_dir, *, start_line=1, end_line=None,
                    cutoffs=()) -> dict:
    """Return and save real adapted objects and packets. Annotation text is supplied, never inferred."""
    sources = read_qq_jsonl(qq_jsonl, start_line=start_line, end_line=end_line) + read_video_index(video_dir)
    annotation_path = Path(annotations).resolve()
    annotations = json.loads(annotation_path.read_text(encoding='utf-8-sig'))
    viewpoints = annotations.get('viewpoints', [])
    reflections = annotations.get('reflections', [])
    store = ResearchStore(sources, viewpoints, reflections)
    # All original source references and annotation clocks are checked by packet construction.
    acquisitions = sorted(parse_timestamp(row['acquired_at']) for row in sources if row['acquired_at'])
    generation = [parse_timestamp(row['generated_at']) for row in [*viewpoints, *reflections]]
    latest = max([*acquisitions, *generation])
    qq_times = sorted(parse_timestamp(row['acquired_at']) for row in sources
                      if row['kind'] == 'chat_message' and row['acquired_at'])
    scenarios = [('latest_system', latest.isoformat(), 'system_acquired'),
                 ('latest_public_reconstruction', latest.isoformat(), 'public_reconstruction')]
    if qq_times:
        scenarios += [('before_qq_acquisition', (qq_times[0] - timedelta(microseconds=1)).isoformat(), 'system_acquired'),
                      ('at_qq_acquisition', qq_times[0].isoformat(), 'system_acquired')]
    if reflections:
        first = min(parse_timestamp(row['generated_at']) for row in reflections)
        scenarios += [('before_reflection_generation', (first - timedelta(microseconds=1)).isoformat(), 'system_acquired')]
    scenarios += [('requested_' + str(i), cutoff, 'system_acquired') for i, cutoff in enumerate(cutoffs)]
    packets = {name: store.packet(cutoff, availability_mode=mode) for name, cutoff, mode in scenarios}
    result = {'source_count': len(sources), 'viewpoint_count': len(viewpoints), 'reflection_count': len(reflections),
              'private_annotations': str(annotation_path), 'sources': sources, 'viewpoints': viewpoints,
              'reflections': reflections, 'packets': packets, 'model_calls': 0,
              'notes': ['Public reconstruction does not mean historical system acquisition.',
                        'Frame index acquisition and caption publication remain unknown where absent.']}
    output = Path(output_dir).resolve()
    output.mkdir(parents=True, exist_ok=True)
    target = output / 'source_demo.json'
    with target.open('x', encoding='utf-8', newline='\n') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    return {'output': str(target), 'source_count': len(sources), 'viewpoint_count': len(viewpoints),
            'reflection_count': len(reflections), 'packet_counts': {name: {key: len(packet[key])
             for key in ('sources', 'viewpoints', 'reflections', 'exclusions')} for name, packet in packets.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--qq-jsonl', required=True)
    parser.add_argument('--video-dir', required=True)
    parser.add_argument('--annotations', required=True)
    parser.add_argument('--out', required=True)
    parser.add_argument('--start-line', type=int, default=1)
    parser.add_argument('--end-line', type=int)
    parser.add_argument('--cutoff', action='append', default=[])
    args = parser.parse_args()
    print(json.dumps(run_source_demo(args.qq_jsonl, args.video_dir, args.annotations, args.out,
        start_line=args.start_line, end_line=args.end_line, cutoffs=args.cutoff), ensure_ascii=False))


if __name__ == '__main__':
    main()
