"""CodeGraph on explicit, versioned source snapshots; never executes project code."""
import argparse
import ast
import hashlib
import json
import keyword
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

WORKSPACE = Path(__file__).resolve().parents[1]
INDEX_HOME = WORKSPACE / 'private/codegraph'
CLI = WORKSPACE / 'private/runtime/codegraph-20261023/node_modules/@colbymchenry/codegraph/npm-shim.js'
NODE = Path('C:/Program Files/nodejs/node.exe')
EXTENSIONS = {'.py', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx'}
EXCLUDE = {'.git', '.venv', 'venv', 'node_modules', '__pycache__', 'data',
           'accounts', 'responses', 'raw', 'vendor', 'dist', 'build', '.codegraph'}
GRAPH_EXCLUDE = {'node_modules', '.codegraph'}
GRAPH_CONFIG = {'exclude': ['**/node_modules/**', '**/.codegraph/**']}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_files(root):
    result = []
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE and not d.startswith('.')
                         and not (Path(directory) / d).is_symlink()
                         and not (Path(directory) / d).is_junction())
        for name in sorted(names):
            path = Path(directory) / name
            if path.suffix.lower() in EXTENSIONS and not path.is_symlink():
                if not path.resolve().is_relative_to(root.resolve()):
                    raise ValueError('Source escapes selected root')
                result.append(path)
    return result


def snapshot_path(name):
    if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', name):
        raise ValueError('Use a short ASCII snapshot name; paths are not names')
    return INDEX_HOME / name


def _scope_name(scope):
    if not isinstance(scope, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', scope):
        raise ValueError('Use a short lowercase current-index scope')
    return scope


def _registry_path():
    return INDEX_HOME / 'current-indexes.json'


def _load_registry():
    path = _registry_path()
    if not path.exists():
        return {'schema': 'CODEGRAPH_CURRENT_V1', 'revision': 0, 'scopes': {}}
    if path.stat().st_size > 1_000_000:
        raise ValueError('CURRENT_REGISTRY_TOO_LARGE')
    value = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(value, dict) or value.get('schema') != 'CODEGRAPH_CURRENT_V1'
            or type(value.get('revision')) is not int or value['revision'] < 0
            or not isinstance(value.get('scopes'), dict)):
        raise ValueError('CURRENT_REGISTRY_INVALID')
    return value


def _require_built(target):
    receipt = json.loads((target / 'build-receipt.json').read_text(encoding='utf-8'))
    if type(receipt.get('exitCode')) is not int or receipt['exitCode'] != 0:
        raise ValueError('Graph build failed; no query against an incomplete index')


def _selected_current(scope):
    _scope_name(scope)
    registry = _load_registry()
    entry = registry['scopes'].get(scope)
    if not isinstance(entry, dict):
        raise ValueError('CURRENT_SCOPE_NOT_SELECTED:' + scope)
    if (not isinstance(entry.get('snapshot'), str) or not isinstance(entry.get('source'), str)
            or not isinstance(entry.get('manifestSHA256'), str)
            or not re.fullmatch(r'[0-9a-f]{64}', entry['manifestSHA256'])):
        raise ValueError('CURRENT_SCOPE_ENTRY_INVALID')
    target = snapshot_path(entry.get('snapshot', ''))
    if digest(target / 'snapshot.json') != entry['manifestSHA256']:
        raise ValueError('CURRENT_SNAPSHOT_MANIFEST_CHANGED')
    manifest = verify(target)
    if Path(manifest['source']).resolve() != Path(entry['source']).resolve():
        raise ValueError('CURRENT_SCOPE_SOURCE_MISMATCH')
    _require_built(target)
    return registry, entry, target, manifest


def current_index(scope):
    registry, entry, _, manifest = _selected_current(scope)
    return {'scope': scope, 'snapshot': entry['snapshot'], 'source': manifest['source'],
            'files': len(manifest['files']), 'fresh': True, 'registryRevision': registry['revision'],
            'manifestSHA256': entry['manifestSHA256'], 'sourceExecution': False,
            'executionPermissionChanged': False}


def select_current(scope, name):
    """Select a query index only; never build, run or adopt a trading route."""
    _scope_name(scope)
    target = snapshot_path(name)
    manifest = verify(target)
    _require_built(target)
    INDEX_HOME.mkdir(parents=True, exist_ok=True)
    lock = INDEX_HOME / 'current-indexes.lock'
    try:
        with lock.open('x', encoding='utf-8') as f:
            f.write('CURRENT_INDEX_SELECTION_ONLY\n')
    except FileExistsError as error:
        raise ValueError('CURRENT_REGISTRY_BUSY') from error
    try:
        registry = _load_registry()
        previous = registry['scopes'].get(scope)
        source = str(Path(manifest['source']).resolve())
        if previous is not None:
            if not isinstance(previous, dict) or not isinstance(previous.get('source'), str):
                raise ValueError('CURRENT_SCOPE_ENTRY_INVALID')
            if Path(previous['source']).resolve() != Path(source):
                raise ValueError('CURRENT_SCOPE_SOURCE_MISMATCH')
        manifest_hash = digest(target / 'snapshot.json')
        if previous and previous.get('snapshot') == name and previous.get('manifestSHA256') == manifest_hash:
            return dict(current_index(scope), selectionChanged=False)
        path = _registry_path()
        updated = dict(registry, revision=registry['revision'] + 1,
                       previousSHA256=digest(path) if path.exists() else None,
                       scopes=dict(registry['scopes']))
        updated['scopes'][scope] = {'snapshot': name, 'source': source, 'manifestSHA256': manifest_hash,
                                   'selectedUTC': datetime.now(timezone.utc).isoformat()}
        raw = (json.dumps(updated, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        history = INDEX_HOME / 'registry-revisions'
        history.mkdir(exist_ok=True)
        history_file = history / (hashlib.sha256(raw).hexdigest() + '.json')
        with history_file.open('xb') as f:
            f.write(raw); f.flush(); os.fsync(f.fileno())
        fd, temporary = tempfile.mkstemp(prefix='.current-indexes-', suffix='.tmp', dir=INDEX_HOME)
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(raw); f.flush(); os.fsync(f.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
        return dict(current_index(scope), selectionChanged=True)
    finally:
        lock.unlink(missing_ok=True)


def prepare(source, target):
    source = source.resolve(strict=True)
    if not source.is_dir() or source.is_relative_to(INDEX_HOME.resolve()):
        raise ValueError('Select an original source directory outside the index store')
    if target.resolve().is_relative_to(source):
        raise ValueError('Snapshot must be outside the selected source tree')
    files = source_files(source)
    if not files:
        raise ValueError('No supported source files')
    target.mkdir(parents=True, exist_ok=False)
    entries = []
    for path in files:
        relative = path.relative_to(source)
        original = path.read_bytes()
        copied = target / 'code' / relative
        copied.parent.mkdir(parents=True, exist_ok=True)
        copied.write_bytes(original)
        entries.append({'relative': relative.as_posix(), 'bytes': len(original),
                        'sha256': hashlib.sha256(original).hexdigest()})
    manifest = {'schema': 1, 'createdUTC': datetime.now(timezone.utc).isoformat(),
                'source': str(source), 'sourceExecution': False,
                'scope': 'Supported code files only; one source version per graph',
                'files': entries}
    (target / 'snapshot.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (target / 'code' / 'codegraph.json').write_text(json.dumps(GRAPH_CONFIG, separators=(',', ':')) + '\n', encoding='utf-8')
    return manifest


def verify_mirror(target, expected):
    root = target / 'code'
    if root.is_symlink() or root.is_junction():
        raise ValueError('STALE_GRAPH: copied code root became a link')
    actual = set()
    # Match the graph's own excludes, not the wider source selection excludes.
    # An added code/data/helper.py is absent from the source snapshot but would
    # still be visible to CodeGraph under the generated configuration.
    for directory, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = [name for name in dirs if name not in GRAPH_EXCLUDE]
        for name in dirs:
            path = Path(directory) / name
            if path.is_symlink() or path.is_junction():
                raise ValueError('STALE_GRAPH: copied code directory became a link')
        for name in names:
            path = Path(directory) / name
            if path == root / 'codegraph.json':
                continue
            # Other language files can also be indexed by the upstream parser.
            # The mirror contains only manifest members and this one config;
            # do not silently admit an extra .rs/.sql or private JSON file.
            if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
                raise ValueError('STALE_GRAPH: copied code file became a link')
            actual.add(path.relative_to(root).as_posix())
    if actual != expected:
        raise ValueError('STALE_GRAPH: copied code file set changed; build a new snapshot')
    try:
        configuration = json.loads((root / 'codegraph.json').read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as error:
        raise ValueError('STALE_GRAPH: copied graph configuration is unavailable or invalid') from error
    if configuration != GRAPH_CONFIG:
        raise ValueError('STALE_GRAPH: copied graph configuration changed; build a new snapshot')


def verify(target):
    manifest = json.loads((target / 'snapshot.json').read_text(encoding='utf-8'))
    source = Path(manifest['source'])
    expected = {entry['relative'] for entry in manifest['files']}
    if not source.is_dir():
        raise ValueError('STALE_GRAPH: original source directory is unavailable')
    if expected != {p.relative_to(source).as_posix() for p in source_files(source)}:
        raise ValueError('STALE_GRAPH: selected source file set changed; build a new snapshot')
    verify_mirror(target, expected)
    for entry in manifest['files']:
        for path in (source / entry['relative'], target / 'code' / entry['relative']):
            if not path.is_file() or digest(path) != entry['sha256']:
                raise ValueError('STALE_GRAPH: original or copied source bytes changed; build a new snapshot')
    return manifest


def run_cli(target, arguments):
    env = os.environ.copy()
    env.update({'CODEGRAPH_TELEMETRY': '0', 'DO_NOT_TRACK': '1',
                'CODEGRAPH_NO_UPDATE_CHECK': '1', 'CODEGRAPH_NO_DOWNLOAD': '1',
                'CODEGRAPH_NO_DAEMON': '1'})
    completed = subprocess.run([str(NODE), str(CLI), *arguments], cwd=target / 'code',
                               env=env, capture_output=True, text=True, encoding='utf-8',
                               errors='replace', timeout=180)
    return completed


def python_call_sites(target, symbol, limit=50):
    """Syntactic clues in a verified mirror, never resolved call-graph edges."""
    if not symbol.isidentifier() or keyword.iskeyword(symbol):
        raise ValueError('Use one Python callable identifier, without a receiver')
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('Call-site limit must be between 1 and 1000')
    manifest = verify(target)
    sites, unparsed, skipped = [], [], []
    parsed = 0

    def label(node):
        # Do not copy argument values, literals or subscript keys into output.
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return label(node.value) + '.' + node.attr
        if isinstance(node, ast.Call):
            return label(node.func) + '(...)'
        if isinstance(node, ast.Subscript):
            return label(node.value) + '[...]'
        return '<' + type(node).__name__ + '>'

    for entry in manifest['files']:
        relative = entry['relative']
        if Path(relative).suffix.lower() != '.py':
            skipped.append(relative)
            continue
        path = target / 'code' / relative
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != entry['sha256']:
            raise ValueError('STALE_GRAPH: copied source changed before parsing')
        try:
            tree = ast.parse(raw, filename=relative)
        except (SyntaxError, UnicodeError) as error:
            unparsed.append({'file': relative, 'sha256': entry['sha256'],
                             'error': type(error).__name__, 'line': getattr(error, 'lineno', None)})
            continue
        parsed += 1

        class Visitor(ast.NodeVisitor):
            def __init__(self):
                self.scope = []

            def definition(self, node):
                self.scope.append(node.name)
                self.generic_visit(node)
                self.scope.pop()

            visit_ClassDef = definition
            visit_FunctionDef = definition
            visit_AsyncFunctionDef = definition

            def visit_Call(self, node):
                function = node.func
                name = function.id if isinstance(function, ast.Name) else function.attr if isinstance(function, ast.Attribute) else None
                if name == symbol:
                    sites.append({'file': relative, 'sourcePath': str(Path(manifest['source']) / relative),
                                  'sha256': entry['sha256'], 'line': node.lineno,
                                  'columnByteOffset': node.col_offset, 'syntaxContainer': '.'.join(self.scope) or '<module>',
                                  'callExpression': label(function),
                                  'form': 'DIRECT_NAME' if isinstance(function, ast.Name) else 'ATTRIBUTE',
                                  'targetResolution': 'UNRESOLVED'})
                self.generic_visit(node)

        Visitor().visit(tree)
    sites.sort(key=lambda x: (x['file'], x['line'], x['columnByteOffset']))
    return {'symbol': symbol, 'evidence': 'PYTHON_SYNTAX_ONLY_NOT_RESOLVED_GRAPH_EDGES',
            'sourceExecution': False, 'freshSnapshot': True, 'source': manifest['source'],
            'pythonFilesParsed': parsed, 'unparsedPythonFiles': unparsed, 'skippedNonPythonFiles': skipped,
            'allSnapshotFilesParsed': not unparsed and not skipped,
            'dynamicDispatchOrAliasesResolved': False, 'total': len(sites), 'limit': limit,
            'truncated': len(sites) > limit, 'sites': sites[:limit]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    build = sub.add_parser('build')
    build.add_argument('name')
    build.add_argument('source', type=Path)
    current = sub.add_parser('current')
    current.add_argument('scope')
    select = sub.add_parser('select')
    select.add_argument('scope')
    select.add_argument('name')
    for command in ('check', 'status', 'query', 'explore', 'impact', 'callers', 'callees', 'call-sites'):
        item = sub.add_parser(command)
        item.add_argument('name')
        if command not in ('check', 'status'):
            item.add_argument('text')
        if command == 'call-sites':
            item.add_argument('--limit', type=int, default=50)
        elif command in ('query', 'callers', 'callees'):
            item.add_argument('--limit', type=int, default=10,
                              help='Maximum results, between 1 and 1000 (default: 10)')
    args = parser.parse_args()
    if args.command in ('query', 'callers', 'callees') and not 1 <= args.limit <= 1000:
        parser.error('--limit must be between 1 and 1000')
    if args.command == 'current':
        print(json.dumps(current_index(args.scope), ensure_ascii=False))
        return 0
    if args.command == 'select':
        print(json.dumps(select_current(args.scope, args.name), ensure_ascii=False))
        return 0
    if args.command == 'build':
        target = snapshot_path(args.name)
        manifest = prepare(args.source, target)
        verify(target)
        completed = run_cli(target, ['init', '.', '--yes'])
        (target / 'build.log').write_text(completed.stdout + completed.stderr, encoding='utf-8')
        receipt = {'codegraphVersion': '1.6.2', 'exitCode': completed.returncode,
                   'filesCopied': len(manifest['files']), 'snapshot': str(target),
                   'telemetryDisabled': True, 'sourceExecution': False,
                   'automaticAgentConfiguration': False}
        (target / 'build-receipt.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
        print(json.dumps(receipt, ensure_ascii=False))
        return completed.returncode
    if args.name.startswith('@'):
        _, _, target, manifest = _selected_current(args.name[1:])
    else:
        target = snapshot_path(args.name)
        manifest = verify(target)
    if args.command == 'check':
        print(json.dumps({'fresh': True, 'files': len(manifest['files']), 'source': manifest['source']}, ensure_ascii=False))
        return 0
    _require_built(target)
    if args.command == 'call-sites':
        print(json.dumps(python_call_sites(target, args.text, args.limit), ensure_ascii=False))
        return 0
    arguments = [args.command]
    if args.command not in ('status',):
        arguments.append(args.text)
    if args.command in ('query', 'callers', 'callees'):
        arguments.extend(['--limit', str(args.limit), '--json'])
    elif args.command == 'impact':
        arguments.extend(['--depth', '3', '--json'])
    elif args.command == 'explore':
        arguments.extend(['--max-files', '3'])
    elif args.command == 'status':
        arguments.append('--json')
    completed = run_cli(target, arguments)
    print(completed.stdout, end='')
    print(completed.stderr, end='', file=sys.stderr)
    return completed.returncode


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(2)
