"""Synthetic source fixtures only; private exports stay outside the code tree."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from xuntian.contracts import (ContractError, ConflictError, parse_timestamp, validate_source_artifact,
                               validate_viewpoint, validate_reflection, validate_research_packet)
from xuntian.experience import ResearchStore, build_research_packet
from xuntian.sources import SourceStore, read_qq_jsonl, read_video_index


T0 = '2026-01-01T00:00:00+00:00'
T1 = '2026-01-01T01:00:00.123456+00:00'
T2 = '2026-01-01T02:00:00+00:00'
T3 = '2026-01-01T03:00:00+00:00'


def source(identity='s', **changes):
    row = dict(id=identity, kind='chat_message', source_uri='file:///synthetic.jsonl', locator={'line_1based': 1},
               author_id='author:a', author_name='Speaker A', event_at=T0, published_at=None,
               acquired_at=T1, generated_at=None, text='Synthetic source text', source_refs=[],
               coverage={'text': 'read', 'audio': 'not_read', 'image': 'not_read', 'verification': 'fixture'})
    return {**row, **changes}


def viewpoint(identity='v', **changes):
    return dict(dict(id=identity, source_refs=['s'], author_id='author:a', claim_type='condition',
                     subject=None, horizon=None, statement='An explicitly annotated condition',
                     conditions=['A stated condition'], unknowns=['Execution unknown'], generated_at=T2), **changes)


def reflection(identity='r', **changes):
    return dict(dict(id=identity, source_refs=['v'], generated_at=T3, evidence_available_at=T2,
                     text='An explicitly generated reflection'), **changes)


class SourcesTests(unittest.TestCase):
    def test_realistic_acquisition_boundary_has_microsecond_precision(self):
        store = SourceStore([source()])
        self.assertEqual(store.retrieve('2026-01-01T01:00:00.123455Z'), [])
        self.assertEqual(len(store.retrieve('2026-01-01T09:00:00.123456+08:00')), 1)
        self.assertEqual(len(store.retrieve(T2)), 1)

    def test_public_reconstruction_does_not_invent_acquisition(self):
        original = source(acquired_at=None, published_at=T0)
        packet = build_research_packet(T1, [original])
        self.assertEqual(packet['sources'], [])
        self.assertIn('unknown_acquired_at', packet['exclusions'][0]['reasons'])
        public = build_research_packet(T1, [original], availability_mode='public_reconstruction')
        self.assertEqual(public['sources'][0]['acquired_at'], None)
        self.assertEqual(public['sources'][0]['availability_basis'], 'public_reconstruction')
        self.assertIsNone(original['acquired_at'])

    def test_later_annotations_and_reflections_never_backfill(self):
        store = ResearchStore([source()], [viewpoint()], [reflection()])
        self.assertEqual(store.packet(T1)['viewpoints'], [])
        self.assertEqual(len(store.packet(T2)['viewpoints']), 1)
        self.assertEqual(store.packet(T2)['reflections'], [])
        self.assertEqual(len(store.packet(T3)['reflections']), 1)

    def test_dependencies_override_a_premature_evidence_clock(self):
        packet = build_research_packet(T2, [source(acquired_at=T3)],
            [viewpoint(generated_at=T0)], [reflection(generated_at=T1, evidence_available_at=T0)])
        self.assertEqual(packet['reflections'], [])
        self.assertEqual(packet['viewpoints'], [])
        later = build_research_packet(T3, [source(acquired_at=T3)],
            [viewpoint(generated_at=T0)], [reflection(generated_at=T1, evidence_available_at=T0)])
        self.assertEqual(parse_timestamp(later['reflections'][0]['available_at']), parse_timestamp(T3))

    def test_public_mode_still_obeys_own_annotation_generation(self):
        packet = build_research_packet(T1, [source(published_at=T0)], [viewpoint()],
                                       availability_mode='public_reconstruction')
        self.assertEqual(len(packet['sources']), 1)
        self.assertEqual(packet['viewpoints'], [])

    def test_unknown_missing_and_cyclic_dependencies(self):
        packet = build_research_packet(T3, [source(acquired_at=None)], [viewpoint()], [reflection()])
        self.assertFalse(packet['sources'] or packet['viewpoints'] or packet['reflections'])
        missing = build_research_packet(T3, [], [viewpoint()])
        self.assertIn('missing_source_ref:s', ' '.join(missing['exclusions'][0]['reasons']))
        unknown = build_research_packet(T3, [source()], [viewpoint()], [reflection(evidence_available_at=None)])
        self.assertEqual(unknown['reflections'], [])
        with self.assertRaisesRegex(ContractError, 'Cyclic'):
            build_research_packet(T3, [source(source_refs=['v'], generated_at=T0)], [viewpoint()])

    def test_conflicts_preserve_originals_and_outputs_are_detached(self):
        store = ResearchStore([source()])
        with self.assertRaises(ConflictError):
            store.add_source(source(text='Conflicting content'))
        self.assertEqual(store.get('s')['text'], 'Synthetic source text')
        store.add_source(source())
        packet = store.packet(T2)
        packet['sources'][0]['locator']['line_1based'] = 999
        self.assertEqual(store.get('s')['locator']['line_1based'], 1)
        store.add_viewpoint(viewpoint())
        store.add_reflection(reflection())
        store.add_reflection(reflection('revision', text='A later revision', source_refs=['r'], generated_at=T3))
        self.assertEqual({x['id'] for x in store.packet(T3)['reflections']}, {'r', 'revision'})

    def test_generated_source_respects_its_own_and_basis_times(self):
        annotation = source('derived', source_refs=['s'], acquired_at=T0, generated_at=T2)
        packet = build_research_packet(T1, [source(), annotation])
        self.assertEqual([x['id'] for x in packet['sources']], ['s'])
        self.assertEqual(len(build_research_packet(T2, [source(), annotation])['sources']), 2)
        with self.assertRaises(ContractError):
            validate_source_artifact(source('bad', source_refs=['s']))

    def test_json_contract_and_visible_packet_checks(self):
        for timestamp in ('2026-01-01T00:00:00', 'bad'):
            with self.assertRaises(ContractError): parse_timestamp(timestamp)
        with self.assertRaises(ContractError): validate_source_artifact(source(extra=float('nan')))
        with self.assertRaises(ContractError): validate_viewpoint(viewpoint(claim_type='executed_trade'))
        with self.assertRaises(ContractError): validate_reflection(reflection(source_refs=[]))
        packet = build_research_packet(T2, [source()])
        packet['sources'][0]['acquired_at'] = T3
        with self.assertRaises(ContractError): validate_research_packet(packet)

    def test_qq_adapter_keeps_quote_author_and_acquisition_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'original.jsonl'
            row = {'gid': 'g', 'id': 'm', 'seq': 4, 'hash': 'version', 'firstCollectedAt': None,
                'message': {'id': 'm', 'time': T0, 'type': 'reply',
                    'sender': {'uid': 'person-a', 'name': 'Speaker A'}, 'content': {'text': 'A reply',
                    'elements': [{'type': 'reply', 'data': {'referencedMessageId': 'parent', 'senderName': 'Speaker B',
                                                         'senderUin': 'other', 'content': 'Quoted words'}}], 'resources': []}}}
            path.write_text(json.dumps(row) + '\n', encoding='utf-8');before = path.read_bytes()
            artifact = read_qq_jsonl(path)[0]
            self.assertIsNone(artifact['acquired_at'])
            self.assertEqual(artifact['author_id'], 'qq:uid:person-a')
            self.assertEqual(artifact['references'][0]['quoted_author_name'], 'Speaker B')
            self.assertEqual(artifact['references'][0]['source_id'], 'qq:g:parent')
            self.assertEqual(artifact['source_refs'], [])
            self.assertEqual(artifact['locator']['message_id'], 'm')
            self.assertEqual(before, path.read_bytes())
            self.assertEqual(SourceStore([artifact]).retrieve(T3), [])

    def test_video_adapter_keeps_modality_and_clock_gaps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / 'frames').mkdir()
            (root / 'metadata.json').write_text(json.dumps({'bvid': 'BVfixture', 'author': 'Display name',
                'title': 'Synthetic video', 'published_at': T0, 'saved_at': T2}), encoding='utf-8')
            (root / 'subtitle-platform-raw.json').write_text(json.dumps({'body': [
                {'from': 1.0, 'to': 2.0, 'sid': 1, 'content': 'Synthetic caption'}]}), encoding='utf-8')
            (root / 'frames/manifest.json').write_text(json.dumps([
                {'target_second': 1, 'decoded_second': 1.1, 'path': 'one.png'}]), encoding='utf-8')
            rows = read_video_index(root)
            caption = next(x for x in rows if x['kind'] == 'video_caption')
            frame = next(x for x in rows if x['kind'] == 'video_frame')
            self.assertIsNone(caption['published_at']); self.assertIsNone(caption['author_id'])
            self.assertEqual(caption['acquired_at'], T2)
            self.assertIsNone(frame['acquired_at'])
            self.assertEqual(frame['coverage']['image'], 'indexed_not_viewed')
            packet = build_research_packet(T3, rows)
            self.assertNotIn(frame['id'], [x['id'] for x in packet['sources']])
            public = build_research_packet(T1, rows, availability_mode='public_reconstruction')
            self.assertEqual([x['kind'] for x in public['sources']], ['video_metadata'])

    def test_retrieval_filters_use_stable_identity(self):
        store = SourceStore([source(), source('b', author_id='author:b', author_name='Speaker A')])
        rows = store.retrieve(T2, author_id='author:a', kind='chat_message', contains='Synthetic')
        self.assertEqual([x['id'] for x in rows], ['s'])


if __name__ == '__main__':
    unittest.main()
