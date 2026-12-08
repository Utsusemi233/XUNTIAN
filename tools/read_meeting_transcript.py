"""Read bounded windows from saved native meeting copies; preserve ASR variants.

No meeting/UI/network access. Label groups are not verified utterance identities.
Only adjacent exact repeated text lines are folded in the reading projection.
"""
import argparse
from datetime import datetime, time
import hashlib
import importlib.util
import json
from pathlib import Path
import re

CAPTURE = re.compile(r'^=== capture (.+); original copied text follows ===$')
CLOCK = re.compile(r'^\d{2}:\d{2}:\d{2}$')
MAX_BYTES = 4 * 1024 * 1024
UI_FOOTERS = (
    ('问问AI', '翻译', '声源语言', '翻译语言', '同时显示双语', '语音识别设置', '行业领域'),
    ('问问AI', '翻译'),
)


def clock(value):
    if not CLOCK.fullmatch(value):
        raise ValueError('EXACT_HH_MM_SS_REQUIRED')
    return time.fromisoformat(value)


def projection(lines):
    kept, folded = [], []
    previous = None
    for number, text in lines:
        if text and text == previous:
            folded.append(number)
        else:
            kept.append(text)
        previous = text
    return '\n'.join(kept).strip('\n'), folded


def parse_captures(text):
    numbered = list(enumerate(text.splitlines(), 1))
    starts = [(i, CAPTURE.fullmatch(line)) for i, (_, line) in enumerate(numbered)
              if CAPTURE.fullmatch(line)]
    if not starts:
        raise ValueError('NATIVE_CAPTURE_MARKERS_REQUIRED')
    captures = []
    leading = numbered[:starts[0][0]]
    if any(line.strip() for _, line in leading):
        captures.append({'captureNumber': 0, 'capturedAt': None, 'dateLabel': None,
                         'events': [], 'unanchored': leading})
    for position, (start, match) in enumerate(starts):
        stamp = datetime.fromisoformat(match.group(1))
        if stamp.tzinfo is None or stamp.utcoffset() is None:
            raise ValueError('CAPTURE_TIMEZONE_REQUIRED')
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(numbered)
        body = numbered[start + 1:stop]
        nonempty = [i for i, (_, line) in enumerate(body) if line.strip()]
        # Only complete, observed UI suffixes are removed. Individual labels or
        # the same sequence followed by speech remain part of the source text.
        for footer in UI_FOOTERS:
            if (len(nonempty) >= len(footer) and
                    tuple(body[i][1] for i in nonempty[-len(footer):]) == footer):
                body = body[:nonempty[-len(footer)]]
                break
        headers = []
        for i in range(len(body) - 1):
            speaker, displayed = body[i][1], body[i + 1][1]
            if speaker.strip() and not CLOCK.fullmatch(speaker) and CLOCK.fullmatch(displayed):
                clock(displayed)
                headers.append(i)
        events = []
        for j, index in enumerate(headers):
            end = headers[j + 1] if j + 1 < len(headers) else len(body)
            chunk = body[index + 2:end]
            visible, folded = projection(chunk)
            events.append({'speaker': body[index][1], 'displayedTime': body[index + 1][1],
                           'text': visible, 'lineStart': body[index][0],
                           'lineEnd': body[end - 1][0], 'foldedLineNumbers': folded})
        captures.append({'captureNumber': position + 1, 'capturedAt': match.group(1),
                         'dateLabel': stamp.date().isoformat(), 'events': events,
                         'unanchored': body[:headers[0]] if headers else body})
    return captures


def read_window(path, start, end, limit=120):
    first, last = clock(start), clock(end)
    if first >= last:
        raise ValueError('POSITIVE_SAME_DAY_DISPLAY_CLOCK_WINDOW_REQUIRED')
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('LABEL_GROUP_LIMIT_1_TO_500_REQUIRED')
    path = Path(path).resolve(strict=True)
    before = path.stat()
    if before.st_size > MAX_BYTES:
        raise ValueError('TRANSCRIPT_EXCEEDS_4_MIB')
    raw = path.read_bytes()
    after = path.stat()
    signature = lambda st: (st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    if signature(before) != signature(after) or len(raw) != before.st_size:
        raise ValueError('TRANSCRIPT_CHANGED_DURING_READ')
    captures = parse_captures(raw.decode('utf-8-sig'))
    groups, unanchored = {}, []
    for capture in captures:
        selected = [e for e in capture['events'] if first <= clock(e['displayedTime']) < last]
        for event in selected:
            key = (capture['dateLabel'], event['speaker'], event['displayedTime'])
            group = groups.setdefault(key, {'captureDateLabel': key[0], 'speaker': key[1],
                                            'displayedTime': key[2], 'variants': []})
            variant = next((v for v in group['variants'] if v['text'] == event['text']), None)
            if variant is None:
                variant = {'text': event['text'], 'occurrences': []}
                group['variants'].append(variant)
            variant['occurrences'].append({k: event[k] for k in ('lineStart', 'lineEnd', 'foldedLineNumbers')} |
                                           {k: capture[k] for k in ('captureNumber', 'capturedAt')})
        # A cropped prefix has no reliable speaker/clock. Do not attach it to a
        # nearby event, even when its text looks familiar.
        if (selected or capture['captureNumber'] == 0) and capture['unanchored']:
            visible, folded = projection(capture['unanchored'])
            if visible:
                unanchored.append({'captureNumber': capture['captureNumber'],
                                   'capturedAt': capture['capturedAt'], 'text': visible,
                                   'lineStart': capture['unanchored'][0][0],
                                   'lineEnd': capture['unanchored'][-1][0],
                                   'foldedLineNumbers': folded,
                                   'speaker': None, 'displayedTime': None})
    if len(groups) > limit:
        raise ValueError('LABEL_GROUP_LIMIT_EXCEEDED_NARROW_WINDOW')
    ordered = [groups[k] for k in sorted(groups, key=lambda k: (k[0], k[2], k[1]))]
    return {'schema': 'NATIVE_MEETING_COPY_READ_V1', 'semanticRead': False, 'audioRead': False,
            'source': {'path': str(path), 'bytesAtRead': len(raw), 'sha256AtRead': hashlib.sha256(raw).hexdigest(),
                       'prefixIdentityIfLaterAppended': True, 'stableDuringRead': True},
            'window': {'startInclusive': start, 'endExclusive': end,
                       'clock': 'DISPLAYED_ASR_TIME; CAPTURE_DATE_IS_A_LABEL_NOT_CERTIFIED_SPEECH_DATE'},
            'parsedCaptureCount': len(captures), 'labelGroups': ordered,
            'unanchoredCropsFromSelectedCaptures': unanchored,
            'labelGroupsAreVerifiedUtteranceCount': False,
            'textVariantsAreAutomaticCorrections': False}


def publish(path, packet):
    writer_path = Path(__file__).with_name('prepare_chat_read.py')
    spec = importlib.util.spec_from_file_location('_meeting_new_file_writer', writer_path)
    writer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(writer)
    writer.write_new_bytes(path, (json.dumps(packet, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--start', required=True)
    parser.add_argument('--end', required=True)
    parser.add_argument('--limit', type=int, default=120)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    packet = read_window(args.input, args.start, args.end, args.limit)
    if args.out:
        publish(args.out, packet)
        print(json.dumps({'output': str(args.out), 'labelGroups': len(packet['labelGroups']),
                          'variants': sum(len(g['variants']) for g in packet['labelGroups']),
                          'unanchoredCrops': len(packet['unanchoredCropsFromSelectedCaptures']),
                          'semanticRead': False}, ensure_ascii=False))
    else:
        print(json.dumps(packet, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError) as exc:
        print(str(exc))
        raise SystemExit(2)
