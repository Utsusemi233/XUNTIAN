from copy import deepcopy
import unittest

from xuntian.contracts import ContractError
from xuntian.text_tasks import (PROMPT_VERSION, build_instruction_sample, encode_sample,
                                render_prompt, split_by_event_time)


T0, T1, T2, T3 = ['2026-01-0' + str(i) + 'T00:00:00Z' for i in range(1, 5)]


def source(identity='qq:g:m', **changes):
    return dict(dict(id=identity, kind='chat_message', source_uri='file:///fixture', locator={'group_id': 'g'},
                     author_id='author:a', author_name='A', event_at=T0, published_at=None,
                     acquired_at=T0, generated_at=None, text='A conditional utterance', source_refs=[], coverage={},
                     references=[]), **changes)


def spec(identity='sample', **changes):
    answer = dict(author_id='author:a', quoted_source_id=None, quoted_author_id=None, reference_status='not_confirmed',
                  claim_type='condition', conditions=['explicit condition'], reported_action=None,
                  execution_verified=None, unknowns=['Execution unknown'])
    return dict(dict(id=identity, source_ids=['qq:g:m'], focus_source_id='qq:g:m', input_cutoff=T1,
                     answer=answer, answer_generated_at=T2, answer_available_at=T2, event_family='event:a',
                     same_source_groups=['origin:a'], exposure='seen', versions=dict(prompt=PROMPT_VERSION,
                     tool='fixture-v1', answer_generator=None, base_model=None, adapter=None)), **changes)


class CharacterTokenizer:
    eos_token_id = 1
    pad_token_id = 1  # EOS=PAD still must not suppress the real EOS target loss.
    def encode(self, text, add_special_tokens=False):
        return [ord(char) + 2 for char in text]


class TextTaskTests(unittest.TestCase):
    def test_target_not_in_prompt_and_raw_identity_is_retained(self):
        label = spec(); label['answer']['conditions'] = ['ANSWER_SENTINEL']
        sample = build_instruction_sample(label, [source()])
        self.assertNotIn('ANSWER_SENTINEL', render_prompt(sample))
        self.assertEqual(sample['input']['sources'][0]['author_id'], 'author:a')
        self.assertEqual(sample['source_artifacts'][0]['source_uri'], 'file:///fixture')
        self.assertEqual(sample['available_at'], T2)

    def test_unavailable_input_and_backdated_answer_are_rejected(self):
        with self.assertRaisesRegex(ContractError, 'unavailable'):
            build_instruction_sample(spec(), [source(acquired_at=T3)])
        with self.assertRaisesRegex(ContractError, 'Answer generation'):
            build_instruction_sample(spec(answer_generated_at=T0), [source()])

    def test_self_report_cannot_be_certified_as_execution(self):
        label = spec(); label['answer'].update(claim_type='self_report', execution_verified=True)
        with self.assertRaisesRegex(ContractError, 'certify execution'):
            build_instruction_sample(label, [source()])

    def test_future_reference_never_becomes_earlier_input(self):
        child = source('wechat:g:server:1', references=[dict(source_id='wechat:g:server:2', available_at=T2)])
        parent = source('wechat:g:server:2', author_id='author:b')
        label = spec(source_ids=[child['id'], parent['id']], focus_source_id=child['id'])
        before = build_instruction_sample(label, [child, parent])
        self.assertEqual(before['input']['sources'][0]['references'], [])
        label['answer'].update(quoted_source_id=parent['id'], quoted_author_id='author:b', reference_status='explicit_same_group_id')
        with self.assertRaisesRegex(ContractError, 'visible explicit link'):
            build_instruction_sample(label, [child, parent])
        label.update(input_cutoff=T2)
        after = build_instruction_sample(label, [child, parent])
        self.assertEqual(after['target']['quoted_source_id'], parent['id'])
        other = deepcopy(parent); other['locator']['group_id'] = 'different'
        with self.assertRaisesRegex(ContractError, 'same-group'):
            build_instruction_sample(label, [child, other])

    def test_unknown_author_and_unavailable_reference_status_stay_unknown(self):
        label = spec(); label['answer']['author_id'] = None
        original = source(author_id=None, reference_observations=[{'status': 'UNAVAILABLE', 'available_at': T0}])
        sample = build_instruction_sample(label, [original])
        self.assertIsNone(sample['target']['author_id'])
        self.assertIsNone(sample['target']['quoted_source_id'])
        self.assertEqual(sample['input']['sources'][0]['reference_observations'][0]['status'], 'UNAVAILABLE')

    def test_transitive_event_origin_group_cannot_cross_the_split(self):
        a = build_instruction_sample(spec('a'), [source()])
        b = deepcopy(a); b.update(id='b', same_source_groups=['origin:b'], source_refs=['different'])
        c = deepcopy(b); c.update(id='c', event_family='event:b', input_cutoff=T3, available_at=T3)
        split = split_by_event_time([a, b, c], train_cutoff=T2)
        self.assertEqual(set(split['pending']), {'a', 'b', 'c'})
        self.assertEqual(len(split['components']), 1)
        self.assertEqual(split['evaluation'], [])

    def test_only_independent_unseen_future_group_is_evaluation(self):
        a = build_instruction_sample(spec('a'), [source()])
        b = deepcopy(a); b.update(id='b', event_family='new', same_source_groups=['new'], source_refs=['new'],
                                  input_cutoff=T3, available_at=T3, exposure='held_out')
        split = split_by_event_time([a, b], train_cutoff=T2)
        self.assertEqual(split['train'], ['a']); self.assertEqual(split['evaluation'], ['b'])
        b['exposure'] = 'seen'
        self.assertEqual(split_by_event_time([a, b], train_cutoff=T2)['development'], ['b'])
        self.assertEqual(split_by_event_time([a], train_cutoff=T1)['pending'], ['a'])

    def test_prompt_and_left_right_padding_mask_with_real_eos_loss(self):
        sample = build_instruction_sample(spec(), [source()]); tokenizer = CharacterTokenizer()
        baseline = encode_sample(sample, tokenizer, max_length=10000)
        for side in ('left', 'right'):
            out = encode_sample(sample, tokenizer, max_length=10000, pad_to=baseline['required_tokens'] + 5, padding_side=side)
            start = 5 if side == 'left' else 0
            self.assertEqual(out['labels'][start:start+out['prompt_tokens']], [-100]*out['prompt_tokens'])
            target = [label for label in out['labels'] if label != -100]
            self.assertEqual(target[-1], tokenizer.eos_token_id)
            self.assertEqual(len(target), out['target_tokens'])
            self.assertTrue(all(label == -100 for label, mask in zip(out['labels'], out['attention_mask']) if mask == 0))

    def test_long_prompt_or_target_is_rejected_without_truncation(self):
        sample = build_instruction_sample(spec(), [source()]); tokenizer = CharacterTokenizer()
        for field in ('input', 'target'):
            long = deepcopy(sample)
            if field == 'input':long['input']['sources'][0]['text'] = 'x'*20000
            else:long['target']['unknowns'] = ['y'*20000]
            out = encode_sample(long, tokenizer, max_length=1000)
            self.assertEqual(out['status'], 'rejected_length')
            self.assertNotIn('labels', out); self.assertNotIn('input_ids', out)
        tokenizer.truncation = {'max_length': 5}
        with self.assertRaisesRegex(ContractError, 'disabled'):
            encode_sample(sample, tokenizer, max_length=1000)


if __name__ == '__main__':
    unittest.main()
