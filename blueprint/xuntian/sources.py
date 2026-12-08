"""Read existing source exports without modifying their archives or clocks."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
from urllib.parse import quote

from .contracts import ConflictError, ContractError, validate_source_artifact


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def chat_artifact_id(platform: str, group_id: str, native_id: str) -> str:
    return ':'.join(quote(str(part), safe='') for part in (platform, group_id, native_id))


def read_qq_jsonl(path: str | Path, *, start_line: int = 1, end_line: int | None = None) -> list[dict]:
    """Adapt the existing QQ archive JSONL; firstCollectedAt remains the acquisition clock."""
    if isinstance(start_line, bool) or start_line < 1 or (end_line is not None and end_line < start_line):
        raise ContractError('Invalid 1-based source range')
    path = Path(path).resolve()
    raw = path.read_bytes()
    file_sha = _sha(raw)
    result = []
    for number, line in enumerate(raw.decode('utf-8-sig').splitlines(), 1):
        if number < start_line or (end_line is not None and number > end_line):
            continue
        if not line.strip():
            continue
        row = json.loads(line)
        message = row['message']
        group = str(row['gid'])
        native = str(message['id'])
        if str(row['id']) != native:
            raise ContractError('Wrapper and original message IDs disagree')
        sender = message['sender']
        uid, uin = sender.get('uid'), sender.get('uin')
        author = 'qq:uid:' + str(uid) if uid else ('qq:uin:' + str(uin) if uin else None)
        references = []
        for element in message['content'].get('elements', []):
            if element.get('type') != 'reply':
                continue
            data = deepcopy(element.get('data', element))
            target = data.get('referencedMessageId') or data.get('messageId')
            references.append({'source_id': chat_artifact_id('qq', group, str(target)) if target else None,
                               'native_message_id': str(target) if target else None,
                               'quoted_author_name': data.get('senderName'),
                               'quoted_author_uin': data.get('senderUin'), 'raw': data})
        resources = deepcopy(message['content'].get('resources', []))
        artifact = dict(id=chat_artifact_id('qq', group, native), kind='chat_message',
            source_uri=path.as_uri(), locator={'line_1based': number, 'message_id': native, 'group_id': group,
                'seq': row.get('seq'), 'version_hash': row.get('hash'), 'file_sha256': file_sha},
            author_id=author, author_name=sender.get('name') or sender.get('nickname') or None,
            event_at=message.get('time'), published_at=None, acquired_at=row.get('firstCollectedAt'),
            generated_at=None, text=message['content']['text'], source_refs=[],
            coverage={'text': 'exported_text', 'audio': 'not_read',
                'image': 'listed_not_viewed' if resources else 'none_listed',
                'verification': 'original_export; statements_not_confirmed_trades'},
            references=references, resources=resources,
            author_aliases={'uid': uid, 'uin': uin}, source_type=message.get('type'))
        result.append(validate_source_artifact(artifact))
    return result


def read_video_index(directory: str | Path) -> list[dict]:
    """Read existing caption bodies and frame indexes; never decode or claim to view pixels."""
    directory = Path(directory).resolve()
    metadata_path = directory / 'metadata.json'
    metadata_raw = metadata_path.read_bytes()
    meta = json.loads(metadata_raw.decode('utf-8-sig'))
    bvid = meta['bvid']
    author = meta.get('author_id')  # A display name is not a stable platform identity.
    common = dict(author_id=author, author_name=meta.get('author') or None,
                  event_at=None, generated_at=None, source_refs=[])
    metadata = dict(common, id='bilibili:' + bvid + ':metadata', kind='video_metadata',
        source_uri=metadata_path.as_uri(), locator={'bvid': bvid, 'file_sha256': _sha(metadata_raw)},
        published_at=meta.get('published_at'), acquired_at=meta.get('saved_at'), text=meta['title'],
        coverage={'text': 'metadata_only', 'audio': 'not_read', 'image': 'not_viewed',
                  'verification': 'existing_metadata; author_ID_unknown_if_absent'}, video_url=meta.get('url'))
    result = [validate_source_artifact(metadata)]
    caption_path = directory / 'subtitle-platform-raw.json'
    caption_raw = caption_path.read_bytes()
    captions = json.loads(caption_raw.decode('utf-8-sig'))
    for index, segment in enumerate(captions['body']):
        artifact = dict(common, id=f'bilibili:{bvid}:caption:{index + 1}', kind='video_caption',
            source_uri=caption_path.as_uri(), locator={'bvid': bvid, 'body_index': index,
                'segment_id': segment.get('sid'), 'start_second': segment['from'], 'end_second': segment['to'],
                'file_sha256': _sha(caption_raw)},
            # A video's publication time does not prove when its automatic captions appeared.
            published_at=segment.get('published_at'), acquired_at=meta.get('saved_at'),
            text=segment['content'], coverage={'text': 'platform_auto_caption_unverified', 'audio': 'not_checked',
                'image': 'not_viewed', 'verification': 'ASR_errors_possible'},
            video_published_at=meta.get('published_at'), video_url=meta.get('url'))
        result.append(validate_source_artifact(artifact))
    manifest_path = directory / 'frames' / 'manifest.json'
    if manifest_path.exists():
        manifest_raw = manifest_path.read_bytes()
        for index, frame in enumerate(json.loads(manifest_raw.decode('utf-8-sig'))):
            frame_path = (manifest_path.parent / frame['path']).resolve()
            if not frame_path.is_relative_to(manifest_path.parent):
                raise ContractError('Frame path escapes its index directory')
            artifact = dict(common, id=f'bilibili:{bvid}:frame:{index + 1}', kind='video_frame',
                source_uri=frame_path.as_uri(), locator={'bvid': bvid, 'manifest_uri': manifest_path.as_uri(),
                    'manifest_index': index, 'file_sha256': _sha(manifest_raw),
                    'target_second': frame.get('target_second'), 'decoded_second': frame.get('decoded_second')},
                published_at=frame.get('published_at'), acquired_at=frame.get('acquired_at'), text='',
                coverage={'text': 'index_only', 'audio': 'not_read', 'image': 'indexed_not_viewed',
                    'verification': 'acquisition_time_unknown' if not frame.get('acquired_at') else 'index_only'},
                video_published_at=meta.get('published_at'), file_present=frame_path.is_file())
            artifact['generated_at'] = frame.get('generated_at')
            result.append(validate_source_artifact(artifact))
    return result


class SourceStore:
    """An in-memory, append-only index; returned values cannot mutate stored originals."""
    def __init__(self, artifacts=()):
        self._artifacts = {}
        for artifact in artifacts:
            self.add(artifact)

    def add(self, artifact: dict) -> None:
        value = validate_source_artifact(artifact)
        old = self._artifacts.get(value['id'])
        if old is not None and old != value:
            raise ConflictError('Conflicting source ID: ' + value['id'])
        self._artifacts[value['id']] = value

    def all(self) -> list[dict]:
        return deepcopy(list(self._artifacts.values()))

    def get(self, source_id: str) -> dict:
        return deepcopy(self._artifacts[source_id])

    def retrieve(self, cutoff: str, *, availability_mode='system_acquired', author_id=None,
                 kind=None, contains=None) -> list[dict]:
        from .experience import build_research_packet
        sources = build_research_packet(cutoff, self.all(), availability_mode=availability_mode)['sources']
        return [item for item in sources if (author_id is None or item['author_id'] == author_id)
                and (kind is None or item['kind'] == kind) and (contains is None or contains in item['text'])]
