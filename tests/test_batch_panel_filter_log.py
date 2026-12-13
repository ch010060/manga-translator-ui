"""Tests for Batch Console status filter chips, visible-row quick selection, and log viewer highlighting/filtering."""
import time
import unittest
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor

import test_batch_panel_p1 as fixtures

panel = fixtures.panel


class FilterAndLogTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.P1Tests.setUpClass.__func__)
    setUp = fixtures.P1Tests.setUp
    tearDown = fixtures.P1Tests.tearDown
    beat = fixtures.P1Tests.beat
    pump = fixtures.P1Tests.pump
    book = fixtures.P1Tests.book
    existing = fixtures.P1Tests.existing
    ready_library = fixtures.P1Tests.ready_library

    def seed_mixed(self):
        books = [self.book(name) for name in ('alpha_run', 'beta_fail', 'gamma_warn', 'delta_done', 'epsilon_todo')]
        self.window.scan()
        by_name = {j['book'].name: j for j in self.window.jobs}
        by_name['alpha_run']['status'] = '執行中'
        by_name['beta_fail']['status'] = '失敗'
        by_name['gamma_warn'].update(status='已完成', lane_event={'warnings': 2, 'warning_pages': ['001.png']})
        by_name['delta_done']['status'] = '已完成'
        by_name['epsilon_todo']['status'] = '待處理'
        for row, job in enumerate(self.window.jobs):
            self.window.render_job_row(row, job)
        return books

    def visible_names(self):
        return [self.window.jobs[r]['book'].name for r in range(len(self.window.jobs))
                if not self.window.table.isRowHidden(r)]

    def test_clean_backend_summaries(self):
        for line in ('[local] Context 1: result=False, success=True, error=None', '❌ 失败: 0'):
            self.assertNotEqual(panel.classify_log_line(line), 'error')
        for line in ('❌ 失败: 10', 'error=OOM', 'ERROR: error=None', '❌ 失败: 0 Traceback'):
            self.assertEqual(panel.classify_log_line(line), 'error')

    def test_status_filter_chips_and_search_combine_without_changing_checkboxes(self):
        self.seed_mixed()
        before = [self.window.table.item(r, 0).checkState() for r in range(len(self.window.jobs))]

        self.window.filter_buttons['running'].click()
        self.assertEqual(self.visible_names(), ['alpha_run'])

        self.window.filter_buttons['attention'].click()
        self.assertEqual(self.visible_names(), ['beta_fail', 'gamma_warn'])

        self.window.filter_buttons['pending'].click()
        self.assertEqual(self.visible_names(), ['alpha_run', 'beta_fail', 'epsilon_todo'])

        self.window.filter_buttons['done'].click()
        self.assertEqual(self.visible_names(), ['delta_done', 'gamma_warn'])

        # Combines with text search.
        self.window.search.setText('delta')
        self.assertEqual(self.visible_names(), ['delta_done'])

        self.window.search.clear()
        self.window.filter_buttons['all'].click()
        self.assertEqual(len(self.visible_names()), 5)
        self.assertEqual([self.window.table.item(r, 0).checkState() for r in range(len(self.window.jobs))], before)

    def test_quick_select_affects_only_visible_rows_and_locks_while_running(self):
        self.seed_mixed()
        # Clear all first, then filter to attention and select only those visible rows.
        self.window.select_none_button.click()
        self.assertTrue(all(self.window.table.item(r, 0).checkState() == Qt.CheckState.Unchecked for r in range(5)))

        self.window.filter_buttons['attention'].click()
        self.window.select_all_button.click()
        checked = [self.window.jobs[r]['book'].name for r in range(5)
                   if self.window.table.item(r, 0).checkState() == Qt.CheckState.Checked]
        self.assertEqual(checked, ['beta_fail', 'gamma_warn'])

        # Back to all, click "選未完成" -> only non-'已完成' books are checked.
        self.window.filter_buttons['all'].click()
        self.window.select_pending_button.click()
        checked = [self.window.jobs[r]['book'].name for r in range(5)
                   if self.window.table.item(r, 0).checkState() == Qt.CheckState.Checked]
        self.assertEqual(checked, ['alpha_run', 'beta_fail', 'epsilon_todo'])

        # Quick select buttons are disabled and guarded while RUNNING.
        self.window.transition(panel.Lifecycle.RUNNING)
        self.assertFalse(self.window.select_all_button.isEnabled())
        self.assertFalse(self.window.select_none_button.isEnabled())
        self.assertFalse(self.window.select_pending_button.isEnabled())
        self.window.apply_selection('none')
        self.assertEqual([self.window.jobs[r]['book'].name for r in range(5)
                          if self.window.table.item(r, 0).checkState() == Qt.CheckState.Checked],
                         ['alpha_run', 'beta_fail', 'epsilon_todo'])
        self.window.transition(panel.Lifecycle.FINISHED)

    def test_clear_tasks_resets_status_filter(self):
        self.seed_mixed()
        self.window.filter_buttons['attention'].click()
        self.assertEqual(self.window.active_filter, 'attention')
        self.window.clear_tasks()
        self.assertEqual(self.window.active_filter, 'all')
        self.assertTrue(self.window.filter_buttons['all'].isChecked())

    def test_log_highlighter_and_errors_only_filter(self):
        self.ready_library(2)
        self.window.show()
        self.window.jobs[0]['path'] = Path('C:/logs/book0.log')
        self.window.jobs[0]['tail'] = (
            '[Batch panel] Lane started\n'
            '[manga_translator] 完成 1/2: 001.png\n'
            '[SakuraTranslator] WARNING: retry 1\n'
            '[manga_translator] ERROR: boom\n'
        )
        self.window.jobs[1]['path'] = Path('C:/logs/book1.log')
        self.window.jobs[1]['tail'] = '[manga_translator] 完成 2/2: 002.png\n'

        self.assertFalse(self.window.log_errors_only.isVisibleTo(self.window))
        self.window.table.selectRow(0)
        self.window.log_toggle.setChecked(True)
        self.app.processEvents()
        self.assertTrue(self.window.log_errors_only.isVisibleTo(self.window))

        # Verify distinct highlight colors for meta / success / warning / error lines.
        colors = {}
        block = self.window.log.document().begin()
        while block.isValid():
            fmts = block.layout().formats()
            if fmts:
                colors[block.text()] = fmts[0].format.foreground().color()
            block = block.next()
        self.assertEqual(colors['[Batch panel] Lane started'], QColor(panel.THEME['info']))
        self.assertEqual(colors['[manga_translator] 完成 1/2: 001.png'], QColor(panel.THEME['success']))
        self.assertEqual(colors['[SakuraTranslator] WARNING: retry 1'], QColor(panel.THEME['warning']))
        self.assertEqual(colors['[manga_translator] ERROR: boom'], QColor(panel.THEME['error']))

        # Toggle errors-only filter on book0 (keeps header + warning + error, drops info/success).
        self.window.log_errors_only.setChecked(True)
        filtered = self.window.log.toPlainText()
        self.assertIn('book0.log', filtered)
        self.assertIn('WARNING: retry 1', filtered)
        self.assertIn('ERROR: boom', filtered)
        self.assertNotIn('完成 1/2', filtered)

        # Switch to clean book1 -> shows friendly empty state instead of blank screen.
        self.window.table.selectRow(1)
        self.assertIn('無錯誤或警告訊息', self.window.log.toPlainText())

    def test_lane_event_lines_classify_by_payload_values_not_json_keys(self):
        clean_evt = ('[LANE_EVENT] {"event": "book_done", "book": "a", "error": null, '
                     '"failed": 0, "interrupted": null, "warnings": 0}')
        warn_evt = ('[LANE_EVENT] {"event": "book_done", "book": "b", "error": null, '
                    '"failed": 0, "interrupted": null, "warnings": 2}')
        err_evt = ('[LANE_EVENT] {"event": "book_done", "book": "c", "error": "OOM", '
                   '"failed": 1, "interrupted": null, "warnings": 0}')
        exit_evt = '[LANE_EVENT] {"event": "lane_exit", "reason": "memory", "remaining": ["d"]}'
        merged_err = 'ERROR: boom' + clean_evt

        self.assertEqual(panel.classify_log_line(clean_evt), 'meta')
        self.assertEqual(panel.classify_log_line(warn_evt), 'warning')
        self.assertEqual(panel.classify_log_line(err_evt), 'error')
        self.assertEqual(panel.classify_log_line(exit_evt), 'warning')
        self.assertEqual(panel.classify_log_line(merged_err), 'error')

        self.ready_library(1)
        self.window.jobs[0]['path'] = Path('C:/logs/lane.log')
        self.window.jobs[0]['tail'] = '\n'.join((clean_evt, warn_evt, err_evt, exit_evt)) + '\n'
        self.window.table.selectRow(0)
        self.window.log_toggle.setChecked(True)
        self.window.log_errors_only.setChecked(True)
        filtered = self.window.log.toPlainText()
        self.assertNotIn('"book": "a"', filtered)
        self.assertIn('"book": "b"', filtered)
        self.assertIn('"book": "c"', filtered)
        self.assertIn('"event": "lane_exit"', filtered)


if __name__ == '__main__':
    unittest.main(verbosity=2)
