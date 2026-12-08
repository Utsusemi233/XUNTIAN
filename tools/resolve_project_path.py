"""Read-only project entry extending the existing exact Windows path resolver.

No writes, recursive scans, source edits, login, model, or network calls.
Private chat/attachment bindings stay in the Git-ignored mapping file.
"""
from pathlib import Path, PureWindowsPath
import argparse
import hashlib
import importlib.util
import json
import os
import sys

sys.dont_write_bytecode = True
WORKSPACE = Path(__file__).resolve().parents[1]
DEFAULT_MAP = WORKSPACE / 'private/path_maps/project-path-map.json'
SEED = WORKSPACE / 'cloud_seed/verifier'
spec = importlib.util.spec_from_file_location('xuntian_existing_windows_paths', SEED / 'adaptation/windows_paths.py')
existing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(existing)


def windows_key(value):
    if isinstance(value, str) and value.startswith('\\\\?\\'):
        value = value[4:]
    key = existing.windows_key(value)
    p = PureWindowsPath(key)
    if any(':' in part or part.rstrip(' .') != part for part in p.parts[1:]):
        raise ValueError('ADS_OR_AMBIGUOUS_WINDOWS_PATH_REJECTED')
    return key


class ProjectPathResolver:
    def __init__(self, mapping_file=DEFAULT_MAP):
        self.path = Path(mapping_file)
        self.mapping = json.loads(self.path.read_text(encoding='utf-8-sig'))
        assert self.mapping['schemaVersion'] == 1
        self.exact = {}
        for row in self.mapping['exactMappings']:
            self.exact.setdefault(windows_key(row['source']), []).append(row)
        self.prefixes = sorted(self.mapping['prefixMappings'], key=lambda x: len(windows_key(x['source'])), reverse=True)
        self.missing = {windows_key(r['source']): r for r in self.mapping['knownMissingOriginals']}
        self.seed = existing.OriginalPathResolver(SEED)

    def _probe(self, output, entry, expected_sha256=None):
        if entry.get('privateOnly'):
            return output | {'status': 'private_original_only', 'readable': False,
                             'reason': 'Archived under private_originals; normal-role workspace copy not registered. No ACL bypass.'}
        if entry.get('state') in ('pending', 'exact_only', 'blocked'):
            return output | {'status': 'pending' if entry['state'] != 'blocked' else 'denied_by_scope',
                             'readable': False, 'reason': entry.get('reason'), 'chunkHint': entry.get('chunkHint')}
        target = Path(output['target'])
        allowed = [Path(x) for x in self.mapping['allowedTargetRoots']]
        if not any(target.is_relative_to(root) for root in allowed):
            raise ValueError('TARGET_OUTSIDE_REGISTERED_ROOTS')
        for part in (target, *target.parents):
            try:
                st = part.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            if st.st_file_attributes & 1024:
                return output | {'status': 'denied_reparse', 'readable': False, 'reason': 'No implicit link traversal'}
        try:
            if target.is_dir():
                with os.scandir(target) as iterator:
                    next(iterator, None)
                return output | {'status': 'readable_directory', 'readable': True, 'recursiveScan': False}
            before = target.stat()
            pin = expected_sha256 or entry.get('sha256')
            h = hashlib.sha256() if pin else None
            with target.open('rb') as f:
                if h:
                    for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
                        h.update(block)
                else:
                    f.read(1)
            after = target.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                return output | {'status': 'changed_during_read', 'readable': False}
            if pin and h.hexdigest() != pin.lower():
                return output | {'status': 'hash_mismatch', 'readable': False, 'bytes': before.st_size,
                                 'expectedSHA256': pin.lower(), 'actualSHA256': h.hexdigest()}
            if entry.get('bytes') is not None and before.st_size != entry['bytes']:
                return output | {'status': 'size_mismatch', 'readable': False, 'bytes': before.st_size}
            return output | {'status': 'readable', 'readable': True, 'bytes': before.st_size,
                             'SHA256': h.hexdigest() if h else None, 'contentEmitted': False,
                             'proof': 'actual read plus SHA' if h else 'actual bounded read; existing acceptance retained'}
        except FileNotFoundError:
            return output | {'status': 'pending', 'readable': False, 'chunkHint': entry.get('chunkHint'),
                             'reason': 'Mapped entity not present; no same-basename substitution'}
        except PermissionError:
            return output | {'status': 'denied', 'readable': False, 'reason': 'Current caller cannot read; ACL unchanged'}

    def alias(self, name, expected_sha256=None):
        entry = dict(self.mapping['aliases'][name])
        if entry.get('dynamicWechatReader'):
            pointer = Path(entry['currentPointer'])
            data = json.loads(pointer.read_text(encoding='utf-8'))
            snapshot = data['snapshot']
            if Path(snapshot).name != snapshot or snapshot in ('.', '..'):
                raise ValueError('INVALID_WECHAT_SNAPSHOT_POINTER')
            entry['target'] = str(pointer.parent / snapshot / 'read_clean_feed.py')
        output = {'requestedAlias': name, 'target': entry['target'], 'resolutionKind': 'registered_functional_alias',
                  'scope': entry.get('scope'), 'originalByteIdentityClaimed': False}
        return self._probe(output, entry, expected_sha256)

    def resolve(self, source, expected_sha256=None):
        key = windows_key(source)
        if expected_sha256 and (len(expected_sha256) != 64 or any(c not in '0123456789abcdefABCDEF' for c in expected_sha256)):
            raise ValueError('INVALID_EXPECTED_SHA256')
        base = {'source': source, 'sourceJSONRewritten': False, 'otherPathsMayContinue': True}
        actual = Path(key)
        if any(actual.is_relative_to(Path(root)) for root in self.mapping['allowedTargetRoots']):
            return self._probe(base | {'target': str(actual), 'resolutionKind': 'already_target_path'}, {}, expected_sha256)
        if actual.is_relative_to(WORKSPACE.parent / 'private_originals'):
            return base | {'target': str(actual), 'status': 'private_original_only', 'readable': False,
                           'reason': 'Private archive is not a normal-role workspace feed; no ACL bypass'}
        rows = self.exact.get(key, [])
        if rows:
            if expected_sha256:
                pinned = [r for r in rows if r.get('sha256', '').lower() == expected_sha256.lower()]
                if not pinned:
                    return base | {'status': 'no_matching_snapshot_hash', 'readable': False}
                rows = pinned
            row = max(rows, key=lambda x: x.get('snapshotOrder', 0))
            return self._probe(base | {'target': row['target'], 'resolutionKind': 'exact_registered_source',
                                      'scope': row.get('scope'), 'format': row.get('format'),
                                      'capturedBytes': row.get('bytes')}, row, expected_sha256)
        if key in self.missing:
            row = self.missing[key]
            return base | {'status': 'source_original_missing', 'readable': False,
                           'sameBasenameCandidatesAreOriginalProof': False,
                           'sameBasenameCandidateCount': row.get('sameBasenameCandidateCount', 0),
                           'sourceRelative': row.get('sourceRelative'), 'chunkHint': row.get('chunkHint'),
                           'reason': row.get('reason', 'Original source absent in captured snapshot; no substitute')}
        # Preserve the existing37 exact, SHA-bound seed aliases. The single active
        # PaperLab runtime must take its registered root before any frozen seed.
        runtime_key = windows_key('E:/Xuntian/PaperTradingLab')
        if key in self.seed.entries and not (key == runtime_key or key.startswith(runtime_key + '\\')):
            row = self.seed.entries[key]
            try:
                target = self.seed.resolve(key, expected_sha256)
                return base | {'target': str(target), 'resolutionKind': 'existing_exact_seed_resolver',
                               'status': 'readable', 'readable': True, 'bytes': row['bytes'], 'SHA256': row['sha256']}
            except FileNotFoundError:
                return base | {'status': 'pending', 'readable': False, 'reason': 'Existing exact seed entity absent'}
        for row in self.prefixes:
            prefix = windows_key(row['source'])
            if key != prefix and not key.startswith(prefix + '\\'):
                continue
            relative = PureWindowsPath(key).relative_to(PureWindowsPath(prefix))
            target = Path(row['target']).joinpath(*relative.parts)
            output = base | {'target': str(target), 'resolutionKind': 'registered_root',
                             'sourceRelative': str(relative), 'scope': row.get('scope'),
                             'chunkHint': row.get('chunkHint'), 'acceptanceEvidence': row.get('acceptanceEvidence')}
            return self._probe(output, row, expected_sha256)
        actual = Path(source)
        if any(actual.is_relative_to(Path(root)) for root in self.mapping['allowedTargetRoots']):
            return self._probe(base | {'target': str(actual), 'resolutionKind': 'already_target_path'}, {}, expected_sha256)
        return base | {'status': 'unmapped', 'readable': False, 'reason': 'No registered source; no global-drive or basename guess'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*')
    parser.add_argument('--alias', action='append', default=[])
    parser.add_argument('--map', default=str(DEFAULT_MAP))
    parser.add_argument('--sha256')
    parser.add_argument('--require-readable', action='store_true')
    args = parser.parse_args()
    if not args.paths and not args.alias:
        parser.error('Provide a legacy/target path or --alias')
    if len(args.paths) + len(args.alias) > 100:
        parser.error('At most100 explicit entries per finite call')
    resolver = ProjectPathResolver(args.map)
    results = []
    for kind, value in [('path', p) for p in args.paths] + [('alias', a) for a in args.alias]:
        try:
            row = resolver.resolve(value, args.sha256) if kind == 'path' else resolver.alias(value, args.sha256)
        except (ValueError, KeyError, PermissionError, FileNotFoundError) as exc:
            row = {'requested': value, 'status': 'invalid_or_inaccessible', 'readable': False,
                   'errorType': type(exc).__name__}
        results.append(row)
    print(json.dumps({'map': str(resolver.path), 'results': results, 'readOnly': True,
                      'writesModelsNetworkOrAccountActions': False}, ensure_ascii=False, indent=2))
    if args.require_readable and not all(r.get('readable') for r in results):
        return 2
    return 0


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    raise SystemExit(main())
