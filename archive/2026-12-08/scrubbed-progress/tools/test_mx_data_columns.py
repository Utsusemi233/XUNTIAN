"""MX column identity must survive terminal and XLSX export; no provider calls."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

SOURCE = Path('C:/Users/Utsusemi/.codex/skills/mx-data/mx_data.py')
SPEC = importlib.util.spec_from_file_location('mx_column_test', SOURCE)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)


def repeated_table():
    return {
        'title': 'Two changes',
        'nameMap': {'TOTAL_NUM_RATIO': '较上期变化', 'AVG_FREESHARES_RATIO': '较上期变化'},
        'indicatorOrder': ['TOTAL_NUM_RATIO', 'AVG_FREESHARES_RATIO'],
        'table': {'headName': ['2026-09-30'], 'TOTAL_NUM_RATIO': ['-3.73%'],
                  'AVG_FREESHARES_RATIO': ['3.88%']},
    }


class ColumnIdentity(unittest.TestCase):
    def test_same_display_name_keeps_both_indicators(self):
        rows, fields = M.table_to_rows(repeated_table())
        self.assertEqual(len(fields), len(set(fields)))
        self.assertEqual(len(rows[0]), 3)
        self.assertIn('-3.73%', rows[0].values())
        self.assertIn('3.88%', rows[0].values())
        self.assertTrue(any('TOTAL_NUM_RATIO' in f for f in fields))
        self.assertTrue(any('AVG_FREESHARES_RATIO' in f for f in fields))

    def test_generic_record_renames_headers_and_keeps_later_fields(self):
        rows, fields = M.table_to_rows({
            'table': [{'day': '2026-10-22', 'price': '7.58'},
                      {'day': '2026-10-23', 'price': '7.80', 'amount': '100'}],
            'nameMap': {'day': '日期', 'price': '收盘价', 'amount': '成交额'},
        })
        self.assertEqual(fields, ['日期', '收盘价', '成交额'])
        self.assertEqual(rows[1]['成交额'], '100')
        self.assertTrue(all(set(row) == set(fields) for row in rows))

    def test_generic_matrix_has_matching_mapped_headers(self):
        rows, fields = M.table_to_rows({
            'table': [['2026-10-23', '7.80']],
            'nameMap': {'column_0': '日期', 'column_1': '收盘价'},
        })
        self.assertEqual(fields, ['日期', '收盘价'])
        self.assertEqual([rows[0][f] for f in fields], ['2026-10-23', '7.80'])

    def test_date_and_qualified_name_collisions_do_not_overwrite(self):
        rows, fields = M.table_to_rows({
            'nameMap': {'a': 'Change', 'b': 'Change', 'c': 'Change [a]', 'd': 'date'},
            'table': {'headName': ['2026-10-23'], 'a': ['1'], 'b': ['2'],
                      'c': ['3'], 'd': ['4']},
        })
        self.assertEqual(len(fields), 5)
        self.assertEqual(len(set(fields)), 5)
        self.assertEqual(rows[0]['date'], '2026-10-23')
        self.assertEqual(set(rows[0].values()), {'2026-10-23', '1', '2', '3', '4'})

    def test_unique_daily_columns_keep_existing_labels(self):
        rows, fields = M.table_to_rows({
            'table': {'headName': ['2026-10-23'], 'close': ['7.80'], 'open': ['7.11']},
            'nameMap': {'close': '收盘价', 'open': '开盘价'},
            'indicatorOrder': ['open', 'close'],
        })
        self.assertEqual(fields, ['date', '开盘价', '收盘价'])
        self.assertEqual(rows, [{'date': '2026-10-23', '开盘价': '7.11', '收盘价': '7.80'}])

    def test_long_sheet_titles_fit_excel_and_preserve_full_title(self):
        block = repeated_table()
        block['title'] = '新北洋(002376.SZ)股东人数(2026-10-08~2026-10-23)'
        response = {'status': 0, 'data': {'data': {'searchDataResultDTO': {
            'dataTableDTOList': [block]}}}}
        tables, _, _, error = M.MXData.parse_result(response)
        self.assertIsNone(error)
        self.assertLessEqual(len(tables[0]['sheet_name']), 31)
        self.assertEqual(tables[0]['source_title'], block['title'])

    def test_truncated_and_case_equivalent_sheets_remain_separate(self):
        blocks = []
        for title in ('A' * 35 + 'x', 'A' * 35 + 'y', 'same', 'SAME'):
            block = repeated_table()
            block['title'] = title
            blocks.append(block)
        response = {'status': 0, 'data': {'data': {'searchDataResultDTO': {
            'dataTableDTOList': blocks}}}}
        tables, conditions, total, error = M.MXData.parse_result(response)
        self.assertIsNone(error)
        self.assertEqual(len({t['sheet_name'].casefold() for t in tables}), 4)
        self.assertTrue(all(len(t['sheet_name']) <= 31 for t in tables))
        temp_parent = Path(__file__).resolve().parents[1] / 'private/tmp'
        with tempfile.TemporaryDirectory(prefix='mx-sheets-', dir=temp_parent) as name:
            workbook_path, description = M.MXData.write_output_files(
                'sheets', Path(name), tables, total, conditions)
            workbook = load_workbook(workbook_path, read_only=True)
            try:
                self.assertEqual(len(workbook.worksheets), 4)
                self.assertTrue(all(sheet.max_row == 2 for sheet in workbook))
            finally:
                workbook.close()
            self.assertIn('A' * 35 + 'x', description.read_text(encoding='utf-8'))

    def test_cli_terminal_workbook_and_raw_json_keep_each_value(self):
        response = {'status': 0, 'data': {'data': {'searchDataResultDTO': {
            'dataTableDTOList': [repeated_table()]}}}}
        temp_parent = Path(__file__).resolve().parents[1] / 'private/tmp'
        temp_parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(prefix='mx-columns-', dir=temp_parent) as name:
            directory = Path(name)
            output = io.StringIO()
            with patch.object(M.MXData, 'query', return_value=response) as query, \
                    patch.dict(os.environ, {'MX_APIKEY': '[REDACTED]'}), \
                    patch.object(sys, 'argv', ['mx_data.py', 'fixture', str(directory)]), \
                    redirect_stdout(output):
                M.main()
            query.assert_called_once_with('fixture')
            self.assertIn('-3.73%', output.getvalue())
            self.assertIn('3.88%', output.getvalue())
            workbook = load_workbook(directory / 'mx_data_fixture.xlsx', read_only=True)
            try:
                rows = list(workbook.active.values)
                self.assertEqual(len(rows[0]), len(set(rows[0])))
                self.assertEqual(set(rows[1]), {'2026-09-30', '-3.73%', '3.88%'})
            finally:
                workbook.close()
            self.assertEqual(json.loads((directory / 'mx_data_fixture_raw.json').read_text(
                encoding='utf-8')), response)


if __name__ == '__main__':
    unittest.main()
