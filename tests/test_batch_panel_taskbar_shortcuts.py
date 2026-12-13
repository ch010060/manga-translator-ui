"""Tests for PR B: Windows taskbar progress synchronization, keyboard shortcuts, and locate-running."""
import time
import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt

import test_batch_panel_p1 as fixtures
from taskbar_progress import TaskbarProgress

panel = fixtures.panel


class TaskbarAndShortcutTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.P1Tests.setUpClass.__func__)
    setUp = fixtures.P1Tests.setUp
    tearDown = fixtures.P1Tests.tearDown
    beat = fixtures.P1Tests.beat
    pump = fixtures.P1Tests.pump
    book = fixtures.P1Tests.book
    existing = fixtures.P1Tests.existing
    ready_library = fixtures.P1Tests.ready_library

    def test_taskbar_progress_clamping_and_disabled_noop(self):
        tb = TaskbarProgress(enabled=False)
        tb.update(1234, 'normal', 150, 100)
        self.assertEqual(tb.last_state, 'normal')
        self.assertEqual(tb.last_progress, (100, 100))
        tb.update(1234, 'unknown_state', -5, 0)
        self.assertEqual(tb.last_state, 'none')
        self.assertEqual(tb.last_progress, (0, 1))
        tb.clear(1234)
        self.assertEqual(tb.last_state, 'none')
        tb.close()

    def test_panel_syncs_taskbar_across_lifecycle_states(self):
        self.ready_library(2)
        self.window.taskbar = TaskbarProgress(enabled=False)
        self.window.update_summary()
        self.assertEqual(self.window.taskbar.last_state, 'none')

        self.window.transition(panel.Lifecycle.PREFLIGHT)
        self.assertEqual(self.window.taskbar.last_state, 'indeterminate')

        self.window.options = panel.batch.BatchOptions(force=False)
        self.window.run_jobs = tuple(self.window.jobs)
        self.window.started = time.monotonic() - 10
        self.window.jobs[0].update(status='執行中', done=1, total=2, initial_valid=0, available=1)
        self.window.jobs[1].update(status='待處理', done=0, total=2, initial_valid=0, available=0)
        self.window.transition(panel.Lifecycle.RUNNING)
        self.assertEqual(self.window.taskbar.last_state, 'normal')
        self.assertEqual(self.window.taskbar.last_progress, (1, 4))

        self.window.jobs[1]['status'] = '失敗'
        self.window.update_summary()
        self.assertEqual(self.window.taskbar.last_state, 'error')

        self.window.transition(panel.Lifecycle.STOPPING)
        self.assertEqual(self.window.taskbar.last_state, 'paused')

        self.window.jobs[0]['status'] = '清理失敗'
        self.window.update_summary()
        self.assertEqual(self.window.taskbar.last_state, 'error')

        self.window.jobs[0]['status'] = '已停止'
        self.window.ended = time.monotonic()
        self.window.completion_text = 'stopped'
        self.window.transition(panel.Lifecycle.FINISHED)
        self.assertEqual(self.window.taskbar.last_state, 'none')

    def test_shortcuts_focus_clear_and_rescan_respect_lifecycle(self):
        self.ready_library(2)
        self.window.show()
        self.window.search.setText('book0')
        self.window.filter_buttons['done'].click()

        self.window.focus_search()
        self.assertEqual(self.window.search.selectedText(), 'book0')

        self.window.clear_search_shortcut()
        self.assertEqual(self.window.search.text(), '')
        self.assertEqual(self.window.active_filter, 'all')
        self.assertTrue(self.window.filter_buttons['all'].isChecked())

        with patch.object(self.window, 'scan') as scan_mock:
            self.window.rescan_shortcut()
        scan_mock.assert_called_once()

        self.window.transition(panel.Lifecycle.RUNNING)
        with patch.object(self.window, 'scan') as scan_mock:
            self.window.rescan_shortcut()
        scan_mock.assert_not_called()
        self.window.transition(panel.Lifecycle.FINISHED)

    def test_locate_running_prefers_active_non_waiting_and_clears_hidden_filter(self):
        self.ready_library(3)
        self.window.jobs[0].update(status='執行中', lane_waiting=True)
        self.window.jobs[1].update(status='已完成', lane_waiting=False)
        self.window.jobs[2].update(status='執行中', lane_waiting=False)
        for row, job in enumerate(self.window.jobs):
            self.window.render_job_row(row, job)

        # Hide row 2 with a status filter + search query.
        self.window.filter_buttons['done'].click()
        self.window.search.setText('book1')
        self.assertTrue(self.window.table.isRowHidden(2))

        self.window.locate_running()
        self.assertEqual(self.window.active_filter, 'all')
        self.assertEqual(self.window.search.text(), '')
        self.assertFalse(self.window.table.isRowHidden(2))
        self.assertEqual(self.window.table.currentRow(), 2)


if __name__ == '__main__':
    unittest.main(verbosity=2)
