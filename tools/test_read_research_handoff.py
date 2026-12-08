"""Check exact boundaries, visible incompleteness and read-only handoff behavior."""
import hashlib
import io
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("research_handoff", Path(__file__).with_name("read_research_handoff.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class ResearchHandoffTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="research-note-fixture-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def note(self, text):
        path = self.root / "笔记.md"
        path.write_bytes(text.encode("utf-8"))
        return path

    def test_fixed_boundary_stops_before_obsolete_tasks_with_any_legacy_marker(self):
        current = "已完成R541；下一步等新数据。\n"
        text = current + "<!-- CURRENT_HANDOFF_END -->\n旧状态：重新运行R541\n"
        for legacy in ("---", "以下完整保留保存前原字节。"):
            with self.subTest(legacy=legacy):
                head = m.extract_prefix(text, legacy, 8192)
                self.assertEqual(head["text"], current)
                self.assertTrue(head["completeAtDeclaredMarker"])

    def test_fixed_boundary_inside_code_and_quote_does_not_hide_current_work(self):
        marker = "<!-- CURRENT_HANDOFF_END -->"
        current = f"```text\n{marker}\n```\n> {marker}\n    {marker}\n当前工作\n"
        head = m.extract_prefix(current + marker + "\n历史\n", "---", 8192)
        self.assertEqual(head["text"], current)
        self.assertTrue(head["completeAtDeclaredMarker"])

    def test_truncated_or_unbounded_read_is_not_a_successful_handoff(self):
        for text, budget in (("当前内容很长\n---\n历史", 4), ("当前与历史未分开", 8192)):
            with self.subTest(budget=budget):
                result = m.build_handoff({"fixture": (self.note(text), "---")}, budget)
                self.assertEqual(result["status"], "PARTIAL_OR_FAILED")
                self.assertEqual(result["observations"][0]["readStatus"], "INCOMPLETE")

    def test_cli_returns_nonzero_for_incomplete_head(self):
        path = self.note("没有分界的笔记")
        with patch.dict(m.ROLE_NOTES, {"fixture": (path, "---")}):
            with patch("sys.stdout", new_callable=io.StringIO) as output:
                code = m.main(["--role", "fixture"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue())["status"], "PARTIAL_OR_FAILED")

    def test_old_pending_text_is_not_joined_to_new_accepted_head(self):
        text = "当前重点\n已实际接回唯一入口\n\n以下完整保留保存前原字节。\n旧状态：等待接单\n"
        path = self.note(text)
        before = path.read_bytes()
        head = m.read_note_head(path, "以下完整保留保存前原字节。")
        self.assertEqual(head["text"], "当前重点\n已实际接回唯一入口\n\n")
        self.assertEqual(head["sourceSHA256"], hashlib.sha256(before).hexdigest())
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertEqual(path.read_bytes(), before)

    def test_separator_inside_fenced_or_indented_code_is_kept(self):
        text = "# 新头\n```text\n---\n```\n    ---\n仍属新头\n---\n旧头\n"
        head = m.extract_prefix(text, "---", 8192)
        self.assertEqual(head["text"], text[:text.index("\n---\n旧头")+1])
        self.assertEqual(head["markerLine"], 7)

    def test_crlf_head_preserves_source_line_endings(self):
        path = self.note("# 新头\r\n已接回\r\n---\r\n旧头\r\n")
        head = m.read_note_head(path, "---")
        self.assertEqual(head["text"], "# 新头\r\n已接回\r\n")
        self.assertEqual(head["returnedUTF8Bytes"], len(head["text"].encode("utf-8")))

    def test_byte_limit_preserves_unicode_and_does_not_claim_complete_head(self):
        head = m.extract_prefix("甲乙丙丁\n---\n旧", "---", 7)
        self.assertEqual(head["text"], "甲乙")
        self.assertEqual(head["returnedUTF8Bytes"], 6)
        self.assertTrue(head["byteLimitReached"])
        self.assertFalse(head["completeAtDeclaredMarker"])
        self.assertFalse(head["markerFound"])

    def test_missing_boundary_is_reported_without_inventing_current_section(self):
        head = m.extract_prefix("# 没有分界\n全部原文\n", "---", 8192)
        self.assertEqual(head["scope"], "WHOLE_FILE_WITHOUT_DECLARED_MARKER")
        self.assertFalse(head["markerFound"])
        self.assertFalse(head["completeAtDeclaredMarker"])

    def test_marker_at_exact_byte_budget_still_closes_the_head(self):
        head = m.extract_prefix("甲\n---\n旧", "---", 4)
        self.assertEqual(head["text"], "甲\n")
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertFalse(head["byteLimitReached"])

    def test_note_changed_while_reading_never_publishes_an_excerpt(self):
        path = self.note("新头\n---\n旧\n")
        original = Path.read_bytes

        def changing(target):
            blob = original(target)
            target.write_bytes(blob+b"changed")
            return blob

        with patch.object(Path, "read_bytes", changing):
            result = m.build_handoff({"fixture": (path, "---")})
        row = result["observations"][0]
        self.assertEqual(row["readStatus"], "READ_FAILED")
        self.assertEqual(row["reason"], "NOTE_CHANGED_DURING_READ_NO_EXCERPT")
        self.assertNotIn("text", row)

    def test_missing_note_is_a_read_failure_and_not_a_stopped_thread(self):
        result = m.build_handoff({"fixture": (self.root / "missing.md", "---")})
        self.assertEqual(result["status"], "PARTIAL_OR_FAILED")
        self.assertEqual(result["threadRuntimeStatus"], "NOT_OBSERVED")
        self.assertEqual(result["observations"][0]["errorType"], "FileNotFoundError")

    def test_new_snapshot_does_not_overwrite_existing_evidence(self):
        target = self.root / "snapshot.json"
        m.save_snapshot(target, {"old": True})
        before = target.read_bytes()
        with self.assertRaises(FileExistsError):
            m.save_snapshot(target, {"new": True})
        self.assertEqual(target.read_bytes(), before)
        self.assertEqual(json.loads(before), {"old": True})

    def test_inline_retained_byte_count_ends_the_current_head(self):
        tail = "旧状态：等待接单\n"
        declared = len(tail.encode("utf-8"))
        current = f"当前重点\n已接回实际结果。以下{declared}字节完整保留。\n"
        path = self.note(current + tail)
        before = path.read_bytes()
        head = m.read_note_head(path, "以下完整保留保存前原字节。")
        self.assertEqual(head["text"], current)
        self.assertEqual(head["scope"], "PREFIX_THROUGH_VERIFIED_RETAINED_BYTES_MARKER")
        self.assertEqual(head["boundaryKind"], "VERIFIED_RETAINED_UTF8_BYTES")
        self.assertEqual(head["retainedUTF8Bytes"], declared)
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertEqual(path.read_bytes(), before)

    def test_first_verified_boundary_wins_over_retained_older_heads(self):
        oldest = "最旧：待交付\n"
        older = f"上一轮已交付。以下{len(oldest.encode('utf-8'))}字节完整保留。\n" + oldest
        current = f"本轮新任务。以下{len(older.encode('utf-8'))}字节完整保留。\n"
        head = m.extract_prefix(current + older, "以下完整保留保存前原字节。", 8192)
        self.assertEqual(head["text"], current)
        self.assertNotIn("上一轮", head["text"])
        self.assertEqual(head["markerLine"], 1)

    def test_retained_byte_count_mismatch_never_becomes_a_boundary(self):
        text = "当前\n以下999字节完整保留。\n这段不能凭错误数字隐藏\n"
        head = m.extract_prefix(text, "---", 8192)
        self.assertEqual(head["text"], text)
        self.assertFalse(head["markerFound"])
        self.assertFalse(head["completeAtDeclaredMarker"])

    def test_retained_byte_marker_in_code_or_quote_is_not_a_boundary(self):
        for prefix, start, tail in (("```text\n", "", "```\n仍需读取\n"),
                                    ("", "    ", "仍需读取\n"),
                                    ("", "> ", "仍需读取\n")):
            with self.subTest(prefix=prefix, start=start):
                text = prefix + start + f"以下{len(tail.encode('utf-8'))}字节完整保留。\n" + tail
                head = m.extract_prefix(text, "---", 8192)
                self.assertEqual(head["text"], text)
                self.assertFalse(head["markerFound"])

    def test_retained_byte_count_uses_exact_crlf_unicode_tail_and_preserves_bom_hash(self):
        tail = "旧段甲乙\r\n另一行\r\n"
        current = f"最新接续\r\n以下{len(tail.encode('utf-8'))}字节完整保留。\r\n"
        path = self.note(current + tail)
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        before = path.read_bytes()
        head = m.read_note_head(path, "---")
        self.assertEqual(head["text"], current)
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertEqual(head["sourceSHA256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)

    def test_budget_cut_before_retained_marker_does_not_claim_complete(self):
        tail = "旧段\n"
        text = f"当前\n以下{len(tail.encode('utf-8'))}字节完整保留。\n" + tail
        head = m.extract_prefix(text, "---", len("当前\n以".encode("utf-8")))
        self.assertEqual(head["text"], "当前\n以")
        self.assertTrue(head["byteLimitReached"])
        self.assertFalse(head["completeAtDeclaredMarker"])

    def test_retained_marker_at_exact_byte_budget_still_closes_head(self):
        tail = "旧段\n"
        current = f"当前\n以下{len(tail.encode('utf-8'))}字节完整保留。\n"
        head = m.extract_prefix(current + tail, "---", len(current.encode("utf-8")))
        self.assertEqual(head["text"], current)
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertFalse(head["byteLimitReached"])

    def test_original_bytes_declaration_uses_current_boundary_before_old_valid_head(self):
        oldest = "旧待交付\n"
        older = f"上一轮。以下{len(oldest.encode('utf-8'))}字节完整保留。\n" + oldest
        current = f"本轮实际已采用。以下{len(older.encode('utf-8'))}原字节完整保留。\n"
        head = m.extract_prefix(current + older, "以下完整保留保存前原字节。", 8192)
        self.assertEqual(head["text"], current)
        self.assertEqual(head["retainedUTF8Bytes"], len(older.encode('utf-8')))
        self.assertEqual(head["boundaryKind"], "VERIFIED_RETAINED_UTF8_BYTES")
        self.assertTrue(head["completeAtDeclaredMarker"])

    def test_original_bytes_declaration_keeps_crlf_bom_and_exact_source_hash(self):
        tail = "旧段甲乙\r\n后续\r\n"
        current = f"新状态\r\n以下{len(tail.encode('utf-8'))}原字节完整保留。\r\n"
        path = self.note(current + tail)
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
        before = path.read_bytes()
        head = m.read_note_head(path, "---", len(current.encode('utf-8')))
        self.assertEqual(head["text"], current)
        self.assertTrue(head["completeAtDeclaredMarker"])
        self.assertEqual(head["sourceSHA256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)

    def test_original_bytes_declaration_still_requires_count_and_prose_context(self):
        tail = "必须继续读\n"
        for prefix, indentation, ending, wrong_count in (
            ("", "", tail, True),
            ("```text\n", "", "```\n" + tail, False),
            ("", "    ", tail, False),
            ("", "> ", tail, False),
        ):
            with self.subTest(prefix=prefix, indentation=indentation, wrong_count=wrong_count):
                count = len(ending.encode('utf-8')) + int(wrong_count)
                text = prefix + indentation + f"以下{count}原字节完整保留。\n" + ending
                head = m.extract_prefix(text, "---", 8192)
                self.assertEqual(head["text"], text)
                self.assertFalse(head["completeAtDeclaredMarker"])

    def test_retained_raw_bytes_with_explicit_blank_separator_keeps_current_head(self):
        for separator in ("\n", "\r\n", "\n\n", "\r\n\r\n"):
            with self.subTest(separator=repr(separator)):
                tail = "旧状态\n"
                current = f"当前已采用。以下{len(tail.encode('utf-8'))}原字节完整保留。\n"
                head = m.extract_prefix(current + separator + tail, "---", 8192)
                self.assertEqual(head["text"], current + separator)
                self.assertEqual(head["retainedUTF8Bytes"], len(tail.encode('utf-8')))
                self.assertEqual(head["retainedSeparatorUTF8Bytes"], len(separator.encode('utf-8')))
                self.assertEqual(head["boundaryKind"], "VERIFIED_RETAINED_UTF8_BYTES_WITH_SEPARATOR")
                self.assertTrue(head["completeAtDeclaredMarker"])

    def test_retained_separator_cannot_hide_nonblank_prose_or_unbounded_padding(self):
        tail = "旧状态\n"
        current = f"当前。以下{len(tail.encode('utf-8'))}原字节完整保留。\n"
        for separator in ("新", "\t", " \n", "\n\n\n", "\n新\n"):
            with self.subTest(separator=repr(separator)):
                text = current + separator + tail
                head = m.extract_prefix(text, "---", 8192)
                self.assertEqual(head["text"], text)
                self.assertFalse(head["completeAtDeclaredMarker"])

    def test_retained_separator_counts_toward_exact_head_byte_budget(self):
        tail = "旧状态\n"
        current = f"当前。以下{len(tail.encode('utf-8'))}原字节完整保留。\n"
        text = current + "\r\n" + tail
        short = m.extract_prefix(text, "---", len(current.encode('utf-8')))
        self.assertFalse(short["completeAtDeclaredMarker"])
        self.assertTrue(short["byteLimitReached"])
        full = m.extract_prefix(text, "---", len((current + "\r\n").encode('utf-8')))
        self.assertTrue(full["completeAtDeclaredMarker"])
        self.assertEqual(full["text"], current + "\r\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
