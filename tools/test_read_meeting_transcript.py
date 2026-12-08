import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('meeting_reader', Path(__file__).with_name('read_meeting_transcript.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def capture(at, text):
    return f'\n=== capture 2026-10-25T{at}+08:00; original copied text follows ===\n{text}\n\n问问AI\n\n翻译\n'


class MeetingReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='meeting-read-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def read(self, text, start='19:00:00', end='20:00:00', limit=120):
        self.path = self.root / 'source.txt'
        self.path.write_bytes(text.encode('utf-8'))
        return m.read_window(self.path, start, end, limit)

    def test_overlap_folded_but_negation_revision_retained(self):
        text = capture('19:10:10', '阿洋\n19:10:00\n会修复\n会修复')
        text += capture('19:11:10', '阿洋\n19:10:00\n会修复\n会修复')
        text += capture('19:12:10', '阿洋\n19:10:00\n不会修复\n不会修复')
        packet = self.read(text)
        group = packet['labelGroups'][0]
        self.assertEqual(len(packet['labelGroups']), 1)
        self.assertEqual([v['text'] for v in group['variants']], ['会修复', '不会修复'])
        self.assertEqual([len(v['occurrences']) for v in group['variants']], [2, 1])
        self.assertEqual(len(group['variants'][0]['occurrences'][0]['foldedLineNumbers']), 1)
        self.assertEqual(self.path.read_bytes(), text.encode('utf-8'))

    def test_speaker_time_and_capture_date_remain_separate(self):
        text = capture('19:10:10', '甲\n19:10:00\n上涨\n乙\n19:10:00\n上涨\n甲\n19:10:01\n上涨')
        text += capture('19:11:10', '甲\n19:10:00\n上涨').replace('2026-10-25', '2026-10-26')
        packet = self.read(text)
        self.assertEqual(len(packet['labelGroups']), 4)
        self.assertFalse(packet['labelGroupsAreVerifiedUtteranceCount'])

    def test_unanchored_prefix_kept_without_speaker_or_time(self):
        packet = self.read(capture('19:10:10', '不要追\n不要追\n阿洋\n19:10:00\n等反馈'))
        prefix = packet['unanchoredCropsFromSelectedCaptures'][0]
        self.assertEqual(prefix['text'], '不要追')
        self.assertIsNone(prefix['speaker'])
        self.assertIsNone(prefix['displayedTime'])
        self.assertEqual(packet['labelGroups'][0]['variants'][0]['text'], '等反馈')

    def test_nonadjacent_repetition_and_footer_words_inside_body_preserved(self):
        packet = self.read(capture('19:10:10', '阿洋\n19:10:00\n问问AI\n另一句话\n问问AI\n翻译\n最后一句'))
        self.assertEqual(packet['labelGroups'][0]['variants'][0]['text'], '问问AI\n另一句话\n问问AI\n翻译\n最后一句')

    def test_observed_settings_footer_not_attributed_to_speaker(self):
        text = capture('19:56:27', '阿洋\n19:56:26\n哎，不是。你们')
        text += '声源语言\n翻译语言\n同时显示双语\n语音识别设置\n行业领域\n'
        packet = self.read(text)
        self.assertEqual(packet['labelGroups'][0]['variants'][0]['text'], '哎，不是。你们')
        self.assertEqual(self.path.read_bytes(), text.encode('utf-8'))

    def test_incomplete_or_nonterminal_settings_labels_preserved(self):
        settings = '问问AI\n翻译\n声源语言\n翻译语言\n同时显示双语\n语音识别设置\n行业领域'
        for words in (settings + '\n继续发言', '问问AI\n翻译\n声源语言'):
            with self.subTest(words=words):
                packet = self.read(capture('19:56:27', '阿洋\n19:56:26\n' + words))
                self.assertEqual(packet['labelGroups'][0]['variants'][0]['text'], words)

    def test_half_open_window_and_limit_do_not_silently_truncate(self):
        text = capture('19:12:10', '甲\n19:10:00\n一\n甲\n19:11:00\n二')
        self.assertEqual(len(self.read(text, end='19:11:00')['labelGroups']), 1)
        with self.assertRaisesRegex(ValueError, 'LIMIT_EXCEEDED'):
            self.read(text, limit=1)

    def test_concurrent_append_rejected_without_retry_or_source_write(self):
        text = capture('19:10:10', '阿洋\n19:10:00\n一')
        self.path = self.root / 'source.txt'
        self.path.write_text(text, encoding='utf-8')
        original = Path.read_bytes
        def changing(path):
            raw = original(path)
            if path == self.path:
                with path.open('ab') as stream:
                    stream.write(b'\n')
            return raw
        with patch.object(Path, 'read_bytes', changing):
            with self.assertRaisesRegex(ValueError, 'CHANGED_DURING_READ'):
                m.read_window(self.path, '19:00:00', '20:00:00')

    def test_cli_publishes_only_new_output_and_keeps_source(self):
        text = capture('19:10:10', '阿洋\n19:10:00\n一\n一')
        self.read(text)
        output = self.root / 'packet.json'
        args = ['--input', str(self.path), '--start', '19:00:00', '--end', '20:00:00', '--out', str(output)]
        self.assertEqual(m.main(args), 0)
        before = output.read_bytes()
        with self.assertRaises(FileExistsError):
            m.main(args)
        self.assertEqual(output.read_bytes(), before)
        self.assertEqual(self.path.read_bytes(), text.encode('utf-8'))


if __name__ == '__main__':
    unittest.main()
