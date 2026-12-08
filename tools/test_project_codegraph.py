"""Scope and staleness checks only; never executes CodeGraph or project code."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import contextlib
import io

import project_codegraph as graph


class SnapshotBoundaries(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'
        self.source.mkdir()
        (self.source / 'module.py').write_text('def read_only(): return 1\n', encoding='utf-8')
        self.target = self.base / 'snapshot'

    def test_copy_is_exact_and_excludes_raw_material_and_accounts(self):
        for directory in ('data', 'accounts', 'responses', 'node_modules'):
            folder = self.source / directory
            folder.mkdir()
            (folder / 'not_project_code.py').write_text('excluded', encoding='utf-8')
        (self.source / 'chat.json').write_text('{"private":"fixture"}', encoding='utf-8')
        manifest = graph.prepare(self.source, self.target)
        self.assertEqual([x['relative'] for x in manifest['files']], ['module.py'])
        self.assertEqual((self.source/'module.py').read_bytes(), (self.target/'code/module.py').read_bytes())
        self.assertEqual(len(graph.verify(self.target)['files']), 1)

    def test_source_edit_refuses_stale_graph(self):
        graph.prepare(self.source, self.target)
        (self.source/'module.py').write_text('changed', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'STALE_GRAPH'):
            graph.verify(self.target)

    def test_added_source_refuses_stale_graph(self):
        graph.prepare(self.source, self.target)
        (self.source/'added.py').write_text('new', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'file set changed'):
            graph.verify(self.target)

    def test_modified_copy_refuses_stale_graph(self):
        graph.prepare(self.source, self.target)
        (self.target/'code/module.py').write_text('modified copy', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'STALE_GRAPH'):
            graph.verify(self.target)

    def test_existing_snapshot_is_preserved(self):
        graph.prepare(self.source, self.target)
        before = (self.target/'snapshot.json').read_bytes()
        with self.assertRaises(FileExistsError):
            graph.prepare(self.source, self.target)
        self.assertEqual(before, (self.target/'snapshot.json').read_bytes())

    def test_names_and_recursive_destination_are_rejected(self):
        with self.assertRaises(ValueError):
            graph.snapshot_path('../accounts')
        with self.assertRaisesRegex(ValueError, 'outside'):
            graph.prepare(self.source, self.source/'nested')
        self.assertFalse((self.source/'nested').exists())

    def test_extra_copied_code_is_rejected_at_root_and_source_excluded_directory(self):
        for relative in ('unexpected.py', 'data/unexpected.py', '.unexpected/helper.py'):
            with self.subTest(relative=relative):
                target = self.base / ('mirror_' + str(len(relative)))
                graph.prepare(self.source, target)
                extra = target / 'code' / relative
                extra.parent.mkdir(exist_ok=True)
                extra.write_text('def untracked(): return 2\n', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'copied code file set changed'):
                    graph.verify(target)

    def test_changed_or_missing_copied_configuration_is_rejected(self):
        graph.prepare(self.source, self.target)
        config = self.target / 'code/codegraph.json'
        config.write_text('{"exclude": []}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'configuration changed'):
            graph.verify(self.target)
        config.unlink()
        with self.assertRaisesRegex(ValueError, 'configuration is unavailable'):
            graph.verify(self.target)

    def test_unchanged_mirror_keeps_legacy_manifest_and_generated_graph_state_compatible(self):
        manifest = graph.prepare(self.source, self.target)
        # Generated graph state is excluded by the actual graph configuration.
        internal = self.target / 'code/.codegraph'
        internal.mkdir()
        (internal / 'generated.py').write_text('not indexed', encoding='utf-8')
        (self.target / 'code/codegraph.json').write_text(json.dumps(graph.GRAPH_CONFIG, indent=4), encoding='utf-8')
        self.assertEqual(graph.verify(self.target), manifest)

    def test_extra_other_language_and_noncode_files_are_not_silently_admitted(self):
        for relative in ('untracked.rs', 'query.sql', 'chat.json'):
            with self.subTest(relative=relative):
                target = self.base / ('other_' + relative)
                graph.prepare(self.source, target)
                (target / 'code' / relative).write_text('TEST_ONLY_UNTRACKED', encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'copied code file set changed'):
                    graph.verify(target)


class PythonCallSiteClues(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.source = self.base / 'source'
        self.source.mkdir()
        self.target = self.base / 'snapshot'

    def prepare(self, text):
        (self.source/'module.py').write_text(text, encoding='utf-8')
        graph.prepare(self.source, self.target)

    def test_instance_and_direct_calls_keep_syntax_scope_without_claiming_targets(self):
        self.prepare('''# roll_day() is not a call
text = "roll_day()"
def direct(): roll_day(1)
class Replay:
    async def step(self):
        self.book.roll_day(1, True)
        return factory("PRIVATE_LITERAL").roll_day()
''')
        result = graph.python_call_sites(self.target, 'roll_day')
        self.assertEqual(result['total'], 3)
        self.assertEqual([s['syntaxContainer'] for s in result['sites']], ['direct', 'Replay.step', 'Replay.step'])
        self.assertEqual([s['callExpression'] for s in result['sites']], ['roll_day','self.book.roll_day','factory(...).roll_day'])
        self.assertTrue(all(s['targetResolution']=='UNRESOLVED' for s in result['sites']))
        self.assertNotIn('PRIVATE_LITERAL', json.dumps(result))

    def test_source_is_parsed_without_importing_or_executing_it(self):
        self.prepare('raise RuntimeError("MUST_NOT_RUN")\nroll_day()\n')
        result = graph.python_call_sites(self.target, 'roll_day')
        self.assertEqual(result['total'], 1)
        self.assertFalse(result['sourceExecution'])

    def test_non_python_and_parse_failures_are_explicit_coverage_gaps(self):
        (self.source/'broken.py').write_text('def broken(:\n', encoding='utf-8')
        (self.source/'helper.js').write_text('roll_day()', encoding='utf-8')
        self.prepare('roll_day()\ngetattr(book, "roll_day")()\n')
        result = graph.python_call_sites(self.target, 'roll_day')
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['skippedNonPythonFiles'], ['helper.js'])
        self.assertEqual(result['unparsedPythonFiles'][0]['file'], 'broken.py')
        self.assertFalse(result['allSnapshotFilesParsed'])
        self.assertFalse(result['dynamicDispatchOrAliasesResolved'])

    def test_python_declared_source_encoding_is_respected(self):
        (self.source/'module.py').write_bytes('# coding: latin-1\n# caf\xe9\nbook.roll_day()\n'.encode('latin-1'))
        graph.prepare(self.source,self.target)
        result = graph.python_call_sites(self.target,'roll_day')
        self.assertEqual(result['total'],1)
        self.assertEqual(result['sites'][0]['line'],3)

    def test_stale_original_and_mirror_are_rejected_before_call_site_output(self):
        self.prepare('roll_day()\n')
        for changed in [self.source/'module.py', self.target/'code/module.py']:
            original=changed.read_bytes();changed.write_bytes(b'other()\n')
            with self.assertRaisesRegex(ValueError,'STALE_GRAPH'):
                graph.python_call_sites(self.target,'roll_day')
            changed.write_bytes(original)

    def test_limited_output_preserves_total_and_invalid_queries_are_rejected(self):
        self.prepare('roll_day()\nroll_day()\n')
        result = graph.python_call_sites(self.target,'roll_day',1)
        self.assertEqual(result['total'],2);self.assertEqual(len(result['sites']),1)
        self.assertTrue(result['truncated'])
        for name in ['book.roll_day','roll_day()','class']:
            with self.assertRaises(ValueError):graph.python_call_sites(self.target,name)
        with self.assertRaises(ValueError):graph.python_call_sites(self.target,'roll_day',0)

    def test_cli_uses_verified_mirror_without_spawning_the_upstream_cli(self):
        self.prepare('book.roll_day()\n')
        (self.target/'build-receipt.json').write_text('{"exitCode":0}', encoding='utf-8')
        output=io.StringIO()
        with patch.object(graph,'snapshot_path',return_value=self.target), patch.object(graph,'run_cli') as upstream, \
             patch('sys.argv',['project_codegraph.py','call-sites','fixture','roll_day','--limit','1']), contextlib.redirect_stdout(output):
            self.assertEqual(graph.main(),0)
        upstream.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())['total'],1)


class CurrentIndexSelection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.indexes = self.base / 'indexes'
        self.source = self.base / 'source'
        self.source.mkdir()
        (self.source/'module.py').write_text('def read_only(): return 1\n',encoding='utf-8')
        self.patcher = patch.object(graph,'INDEX_HOME',self.indexes)
        self.patcher.start();self.addCleanup(self.patcher.stop)
        self.a=self.snapshot('version_a');self.b=self.snapshot('version_b')

    def snapshot(self,name,source=None,exit_code=0):
        target=graph.snapshot_path(name);graph.prepare(source or self.source,target)
        # Only a fixture build receipt; these tests never run CodeGraph.
        (target/'build-receipt.json').write_text(json.dumps({'exitCode':exit_code}),encoding='utf-8')
        return target

    def test_explicit_selection_resolves_only_a_fresh_built_index(self):
        with patch.object(graph,'run_cli') as upstream:
            chosen=graph.select_current('paperlab','version_a')
            current=graph.current_index('paperlab')
        upstream.assert_not_called()
        self.assertTrue(chosen['selectionChanged']);self.assertTrue(current['fresh'])
        self.assertEqual((current['snapshot'],current['files']),('version_a',1))
        self.assertFalse(current['sourceExecution']);self.assertFalse(current['executionPermissionChanged'])

    def test_reselection_keeps_the_previous_registry_as_immutable_bytes(self):
        graph.select_current('paperlab','version_a');old=graph._registry_path().read_bytes()
        changed=graph.select_current('paperlab','version_b')
        self.assertEqual(changed['registryRevision'],2)
        history=list((self.indexes/'registry-revisions').glob('*.json'))
        self.assertEqual(len(history),2);self.assertIn(old,[p.read_bytes() for p in history])
        self.assertEqual(graph._load_registry()['previousSHA256'],graph.hashlib.sha256(old).hexdigest())

    def test_repeating_the_same_selection_does_not_rewrite_history(self):
        graph.select_current('paperlab','version_a');old=graph._registry_path().read_bytes()
        result=graph.select_current('paperlab','version_a')
        self.assertFalse(result['selectionChanged']);self.assertEqual(graph._registry_path().read_bytes(),old)
        self.assertEqual(len(list((self.indexes/'registry-revisions').glob('*.json'))),1)

    def test_source_edit_refuses_current_without_choosing_another_snapshot(self):
        graph.select_current('paperlab','version_a')
        (self.source/'module.py').write_text('def new(): return 2\n',encoding='utf-8')
        self.snapshot('new_fresh')
        with self.assertRaisesRegex(ValueError,'STALE_GRAPH'):graph.current_index('paperlab')
        self.assertEqual(graph._load_registry()['scopes']['paperlab']['snapshot'],'version_a')
        graph.select_current('paperlab','new_fresh')
        self.assertEqual(graph.current_index('paperlab')['snapshot'],'new_fresh')

    def test_modified_mirror_is_not_current_even_with_a_successful_old_receipt(self):
        graph.select_current('paperlab','version_a')
        (self.a/'code/module.py').write_text('changed mirror',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'STALE_GRAPH'):graph.current_index('paperlab')

    def test_snapshot_manifest_identity_cannot_silently_change(self):
        graph.select_current('paperlab','version_a')
        path=self.a/'snapshot.json';value=json.loads(path.read_text(encoding='utf-8'))
        value['createdUTC']='changed';path.write_text(json.dumps(value),encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'CURRENT_SNAPSHOT_MANIFEST_CHANGED'):graph.current_index('paperlab')

    def test_scope_cannot_silently_switch_to_another_source_tree(self):
        graph.select_current('paperlab','version_a');old=graph._registry_path().read_bytes()
        other=self.base/'other-source';other.mkdir();(other/'module.py').write_text('OTHER',encoding='utf-8')
        self.snapshot('other_version',other)
        with self.assertRaisesRegex(ValueError,'CURRENT_SCOPE_SOURCE_MISMATCH'):
            graph.select_current('paperlab','other_version')
        self.assertEqual(graph._registry_path().read_bytes(),old)
        graph.select_current('separate_scope','other_version')
        self.assertEqual(graph.current_index('paperlab')['snapshot'],'version_a')

    def test_unbuilt_failed_and_false_build_receipts_cannot_be_selected(self):
        (self.a/'build-receipt.json').unlink()
        with self.assertRaises(FileNotFoundError):graph.select_current('paperlab','version_a')
        for code in [1,False]:
            with self.subTest(code=code):
                (self.a/'build-receipt.json').write_text(json.dumps({'exitCode':code}),encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'Graph build failed'):graph.select_current('paperlab','version_a')
        self.assertFalse(graph._registry_path().exists())

    def test_busy_registry_refuses_without_removing_the_other_writer_lock(self):
        lock=self.indexes/'current-indexes.lock';lock.write_text('OTHER_WRITER',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'CURRENT_REGISTRY_BUSY'):graph.select_current('paperlab','version_a')
        self.assertEqual(lock.read_text(encoding='utf-8'),'OTHER_WRITER')

    def test_failed_pointer_publication_preserves_previous_current(self):
        graph.select_current('paperlab','version_a');old=graph._registry_path().read_bytes()
        with patch.object(graph.os,'replace',side_effect=OSError('fixture publication failure')):
            with self.assertRaises(OSError):graph.select_current('paperlab','version_b')
        self.assertEqual(graph._registry_path().read_bytes(),old)
        self.assertEqual(graph.current_index('paperlab')['snapshot'],'version_a')
        self.assertFalse((self.indexes/'current-indexes.lock').exists())
        self.assertEqual(list(self.indexes.glob('.current-indexes-*.tmp')),[])
        # An unselected history file is not authority for the current pointer.
        self.assertEqual(len(list((self.indexes/'registry-revisions').glob('*.json'))),2)

    def test_invalid_registry_unknown_scope_and_unsafe_scope_do_not_guess(self):
        with self.assertRaisesRegex(ValueError,'NOT_SELECTED'):graph.current_index('unknown')
        for scope in ['../source','@paperlab','PaperLab','']:
            with self.subTest(scope=scope),self.assertRaises(ValueError):graph.select_current(scope,'version_a')
        graph._registry_path().write_text('[]',encoding='utf-8')
        with self.assertRaisesRegex(ValueError,'CURRENT_REGISTRY_INVALID'):graph.current_index('paperlab')

    def test_cli_current_alias_is_read_only_and_does_not_build_or_run_upstream(self):
        graph.select_current('paperlab','version_a');old=graph._registry_path().read_bytes()
        output=io.StringIO()
        with patch.object(graph,'run_cli') as upstream,patch.object(graph,'prepare') as build, \
             patch('sys.argv',['project_codegraph.py','check','@paperlab']),contextlib.redirect_stdout(output):
            self.assertEqual(graph.main(),0)
        upstream.assert_not_called();build.assert_not_called()
        self.assertTrue(json.loads(output.getvalue())['fresh'])
        self.assertEqual(graph._registry_path().read_bytes(),old)


if __name__ == '__main__':
    unittest.main()
